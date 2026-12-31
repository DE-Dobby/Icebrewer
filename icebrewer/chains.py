"""Running the jobs which follow one another, and all of them at once.

A failed job holds back only the jobs which need it. ``walk`` is the one loop
which runs jobs in order; ``jobs.run`` uses it for what follows one job, and
``run_all`` for every registered job.

A night is one ``run --all``. Before its first job starts, its plan (the jobs,
and the date each gets) is written to jobs.db as a row of no job, so that a
night which was killed can be resumed. The history rows of its jobs say that
they belong to it. jobs.db has no new column.
"""

import fcntl
import json
import sqlite3
import time
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from graphlib import CycleError, TopologicalSorter
from uuid import uuid4

from . import hold as holding
from . import jobs, memory, notify, run_date, turns
from . import resume as recovery
from . import retry as retries
from .pipeline import compile_graph, parse, require
from .state import StoreError, state_path, unlocking, shown_name

# The sources of a row which was held back, and of the row of a night.
HELD = "icebrewer:not_run"
NIGHT = "icebrewer:night"
FAILED = ("failed", "partial", "interrupted", "held")
# What is counted as failed. A run which was held back is never that.
BROKE = ("failed", "partial", "interrupted")
# No job can be named so, which keeps the lock file apart from those of jobs.
ALL = ".all"


class NightRunning(jobs.AlreadyRunning):
    pass


def title(item):
    """The name which the job list shows."""
    with suppress(ValueError):
        name = parse(item["version"]).get("name")
        if name is not None:
            return str(name)
    return shown_name(item["id"], item.get("path"))


def held_by(deps, order, bad, done):
    """Mark every job of ``order`` which needs a failed or held one, with the
    failed job at the root. Returns the newly marked, in order."""
    found = []
    for k in order:
        if k in bad or k in done:
            continue
        if blocker := next((p for p in deps[k] if p in bad), None):
            bad[k] = bad[blocker]
            found.append(k)
    return found


def newest(db, job, run_id=None):
    query = "SELECT rowid,* FROM runs WHERE job=?"
    values = (job,)
    if run_id is not None:
        query, values = query + " AND run_id=?", (job, run_id)
    return db.execute(query + " ORDER BY rowid DESC LIMIT 1", values).fetchone()


def write_held(root, held, run_id, because, *, item, night):
    """History of a job which did not run because ``because`` failed.

    A job which somebody else is running right now keeps that run as its
    newest. A row which says that the job ran under this run ID stays.
    """
    try:
        with jobs.lock(root, held), jobs.database(root) as db:
            jobs.recover(db, held, root)
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            prior = newest(db, held, run_id)
            if prior and prior["status"] != "not_run":
                return
            if prior:
                db.execute("DELETE FROM runs WHERE rowid=?", (prior["rowid"],))
            said = dict(job=because["id"], name=title(because))
            blocker = newest(db, because["id"], run_id)
            if blocker and blocker["status"] == "held":
                said["held"] = True  # It waits, nothing failed.
            if night:
                said["night"] = True
            db.execute(
                "INSERT INTO runs(job,run_id,started,status,duration,steps,sources,revision)"
                " VALUES (?,?,?,'not_run',0,'{}',?,?)",
                (
                    held,
                    run_id,
                    datetime.now(timezone.utc).isoformat(),
                    json.dumps({HELD: said}),
                    jobs.revision(item["version"]),
                ),
            )
    except jobs.AlreadyRunning:
        return
    except (sqlite3.Error, StoreError):
        # What failed is said by the run. A missing row is read as not run.
        return


