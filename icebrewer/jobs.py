"""Project-local definitions, dependency scheduling and durable run summaries."""

import fcntl
import json
import os
import re
import sqlite3
import sys
import time
from threading import Condition
from contextlib import ExitStack, closing, contextmanager, nullcontext, suppress
from datetime import datetime, timedelta, timezone
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from . import (
    calculation,
    care_lock,
    connections,
    engine,
    files,
    hold as holding,
    incremental,
    job_versions,
    memory,
    notify,
    reasons,
    run_date,
    schedule_state,
    turns,
)
from . import resume as recovery
from . import retry as retries
from .i18n import RESUME_REASONS, step_names, strings
from .job_versions import revision
from .pipeline import compile_graph, parse, require
from .schema import check_schema
from .state import (
    shown_name,
    Changed,
    StoreError,
    content,
    sqlite_store,
    state_path,
    utf8_text,
    unlocking,
)


@contextmanager
def database(root):
    folder = state_path(root, "jobs.db").parent
    folder.mkdir(parents=True, exist_ok=True)
    with (
        sqlite_store(folder / "jobs.db"),
        closing(sqlite3.connect(folder / "jobs.db", timeout=10)) as db,
        db,
    ):
        # Polls on a current store need no writer lock. Check again under
        # the lock before migrating in case another process just upgraded.
        db.row_factory = sqlite3.Row
        if db.execute("PRAGMA user_version").fetchone()[0] == 3:
            check_schema(db)
            yield db
            return
        db.execute("BEGIN IMMEDIATE")
        check_schema(db)
        db.execute(
            "CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,path TEXT,version TEXT)"
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS runs(job TEXT,run_id TEXT,started TEXT,status TEXT,duration REAL,steps TEXT,sources TEXT,memory TEXT,revision TEXT)"""
        )
        db.execute("CREATE INDEX IF NOT EXISTS run_lookup ON runs(job,run_id)")
        db.execute("PRAGMA user_version = 3")
        db.commit()
        yield db


def identifier(name):
    require(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name), "Expected an ASCII job ID")
    return name


# A scheduled run which starts this long after its time is said to be late.
LATE = timedelta(minutes=5)


class AlreadyRunning(RuntimeError):
    pass


# Why a resume is refused, before it starts anything or writes history.
REFUSALS = frozenset(
    "source_changed newer_run upstream_changed kept_data_missing expired not_kept".split()
)


def ran_nothing(exc):
    """Whether a run or resume was refused before any job of it began."""
    said = str(exc)
    return (
        isinstance(exc, AlreadyRunning)
        or said in REFUSALS
        or said == "No failed run to resume"
    )


# Who pressed, in the process of a run which a page started.
pressed_by = None


def beginning(chain):
    """How this attempt of a job began: by the schedule, on the command line or
    from a page, and from a page with sign-in by whom."""
    from . import access

    if chain.scheduled:
        return dict(by="schedule")
    if chain.source != "app":
        return dict(by="cli")
    user = pressed_by or getattr(access.person(), "id", None)
    return dict(by="page", user=user) if user else dict(by="page")


def began(root, name, run_id):
    """How the newest attempt of this run began, None for a run of before."""
    with database(root) as db:
        row = db.execute(
            "SELECT sources FROM runs WHERE job=? AND run_id=?"
            " ORDER BY rowid DESC LIMIT 1",
            (name, run_id),
        ).fetchone()
    return row and json.loads(row["sources"]).get(recovery.KEY, {}).get("began")


@contextmanager
def lock(root, name, *, on_wait=None):
    """Hold the lock of a job. ``on_wait`` waits where another process has it:
    it is given a function which tries to take it."""
    folder = state_path(root, "locks")
    folder.mkdir(parents=True, exist_ok=True)
    # ".all" is the lock of a run of all jobs, which is no job.
    if name != ".all":
        identifier(name)
    path = state_path(root, "locks", name + ".lock")
    with path.open("a", encoding="utf-8") as handle, unlocking(handle):
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            if on_wait is None:
                raise AlreadyRunning(f"{name} is already running") from e

            def free():
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return False
                return True

            on_wait(free)
        # macOS and a Linux VM may each grant flock on the same bind mount.
        # Publish a complete marker in one exclusive step. A kill before
        # link() can only leave an unreferenced temporary file.
        owner = state_path(root, "locks", name + ".owner")
        with NamedTemporaryFile(dir=folder) as staged:
            staged.write(sys.platform.encode())
            staged.flush()
            # Or a power cut may leave the marker empty, which no platform is.
            os.fsync(staged.fileno())
            try:
                owner.hardlink_to(staged.name)
            except FileExistsError:
                # On the same platform, flock proves the old holder exited.
                held = owner.read_bytes()
                if held != sys.platform.encode():
                    said = strings("en")["ownerElsewhere"]
                    platform = held.decode(errors="replace")
                    raise AlreadyRunning(
                        said.format(job=name, platform=platform, file=owner)
                    ) from None
        try:
            yield
        finally:
            owner.unlink()


def definitions(db):
    return {r["id"]: dict(r) for r in db.execute("SELECT * FROM jobs ORDER BY id")}


def graph(jobs):
    return {k: parse(job["version"]).get("after", []) for k, job in jobs.items()}


def another_project(folder, root):
    """Whether folder holds Icebrewer state and is not root under another name."""
    state = folder / ".icebrewer"
    return state.is_dir() and not os.path.samefile(state, root / ".icebrewer")


def rows(path, query):
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(query).fetchall()


def copy_warnings(root, lang, target=None, *, gone=True):
    """What a copied or moved project still looks for in its earlier folder.

    ``target`` is the job about to run, with those which run after it, or the
    file of one which is read from where it is. Without it, every job, and with
    ``gone`` also those whose file is not there.
    """
    t = strings(lang)
    found = []
    try:
        root = root.resolve()
        if not (root / ".icebrewer").is_dir():
            return found
        original = None
        for (location,) in rows(
            state_path(root, "catalog.db"),
            "SELECT metadata_location FROM iceberg_tables",
        ):
            folder, state, _ = str(location).rpartition("/.icebrewer/")
            folder = Path(folder.removeprefix("file://"))
            if not state:
                continue
            if not (folder / ".icebrewer").is_dir():
                found.append(t["movedProject"].format(folder=folder))
                break
            if another_project(folder, root):
                original = folder
                found.append(t["copyProject"].format(folder=original))
                break
        if isinstance(target, Path):
            return found
        registered = {
            key: (Path(path), version)
            for key, path, version in rows(
                state_path(root, "jobs.db"), "SELECT id, path, version FROM jobs"
            )
        }
        wanted = set(registered) if target is None else {target}
        while more := {
            key
            for key, (_, version) in registered.items()
            if key not in wanted and set(parse(version).get("after", [])) & wanted
        }:
            wanted |= more
        for key in sorted(wanted & set(registered)):
            path = registered[key][0]
            if target is None and not path.is_file():
                # The editor has nothing to show for it. A run does not care.
                if gone:
                    found.append(t["jobFileGone"].format(job=key, file=path))
                continue
            if path.resolve().is_relative_to(root):
                continue
            for folder in path.parents:
                if not another_project(folder, root):
                    continue
                local = root / path.relative_to(folder)
                if local.is_file():
                    found.append(
                        t["copyJob"].format(job=key, file=path)
                        + " "
                        + t["copyApply"].format(file=local)
                    )
                elif folder == original:
                    found.append(t["copyJob"].format(job=key, file=path))
                break
    except (OSError, ValueError, sqlite3.Error):
        return found  # A warning stops nothing. The command says what is wrong.
    return found


def lookup(root, name):
    with database(root) as db:
        item = definitions(db).get(name)
        require(item, f"Unknown job {name}")
        return item


def called(root, job):
    """shown_name of a job of which only the ID is at hand."""
    if not job.startswith("job_") or not (root / ".icebrewer" / "jobs.db").exists():
        return job
    with database(root) as db:
        item = definitions(db).get(job)
    if not item:
        return job
    title = None
    with suppress(Exception):
        title = parse(item["version"]).get("name")
    return shown_name(job, item["path"], title if job.startswith("job_") else None)


def file_id(root, path):
    with database(root) as db:
        for k, item in definitions(db).items():
            if item["path"] == str(path.resolve()):
                return k
    from .project_files import job_id

    return job_id(path)


def left_to_an_id(root, path):
    """What a run of this file leaves out which a run of its job would bring:
    the ID, how many jobs, and whether the file differs from the applied one."""
    name = file_id(root, path)
    with database(root) as db:
        registered = definitions(db)
    item = registered.get(name)
    if not item or item["path"] != str(path.resolve()):
        return None
    if waiting := reached(graph(registered), name):
        return name, len(waiting), utf8_text(path) != item["version"]


def date_unused(root, target, date, *, downstream=True):
    """Whether a chosen date changes nothing: neither this job nor, in a run of
    its ID, one which follows it asks for the date."""
    if date is None:
        return False
    try:
        if isinstance(target, Path):
            texts = [utf8_text(target.resolve())]
        else:
            with database(root) as db:
                registered = definitions(db)
            names = [target]
            if downstream:
                names += reached(graph(registered), target)
            texts = [registered[k]["version"] for k in names]
        docs = [compile_graph(parse(text)) for text in texts]
    except (KeyError, OSError, ValueError):
        return False  # The run says what is wrong.
    # A job without run_date refuses a date, which says more.
    return bool(docs[0]["run_date"]) and not any(
        doc["run_date"] and run_date.read_by(doc["steps"]) for doc in docs
    )


def checked_graph(jobs, name, late=()):
    """``late`` are the jobs which are not registered yet, but may be soon."""
    deps = graph(jobs)
    for parent in deps[name]:
        require(
            parent in jobs or parent in late,
            f"Unknown job {parent} in after. Apply the file of {parent} first",
        )
    try:
        list(TopologicalSorter(deps).static_order())
    except CycleError as exc:
        raise ValueError("Job cycle: " + " -> ".join(exc.args[1])) from exc
    return deps


def awaited(root, item):
    """Of the jobs after which this one runs, those which wait or run now, and
    those which nobody knows. A file of the jobs page is registered when its run
    has succeeded, under the lock of its job."""
    root = Path(root).resolve()
    parents = [k for k in parse(item["version"]).get("after", []) if k != item["id"]]

    def unknown():
        with database(root) as db:
            known = definitions(db)
        return [k for k in parents if k not in known], item["id"] in known

    if not parents:
        return [], []
    new, registered = unknown()
    with turns.book() as entries:
        # An ended job of a run which goes on is not waited for.
        going = {
            e["job"] for e in entries if e["state"] != "after" and turns.of(e, root)
        }
    # A registered job is run by those before it, which would wait for this run.
    late = [
        k
        for k in parents
        if (k in new or not registered) and k in going or k in new and locked(root, k)
    ]
    # What has ended since is registered now.
    return late, [k for k in unknown()[0] if k not in late]


def locked(root, name):
    path = state_path(root, "locks", identifier(name) + ".lock")
    try:
        with path.open(encoding="utf-8") as handle, unlocking(handle):
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def follow(root, item, turn, chain=None, tell=None):
    """Wait for the jobs before this one. Returns those which did not succeed."""
    late, _ = awaited(root, item)
    if late:
        turn.follow(lambda: awaited(root, item)[0], chain and chain.deadline, tell)
    return awaited(root, item)[1]


def needs(parent):
    return ValueError(
        f"Job {parent} has to succeed first and did not. Run it before this one"
    )


def apply(
    root,
    path,
    name=None,
    text=None,
    *,
    validate=True,
    commit_editor=None,
    defer_update=False,
    date=None,
    on_replace=None,
    line=None,
    around=nullcontext,
    late=(),
    on_stranded=None,
):
    """Register ``path``. ``on_replace`` is told the ID and the other file when
    the ID was registered for a file which is still there. With ``line``, the
    options of a turn, what is calculated waits for its memory as a run does.
    Otherwise it is done inside of ``around``. A job after one of ``late`` is
    not registered yet, as with ``defer_update``. ``on_stranded`` is told each
    job which now can never start by itself, and what it waits for."""
    path = path.resolve()
    if name is None:
        # The stem, as before. A name which is no ID, such as 매출.yaml, gets
        # the ID which run and the editor give the file.
        from .project_files import job_id

        stem = path.stem
        name = stem if job_id(path) == stem else file_id(root, path)
    name = identifier(name)
    from_file = text is None
    if from_file:
        text = utf8_text(path)
    doc = compile_graph(parse(text))
    engine.order(doc["steps"])
    item = dict(id=name, path=str(path), version=text)
    with lock(root, name), database(root) as db:
        jobs = definitions(db)
        jobs[name] = item
        for parent in awaited(root, item)[0]:
            require(
                parent in jobs or parent in late,
                f"Job {parent} is registered when its run has succeeded. Try again then",
            )
        deps = checked_graph(jobs, name, late)
        # A downstream job may reference a table its parent has yet to create.
        known = [dep for dep in deps[name] if dep in jobs]
        produced = {
            table
            for dep in known
            for table in parse(jobs[dep]["version"]).get("serve", {})
        }
        for dep in known:
            for source in parse(jobs[dep]["version"]).get("collect", {}).values():
                if isinstance(source, dict) and source.get("save_raw"):
                    produced.add(source["save_raw"])
        try:
            # Run evaluates the saved graph immediately under its own monitor.
            # Save and standalone apply still validate inputs before registering.
            if validate:
                from . import memory

                def calculate():
                    with (
                        connections.project(root),
                        memory.monitor(root, job=True),
                        run_date.bound(doc["run_date"], date),
                    ):
                        engine.execute(
                            doc, path.parent, validate=True, catalog_root=root
                        )

                if line is None:
                    with around():
                        calculate()
                else:
                    in_turn(root, item, calculate, **line)
        except ValueError as exc:
            from pyiceberg.exceptions import NoSuchTableError

            step = doc["steps"].get(str(exc).partition(":")[0], {})
            # The file of one day need not be there when the job is saved.
            if not waiting_for_file(step, exc) and (
                not isinstance(exc.__cause__, NoSuchTableError)
                or step.get("table") not in produced
            ):
                raise
        if from_file and utf8_text(path) != text:
            raise Changed()
        # The write lock only now. Validating can take minutes, and every run
        # in the project writes its history here. Other jobs may have changed
        # meanwhile, so check the graph again.
        db.execute("BEGIN IMMEDIATE")
        jobs = definitions(db)
        prior = jobs.get(name)
        jobs[name] = item
        deps = checked_graph(jobs, name, late)
        if on_stranded:
            for waiting, parents in stranded(deps, name):
                # One which waits for a job still to come may yet start.
                if set(parents) <= set(jobs):
                    on_stranded(waiting, parents)
        if commit_editor:
            commit_editor(prior)
        # With no previous definition, register even the first attempt so
        # failures and interrupted runs are visible in Jobs.
        if late or prior and defer_update:
            return "deferred"
        if prior == item:
            return "unchanged"
        keep_replaced(root, db, prior, text)
        db.execute(
            "INSERT OR REPLACE INTO jobs VALUES (?,?,?)", (name, str(path), text)
        )
        if on_replace and prior and prior["path"] != str(path):
            old = Path(prior["path"])
            # Not a file which moved away, or this one spelled another way.
            if old.exists() and not old.samefile(path):
                on_replace(name, prior["path"])
        return "updated" if prior else "created"


def check(root, item):
    """Refuse a job which could not be registered, without reading its data."""
    engine.order(compile_graph(parse(item["version"]))["steps"])
    late, _ = awaited(root, item)
    with database(root) as db:
        jobs = definitions(db)
    checked_graph({**jobs, item["id"]: item}, item["id"], late)


def in_turn(root, item, work, tell=None, source=None, turn=None):
    """Do the calculation of a registration with a place in the line."""
    from . import memory

    name = item["id"]
    called = turns.title(item["version"], shown_name(name, item["path"]))
    with (
        nullcontext(turn)
        if turn
        else turns.take(root, name, called, source=source, checks=True)
    ) as turn:
        turn.start(None, tell)
        token = turns.active.set(turn)
        try:
            try:
                return work()
            except ValueError as exc:
                # It did not get all the memory it may have, as in ``execute_one``.
                short = isinstance(exc.__cause__, memory.LimitExceeded)
                if not (short and turn.could_have_more()):
                    raise
                memory.release(exc)
            turn.give_back(whole=True)
            turn.start(None, tell)
            return work()
        finally:
            turns.active.reset(token)


def register(root, target, *, candidate, expected, on_wait=None, source=None):
    """Register a file of the jobs page, if it still is what the page showed.
    Returns the jobs which now can never start by themselves, as ``apply``
    tells them."""

    def unchanged(prior):
        path = Path(candidate["path"])
        if (
            applied(prior) != expected
            or path.is_symlink()
            or content(path) != candidate["version"].encode()
        ):
            raise Changed("stateChanged")

    called = turns.title(
        candidate["version"], shown_name(target, candidate.get("path"))
    )
    with turns.take(root, target, called, source=source, checks=True) as turn:
        if missing := follow(root, candidate, turn, tell=on_wait):
            raise needs(missing[0])
        never = []
        apply(
            root,
            Path(candidate["path"]),
            target,
            candidate["version"],
            commit_editor=unchanged,
            line=dict(tell=on_wait, turn=turn),
            on_stranded=lambda *found: never.append(found),
        )
        from . import job_history

        job_history.saved(root, target, Path(candidate["path"]))
        return never


def waiting_for_file(step, exc):
    return (
        step.get("type") == "file"
        and run_date.PATH.search(step.get("path", ""))
        and "No files match" in str(exc)
    )


def history_error(step, error, rule, checks=(), differ=None):
    """What history keeps. A missing dated file is named with its day, since
    both come from the job itself. Anything else is one of the sentences of
    ``reasons``, or only a category."""
    if rule and waiting_for_file(step, error):
        if found := re.search(
            r"No files match (.+?)(?: \(Raw tables saved: .*)?$", error
        ):
            name = re.split(r"[/\\]", found[1])[-1]
            return f"No file for run date {rule[1]}: {name}"
    if holding.own(error):
        return error
    # Some sentences of safe_error are kept as they are.
    category = safe_error(error)
    if category.startswith(
        ("Expected at least", "Database read", "CSV line", "CSV header only")
    ):
        return category
    return reasons.reason(step, error, checks, differ) or category


STORED_DATE = f"json_extract(sources, '$.\"{recovery.KEY}\".run_date')"
HANDED_DATE = f"json_extract(sources, '$.\"{recovery.KEY}\".handed_date')"


def loaded_date(root, name, day):
    """The run of this job which last loaded the date, else the last to try."""
    if not state_path(root, "jobs.db").exists():
        return None
    with database(root) as db:
        row = db.execute(
            f"SELECT started, status FROM runs WHERE job=? AND {STORED_DATE}=?"
            " ORDER BY status IN ('success','partial') DESC, rowid DESC LIMIT 1",
            (name, day),
        ).fetchone()
    return dict(date=day, at=row["started"], status=row["status"]) if row else None


def run_days(root, run_ids):
    """The stored run date of each of these runs that has one.

    Keyed by (run ID, job), and by (run ID, None) for a snapshot which names
    no job.
    """
    ids = sorted(i for i in run_ids if i)
    if not ids or not state_path(root, "jobs.db").exists():
        return {}
    marks = ",".join("?" * len(ids))
    with database(root) as db:
        rows = db.execute(
            f"SELECT run_id, {STORED_DATE} AS day,"
            f" json_extract(sources, '$.\"{recovery.KEY}\".job_file') AS job"
            f" FROM runs WHERE run_id IN ({marks})",
            ids,
        ).fetchall()
    return {
        (r["run_id"], job): r["day"]
        for r in rows
        if r["day"]
        for job in (r["job"], None)
    }


def notify_not_started(root, target, date=None):
    """Send the failure of a run which could not begin. What keeps the job from
    being read is left to the error of the command."""
    with suppress(Exception):
        name = file_id(root, target) if isinstance(target, Path) else target
        text = (
            utf8_text(target.resolve())
            if isinstance(target, Path)
            else lookup(root, name)["version"]
        )
        doc = compile_graph(parse(text))
        rule = doc.get("run_date")
        chain = notify.Chain()
        chain.root = root
        day = rule and (date or run_date.today(rule).isoformat())
        chain.record(name, doc, {}, day)
        chain.finish(False)


def date_info(root, name, rule, chosen=None):
    """What an editor reply says about the run date of a job."""
    if not rule:
        return None
    day = (run_date.parse_date(chosen) if chosen else run_date.today(rule)).isoformat()
    return dict(date=day, **rule, previous=loaded_date(root, name, day))


def delete(root, name, *, expected=None):
    with lock(root, name), database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        jobs = definitions(db)
        require(name in jobs, f"Unknown job {name}")
        if expected is not None and expected != applied(jobs[name]):
            raise Changed("stateChanged")

        def called(job):
            title = parse(jobs[job]["version"]).get("name")
            return shown_name(job, jobs[job]["path"], title)

        for k, parents in graph(jobs).items():
            if name in parents:
                raise ValueError(
                    f"Cannot delete {called(name)}. Job {called(k)} depends on it"
                )
        db.execute("DELETE FROM jobs WHERE id=?", (name,))
    # What was asked of the AI about it goes with it, of everybody.
    from . import ai_choices, ai_history

    path = Path(jobs[name]["path"]).resolve()
    ai_history.forget(root, ai_choices.job_key(Path(root).resolve(), path))


def stop_said(state):
    """What is said of a run which somebody stopped: the tables which it had
    loaded before."""
    if not state.get("stopped"):
        return {}
    return dict(
        stopped=True,
        stopped_loaded=[state["targets"][k] for k in state["loaded"]],
    )


def name_interruption(steps):
    """A stop between two steps finds none running. Name the next one, so that
    history can say where the run was interrupted."""
    if any(step.get("status") == "failed" for step in steps.values()):
        return
    for step in steps.values():
        if step.get("status") == "waiting" and not step.get("outcome"):
            step.update(
                status="failed",
                error="Interrupted",
                failure_code="interrupted",
            )
            return


def recover(db, name, root):
    for row in db.execute(
        "SELECT rowid,run_id,steps,sources FROM runs WHERE job=? AND status='running'",
        (name,),
    ):
        sources = json.loads(row["sources"])
        state = sources.get(recovery.KEY)
        steps = json.loads(row["steps"])
        status = "interrupted"
        if state:
            from .preview import readonly

            try:
                with connections.project(root):
                    if cat := readonly(root):
                        recovery.reconcile(cat, state, row["run_id"])
            except Exception:
                # The process may have died after the swap but before the
                # journal write. Resume checks the catalog again under lock.
                state["uncertain"] = [
                    k
                    for k in state["targets"]
                    if k not in state["loaded"]
                    and steps.get(k, {}).get("status") == "running"
                ]
            status = "partial" if state["loaded"] else "failed"
            for key, step in steps.items():
                if step.get("status") == "running":
                    if key in state["loaded"]:
                        step.update(
                            status="done",
                            committed=state["loaded"][key],
                            **state.get("changes", {}).get(state["targets"][key], {}),
                        )
                    else:
                        step.update(
                            status="failed",
                            error="Interrupted",
                            failure_code="interrupted",
                        )
            name_interruption(steps)
            state["interrupted"] = True
            state.pop("retry", None)
            for step in steps.values():
                if step.get("status") == "waiting":
                    step.update(status="skipped")
        db.execute(
            "UPDATE runs SET status=?,steps=?,sources=? WHERE rowid=?",
            (status, json.dumps(steps), json.dumps(sources), row["rowid"]),
        )


def applied(item):
    return (
        sha256((item["path"] + "\0" + item["version"]).encode()).hexdigest()
        if item
        else "missing"
    )


def keep_replaced(root, db, prior, text):
    """A run from before contents were kept is still explained by the text
    which is registered, until that is replaced."""
    if not prior or prior["version"] == text:
        return
    ran = db.execute(
        "SELECT 1 FROM runs WHERE job=? AND revision=?",
        (prior["id"], revision(prior["version"])),
    ).fetchone()
    if ran:
        job_versions.keep(root, prior["version"])


def stored_day(doc, state):
    """Bind the date and time zone a run started with."""
    rule, day = doc.get("run_date"), state.get("run_date")
    if not rule or not day:
        return run_date.bound(None)
    zone = state.get("run_timezone", rule["timezone"])
    return run_date.bound(dict(rule, timezone=zone), day)


def zone_changed(doc, state):
    """Whether the job's time zone differs from the one a run started with.

    The stored date names another day in another zone.
    """
    rule, zone = doc.get("run_date"), state.get("run_timezone")
    return bool(rule and zone and rule["timezone"] != zone)


def loaded_appends(state, steps):
    """Match publication receipts to the write modes at the time of the run."""
    targets = state.get("append_targets")
    if targets is None:  # Older receipts only kept the target names.
        targets = append_targets(steps)
    return [
        state["targets"][k]
        for k in [*state.get("loaded", ()), *state.get("uncertain", [])]
        if state["targets"][k] in targets
    ]


def append_targets(steps):
    return [
        s["table"]
        for s in steps.values()
        if s["type"] == "load" and s["mode"] == "append"
    ]


def logs(root, name, run_id=None, *, latest=False, editor_steps=None, editor_path=None):
    with database(root) as db:
        if db.execute(
            "SELECT 1 FROM runs WHERE job=? AND status='running'", (name,)
        ).fetchone():
            try:
                with lock(root, name):
                    recover(db, name, root)
                    # Reading the history below can hash large sources. Runs
                    # must not wait for that to write.
                    db.commit()
            except RuntimeError:
                pass
        cols = "rowid,job,run_id,started,status,duration,memory,steps,sources"
        newest = db.execute(
            "SELECT max(rowid) FROM runs WHERE job=?", (name,)
        ).fetchone()[0]
        if latest:
            cols += ",revision"
        query = f"SELECT {cols} FROM runs WHERE job=?"
        if run_id:
            query += " AND run_id=?"
        query += " ORDER BY rowid DESC"
        if latest or run_id:
            query += " LIMIT 1"
        rows = db.execute(query, (name, run_id) if run_id else (name,))

        missed = schedule_state.read(root).get("missed", {}).get(name, [])

        def summary(row):
            r = dict(row)
            r["memory"] = json.loads(r["memory"]) if r["memory"] else None
            raw = r.pop("steps")
            sources = json.loads(r.pop("sources"))
            state = sources.pop(recovery.KEY, None)
            held = sources.pop("icebrewer:not_run", None)
            if held:
                r["blocked_by"] = dict(job=held["job"], name=held["name"])
                if held.get("held"):
                    r["blocked_by"]["held"] = True
            if state:
                if attempts := state.get("attempts"):
                    # Who began each is told by the page of the run, not here.
                    r["attempts"] = [
                        {k: v for k, v in a.items() if k != "began"} for a in attempts
                    ]
                if state.get("night") or (held or {}).get("night"):
                    r["night"] = True
                if state.get("run_date"):
                    r["run_date"] = state["run_date"]
                r.update(scheduled_said(r, state, missed))
            elif (held or {}).get("night"):
                r["night"] = True
            older = r.pop("rowid") != newest
            # The peak may fall into a check, whose key nobody wrote into the job.
            if raw and (peak := (r["memory"] or {}).get("peak_step")):
                recorded = json.loads(raw)
                for k, table in (state["targets"] if state else {}).items():
                    if k in recorded:
                        recorded[k].setdefault("table", table)
                if (called := step_names(recorded).get(peak, peak)) != peak:
                    r["memory"]["peak_name"] = called
            scheduled = "scheduled" in r
            # The ID which the printed DAG file gives its runs.
            if str(r.get("run_id", "")).startswith("af-"):
                r["airflow"] = True
            r.update(
                tables_loaded=len(state.get("loaded", ())) if state else 0,
                tables_total=len(state.get("targets", ())) if state else 0,
            )
            if r["status"] == "running" and state and state.get("retry"):
                r["retry"] = state["retry"]
            reason = None
            on_hold = r["status"] == "held" and state and state.get("held")
            if on_hold:
                r["held"] = state["held"]
                if state.get("refused"):
                    r["held_refused"] = state["refused"]
            if state and state.get("accepted"):
                r["accepted"] = state["accepted"]
            failed = r["status"] in ("failed", "partial", "interrupted")
            if failed and state:
                r["loaded_appends"] = loaded_appends(state, editor_steps or {})
                if r["status"] == "partial" and r["tables_loaded"] == r["tables_total"]:
                    r["published_tables"] = [
                        state["targets"][k] for k in state["loaded"]
                    ]
                if state.get("uncertain"):
                    r["needs_reconciliation"] = [
                        state["targets"][k] for k in state["uncertain"]
                    ]
                r.update(stop_said(state))
            if failed or on_hold:
                reason = "newer_run" if older else recovery.reason(root, state)
                if not reason:
                    item = db.execute(
                        "SELECT path,version FROM jobs WHERE id=?", (name,)
                    ).fetchone()
                    path = Path(item["path"]) if item else root / (name + ".yaml")
                    try:
                        document = compile_graph(
                            parse(
                                path.read_text(encoding="utf-8")
                                if path.exists()
                                else item["version"]
                                if item
                                else ""
                            )
                        )
                        graph = document["steps"]
                        if zone_changed(document, state):
                            reason = "timezone_changed"
                        with connections.project(root), stored_day(document, state):
                            if reason:
                                pass
                            elif item and state.get("job_file") != recovery.job_file(
                                root, path
                            ):
                                reason = "source_changed"
                            else:
                                reason = recovery.reason(
                                    root, state, graph, path.parent
                                )
                    except (OSError, ValueError):
                        pass
            if on_hold:
                why = reason
                if not why and "replay" in state:
                    # Said before the press: a table loaded since stays as it is.
                    try:
                        with connections.project(root):
                            holding.refuse(
                                engine.storage.catalog(root),
                                state["replay"],
                                r["run_id"],
                            )
                    except ValueError:
                        why = "table_moved"
                    except Exception:
                        pass  # The catalog cannot be asked now. The press will.
                r["accept"] = dict(available=not why, reason=why)
            if failed and state and editor_path and reason in (None, "source_changed"):
                here = recovery.job_file(root, editor_path)
                if state.get("job_file") not in (None, here):
                    reason = "different_file"
            refused = bool(state and state.get("no_resume"))
            r["resume"] = dict(
                available=failed and not reason and not refused, reason=reason
            )
            errors = {s.get("error") for s in json.loads(raw or "{}").values()}
            # A stop after the last step leaves no step to carry the reason.
            errors -= {None}
            r["interrupted"] = failed and (
                errors == {"Interrupted"}
                or not errors
                and bool(state and state.get("interrupted"))
            )
            if raw and any(s.get("more") for s in json.loads(raw).values()):
                r["more"] = True
            if raw and (
                run_id or latest or editor_steps is not None or r["status"] == "running"
            ):
                r["steps"] = json.loads(raw)
                for k, step in r["steps"].items():
                    # A run which succeeded has no step it never reached. Older
                    # records, and runs with no new files, do not mark these.
                    if r["status"] == "success" and step.get("status") == "skipped":
                        step["outcome"] = step.get("outcome") or "already_loaded"
                    if state and k in state["targets"]:
                        step.setdefault("table", state["targets"][k])
                    if step.get("committed") is not None and "inserted" in step.get(
                        "account", {}
                    ):
                        account = step["account"]
                        step.update(
                            added=account["inserted"],
                            updated=account["updated"],
                            deleted=account["deleted"],
                        )
                if editor_steps is not None and not (
                    run_id or latest or r["status"] == "running"
                ):
                    r["tables"] = [
                        {
                            k: s[k]
                            for k in (
                                "table",
                                "rows",
                                "added",
                                "updated",
                                "deleted",
                                "replaced",
                                "more",
                                "status",
                                "outcome",
                            )
                            if k in s
                        }
                        for s in r.pop("steps").values()
                        if s.get("table")
                    ]
            if run_id:
                r["sources"] = sources
            if r["status"] == "running":
                seconds = (
                    datetime.now(timezone.utc) - datetime.fromisoformat(r["started"])
                ).total_seconds()
                steps = r["steps"]
                current = next(
                    (k for k, v in steps.items() if v.get("status") == "running"), None
                )
                for value in steps.values():
                    # History written before this, and a run which was
                    # killed, hold running steps without a start.
                    if value.get("status") == "running" and value.get("started"):
                        value["duration"] = (
                            datetime.now(timezone.utc)
                            - datetime.fromisoformat(value["started"])
                        ).total_seconds()
                r.update(
                    current=current,
                    duration=max(seconds, r["duration"]),
                    completed=sum(
                        v.get("status") in ("success", "done", "skipped")
                        for v in steps.values()
                    ),
                    total=len(steps),
                )
            elif r["status"] == "interrupted" and "steps" in r:
                for step in r["steps"].values():
                    if step.get("status") == "running":
                        step["status"] = "interrupted"
            if scheduled and quiet_run(r["status"], raw):
                r["quiet"] = dict(runs=1, first=r["scheduled"], last=r["scheduled"])
            return r

        if run_id:
            row = rows.fetchone()
            if not row:
                raise ValueError(f"Unknown run {run_id} for {name}")
            return summary(row)
        return folded([summary(r) for r in rows])


def wrote(step):
    """Whether a load changed its table, or for one which is not of a collect
    step, holds rows. Of a collect step the record also says what the table
    holds, which says nothing about this run."""
    return step.get("rows") if "table_rows" in step else step.get("committed")


def quiet_run(status, steps):
    """Whether a run changed no table and has nothing to say."""
    return status == "success" and not any(
        wrote(step)
        or step.get("account", {}).get("warnings")
        or step.get("error")
        for step in json.loads(steps or "{}").values()
    )


def folded(records):
    """Scheduled runs which found nothing, one after another, as one line: the
    newest of them, with how many they are."""
    found = []
    for record in records:
        if found and "quiet" in record and "quiet" in found[-1]:
            line = found[-1]["quiet"]
            line["runs"] += 1
            line["first"] = record["scheduled"]
            continue
        found.append(record)
    return found


def scheduled_said(run, state, missed):
    """What history adds to a run which a schedule started, or which loaded a
    date that the schedule had missed."""
    if due := state.get("scheduled"):
        first = (state.get("attempts") or [run])[0]["started"]
        late = datetime.fromisoformat(first) - datetime.fromisoformat(due) > LATE
        return dict(scheduled=due, late=True) if late else dict(scheduled=due)
    if run["status"] == "success" and state.get("run_date") in missed:
        return dict(filled=True)
    return {}


def last_load(root, name, targets):
    """Find the last successful publication, skipping retries and equal upserts."""
    with database(root) as db:
        for row in db.execute(
            "SELECT started, steps, revision FROM runs WHERE job=? AND status='success' ORDER BY rowid DESC",
            (name,),
        ):
            steps = json.loads(row["steps"])
            for key, title in targets.items():
                step = steps.get(key, {})
                line = step.get("lineage", [])
                if (
                    step.get("status") in ("success", "done")
                    and step.get("outcome") != "unchanged"
                    and step.get("committed") is not None
                    and line
                    and line[-1]["title"] == title
                    and any(step["account"].get("inputs", {}).values())
                ):
                    return {
                        "started": row["started"],
                        "steps": steps,
                        "revision": row["revision"],
                    }
    return None


def behind(root, name):
    """The jobs of the chain of ``name`` whose file is no longer what was
    applied, so that a run by ID reads an older definition."""
    if not state_path(root, "jobs.db").exists():
        return []
    with database(root) as db:
        jobs = definitions(db)
    if name not in jobs:
        return []
    found = []
    # What is wrong with a file or a chain is said by the run.
    with suppress(Exception):
        for job in [name, *chained(graph(jobs), {name})]:
            with suppress(OSError, ValueError):
                if utf8_text(Path(jobs[job]["path"])) != jobs[job]["version"]:
                    found.append(job)
    return found


def listing(root):
    with database(root) as db:
        jobs = definitions(db)
    deps = graph(jobs)
    result = []
    for name, item in jobs.items():
        try:
            changed = utf8_text(Path(item["path"])) != item["version"]
        except (OSError, ValueError):
            changed = True
        last = next(iter(logs(root, name, latest=True)), None)
        if last:
            last.pop("revision")
            if last["status"] != "running":
                last.pop("steps", None)
        document = parse(item["version"])
        rule = document.get("run_date")
        dated = {}
        if rule:
            with suppress(ValueError):
                dated["run_date"] = date_info(root, name, run_date.parse(rule))
        result.append(
            dict(
                **dated,
                id=name,
                name=shown_name(
                    name, item["path"], parse(item["version"]).get("name")
                ),
                changed=changed,
                last=last,
                next=runs_next(deps, name),
            )
        )
    return result


def changes(value):
    result = {"table": value["table"]} if "table" in value else {}
    if value.get("committed") is not None or value.get("outcome") == "no_new_files":
        result.update(
            {k: value[k] for k in ("added", "updated", "deleted") if k in value}
        )
    return result


def safe_error(message):
    # Never persist arbitrary exception strings, SQL, samples or credentials.
    # Conversion messages carry one data value. Keep only the category, and
    # look at them first so a value cannot pose as another diagnostic.
    for category in ("Cannot convert value", "Required column"):
        if category in message:
            return category
    # A stop signal, not a fault of the step.
    if message == "Interrupted":
        return message
    # A refused replace_date names dates and counts. Its example row does not.
    if match := re.fullmatch(
        r"((?:No incoming rows for|[0-9]+ incoming rows are not on) [0-9-]{10})"
        r"(?:, for example .*)?\. Nothing was replaced",
        message,
        re.S,
    ):
        return match[1] + ". Nothing was replaced"
    if engine.database.localized_failure(message):
        return message
    if match := re.fullmatch(r"Job ([\w-]+) has to succeed first .+", message):
        return str(needs(match[1]))
    if re.fullmatch(r"Expected at least [0-9]+ rows, found [0-9]+", message):
        return message
    if match := re.search(r"CSV header only\. Add rows or set types: for .+", message):
        return match[0]
    if match := re.search(r"CSV line ([0-9]+) has ", message):
        return "CSV line " + match[1]
    # The sentence is ours and holds only the folder, which is what to fix.
    if match := re.match(
        r"Cannot read the folder .+?\. Check its permissions", message
    ):
        return match[0]
    # It names columns of the job's header setting, not of the file.
    if match := re.search(
        r"Stopped because the (?:header has no column|first [0-9]+ lines have no header)"
        r".+\. Choose the header again in the file step",
        message,
        re.S,
    ):
        return match[0]
    said = calculation.errors()
    if said.schema + said.no_field in message:
        return "Unknown column"
    for expression in (
        "Duplicate key",
        "Null key",
        "Unknown column",
        "Publication conflict",
        "Table already exists",
        "missing input",
        "Expected at least",
        "Incompatible join key types",
    ):
        if expression in message:
            return expression
    return "Step failed"


def mark_checks(steps, results):
    """A check step is named by no one in the job. Keep the table it guards."""
    for step in steps.values():
        if step["type"] == "load" and (parent := step["inputs"][0]) in results:
            if steps.get(parent, {}).get("type") == "check":
                results[parent]["check_of"] = step["table"]


def _fingerprint(base, code):
    from . import python_step

    return python_step.fingerprint(base, code)


def step_record(step, value, rule, observed=None):
    """What history keeps of one step, while the run goes on and after it."""
    error = value.get("error")
    account = dict(value.get("account", {}))
    if "warnings" in account:
        # Column names are no data, and say what to look at.
        account["warnings"] = [
            {
                f: w[f]
                for f in (
                    *("kind", "columns", "table", "rows", "snapshot", "step"),
                    *("date", "job", "twice"),
                )
                if f in w
            }
            for w in account["warnings"]
        ]
    record = dict(
        account=account,
        lineage=value.get("lineage", []),
        committed=value.get("committed"),
        checks=[
            {
                key: v
                for key, v in c.items()
                if key in ("rule", "columns", "ok", "new", "existing")
                # What search found names documents and questions, no rows.
                or c["rule"] == "search"
                and key in ("top", "min", "total", "found", "failed")
            }
            for c in value.get("checks", [])
        ],
        status="failed" if error else value.get("status", "skipped"),
        outcome=value.get("outcome"),
        started=value.get("started"),
        finished=value.get("finished"),
        blocked_by=value.get("blocked_by"),
        file_counts={key: len(paths) for key, paths in value.get("files", {}).items()},
        rows=value.get("rows"),
        duration=value.get("duration", 0),
        error=history_error(
            step, error, rule, value.get("checks", ()), value.get("columns_differ")
        )
        if error
        else None,
    )
    record.update(changes(value))
    if error:
        record["failure_code"] = value.get("failure_code", "unknown")
    if value.get("stopped"):
        record["stopped"] = True
    for field in (
        # How many columns it gave, which the run history draws.
        "columns",
        "added_columns",
        "widened_columns",
        "raw",
        "raw_status",
        "raw_rows",
        "snapshot",
        "check_of",
        "missing",
        "documents",
        "replaced",
        "table_rows",
        "unreadable",
        "collect",
        "rounds",
        "more",
        "repeated",
        "position",
        "new_tables",
        "gap",
        "gets",
    ):
        if field in value:
            record[field] = value[field]
    if observed is not None:
        record["source_schema"] = observed
    return record


def unneeded_steps(steps, results):
    """A table with no new files drops the steps which lead to it. They have
    no result, though the run did not leave them behind."""
    return set().union(
        *(
            files.ancestors(steps, k)
            for k, v in results.items()
            if v.get("outcome") in ("no_new_files", "already_loaded") and k in steps
        )
    ) - set(results)


def date_guard(root, name, run_id, chain):
    """What keeps a scheduled run from appending a date which a table holds.
    A run by hand and a date which was asked for load as they always did."""
    if chain.chosen or not files.scheduled_run(run_id):
        return None

    def day_of(other):
        with database(root) as db:
            row = db.execute(
                f"SELECT {STORED_DATE} AS day FROM runs WHERE job=? AND run_id=?"
                f" ORDER BY {STORED_DATE} IS NULL, rowid LIMIT 1",
                (name, other),
            ).fetchone()
        return (row["day"] or "") if row else None

    def stored(table, day, current):
        with database(root) as db:
            rows = db.execute(
                f"SELECT run_id, sources FROM runs WHERE job=? AND {STORED_DATE}=?",
                (name, day),
            ).fetchall()
        for row in rows:
            if row["run_id"] != current and files.scheduled_run(row["run_id"]):
                state = json.loads(row["sources"])[recovery.KEY]
                if any(
                    engine.storage.name(state["targets"][k]) == ".".join(table[-2:])
                    for k in state.get("loaded", {})
                ):
                    return True
        return False

    return files.DateGuard(name, day_of, stored, chain.on_date)


def fixed_date(db, name, doc, run_id, chain, *, state=None):
    """The rule and date of this run, fixed before it reads anything.

    ``state`` is the failed run being resumed.
    """
    rule = doc["run_date"]
    root_job = name == chain.target
    if root_job and chain.chosen and not rule:
        raise ValueError(
            "The job has no run_date, so a date cannot be chosen. "
            "Add run_date: {days_ago: 1}"
        )
    if state is not None:
        stored = state.get("run_date")
        if root_job and chain.chosen and chain.chosen != stored:
            raise ValueError(
                f"This run used run date {stored}. Resume it without another date"
            )
        if zone_changed(doc, state):
            raise ValueError(run_date.ZONE_CHANGED)
        if rule and not stored:
            raise ValueError("The job gained run_date after this run. Start a new run")
        chain.handed[name] = stored or state.get("handed_date")
        if not rule:
            return None
        return dict(rule, timezone=state["run_timezone"]), stored
    # A date goes along the after edges, when the jobs waited for agree.
    if chain.only and chain.requested:
        # Run one at a time, as another tool does, they agree by the run ID.
        for parent in doc.get("after", []):
            found = db.execute(
                f"SELECT COALESCE({STORED_DATE},{HANDED_DATE}) AS day FROM runs"
                " WHERE job=? AND run_id=? AND day IS NOT NULL ORDER BY rowid LIMIT 1",
                (parent, chain.requested),
            ).fetchone()
            if found:
                chain.handed.setdefault(parent, found["day"])
    dates = {chain.handed.get(parent) for parent in doc.get("after", [])}
    inherited = dates.pop() if len(dates) == 1 else None
    if not rule:
        # A job without a rule shows no date, and hands on what it would have got.
        first = None
        if chain.requested:
            first = db.execute(
                f"SELECT {HANDED_DATE} AS day FROM runs WHERE job=? AND run_id=?"
                f" AND {HANDED_DATE} IS NOT NULL ORDER BY rowid LIMIT 1",
                (name, run_id),
            ).fetchone()
        chain.handed[name] = first["day"] if first else inherited
        return None
    chosen = chain.chosen
    if chain.requested:
        # The date of a run ID is the one it first started with.
        row = db.execute(
            f"SELECT {STORED_DATE} AS day FROM runs WHERE job=? AND run_id=?"
            f" AND {STORED_DATE} IS NOT NULL ORDER BY rowid LIMIT 1",
            (name, run_id),
        ).fetchone()
        if row:
            if chosen and chosen != row["day"]:
                raise ValueError(
                    f"Run ID {run_id} used run date {row['day']}, not {chosen}. "
                    "Use a new run ID for another date"
                )
            chosen = row["day"]
    # A run of all jobs has decided its dates before it began.
    day = (
        chosen
        or chain.days.get(name)
        or inherited
        or run_date.today(rule, chain.now).isoformat()
    )
    chain.handed[name] = day
    return rule, day


def chained(deps, done):
    """The jobs which a chain runs once these have succeeded, in order. A job
    which waits for one still to be registered is not in ``deps`` itself."""
    done, found = set(done), []
    for k in TopologicalSorter(deps).static_order():
        if k not in done and deps.get(k) and set(deps[k]) <= done:
            found.append(k)
            done.add(k)
    return found


def reached(deps, name):
    """The jobs which a run of this one alone brings along."""
    return chained(deps, {name})


def runs_next(deps, name):
    """The jobs which wait for this one and which a run of it starts."""
    found = set(reached(deps, name))
    return [k for k, parents in deps.items() if name in parents and k in found]


def followed(root, name):
    """Whether a run of this job goes on with others."""
    with database(root) as db:
        return bool(chained(graph(definitions(db)), {name}))


def stranded(deps, name):
    """Of this job and those which come after it, the ones which no run of one
    job starts: what they wait for never succeeds in the same run."""
    after = {name}
    for k in TopologicalSorter(deps).static_order():
        if after & set(deps.get(k, ())):
            after.add(k)
    every = set().union(*(reached(deps, job) for job in deps))
    return [(k, deps[k]) for k in deps if k in after and deps[k] and k not in every]


def left_out(jobs, deps, missed, failed, chain):
    """What a failure keeps from running (``missed``, in order), and which of it
    Resume of the failed job does not reach, with the run date the chain would
    have given."""
    covered = set(chained(deps, {failed}))
    handed, by_hand = dict(chain.handed), []
    for k in missed:
        doc = parse(jobs[k]["version"])
        dates = {handed.get(parent) for parent in deps[k]}
        day = dates.pop() if len(dates) == 1 else None
        if rule := doc.get("run_date"):
            with suppress(ValueError):
                rule = run_date.parse(rule)
                day = chain.chosen or day or run_date.today(rule, chain.now).isoformat()
        handed[k] = day
        if k not in covered:
            by_hand.append(dict(job=k, date=day if rule else None))
            covered |= {k, *chained(deps, {k})}
    return dict(
        failed=failed,
        jobs=missed,
        by_hand=by_hand,
        transform_only=chain.transform_only,
    )


def earlier(row, began):
    """What history keeps of a run of a row which is about to go on."""
    failed = next(
        (
            (k, v["error"])
            for k, v in json.loads(row["steps"] or "{}").items()
            if v.get("error")
        ),
        (None, None),
    )
    return dict(
        started=row["started"],
        status=row["status"],
        duration=row["duration"],
        step=failed[0],
        error=failed[1],
        **({"began": began} if began else {}),
    )


def fold_attempts(root, db, name, run_id, state):
    """A scheduled run which was ended before it was done runs again under its
    own ID. It stays one run of history, which tells of the earlier tries."""
    rows = db.execute(
        "SELECT rowid,started,status,duration,steps,sources FROM runs WHERE job=?"
        " AND run_id=? AND status NOT IN ('success','not_run','running')"
        " ORDER BY rowid",
        (name, run_id),
    ).fetchall()
    for old in rows:
        before = json.loads(old["sources"]).get(recovery.KEY, {})
        state.setdefault("attempts", []).extend(before.get("attempts", []))
        state["attempts"].append(earlier(old, before.get("began")))
        # What it kept to be resumed with is for this run no longer.
        for entry in before.get("inputs", {}).values():
            if "file" in entry:
                recovery.discard(root, entry)
        db.execute("DELETE FROM runs WHERE rowid=?", (old["rowid"],))


def drop_repeat(root, name, run_id, row, steps):
    """A run which ended and runs again, because its end was not noted, adds
    nothing and no line."""
    if any(wrote(step) for step in steps.values()):
        return
    with suppress(sqlite3.Error, StoreError), database(root) as db:
        db.execute(
            "DELETE FROM runs WHERE rowid=? AND EXISTS (SELECT 1 FROM runs"
            " WHERE job=? AND run_id=? AND status='success' AND rowid<?)",
            (row, name, run_id, row),
        )
        db.commit()


def _say_stopped(root, name):
    """Record a Stop which was pressed where the run had its row and could not
    yet record how it ended. Whoever calls holds the lock of the job, so a row
    which says running is of this run."""
    with suppress(sqlite3.Error, StoreError):
        with turns.writing(note=True), database(root) as db:
            for row in db.execute(
                "SELECT rowid,sources FROM runs WHERE job=? AND status='running'",
                (name,),
            ).fetchall():
                sources = json.loads(row["sources"])
                state = sources.setdefault(recovery.KEY, {})
                state.update(interrupted=True, stopped=True)
                db.execute(
                    "UPDATE runs SET status=?,sources=? WHERE rowid=?",
                    (
                        "partial" if state.get("loaded") else "failed",
                        json.dumps(sources),
                        row["rowid"],
                    ),
                )


def _execute_noting_stop(root, item, run_id, results, chain, turn, **more):
    try:
        return _execute(root, item, run_id, results, chain, turn, **more)
    except (SystemExit, KeyboardInterrupt, InterruptedError) as exc:
        if turn.stopped() or turns.by_hand(exc):
            _say_stopped(root, item["id"])
        raise


def execute_one(root, item, run_id, results, chain, turn):
    """Run one job with the memory of its turn."""
    try:
        return _execute_noting_stop(root, item, run_id, results, chain, turn)
    except ValueError as exc:
        # Another job had the rest of the memory, or this one never got all it
        # may have. That must not fail it, so it goes on from what it kept once
        # it can have the whole.
        report = getattr(exc, "memory", None)
        if not (report and report.get("short") and turn.could_have_more()):
            raise
        if not (hasattr(exc, "resume") and exc.resume["available"]):
            raise
        first, run_id = exc, exc.run_id
        memory.release(exc)
    noted, kept, others = chain.jobs.pop(), dict(results), len(chain.jobs)
    results.clear()
    # It has started, so the longest wait for that is over.
    chain.deadline = None
    turn.give_back(whole=True)
    try:
        return _execute_noting_stop(
            root, item, run_id, results, chain, turn, again=kept
        )
    except BaseException as exc:
        if len(chain.jobs) > others:
            raise  # It ran again, and says how that went.
        # Taken out of the line, or a file changed meanwhile. What the first try
        # did still stands.
        chain.jobs.append(noted)
        results.clear()
        results.update(kept)
        if isinstance(exc, turns.NotStarted):
            raise first from None
        if isinstance(exc, ValueError):
            vars(exc).update(vars(first))
            if str(exc) in RESUME_REASONS:
                exc.resume = dict(available=False, reason=str(exc))
        raise


def keep_first(results, first):
    """What the first try of a run did and said is part of its result."""
    for k, old in first.items():
        new = results.get(k, {})
        if (old.get("status"), new.get("outcome")) == ("done", "already_loaded"):
            results[k] = old
        elif (old.get("raw_status"), new.get("raw_status")) == ("rawSaved", "rawUsed"):
            # It was read from the raw table, which knows nothing of the file.
            new.update(raw_status="rawSaved", raw_rows=old["raw_rows"])
            notes = [*old.get("account", {}).get("warnings", []), *old.get("notes", [])]
            said = new.setdefault("account", {}).setdefault("warnings", [])
            said += [note for note in notes if note not in said]


def unchanged_job(state, steps, base):
    """Whether the steps are those which the run of ``state`` was made of."""
    return set(state["signatures"]) == set(steps) and all(
        state["signatures"][k] == recovery.signature(steps, k, base) for k in steps
    )


def read_again(db, job, run_id):
    """How often a run of this ID has been held, which its raw copies count."""
    row = db.execute(
        "SELECT status,sources FROM runs WHERE job=? AND run_id=?"
        " AND status!='not_run' ORDER BY rowid DESC LIMIT 1",
        (job, run_id),
    ).fetchone()
    if not row:
        return 0
    state = json.loads(row["sources"]).get(recovery.KEY) or {}
    return state.get("again", 0) + (row["status"] == "held")


def _execute(root, item, run_id, results, chain, turn, again=None):
    from . import memory

    name = item["id"]
    chain.current = name
    try:
        doc = compile_graph(parse(item["version"]))
    except ValueError as exc:
        failure = ValueError(f"{name}: {exc}")
        failure.steps = results
        failure.run_id = run_id
        failure.memory = None
        raise failure from exc
    # Before the row which names it, and without the lock of the history.
    if chain.scheduled and (refused := incremental.schedule_refusals(doc["steps"])):
        step, table = refused[0]
        incremental.require(
            False,
            f"only new files reach this step, so {table} can miss or repeat rows, "
            "and a scheduled run refuses this job",
            step,
        )
    definition = job_versions.keep(root, item["version"])
    if definition == "failed":
        if chain.on_unkept:
            chain.on_unkept()
            chain.on_unkept = None
    # The caller holds the lock of this job. Its memory comes last, so whoever
    # has memory never waits for a lock.
    turn.start(chain.deadline, chain.tell)
    with database(root) as live:
        started = datetime.now(timezone.utc).isoformat()
        accepting = chain.accept and name == chain.target and again is None
        held_steps = None  # Of the held run which is being loaded.
        resuming = (
            again is not None or accepting or chain.resume and name == chain.target
        )
        policy = retries.policy(doc["retry"], chain.retry)
        with live:
            recover(live, name, root)
            if resuming:
                previous = live.execute(
                    "SELECT rowid,* FROM runs WHERE job=? ORDER BY rowid DESC LIMIT 1",
                    (name,),
                ).fetchone()
                require(
                    previous, holding.ACCEPT_NONE if accepting else "No failed run to resume"
                )
                requested = chain.requested if again is None else run_id
                if requested and previous["run_id"] != requested:
                    older = live.execute(
                        "SELECT 1 FROM runs WHERE job=? AND run_id=?",
                        (name, requested),
                    ).fetchone()
                    require(older, f"Unknown run {requested} for {name}")
                    raise ValueError("newer_run")
                before = json.loads(previous["sources"]).get(recovery.KEY) or {}
                if accepting:
                    require(
                        before.get("held")
                        and previous["status"]
                        in ("held", "partial", "failed", "interrupted"),
                        holding.ACCEPT_NONE,
                    )
                    require(
                        unchanged_job(before, doc["steps"], Path(item["path"]).parent),
                        holding.ACCEPT_CHANGED,
                    )
                else:
                    require(
                        previous["status"] in ("partial", "failed", "interrupted", "held"),
                        "No failed run to resume",
                    )
                run_id = previous["run_id"]
                row = previous["rowid"]
                state = json.loads(previous["sources"]).get(recovery.KEY)
                require(state and not state.keys() <= {"night"}, "not_kept")
                state.pop("interrupted", None)
                state.pop("stopped", None)
                require(
                    state.get("job_file")
                    == recovery.job_file(root, Path(item["path"])),
                    "source_changed",
                )
                # Resume reads as the run did. It cannot become one which
                # reads no external source.
                require(
                    state["transform_only"] or not chain.transform_only,
                    "This run also read external sources. "
                    "Resume it without --transform-only",
                )
                chain.transform_only = state["transform_only"]
                chain.chose = chain.chose or bool(state.get("chosen_date"))
                if accepting:
                    require("replay" in state, holding.ACCEPT_GONE)
                    require(
                        recovery.reason(root, state) != "not_kept", holding.ACCEPT_BIG
                    )
                    with connections.project(root):
                        holding.refuse(
                            engine.storage.catalog(root), state["replay"], run_id
                        )
                    state["accepted"] = dict(at=started)
                    state.pop("refused", None)
                    # What its steps said stays, should it be refused yet.
                    held_steps = previous["steps"]
                elif previous["status"] == "held":
                    # Nothing of it was loaded, and what it read may have been
                    # put right since: all of it is read again.
                    for entry in state["inputs"].values():
                        if "file" in entry:
                            recovery.discard(root, entry)
                    state.update(inputs={}, receipts=[], created=time.time())
                    state["again"] = state.get("again", 0) + 1
                    for key in ("held", "replay", "refused"):
                        state.pop(key, None)
                rule = fixed_date(live, name, doc, run_id, chain, state=state)
            else:
                rule = fixed_date(live, name, doc, run_id, chain)
                state = recovery.create(
                    doc["steps"], chain.transform_only, Path(item["path"]).parent
                )
                state["job_file"] = recovery.job_file(root, Path(item["path"]))
                state["began"] = beginning(chain)
                state["append_targets"] = append_targets(doc["steps"])
                if chain.from_start and name == chain.target:
                    state["from_start"] = True
                # Only a job with a date rule takes a chosen date.
                if rule and (chain.chosen or chain.chose) and not chain.scheduled:
                    # Kept, for a resume does not ask for the date again.
                    state["chosen_date"] = True
                state["definition"] = definition
                if chain.requested:
                    if again_of := read_again(live, name, run_id):
                        state["again"] = again_of
                if rule:
                    state.update(run_date=rule[1], run_timezone=rule[0]["timezone"])
                elif day := chain.handed.get(name):
                    state["handed_date"] = day
                if chain.night:
                    state["night"] = True
                if chain.scheduled:
                    state["scheduled"] = chain.scheduled.isoformat()
                if chain.scheduled and chain.requested:
                    fold_attempts(root, live, name, run_id, state)
                # The row which said that the job was held back becomes the
                # first attempt of this one.
                held = live.execute(
                    "SELECT rowid,started,sources FROM runs WHERE job=? AND run_id=?"
                    " AND status='not_run'",
                    (name, run_id),
                ).fetchone()
                if held:
                    said = json.loads(held["sources"]).get("icebrewer:not_run", {})
                    state.setdefault("attempts", []).append(
                        dict(said, started=held["started"], status="not_run")
                    )
                    live.execute("DELETE FROM runs WHERE rowid=?", (held["rowid"],))
                row = live.execute(
                    "INSERT INTO runs(job,run_id,started,status,duration,steps,sources,revision) VALUES (?,?,?,'running',0,'{}',?,?)",
                    (
                        name,
                        run_id,
                        started,
                        json.dumps({recovery.KEY: state}),
                        revision(item["version"]),
                    ),
                ).lastrowid
        if not resuming:
            recovery.sweep(root, live, name)
        with (
            run_date.bound(*(rule or (None,))),
            files.settled(chain.scheduled) as unsettled,
        ):
            start = time.monotonic()

            def save():
                with database(root) as db:
                    db.execute(
                        "UPDATE runs SET sources=? WHERE rowid=?",
                        (json.dumps({recovery.KEY: state}), row),
                    )

            def keep_journal():
                return recovery.Journal(
                    root, Path(item["path"]).parent, state, save, doc["steps"]
                )

            def prepare(journal):
                with connections.project(root):
                    journal.remaining = journal.prepare(
                        engine.storage.catalog(root), run_id, results
                    )
                state["append_targets"] = append_targets(doc["steps"])

            journal = keep_journal()
            if resuming:
                prepare(journal)
                # A run which goes on only for want of memory is no new attempt.
                if again is None:
                    state.setdefault("attempts", []).append(
                        earlier(previous, state.get("began"))
                    )
                    state["began"] = beginning(chain)
                if chain.night:
                    state["night"] = True
                state["definition"] = definition
                now = revision(item["version"])
                # The row keeps one hash. What it said before stays beside it.
                if previous["revision"] and previous["revision"] != now:
                    state.setdefault("revisions", []).append(previous["revision"])
                with live:
                    live.execute(
                        "UPDATE runs SET status='running',started=?,revision=?,sources=? WHERE rowid=?",
                        (started, now, json.dumps({recovery.KEY: state}), row),
                    )

            # What the code of each step was, which the file does not say.
            codes = {
                k: dict(code_sha=found)
                for k, s in doc["steps"].items()
                if s.get("type") in ("python", "collect")
                and s.get("code")
                and (found := _fingerprint(Path(item["path"]).parent, s["code"]))
            }

            def progress(key, steps, execution_order):
                # Do not replace a signal exception already unwinding the CLI.
                if sys.exception() is None:
                    check_stop()
                plan = {}
                mark_checks(doc["steps"], results)
                unneeded = unneeded_steps(doc["steps"], results)
                for k in dict.fromkeys([*execution_order, *results, *unneeded]):
                    step = steps.get(k, doc["steps"].get(k, {}))
                    value = (
                        dict(outcome="already_loaded") if k in unneeded else results[k]
                    )
                    plan[k] = dict(
                        title=step.get("name") or step.get("table") or k,
                        **step_record(step, value, rule, observations.get(k)),
                        **codes.get(k, {}),
                    )
                    if step.get("save_raw") and not plan[k].get("raw"):
                        # The raw table to show while the step runs. What
                        # happened to it is known only when the step ends.
                        plan[k]["raw"] = step["save_raw"]
                        if chain.transform_only:
                            plan[k]["raw_status"] = "rawUsed"
                try:
                    with database(root) as db:
                        db.execute(
                            "UPDATE runs SET steps=?,duration=? WHERE rowid=?",
                            (
                                json.dumps(plan, default=str),
                                time.monotonic() - start,
                                row,
                            ),
                        )
                except (sqlite3.Error, StoreError):
                    pass

            result = {}
            observations = {}
            meter = None
            report = None
            gate = None
            status = "failed"

            def record():
                """Write how the run ended. Return what its steps said."""
                if chain.unused_date and name == chain.target:
                    for k, value in results.items():
                        if doc["steps"].get(k, {}).get("type") == "load":
                            account = value.setdefault("account", {})
                            account["unused_date"] = chain.unused_date
                mark_checks(doc["steps"], results)
                unneeded = unneeded_steps(doc["steps"], results)
                steps = {}
                for k in dict.fromkeys([*doc.get("steps", {}), *results]):
                    value = results.get(k, {})
                    if k in unneeded:
                        value = dict(outcome="already_loaded")
                    steps[k] = step_record(
                        doc["steps"].get(k, {}), value, rule, observations.get(k)
                    ) | codes.get(k, {})
                if held_steps and state.get("refused") and status == "held":
                    steps = json.loads(held_steps)
                chain_steps.update(steps)
                # A Stop which comes now waits for how the run ended.
                with turns.writing(note=True), database(root) as db:
                    db.execute(
                        "UPDATE runs SET status=?,duration=?,steps=?,sources=?,memory=? WHERE rowid=?",
                        (
                            status,
                            time.monotonic() - start,
                            json.dumps(steps, default=str),
                            json.dumps(
                                {**result.get("sources", {}), recovery.KEY: state}
                            ),
                            json.dumps(report),
                            row,
                        ),
                    )

            def settle():
                """A catalog can commit and lose the reply, or the SQLite write
                can fail. All workers have stopped before we inspect receipts."""
                for k, value in results.items():
                    if not value.pop("publishing", False):
                        continue
                    refused = "Publication conflict" in str(value.get("error"))
                    if "committed" in value:
                        state["loaded"][k] = value["committed"]
                    else:
                        try:
                            with connections.project(root):
                                recovery.reconcile(
                                    engine.storage.catalog(root), state, run_id, only=k
                                )
                        except Exception:
                            state.setdefault("uncertain", []).append(k)
                            value["outcome"] = "needs_reconciliation"
                    if k in state["loaded"]:
                        value["committed"] = state["loaded"][k]
                    # A commit which was refused and arrived all the same, or
                    # cannot be looked for, is no race which was plainly lost.
                    if refused and (
                        k in state["loaded"] or k in state.get("uncertain", [])
                    ):
                        state["arrived"] = True

            # What the last attempt made of the steps, and what it used.
            last_results = {}
            # The failed attempt which history gets once another one begins.
            # Until then it is what the row itself says.
            failed_attempt = None
            attempt_start = start

            def attempt(previous):
                nonlocal journal, meter, report, started, attempt_start, gate
                if previous is not None:
                    last_results.clear()
                    last_results.update(results)
                    results.clear()
                    journal = keep_journal()
                    try:
                        prepare(journal)
                    except Exception as exc:
                        results.clear()
                        results.update(last_results)
                        # A resume which is refused keeps the failure which
                        # led to it.
                        if retries.transient(exc):
                            raise
                        previous.transient = False
                        raise previous from previous.__cause__
                    state.setdefault("attempts", []).append(failed_attempt)
                    started = datetime.now(timezone.utc).isoformat()
                    attempt_start = time.monotonic()
                    # In one write, so that a kill leaves it once and only once.
                    with suppress(sqlite3.Error, StoreError), database(root) as db:
                        db.execute(
                            "UPDATE runs SET started=?,sources=? WHERE rowid=?",
                            (started, json.dumps({recovery.KEY: state}), row),
                        )
                    # What an earlier attempt loaded keeps what was said of it.
                    for k, value in last_results.items():
                        if k in results and value.get("committed") is not None:
                            results[k] = value
                gate = holding.Gate(
                    root,
                    name,
                    doc,
                    revision(item["version"]),
                    Path(item["path"]).parent,
                    # A date which somebody chose, or a read from the start,
                    # is not what the job usually does.
                    skip=bool(state.get("chosen_date") or state.get("from_start")),
                    replay=state["replay"] if state.get("accepted") else None,
                )
                try:
                    with (
                        connections.project(root),
                        care_lock.named(name),
                        memory.monitor(root, job=True) as meter,
                    ):
                        if again is not None:
                            meter.published += [
                                state["targets"][k] for k in state["loaded"]
                            ]
                        if chain.missing:
                            error = needs(chain.missing)
                            results[next(iter(doc["steps"]))] = dict(
                                status="failed", error=str(error)
                            )
                            raise error
                        return engine.execute(
                            doc,
                            Path(item["path"]).parent,
                            run_id,
                            date_guard=date_guard(root, name, run_id, chain),
                            results=results,
                            catalog_root=root,
                            progress=progress,
                            published_rows=chain.published,
                            transform_only=chain.transform_only,
                            from_start=state.get("from_start", False),
                            same_source=chain.same_source and name == chain.target,
                            new_tables=chain.new_tables if name == chain.target else None,
                            was=chain.was if name == chain.target else None,
                            shown=chain.shown if name == chain.target else None,
                            observations=observations,
                            journal=journal,
                            retry=resuming or previous is not None,
                            job=state["job_file"],
                            parallel=chain.parallel,
                            on_repeat=chain.on_repeat,
                            gate=gate,
                        )
                finally:
                    if meter is not None:
                        report = meter.report()
                        meter = None
                    if again:
                        keep_first(results, again)

            def pause(exc, waiting):
                """Keep the row running with what it waits for, then wait."""
                nonlocal status, failed_attempt
                settle()
                if recovery.reason(root, state):
                    return False
                key, failed = next(
                    ((k, v["error"]) for k, v in results.items() if v.get("error")),
                    (None, str(exc)),
                )
                reason = history_error(
                    doc["steps"].get(key, {}),
                    failed,
                    rule,
                    differ=results.get(key, {}).get("columns_differ"),
                )
                # Resting before it is said, so that a Stop which follows finds
                # the run in the line.
                memory.release(exc)
                turn.rest(run_id)
                state["retry"] = dict(waiting, reason=reason)
                status = "running"
                with suppress(sqlite3.Error, StoreError):
                    record()
                failed_attempt = earlier(
                    dict(
                        started=started,
                        status="partial" if state["loaded"] else "failed",
                        duration=time.monotonic() - attempt_start,
                        steps=json.dumps(chain_steps, default=str),
                    ),
                    state.get("began"),
                )
                if chain.on_retry:
                    chain.on_retry(name, waiting, str(exc))
                try:
                    go = retries.wait(
                        turn, run_id, waiting["wait"], exc, chain.tell, check_stop
                    )
                finally:
                    del state["retry"]
                    status = "failed"
                if go:
                    with suppress(sqlite3.Error, StoreError):
                        save()
                return go

            chain_steps = {}
            token = turns.active.set(turn)
            try:
                result = retries.attempts(policy, attempt, pause)
                journal.prune()
                result.update(
                    memory=report,
                    tables_loaded=len(state["loaded"]),
                    tables_total=len(state["targets"]),
                    status="success",
                )
                if rule:
                    result["run_date"] = rule[1]
                if unsettled:
                    result["files_left"] = len(unsettled)
                    left = strings("en")["scheduleLeft"]
                    print(left.format(count=len(unsettled)), file=sys.stderr)
                status = "success"
                # A success which cannot be written is reported like a
                # failure, with the tables which are loaded.
                record()
                if chain.scheduled and chain.requested:
                    drop_repeat(root, name, run_id, row, chain_steps)
                return result
            except (Exception, SystemExit, KeyboardInterrupt) as exc:
                status = "failed"
                settle()
                if state["loaded"]:
                    status = "partial"
                if isinstance(exc, holding.Held):
                    status = "held"
                    state.pop("accepted", None)
                    state["held"], state["replay"] = exc.held, gate.kept
                    chain.on_hold[name] = exc.held
                if isinstance(exc, (KeyboardInterrupt, SystemExit, InterruptedError)):
                    for k, value in results.items():
                        if value.get("status") == "running":
                            if k in state["loaded"]:
                                value.update(
                                    status="done", committed=state["loaded"][k]
                                )
                            else:
                                value.update(
                                    status="failed",
                                    error="Interrupted",
                                    failure_code="interrupted",
                                )
                    name_interruption(results)
                    state["interrupted"] = True
                    if turn.stopped() or turns.by_hand(exc):
                        # Somebody pressed Stop: nothing failed or has to be put
                        # right.
                        state["stopped"] = True
                        for value in results.values():
                            if value.get("error") == "Interrupted":
                                value["stopped"] = True
                    for value in results.values():
                        if value.get("status") == "waiting":
                            value["status"] = "skipped"
                    if not isinstance(exc, Exception):
                        exc.resume_target = name if name != chain.target else None
                        reason = recovery.reason(root, state)
                        exc.resume = dict(available=reason is None, reason=reason)
                        raise
                loc = doc.get("locations", {}).get(str(exc).partition(":")[0], name)
                saved = [
                    v["raw"]
                    for v in results.values()
                    if v.get("raw_status") == "rawSaved"
                ]
                suffix = f" (Raw tables saved: {', '.join(saved)})" if saved else ""
                text = f"{exc}{suffix}"
                if not isinstance(exc, engine.Several) and not chain.missing:
                    text = f"{loc}: {text}"
                if isinstance(exc, holding.Held):
                    failure = holding.Held(exc.held)
                    failure.transient, failure.passes = False, True
                else:
                    failure = ValueError(text)
                failure.status = status
                # What a schedule decides by, and what it says of the failure:
                # this exception takes the place of the one which knew.
                failure.needs_person = getattr(exc, "needs_person", False)
                if not isinstance(exc, holding.Held):
                    if isinstance(said := getattr(exc, "transient", None), bool):
                        failure.transient = said
                    failure.passes = not state.get("arrived") and getattr(
                        exc, "passes", retries.passes(exc)
                    )
                key, step_error = next(
                    ((k, v["error"]) for k, v in results.items() if v.get("error")),
                    (None, str(exc)),
                )
                failure.kept = (
                    str(exc)  # A table and two counts, which history may keep.
                    if isinstance(exc, holding.Held)
                    else history_error(
                        doc["steps"].get(key, {}),
                        step_error,
                        rule,
                        differ=results.get(key, {}).get("columns_differ"),
                    )
                )
                if (
                    state.get("accepted")
                    and not state["loaded"]
                    and not state.get("uncertain")
                    and not state.get("interrupted")
                    and not isinstance(exc, holding.Held)
                ):
                    # Nothing was loaded, so it is held as before, and says why.
                    status = failure.status = "held"
                    state["refused"] = holding.why(failure.kept)
                    del state["accepted"]
                failure.resume_target = name if name != chain.target else None
                reason = recovery.reason(root, state)
                failure.resume = dict(available=reason is None, reason=reason)
                if getattr(exc, "no_resume", False):
                    state["no_resume"] = True
                    failure.resume = dict(available=False, reason=None)
                failure.loaded = [state["targets"][k] for k in state["loaded"]]
                failure.appended = loaded_appends(state, doc["steps"])
                failure.needs_reconciliation = [
                    state["targets"][k] for k in state.get("uncertain", [])
                ]
                failure.total = len(state["targets"])
                failure.locations = doc.get("locations", {})
                failure.steps = results
                failure.run_id = run_id
                failure.memory = report
                if getattr(exc, "stopped_waiting", False):
                    failure.stopped_waiting = True
                if rule:
                    failure.run_date = rule[1]
                raise failure from exc
            finally:
                turns.active.reset(token)
                # A history which cannot be written must not take the place of
                # the report. The row stays running, and the next command reads
                # from the catalog what happened. After a success this is the
                # second write, and without a row nothing else is at stake.
                with suppress(sqlite3.Error, StoreError):
                    record()
                chain.record(name, doc, chain_steps, rule and rule[1])


# HTTP requests run on daemon threads. Keep the process alive while they
# finish recording their last commit and release their project locks.
_activity = Condition()
_running = 0
_stopping = False


def request_stop():
    global _stopping
    _stopping = True


def stop():
    with _activity:
        _activity.wait_for(lambda: _running == 0, timeout=5)


@contextmanager
def active_run():
    global _running
    with _activity:
        check_stop()
        if not _running:
            turns.asked_by_hand = turns.left_by_hand = False
        _running += 1
    try:
        yield
    finally:
        with _activity:
            _running -= 1
            _activity.notify_all()


def check_stop():
    if _stopping:
        raise InterruptedError("Interrupted")


# A job which waits in the line stops as one which runs does.
turns.check_stop = check_stop


@active_run()
def run(
    root,
    target,
    run_id=None,
    only=False,
    results=None,
    *,
    transform_only=False,
    resume=False,
    parallel=None,
    expected=None,
    candidate=None,
    on_wait=None,
    on_repeat=None,
    on_date=None,
    on_unused_date=None,
    on_unkept=None,
    date=None,
    stop_on_failure=False,
    retry=None,
    on_retry=None,
    wait=None,
    skip=False,
    now=None,
    source=None,
    from_start=False,
    scheduled=None,
    leave_out=(),
    hold=None,
    same_source=False,
    new_tables=None,
    was=None,
    shown=None,
    accept=False,
):
    """Run a job and those which wait for it, each in its turn.

    ``on_wait`` is told where the job is in the line for as long as it waits.
    Without it a job which another process runs is an error. ``wait`` is the
    longest time to wait in seconds, and ``skip`` leaves a job alone which
    waits already."""
    if retry is not None:
        retries.times(retry)
    if from_start and resume:
        # What it had loaded is skipped, so nothing says it would be read again.
        raise ValueError(
            "--from-start cannot be used with --resume. A resumed run reads as it "
            "first did. Run without --resume"
        )
    if accept and (resume or from_start or date is not None or transform_only):
        raise ValueError(
            "--accept loads the held run as it was read. "
            "It cannot be used with --resume, --from-start, --date or --transform-only"
        )
    if date is not None:
        date = run_date.parse_date(date).isoformat()
    if parallel is not None:
        from .memory import parallel as settings

        settings(root, value=parallel)
    # Editor counts give way until this run and the ones after it have ended.
    with memory.running():
        chain = notify.Chain()
        chain.root = root
        chain.retry = retry
        chain.on_retry = on_retry
        chain.resume = resume
        chain.accept = accept
        chain.parallel = parallel
        chain.on_repeat = on_repeat
        chain.on_date = on_date
        chain.on_unkept = on_unkept
        chain.requested = run_id
        # One instant, so that jobs which run next agree about today.
        chain.now = now or datetime.now(timezone.utc)
        chain.deadline = None if wait is None else time.monotonic() + wait
        chain.skip, chain.source, chain.tell = skip, source, on_wait
        chain.chosen = date
        chain.unused_date = None
        chain.stop_on_failure = stop_on_failure
        chain.target = file_id(root, target) if isinstance(target, Path) else target
        chain.transform_only = transform_only
        chain.from_start = from_start
        chain.scheduled, chain.hold, chain.only = scheduled, hold, only
        chain.leave_out = frozenset(leave_out)
        chain.same_source = same_source
        chain.new_tables = new_tables
        chain.was = was
        chain.shown = shown
        chain.missing = None
        if date_unused(root, target, date, downstream=not only):
            chain.unused_date = date
            if on_unused_date:
                on_unused_date(date)
        success = started = False
        try:
            # Keep the editor job locked through its downstream runs. Never hold
            # a database write transaction while executing a pipeline.
            # A Stop is obeyed while jobs run, and not while the last of them
            # is only being registered.
            with ExitStack() as held, turns.span() as whole:
                result = _run(
                    root,
                    target,
                    run_id,
                    only,
                    results,
                    chain,
                    expected,
                    candidate,
                    held,
                )
                if whole:
                    if whole.halted():
                        result["stop_asked"] = True
                    whole.end()  # No job is left which a Stop could end.
                if chain.unused_date:
                    result["unused_date"] = chain.unused_date
                if candidate:
                    with database(root) as db:
                        db.execute("BEGIN IMMEDIATE")
                        current = definitions(db)
                        if not still(current.get(target), expected, candidate):
                            raise Changed("stateChanged")
                        current[target] = candidate
                        deps = checked_graph(current, target)
                        never = [
                            (k, parents)
                            for k, parents in stranded(deps, target)
                            if set(parents) <= set(current)
                        ]
                        if never:
                            result["stranded"] = never
                        keep_replaced(
                            root, db, definitions(db).get(target), candidate["version"]
                        )
                        db.execute(
                            "INSERT OR REPLACE INTO jobs VALUES (?,?,?)",
                            (target, candidate["path"], candidate["version"]),
                        )
            success = started = True
            return result
        except ValueError as exc:
            started = True
            if accept and not isinstance(exc, (AlreadyRunning, holding.Held)):
                said = history_error({}, holding.why(str(exc)), None)
                holding.note_refusal(root, chain.target, said)
            raise
        except turns.NotStarted:
            # Nothing ran, so there is no failure to tell anyone about.
            raise
        except BaseException as exc:
            started = True
            # A Stop which a person asked for is news to nobody.
            chain.stopped = isinstance(
                exc, (InterruptedError, KeyboardInterrupt, SystemExit)
            ) and (turns.by_hand(exc) or turns.left_by_hand)
            raise
        finally:
            if started:
                chain.finish(success)


@contextmanager
def follower(root, name, text, parents, chain):
    """The turn of a job which runs after others, as ``(turn, on_wait)``."""
    days = {chain.handed.get(parent) for parent in parents}
    asks = turns.asks(
        text,
        chain.chosen or (days.pop() if len(days) == 1 else None),
        chain.now,
        transform_only=chain.transform_only,
        repeats=turns.repeated(root, name, chain.requested),
    )
    with turn_of(root, name, turns.title(text, name), chain, asks) as found:
        yield found


@contextmanager
def turn_of(root, name, called, chain, asks):
    """The place of a job in the line, and its lock."""
    with turns.take(
        root,
        name,
        called,
        source=chain.source,
        skip=chain.skip,
        asks=asks,
        night=chain.night,
    ) as turn:
        # Those which follow wait as long as it takes: their data is there.
        yield (
            turn,
            chain.tell
            and (lambda free: turn.wait_until(free, chain.deadline, chain.tell)),
        )


def still(item, expected, candidate):
    """Whether a job is registered as the page showed it, or has meanwhile been
    registered as what the page runs."""
    return applied(item) == expected or candidate is not None and item == candidate


def _run(root, target, run_id, only, results, chain, expected, candidate, held):
    from . import chains

    if run_id is None:
        run_id = uuid4().hex
    require(bool(run_id.strip()), "Expected a nonempty run id")
    if results is None:
        results = {}
    # A timer must read the definition promoted by the preceding run.
    # Release its lock before following downstream jobs.
    name = file_id(root, target) if isinstance(target, Path) else target
    if candidate:
        text = candidate["version"]
        called = turns.title(text, shown_name(name, target))
    else:
        _, called, text = turns.named(root, target) or (name, name, "")
    asks = turns.asks(
        text,
        chain.chosen,
        chain.now,
        file=isinstance(target, Path),
        only=only,
        transform_only=chain.transform_only,
        resume=chain.resume,
        repeats=turns.repeated(root, name, chain.requested),
    )
    with (
        turn_of(root, name, called, chain, asks) as (turn, on_wait),
        nullcontext() if candidate else lock(root, name, on_wait=on_wait),
    ):
        missing = ()
        if candidate:
            # Before its lock, so that it can be registered meanwhile.
            missing = follow(root, candidate, turn, chain, chain.tell)
            # Until it is registered, after the jobs which follow it.
            held.enter_context(lock(root, name, on_wait=on_wait))
        if isinstance(target, Path):
            path = target.resolve()
            item = dict(id=name, path=str(path), version=utf8_text(path))
            return execute_one(root, item, run_id, results, chain, turn)
        with database(root) as db:
            jobs = definitions(db)
        require(candidate or target in jobs, f"Unknown job {target}")
        if expected is not None and not still(jobs.get(target), expected, candidate):
            raise Changed("stateChanged")
        if candidate:
            jobs[target] = candidate
        # Its history says why it did not run.
        missing = [k for k in missing if k not in jobs]
        chain.missing = missing[0] if missing else None
        deps = checked_graph(jobs, target, missing) if candidate else graph(jobs)
        if missing:
            deps[target] = [k for k in deps[target] if k not in missing]
        failed = None
        try:
            result = execute_one(root, jobs[target], run_id, results, chain, turn)
        except turns.NotStarted:
            raise
        except Exception as exc:
            if only:
                raise
            failed = exc
    chain.deadline, chain.skip = None, False
    after = [] if only else reached(deps, target)
    after = [k for k in after if k not in chain.leave_out]
    if failed:
        exc = failed
        exc.not_run = left_out(jobs, deps, after, target, chain)
        exc.waiting = beyond(deps, {target, *after})
        # A refusal ran nothing, so nothing was held back by it.
        if hasattr(exc, "status") and not isinstance(exc, InterruptedError):
            chain.failed.append(target)
            for k in after:
                chain.held[k] = target
                chains.write_held(
                    root, k, run_id, jobs[target], item=jobs[k], night=False
                )
        raise exc
    run_id = result.get("run_id", run_id)
    done = {target}
    if only:
        return result

    def run_one(current, turn):
        result.setdefault("downstream", {})[current["id"]] = execute_one(
            root, current, run_id, {}, chain, turn
        )

    try:
        failures, skipped = chains.walk(
            root,
            jobs,
            deps,
            after,
            run_id,
            chain,
            run_one,
            done=done,
            bad={},
            stop_on_failure=chain.stop_on_failure,
        )
    except (SystemExit, KeyboardInterrupt, InterruptedError) as exc:
        # The caller ran another job, and must not take this stop for one of
        # its own steps.
        # The one which was at work, else the next: this job's own tables are in.
        k = chain.current
        if k not in after or k in done:
            k = next((x for x in after if x not in done), None)
        if k:
            exc.downstream = k
            missed = [x for x in after if x not in done and x != k]
            exc.not_run = left_out(jobs, deps, missed, k, chain)
        raise
    if failures:
        # The caller ran another job, and must not take this failure for one
        # of its own steps. The first is the one to report.
        first, exc = next(iter(failures.items()))
        exc.downstream = first
        missed = [k for k in after if chain.held.get(k) == first]
        if chain.stop_on_failure:
            missed = [k for k in after if k not in done and k != first]
        exc.not_run = left_out(jobs, deps, missed, first, chain)
        exc.also_raised = dict(failures)
        exc.also_failed = [
            dict(
                job=job,
                error=str(other),
                not_run=[k for k in after if chain.held.get(k) == job],
            )
            for job, other in failures.items()
            if job != first
        ]
        exc.waiting = beyond(deps, {target, *after})
        raise exc
    if skipped:
        for k in chained(deps, done | set(skipped)):
            skipped.setdefault(k, "not_reached")
        result["skipped_downstream"] = skipped
    # Waiting for this run and for something else: say that it did not run.
    told = result.get("skipped_downstream", {})
    if waiting := {
        k: [parent for parent in parents if parent not in done]
        for k, parents in deps.items()
        if k not in done
        and k not in told
        and set(parents) & done
        and not set(parents) <= done
    }:
        result["waiting_downstream"] = waiting
    return result


def beyond(deps, scope):
    """The jobs which wait for one of this run and for something else, so that
    they are no part of it, with what else they wait for."""
    return {
        k: [p for p in parents if p not in scope]
        for k, parents in deps.items()
        if k not in scope and set(parents) & scope
    }
