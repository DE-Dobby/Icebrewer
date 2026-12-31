"""Who runs a schedule: this computer or Airflow, and which DAG file Airflow has."""
# ruff: noqa: F811  (fixtures of another test file)

import json
import subprocess
import sys
from datetime import datetime
from types import SimpleNamespace

import pytest

from icebrewer import (
    access,
    airflow_dag,
    chains,
    history_api,
    jobs,
    schedule,
    schedule_api,
    schedule_file,
    schedule_install,
    schedule_state,
    storage,
)
from test_schedule_api import pages
from test_schedule_install import Fake, args
from test_schedule_tick import add, blocks, count, minutes, plan, put, root, state  # noqa: F401

CLI = [sys.executable, "-c", "from icebrewer.cli import main; main()"]
EVERY = 'timezone: UTC\njobs:\n  blocks: {every: "5m"}\nmaintain: {daily: "04:00"}\n'


@pytest.fixture
def computer(tmp_path, monkeypatch):
    fake = Fake(tmp_path / "home", "linux")
    monkeypatch.setattr(
        schedule_install.System, "here", classmethod(lambda cls: fake.system)
    )
    return fake


@pytest.fixture
def followed(blocks, computer):
    """Turned on here, with a time which has passed."""
    plan(blocks, EVERY)
    schedule_install.on(blocks, args(), computer.system)
    schedule.tick(blocks, now=minutes(1), start=lambda *_: None)
    assert "schedule tick" in computer.table
    return blocks


def to(root, place):
    return schedule_api.change_place(root, place, "en")


def text(root):
    return (root / "icebrewer-schedule.yaml").read_text()


def test_the_line_of_the_file():
    assert schedule_file.parse("runs_on: airflow\n").runs_on == "airflow"
    assert schedule_file.parse("jobs: {}\n").runs_on is None
    for wrong in ("here", "Airflow", "", "[airflow]"):
        with pytest.raises(ValueError, match="runs_on takes airflow"):
            schedule_file.parse(f"runs_on: {wrong}\n")
    # A mistake on another line starts nothing either.
    assert schedule_file.runs_on("runs_on: airflow\njobs: [\n") == "airflow"


def test_nothing_of_this_computer_starts_it(followed, computer, capsys):
    started = []
    plan(followed, "runs_on: airflow\n" + EVERY)
    with pytest.raises(ValueError, match="Airflow runs this schedule"):
        schedule_install.on(followed, args(), computer.system)
    with pytest.raises(ValueError, match="Airflow runs this schedule"):
        schedule_install.install(followed, {}, computer.system)
    # The entry which is still there, or the one of another computer.
    for n in (60, 61):
        assert schedule.tick(followed, now=minutes(n), start=lambda *a: started.append(a)) == []
    assert capsys.readouterr().err.count("Airflow runs this schedule") == 1
    assert schedule.tick_one(followed, "job.blocks", now=minutes(62)) is None
    assert schedule.tick_one(followed, "maintain", now=minutes(62)) is None
    assert started == []
    report = schedule.status(followed, now=minutes(63))
    assert report["runs_on"] == "airflow" and not report["on"]
    assert not report["missed"] and not report["paused"]
    assert [e["halt"] for e in report["entries"]] == [None, None]


def test_schedule_run_stays_up_and_goes_on_when_changed_back(followed, computer, capsys):
    """As in a container: nothing fails, it says why once, and no time which
    passed meanwhile is caught up."""
    started = []

    def tick(n):
        return schedule.tick(
            followed, now=minutes(n), start=lambda *a: started.append(a[1]),
            require_switch=False,
        )

    to(followed, "airflow")
    assert tick(30) == [] and tick(31) == []
    assert capsys.readouterr().err.count("Airflow runs") == 1
    assert schedule.status(followed, now=minutes(31))["waiting"]
    found = to(followed, "here")
    assert "scheduler which is running" in found["notice"] or found["notice"]
    tick(90)
    schedule.tick_one(followed, "job.blocks", now=minutes(90))
    assert state(followed)["pending"] == []
    assert not schedule_state.read(followed).get("missed")