def write_unstarted(root, item, run_id, night):
    """A failed row for a job which failed before it could write one."""
    state = dict(night=True) if night else {}
    with suppress(sqlite3.Error, StoreError), jobs.database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        prior = newest(db, item["id"], run_id)
        if prior and prior["status"] != "not_run":
            return
        if prior:
            db.execute("DELETE FROM runs WHERE rowid=?", (prior["rowid"],))
        db.execute(
            "INSERT INTO runs(job,run_id,started,status,duration,steps,sources,revision)"
            " VALUES (?,?,?,'failed',0,'{}',?,?)",
            (
                item["id"],
                run_id,
                datetime.now(timezone.utc).isoformat(),
                json.dumps({recovery.KEY: state} if state else {}),
                jobs.revision(item["version"]),
            ),
        )


def walk(
    root,
    definitions,
    deps,
    order,
    run_id,
    chain,
    run_one,
    *,
    done,
    bad,
    stop_on_failure=False,
    on_failure=None,
):
    """Run the jobs of ``order`` whose prerequisites succeeded, parents first.

    ``done`` holds the jobs which have succeeded and ``bad`` those which failed
    or are held back, each with the failed job at the root; both grow. A job
    whose parents are neither is not part of this run. Returns what failed and
    what was left out because the job changed meanwhile.
    """
    night = chain.night
    failures, skipped = {}, {}

    def ended(name):
        if night:
            note_end(root, run_id, name)

    def hold():
        for k in held_by(deps, order, bad, done):
            chain.held[k] = bad[k]
            write_held(
                root,
                k,
                run_id,
                definitions[bad[k]],
                item=definitions[k],
                night=night,
            )
            ended(k)

    hold()
    for k in order:
        if k in done or k in bad or not set(deps[k]) <= done:
            continue
        jobs.check_stop()
        chain.current = k  # Notify the correct job even if its lock fails.
        current = None
        memory.release()
        try:
            text = definitions[k]["version"]
            with (
                jobs.follower(root, k, text, deps[k], chain) as (turn, on_wait),
                jobs.lock(root, k, on_wait=on_wait),
            ):
                with jobs.database(root) as db:
                    current = jobs.definitions(db).get(k)
                parents = parse(current["version"]).get("after", []) if current else []
                # A job which follows another can lose that link meanwhile.
                if not current or (deps[k] and not parents) or not set(parents) <= done:
                    skipped[k] = "removed" if not current else "dependencies_changed"
                    ended(k)
                    continue
                run_one(current, turn)
            done.add(k)
            ended(k)
        except turns.Cancelled:
            # Taken out of the line. It did not run, and did not fail.
            skipped[k] = "cancelled"
        except InterruptedError:
            raise  # A stop ends everything, as Ctrl+C does.
        except Exception as exc:
            failures[k] = exc
            bad[k] = k
            chain.failed.append(k)
            # Its result is written. Say at once what it holds back.
            if current and not isinstance(exc, jobs.AlreadyRunning):
                if not hasattr(exc, "status") and str(exc) not in jobs.REFUSALS:
                    write_unstarted(root, current, run_id, night)
            ended(k)
            hold()
            if on_failure:
                on_failure(k, exc)
            if stop_on_failure:
                break
    return failures, skipped


@contextmanager
def all_lock(root):
    """One run of all jobs at a time in a project."""
    held = None
    # A page which asks whether one goes on holds the file for an instant.
    for left in reversed(range(10)):
        try:
            held = jobs.lock(root, ALL)
            held.__enter__()
            break
        except jobs.AlreadyRunning as exc:
            if str(exc) != f"{ALL} is already running":
                raise
            if not left:
                raise NightRunning(jobs.strings("en")["allRunning"]) from exc
            time.sleep(0.05)
    try:
        yield
    finally:
        held.__exit__(None, None, None)


def running(root):
    """Whether a run of all jobs goes on now."""
    path = state_path(root, "locks", ALL + ".lock")
    try:
        with path.open("r", encoding="utf-8") as handle, unlocking(handle):
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        pass
    return False


