"""Runs which the pages start besides a single run of the editor or the list:
a run of all jobs, its resume, and the resume of one run of the history.

Each goes on in a process of its own, as every run of the editor does, and
is answered at once. The page asks how far it is, and then why it was refused.
"""

import threading
from contextvars import copy_context
from uuid import uuid4

from . import chains, day_history

ROUTES = ("/night", "/resume_all", "/run_all", "/history_run", "/resume_run")
ROUTES += ("/accept_run",)  # A held run which a person says to load.


class Nights:
    def __init__(self, root, run, resume):
        """``run(run_id, resume)`` runs all jobs or goes on with such a run,
        and returns its report. ``resume(job, run_id)`` goes on with one run, and
        with ``accept=True`` loads one which is held."""
        self.root, self.run, self.resume = root, run, resume
        self.lock = threading.Lock()
        self.going = None  # The run ID of the run of all jobs which is under way.
        self.said = {}
        # The runs of one job which are being resumed, and why one was refused.
        self.alone = set()
        self.refused = {}

    def request(self, action, body):
        if action == "run_all":
            run_id = uuid4().hex
            self.start(run_id, resume=False)
            return {"run_id": run_id}
        run_id = str(body["run_id"])
        if action in ("history_run", "resume_run", "accept_run"):
            job = str(body["job"])
            if action == "resume_run":
                self.start_alone(job, run_id)
            elif action == "accept_run":
                self.start_alone(job, run_id, accept=True)
            return self.one(job, run_id)
        if action == "resume_all":
            self.start(run_id)
        with self.lock:
            going, said = self.going, self.said.get(run_id, {})
        night = chains.view(self.root, run_id)
        # It is under way also before it has its lock.
        if night and going == run_id:
            night.update(running=True, resumable=False)
        return {"night": night, **({} if going else said)}

    def one(self, job, run_id):
        """One run, and whether a resume of it is under way here."""
        with self.lock:
            going = (job, run_id) in self.alone or self.going == run_id
            refused = self.refused.get((job, run_id))
            # What the last resume of the whole run said no to.
            whole = {} if self.going == run_id else self.said.get(run_id, {})
        found = day_history.run(self.root, job, run_id)
        found["going"] = going
        if found.get("night_view"):
            said = dict(whole.get("refused") or {})
            if whole.get("error"):
                said[""] = whole["error"]
            if said:
                found["refused"] = said
        if refused and not going:
            found["refused"] = {**found.get("refused", {}), job: refused}
        return found

    def start(self, run_id, resume=True):
        with self.lock:
            # A second click must not run what the first left.
            if self.going or chains.running(self.root):
                raise chains.NightRunning(chains.ALL)
            self.going = run_id
            self.said.pop(run_id, None)

        def work():
            said = {}
            try:
                report = self.run(run_id, resume)
                # A run which was refused leaves its row as it was.
                said["refused"] = {
                    k: v["error"]
                    for k, v in report["jobs"].items()
                    if "error" in v and "result" not in v
                }
            except Exception as exc:
                said["error"] = str(exc)
            finally:
                with self.lock:
                    self.said[run_id], self.going = said, None

        threading.Thread(target=copy_context().run, args=(work,), daemon=True).start()

    def start_alone(self, job, run_id, accept=False):
        with self.lock:
            if (job, run_id) in self.alone:
                return
            self.alone.add((job, run_id))
            self.refused.pop((job, run_id), None)

        def work():
            refused = None
            try:
                self.resume(job, run_id, **({"accept": True} if accept else {}))
            except Exception as exc:
                # A run which failed again says so in its own record.
                if not hasattr(exc, "status"):
                    refused = str(exc)
            finally:
                with self.lock:
                    self.alone.discard((job, run_id))
                    if refused:
                        self.refused[job, run_id] = refused

        threading.Thread(target=copy_context().run, args=(work,), daemon=True).start()
