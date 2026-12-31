"""What the jobs page and the schedule say: a run of all jobs which was cut,
times of the schedule which passed, a DAG which leaves a job out, and the one
webhook of the project. The webhook is only ever a listener of this test."""
# ruff: noqa: F811  (fixtures of another test file)

import itertools
import json
import os
import signal
import subprocess
import sys
import threading
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from icebrewer import (
    airflow_dag,
    chains,
    cli,
    i18n,
    jobs,
    notify,
    overview,
    project_notify,
    resume as recovery,
    schedule,
    schedule_state,
    secret_store,
    turns,
    worker,
)
from icebrewer import server as web
from test_schedule_tick import add, minutes, plan, put, root  # noqa: F401

GOOD = "collect:\n  a: in/a.csv\nserve:\n  d.{name}: {{from: a, mode: overwrite}}\n"
BAD = "collect:\n  a: in/missing.csv\nserve:\n  d.bad: {from: a, mode: overwrite}\n"


def good(root, name, after=""):
    put(root, "in/a.csv", "id\n1\n2\n")
    add(root, name, after + GOOD.format(name=name))


def broken(root, name, extra=""):
    put(root, "in/missing.csv", "id\n1\n")
    add(root, name, extra + BAD)
    (root / "in" / "missing.csv").unlink()


def listed(root):
    return {j["id"]: j for j in overview.listing(root)}


# A run of all jobs which was cut


def test_a_run_of_all_which_was_stopped_is_still_said(root):
    for name in ("a", "b", "c"):
        good(root, name)
    jobs.run(root, "b")
    # It ends before the last two have had their turn, as after a Stop.
    broken(root, "bad")
    chains.run_all(root, stop_on_failure=True)
    cut = chains.cut(root)
    assert cut["left"] == cut["total"] - cut["ok"] and cut["left"] >= 1
    assert cut["never"], "no job is said not to have run"
    assert "b" not in cut["never"] or cut["never"]["b"] is not None
    # The list of jobs carries it, so a reload and the next day show it.
    assert web.editor_listing(root)["cut"] == cut
    chains.run_all(root, resume=True, run_id=cut["run_id"])
    after = chains.cut(root)
    assert after is None or not after["never"]


def test_a_run_which_every_job_had_its_turn_in_says_nothing(root):
    good(root, "a")
    broken(root, "bad")
    chains.run_all(root)
    assert chains.cut(root) is None


def test_a_job_which_follows_another_says_which(root):
    good(root, "daily")
    good(root, "rollup", "after: [daily]\n")
    assert list(listed(root)["rollup"]["after"]) == ["daily"]
    assert not listed(root)["daily"]["after"]


def test_a_failed_run_says_whether_it_can_go_on(root):
    broken(root, "bad")
    with pytest.raises(Exception):
        jobs.run(root, "bad")
    assert listed(root)["bad"]["last"]["resume"]["available"] is True


# Times which passed


def due(root, now):
    return {
        line["name"]: line.get("overdue")
        for line in schedule.status(root, now=now)["entries"]
    }


def switched(root, at):
    schedule_state.set_switch(root, dict(since=at.isoformat()))


def test_a_time_which_no_run_followed_is_said(root, monkeypatch):
    # A computer which can wake a schedule: a container without crontab cannot.
    monkeypatch.setattr(schedule, "by_command_only", lambda: False)
    good(root, "a")
    plan(root, "jobs:\n  a: {every: 1h}\n")
    switched(root, minutes(-60))
    schedule.tick_one(root, "job.a", now=minutes(0))
    with schedule_state.edit(root) as data:
        data["tick"] = minutes(0).isoformat()
    # Ticking has stopped: the time of 11:00 has passed.
    found = due(root, minutes(70))["a"]
    assert found["reason"] == "off" and found["jobs"] == ["a"]
    # Woken again, the gap is what the row says of it.
    schedule.tick(root, now=minutes(70), start=lambda *_: None)
    assert due(root, minutes(70))["a"]["reason"] == "asleep"
    # A run by hand brings the data in.
    jobs.run(root, "a")
    assert due(root, minutes(70))["a"] is None


