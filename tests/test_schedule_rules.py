"""What a schedule may run, what it says to the webhooks, and the rest around
the tick."""
# ruff: noqa: F811  (fixtures of another test file)

from datetime import datetime, timedelta, timezone

import pytest

from icebrewer import jobs, notify, pipeline, schedule, schedule_file, schedule_rules

from test_schedule_tick import (  # noqa: F401  The project folder of the ticks.
    BLOCKS,
    START,
    Wrong,
    add,
    count,
    failing,
    minutes,
    plan,
    put,
    root,
    state,
    tick,
)


def judged(text, timing="every: 5m"):
    doc = pipeline.compile_graph(pipeline.parse(text))
    zone = "timezone: UTC\n"
    entry = schedule_file.parse(f"{zone}jobs:\n  a: {{{timing}}}\n").entries[0]
    refused, noted = schedule_rules.judge(doc, entry)
    return [k for k, _ in refused], [k for k, _ in noted]


def one(path, mode, date=""):
    return (
        f"{date}collect:\n  b: {{path: '{path}'}}\n"
        f"serve:\n  s.a: {{from: b, mode: {mode}}}\n"
    )


DATED = "run_date: {days_ago: 1}\n"


@pytest.mark.parametrize(
    "text,timing,refused,noted",
    [
        (one("a.csv", "overwrite"), "every: 5m", [], []),
        (one("a.csv", "append"), "every: 5m", ["scheduleAppend"], []),
        (one("a.csv", "create"), "every: 5m", ["scheduleCreate"], []),
        # The daily delivery: once a day, after its date has ended.
        (one("{run_date}.csv", "append", DATED), "daily: '03:00'", [], ["scheduleDaily"]),
        (one("{run_date}.csv", "append", DATED), "every: 24h", ["scheduleAppend"], []),
        (
            one("{run_date}.csv", "append", "run_date: {days_ago: 0}\n"),
            "daily: '03:00'",
            ["scheduleAppend"],
            [],
        ),
        (one("a.csv", "append", DATED), "daily: '03:00'", ["scheduleAppend"], []),
    ],
)
def test_the_rule_of_append_and_create(text, timing, refused, noted):
    assert judged(text, timing) == (refused, noted)


def test_a_looked_up_table_does_not_add_rows_again():
    text = (
        "collect:\n  b: {path: 'in/*.csv', only_new: true}\n  c: {path: c.csv}\n"
        "transform:\n  d: {join: [b, c], by: id, how: left}\n"
        "serve:\n  s.a: {from: d, mode: append}\n"
    )
    assert judged(text) == ([], [])


def test_a_job_which_is_not_registered(root):
    add(root, "blocks", BLOCKS)
    plan(root, "jobs:\n  gone: {every: 1m}\n")
    (line,) = schedule.status(root, now=START)["entries"]
    assert [x["code"] for x in line["left_out"]] == ["scheduleUnknown"]
    tick(root, 1, "job.gone")


def test_table_care_has_an_entry_of_its_own(root):
    add(root, "blocks", BLOCKS)
    put(root, "in/a.csv", "id\n1\n")
    jobs.run(root, "blocks")
    plan(root, "maintain: {every: 1h, keep_days: 7}\n")
    tick(root, 0, "maintain")
    tick(root, 60, "maintain")
    assert state(root, "maintain")["last"]["status"] == "success"
    assert state(root, "maintain")["last"]["id"] == "sched-maintain-20260310T1100Z"
    assert count(root, "s.first") == 1


