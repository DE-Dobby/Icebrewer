"""The tick: find what is due, list it under an ID made of the due time, and run
what is listed. Listing comes before starting, and an ID loads once, so a run
may be started twice and cannot load twice."""

import argparse
import os
import signal
import subprocess
import sys
import time
from contextlib import suppress
from datetime import date, datetime, timedelta, timezone
from graphlib import TopologicalSorter

from . import jobs, reasons, run_date, schedule_file, schedule_rules, schedule_state
from .i18n import strings, translate_error
from .state import StoreError, state_path

UTC = timezone.utc
MAX_STARTS = 3  # A run which kills its process cannot loop every minute.
MAX_FAILURES = 3
NEW_DAY = timedelta(minutes=5)
CARE_WAIT = timedelta(hours=1)
SILENT = timedelta(minutes=3)
OVERDUE = timedelta(minutes=5)  # A time which no run has followed by then.
LOG_LIMIT = 5_000_000
CLOCK_SLACK = timedelta(minutes=2)  # More than a clock is set by in passing.
ENV_NAMES = ("ICEBREWER_", "PYICEBERG_", "AWS_")
BOOT = "import sys; from icebrewer.entry import main; sys.exit(main())"


def utcnow():
    return datetime.now(UTC)


def when(text):
    return datetime.fromisoformat(text)


ON_SCREEN = dict(
    scheduleNotAllowed="scheduleNotAllowedScreen",
    scheduleFailed="scheduleFailedScreen",
    scheduleRolledBack="scheduleRolledBackScreen",
)


def say(lang, key, values):
    if "reason" in values:
        # Kept in English, as history keeps it, and said in the reader's words.
        # The sentence around it ends it.
        reason = translate_error(values["reason"], lang).rstrip(" .")
        values = dict(values, reason=reason)
    return strings(lang)[key].format(**values)


def plan_of(root):
    """``(plan, text, problem)``. A project without the file has no plan."""
    try:
        text = schedule_file.read(root)
        if text is None:
            return None, None, None
        return schedule_file.parse(text), text, None
    except (ValueError, OSError) as exc:
        return None, None, str(exc)


def on_airflow(root):
    """Whether the file says that Airflow runs it, and so this computer starts
    nothing."""
    with suppress(OSError, ValueError):
        return schedule_file.runs_on(schedule_file.read(root)) == "airflow"
    return False


def forget_here(root):
    """This computer's part in the schedule ends: it is switched off, and no time
    which passed or was listed comes due when it is turned on again. A run which
    goes on ends as it would."""
    if schedule_state.switch(root) is not None:
        schedule_state.set_switch(root, None)
    if not schedule_state.read(root).get("entries"):
        return
    with schedule_state.edit(root) as data:
        for key, state in data.get("entries", {}).items():
            going = state.get("running") if schedule_state.busy(root, key) else None
            for part in ("timing", "handled", "read", "owed", "again"):
                state.pop(part, None)
            state["pending"] = [
                r for r in state.get("pending", ()) if going and r["id"] == going["id"]
            ]
        data.pop("missed", None)


def last_good(data):
    with suppress(ValueError, KeyError):
        return schedule_file.parse(data["good"])
    return None


def registered(root):
    with jobs.database(root) as db:
        found = jobs.definitions(db)
    # Reading the code of a collect step needs the project.
    return {k: dict(v, root=root) for k, v in found.items()}


def run_id(entry, due):
    name = entry.name
    if entry.job in ("all", "maintain"):
        name = "job-" + name
    return f"sched-{name}-{due.astimezone(UTC):%Y%m%dT%H%MZ}"


def date_rules(definitions, names):
    """The rule of each of these jobs which has a run date."""
    found = {}
    for name in names:
        with suppress(ValueError, KeyError):
            if rule := schedule_rules.compiled(definitions[name])["run_date"]:
                found[name] = rule
    return found


def dates_at(deps, names, rules, instant):
    """The date each job with a rule works on in a run at ``instant``: that of
    the jobs it waits for where they agree, as within one chain."""
    names, handed = set(names), {}
    waits = {k: [p for p in deps[k] if p in names] for k in names}
    for name in TopologicalSorter(waits).static_order():
        days = {handed.get(parent) for parent in deps[name]}
        day = days.pop() if len(days) == 1 else None
        if name in rules:
            day = day or run_date.today(rules[name], instant).isoformat()
        handed[name] = day
    return {name: handed[name] for name in rules}


def note_missed(state, job, days):
    found = set(state.setdefault("missed", {}).get(job, [])) | set(days)
    if found:
        state["missed"][job] = sorted(found)[-60:]


def between(first, last):
    """The dates after ``first`` and before ``last``."""
    day, end = date.fromisoformat(first), date.fromisoformat(last)
    found = []
    while (day := day + timedelta(1)) < end and len(found) < 400:
        found.append(day.isoformat())
    return found