def read_night(db, run_id=None):
    """The newest night, or the one of this run ID: (rowid, run ID, plan)."""
    query = "SELECT rowid,run_id,started,sources FROM runs WHERE job='' AND status='night'"
    values = ()
    if run_id is not None:
        query, values = query + " AND run_id=?", (run_id,)
    row = db.execute(query + " ORDER BY rowid DESC LIMIT 1", values).fetchone()
    if not row:
        return None
    plan = json.loads(row["sources"])[NIGHT]
    return dict(rowid=row["rowid"], run_id=row["run_id"], started=row["started"], **plan)


def stopped_by_hand(row):
    return bool(json.loads(row["sources"]).get(recovery.KEY, {}).get("stopped"))


def ended_of(db, night, order):
    """The jobs which the run of all jobs saw to their end, however that was.
    A record from before this says it by its rows: one which was cut off says
    so, and one which never started has none."""
    if "ended" in night:
        return set(night["ended"])
    found = set()
    for k in order:
        row = newest(db, k, night["run_id"])
        if row and row["status"] != "running":
            state = json.loads(row["sources"]).get(recovery.KEY, {})
            if not (state.get("interrupted") or state.get("stopped")):
                found.add(k)
    return found


def note_end(root, run_id, name, ended=True):
    """Keep in the record of the run of all that ``name`` came to its end, or
    with ``ended`` false that it runs again."""
    with suppress(sqlite3.Error, StoreError), jobs.database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        night = read_night(db, run_id)
        if not night:
            return
        row = night.pop("rowid")
        for key in ("run_id", "started"):
            night.pop(key)
        found = ended_of(db, dict(night, run_id=run_id), night["jobs"])
        (found.add if ended else found.discard)(name)
        night["ended"] = sorted(found)
        db.execute(
            "UPDATE runs SET sources=? WHERE rowid=?",
            (json.dumps({NIGHT: night}), row),
        )


def remaining(db, night, order, deps, done):
    """The jobs which a resume runs, a held one among them: what it reads may
    have been put right. Left out, besides those which are done: one which has
    a later result of its own, and what waits for one which is left out."""
    blocked, todo = set(), []
    for k in order:
        if k in done:
            continue
        last = newest(db, k)
        later = (
            last is not None
            and last["status"] != "not_run"
            and last["rowid"] > night["rowid"]
            and last["run_id"] != night["run_id"]
        )
        if (
            later
            and last["status"] != "success"
            or any(p in blocked for p in deps[k])
        ):
            blocked.add(k)
        elif not later:
            todo.append(k)
    return todo


def passed_by(db, night, order, deps, done, todo):
    """What a resume says of the jobs which it does not touch: for each, its
    line in the report. Nothing is recorded and nobody is told."""
    found = {}
    for k in order:
        if k in done or k in todo:
            continue
        own, last = newest(db, k, night["run_id"]), newest(db, k)
        blocker = next((p for p in deps[k] if p in found), None)
        if own and own["status"] == "held":
            found[k] = dict(status="held")
        elif own and own["status"] == "not_run" and blocker:
            found[k] = dict(status="not_run", blocked_by=blocker)
        elif (
            last
            and last["status"] == "success"
            and last["rowid"] > night["rowid"]
            and last["run_id"] != night["run_id"]
        ):
            found[k] = dict(status="ran_since", run_id=last["run_id"])
        elif own and own["status"] != "not_run":
            # It failed in this run and has run since: that run is the one to go on.
            found[k] = dict(status="skipped", error="newer_run", refused="newer_run")
        else:
            found[k] = dict(status="skipped")
    return found


def left_out(db, definitions, deps, keys):
    """Of ``keys``, in the order they would run: the jobs which have not
    succeeded, each with why, going by the newest run of its own. ``after`` says
    whether another job waits for it. The command line, the run page and what a
    run of all counts as go by this one list."""
    found = {}
    for k in keys:
        last = newest(db, k)
        status = last["status"] if last else None
        on = next((p for p in deps[k] if p in found), None)
        if status == "held":
            why = "held"
        elif status not in (None, "success", "not_run"):
            why = "failed"
        else:
            why = "waits" if on else "never"
        found[k] = dict(
            job=k,
            name=title(definitions[k]),
            why=why,
            on=title(definitions[on]) if why == "waits" else None,
            after=any(k in parents for parents in deps.values()),
        )
    return list(found.values())