def test_a_schedule_which_is_on_time_says_nothing(root):
    good(root, "a")
    plan(root, "jobs:\n  a: {every: 1h}\n")
    switched(root, minutes(-60))
    schedule.tick_one(root, "job.a", now=minutes(0))
    with schedule_state.edit(root) as data:
        data["tick"] = minutes(62).isoformat()
    assert due(root, minutes(62))["a"] is None
    # Turned on after the time: it was never this computer's to run.
    switched(root, minutes(65))
    assert due(root, minutes(75))["a"] is None


# Airflow


def test_one_job_left_out_still_has_its_file_said_old(root):
    good(root, "a")
    add(root, "twice", "collect:\n  a: in/a.csv\nserve:\n  d.t: {from: a, mode: append}\n")
    plan(root, "timezone: UTC\nruns_on: airflow\nall: {daily: '05:00'}\n")
    _, _, marks = airflow_dag.made(root)
    airflow_dag.taken(root, airflow_dag.fingerprint(None, dict.fromkeys(("worker_root", "executable", "queue")), marks))
    plan(root, "timezone: UTC\nruns_on: airflow\nall: {daily: '06:30'}\n")
    line = next(x for x in schedule.status(root)["entries"] if x["key"] == "all")
    # Only one of the two is left out, so the entry still has a file to make.
    assert line["not_running"] == ["twice"] and len(line["jobs"]) == 2
    held = airflow_dag.held_by_airflow(root, schedule.plan_of(root)[0])
    assert held["entries"]["all"] == "old"


def test_all_jobs_under_airflow_failed_if_one_did(root):
    good(root, "a")
    good(root, "b")
    plan(root, "timezone: UTC\nruns_on: airflow\nall: {daily: '05:00'}\n")
    run_id = f"af-icebrewer_{root.name}_all-manual"
    jobs.run(root, "a", run_id)
    jobs.run(root, "b", run_id)
    with jobs.database(root) as db:
        db.execute("UPDATE runs SET status='failed' WHERE job='a'")
    line = next(x for x in schedule.status(root)["entries"] if x["key"] == "all")
    assert line["last"]["status"] == "failed"


# The webhook of the project


@pytest.fixture
def keyring(monkeypatch):
    kept = {}

    def access(root, record, operation="get", value=None):
        key = json.dumps([str(root), record])
        if operation == "set":
            kept[key] = value
        elif operation == "delete":
            kept.pop(key, None)
        elif key in kept:
            return kept[key]
        else:
            raise secret_store.Missing()

    monkeypatch.setattr(secret_store, "access", access)
    monkeypatch.delenv(project_notify.VARIABLE, raising=False)
    return kept


class Listener:
    def __init__(self):
        calls = self.calls = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                calls.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}/hook/SECRETPART"
        self.thread = threading.Thread(target=self.http.serve_forever, args=(0.01,))
        self.thread.start()

    def close(self):
        self.http.shutdown()
        self.thread.join()
        self.http.server_close()


@pytest.fixture
def hook():
    found = Listener()
    yield found
    found.close()


def files_of(root):
    return "".join(p.read_text(errors="replace") for p in root.rglob("*") if p.is_file() and p.suffix in (".json", ".yaml", ".log", ".jsonl"))


def test_the_address_is_kept_and_never_read_back(root, keyring, hook):
    good(root, "a")
    said = project_notify.request(root, "notify_set", {"url": hook.url}, "en")
    assert said["set"] and "SECRETPART" not in json.dumps(said)
    assert "SECRETPART" not in files_of(root)
    project_notify.request(root, "notify_test", {}, "en")
    assert hook.calls[-1][1]["result"] == "test"
    assert not project_notify.request(root, "notify_remove", {}, "en")["set"]
    assert keyring == {}


def test_a_bad_address_is_refused_without_repeating_it(root, keyring):
    with pytest.raises(ValueError) as error:
        project_notify.save(root, "http://example.invalid/SECRETPART", "en")
    assert "SECRETPART" not in str(error.value)


def test_failures_reach_it_and_successes_do_not(root, keyring, hook):
    good(root, "a")
    broken(root, "bad")
    project_notify.save(root, hook.url, "en")
    jobs.run(root, "a")
    assert hook.calls == []
    with pytest.raises(Exception):
        jobs.run(root, "bad")
    assert [body["result"] for _, body in hook.calls] == ["failure"]
    assert hook.calls[0][1]["job"] == "bad"