def set_back(state, data, today, due, now):
    """The clock was ahead and has been set right: ``handled`` is a time which
    has not come. Go on from now, and forget what was listed for that time."""
    data["clock"] = dict(was=state["handled"], at=now.isoformat())
    # The times up to there come again. An ID loads once, so theirs are others.
    before = state.get("again", {}).get("until", state["handled"])
    state["again"] = dict(
        until=max(before, state["handled"], key=when), mark=f"-again{now:%Y%m%d%H%M}"
    )
    state["handled"] = due.isoformat()
    state["pending"] = [
        run
        for run in state.get("pending", ())
        if run["starts"] or when(run["at"]) <= now
    ]
    for kept in ("read", "owed"):
        if kept in state and when(state[kept]["at"]) > now:
            del state[kept]
    for job, day in today.items():
        if days := data.get("missed", {}).get(job):
            data["missed"][job] = [d for d in days if d <= day]


def listed(entry, state, data, dated, now):
    """Write into ``state`` what has become due."""
    due = entry.when.latest(now)
    pending = state.setdefault("pending", [])
    if state.get("timing") != entry.timing:
        # First seen, or changed: nothing of before is due under the new timing.
        pending[:] = [run for run in pending if run["starts"]]
        state.update(timing=entry.timing, handled=due.isoformat())
        # A time which was here before, changed back since, is written anew.
        kept = data.get("written", {})
        if kept.get(entry.key, (entry.timing,))[0] != entry.timing:
            del kept[entry.key]
        state.pop("read", None)
        state.pop("owed", None)
        return
    if when(state["handled"]) - now > CLOCK_SLACK:
        set_back(state, data, dated(due), due, now)
        return
    if due <= when(state["handled"]):
        return
    state["handled"] = due.isoformat()
    # A run which never started gives way to the newer one.
    for run in [run for run in pending if not run["starts"]]:
        pending.remove(run)
        if not run["prev"]:
            for job, day in run["dates"].items():
                note_missed(data, job, [day])
    dates = dated(due)
    again = state.get("again")
    if again and due > when(again["until"]):
        del state["again"]
        again = None
    named = run_id(entry, due) + (again["mark"] if again else "")
    read = state.get("read")
    if read:
        for job, day in dates.items():
            if job in read["dates"]:
                note_missed(data, job, between(read["dates"][job], day))
    if dates and not entry.when.at_most_daily():
        # What arrived after the last read of a date is read once more when the
        # date has changed, or it would never be read.
        if read and read["dates"] != dates and not state.get("owed"):
            state["owed"] = read
        owed = state.get("owed")
        late = dated(due - NEW_DAY)
        if owed and not any(run["prev"] for run in pending):
            moved = [j for j in dates if owed["dates"].get(j) != dates[j]]
            if moved and all(late[j] > owed["dates"].get(j, "") for j in moved):
                pending.append(
                    dict(
                        id=named + "-prev",
                        at=owed["at"],
                        starts=0,
                        prev=True,
                        dates=owed["dates"],
                    )
                )
    pending.append(
        dict(
            id=named,
            at=due.isoformat(),
            starts=0,
            prev=False,
            dates=dates,
        )
    )
    state["read"] = dict(at=due.isoformat(), dates=dates)


def left_out(definitions, entry, refused, paused):
    """The jobs of this entry which do not run now."""
    if entry.key == "maintain":
        return set()
    deps = jobs.graph(definitions)
    out = schedule_rules.excluded(deps, set(refused) | (set(paused) - {"all"}))
    if entry.key == "all" and "all" in paused:
        out |= set(deps)
    return out


def stopped_by_a_person(root, run):
    with suppress(Exception):
        with jobs.database(root) as db:
            row = db.execute(
                "SELECT sources FROM runs WHERE run_id=? AND job<>''"
                f" AND json_extract(sources, '$.\"{jobs.recovery.KEY}\".stopped')"
                " LIMIT 1",
                (run,),
            ).fetchone()
        return bool(row)
    return False


def tick_one(root, key, *, now=None, execute=None):
    """Run what is listed for one entry, holding its lock for as long."""
    execute = execute or run_entry
    now = now or utcnow()
    environment(root)
    with schedule_state.entry_lock(root, key) as free:
        if not free:
            return "running"
        if on_airflow(root):
            return None
        plan, _, problem = plan_of(root)
        if problem:
            plan = last_good(schedule_state.read(root))
        entry = plan and plan.entry(key)
        if not entry:
            return None
        definitions, found, refused = {}, [], {}
        if key != "maintain":
            definitions = registered(root)
            found, refused, _ = schedule_rules.review(definitions, entry)
        if not problem:
            runs = [j for j in found if j not in refused]
            rules = date_rules(definitions, runs)
            deps = jobs.graph(definitions)

            def dated(instant):
                return dates_at(deps, runs, rules, instant)

            with schedule_state.edit(root) as data:
                state = data.setdefault("entries", {}).setdefault(key, {})
                listed(entry, state, data, dated, now)
        while step(root, plan, entry, definitions, found, refused, now, execute):
            pass
    return "done"