def test_a_run_which_goes_on_ends_and_no_other_starts(followed, computer):
    schedule.tick_one(followed, "job.blocks", now=minutes(1))  # First sight.
    ran = []

    def execute(root, plan_, entry, run, found, out, streak):
        ran.append(run["id"])
        with schedule_state.edit(root) as data:
            data["entries"][entry.key]["pending"].append(dict(run, id="next", starts=0))
        plan(root, "runs_on: airflow\n" + EVERY)
        return {name: None for name in found}

    schedule.tick_one(followed, "job.blocks", now=minutes(10), execute=execute)
    assert len(ran) == 1 and state(followed)["last"]["status"] == "success"


def test_a_run_by_hand_and_the_command_of_the_dag_still_work(followed, computer):
    to(followed, "airflow")
    put(followed, "in/a.csv", "x\n1\n")
    command = [*CLI, "--root", str(followed), "run", "blocks", "--only"]
    command += ["--run-id", "af-d-1", "--at", minutes(5).isoformat(), "--json"]
    subprocess.run(command, check=True, capture_output=True, cwd=followed)
    assert count(followed, "s.first") == 1
    # A second try of the task loads nothing twice.
    subprocess.run(command, check=True, capture_output=True, cwd=followed)
    assert count(followed, "s.first") == 1
    # Pauses of this computer do not hold it back.
    schedule.pause(followed, "blocks")
    put(followed, "in/b.csv", "x\n2\n")
    command[command.index("af-d-1")] = "af-d-2"
    subprocess.run(command, check=True, capture_output=True, cwd=followed)
    assert count(followed, "s.first") == 2
    report = schedule.status(followed, now=minutes(9))
    line = next(e for e in report["entries"] if e["key"] == "job.blocks")
    assert line["last"]["by"] == "airflow" and line["last"]["id"] == "af-d-2"
    assert line["last"]["status"] == "success" and line["state"] == "waiting"
    assert jobs.logs(followed, "blocks", run_id="af-d-2")["airflow"] is True


def test_changing_turns_this_computer_off_and_back_turns_nothing_on(followed, computer):
    found = to(followed, "airflow")
    assert found["saved"] and found["turned_off"]
    assert computer.table == "" and schedule_state.switch(followed) is None
    assert "runs_on: airflow" in text(followed)
    assert to(followed, "airflow")["turned_off"] is False  # Nothing was on.
    found = to(followed, "here")
    assert "pause or remove the DAGs" in found["notice"]
    assert "runs_on" not in text(followed)
    assert schedule_state.switch(followed) is None and computer.table == ""


def test_nothing_changes_where_turning_off_fails(followed, computer):
    computer.broken = True
    before = text(followed)
    with pytest.raises(ValueError, match="nothing was changed"):
        to(followed, "airflow")
    assert text(followed) == before and schedule_state.switch(followed)


def test_saving_the_text_turns_it_off_too_and_only_for_the_administrator(followed, computer):
    body = dict(text="runs_on: airflow\n" + EVERY)
    body["revision"] = schedule_api._revision(followed)[1]
    person = SimpleNamespace(
        admin=False, permissions={"jobs.edit", "jobs.run", "tables.maintain"}, name="e"
    )
    with access.acting(person), pytest.raises(ValueError, match="administrator"):
        schedule_api.request(followed, "schedule_save", body, "en")
    assert schedule_state.switch(followed)
    assert schedule_api.request(followed, "schedule_save", body, "en")["saved"]
    assert schedule_state.switch(followed) is None and computer.table == ""


def test_the_command_says_who_runs_it(followed, computer, capsys):
    from icebrewer import schedule_cli

    def command(*words):
        schedule_cli.command(
            followed,
            SimpleNamespace(
                lang="en", action="runs-on", name=words[0] if words else None,
                one=None, only_print=False, env_file=None, every=False, json=False,
            ),
        )
        return capsys.readouterr().out

    assert "off on this computer" in command("airflow")
    assert "DAGs" in command("here")
    with pytest.raises(ValueError, match="runs-on airflow"):
        command("somewhere")


DAILY = (
    "run_date: {days_ago: 1}\ncollect:\n  b: {path: 'in/{run_date}.csv'}\n"
    "serve:\n  s.daily: {from: b, mode: append}\n"
)


def states(root):
    return airflow_dag.held_by_airflow(root, schedule.plan_of(root)[0])


def take(root, job=None, **options):
    options = dict(worker_root=None, executable=None, queue=None) | options
    said, _, marks = airflow_dag.made(root, job=job, **options)
    airflow_dag.taken(root, airflow_dag.fingerprint(job, options, marks))