def unsucceeded(db, night, order, deps, done, todo):
    """The jobs which a resume does not run and which have not succeeded."""
    keys = []
    for k in order:
        last = newest(db, k)
        if k in done or k in todo:
            continue
        if not (
            last
            and last["status"] == "success"
            and last["rowid"] > night["rowid"]
            and last["run_id"] != night["run_id"]
        ):
            keys.append(k)
    return keys


def ordered(definitions):
    deps = jobs.graph(definitions)
    for name, parents in deps.items():
        for parent in parents:
            require(
                parent in definitions,
                f"Unknown job {parent} in after. Apply the file of {parent} first",
            )
    try:
        return deps, list(TopologicalSorter(deps).static_order())
    except CycleError as exc:
        raise ValueError("Job cycle: " + " -> ".join(exc.args[1])) from exc


def dates(definitions, deps, order, chosen, now):
    """The date each job hands on, and receives if it has ``run_date``.

    Decided before anything runs, so that a night keeps its dates when it is
    resumed, and refused as a whole where parents do not agree.
    """
    handed = {}
    for k in order:
        doc = parse(definitions[k]["version"])
        found = {handed.get(parent) for parent in deps[k]}
        day = found.pop() if len(found) == 1 else None
        if rule := doc.get("run_date"):
            rule = run_date.parse(rule)
            if not chosen and len({handed.get(p) for p in deps[k]} - {None}) > 1:
                raise ValueError(jobs.strings("en")["parentDates"])
            day = chosen or day or run_date.today(rule, now).isoformat()
        handed[k] = day
    return handed


def date_read(definitions):
    """Whether any job does something with its run date."""
    for item in definitions.values():
        with suppress(ValueError):
            doc = compile_graph(parse(item["version"]))
            if doc["run_date"] and run_date.read_by(doc["steps"]):
                return True
    return False


def done_already(db, night, order, deps):
    """The jobs of a night which need not run: those which succeeded in it, and
    those which have succeeded since, after what they wait for did."""
    done, since, succeeded = set(), {}, {}
    for k in order:
        own = db.execute(
            "SELECT started FROM runs WHERE job=? AND run_id=? AND status='success'"
            " ORDER BY rowid DESC LIMIT 1",
            (k, night["run_id"]),
        ).fetchone()
        if own:
            done.add(k)
            succeeded[k] = own["started"]
            continue
        last = newest(db, k)
        if (
            last
            and last["status"] == "success"
            and last["rowid"] > night["rowid"]
            and all(
                p in succeeded and succeeded[p] < last["started"] for p in deps[k]
            )
        ):
            done.add(k)
            since[k] = last["run_id"]
            succeeded[k] = last["started"]
    return done, since


def notify_not_started(root):
    """One failure message for a night which could not begin."""
    with suppress(Exception):
        chain = notify.Chain()
        chain.night, chain.root = True, root
        with jobs.database(root) as db:
            definitions = jobs.definitions(db)
        for name, item in definitions.items():
            chain.listen(compile_graph(parse(item["version"])), name)
        chain.finish(False)