def step(root, plan, entry, definitions, found, refused, now, execute):
    """Start the first listed run of an entry. False where no more can start."""
    key = entry.key
    # Changed while an earlier run of the list went on.
    if on_airflow(root):
        return False
    with schedule_state.edit(root) as data:
        state = data.setdefault("entries", {}).setdefault(key, {})
        pending = state.setdefault("pending", [])
        if not pending:
            return False
        paused = data.get("paused", {})
        out = left_out(definitions, entry, refused, paused)
        if key != "maintain" and (
            entry.job in out
            or key == "all"
            and (not found or set(found) <= out)
        ):
            pending.clear()
            return False
        run = pending[0]
        if run["starts"] >= MAX_STARTS:
            name = entry.job or entry.name
            notices = settle(data, entry, run, {name: Ended()}, now)
        else:
            notices = None
            run["starts"] += 1
            state["running"] = dict(id=run["id"], since=utcnow().isoformat())
            streak = sorted(data.get("streak", {}))
    if notices is not None:
        tell(definitions, notices, root)
        return True
    try:
        outcome = execute(root, plan, entry, run, found, out, streak)
    except (SystemExit, KeyboardInterrupt, InterruptedError):
        # Stopped with the process which ticks: it goes on at the next tick.
        # Where a person pressed Stop, the run has had its say.
        with schedule_state.edit(root) as data:
            state = data["entries"][key]
            state.pop("running", None)
            from . import turns

            # A Stop between two jobs has no row to say so.
            if turns.by_hand() or stopped_by_a_person(root, run["id"]):
                drop(state, run)
                state["last"] = dict(
                    id=run["id"],
                    at=run["at"],
                    finished=utcnow().isoformat(),
                    status="stopped",
                    error=None,
                )
                for job, day in run["dates"].items():
                    note_missed(data, job, [day])
            else:
                for listed_run in state["pending"]:
                    if listed_run["id"] == run["id"]:
                        listed_run["starts"] -= 1
        raise
    with schedule_state.edit(root) as data:
        state = data["entries"][key]
        state.pop("running", None)
        if outcome is None:
            # Not started, which is no failure and no start.
            for listed_run in state["pending"]:
                if listed_run["id"] == run["id"]:
                    listed_run["starts"] -= 1
            if key == "maintain" and now - when(run["at"]) > CARE_WAIT:
                drop(state, run)
            return False
        notices = settle(data, entry, run, outcome, now)
    record_run(root, key, run, outcome)
    tell(definitions, notices, root)
    return True


def record_run(root, key, run, outcome):
    """A scheduled run in the record of who did what, which is kept only where
    there are accounts."""
    from .accounts import Store

    try:
        store = Store(root)
        for job, failed in outcome.items():
            care = key == "maintain"
            store.record(
                "schedule",
                "run_failed" if failed else "care_start" if care else "run",
                "fail" if failed else "change" if care else "run",
                job=None if care else job,
                outcome="failed" if failed else "ok",
                run_id=run["id"],
            )
    except StoreError as exc:  # The run has happened all the same.
        print(exc, file=sys.stderr, flush=True)


class Ended(Exception):
    """A run whose process ended three times before the run did."""

    def __init__(self):
        super().__init__("The run ended before it finished, three times")


def drop(state, run):
    state["pending"] = [r for r in state["pending"] if r["id"] != run["id"]]
    if run["prev"]:
        state.pop("owed", None)


def not_allowed(exc):
    """Whether code or a connection may not run here as it is now."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        # By its name, so that a tick does not load what runs Python code.
        if type(exc).__name__ == "NotAllowedError":
            return True
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return False


def needs_person(exc):
    """Whether it, or what it was raised from, says that running again cannot
    clear it."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        if getattr(exc, "needs_person", False):
            return True
        seen.add(id(exc))
        exc = exc.__cause__
    return False


def verdict(exc):
    """``(pause now, counts towards a pause)`` of a failure."""
    from . import retry

    if needs_person(exc) or not_allowed(exc):
        return True, True
    transient = getattr(exc, "transient", None)
    if transient is None:
        transient = retry.transient(exc)
    passes = getattr(exc, "passes", None)
    if passes is None:
        passes = retry.passes(exc)
    return False, not (transient or passes)


def reason(exc):
    """What the pause, the list and ``status`` keep of a failure: what history
    keeps. Where that says only that a step failed, the kind of the error."""
    said = getattr(exc, "kept", None) or reasons.reason({}, str(exc))
    said = said or jobs.safe_error(str(exc))
    if said and said != "Step failed":
        return said
    seen = set()
    while exc.__cause__ is not None and id(exc) not in seen:
        seen.add(id(exc))
        exc = exc.__cause__
    return strings("en")["failedKind"].format(kind=type(exc).__name__)


def settle(data, entry, run, outcome, now):
    """Write how a run ended. Returns the ``(job, key, values)`` to tell."""
    state = data["entries"][entry.key]
    drop(state, run)
    failed = {k: v for k, v in outcome.items() if v is not None}
    # A job which was held back or left out did not load its date.
    for job, day in run["dates"].items():
        if job not in outcome:
            note_missed(data, job, [day])
    notices = []
    streak = data.setdefault("streak", {})
    counts = data.setdefault("failures", {})
    for job, exc in outcome.items():
        if exc is None:
            streak.pop(job, None)
            counts.pop(job, None)
            day = run["dates"].get(job)
            if day in data.get("missed", {}).get(job, []):
                data["missed"][job].remove(day)
            continue
        streak[job] = True
        at_once, counted = verdict(exc)
        if counted:
            counts[job] = counts.get(job, 0) + 1
        if job in run["dates"]:
            note_missed(data, job, [run["dates"][job]])
        if job in data.get("paused", {}):
            continue
        if at_once or counted and counts[job] >= MAX_FAILURES:
            key = (
                "scheduleNotAllowed"
                if not_allowed(exc)
                else "scheduleFailed"
            )
            values = dict(job=job, reason=reason(exc))
            data.setdefault("paused", {})[job] = dict(
                code=key, values=values, since=now.isoformat()
            )
            notices.append((job, key, values))
    state["last"] = dict(
        id=run["id"],
        at=run["at"],
        finished=utcnow().isoformat(),
        status="failed" if failed else "success",
        error="; ".join(f"{k}: {reason(v)}" for k, v in failed.items()) or None,
        errors={k: reason(v) for k, v in failed.items()},
    )
    return notices


