"""The tick of a schedule, under a clock which the test moves: killed at each
point, two at once, a day asleep, a change of date, a person's run in between,
a file which changes while a run goes, and what pauses a job."""

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from icebrewer import accounts, chains, jobs, schedule, schedule_state, storage

START = datetime(2026, 3, 10, 10, 0, tzinfo=timezone.utc)


def minutes(n):
    return START + timedelta(minutes=n)


@pytest.fixture
def root(tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_SHARED", str(shared))
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    project = tmp_path / "project"
    (project / "in").mkdir(parents=True)
    return project


def put(root, name, text, age=3600):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    old = path.stat().st_mtime - age
    os.utime(path, (old, old))


def add(root, name, text):
    put(root, f"{name}.yaml", f"name: {name}\n{text}")
    jobs.apply(root, root / f"{name}.yaml", validate=False)


BLOCKS = (
    "collect:\n  b: {path: 'in/*.csv', only_new: true}\n"
    "serve:\n  s.first: {from: b, mode: append}\n"
    "  s.second: {from: b, mode: append}\n"
)


def plan(root, text):
    (root / "icebrewer-schedule.yaml").write_text(text)


def count(root, table):
    catalog = storage.catalog(root)
    if not catalog.table_exists(table):
        return 0
    return catalog.load_table(table).scan().to_arrow().num_rows


def state(root, key="job.blocks"):
    return schedule_state.read(root)["entries"][key]


def tick(root, n, key="job.blocks", **more):
    return schedule.tick_one(root, key, now=minutes(n), **more)


@pytest.fixture
def blocks(root):
    add(root, "blocks", BLOCKS)
    plan(root, "jobs:\n  blocks: {every: 1m}\n")
    put(root, "in/a.csv", "id\n1\n")
    tick(root, 0)  # The first sight runs nothing.
    assert count(root, "s.first") == 0
    return root


def test_each_due_time_runs_once(blocks):
    tick(blocks, 1)
    tick(blocks, 1)
    assert count(blocks, "s.first") == 1
    assert state(blocks)["last"]["id"] == "sched-blocks-20260310T1001Z"
    put(blocks, "in/b.csv", "id\n2\n")
    tick(blocks, 2)
    assert (count(blocks, "s.first"), count(blocks, "s.second")) == (2, 2)


def test_a_day_asleep_runs_once(blocks):
    ran = []

    def execute(root, plan, entry, run, *more):
        ran.append(run["id"])
        return schedule.run_entry(root, plan, entry, run, *more)

    tick(blocks, 24 * 60, execute=execute)
    assert ran == ["sched-blocks-20260311T1000Z"]
    assert count(blocks, "s.first") == 1


def test_a_tick_beside_one_which_runs_starts_nothing(blocks):
    seen = []

    def execute(root, plan, entry, run, *more):
        seen.append(tick(blocks, 2))
        return schedule.run_entry(root, plan, entry, run, *more)

    tick(blocks, 1, execute=execute)
    assert seen == ["running"]
    tick(blocks, 2)
    assert count(blocks, "s.first") == 1


def test_a_person_runs_it_all_in_between(blocks):
    tick(blocks, 1)
    put(blocks, "in/b.csv", "id\n2\n")
    jobs.run(blocks, "blocks")
    tick(blocks, 2)
    put(blocks, "in/c.csv", "id\n3\n")
    tick(blocks, 3)
    jobs.run(blocks, "blocks")
    assert (count(blocks, "s.first"), count(blocks, "s.second")) == (3, 3)


DRIVER = """
import os, signal, sys
from datetime import datetime
from pathlib import Path
from icebrewer import cli, schedule, storage

point, root, now = sys.argv[1], Path(sys.argv[2]), datetime.fromisoformat(sys.argv[3])

def die(*a, **k):
    os._exit(9)

if point == "listed":
    schedule.step = die
elif point == "started":
    schedule.run_entry = die
elif point == "between_tables":
    publish = storage.publish
    def once(*a, **k):
        publish(*a, **k)
        die()
    storage.publish = once
elif point == "before_outcome":
    schedule.settle = die
elif point == "sigterm":
    publish, sent = storage.publish, []
    def signalled(*a, **k):
        publish(*a, **k)
        if not sent:
            sent.append(os.kill(os.getpid(), signal.SIGTERM))
    storage.publish = signalled
if point == "sigterm":
    cli.interruptible(lambda: schedule.tick_one(root, "job.blocks", now=now))
else:
    schedule.tick_one(root, "job.blocks", now=now)
"""


def killed(root, point, n):
    done = subprocess.run(
        [sys.executable, "-c", DRIVER, point, str(root), minutes(n).isoformat()],
        env=dict(os.environ, PYTHONPATH=str(Path(__file__).parents[1])),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == (143 if point == "sigterm" else 9), done.stderr


@pytest.mark.parametrize(
    "point", ["listed", "started", "between_tables", "before_outcome"]
)
def test_a_tick_killed_loses_and_doubles_nothing(blocks, point):
    killed(blocks, point, 1)
    if point == "between_tables":
        assert count(blocks, "s.first") + count(blocks, "s.second") == 1
    tick(blocks, 1)
    assert (count(blocks, "s.first"), count(blocks, "s.second")) == (1, 1)
    assert state(blocks)["pending"] == []
    assert state(blocks)["last"]["status"] == "success"


def test_a_run_which_kills_its_process_three_times_has_failed(blocks):
    for _ in range(3):
        killed(blocks, "started", 1)
    ran = []
    tick(blocks, 1, execute=lambda *a: ran.append(a))
    assert ran == [] and state(blocks)["pending"] == []
    assert state(blocks)["last"]["status"] == "failed"


def test_the_file_changed_during_a_run(blocks):
    def execute(root, plan_, entry, run, *more):
        plan(root, "jobs:\n  blocks: {every: 15m}\n")
        return schedule.run_entry(root, plan_, entry, run, *more)

    tick(blocks, 1, execute=execute)
    assert count(blocks, "s.first") == 1
    ran = []
    tick(blocks, 2, execute=lambda *a: ran.append(a))
    assert ran == [] and state(blocks)["timing"] == "every 15m"


def test_a_run_started_under_a_timing_of_before_is_finished_first(blocks):
    killed(blocks, "between_tables", 1)
    plan(blocks, "jobs:\n  blocks: {every: 15m}\n")
    tick(blocks, 2)
    assert (count(blocks, "s.first"), count(blocks, "s.second")) == (1, 1)
    assert state(blocks)["last"]["id"] == "sched-blocks-20260310T1001Z"


def test_a_run_which_did_not_start_stays_listed(blocks):
    tick(blocks, 1, execute=lambda *a: None)
    assert [r["starts"] for r in state(blocks)["pending"]] == [0]
    tick(blocks, 1)
    assert count(blocks, "s.first") == 1


class Gone(Exception):
    transient = True


class Wrong(Exception):
    transient = False


class Person(Exception):
    needs_person = True


def failing(error):
    return lambda *a: {"blocks": error("no")}


def paused(root):
    return schedule_state.read(root).get("paused", {})


def test_three_failures_which_do_not_pass_pause_the_job(blocks):
    for n in (1, 2):
        tick(blocks, n, execute=failing(Wrong))
    assert paused(blocks) == {}
    tick(blocks, 3, execute=failing(Wrong))
    assert paused(blocks)["blocks"]["code"] == "scheduleFailed"
    ran = []
    tick(blocks, 4, execute=lambda *a: ran.append(a))
    assert ran == []
    schedule.resume(blocks, "blocks", now=minutes(4))
    tick(blocks, 5)
    assert count(blocks, "s.first") == 1


def test_a_failure_which_passes_pauses_nothing(blocks):
    for n in range(1, 6):
        tick(blocks, n, execute=failing(Gone))
    assert paused(blocks) == {}


def test_what_only_a_person_can_clear_pauses_at_once(blocks):
    tick(blocks, 1, execute=failing(Person))
    assert "blocks" in paused(blocks)


def test_a_rollback_pauses_the_job_which_writes_the_table(blocks):
    tick(blocks, 1)
    assert schedule.rolled_back(blocks, "s.second") == ["blocks"]
    put(blocks, "in/b.csv", "id\n2\n")
    tick(blocks, 2)
    assert count(blocks, "s.first") == 1
    assert paused(blocks)["blocks"]["code"] == "scheduleRolledBack"


def test_a_file_still_being_written_waits(blocks):
    put(blocks, "in/b.csv", "id\n2\n", age=0)
    tick(blocks, 1)
    assert count(blocks, "s.first") == 1
    os.utime(blocks / "in/b.csv", (1, 1))
    tick(blocks, 2)
    assert count(blocks, "s.first") == 2


def test_a_broken_file_starts_nothing_new_and_finishes_what_goes(blocks):
    started = []

    def start(root, key):
        started.append(key)

    schedule.tick(blocks, now=minutes(1), start=start, require_switch=False)
    assert started == ["job.blocks"]
    killed(blocks, "started", 1)
    plan(blocks, "<<<<<<< ours\njobs:\n")
    schedule.tick(blocks, now=minutes(2), start=start, require_switch=False)
    assert started == ["job.blocks"] * 2
    tick(blocks, 2)
    assert count(blocks, "s.first") == 1
    schedule.tick(blocks, now=minutes(3), start=start, require_switch=False)
    assert len(started) == 2
    assert schedule.status(blocks, now=minutes(3))["file"] == "broken"


def test_nothing_is_started_where_the_switch_is_off(blocks):
    started = []
    schedule.tick(blocks, now=minutes(1), start=lambda *a: started.append(a))
    assert started == []


def dated(root, timing):
    add(
        root,
        "daily",
        "run_date: {days_ago: 0}\n"
        "collect:\n  b: {path: 'days/{run_date}/*.csv', only_new: true}\n"
        "serve:\n  s.days: {from: b, mode: append}\n",
    )
    plan(root, f"timezone: UTC\njobs:\n  daily: {timing}\n")


def test_what_arrives_before_midnight_is_read_after_it(root):
    dated(root, "{every: 5m}")
    night = datetime(2026, 3, 10, 23, 50, tzinfo=timezone.utc)

    def at(n):
        schedule.tick_one(root, "job.daily", now=night + timedelta(minutes=n))

    put(root, "days/2026-03-10/a.csv", "id\n1\n")
    at(0)
    at(5)
    put(root, "days/2026-03-10/late.csv", "id\n2\n")  # At 23:57.
    put(root, "days/2026-03-11/b.csv", "id\n3\n")
    at(10)
    assert count(root, "s.days") == 2
    at(15)
    assert count(root, "s.days") == 3
    assert "owed" not in state(root, "job.daily")


def test_dates_without_a_run_are_listed_with_a_command(root):
    dated(root, '{daily: "12:00"}')

    def at(day):
        now = datetime(2026, 3, day, 12, 0, tzinfo=timezone.utc)
        schedule.tick_one(root, "job.daily", now=now)

    for day in range(10, 15):
        put(root, f"days/2026-03-{day}/a.csv", f"id\n{day}\n")
    at(9)
    at(10)
    at(14)  # Asleep on 11, 12 and 13.
    assert count(root, "s.days") == 2
    now = datetime(2026, 3, 14, 13, 0, tzinfo=timezone.utc)
    (missed,) = schedule.status(root, now=now)["missed"]
    assert missed["dates"] == ["2026-03-11", "2026-03-12", "2026-03-13"]
    # A table which appends takes no range of days.
    assert missed["commands"][0] == "icebrewer run daily --date 2026-03-11"
    jobs.run(root, "daily", date="2026-03-11")
    (missed,) = schedule.status(root, now=now)["missed"]
    assert missed["dates"] == ["2026-03-12", "2026-03-13"]
    # What the run of all jobs loaded was not missed either.
    chains.run_all(root, date="2026-03-12")
    (missed,) = schedule.status(root, now=now)["missed"]
    assert missed["dates"] == ["2026-03-13"]


def test_a_refused_job_leaves_the_rest_of_all(root):
    add(root, "blocks", BLOCKS)
    add(
        root,
        "bad",
        "collect:\n  b: {path: 'in/*.csv'}\nserve:\n  s.bad: {from: b, mode: append}\n",
    )
    add(
        root,
        "after_bad",
        "after: [bad]\ncollect:\n  b: {table: s.bad}\n"
        "serve:\n  s.copy: {from: b, mode: overwrite}\n",
    )
    plan(root, "all: {every: 1m}\n")
    put(root, "in/a.csv", "id\n1\n")
    tick(root, 0, "all")
    tick(root, 1, "all")
    assert count(root, "s.first") == 1
    assert count(root, "s.bad") == 0 and count(root, "s.copy") == 0
    (line,) = schedule.status(root, now=minutes(1))["entries"]
    assert [x["code"] for x in line["left_out"]] == ["scheduleAppend"]
    assert line["not_running"] == ["after_bad", "bad"]


def test_a_job_run_alone_takes_the_date_of_its_parent(root):
    add(
        root,
        "first",
        "run_date: {days_ago: 3}\ncollect:\n  b: {path: 'in/*.csv'}\n"
        "serve:\n  s.first: {from: b, mode: overwrite}\n",
    )
    add(
        root,
        "then",
        "after: [first]\nrun_date: {days_ago: 1}\n"
        "collect:\n  b: {table: s.first}\n"
        "serve:\n  s.then: {from: b, mode: overwrite}\n",
    )
    put(root, "in/a.csv", "id\n1\n")
    jobs.run(root, "first", "af-1", only=True, now=START)
    assert jobs.run(root, "then", "af-1", only=True, now=START)["run_date"] == "2026-03-07"


DAY = 24 * 60


@pytest.mark.parametrize("ahead", [60, 3650 * DAY])
def test_a_clock_which_was_ahead_repairs_itself(blocks, ahead):
    tick(blocks, 1)
    put(blocks, "in/b.csv", "id\n2\n")
    tick(blocks, ahead)  # One tick under a wrong clock.
    assert count(blocks, "s.first") == 2
    put(blocks, "in/c.csv", "id\n3\n")
    # The clock is right again: the tick finds something to do, and runs nothing.
    started = []
    schedule.tick(
        blocks, now=minutes(2), require_switch=False,
        start=lambda root, key: started.append(key),
    )
    assert started == ["job.blocks"]
    tick(blocks, 2)
    assert count(blocks, "s.first") == 2 and state(blocks)["pending"] == []
    assert state(blocks)["handled"] == minutes(2).isoformat()
    for lang, word in (("en", "set back"), ("ko", "시계")):
        report = schedule.status(blocks, lang, now=minutes(2))
        (said,) = [w for w in report["warnings"] if w["code"] == "scheduleClock"]
        assert word in said["text"]
    tick(blocks, 3)
    assert count(blocks, "s.first") == 3
    # Its ID is another than one which the wrong clock may have used.
    assert state(blocks)["last"]["id"] == "sched-blocks-20260310T1003Z-again202603101002"
    # A time which ran under the wrong clock comes: it loads what is new, once.
    put(blocks, "in/d.csv", "id\n4\n")
    tick(blocks, 60)
    tick(blocks, 60)
    assert (count(blocks, "s.first"), count(blocks, "s.second")) == (4, 4)
    later = schedule.status(blocks, now=minutes(2 * DAY))
    assert all(w["code"] != "scheduleClock" for w in later["warnings"])


def test_a_clock_which_steps_back_a_little_only_waits(blocks):
    tick(blocks, 1)
    tick(blocks, 0.9)
    assert state(blocks)["handled"] == minutes(1).isoformat()
    assert "clock" not in schedule_state.read(blocks)


def test_what_was_listed_under_the_wrong_clock_is_forgotten(blocks):
    entry = schedule.plan_of(blocks)[0].entry("job.blocks")
    now = minutes(2)
    state_ = dict(
        timing=entry.timing,
        handled=minutes(9 * DAY).isoformat(),
        pending=[dict(id="later", at=minutes(9 * DAY).isoformat(), starts=0)],
        read=dict(at=minutes(9 * DAY).isoformat(), dates={"blocks": "2026-03-19"}),
        owed=dict(at=minutes(9 * DAY).isoformat(), dates={"blocks": "2026-03-18"}),
    )
    data = dict(missed={"blocks": ["2026-03-09", "2026-03-15"]})
    schedule.listed(entry, state_, data, lambda at: {"blocks": "2026-03-10"}, now)
    assert state_["pending"] == [] and "read" not in state_ and "owed" not in state_
    assert data["missed"] == {"blocks": ["2026-03-09"]}


def test_a_scheduled_run_is_in_the_record_where_there_are_accounts(root):
    add(root, "blocks", BLOCKS)
    put(root, "in/a.csv", "n\n1\n")
    plan(root, "jobs:\n  blocks: {every: 1h}\n")
    tick(root, 0)
    assert not (root / ".icebrewer" / "access.db").exists()
    accounts.Store(root).first_admin(None, True)
    tick(root, 61)
    rows = accounts.Store(root).audit_list("schedule", days=36500)["rows"]
    assert [(r["action"], r["job"], r["kind"]) for r in rows] == [
        ("run", "blocks", "run")
    ]