def test_a_job_with_its_own_hook_does_not_tell_it(root, keyring, hook, monkeypatch):
    other = Listener()
    try:
        monkeypatch.setenv("ICEBREWER_WEBHOOK_TEAM", other.url)
        broken(root, "bad", "notify: {on: [failure], to: team}\n")
        project_notify.save(root, hook.url, "en")
        with pytest.raises(Exception):
            jobs.run(root, "bad")
        assert len(other.calls) == 1 and hook.calls == []
        own = project_notify.request(root, "notify_get", {}, "en")["own"]
        assert [(x["job"], x["to"], x["set"]) for x in own] == [("bad", "team", True)]
    finally:
        other.close()


def test_a_run_of_all_jobs_tells_it_once(root, keyring, hook):
    broken(root, "bad")
    broken(root, "worse")
    project_notify.save(root, hook.url, "en")
    chains.run_all(root)
    assert len(hook.calls) == 1
    assert sorted(hook.calls[0][1]["failed"]) == ["bad", "worse"]


def test_a_held_run_is_told_as_held(root, keyring, hook):
    project_notify.save(root, hook.url, "en")
    chain = notify.Chain()
    chain.root = root
    chain.record("daily", {}, {})
    chain.hold_back("daily", dict(table="sales.daily", step="paid", rows=[28, 2], usual=28, rule="fraction"))
    chain.current = "daily"
    chain.finish(False)
    assert hook.calls[0][1]["result"] == "held"
    assert hook.calls[0][1]["held"]["table"] == "sales.daily"


def test_a_held_job_beside_a_failed_one_is_not_told_as_failed(root, keyring, hook):
    project_notify.save(root, hook.url, "en")
    chain = notify.Chain()
    chain.root, chain.night = root, True
    chain.hold_back("daily", dict(table="sales.daily", step="paid", rows=[28, 2], usual=28, rule="fraction"))
    chain.failed = ["daily", "bad"]
    chain.finish(False)
    said = hook.calls[0][1]
    assert (said["result"], said["job"]) == ("failure", "bad")
    assert (said["failed"], said["held_jobs"]) == (["bad"], ["daily"])


def test_the_command_line_counts_the_held_jobs(capsys, monkeypatch):
    monkeypatch.setattr(cli, "command", lambda args: ["icebrewer"])
    report = dict(
        status="held", jobs={}, failed=[], not_run=[], not_started=[], held=["daily"],
        left_out=[], nothing_left=False, to_resume=1,
    )
    cli.show_night(report, SimpleNamespace(lang="en"))
    assert "0 failed, 0 not run, 1 held" in capsys.readouterr().out


def test_a_pause_of_the_schedule_reaches_it(root, keyring, hook):
    good(root, "a")
    project_notify.save(root, hook.url, "en")
    schedule.tell(schedule.registered(root), [("a", "scheduleNotAllowed", {"job": "a"})], root)
    assert [body["job"] for _, body in hook.calls] == ["a"]


def test_a_reason_which_ends_a_sentence_is_not_ended_twice():
    for lang in ("en", "ko"):
        said = schedule.say(lang, "scheduleFailed", {"job": "a", "reason": "No such file."})
        assert ".." not in said, said


# What a run of all did not finish

# A process which is signalled, or whose Stop button is pressed, while the table
# d.<job> loads.
CHILD = """
import os, sys, time
from pathlib import Path
from icebrewer import chains, cli, jobs, turns
old = jobs.step_record
def record(step, *a, **k):
    if step.get("table") == "d." + sys.argv[2]:
        if sys.argv[3] == "button":
            with turns.book() as entries:
                key = next(e["id"] for e in entries if e["job"] == sys.argv[2])
            assert turns.act("stop", key)
        else:
            os.kill(os.getpid(), int(sys.argv[3]))
        time.sleep(5)
    return old(step, *a, **k)
jobs.step_record = record
root = Path(sys.argv[1])
if sys.argv[4] == "all":
    cli.interruptible(lambda: chains.run_all(root))
else:
    cli.interruptible(lambda: jobs.run(root, sys.argv[2]))
"""