@jobs.active_run()
def run_all(
    root,
    *,
    run_id=None,
    resume=False,
    date=None,
    parallel=None,
    stop_on_failure=False,
    on_wait=None,
    on_repeat=None,
    on_unused_date=None,
    on_failure=None,
    retry=None,
    on_retry=None,
    source=None,
    now=None,
    scheduled=None,
    leave_out=(),
    hold=None,
    on_date=None,
):
    """Run every registered job, parents first, under one run ID.

    With ``resume``, run what the newest night (or the one of ``run_id``) has
    not finished: a failed job goes on from what it had loaded, a job which was
    held back or never started runs, and one which succeeded is left alone.
    Returns a report; a job which failed is in it and does not raise.
    """
    if date is not None:
        date = run_date.parse_date(date).isoformat()
    if run_id is not None:
        require(bool(run_id.strip()), "Expected a nonempty run id")
    if parallel is not None:
        memory.parallel(root, value=parallel)
    if retry is not None:
        retries.times(retry)
    with memory.running(), all_lock(root):
        return _night(
            root,
            run_id,
            resume,
            date,
            parallel,
            stop_on_failure,
            on_wait,
            on_repeat,
            on_unused_date,
            on_failure,
            retry,
            on_retry,
            source,
            now,
            dict(
                scheduled=scheduled,
                leave_out=frozenset(leave_out),
                hold=hold,
                on_date=on_date,
            ),
        )