def test_messages_of_a_streak_of_failures(root, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "deliver", lambda to, summary: sent.append(summary))
    add(root, "blocks", "notify: {to: ops, on: [success, failure]}\n" + BLOCKS)
    plan(root, "jobs:\n  blocks: {every: 1m}\n")
    put(root, "in/a.csv", "id\n1\n")
    tick(root, 0)
    tick(root, 1)
    assert sent == []  # A success says nothing.
    put(root, "in/b.csv", "id\n2,3,4\n")  # A row which does not fit.
    tick(root, 2)
    tick(root, 3)
    assert [m["result"] for m in sent] == ["failure"]
    put(root, "in/b.csv", "id\n2\n")
    tick(root, 4)
    tick(root, 5)
    assert [m["result"] for m in sent] == ["failure", "success"]
    for n in (6, 7, 8):
        tick(root, n, execute=failing(Wrong))
    assert "paused after a failure" in sent[-1]["reason"]


def test_only_the_named_variables_are_read_from_the_file(root, tmp_path, monkeypatch):
    from icebrewer import schedule_state

    monkeypatch.delenv("ICEBREWER_TEST_TOKEN", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin")
    secrets = tmp_path / "env"
    secrets.write_text("# a note\nexport ICEBREWER_TEST_TOKEN='x y'\nPATH=/nowhere\n")
    schedule_state.set_switch(root, dict(env_file=str(secrets)))
    schedule.environment(root)
    import os

    assert os.environ["ICEBREWER_TEST_TOKEN"] == "x y" and os.environ["PATH"] == "/usr/bin"
    monkeypatch.delenv("ICEBREWER_TEST_TOKEN")


def test_an_entry_removed_with_a_run_which_had_not_ended(root, capsys):
    add(root, "blocks", BLOCKS)
    plan(root, "jobs:\n  blocks: {every: 1m}\n")
    put(root, "in/a.csv", "id\n1\n")
    tick(root, 0)

    def stopped(*a):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        tick(root, 1, execute=stopped)
    assert state(root)["pending"][0]["starts"] == 0
    from icebrewer import schedule_state

    with schedule_state.edit(root) as data:
        data["entries"]["job.blocks"]["pending"][0]["starts"] = 1
    plan(root, "jobs: {}\n")
    schedule.tick(root, now=minutes(2), start=None, require_switch=False)
    assert "removed from the schedule" in capsys.readouterr().err


def test_a_run_which_goes_on_is_told_of_once(root, capsys):
    from icebrewer import schedule_state

    add(root, "blocks", BLOCKS)
    plan(root, "jobs:\n  blocks: {every: 5m}\n")
    now = datetime.now(timezone.utc)
    with schedule_state.edit(root) as data:
        data["entries"] = {"job.blocks": dict(running=dict(since=now.isoformat()))}
    with schedule_state.entry_lock(root, "job.blocks"):
        for hours, said in ((0.5, 0), (2, 1), (3, 0)):
            later = now + timedelta(hours=hours)
            schedule.tick(root, now=later, start=None, require_switch=False)
            assert capsys.readouterr().err.count("has been running since") == said


def test_a_job_refused_in_a_run_of_all_still_runs_by_hand(root):
    add(
        root,
        "total",
        "collect:\n  b: {path: 'in/*.csv', only_new: true}\n"
        "transform:\n  t: {from: b, group_by: id, metrics: {n: count(*)}}\n"
        "serve:\n  s.total: {from: t, mode: upsert, key: id}\n",
    )
    put(root, "in/a.csv", "id\n1\n")
    from icebrewer import chains

    report = chains.run_all(root, now=START, scheduled=START)
    assert "scheduled run refuses" in report["jobs"]["total"]["error"]
    assert jobs.run(root, "total")["status"] == "success"


def test_a_loop_which_ticks_counts_as_on(root):
    add(root, "blocks", BLOCKS)
    plan(root, "jobs:\n  blocks: {every: 1m}\n")
    assert schedule.status(root, now=START)["on"] is False
    schedule.tick(root, now=START, start=lambda *a: None, require_switch=False)
    report = schedule.status(root, now=minutes(1))
    assert report["on"] and report["entries"][0]["state"] == "waiting"
    assert schedule.status(root, now=minutes(10))["on"] is False