def signalled(root, job, sig, what="all"):
    env = dict(os.environ, PYTHONPATH=str(Path(chains.__file__).parents[1]))
    subprocess.run(
        [sys.executable, "-c", CHILD, str(root), job, sig if isinstance(sig, str) else str(int(sig)), what],
        env=env, capture_output=True, timeout=60,
    )


def test_a_run_of_all_killed_in_its_last_job_is_still_said(root):
    for name in ("a", "b", "c"):
        good(root, name)
    signalled(root, "c", signal.SIGKILL)
    for _ in range(2):  # The first listing recovers the dead run.
        cut = web.editor_listing(root)["cut"]
        assert (cut["ok"], cut["left"], cut["failed"], cut["stopped"]) == (2, 1, 1, 0)
        assert cut["never"] == {}


def test_a_job_which_ran_on_its_own_since_leaves_what_remains(root):
    for name in ("a", "b", "c"):
        good(root, name)
    signalled(root, "b", signal.SIGKILL)
    assert web.editor_listing(root)["cut"]["left"] == 2
    (root / "in" / "a.csv").unlink()
    with pytest.raises(Exception):
        jobs.run(root, "c")
    cut = web.editor_listing(root)["cut"]
    assert cut["left"] == 1 and "c" not in cut["never"]
    assert listed(root)["c"]["last"]["status"] == "failed"
    put(root, "in/a.csv", "id\n1\n")
    report = chains.run_all(root, resume=True, run_id=cut["run_id"])
    assert report["jobs"]["b"]["status"] == "success"
    assert report["jobs"]["c"]["status"] == "skipped"  # Its own run is to go on.


@pytest.mark.parametrize("how", ("button", signal.SIGINT))
@pytest.mark.parametrize("what", ("one", "all"))
def test_a_stop_which_a_person_asked_for_is_told_to_nobody(
    root, hook, monkeypatch, how, what
):
    monkeypatch.setenv(project_notify.VARIABLE, hook.url)
    monkeypatch.setenv("ICEBREWER_WEBHOOK_TEAM", hook.url)
    good(root, "a", "notify: {on: [failure], to: team}\n")
    signalled(root, "a", how, what)
    assert hook.calls == []
    assert listed(root)["a"]["last"]["stopped"] is True


@pytest.mark.parametrize("what", ("one", "all"))
def test_a_run_which_the_machine_ended_is_told_as_a_failure(
    root, hook, monkeypatch, what
):
    """``timeout``, a shutdown, a killed Airflow task: nobody pressed Stop."""
    monkeypatch.setenv("ICEBREWER_WEBHOOK_TEAM", hook.url)
    good(root, "a", "notify: {on: [failure], to: team}\n")
    signalled(root, "a", signal.SIGTERM, what)
    assert [c[1]["result"] for c in hook.calls] == ["failure"]
    assert not listed(root)["a"]["last"].get("stopped")


def test_ctrl_c_on_the_scheduler_is_quiet_and_the_run_is_not_called_stopped(
    root, hook, monkeypatch
):
    monkeypatch.setenv(project_notify.VARIABLE, hook.url)
    good(root, "a")
    signalled(root, "a", signal.SIGUSR1, "one")
    assert hook.calls == []
    assert not listed(root)["a"]["last"].get("stopped")


@pytest.mark.parametrize(
    "ended,sent",
    ((KeyboardInterrupt(), signal.SIGUSR1), (SystemExit(130), signal.SIGUSR1),
     (SystemExit(143), signal.SIGTERM)),
)
def test_the_scheduler_hands_on_who_ended_it(root, monkeypatch, ended, sent):
    got = []

    class Runner:
        poll = staticmethod(lambda: None)
        wait = staticmethod(lambda: None)
        send_signal = staticmethod(got.append)

    def tick(root, *, start, require_switch):
        start(root, "job.a")
        raise ended

    monkeypatch.setattr(schedule, "tick", tick)
    monkeypatch.setattr(schedule, "spawn", lambda root, key: Runner)
    with pytest.raises(type(ended)):
        schedule.loop(root)
    assert got == [sent]


@pytest.mark.parametrize("by_hand", (True, False))
def test_an_editor_tells_its_runs_whether_a_person_ended_it(by_hand):
    got = []

    class Process:
        send_signal = staticmethod(got.append)
        terminate = staticmethod(lambda: got.append(signal.SIGTERM))
        wait = staticmethod(lambda timeout=None: None)

    runs = worker.Runs()
    runs._going.add(Process())
    runs.close(by_hand=by_hand)
    assert got == [signal.SIGINT if by_hand else signal.SIGTERM]