def told(job, reason):
    """The message of a thing a schedule says of its own."""
    return dict(
        job=job,
        result="failure",
        step="",
        reason=reason,
        rows_loaded=0,
        tables_changed=False,
        duration_seconds=0,
    )


def tell(definitions, notices, root=None):
    """Send what a schedule says of its own to the webhooks of the jobs, and to
    that of the project for a job which has none."""
    from . import notify

    for job, key, values in notices:
        print(say("en", key, values), file=sys.stderr, flush=True)
        with suppress(Exception):
            config = schedule_rules.compiled(definitions[job]).get("notify")
            shown = job
            if root:
                from . import jobs

                shown = jobs.called(root, job)
            message = told(notify.label(shown), say("en", key, values))
            if config and "failure" in config["on"]:
                notify.deliver(config["to"], message)
            else:
                tell_project(root, message)


def tell_project(root, message):
    from . import notify, project_notify

    if root and project_notify.state(root)["set"]:
        if reason := notify.deliver_project(root, message):
            words = notify.messages()
            print(words["notifyFailed"], notify.describe(reason, words), file=sys.stderr)


def holding(streak):
    """Which messages a scheduled run keeps to itself: all of a success but the
    first after a failure, and every failure but the first of a streak."""

    def hold(event, failed, names):
        if event == "success":
            return not set(names) & set(streak)
        if event == "failure":
            return bool(failed) and set(failed) <= set(streak)
        return False

    return hold


def run_entry(root, plan, entry, run, found, out, streak):
    """Run one listed run. Returns ``job -> exception or None``, or None where
    it did not start."""
    from . import chains, turns

    if entry.key == "maintain":
        return care_for(root, plan)
    at = when(run["at"])
    options = dict(
        now=at,
        scheduled=at,
        leave_out=out,
        hold=holding(streak),
        on_wait=lambda *a, **k: None,
    )
    try:
        if entry.key == "all":
            failed = {}
            report = chains.run_all(
                root,
                run_id=run["id"],
                on_failure=lambda k, exc: failed.setdefault(k, exc),
                **options,
            )
            return {
                k: failed.get(k)
                for k, v in report["jobs"].items()
                if k in failed or v["status"] == "success"
            }
        jobs.run(root, entry.job, run["id"], **options)
    except (turns.NotStarted, jobs.AlreadyRunning):
        return None
    except InterruptedError:
        raise  # A Stop, which is no failure of any job.
    except Exception as exc:
        first = getattr(exc, "downstream", entry.job or "all")
        outcome = {first: exc}
        not_run = set((getattr(exc, "not_run", None) or {}).get("jobs", ()))
        for other in getattr(exc, "also_failed", ()):
            raised = getattr(exc, "also_raised", {}).get(other["job"])
            outcome[other["job"]] = raised or RuntimeError(other["error"])
        for job in found:
            if job not in outcome and job not in not_run | out:
                outcome[job] = None
        return outcome
    return {job: None for job in found if job not in out}


def _care_passes(tables):
    """Whether all that table care could not do was lost to a load, or to the
    catalog being locked for a moment."""
    from . import retry
    from .care_cli import PASSED

    found = []
    for table in tables:
        if "error" in table:
            found.append(table["error"])
        for item in table.get("done", ()):
            if "error" in item:
                found.append(item["error"])
            elif (refused := item.get("refused")) and refused["key"] not in PASSED:
                if refused["key"] == "careMoved":
                    found.append("Publication conflict")
                else:
                    found.append(refused["key"])
    return bool(found) and all(
        "database is locked" in said or retry.passes(RuntimeError(said))
        for said in found
    )


def care_for(root, plan):
    from . import care, care_cli

    args = argparse.Namespace(
        table=None,
        all=True,
        yes=True,
        expire=False,
        compact=False,
        orphans=False,
        keep_days=plan.keep_days or care.KEEP_DAYS,
        keep=care.KEEP,
        lang="en",
    )
    try:
        report, status = care_cli.command(root, args)
    except Exception as exc:
        return {"maintain": exc}
    if status == 3:  # A table was in use.
        return None
    if status:
        errors = [t["error"] for t in report["tables"] if t.get("error")]
        failed = RuntimeError("; ".join(errors) or "Table care failed")
        failed.passes = _care_passes(report["tables"])
        return {"maintain": failed}
    return {"maintain": None}


def environment(root):
    """The variables of the file which was named when the schedule was turned
    on, and the word of the environment on Python code."""
    from . import python_consent

    settings = schedule_state.switch(root) or {}
    if path := settings.get("env_file"):
        with suppress(OSError, UnicodeDecodeError):
            for line in open(path, encoding="utf-8"):
                name, equals, value = line.strip().partition("=")
                name = name.removeprefix("export ").strip()
                if not equals or name.startswith("#"):
                    continue
                if not name.startswith(ENV_NAMES):
                    print(f"Ignored {name} of the environment file", file=sys.stderr)
                    continue
                value = value.strip()
                if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                os.environ[name] = value
    python_consent.trust(root)