def _night(
    root,
    run_id,
    resume,
    date,
    parallel,
    stop_on_failure,
    on_wait,
    on_repeat,
    on_unused_date,
    on_failure,
    retry,
    on_retry,
    source,
    now,
    more,
):
    now = now or datetime.now(timezone.utc)
    with jobs.database(root) as db:
        # A job left out takes those which wait for it, so no edge is lost.
        definitions = {
            k: v for k, v in jobs.definitions(db).items() if k not in more["leave_out"]
        }
        night = read_night(db, run_id) if resume or run_id else None
    require(definitions, "No jobs are registered. Apply a job file first")
    deps, order = ordered(definitions)
    done, since, apart, without, todo = set(), {}, {}, [], None
    if resume:
        require(night, "No failed run to resume")
        run_id = night["run_id"]
        if date and date != night.get("date"):
            used = night.get("date") or ", ".join(sorted(filter(None, set(night["days"].values())))) or "—"
            raise ValueError(f"This run used run date {used}. Resume it without another date")
        removed = [k for k in night["jobs"] if k not in definitions]
        order = [k for k in order if k in night["jobs"]]
        days = night["days"]
        with jobs.database(root) as db:
            for k in order:
                with suppress(RuntimeError, ValueError):
                    with jobs.lock(root, k):
                        jobs.recover(db, k, root)
                        db.commit()
            done, since = done_already(db, night, order, deps)
            require(len(done) < len(order), "No failed run to resume")
            todo = remaining(db, night, order, deps, done)
            apart = passed_by(db, night, order, deps, done, todo)
            without = unsucceeded(db, night, order, deps, done, todo)
    else:
        removed = []
        run_id = run_id or uuid4().hex
        if night and date and date != night.get("date"):
            raise ValueError(
                f"Run ID {run_id} used run date {night.get('date') or '—'}, not {date}. "
                "Use a new run ID for another date"
            )
        days = dates(definitions, deps, order, date, now)
        if night:
            days.update({k: v for k, v in night["days"].items() if k in days})
            now = datetime.fromisoformat(night["now"])
        if date and not date_read(definitions) and on_unused_date:
            on_unused_date(date)
        plan = dict(jobs=order, days=days, date=date, now=now.isoformat(), ended=[])
        with jobs.database(root) as db:
            db.execute("BEGIN IMMEDIATE")
            if night:
                db.execute("DELETE FROM runs WHERE rowid=?", (night["rowid"],))
            db.execute(
                "INSERT INTO runs(job,run_id,started,status,duration,steps,sources)"
                " VALUES ('',?,?,'night',0,'{}',?)",
                (run_id, now.isoformat(), json.dumps({NIGHT: plan})),
            )

    chain = notify.Chain()
    chain.night, chain.root = True, root
    chain.parallel = parallel
    chain.on_repeat = on_repeat
    chain.tell, chain.source, chain.skip = on_wait, source, False
    chain.deadline = chain.missing = chain.on_unkept = None
    chain.resume = False
    chain.accept = False
    chain.retry = retry
    chain.on_retry = on_retry
    chain.requested = run_id
    chain.now = now
    chain.chosen = None if resume else date
    chain.chose = bool(night and night.get("date"))
    chain.unused_date = None
    chain.transform_only = False
    chain.from_start = False
    chain.scheduled, chain.hold = more["scheduled"], more["hold"]
    chain.on_date = more["on_date"]
    chain.same_source = False
    chain.new_tables = None
    chain.was = None
    chain.shown = None
    chain.days = days
    chain.handed = dict(days)
    for k in order:
        with suppress(ValueError):
            chain.listen(compile_graph(parse(definitions[k]["version"])), k)

    results = {}

    def run_one(item, turn):
        name = item["id"]
        with jobs.database(root) as db:
            own, last = newest(db, name, run_id), newest(db, name)
        retry = False
        if resume and own and own["status"] == "success":
            return  # Resumed by hand since the night began.
        if (
            resume
            and not own
            and last
            and last["status"] not in ("success", "not_run")
            and last["rowid"] > night["rowid"]
        ):
            # It has run on its own since, and that run is the one to go on.
            raise ValueError("newer_run")
        if resume and own and own["status"] not in ("not_run", "success"):
            # What another run did since is not to be loaded over.
            if own["rowid"] != last["rowid"]:
                raise ValueError("newer_run")
            # A run which read nothing left no state, and starts anew.
            retry = "inputs" in json.loads(own["sources"]).get(recovery.KEY, {})
        note_end(root, run_id, name, ended=False)
        chain.resume = retry
        chain.target = name if retry else None
        chain.transform_only = False
        results[name] = jobs.execute_one(root, item, run_id, {}, chain, turn)

    success = False
    try:
        with turns.span():
            failures, skipped = walk(
                root,
                definitions,
                deps,
                order,
                run_id,
                chain,
                run_one,
                done=done | set(apart),
                bad={},
                stop_on_failure=stop_on_failure,
                on_failure=on_failure,
            )
        success = not failures and not chain.held
        # Also one which was taken out of the line has not succeeded.
        without += [k for k, why in skipped.items() if why != "removed"]
        chain.short = bool(without)
    except (InterruptedError, KeyboardInterrupt, SystemExit) as exc:
        chain.stopped = turns.by_hand(exc) or turns.left_by_hand
        raise
    finally:
        chain.finish(success)

    report = {}
    for k in order:
        item = dict(name=title(definitions[k]))
        if k in failures:
            exc = failures[k]
            item.update(status=getattr(exc, "status", "failed"), error=str(exc))
            if str(exc) in jobs.REFUSALS:
                item["refused"] = str(exc)
            if hasattr(exc, "resume"):
                item["resume"] = exc.resume
            if hasattr(exc, "steps"):
                item["result"] = dict(steps=exc.steps)
                item["locations"] = getattr(exc, "locations", {})
        elif k in chain.held:
            item.update(status="not_run", blocked_by=chain.held[k])
        elif k in results:
            item.update(status="success", result=results[k])
        elif k in since:
            item.update(status="ran_since", run_id=since[k])
        elif k in done:
            item.update(status="already_done")
        elif k in apart:
            item.update(apart[k])
        elif k in skipped:
            item.update(status="skipped", reason=skipped[k])
        else:
            # --stop-on-failure ended the night before it got here.
            item.update(status="not_started")
        report[k] = item
    for k in removed:
        report[k] = dict(name=k, status="skipped", reason="removed")
    failed = [
        k for k in order if k in failures and not isinstance(failures[k], holding.Held)
    ]
    # One which a resume passes by because it is held is held still.
    on_hold = [
        k
        for k in order
        if isinstance(failures.get(k), holding.Held) or report[k]["status"] == "held"
    ]
    held = [k for k in order if k in chain.held or report[k]["status"] == "not_run"]
    with jobs.database(root) as db:
        without = left_out(db, definitions, deps, [k for k in order if k in without])
        recorded = read_night(db, run_id)
        finished, _ = done_already(db, recorded, order, deps)
        again = remaining(db, recorded, order, deps, finished)
    # A job which could not be started is not a finished night either.
    left = [k for k, v in report.items() if v["status"] == "not_started"]
    # One which is left out because it is held, or waits for one which is, is
    # not a failure of this run.
    waiting = {w["name"] for w in without if w["why"] == "held"}
    on_hold += [w["job"] for w in without if w["why"] == "held" and w["job"] not in on_hold]
    broken = any(
        w["why"] != "held" and w["on"] not in waiting for w in without
    )
    if failed or left or broken or held and not on_hold:
        status = "failed"
    else:
        status = "held" if on_hold else "success"
    return dict(
        all=True,
        run_id=run_id,
        status=status,
        held=on_hold,
        jobs=report,
        failed=failed,
        not_run=held,
        not_started=left,
        left_out=without,
        # A resume which found no job to run.
        nothing_left=resume and not todo,
        # How many a resume would run now.
        to_resume=len(again),
    )