@pytest.mark.parametrize("ran_in_the_night", (False, True))
def test_a_resume_runs_what_the_banner_counts_and_no_more(
    root, hook, monkeypatch, ran_in_the_night
):
    for name in ("a", "b", "c"):
        good(root, name)
    good(root, "d", "after: [c]\n")
    jobs.run(root, "c", only=True)
    jobs.run(root, "d", only=True)
    if ran_in_the_night:
        (root / "in" / "a.csv").unlink()
        chains.run_all(root, stop_on_failure=False)
    else:
        signalled(root, "b", signal.SIGKILL)
        web.editor_listing(root)
        (root / "in" / "a.csv").unlink()
    with pytest.raises(Exception):
        jobs.run(root, "c", only=True)
    put(root, "in/a.csv", "id\n1\n2\n")
    if ran_in_the_night:
        return  # Every job had its turn: no banner.
    monkeypatch.setenv(project_notify.VARIABLE, hook.url)

    def rows():
        with jobs.database(root) as db:
            return [
                tuple(r)
                for r in db.execute(
                    "SELECT rowid,job,status FROM runs WHERE job IN ('c','d')"
                )
            ]

    cut, before = chains.cut(root), rows()
    assert (cut["total"], cut["ok"], cut["left"], cut["apart"]) == (4, 1, 1, 2)
    report = chains.run_all(root, resume=True, run_id=cut["run_id"])
    # c has failed on its own and d waits for it: nothing of this resume failed,
    # and yet not every job of the run has succeeded.
    assert report["status"] == "failed" and report["not_run"] == report["failed"] == []
    assert [(x["job"], x["why"]) for x in report["left_out"]] == [
        ("c", "failed"), ("d", "waits"),
    ]
    assert [report["jobs"][k]["status"] for k in "abcd"] == [
        "already_done", "success", "skipped", "skipped",
    ]
    assert rows() == before and hook.calls == []


# How a job can stand beside a run of all: (row in it, later run of its own).
STANDS = dict(
    ok=("success", None),
    failed=("failed", None),
    stopped=("stopped", None),
    never=(None, None),
    held=("held", None),
    ran_since=(None, "success"),
    broke_since=(None, "failed"),
    failed_twice=("failed", "failed"),
)


def test_the_counts_of_the_banner_add_up_in_every_mixture(root):
    for name in ("a", "c"):
        good(root, name)
    good(root, "b", "after: [a]\n")
    chains.run_all(root)
    with jobs.database(root) as db:
        night = chains.read_night(db)
    run_id = night["run_id"]

    def row(db, job, status, run):
        sources = {}
        if status == "stopped":
            status, sources = "failed", {recovery.KEY: dict(stopped=True, loaded={}, targets={})}
        db.execute(
            "INSERT INTO runs(job,run_id,started,status,duration,steps,sources)"
            " VALUES (?,?,?,?,0,'{}',?)",
            (job, run, night["started"], status, json.dumps(sources)),
        )

    seen = 0
    for mix in itertools.product(STANDS, repeat=3):
        with jobs.database(root) as db:
            db.execute("DELETE FROM runs WHERE job!=''")
            record = json.loads(
                db.execute("SELECT sources FROM runs WHERE job=''").fetchone()[0]
            )
            record[chains.NIGHT]["ended"] = []
            db.execute("UPDATE runs SET sources=? WHERE job=''", (json.dumps(record),))
            for job, stand in zip("abc", mix):
                own, later = STANDS[stand]
                if own:
                    row(db, job, own, run_id)
            for job, stand in zip("abc", mix):
                if later := STANDS[stand][1]:
                    row(db, job, later, "later-" + job)
        cut = chains.cut(root)
        if cut is None:
            continue
        seen += 1
        rest = cut["left"] - cut["failed"] - cut["stopped"]
        assert min(rest, cut["apart"], cut["failed"], cut["stopped"]) >= 0, mix
        assert (
            cut["ok"] + cut["failed"] + cut["stopped"] + rest + cut["apart"]
            == cut["total"]
        ), mix
        assert chains.view(root, run_id)["left"] == cut["left"], mix
        assert len(cut["never"]) <= rest, mix
    assert seen > 100