def spawn(root, key):
    """A runner of its own for one entry, which outlives the tick."""
    log = state_path(root, "schedule.log")
    with suppress(FileNotFoundError):
        if log.stat().st_size > LOG_LIMIT:
            os.replace(log, state_path(root, "schedule.log.1"))
    with open(log, "ab") as output:
        return subprocess.Popen(
            [sys.executable, "-c", BOOT, "--root", str(root)]
            + ["schedule", "tick", "--one", key],
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=output,
            start_new_session=True,
        )


def every_of(entry, now):
    first = entry.when.after(now)
    return entry.when.after(first) - first


def tick(root, *, now=None, start=spawn, require_switch=True):
    """Start a runner for each entry which may have something to do. Returns
    the keys of those entries."""
    now = now or utcnow()
    if on_airflow(root):
        wait_for_airflow(root, now, require_switch)
        return []
    if require_switch and schedule_state.switch(root) is None:
        return []
    schedule_state.close_copy()
    plan, text, problem = plan_of(root)
    said = []
    with schedule_state.edit(root) as data:
        # Nothing woke for a while: the computer slept, was off, or the
        # schedule was. Kept so that a time which passed then can say so.
        if (before := data.get("tick")) and now - when(before) > SILENT:
            data["gap"] = dict(since=before, until=now.isoformat())
        data["tick"] = now.isoformat()
        data.pop("waits", None)
        if problem:
            plan = last_good(data)
            if not data.get("broken"):
                data["broken"] = True
                said.append(("scheduleBroken", dict(problem=problem)))
        else:
            data.pop("broken", None)
            if text is not None:
                data["good"] = text
        entries = data.setdefault("entries", {})
        if not problem:
            for key in [k for k in entries if not (plan and plan.entry(k))]:
                if any(run["starts"] for run in entries[key].get("pending", ())):
                    name = key.removeprefix("job.")
                    said.append(("scheduleRemoved", dict(job=name)))
                del entries[key]
        states = {k: dict(v) for k, v in entries.items()}
    started = []
    for entry in plan.entries if plan else ():
        state = states.get(entry.key, {})
        if schedule_state.busy(root, entry.key):
            hanging(root, entry, state, now, said)
            continue
        pending = state.get("pending")
        if problem:
            if not any(run["starts"] for run in pending or ()):
                continue
        elif (
            state.get("timing") == entry.timing
            and not pending
            and entry.when.latest(now) <= when(state["handled"])
            and when(state["handled"]) - now <= CLOCK_SLACK
        ):
            continue
        start(root, entry.key)
        started.append(entry.key)
    if said:
        definitions = registered(root)
        for key, values in said:
            print(say("en", key, values), file=sys.stderr, flush=True)
            tell_all(definitions, plan, say("en", key, values), root)
    return started


def wait_for_airflow(root, now, installed):
    """A tick of a schedule which Airflow runs. It says why nothing starts, once
    into a log and every time to a person at a terminal."""
    switched = schedule_state.switch(root) is not None
    if installed and not switched and not sys.stderr.isatty():
        return
    forget_here(root)
    with schedule_state.edit(root) as data:
        # ``schedule run`` stays up, and goes on when the choice is changed back.
        if not installed:
            data["tick"] = now.isoformat()
        said, data["waits"] = data.get("waits"), True
    if not said or sys.stderr.isatty():
        print(strings("en")["scheduleWaits"], file=sys.stderr, flush=True)


def tell_all(definitions, plan, text, root=None):
    """One message to each webhook which the jobs of a schedule name, and one
    to that of the project."""
    from . import notify

    with suppress(Exception):
        tell_project(root, told("schedule", text))

    deps = jobs.graph(definitions)
    sent = set()
    for entry in plan.entries if plan else ():
        for name in schedule_rules.scope(deps, entry):
            with suppress(Exception):
                config = schedule_rules.compiled(definitions[name]).get("notify")
                if config and "failure" in config["on"] and config["to"] not in sent:
                    sent.add(config["to"])
                    notify.deliver(config["to"], told("schedule", text))


def hanging(root, entry, state, now, said):
    """Report once a run which has gone on for three intervals."""
    running = state.get("running")
    if not running or running.get("reported"):
        return
    limit = min(max(3 * every_of(entry, now), timedelta(hours=1)), timedelta(hours=12))
    if now - when(running["since"]) < limit:
        return
    with schedule_state.edit(root) as data:
        with suppress(KeyError):
            data["entries"][entry.key]["running"]["reported"] = True
    said.append(("scheduleHangs", dict(job=entry.name, time=running["since"])))


def loop(root):
    """Stay up and tick at every full minute, as ``schedule run`` does."""
    runners = []

    def start(root, key):
        runners.append(spawn(root, key))

    try:
        while True:
            try:
                tick(root, start=start, require_switch=False)
            except Exception as exc:  # A full disk must not end the loop.
                print(reason(exc), file=sys.stderr, flush=True)
            runners = [r for r in runners if r.poll() is None]
            time.sleep(60.2 - time.time() % 60)
    finally:
        # What goes is ended, and started again by the next tick. Where a person
        # pressed Ctrl+C, nobody has to be told of it.
        ended = sys.exception()
        by_hand = isinstance(ended, KeyboardInterrupt) or (
            isinstance(ended, SystemExit) and ended.code == 128 + signal.SIGINT
        )
        for runner in runners:
            if runner.poll() is None:
                runner.send_signal(signal.SIGUSR1 if by_hand else signal.SIGTERM)
        for runner in runners:
            runner.wait()


