"""Run a range of dates: one run per day, oldest first, each with its own run ID.

Nothing about a range is stored. The same range asked again reads the history,
skips the days whose whole chain succeeded and goes on where it stopped.
"""

import fcntl
import json
from contextlib import contextmanager, suppress
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from . import incremental, jobs, run_date, turns
from . import resume as recovery
from .pipeline import compile_graph, parse
from .state import state_path, utf8_text, unlocking

MAX_DAYS = 92


class RangeFailed(ValueError):
    """A day failed. ``days`` says how every day of the range ended, and
    ``error`` is what its run raised."""

    def __init__(self, days, day, error):
        super().__init__(str(error))
        self.days, self.day, self.error = days, day, error


def loaded(days):
    """The days whose tables are in, those next to each other written as one span."""
    spans, open_ = [], False
    for day in days:
        done = day["status"] in ("success", "skipped")
        if done and open_:
            spans[-1][1] = day["date"]
        elif done:
            spans.append([day["date"], day["date"]])
        open_ = done
    return ", ".join(a if a == b else f"{a} ~ {b}" for a, b in spans)


def part_said(day, words):
    """What a day which was stopped half way has loaded, and what it has not."""
    return words["rgPart"].format(
        date=day["date"], loaded=day["loaded"], rest=day["rest"]
    )


def _stopped(root, chain, run_id):
    """How a day which was stopped is said: as one never begun where it loaded
    nothing, else with what it loaded and what it did not."""
    loaded, rest = [], []
    for index, (name, _, doc) in enumerate(chain):
        tables = [s["table"] for s in doc["steps"].values() if s["type"] == "load"]
        _recover(root, name)
        with jobs.database(root) as db:
            row = db.execute(
                "SELECT status,sources FROM runs WHERE job=? AND run_id=?"
                " ORDER BY rowid DESC LIMIT 1",
                (name, run_id),
            ).fetchone()
        done = []
        if row and row["status"] == "success":
            done = tables
        elif row:
            state = json.loads(row["sources"]).get(recovery.KEY) or {}
            keys = [*state.get("loaded", ()), *state.get("uncertain", ())]
            done = [t for k in keys if (t := state.get("targets", {}).get(k))]
        loaded += done
        missing = [t for t in tables if t not in done]
        if missing:
            # A job after the first is called by its name, the first by tables.
            rest += [doc.get("name") or name] if index else missing
    if not rest:
        return dict(status="success")
    if not loaded:
        return dict(status="notrun")
    return dict(status="partial", loaded=", ".join(loaded), rest=", ".join(rest))


def chain_of(root, target, only=False):
    """The job and those which a run of it brings along, as (name, path, doc)."""
    if isinstance(target, Path):
        # A file run has no followers, as a single run of it has none.
        path = target.resolve()
        return [(jobs.file_id(root, path), path, compile_graph(parse(utf8_text(path))))]
    with jobs.database(root) as db:
        found = jobs.definitions(db)
    jobs.require(target in found, f"Unknown job {target}")
    names = [target]
    if not only:
        names += jobs.reached(jobs.graph(found), target)
    return [
        (name, Path(found[name]["path"]), compile_graph(parse(found[name]["version"])))
        for name in names
    ]


def span(chain, first, last, now=None, root=None):
    """The days asked for, or why this range may not run."""
    rule = chain[0][2]["run_date"]
    jobs.require(rule, "This job uses no run date, so it cannot be run over several days")
    for _, path, doc in chain:
        if root and any(s["type"] == "collect" for s in doc["steps"].values()):
            from . import collect

            collect.refuse_range(doc["steps"], Path(path).parent, root)
        # It reads what changed since the last run, whichever day is asked for.
        if found := incremental.sources(doc["steps"]):
            raise ValueError(
                f"Several days cannot be run: {found[0]} reads only changed rows, "
                "not the rows of a day. Run the job once, or remove incremental"
            )
        for step in doc["steps"].values():
            # A day which failed is run anew, and an append would add its rows
            # a second time. A raw table of only new files is appended too.
            if (step["type"] == "load" and step["mode"] == "append") or (
                step.get("save_raw") and step.get("only_new")
            ):
                raise ValueError(
                    "Several days cannot be run with an append load. Rows could be added twice"
                )
    start, end = run_date.parse_date(first), run_date.parse_date(last)
    if start > end:
        raise ValueError(f"The first day {start} is after the last day {end}")
    today = run_date.today(dict(rule, days_ago=0), now)
    if end > today:
        raise ValueError(f"The last day {end} is in the future. Today is {today}")
    count = (end - start).days + 1
    if count > MAX_DAYS:
        raise ValueError(f"A range takes at most {MAX_DAYS} days, not {count}")
    return [(start + timedelta(i)).isoformat() for i in range(count)]


def _recover(root, name):
    """A killed run is closed before its history is read."""
    with jobs.database(root) as db:
        if db.execute(
            "SELECT 1 FROM runs WHERE job=? AND status='running'", (name,)
        ).fetchone():
            with suppress(RuntimeError), jobs.lock(root, name):
                jobs.recover(db, name, root)