def test_a_stopped_run_is_marked_as_stopped_in_the_history(root):
    good(root, "a")
    jobs.run(root, "a")
    with jobs.database(root) as db:
        db.execute(
            "UPDATE runs SET status='failed',"
            " sources=json_set(sources, '$.\"icebrewer:resume\".stopped', json('true'))"
        )
    assert listed(root)["a"]["history"][-1]["stopped"] is True


def test_a_held_run_is_not_counted_as_failed_and_its_follower_waits(root):
    for name in ("a", "b"):
        good(root, name)
    good(root, "c", "after: [b]\n")
    good(root, "d")
    chains.run_all(root)
    # A stand-in for the row which the hold writes, and for what follows it.
    with jobs.database(root) as db:
        run_id = chains.read_night(db)["run_id"]
        db.execute("UPDATE runs SET status='held' WHERE job='b'")
        db.execute("DELETE FROM runs WHERE job IN ('c', 'd')")
        definitions = jobs.definitions(db)
    chains.write_held(
        root, "c", run_id, definitions["b"], item=definitions["c"], night=True
    )
    for job in ("b", "c", "d"):
        chains.note_end(root, run_id, job, ended=job != "d")
    cut = chains.cut(root)
    # A resume reads the held job again, and runs what waits for it.
    assert (cut["left"], cut["failed"], cut["held"], list(cut["never"])) == (3, 0, 1, ["d"])
    assert chains.view(root, run_id)["failed"] == 0
    follower = web.editor_listing(root)
    row = {j["id"]: j for j in follower["jobs"]}["c"]
    assert row["last"]["blocked_by"]["held"] is True
    said = i18n.held_because("b", "en", True)
    assert "failed" not in said and "held" in said


# A time counts from when it was written


def overdue(root, now):
    return {
        x["name"]: x["overdue"]
        for x in schedule.status(root, now=now)["entries"]
        if x.get("overdue")
    }


def test_a_time_given_after_it_had_passed_is_not_missed(root):
    good(root, "a")
    good(root, "b")
    plan(root, "timezone: UTC\njobs:\n  b: {every: 1h}\n")
    switched(root, minutes(-60 * 24))
    schedule.tick_one(root, "job.b", now=minutes(0))
    with schedule_state.edit(root) as data:
        data["tick"] = minutes(0).isoformat()
    plan(
        root,
        "timezone: UTC\njobs:\n  b: {every: 1h}\n  a: {cron: '0 9 * * *'}\n",
    )
    assert "a" not in overdue(root, minutes(240))


def test_a_scheduler_of_the_command_line_which_went_is_said(root, monkeypatch):
    monkeypatch.setattr(schedule, "by_command_only", lambda: True)
    good(root, "a")
    plan(root, "timezone: UTC\njobs:\n  a: {every: 1h}\n")
    schedule.tick_one(root, "job.a", now=minutes(0))
    with schedule_state.edit(root) as data:
        data["tick"] = minutes(0).isoformat()
    late = overdue(root, minutes(150))["a"]
    assert (late["reason"], late["zone"]) == ("unstarted", "UTC")


# Who is really told


@pytest.mark.parametrize("on", ["success", "warning"])
def test_a_hook_which_does_not_ask_for_failures_does_not_swallow_one(
    root, hook, monkeypatch, on
):
    monkeypatch.setenv(project_notify.VARIABLE, hook.url)
    monkeypatch.setenv("ICEBREWER_WEBHOOK_TEAM", hook.url)
    broken(root, "bad", f"notify: {{on: [{on}], to: team}}\n")
    with pytest.raises(Exception):
        jobs.run(root, "bad")
    assert len(hook.calls) == 1
    assert project_notify.request(root, "notify_get", {}, "en")["own"] == []


def test_a_follower_which_waits_does_not_add_the_project_to_its_parent(
    root, hook, monkeypatch
):
    own = Listener()
    try:
        monkeypatch.setenv(project_notify.VARIABLE, hook.url)
        monkeypatch.setenv("ICEBREWER_WEBHOOK_TEAM", own.url)
        broken(root, "bad", "notify: {on: [failure], to: team}\n")
        good(root, "next", "after: [bad]\n")
        with pytest.raises(Exception):
            jobs.run(root, "bad")
        assert len(own.calls) == 1 and hook.calls == []
    finally:
        own.close()