def pause(root, name, *, now=None):
    if name != "all" and name not in registered(root):
        raise ValueError(f"Unknown job {name}")
    with schedule_state.edit(root) as data:
        data.setdefault("paused", {})[name] = dict(
            code="schedulePausedByYou",
            values=dict(job=name),
            since=(now or utcnow()).isoformat(),
        )


def resume(root, name, *, now=None):
    """Also clear what counts towards a stop after failures."""
    if name != "all" and name not in registered(root):
        raise ValueError(f"Unknown job {name}")
    now = now or utcnow()
    plan = plan_of(root)[0]
    with schedule_state.edit(root) as data:
        for part in ("paused", "failures", "streak"):
            data.get(part, {}).pop(name, None)
        # A clock which was far ahead left a time which nothing passes.
        for entry in plan.entries if plan else ():
            state = data.get("entries", {}).get(entry.key)
            handled = state and state.get("handled")
            if handled and when(handled) - now > CLOCK_SLACK:
                set_back(state, data, {}, entry.when.latest(now), now)


def every_name(root):
    """What "all of them" pauses and resumes: each entry of the file which runs
    jobs. The name ``all`` alone is the entry ``all``."""
    plan = plan_of(root)[0]
    known = registered(root)
    return [
        e.name
        for e in (plan.entries if plan else ())
        if e.key == "all" or e.job in known
    ]


def still_on(root):
    """The jobs which have a time of their own and are not paused."""
    paused = schedule_state.read(root).get("paused", {})
    return [n for n in every_name(root) if n != "all" and n not in paused]


def rolled_back(root, table, *, dry=False, before=None):
    """Pause the scheduled jobs which write a table that was rolled back, or the
    next run would load the rows again. Returns their names. ``dry`` only names
    them. ``before`` takes the pause each job had, for ``unpause``."""
    plan = plan_of(root)[0]
    if not plan:
        return []
    if (
        schedule_state.switch(root) is None
        and not schedule_state.read(root).get("entries")
        and not on_airflow(root)
    ):
        return []
    definitions = registered(root)
    deps = jobs.graph(definitions)
    covered = {j for e in plan.entries for j in schedule_rules.scope(deps, e)}
    found = []
    for name in sorted(covered):
        with suppress(ValueError, KeyError):
            steps = schedule_rules.compiled(definitions[name])["steps"]
            if any(
                s["type"] == "load" and s["table"] == table for s in steps.values()
            ):
                found.append(name)
    if dry:
        return found
    with schedule_state.edit(root) as data:
        for name in found:
            if before is not None:
                before.setdefault(name, data.get("paused", {}).get(name))
            data.setdefault("paused", {})[name] = dict(
                code="scheduleRolledBack",
                values=dict(job=name),
                since=utcnow().isoformat(),
            )
    return found


def unpause(root, before):
    """Take back the pauses of a rollback which changed nothing."""
    if not before:
        return
    with schedule_state.edit(root) as data:
        for name, held in before.items():
            paused = data.setdefault("paused", {})
            if (paused.get(name) or {}).get("code") != "scheduleRolledBack":
                continue
            if held is None:
                del paused[name]
            else:
                paused[name] = held


def load_command(root, definitions, name, days):
    """The commands which load dates that no scheduled run did, or nothing."""
    try:
        steps = schedule_rules.compiled(definitions[name])["steps"]
    except (ValueError, KeyError):
        return []
    if any(s["type"] == "collect" and s.get("position") for s in steps.values()):
        return []
    one_by_one = any(
        "incremental" in s or s["type"] == "load" and s["mode"] == "append"
        for s in steps.values()
    )
    if one_by_one or len(days) == 1:
        return [f"icebrewer run {name} --date {day}" for day in days]
    return [f"icebrewer run {name} --from {days[0]} --to {days[-1]}"]


def said_in(lang, last):
    """The last run of an entry with its errors in the reader's language."""
    if not last or not last.get("errors"):
        return last
    errors = last["errors"].items()
    return dict(
        {k: v for k, v in last.items() if k != "errors"},
        error="; ".join(f"{k}: {translate_error(v, lang)}" for k, v in errors),
    )


def ticking(data, now):
    """``schedule run`` needs no switch: that it ticks says that it is on."""
    return bool(data.get("tick")) and now - when(data["tick"]) <= SILENT


def by_command_only():
    """Whether nothing but ``schedule run`` can start a run here."""
    from . import schedule_install

    return schedule_install.wakes_nothing(schedule_install.System.here())


def followed(root, now):
    """Whether this computer runs the times of the file."""
    if on_airflow(root):
        return False
    if by_command_only():
        return ticking(schedule_state.read(root), now)
    return schedule_state.switch(root) is not None