@pytest.fixture
def two(blocks):
    add(blocks, "other", "collect:\n  b: {path: 'in/*.csv'}\nserve:\n  s.o: {from: b, mode: overwrite}\n")
    plan(blocks, 'timezone: UTC\njobs:\n  blocks: {every: 5m}\n  other: {daily: "03:00"}\n')
    return blocks


def test_which_file_airflow_has(two):
    def entries():
        return states(two)["entries"]

    assert entries() == {"job.blocks": "none", "job.other": "none"}
    take(two, job="blocks")
    assert entries() == {"job.blocks": "current", "job.other": "none"}
    take(two, queue="q", worker_root="/srv/p")
    assert entries() == {"job.blocks": "current", "job.other": "current"}
    plan(two, 'timezone: UTC\njobs:\n  blocks: {every: 10m}\n  other: {daily: "03:00"}\n')
    assert entries() == {"job.blocks": "old", "job.other": "current"}
    plan(two, 'timezone: Asia/Seoul\njobs:\n  blocks: {every: 10m}\n  other: {daily: "03:00"}\n')
    assert entries()["job.other"] == "old"
    plan(two, "jobs:\n  blocks: {every: 5m}\n")
    assert states(two)["removed"] == ["other"]
    take(two)
    assert states(two) == dict(entries={"job.blocks": "current"}, removed=[])


def test_a_job_which_waits_for_another_marks_the_entry_old(two):
    take(two)
    add(two, "later", "after: [blocks]\ncollect:\n  b: {table: s.first}\nserve:\n  s.l: {from: b, mode: overwrite}\n")
    assert states(two)["entries"] == {"job.blocks": "old", "job.other": "current"}


def test_a_file_changed_after_it_was_shown_is_not_current(two, computer, monkeypatch):
    def use(post):
        shown = post("/schedule_airflow", {})
        plan(two, 'timezone: UTC\njobs:\n  blocks: {every: 10m}\n  other: {daily: "03:00"}\n')
        found = post("/schedule_airflow_taken", dict(job=None, fingerprint=shown["fingerprint"]))
        assert found["airflow"]["entries"] == {"job.blocks": "old", "job.other": "current"}

    pages(monkeypatch, two, use)


def test_the_terminal_takes_the_file_it_prints(two):
    subprocess.run([*CLI, "--root", str(two), "airflow"], check=True, capture_output=True, cwd=two)
    assert set(states(two)["entries"].values()) == {"current"}


def test_the_calls_of_the_page(followed, computer, monkeypatch):
    add(followed, "dated", "run_date: {days_ago: 1}\ncollect:\n  b: {path: 'in/*.csv'}\nserve:\n  s.d: {from: b, mode: overwrite}\n")
    plan(followed, 'timezone: UTC\njobs:\n  dated: {every: 1h}\n  blocks: {cron: "0 0 */2 * 1"}\n')

    def use(post):
        shown = post("/schedule_list")
        assert shown["runs_on"] == "here" and shown["airflow"]["removed"] == []
        body = dict(place="airflow", revision=shown["revision"])
        assert post("/schedule_place", dict(body, revision="old"))["conflict"]
        assert "runs_on" not in text(followed)
        found = post("/schedule_place", body)
        assert found["saved"] and found["turned_off"] and found["runs_on"] == "airflow"
        lines = {e["key"]: e for e in found["entries"]}
        assert [x["code"] for x in lines["job.dated"]["left_out"]] == ["airflowDated"]
        assert [x["code"] for x in lines["job.blocks"]["left_out"]] == ["airflowDays"]
        assert {e["halt"] for e in found["entries"]} == {None}
        assert post("/schedule_job", dict(job="blocks"))["runs_on"] == "airflow"
        assert "Airflow" in post("/schedule_entry", {})["error"]

    pages(monkeypatch, followed, use)


def test_a_rolled_back_table_says_to_pause_the_dag(blocks, computer):
    plan(blocks, "runs_on: airflow\n" + EVERY)
    assert schedule.rolled_back(blocks, "s.first") == ["blocks"]


# The guard asks the table which exists now, not how an earlier run ended.

MARCH_10 = "2026-03-10T03:00:00+00:00"
MARCH_11 = "2026-03-11T03:00:00+00:00"