def test_a_file_error_which_kept_a_run_from_starting_is_sent_and_not_denied(
    root, hook, monkeypatch
):
    monkeypatch.setenv(project_notify.VARIABLE, hook.url)
    good(root, "g")
    jobs.notify_not_started(root, "g")
    assert len(hook.calls) == 1
    assert "file error" not in i18n.strings("en")["notifyNotSent"]


def test_a_time_changed_back_by_hand_counts_from_then(root):
    good(root, "a")
    plan(root, "timezone: UTC\njobs:\n  a: {cron: '0 9 * * *'}\n")
    with schedule_state.edit(root) as data:
        data["written"] = {"job.a": ["cron 0 9 * * *", minutes(-9999).isoformat()]}
    switched(root, minutes(-60 * 24))
    schedule.tick_one(root, "job.a", now=minutes(0))
    plan(root, "timezone: UTC\njobs:\n  a: {cron: '0 23 * * *'}\n")
    schedule.tick_one(root, "job.a", now=minutes(1))
    with schedule_state.edit(root) as data:
        assert "job.a" not in data.get("written", {})


def test_a_held_parent_is_named_with_its_particle():
    assert i18n.held_because("paid", "ko", True).startswith("paid이(가) 보류")


# A run of all jobs succeeds only when every job of it has


def resumed(root, lang="en", *more):
    return subprocess.run(
        [sys.executable, "-c", "from icebrewer import entry; entry.main()",
         "--root", str(root), "--lang", lang, "run", "--all", "--resume", *more],
        env=dict(os.environ, PYTHONPATH=str(Path(chains.__file__).parents[1])),
        capture_output=True, text=True, timeout=60,
    )


def test_a_job_left_out_keeps_the_run_of_all_from_succeeding(root, hook, monkeypatch):
    monkeypatch.setenv("ICEBREWER_WEBHOOK_TEAM", hook.url)
    wanted = "notify: {on: [failure, success], to: team}\n"
    for name in ("a", "b"):
        good(root, name, wanted)
    good(root, "c", "after: [b]\n" + wanted)
    signalled(root, "a", signal.SIGKILL)
    web.editor_listing(root)
    (root / "in" / "a.csv").rename(root / "in" / "kept.csv")
    with pytest.raises(Exception):
        jobs.run(root, "b", only=True)
    (root / "in" / "kept.csv").rename(root / "in" / "a.csv")
    run_id = chains.cut(root)["run_id"]
    hook.calls.clear()
    for again in (False, True):  # The second finds nothing to run.
        done = resumed(root)
        assert done.returncode == 1, done.stdout + done.stderr
        assert "jobs succeeded" not in done.stdout
        assert "b: its last run failed" in done.stdout
        assert "c: waits for b" in done.stdout
        assert "Run b itself. The jobs which wait for it run too." in done.stdout
        assert "--resume" not in done.stderr
        assert ("nothing left to run" in done.stdout) == again
    assert hook.calls == []
    found = json.loads(resumed(root, "en", "--json").stdout)
    assert found["status"] == "failed" and "b: its last run failed" in found["error"]
    night = chains.view(root, run_id)
    assert night["left"] == 0 and [x["job"] for x in night["left_out"]] == ["b", "c"]
    # Running that job, as it says, makes the whole a success.
    jobs.run(root, "b")
    assert chains.view(root, run_id)["left_out"] == []
    done = resumed(root)
    assert "No failed run to resume" in done.stderr


def test_a_job_taken_out_of_the_line_is_not_called_succeeded(root, monkeypatch):
    for name in ("a", "b"):
        good(root, name)
    real = jobs.execute_one

    def taken_out(root, item, *a, **k):
        if item["id"] == "b":
            raise turns.Cancelled("b")
        return real(root, item, *a, **k)

    monkeypatch.setattr(jobs, "execute_one", taken_out)
    report = chains.run_all(root)
    assert report["status"] == "failed" and report["failed"] == []
    assert [x["job"] for x in report["left_out"]] == ["b"]