def status(root, lang="en", *, now=None):
    """All that is known of the schedule here, for the command line and the
    editor."""
    now = now or utcnow()
    plan, _, problem = plan_of(root)
    data = schedule_state.read(root)
    settings = schedule_state.switch(root)
    ticks = ticking(data, now)
    manual = by_command_only()
    airflow = on_airflow(root)
    on = not airflow and (ticks or settings is not None and not manual)
    report = dict(
        on=on,
        manual=manual,
        runs_on="airflow" if airflow else "here",
        # A ``schedule run`` is up, and starts nothing while Airflow runs it.
        waiting=airflow and ticks,
        file="broken" if problem else "none" if plan is None else "ok",
        timezone=plan.timezone if plan else None,
        tick=data.get("tick"),
        entries=[],
        paused={},
        missed=[],
        warnings=[],
    )
    if problem:
        report["problem"] = problem
        report["warnings"].append(
            dict(code="scheduleBroken", text=say(lang, "scheduleBroken", dict(problem=problem)))
        )
        plan = last_good(data)

    def warn(code, **values):
        report["warnings"].append(dict(code=code, text=say(lang, code, values)))

    definitions = registered(root) if plan else {}
    deps = jobs.graph(definitions)
    # A pause holds back the schedule of this computer. Airflow has its own.
    paused = {} if airflow else data.get("paused", {})
    for name, item in paused.items():
        report["paused"][name] = dict(
            code=item["code"],
            since=item["since"],
            text=say(lang, item["code"], item["values"]),
        )
        if why := item["values"].get("reason"):
            report["paused"][name]["reason"] = translate_error(why, lang)
        if item["code"] in ON_SCREEN:
            # A screen has a button for what the command line is told to type.
            report["paused"][name]["screen"] = say(lang, ON_SCREEN[item["code"]], item["values"])
    for entry in plan.entries if plan else ():
        state = data.get("entries", {}).get(entry.key, {})
        line = dict(
            key=entry.key,
            name=entry.name,
            kind=entry.kind,
            timing=entry.timing,
            next=entry.when.after(now).isoformat(),
            running=schedule_state.busy(root, entry.key),
            pending=len(state.get("pending", ())),
            last=None if airflow else said_in(lang, state.get("last")),
            jobs=[],
            left_out=[],
            notes=[],
        )
        refused = {}
        if entry.key != "maintain":
            found, refused, noted = schedule_rules.review(definitions, entry)
            line["jobs"] = found
            for job, whys in refused.items():
                for code, values in whys:
                    text = say(lang, code, dict(values, job=job))
                    line["left_out"].append(dict(job=job, code=code, text=text))
            for job, whys in noted.items():
                for code, values in whys:
                    text = say(lang, code, dict(values, job=job))
                    line["notes"].append(dict(job=job, code=code, text=text))
            out = left_out(definitions, entry, refused, paused)
        else:
            out = set()
            if os.environ.get("ICEBREWER_CATALOG", "local") != "local":
                warn("scheduleCareElsewhere")
        if airflow:
            out = of_airflow(root, definitions, deps, entry, line, out, lang)
        line["state"] = (
            "running"
            if line["running"]
            else "paused"
            if entry.name in paused
            else "left_out"
            if entry.job and entry.job in refused
            else "off"
            if not on and not airflow
            else "waiting"
        )
        line["not_running"] = sorted(out & set(line["jobs"]))
        report["entries"].append(line)
    for job, days in {} if airflow else data.get("missed", {}).items():
        days = [d for d in days if not loaded(root, job, d)]
        if not days or job not in deps:
            continue
        commands = load_command(root, definitions, job, days)
        if commands:
            values = dict(job=job, dates=", ".join(days), command="; ".join(commands))
            report["missed"].append(
                dict(
                    job=job,
                    dates=days,
                    commands=commands,
                    text=say(lang, "scheduleMissed", values),
                )
            )
    clock = data.get("clock")
    if not airflow and clock and now - when(clock["at"]) <= timedelta(days=1):
        warn("scheduleClock", was=clock["was"], time=clock["at"])
        # The screen says these two in the zone of the file.
        report["warnings"][-1].update(was=clock["was"], time=clock["at"])
    if plan:
        if airflow:
            pass
        elif not on:
            warn("scheduleNoWaker" if manual else "scheduleOff")
        elif not ticks:
            # The last tick, or the time it was turned on where that is later.
            known = [t for t in (data.get("tick"), settings.get("since")) if t]
            since = max(known, key=when) if known else None
            if since and now - when(since) > SILENT:
                warn("scheduleNoTick", time=since, log=str(root / ".icebrewer" / "schedule.log"))
                report["warnings"][-1].update(time=since)
        silent = any(w["code"] == "scheduleNoTick" for w in report["warnings"])
        for line in report["entries"]:
            line["halt"] = (
                None
                if airflow
                else halt(line, report["paused"], on, silent, bool(problem))
            )
        # A scheduler of the command line which has gone is one too.
        if not airflow and not problem and (on or manual and data.get("tick")):
            down = ("off" if on else "unstarted") if silent or not on else None
            for line in report["entries"]:
                if found := overdue(root, plan, line, data, settings, down, now):
                    line["overdue"] = found
        if not plan.entry("maintain"):
            for entry in plan.entries:
                if every_of(entry, now) < timedelta(hours=1):
                    warn("scheduleNoCare", job=entry.name)
                    break  # One line says it for all.
    return report