@pytest.fixture
def daily(blocks):
    put(blocks, "in/2026-03-09.csv", "id\n1\n")
    put(blocks, "in/2026-03-10.csv", "id\n2\n")
    add(blocks, "daily", DAILY)
    return blocks


def go(root, run_id, at=MARCH_10, job="daily", date=None):
    moment = datetime.fromisoformat(at)
    scheduled = moment if run_id else None
    return jobs.run(root, job, run_id, now=moment, scheduled=scheduled, date=date)


def loaded_step(result, name):
    return next(s for s in result["steps"].values() if s.get("table") == name)


def kinds(result, name="s.daily"):
    account = loaded_step(result, name).get("account", {})
    return [w["kind"] for w in account.get("warnings", ())]


def skipped(result, name="s.daily"):
    said = loaded_step(result, name)
    return said.get("outcome") == "already_loaded" and kinds(result, name) == ["dayThere"]


def table(root, name="s.daily"):
    return storage.catalog(root).load_table(name)


@pytest.mark.parametrize(
    "first,second",
    [("sched-daily-1", "af-d-1"), ("af-d-1", "sched-daily-1"), ("af-d-1", "af-d-2")],
)
def test_a_date_is_added_once_by_either_scheduler(daily, first, second):
    go(daily, first)
    again = go(daily, second)
    assert again["status"] == "success" and skipped(again)
    assert count(daily, "s.daily") == 1
    history = jobs.logs(daily, "daily", run_id=second)
    step = loaded_step(history, "s.daily")
    assert step["outcome"] == "already_loaded"
    assert step["account"]["warnings"] == [
        dict(
            kind="dayThere",
            table="s.daily",
            date="2026-03-09",
            job="daily",
            twice="s.daily",
        )
    ]
    # Another date is loaded.
    go(daily, second + "-next", MARCH_11)
    assert count(daily, "s.daily") == 2


def test_a_run_by_hand_and_a_chosen_date_load_as_before(daily):
    go(daily, None)
    # What a hand loaded holds nothing back.
    assert not skipped(go(daily, "af-d-1"))
    go(daily, None)
    assert not skipped(go(daily, "sched-daily-1", date="2026-03-09"))
    assert count(daily, "s.daily") == 4


def test_the_command_of_a_dag_task_says_the_date_was_there(daily):
    go(daily, "sched-daily-1")
    command = [*CLI, "--root", str(daily), "run", "daily", "--only"]
    command += ["--run-id", "af-d-1", "--at", MARCH_10]
    done = subprocess.run(
        command, check=True, capture_output=True, cwd=daily, text=True
    )
    assert "was there already" in done.stdout + done.stderr
    assert count(daily, "s.daily") == 1


def test_a_partial_run_is_completed_and_nothing_doubles(blocks):
    put(blocks, "in/2026-03-09.csv", "id\n1\n")
    put(blocks, "c/2026-03-08.csv", "id\n7\n")
    add(
        blocks,
        "two",
        "run_date: {days_ago: 1}\ncollect:\n  b: {path: 'in/{run_date}.csv'}\n"
        "  c: {path: 'c/{run_date}.csv'}\nserve:\n"
        "  s.a: {from: b, mode: append}\n  s.c: {from: c, mode: append}\n",
    )
    with pytest.raises(Exception):
        go(blocks, "sched-two-1", job="two")
    assert count(blocks, "s.a") == 1
    put(blocks, "c/2026-03-09.csv", "id\n8\n")
    done = go(blocks, "af-two-1", job="two")
    assert skipped(done, "s.a") and not kinds(done, "s.c")
    assert count(blocks, "s.a") == 1 and count(blocks, "s.c") == 1


def test_a_table_made_anew_or_rolled_back_is_loaded(daily):
    go(daily, "sched-daily-1")
    storage.catalog(daily).drop_table("s.daily")
    assert not kinds(go(daily, "af-d-1"))
    assert count(daily, "s.daily") == 1
    # Clear of the same task: what it did is known by its run ID.
    assert loaded_step(go(daily, "af-d-1"), "s.daily")["outcome"] == "already_loaded"
    storage.catalog(daily).drop_table("s.daily")
    assert not kinds(go(daily, "af-d-1"))
    assert count(daily, "s.daily") == 1
    go(daily, "sched-daily-2", MARCH_11)
    current = table(daily)
    before = current.current_snapshot().parent_snapshot_id
    current.manage_snapshots().rollback_to_snapshot(before).commit()
    assert not kinds(go(daily, "af-d-2", MARCH_11))
    assert count(daily, "s.daily") == 2


