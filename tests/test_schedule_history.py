"""What history says of scheduled runs: one run is one line also when it was
interrupted, quiet runs are one line, and the schedule file is recorded."""
# ruff: noqa: F811  (fixtures of another test file)

from datetime import timedelta

import pytest

from icebrewer import jobs, schedule, schedule_state

from test_schedule_tick import (  # noqa: F401  The project folder of the ticks.
    BLOCKS,
    add,
    blocks,
    count,
    killed,
    minutes,
    plan,
    put,
    root,
    state,
    tick,
)


def runs(root, name="blocks"):
    return jobs.logs(root, name)


def test_quiet_runs_are_one_line(blocks):
    tick(blocks, 1)
    for n in (2, 3, 4):
        tick(blocks, n)
    newest, loaded = runs(blocks)
    assert newest["run_id"] == "sched-blocks-20260310T1004Z"
    assert newest["quiet"] == dict(
        runs=3, first=minutes(2).isoformat(), last=minutes(4).isoformat()
    )
    assert loaded["scheduled"] == minutes(1).isoformat() and "quiet" not in loaded
    # A run by hand stands between them.
    jobs.run(blocks, "blocks")
    tick(blocks, 5)
    assert [r.get("quiet", {}).get("runs") for r in runs(blocks)] == [1, None, 3, None]
    # One run asked for by its ID is that run.
    assert jobs.logs(blocks, "blocks", "sched-blocks-20260310T1002Z")["quiet"]["runs"] == 1


@pytest.mark.parametrize("point", ["between_tables", "before_outcome", "sigterm"])
def test_an_interrupted_run_is_one_line(blocks, point):
    killed(blocks, point, 1)
    tick(blocks, 1)
    (run,) = runs(blocks)
    assert run["status"] == "success" and run["run_id"] == "sched-blocks-20260310T1001Z"
    assert len(run.get("attempts", [])) == (point != "before_outcome")
    assert (count(blocks, "s.first"), count(blocks, "s.second")) == (1, 1)


def test_a_date_loaded_after_it_was_missed_says_so(root):
    add(
        root,
        "daily",
        "run_date: {days_ago: 0}\n"
        "collect:\n  b: {path: 'days/{run_date}/*.csv', only_new: true}\n"
        "serve:\n  s.days: {from: b, mode: append}\n",
    )
    plan(root, 'timezone: UTC\njobs:\n  daily: {daily: "12:00"}\n')
    for day in (10, 11, 12):
        put(root, f"days/2026-03-{day}/a.csv", f"id\n{day}\n")
    start = minutes(0).replace(day=9, hour=12)
    for after in (0, 1, 3):
        schedule.tick_one(root, "job.daily", now=start + timedelta(days=after))
    jobs.run(root, "daily", date="2026-03-11")
    newest = runs(root, "daily")[0]
    assert newest["filled"] is True and "scheduled" not in newest


def test_a_follower_of_a_failed_job_has_missed_its_date(root):
    add(
        root,
        "first",
        "run_date: {days_ago: 1}\ncollect:\n  b: {path: 'in/{run_date}.csv'}\n"
        "serve:\n  s.first: {from: b, mode: overwrite}\n",
    )
    add(
        root,
        "then",
        "after: [first]\nrun_date: {days_ago: 1}\n"
        "collect:\n  b: {table: s.first}\n"
        "serve:\n  s.then: {from: b, mode: overwrite}\n",
    )
    plan(root, 'timezone: UTC\njobs:\n  first: {daily: "12:00"}\n')
    noon = minutes(0).replace(hour=12)
    schedule.tick_one(root, "job.first", now=noon)
    schedule.tick_one(root, "job.first", now=noon + timedelta(days=1))  # No file.
    missed = schedule_state.read(root)["missed"]
    assert missed == {"first": ["2026-03-10"], "then": ["2026-03-10"]}
    report = schedule.status(root, now=noon + timedelta(days=1))
    assert [m["job"] for m in report["missed"]] == ["first", "then"]


def test_the_schedule_file_is_recorded(root, tmp_path, monkeypatch):
    from icebrewer import job_history

    monkeypatch.setenv("HOME", str(tmp_path))
    add(root, "blocks", BLOCKS)
    plan(root, "jobs:\n  blocks: {every: 1m}\n")
    assert job_history.record(root)["record"]
    plan(root, "jobs:\n  blocks: {every: 5m}\n")
    thread = job_history.schedule_saved(root)
    if thread:  # A repository made here records by itself.
        thread.join(30)
    else:
        job_history.record(root)
    repo = job_history.find(root)
    name = "icebrewer-schedule.yaml"
    held = repo.blobs([(repo.tip(), name)])[(repo.tip(), name)]
    assert b"every: 5m" in held