def linked(deps, job):
    """The jobs which ``job`` needs or which need it, directly or not."""
    before, todo = set(), [job]
    while todo:
        for parent in deps.get(todo.pop(), ()):
            if parent not in before:
                before.add(parent)
                todo.append(parent)
    after = {job}
    while more := {k for k, p in deps.items() if k not in after and set(p) & after}:
        after |= more
    return (before | after) - {job}


def together(root, job, run_id):
    """The jobs linked to this one which this run ID ran or held back, parents
    first. A night has many which have nothing to do with it."""
    with jobs.database(root) as db:
        definitions = jobs.definitions(db)
        found = {}
        for row in db.execute(
            "SELECT job,status FROM runs WHERE run_id=? AND job NOT IN ('', ?)"
            " ORDER BY rowid",
            (run_id, job),
        ):
            found[row["job"]] = row["status"]
    try:
        _, order = ordered(definitions)
    except ValueError:
        order = list(definitions)
    place = {k: i for i, k in enumerate(order)}
    near = linked(jobs.graph(definitions), job)
    found = {k: v for k, v in found.items() if k in near}
    return [
        dict(
            id=k,
            name=title(definitions[k]) if k in definitions else k,
            status=found[k],
        )
        for k in sorted(found, key=lambda k: place.get(k, len(place)))
    ]


def cut(root):
    """The newest run of all jobs where it ended before all of it had run: a
    person stopped it, the computer went away, or it was told to end at the
    first failure. Its own record says which jobs came to their end. None where
    every job had its turn: what failed or was held back then says so in its
    own row."""
    if not state_path(root, "jobs.db").exists() or running(root):
        return None
    with jobs.database(root) as db:
        night = read_night(db)
        if not night:
            return None
        definitions = jobs.definitions(db)
        try:
            deps, order = ordered(definitions)
        except ValueError:
            return None
        order = [k for k in order if k in night["jobs"]]
        done, _ = done_already(db, night, order, deps)
        todo = remaining(db, night, order, deps, done)
        ended = ended_of(db, night, order)
        never, stopped, failed, on_hold, unfinished = [], 0, 0, 0, False
        for k in todo:
            row = newest(db, k, night["run_id"])
            if row is None:
                never.append(k)
            elif stopped_by_hand(row):
                stopped += 1
                unfinished = True
            elif row["status"] == "held":
                on_hold += 1
            elif row["status"] in (*BROKE, "running"):
                failed += 1
            unfinished = unfinished or k not in ended
        if not unfinished:
            return None
        good = {}
        for k in never:
            # One which has run on its own since shows that instead.
            if (last := newest(db, k)) and last["rowid"] > night["rowid"]:
                continue
            found = db.execute(
                "SELECT started FROM runs WHERE job=? AND status='success'"
                " ORDER BY rowid DESC LIMIT 1",
                (k,),
            ).fetchone()
            good[k] = found["started"] if found else None
        # Any job which has a record of it opens the whole of it.
        seen = next((k for k in order if newest(db, k, night["run_id"])), None)
    return dict(
        run_id=night["run_id"],
        started=night["started"],
        job=seen,
        total=len(order),
        ok=len(done),
        left=len(todo),
        failed=failed,
        stopped=stopped,
        held=on_hold,
        # Neither done nor run by a resume. With these the counts add up.
        apart=len(order) - len(done) - len(todo),
        never=good,
    )