def test_another_target_of_the_job_is_loaded(daily):
    go(daily, "sched-daily-1")
    add(daily, "daily", DAILY.replace("s.daily", "s.new"))
    assert not kinds(go(daily, "af-d-1"), "s.new")
    assert count(daily, "s.new") == 1


# Delivered is delivered: what was corrected since is not appended again.


@pytest.mark.parametrize("keys", ["id == 1", "id > 0"])
def test_deleted_rows_do_not_bring_the_day_back(daily, keys):
    go(daily, "sched-daily-1")
    go(daily, "sched-daily-2", MARCH_11)
    table(daily).delete("id == 1")
    assert skipped(go(daily, "af-d-1"))
    assert count(daily, "s.daily") == 1


@pytest.mark.parametrize(
    "load",
    ["mode: upsert, key: [id]", "mode: replace_date, date_column: day"],
)
def test_a_later_correction_by_another_job_does_not_either(blocks, load):
    put(blocks, "in/2026-03-09.csv", "id,day\n1,2026-03-09\n")
    put(blocks, "fix.csv", "id,day\n1,2026-03-09\n2,2026-03-09\n")
    add(blocks, "daily", DAILY)
    add(
        blocks,
        "fix",
        "run_date: {days_ago: 1}\n"
        "collect:\n  b: {path: fix.csv}\nserve:\n"
        f"  s.daily: {{from: b, {load}}}\n",
    )
    go(blocks, "sched-daily-1")
    go(blocks, None, job="fix", date="2026-03-09")
    rows = count(blocks, "s.daily")
    assert skipped(go(blocks, "af-d-1"))
    assert count(blocks, "s.daily") == rows


@pytest.mark.parametrize("by_this_product", [True, False])
def test_replacing_the_whole_table_takes_the_delivery_back(daily, by_this_product):
    go(daily, "sched-daily-1")
    if by_this_product:
        add(daily, "daily", DAILY.replace("append", "overwrite"))
        go(daily, None, date="2026-03-10")
        add(daily, "daily", DAILY)
    else:
        current = table(daily)
        current.overwrite(current.scan().to_arrow().slice(0, 0))
    before = count(daily, "s.daily")
    assert not kinds(go(daily, "af-d-1"))
    assert count(daily, "s.daily") == before + 1