def written(root, data, entry):
    """Since when the schedule says this time. What the screen did not save was
    written when the file last changed, at the latest."""
    timing, at = data.get("written", {}).get(entry.key, (None, None))
    if timing == entry.timing:
        return when(at)
    path = schedule_file.path(root)
    with suppress(OSError):
        return datetime.fromtimestamp(path.stat().st_mtime, UTC)


def overdue(root, plan, line, data, settings, down, now):
    """The time of an entry which has passed and which no run has followed:
    ``due``, why where that is known, and the jobs which have had none since."""
    entry = plan.entry(line["key"])
    off = down == "unstarted" and line["state"] == "off"
    if line["key"] == "maintain" or line["running"] or line["state"] != "waiting" and not off:
        return None
    due = entry.when.latest(now)
    since = (settings or {}).get("since")
    # Turned on after it: that time was never this computer's to run.
    if now - due < OVERDUE or since and when(since) > due:
        return None
    state = data.get("entries", {}).get(line["key"], {})
    last = state.get("last")
    if last and when(last["at"]) >= due:
        return None
    pending = any(when(run["at"]) >= due for run in state.get("pending", ()))
    if state.get("timing") != entry.timing:
        # Never looked at. Only where nothing has looked since is that a miss,
        # and only of a time which was written by then.
        said = written(root, data, entry)
        if not (down and (since or down == "unstarted")) or said and said > due:
            return None
    elif when(state["handled"]) >= due and not pending:
        return None
    gap = data.get("gap")
    if down:
        reason = down
    elif gap and when(gap["since"]) < due <= when(gap["until"]):
        reason = "asleep"
    else:
        reason = "waiting" if pending else None
    out = set(line["not_running"])
    names = [j for j in line["jobs"] if j not in out and not ran_since(root, j, due)]
    if not names:
        return None
    # The page says the time as the schedule writes it, in its zone.
    return dict(due=due.isoformat(), reason=reason, jobs=names, zone=plan.timezone)


def ran_since(root, job, at):
    """Whether any run of the job, also one by hand, started after ``at``."""
    with suppress(Exception), jobs.database(root) as db:
        row = db.execute(
            "SELECT started FROM runs WHERE job=? AND status NOT IN ('not_run')"
            " ORDER BY rowid DESC LIMIT 1",
            (job,),
        ).fetchone()
        return bool(row) and when(row["started"]) >= at
    return False


def of_airflow(root, definitions, deps, entry, line, out, lang):
    """Add to a line of ``status`` what Airflow leaves out, and its last run."""
    from . import airflow_dag

    said = airflow_dag.own_reasons(definitions, deps, entry, out)
    for code, values in said:
        text = say(lang, code, values)
        line["left_out"].append(dict(job=values["job"], code=code, text=text))
        out = out | (set(line["jobs"]) if code == "airflowDays" else {values["job"]})
    out = schedule_rules.excluded(deps, out)
    names = line["jobs"] if entry.key == "all" else [entry.job]
    line["last"] = airflow_last(
        root, names if entry.key != "maintain" else [], every=entry.key == "all"
    )
    return out


def airflow_last(root, names, every=False):
    """The newest run of these jobs which Airflow started, from the history of
    this project folder. With ``every``, that of the DAG of all jobs where
    there is one. A run of several jobs is as bad as its worst."""
    if not names or not state_path(root, "jobs.db").exists():
        return None
    marks = ",".join("?" * len(names))
    query = (
        "SELECT job, run_id, started, status, duration FROM runs"
        f" WHERE job IN ({marks}) AND run_id LIKE ? ESCAPE '!'"
        " ORDER BY started DESC LIMIT 1"
    )
    with jobs.database(root) as db:
        row = None
        if every:
            # The IDs of the DAG of all jobs, as ``airflow_dag`` prints them.
            row = db.execute(query, (*names, "af-icebrewer!_%!_all-%")).fetchone()
        row = row or db.execute(query, (*names, "af-%")).fetchone()
        if not row:
            return None
        rows = db.execute(
            "SELECT job, run_id, started, status, duration FROM runs"
            f" WHERE job IN ({marks}) AND run_id=? ORDER BY started",
            (*names, row["run_id"]),
        ).fetchall()
    worst = ("failed", "partial", "interrupted", "not_run", "held", "stopped", "running")
    said = min(
        rows,
        key=lambda r: worst.index(r["status"]) if r["status"] in worst else len(worst),
    )
    return dict(
        id=said["run_id"],
        job=said["job"],
        at=min(r["started"] for r in rows),
        status="failed" if said["status"] == "not_run" else said["status"],
        duration=sum(r["duration"] or 0 for r in rows),
        error=None,
        by="airflow",
    )


def halt(line, paused, on, silent, broken=False):
    """Why an entry does not run at its times, or None. Every screen says this
    and nothing of its own."""
    # The times are those of the last file which could be read: none is coming.
    if broken:
        return dict(kind="broken")
    if found := paused.get(line["name"]):
        return dict(kind="paused", code=found["code"], text=found.get("screen", found["text"]), resume=line["name"])
    if line["key"] != "maintain" and line["name"] in line["not_running"]:
        return dict(kind="held") if line["state"] != "left_out" else None
    if not on:
        return dict(kind="off")
    if silent:
        return dict(kind="silent")
    return None


def loaded(root, job, day):
    with suppress(Exception):
        row = jobs.loaded_date(root, job, day)
        return bool(row) and row["status"] == "success"
    return False