def view(root, run_id):
    """What the page shows of one night: how each of its jobs ended in it, and
    when one which did not has succeeded since."""
    if not state_path(root, "jobs.db").exists():
        return None
    with jobs.database(root) as db:
        night = read_night(db, run_id)
        if not night:
            return None
        definitions = jobs.definitions(db)
        going = running(root)
        if not going:
            for k in night["jobs"]:
                with suppress(RuntimeError, ValueError):
                    with jobs.lock(root, k):
                        jobs.recover(db, k, root)
                        db.commit()
        try:
            deps, order = ordered(definitions)
        except ValueError:
            deps, order = jobs.graph(definitions), list(definitions)
        order = [k for k in order if k in night["jobs"]]
        done, since = done_already(db, night, order, deps)
        found = []
        for k in night["jobs"]:
            item = definitions.get(k)
            row = newest(db, k, run_id)
            entry = dict(id=k, name=title(item) if item else k)
            if row is None:
                entry["status"] = "waiting" if going else "not_run"
            else:
                entry["status"] = row["status"]
                if row["status"] == "running":
                    state = json.loads(row["sources"]).get(recovery.KEY, {})
                    if waits := state.get("retry"):
                        entry["retry"] = waits
            if k in since:
                last = newest(db, k)
                entry["later"] = dict(run_id=last["run_id"], started=last["started"])
            if entry["status"] == "not_run" and row:
                because = json.loads(row["sources"]).get(HELD, {})
                if blocker := because.get("job"):
                    other = definitions.get(blocker)
                    entry["because"] = dict(
                        job=blocker, name=title(other) if other else because.get("name", blocker)
                    )
                    if because.get("held"):
                        entry["because"]["held"] = True
            if entry["status"] in FAILED:
                state = json.loads(row["sources"]).get(recovery.KEY, {})
                entry.update(jobs.stop_said(state))
                entry["error"] = next(
                    (
                        s["error"]
                        for s in json.loads(row["steps"]).values()
                        if s.get("error")
                    ),
                    None,
                )
            found.append(entry)
    # Failed jobs and what they hold back first, in the order they would run.
    place = {k: i for i, k in enumerate(order)}
    rank = lambda e: (
        0 if e["status"] in FAILED else 1 if e["status"] == "not_run" else 2,
        place.get(e["id"], len(place)),
    )
    found.sort(key=rank)
    with jobs.database(root) as db:
        todo = remaining(db, night, order, deps, done)
        without = [] if going else left_out(
            db, definitions, deps, unsucceeded(db, night, order, deps, done, todo)
        )
    return dict(
        run_id=run_id,
        started=night["started"],
        running=going,
        jobs=found,
        total=len(found),
        # What a resume would run, and how many of those have failed.
        left=len(todo),
        left_out=without,
        rerun_failed=sum(
            e["status"] in BROKE and not e.get("stopped")
            for e in found
            if e["id"] in todo
        ),
        failed=sum(e["status"] in BROKE for e in found),
        not_run=sum(e["status"] == "not_run" for e in found),
        resumable=not going
        and any(k not in done for k in order),
    )