def expire(root, *options):
    command = [*CLI, "--root", str(root), "maintain", "s.daily", "--expire", "--yes"]
    command += ["--keep-days", "0", "--keep", "1", *options]
    done = subprocess.run(command, capture_output=True, cwd=root, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


def test_table_care_keeps_what_was_delivered(daily):
    put(daily, "in/2026-03-11.csv", "id\n3\n")
    put(daily, "in/2026-03-08.csv", "id\n4\n")
    go(daily, "sched-daily-1")
    go(daily, "sched-daily-2", MARCH_11)
    expire(daily)
    assert len(table(daily).snapshots()) == 1
    go(daily, "sched-daily-3", "2026-03-12T03:00:00+00:00")
    expire(daily)
    assert skipped(go(daily, "af-d-1"))
    assert skipped(go(daily, "af-d-2", MARCH_11))
    assert count(daily, "s.daily") == 3
    # A day which never came is loaded as any other, with nothing to say.
    assert not kinds(go(daily, "af-d-0", "2026-03-09T03:00:00+00:00"))


def test_care_after_the_table_was_replaced_keeps_nothing(daily):
    go(daily, "sched-daily-1")
    go(daily, "sched-daily-2", MARCH_11)
    expire(daily)
    add(daily, "daily", DAILY.replace("append", "overwrite"))
    go(daily, None, date="2026-03-10")
    add(daily, "daily", DAILY)
    expire(daily)
    assert not kinds(go(daily, "af-d-1"))
    assert count(daily, "s.daily") == 2


TWO = (
    "run_date: {days_ago: 1}\ncollect:\n  b: {path: 'in/{run_date}.csv'}\n"
    "serve:\n  s.daily: {from: b, mode: append}\n"
    "  s.other: {from: b, mode: append}\n"
)


@pytest.fixture
def unsure(daily):
    """Another tool removed the history, so nothing tells of the first day."""
    add(daily, "daily", TWO)
    go(daily, "sched-daily-1")
    first = table(daily).current_snapshot().snapshot_id
    go(daily, "sched-daily-2", MARCH_11)
    table(daily).maintenance.expire_snapshots().by_id(first).commit()
    storage.catalog(daily).drop_table("s.other")
    return daily


def test_what_nothing_tells_fails_that_table_and_loads_the_others(unsure):
    with pytest.raises(ValueError) as found:
        go(unsure, "af-d-1")
    said = str(found.value)
    assert "cannot tell" in said and "Nothing was added" in said
    assert "icebrewer run daily --date 2026-03-09" in said
    assert "so s.other would get the date twice" in said
    assert count(unsure, "s.daily") == 2 and count(unsure, "s.other") == 1
    # The way out which it names.
    go(unsure, None, date="2026-03-09")
    assert count(unsure, "s.daily") == 3


def command(root, run_id, *options):
    words = [*CLI, "--root", str(root), "run", "daily", "--only", *options]
    words += ["--run-id", run_id, "--at", MARCH_10]
    return subprocess.run(words, capture_output=True, cwd=root, text=True)


def test_json_of_a_dag_task_says_it_on_stderr_too(daily):
    go(daily, "sched-daily-1")
    done = command(daily, "af-d-1", "--json")
    json.loads(done.stdout)
    assert done.returncode == 0 and "was there already" in done.stderr
    assert "icebrewer run daily --date 2026-03-09" in done.stderr


def test_json_of_a_task_which_cannot_tell(unsure):
    done = command(unsure, "af-d-1", "--json")
    assert done.returncode and json.loads(done.stdout)["error"]
    assert "cannot tell" in done.stderr
    assert "icebrewer run daily --date 2026-03-09" in done.stderr


def test_a_snapshot_from_before_the_guard_is_read_by_the_journal(daily, monkeypatch):
    with monkeypatch.context() as old:
        old.setattr(storage, "run_date", SimpleNamespace(current=lambda: None))
        go(daily, "sched-daily-1")
    assert table(daily).current_snapshot().summary.get("icebrewer.run-date") is None
    assert skipped(go(daily, "af-d-1"))


def test_a_load_of_new_files_only_is_not_held_back(blocks):
    add(
        blocks,
        "fresh",
        "run_date: {days_ago: 1}\ncollect:\n"
        "  b: {path: 'f/{run_date}/*.csv', only_new: true}\n"
        "serve:\n  s.f: {from: b, mode: append}\n",
    )
    put(blocks, "f/2026-03-09/1.csv", "id\n1\n")
    go(blocks, "sched-fresh-1", job="fresh")
    put(blocks, "f/2026-03-09/2.csv", "id\n2\n")
    go(blocks, "af-f-1", job="fresh")
    assert count(blocks, "s.f") == 2


def test_an_older_schedule_does_not_change_who_runs_it_without_the_right(
    blocks, monkeypatch
):
    old, new = b"timezone: UTC\n", b"timezone: UTC\nruns_on: airflow\n"
    name = "icebrewer-schedule.yaml"
    found = dict(j=dict(old={name: old}, now={name: new}))
    monkeypatch.setattr(history_api.history, "opened", lambda root: None)
    monkeypatch.setattr(history_api.history, "record_of", lambda repo, record: record)
    monkeypatch.setattr(history_api.history, "targets", lambda *a: (found, {}))
    rights = {"jobs.edit", "python.write", "tables.maintain"}
    person = SimpleNamespace(admin=False, permissions=rights, name="e")
    with access.acting(person), pytest.raises(ValueError, match="administrator"):
        history_api.keep_code(blocks, ["j"], "r")
    person = SimpleNamespace(admin=True, permissions=rights, name="a")
    with access.acting(person):
        history_api.keep_code(blocks, ["j"], "r")


def test_a_run_of_all_jobs_holds_the_day_back_too(daily):
    go(daily, "sched-daily-1")
    said = []
    chains.run_all(
        daily,
        run_id="af-all-1",
        now=datetime.fromisoformat(MARCH_10),
        scheduled=datetime.fromisoformat(MARCH_10),
        on_date=lambda key, values: said.append(key),
    )
    assert said == ["dayThere"] and count(daily, "s.daily") == 1