def done_days(root, chain):
    """The dates on which the last run of every job of the chain succeeded, each
    after the last run of those it waits for. A job which was held back keeps an
    older success, which does not make the day done."""
    began = {}
    for name, path, _ in chain:
        _recover(root, name)
        here = recovery.job_file(root, path)
        last = {}
        with jobs.database(root) as db:
            for row in db.execute(
                f"SELECT COALESCE({jobs.STORED_DATE}, {jobs.HANDED_DATE}) AS day,"
                f" json_extract(sources, '$.\"{recovery.KEY}\".job_file') AS file,"
                " status,started FROM runs WHERE job=? ORDER BY rowid",
                (name,),
            ):
                if row["day"] and row["file"] == here:
                    last[row["day"]] = (row["status"], row["started"])
        began[name] = {
            day: started for day, (status, started) in last.items() if status == "success"
        }
    done = None
    for name, _, doc in chain:
        here = {
            day
            for day, started in began[name].items()
            if all(
                day in began[parent] and began[parent][day] <= started
                for parent in doc.get("after", [])
                if parent in began
            )
        }
        done = here if done is None else done & here
    return done or set()


def resumable(root, name, day):
    """The run ID to resume, where the job's latest run failed on this date."""
    found = jobs.logs(root, name, latest=True)
    if found and found[0].get("run_date") == day and found[0]["resume"]["available"]:
        return found[0]["run_id"]
    return None


@contextmanager
def lock(root, name):
    """Refuse a second range of the same job while one runs."""
    folder = state_path(root, "locks")
    folder.mkdir(parents=True, exist_ok=True)
    path = state_path(root, "locks", jobs.identifier(name) + ".range")
    with path.open("a", encoding="utf-8") as handle, unlocking(handle):
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise jobs.AlreadyRunning(f"{name}: several days are already being run") from exc
        yield


def plan(root, target, first, last, *, again=False, only=False):
    """What a range would do now, as [{date, status}] with skipped and waiting."""
    chain = chain_of(root, target, only)
    days = span(chain, first, last, root=root)
    done = set() if again else done_days(root, chain)
    return [dict(date=day, status="skipped" if day in done else "waiting") for day in days]


def _revision(root, target):
    """What the job was when the range began."""
    if isinstance(target, Path):
        return jobs.revision(utf8_text(target.resolve()))
    return jobs.applied(jobs.lookup(root, target))


def _loaded(result):
    """The rows the day's tables were given."""
    loaded = [
        sum(v["account"].get("inputs", {}).values())
        for v in result.get("steps", {}).values()
        if v.get("table") and "account" in v
    ]
    return sum(loaded) if loaded else None


def run(
    root,
    target,
    first,
    last,
    *,
    again=False,
    only=False,
    on_day=None,
    stopping=lambda: False,
    runner=None,
    **options,
):
    """Run each day of the range through ``jobs.run``, and stop at the first
    which fails.

    ``on_day(days)`` is told each change. ``stopping()`` is asked before a day
    begins. ``runner`` runs a day in place of ``jobs.run``, and ``options`` go to
    every run.
    """
    chain = chain_of(root, target, only)
    span(chain, first, last, root=root)
    name = chain[0][0]
    with lock(root, name), turns.span():
        days = plan(root, target, first, last, again=again, only=only)
        revision = _revision(root, target)

        def tell():
            if on_day:
                on_day(days)

        tell()
        for index, day in enumerate(days):
            if day["status"] == "skipped":
                continue
            jobs.check_stop()
            if stopping():
                break
            try:
                # The files may have changed while earlier days ran.
                span(chain_of(root, target, only), first, last, root=root)
                if _revision(root, target) != revision:
                    raise ValueError(
                        "The job changed while the range was running. Run the range again"
                    )
                resumed = None if again else resumable(root, name, day["date"])
                day.update(status="running", run_id=resumed or uuid4().hex)
                tell()
                result = (runner or jobs.run)(
                    root,
                    target,
                    day["run_id"],
                    only,
                    resume=bool(resumed),
                    date=day["date"],
                    **options,
                )
            except BaseException as exc:
                # Taken out of the line, stopped, or stopped while it waited to
                # be tried again: the range ends here.
                stopped = isinstance(
                    exc,
                    (turns.NotStarted, InterruptedError, SystemExit, KeyboardInterrupt),
                ) or (stopping() and getattr(exc, "stopped_waiting", False))
                if stopped and day["status"] == "running":
                    day.update(_stopped(root, chain, day["run_id"]))
                    tell()
                    if not isinstance(exc, Exception):
                        raise
                    break
                if not isinstance(exc, Exception):
                    day["status"] = "failed"
                    tell()
                    raise
                day["status"] = "failed"
                with suppress(Exception):
                    found = _stopped(root, chain, day.get("run_id"))
                    if found["status"] == "partial":
                        day.update(loaded=found["loaded"], rest=found["rest"])
                for later in days[index + 1 :]:
                    if later["status"] == "waiting":
                        later["status"] = "notrun"
                tell()
                raise RangeFailed(days, day["date"], exc) from exc
            day.update(status="success", rows=_loaded(result))
            tell()
            if result.get("stop_asked"):
                break  # The day was writing when Stop was pressed.
        for later in days:
            if later["status"] == "waiting":
                later["status"] = "notrun"
        tell()
        return days
