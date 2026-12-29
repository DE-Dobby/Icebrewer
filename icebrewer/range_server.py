"""The editor's ranges of dates: each runs in a thread of its own while the
pages ask how far it is. What is here is gone with the server; the history of the
days is what the next range reads."""

import threading
import time
from contextlib import suppress
from contextvars import copy_context
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from . import day_range, jobs, retry, turns

# What these routes do is quick, so none waits for the editor's turn to run.
ROUTES = ("/range_plan", "/range_start", "/range_status", "/range_stop", "/retry_stop", "/retry_now")


class Ranges:
    def __init__(self, root, describe, run, opened=None):
        """``describe(reason, lang)`` words a failure for the page, ``run`` runs
        one day as ``jobs.run`` does, and ``opened`` is the file the editor was
        started with."""
        self.root, self.describe, self.run = root, describe, run
        self.opened = opened
        self.items = {}
        self.lock = threading.Lock()

    def target(self, body):
        """The registered job, else the file it is to be made from."""
        choice = body.get("job")
        if isinstance(choice, str):
            return jobs.identifier(choice)
        path = self.opened
        if choice is not None:
            filename = choice["filename"]
            jobs.require(Path(filename).name == filename, "Unknown job file")
            path = self.root / filename
        jobs.require(path is not None and path.is_file(), "Unknown job file")
        name = jobs.file_id(self.root, path)
        with jobs.database(self.root) as db:
            registered = jobs.definitions(db)
        return name if name in registered else path

    def name(self, target):
        return target if isinstance(target, str) else jobs.file_id(self.root, target)

    def request(self, action, body, lang):
        target = self.target(body)
        if action == "retry_stop":
            return self.stop_retry(self.name(target), body.get("run_id"))
        if action == "retry_now":
            return self.retry_now(target, body.get("run_id"))
        if action == "range_plan":
            days = day_range.plan(
                self.root,
                target,
                body.get("from"),
                body.get("to"),
                again=body.get("again") is True,
            )
            return {"days": days}
        if action == "range_start":
            again = body.get("again") is True
            self.start(target, body.get("from"), body.get("to"), again)
        elif action == "range_stop":
            self.stop(target, body.get("id"))
        return {"range": self.status(self.name(target), lang)}

    def start(self, target, first, last, again=False):
        day_range.span(day_range.chain_of(self.root, target), first, last)
        item = dict(
            id=uuid4().hex,
            job=target,
            first=first,
            last=last,
            again=again,
            days=[],
            seconds={},
            status="running",
            stopping=False,
            error=None,
            failed_job=None,
        )
        key = self.name(target)
        with self.lock:
            prior = self.items.get(key)
            if prior and prior["status"] == "running":
                raise jobs.AlreadyRunning(f"{target}: several days are already being run")
            self.items[key] = item
        ready = threading.Event()
        threading.Thread(
            target=copy_context().run,
            args=(self.work, target, item, ready),
            daemon=True,
        ).start()
        ready.wait(30)
        # A range which could not begin is said as the answer to the button.
        if item["error"] and not item["days"]:
            with self.lock:
                if prior:
                    self.items[key] = prior
                else:
                    del self.items[key]
            raise item["error"]

    def work(self, target, item, ready):
        def on_day(days):
            for day in days:
                date = day["date"]
                if day["status"] in ("success", "failed") and date not in item["seconds"]:
                    # A timing which cannot be read ends no range.
                    with suppress(Exception):
                        if (seconds := self.took(target, day["run_id"])) is not None:
                            item["seconds"][date] = seconds
            item["days"] = [dict(day) for day in days]
            ready.set()

        try:
            day_range.run(
                self.root,
                target,
                item["first"],
                item["last"],
                again=item["again"],
                on_day=on_day,
                stopping=lambda: item["stopping"],
                runner=self.run,
            )
            item["status"] = (
                "stopped"
                if any(day["status"] in ("notrun", "partial") for day in item["days"])
                else "done"
            )
        except day_range.RangeFailed as exc:
            item["failed_job"] = getattr(exc.error, "downstream", None) or self.name(
                target
            )
            item["error"] = exc.error
            item["status"] = "failed"
        except BaseException as exc:
            item["error"] = exc
            item["status"] = "failed"
        finally:
            item["ended"] = datetime.now(timezone.utc)
            ready.set()

    def current(self, key):
        """The range kept for a job, until a later run of it says other things."""
        item = self.items.get(key)
        if not item or item["status"] == "running" or "ended" not in item:
            return item
        with suppress(Exception):
            found = jobs.logs(self.root, self.name(item["job"]), latest=True)
            if found and datetime.fromisoformat(found[0]["started"]) > item["ended"]:
                with self.lock:
                    if self.items.get(key) is item:
                        del self.items[key]
                return None
        return item

    def took(self, target, run_id):
        """How long the history says the day took: from the first run of its
        chain to the end of the last. Starting a process is not part of it."""
        spans = []
        for name, *_ in day_range.chain_of(self.root, target):
            # A follower which was never reached has no such run.
            with suppress(ValueError):
                row = jobs.logs(self.root, name, run_id)
                began = datetime.fromisoformat(row["started"])
                spans.append((began, began + timedelta(seconds=row["duration"])))
        if not spans:
            return None
        return (max(e for _, e in spans) - min(b for b, _ in spans)).total_seconds()

    def stop(self, target, range_id):
        with self.lock:
            item = self.items.get(self.name(target))
            # A page which still shows an earlier range stops nothing.
            if not (item and item["id"] == range_id and item["status"] == "running"):
                return
            if item["stopping"]:
                return
            item["stopping"] = True
            self.stop_day(item)
        threading.Thread(target=self.end_waits, args=(item,), daemon=True).start()

    def claimed(self, name, turn_id):
        """The day of this job's range which is about to start has its place in
        the line. A Stop which was pressed before it had one is for it too."""
        with self.lock:
            if item := self.items.get(name):
                item["turn"] = turn_id
                if item["stopping"]:
                    self.stop_day(item)

    def stop_day(self, item):
        """A day which has not begun to write does not begin, wherever it is."""
        if turn_id := item.get("turn"):
            turns.act("stop", turn_id)

    def writing(self, item):
        """Whether the day which runs is writing a table, which is finished."""
        with turns.book() as entries:
            return any(
                e["id"] == item.get("turn") and e.get("writing") for e in entries
            )

    def end_waits(self, item):
        """A day which only waits to be tried again stops at once, also one
        which begins to wait while it is being stopped."""
        chain = day_range.chain_of(self.root, item["job"])
        while item["status"] == "running":
            for day in list(item["days"]):
                if day["status"] == "running" and day.get("run_id"):
                    for name, *_ in chain:
                        retry.request_stop(self.root, name, day["run_id"])
            time.sleep(retry.POLL)

    def stop_retry(self, name, run_id):
        retry.request_stop(self.root, name, run_id, going=True)
        return {}

    def current_id(self, name):
        return self.items.get(name, {}).get("id")

    def stop_after(self, name, range_id):
        """Stop this range, if it still goes on: no further day begins."""
        item = self.items.get(name)
        if item:
            self.stop(item["job"], range_id)

    def retry_now(self, target, run_id):
        """The wait of this run, whichever job of the chain it is at."""
        for job, *_ in day_range.chain_of(self.root, target):
            retry.request_now(self.root, job, run_id)
        return {}

    def status(self, name, lang):
        item = self.current(name)
        if item is None:
            # A file which was registered since its range began.
            key = next(
                (k for k, v in self.items.items() if self.name(v["job"]) == name), None
            )
            item = key and self.current(key)
        if not item:
            return None
        # Read before the days: the range's thread writes them first. An ending
        # said with days read earlier would leave one running on the page, which
        # asks no more once the range has ended.
        status = item["status"]
        days = [dict(day) for day in item["days"]]
        for day in days:
            if day["date"] in item["seconds"]:
                day["seconds"] = item["seconds"][day["date"]]
            if day["status"] == "running":
                if found := self.waiting(name, day.get("run_id")):
                    day.update(status="retrying", retry=found)
        failed = next((d["date"] for d in days if d["status"] == "failed"), None)
        reason = None
        if item["error"]:
            reason = self.describe(self.root, item, lang)
        return dict(
            id=item["id"],
            job=name,
            first=item["first"],
            last=item["last"],
            again=item["again"],
            status=status,
            stopping=item["stopping"],
            writing=item["stopping"] and status == "running" and self.writing(item),
            days=days,
            failed_day=failed,
            reason=reason,
        )

    def brief(self, name):
        """What the jobs list says of a range: its ends and how it stands."""
        item = self.current(name)
        return item and {k: item[k] for k in ("first", "last", "status")}

    def waiting(self, name, run_id):
        """The wait of this day's run, whichever job of the chain it is at."""
        item = self.items.get(name)
        target = item["job"] if item else name
        for job, *_ in day_range.chain_of(self.root, target):
            found = jobs.logs(self.root, job, latest=True)
            if found and found[0]["run_id"] == run_id and found[0].get("retry"):
                return found[0]["retry"]
        return None
