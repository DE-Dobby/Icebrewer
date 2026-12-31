"""A run which looks unlike the usual ones does not load."""

import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing

import pyarrow as pa
import pytest
from incremental_source import MINUTE, NOON, Source, doc, loaded
from incremental_source import write as write_job

from icebrewer import (
    chains,
    engine,
    hold,
    hold_api,
    jobs,
    last_good,
    memory,
    notify,
    python_consent,
    schedule,
    storage,
)

ROWS = 30


def write(root, name="daily", mode="overwrite", extra="", top="", serve=""):
    """A job which loads the paid rows of ``name``.csv, and their count a day."""
    path = root / f"{name}.yaml"
    options = dict(upsert=", key: id").get(mode, "")
    path.write_text(
        f"{top}collect:\n  {name}_in: {name}.csv\n"
        f"transform:\n  paid: {{from: {name}_in, filter: \"status = 'paid'\"}}\n"
        f"serve:\n  shop.{name}: {{from: paid, mode: {mode}{options}{extra}}}\n{serve}"
    )
    return path


def data(root, name="daily", paid=ROWS, other=3, word="paid", first=1):
    rows = [f"{i},{word}" for i in range(first, first + paid)]
    rows += [f"{i},cancelled" for i in range(10000, 10000 + other)]
    (root / f"{name}.csv").write_text("id,status\n" + "\n".join(rows) + "\n")


def table(root, name="daily"):
    cat = storage.catalog(root)
    if not cat.table_exists(f"shop.{name}"):
        return None
    return cat.load_table(f"shop.{name}").scan().to_arrow().num_rows


def snapshot(root, name="daily"):
    return storage.catalog(root).load_table(f"shop.{name}").current_snapshot().snapshot_id


def history(root, job):
    with closing(sqlite3.connect(root / ".icebrewer/jobs.db")) as db:
        return [
            r[0]
            for r in db.execute(
                "SELECT status FROM runs WHERE job=? ORDER BY rowid", (job,)
            )
        ]


def run(root, job="daily", **options):
    return jobs.run(root, job, **options)


def held(root, job="daily", **options):
    with pytest.raises(hold.Held) as caught:
        run(root, job, **options)
    return caught.value


def usual(root, name="daily", times=hold.SUCCESSES, **options):
    """A job applied and run often enough for the rule to apply."""
    data(root, name, **options)
    jobs.apply(root, write(root, name), validate=False)
    for _ in range(times):
        run(root, name)


def test_five_runs_a_sudden_drop_accept_and_the_next_run(tmp_path):
    usual(tmp_path)
    before = snapshot(tmp_path)
    data(tmp_path, paid=2, other=31)
    said = held(tmp_path)
    assert str(said) == (
        "Held, nothing was loaded: shop.daily would get 2 rows, and usually gets 30"
    )
    assert said.held["table"] == "shop.daily" and said.held["step"] == "paid"
    assert said.held["rows"] == [ROWS, 2] and said.held["usual"] == ROWS
    assert said.held["rule"] == "fraction"
    assert table(tmp_path) == ROWS and snapshot(tmp_path) == before
    last = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert last["status"] == "held" and last["held"]["rows"] == [ROWS, 2]
    assert last["accept"] == dict(available=True, reason=None)
    assert not last["resume"]["available"]

    run(tmp_path, run_id=said.run_id, accept=True)
    assert table(tmp_path) == 2
    assert history(tmp_path, "daily")[-1] == "success"
    record = jobs.logs(tmp_path, "daily", said.run_id)
    assert record["accepted"]["at"] and record["attempts"][-1]["status"] == "held"
    # Once: there is nothing left to accept.
    with pytest.raises(ValueError, match=hold.ACCEPT_NONE):
        run(tmp_path, accept=True)
    # Loaded this once: the same data is held again, and usual stays usual.
    assert held(tmp_path).held["usual"] == ROWS
    data(tmp_path)
    run(tmp_path)
    data(tmp_path, paid=0, other=3)
    assert held(tmp_path).held["rule"] == "empty"
    assert table(tmp_path) == ROWS


def test_the_rule_starts_with_the_fifth_success(tmp_path):
    usual(tmp_path, times=hold.SUCCESSES - 1)
    data(tmp_path, paid=0)
    run(tmp_path)
    assert table(tmp_path) == 0


def test_exactly_the_data_which_was_held_is_loaded(tmp_path):
    usual(tmp_path)
    data(tmp_path, paid=2)
    said = held(tmp_path)
    # The source changed since: nothing is loaded that was not seen.
    data(tmp_path, paid=1)
    with pytest.raises(ValueError, match="source_changed"):
        run(tmp_path, accept=True)
    assert table(tmp_path) == ROWS
    data(tmp_path, paid=2)
    run(tmp_path, accept=True)
    assert table(tmp_path) == 2 and said.run_id


def test_a_changed_job_and_a_newer_run_cannot_be_accepted(tmp_path):
    usual(tmp_path)
    data(tmp_path, paid=2)
    held(tmp_path)
    jobs.apply(
        tmp_path, write(tmp_path, extra=", skip: [status]"), validate=False
    )
    with pytest.raises(ValueError, match="changed since"):
        run(tmp_path, accept=True)
    jobs.apply(tmp_path, write(tmp_path), validate=False)
    data(tmp_path)
    run(tmp_path)
    with pytest.raises(ValueError, match=hold.ACCEPT_NONE):
        run(tmp_path, accept=True)


def test_a_table_loaded_since_is_not_put_back(tmp_path):
    usual(tmp_path)
    data(tmp_path, paid=2)
    said = held(tmp_path)
    # Another job loads the same table.
    other = write(tmp_path, "daily")
    path = tmp_path / "other.yaml"
    path.write_text(other.read_text())
    data(tmp_path)
    jobs.run(tmp_path, path)
    data(tmp_path, paid=2)
    with pytest.raises(ValueError, match="was loaded since"):
        run(tmp_path, run_id=said.run_id, accept=True)


@pytest.mark.parametrize("again", ["same id", "resume", "run all"])
def test_a_repaired_source_is_read_again(tmp_path, again):
    usual(tmp_path)
    data(tmp_path, paid=2)
    if again == "run all":
        first = chains.run_all(tmp_path)
        assert first["status"] == "held"
        data(tmp_path)
        said = chains.run_all(tmp_path, run_id=first["run_id"], resume=True)
        assert said["status"] == "success"
    else:
        held(tmp_path, run_id="af-daily-1")
        # Still wrong, it is held again, from what is read now.
        data(tmp_path, paid=1)
        assert held(tmp_path, resume=True).held["rows"] == [ROWS, 1]
        data(tmp_path)
        options = dict(run_id="af-daily-1") if again == "same id" else {}
        run(tmp_path, resume=again == "resume", **options)
    assert history(tmp_path, "daily")[-1] == "success" and table(tmp_path) == ROWS


def test_retries_do_not_repeat_a_held_run(tmp_path, monkeypatch):
    usual(tmp_path)
    data(tmp_path, paid=2)
    calls, execute = [], engine.execute
    monkeypatch.setattr(
        engine, "execute", lambda *a, **k: calls.append(1) or execute(*a, **k)
    )
    said = held(tmp_path, retry=3)
    assert calls == [1] and said.transient is False
    assert schedule.verdict(said) == (False, False)


def test_tables_of_one_run_are_held_together(tmp_path):
    second = "  shop.cancelled: {from: daily_in, mode: overwrite}\n"
    data(tmp_path)
    jobs.apply(tmp_path, write(tmp_path, serve=second), validate=False)
    for _ in range(hold.SUCCESSES):
        run(tmp_path)
    data(tmp_path, paid=2, other=40)
    said = held(tmp_path)
    assert list(said.held["tables"]) == ["shop.daily"]
    assert table(tmp_path) == ROWS and table(tmp_path, "cancelled") == ROWS + 3
    run(tmp_path, accept=True)
    assert table(tmp_path) == 2 and table(tmp_path, "cancelled") == 42


def test_a_crash_while_accepting(tmp_path, monkeypatch):
    second = "  shop.all: {from: daily_in, mode: overwrite}\n"
    data(tmp_path)
    jobs.apply(tmp_path, write(tmp_path, serve=second), validate=False)
    for _ in range(hold.SUCCESSES):
        run(tmp_path)
    data(tmp_path, paid=2, other=0)
    said = held(tmp_path)
    assert set(said.held["tables"]) == {"shop.daily", "shop.all"}
    commit, done = storage.commit_main, []

    def once(*args, **kwargs):
        if done:
            raise KeyboardInterrupt
        done.append(commit(*args, **kwargs))

    monkeypatch.setattr(storage, "commit_main", once)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, accept=True)
    monkeypatch.setattr(storage, "commit_main", commit)
    # One of the two was committed, the other was not.
    assert [table(tmp_path), table(tmp_path, "all")] in ([2, ROWS + 3], [ROWS, 2])
    # Going on loads the other table, with the rows which were accepted.
    run(tmp_path, run_id=said.run_id, resume=True)
    assert table(tmp_path) == 2 and table(tmp_path, "all") == 2


def test_a_crash_before_anything_was_committed(tmp_path, monkeypatch):
    usual(tmp_path)
    data(tmp_path, paid=2)
    said = held(tmp_path)

    def crash(*args, **kwargs):
        raise KeyboardInterrupt

    commit = storage.commit_main
    monkeypatch.setattr(storage, "commit_main", crash)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, accept=True)
    monkeypatch.setattr(storage, "commit_main", commit)
    assert table(tmp_path) == ROWS
    run(tmp_path, run_id=said.run_id, accept=True)
    assert table(tmp_path) == 2


def cli(root, *args):
    return subprocess.run(
        [sys.executable, "-c", "from icebrewer.entry import main; main()", "--root", str(root), *args],
        capture_output=True,
        text=True,
        cwd=root,
    )


def test_the_command_names_the_table_of_a_check_which_only_tells(tmp_path):
    data(tmp_path)
    check = ", check: {min_rows: 100, warn_only: true}"
    jobs.apply(tmp_path, write(tmp_path, extra=check), validate=False)
    done = cli(tmp_path, "run", "daily")
    assert done.returncode == 0, done.stderr
    said = done.stdout + done.stderr
    assert "{table}" not in said
    assert said.count("A check of shop.daily did not pass") == 1
    assert "A check of shop.daily" in cli(tmp_path, "logs", "daily").stdout + cli(
        tmp_path, "logs", "daily", jobs.logs(tmp_path, "daily", latest=True)[0]["run_id"]
    ).stdout


def test_the_command_says_it_has_its_own_status_and_accepts(tmp_path):
    usual(tmp_path)
    data(tmp_path, paid=0)
    done = cli(tmp_path, "run", "daily")
    assert done.returncode == hold.EXIT == 4, done.stderr
    assert "Held, nothing was loaded: shop.daily would get 0 rows" in done.stderr
    assert "run daily --accept" in done.stderr
    said = cli(tmp_path, "run", "daily", "--json")
    report = json.loads(said.stdout)
    assert said.returncode == 4 and report["status"] == "held"
    assert report["held"]["rows"] == [ROWS, 0]
    korean = cli(tmp_path, "--lang", "ko", "run", "daily")
    assert "보류했어요" in korean.stderr
    night = cli(tmp_path, "run", "--all")
    assert night.returncode == 4, night.stderr
    accepted = cli(tmp_path, "run", "daily", "--accept")
    assert accepted.returncode == 0, accepted.stderr
    assert table(tmp_path) == 0


def test_two_processes_accept_one_held_run(tmp_path):
    usual(tmp_path)
    data(tmp_path, paid=2)
    held(tmp_path)
    press = (
        "import sys, time, pathlib\n"
        "from icebrewer.entry import main\n"
        "go, ready = pathlib.Path(sys.argv.pop(1)), pathlib.Path(sys.argv.pop(1))\n"
        "ready.touch()\n"
        "while not go.exists(): time.sleep(0.001)\n"
        "main()\n"
    )
    ready = [tmp_path / f"ready{n}" for n in range(2)]
    started = [
        subprocess.Popen(
            [sys.executable, "-c", press, str(tmp_path / "go"), str(ready[n]), "--root", str(tmp_path), "run", "daily", "--accept"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for n in range(2)
    ]
    until = time.monotonic() + 60
    while not all(p.exists() for p in ready) and time.monotonic() < until:
        time.sleep(0.01)
    (tmp_path / "go").touch()
    said = [(p.communicate(timeout=120)[1], p.returncode) for p in started]
    assert sorted(code for _, code in said) == [0, 1], said
    assert history(tmp_path, "daily")[-1] == "success" and table(tmp_path) == 2
    cat = storage.catalog(tmp_path)
    loads = {
        s.summary.get("run-id")
        for s in cat.load_table("shop.daily").metadata.snapshots
        if s.summary and s.summary.get("load-mode")
    }
    assert len(loads) == hold.SUCCESSES + 1


def test_following_jobs_do_not_start(tmp_path):
    usual(tmp_path)
    data(tmp_path, "report")
    jobs.apply(
        tmp_path, write(tmp_path, "report", top="after: [daily]\n"), validate=False
    )
    data(tmp_path, paid=2)
    said = held(tmp_path)
    assert table(tmp_path, "report") is None
    assert history(tmp_path, "report") == ["not_run"]
    run(tmp_path, run_id=said.run_id, accept=True)
    assert table(tmp_path, "report") == ROWS
    assert history(tmp_path, "report") == ["success"]


def test_run_all_holds_back_what_follows_and_goes_on_without_reading(tmp_path):
    usual(tmp_path)
    data(tmp_path, "report")
    jobs.apply(
        tmp_path, write(tmp_path, "report", top="after: [daily]\n"), validate=False
    )
    data(tmp_path, paid=2)
    report = chains.run_all(tmp_path)
    assert report["status"] == "held" and report["held"] == ["daily"]
    assert report["failed"] == [] and report["not_run"] == ["report"]
    again = chains.run_all(tmp_path, resume=True)
    assert again["status"] == "held"
    assert history(tmp_path, "daily").count("held") == 1


@pytest.mark.parametrize(
    "mode,top,holds",
    [
        ("overwrite", "", True),
        ("overwrite", "hold: false\n", False),
        ("overwrite", "hold: {below: 0.01}\n", False),
        ("append", "", False),
        ("append", "hold: true\n", True),
        ("upsert", "", False),
        ("upsert", "hold: true\n", True),
    ],
)
def test_which_loads_are_held(tmp_path, mode, top, holds):
    data(tmp_path)
    jobs.apply(tmp_path, write(tmp_path, mode=mode, top=top), validate=False)
    for i in range(hold.SUCCESSES):
        data(tmp_path, first=1 + i * ROWS)
        run(tmp_path)
    data(tmp_path, paid=2, first=5000)
    if holds:
        held(tmp_path)
    else:
        run(tmp_path)


def test_only_new_files_give_any_number_of_rows(tmp_path):
    (tmp_path / "in").mkdir()
    path = tmp_path / "daily.yaml"
    path.write_text(
        "hold: true\ncollect:\n  src: {path: 'in/*.csv', only_new: true}\n"
        "serve:\n  shop.daily: {from: src, mode: append}\n"
    )
    jobs.apply(tmp_path, path, validate=False)
    for i in range(hold.SUCCESSES):
        (tmp_path / f"in/{i}.csv").write_text("id\n" + "\n".join(map(str, range(50))) + "\n")
        run(tmp_path)
    (tmp_path / "in/last.csv").write_text("id\n1\n")
    run(tmp_path)
    assert table(tmp_path) == hold.SUCCESSES * 50 + 1
    run(tmp_path)


def test_a_date_somebody_chose_is_neither_held_nor_usual(tmp_path):
    data(tmp_path)
    jobs.apply(
        tmp_path, write(tmp_path, top="run_date: {days_ago: 1}\n"), validate=False
    )
    for _ in range(hold.SUCCESSES):
        run(tmp_path)
    data(tmp_path, paid=2)
    run(tmp_path, date="2026-01-03")
    assert table(tmp_path) == 2
    said = held(tmp_path)
    assert said.held["usual"] == ROWS


def test_a_check_which_only_tells(tmp_path):
    data(tmp_path, other=0)
    check = ", check: {min_rows: 100, warn_only: true}"
    jobs.apply(tmp_path, write(tmp_path, extra=check), validate=False)
    result = run(tmp_path)
    assert table(tmp_path) == ROWS
    record = jobs.logs(tmp_path, "daily", result["run_id"])
    load = next(s for s in record["steps"].values() if s.get("table"))
    assert load["checks"][0]["ok"] is False
    assert [w["kind"] for w in load["account"]["warnings"]] == ["checkWarned"]


def test_what_changed_since_the_last_success(tmp_path):
    usual(tmp_path)
    good = jobs.logs(tmp_path, "daily", latest=True)[0]["run_id"]
    assert last_good.since_success(tmp_path, "daily", "nothing") is None
    (tmp_path / "daily.csv").write_text("id,state\n1,paid\n2,paid\n")
    with pytest.raises(ValueError) as caught:
        run(tmp_path)
    found = last_good.since_success(tmp_path, "daily", caught.value.run_id)
    assert found["status"] == "failed" and found["good"]["run"] == good
    assert found["job_changed"] is False
    source = found["sources"][0]
    assert source["step"] == "daily_in" and source["rows"] == [ROWS + 3, 2]
    assert source["columns_gone"] == ["status"] and source["columns_new"] == ["state"]
    assert found["stopped_at"] == "paid" and found["reason"]
    data(tmp_path, paid=2, other=31)
    said = held(tmp_path)
    found = last_good.since_success(tmp_path, "daily", said.run_id)
    assert found["status"] == "held" and found["stopped_at"] == "paid"
    assert found["steps"] == [dict(step="paid", rows=[ROWS, 2])]
    assert found["sources"][0]["rows"] == [ROWS + 3, ROWS + 3]


def test_the_message_of_a_held_run_goes_where_a_failure_goes(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "deliver", lambda to, summary: sent.append(summary))
    data(tmp_path)
    top = "notify: {to: team, on: [failure]}\n"
    jobs.apply(tmp_path, write(tmp_path, top=top), validate=False)
    for _ in range(hold.SUCCESSES):
        run(tmp_path)
    data(tmp_path, paid=2)
    held(tmp_path, run_id="one")
    assert [s["result"] for s in sent] == ["held"]
    assert sent[0]["step"] == "paid" and sent[0]["held"]["rows"] == [ROWS, 2]
    assert "daily" == sent[0]["job"] and sent[0]["tables_changed"] is False
    with notify.localized("ko"):
        said = notify.payload("hooks.slack.com", sent[0])["blocks"][0]["text"]["text"]
    assert "보류" in said and "평소에는 30행" in said


def test_history_of_an_earlier_version_counts(tmp_path):
    usual(tmp_path)
    with closing(sqlite3.connect(tmp_path / ".icebrewer/jobs.db")) as db, db:
        for rowid, steps in db.execute("SELECT rowid,steps FROM runs").fetchall():
            steps = json.loads(steps)
            for step in steps.values():
                step.pop("gets", None)
            db.execute("UPDATE runs SET steps=? WHERE rowid=?", (json.dumps(steps), rowid))
    data(tmp_path, paid=2)
    held(tmp_path)


def test_what_is_only_new_is_read_once_after_a_hold_beside_it(tmp_path):
    """One table of the job is held. The other reads new files only: nothing of
    it is loaded, so the next run, and only the next run, reads them."""
    (tmp_path / "in").mkdir()

    def drop(n, ids):
        (tmp_path / "in" / f"{n}.csv").write_text("id\n" + "".join(f"{i}\n" for i in ids))

    def log():
        scan = storage.catalog(tmp_path).load_table("shop.log").scan()
        return sorted(scan.to_arrow()["id"].to_pylist())

    path = tmp_path / "daily.yaml"
    path.write_text(
        "collect:\n  daily_in: daily.csv\n  new: {path: 'in/*.csv', only_new: true}\n"
        "transform:\n  paid: {from: daily_in, filter: \"status = 'paid'\"}\n"
        "serve:\n  shop.daily: {from: paid, mode: overwrite}\n"
        "  shop.log: {from: new, mode: append}\n"
    )
    data(tmp_path)
    drop(1, [1])
    jobs.apply(tmp_path, path, validate=False)
    for n in range(2, 2 + hold.SUCCESSES):
        run(tmp_path)
        drop(n, [n])
    before = log()
    data(tmp_path, paid=1)
    held(tmp_path)
    assert log() == before and table(tmp_path) == ROWS
    data(tmp_path)
    run(tmp_path)
    assert log() == before + [1 + hold.SUCCESSES]
    run(tmp_path)
    assert log() == before + [1 + hold.SUCCESSES]
    # And accepted, once as well.
    drop(100, [100])
    data(tmp_path, paid=1)
    held(tmp_path)
    run(tmp_path, accept=True)
    data(tmp_path)
    run(tmp_path)
    assert log() == before + [1 + hold.SUCCESSES, 100] and table(tmp_path) == ROWS


@pytest.mark.parametrize("accepted", [0, 2])
def test_loading_once_does_not_lower_the_limit(tmp_path, accepted):
    usual(tmp_path)
    data(tmp_path, paid=accepted)
    held(tmp_path)
    run(tmp_path, accept=True)
    data(tmp_path)
    for _ in range(3):
        run(tmp_path)
    data(tmp_path, paid=min(accepted, 1))
    assert held(tmp_path).held["usual"] == ROWS
    assert table(tmp_path) == ROWS


def test_a_job_changed_on_purpose_starts_the_rule_again(tmp_path):
    usual(tmp_path)
    path = tmp_path / "daily.yaml"
    narrowed = path.read_text().replace("= 'paid'", "= 'paid' and id <= 4")
    path.write_text(narrowed)
    jobs.apply(tmp_path, path, validate=False)
    for _ in range(hold.SUCCESSES):
        run(tmp_path)
    assert table(tmp_path) == 4
    data(tmp_path, paid=0)
    assert held(tmp_path).held["usual"] == 4


def test_resume_of_a_run_of_a_chosen_date_is_not_compared(tmp_path, monkeypatch):
    data(tmp_path)
    path = write(tmp_path, top="run_date: {days_ago: 1}\n")
    jobs.apply(tmp_path, path, validate=False)
    for _ in range(hold.SUCCESSES):
        run(tmp_path)
    data(tmp_path, paid=2)

    def away(*args, **kwargs):
        raise OSError("the catalog is away")

    with monkeypatch.context() as patch:
        patch.setattr(storage, "load", away)
        with pytest.raises(Exception, match="away"):
            run(tmp_path, date="2020-01-01")
    run(tmp_path, resume=True)
    assert history(tmp_path, "daily")[-1] == "success" and table(tmp_path) == 2


FEED = """
from pathlib import Path

def collect():
    here = Path(__file__).parent
    with (here / "calls.txt").open("a") as calls:
        calls.write("x")
    yield [{"id": i} for i in range(int((here / "n.txt").read_text()))]
"""


def test_accept_loads_every_table_as_the_held_run_saw_it(tmp_path, monkeypatch):
    """Also the tables which were not held, from a source which has moved on."""
    code = tmp_path / "code"
    code.mkdir()
    (code / "feed.py").write_text(FEED)
    (code / "n.txt").write_text(str(ROWS))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    python_consent.trust(tmp_path)
    data(tmp_path)
    path = tmp_path / "daily.yaml"
    path.write_text(
        "collect:\n  feed: {python: code/feed.py}\n  daily_in: daily.csv\n"
        "serve:\n  shop.feed: {from: feed, mode: overwrite}\n"
        "  shop.daily: {from: daily_in, mode: overwrite}\n"
    )
    jobs.apply(tmp_path, path, validate=False)
    for _ in range(hold.SUCCESSES):
        run(tmp_path)
    data(tmp_path, paid=1, other=0)
    assert held(tmp_path).held["table"] == "shop.daily"
    (code / "n.txt").write_text("7")
    calls = (code / "calls.txt").read_text()
    run(tmp_path, accept=True)
    assert table(tmp_path, "feed") == ROWS and table(tmp_path) == 1
    assert (code / "calls.txt").read_text() == calls


def test_data_too_large_to_keep_is_said_before_the_press(tmp_path, monkeypatch):
    usual(tmp_path)
    data(tmp_path, paid=2)
    monkeypatch.setenv("ICEBREWER_KEEP_BYTES", "1")
    held(tmp_path)
    last = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert last["accept"] == dict(available=False, reason="not_kept")
    with pytest.raises(ValueError, match="too large to keep|not_kept|not kept"):
        run(tmp_path, accept=True)
    assert history(tmp_path, "daily")[-1] == "held" and table(tmp_path) == ROWS


def test_an_accept_which_is_refused_leaves_the_run_held_and_says_why(tmp_path):
    usual(tmp_path)
    data(tmp_path, paid=2)
    said = held(tmp_path)
    data(tmp_path, "other", paid=31)
    other = write(tmp_path, "other")
    other.write_text(other.read_text().replace("shop.other:", "shop.daily:"))
    jobs.apply(tmp_path, other, validate=False)
    run(tmp_path, "other")
    last = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert last["accept"] == dict(available=False, reason="table_moved")
    for _ in range(2):
        with pytest.raises(ValueError, match="was loaded since"):
            run(tmp_path, accept=True)
    last = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert last["status"] == "held" and last["held"] == said.held
    assert last["held_refused"] == hold.ACCEPT_MOVED.format(table="shop.daily")
    assert history(tmp_path, "daily")[-2:] == ["success", "held"]
    assert table(tmp_path) == 31


def test_an_accept_which_fails_while_loading_stays_held(tmp_path, monkeypatch):
    usual(tmp_path)
    data(tmp_path, paid=2)
    held(tmp_path)
    steps = jobs.logs(tmp_path, "daily", latest=True)[0]["steps"]

    def full(*args, **kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(memory, "publish", full)
        with pytest.raises(Exception, match="disk full"):
            run(tmp_path, accept=True)
    last = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert last["status"] == "held" and last["held_refused"]
    for key in steps:
        assert last["steps"][key] == steps[key], (key, last["steps"][key], steps[key])
    assert last["accept"]["available"]
    run(tmp_path, accept=True)
    assert table(tmp_path) == 2


def test_saving_the_rule_writes_only_what_was_changed(tmp_path):
    data(tmp_path)
    data(tmp_path, "events")
    path = tmp_path / "daily.yaml"
    path.write_text(
        "collect:\n  daily_in: daily.csv\n  events_in: events.csv\n"
        "serve:\n  shop.daily: {from: daily_in, mode: overwrite}\n"
        "  shop.events: {from: events_in, mode: append}\n"
    )
    jobs.apply(tmp_path, path, validate=False)
    text = path.read_text()
    said = hold_api.setting(tmp_path, dict(job="daily", on=True, below=0.1))
    assert path.read_text() == text and said["adding"] is False
    said = hold_api.setting(tmp_path, dict(job="daily", below=0.5))
    assert said["below"] == 0.5 and said["adding"] is False
    assert "adding" not in path.read_text() and "hold: true" not in path.read_text()
    assert hold_api.adding_tables(path.read_text()) == ["shop.events"]
    # By name, and only so, are tables which are added to held.
    said = hold_api.setting(tmp_path, dict(job="daily", adding=True))
    assert said["adding"] is True and "adding: true" in path.read_text()
    said = hold_api.setting(tmp_path, dict(job="daily", adding=False, below=0.1))
    assert said["adding"] is False and "hold" not in path.read_text()


MARKED = """
from icebrewer import Position

def collect(position=None):
    at = position or 0
    yield [{"id": i} for i in range(at, at + 3)]
    yield Position(at + 3)
"""


def test_accept_keeps_the_position_of_what_it_loads_beside(tmp_path, monkeypatch):
    code = tmp_path / "code"
    code.mkdir()
    (code / "feed.py").write_text(MARKED)
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    python_consent.trust(tmp_path)
    data(tmp_path)
    path = tmp_path / "daily.yaml"
    path.write_text(
        "collect:\n  feed: {python: code/feed.py}\n  daily_in: daily.csv\n"
        "serve:\n  shop.feed: {from: feed, mode: append}\n"
        "  shop.daily: {from: daily_in, mode: overwrite}\n"
    )
    jobs.apply(tmp_path, path, validate=False)
    for _ in range(hold.SUCCESSES):
        run(tmp_path)
    data(tmp_path, paid=1, other=0)
    held(tmp_path)
    assert table(tmp_path, "feed") == 3 * hold.SUCCESSES
    run(tmp_path, accept=True)
    data(tmp_path)
    run(tmp_path)
    ids = storage.catalog(tmp_path).load_table("shop.feed").scan().to_arrow()["id"]
    assert sorted(ids.to_pylist()) == list(range(3 * (hold.SUCCESSES + 2)))


def test_accept_does_not_read_a_marked_source_again(tmp_path, monkeypatch):
    stamp = pa.timestamp("us")
    source = Source(monkeypatch, tmp_path, id=pa.int64(), updated_at=stamp, v=pa.string())
    source.put(1, updated_at=NOON, v="a")
    data(tmp_path)
    path = write_job(
        tmp_path,
        doc().replace("collect:\n", "collect:\n  daily_in: daily.csv\n")
        + "  shop.daily: {from: daily_in, mode: overwrite}\n",
    )
    jobs.apply(tmp_path, path, validate=False)
    for n in range(hold.SUCCESSES):
        source.put(n + 2, updated_at=NOON + (n + 1) * MINUTE, v="a")
        run(tmp_path, "orders")
    data(tmp_path, paid=1, other=0)
    source.put(20, updated_at=NOON + 20 * MINUTE, v="seen")
    held(tmp_path, "orders")
    source.put(30, updated_at=NOON + 30 * MINUTE, v="later")
    reads = len(source.reads)
    run(tmp_path, "orders", accept=True)
    assert len(source.reads) == reads
    ids = loaded(tmp_path)
    assert [r["id"] for r in ids][-1] == 20
    data(tmp_path)
    run(tmp_path, "orders")
    assert [r["id"] for r in loaded(tmp_path)][-1] == 30


def test_a_source_changed_since_is_said_in_words(tmp_path):
    usual(tmp_path)
    data(tmp_path, paid=2)
    held(tmp_path)
    data(tmp_path, paid=3)
    with pytest.raises(ValueError, match="source_changed"):
        run(tmp_path, accept=True)
    last = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert last["status"] == "held" and last["held_refused"] == hold.ACCEPT_SOURCE
    assert table(tmp_path) == ROWS


@pytest.mark.parametrize("again", ["same id", "resume"])
def test_a_repaired_source_with_a_raw_copy_is_read_again(tmp_path, again):
    data(tmp_path)
    path = tmp_path / "daily.yaml"
    path.write_text(
        "collect:\n  daily_in: {path: daily.csv, save_raw: raw.daily}\n"
        "transform:\n  paid: {from: daily_in, filter: \"status = 'paid'\"}\n"
        "serve:\n  shop.daily: {from: paid, mode: overwrite}\n"
    )
    jobs.apply(tmp_path, path, validate=False)
    for _ in range(hold.SUCCESSES):
        run(tmp_path)
    data(tmp_path, paid=2)
    held(tmp_path, run_id="af-daily-1")
    # Held twice, from what is read each time.
    data(tmp_path, paid=1)
    assert held(tmp_path, run_id="af-daily-1").held["rows"] == [ROWS, 1]
    data(tmp_path)
    options = dict(run_id="af-daily-1") if again == "same id" else dict(resume=True)
    run(tmp_path, **options)
    assert history(tmp_path, "daily")[-1] == "success" and table(tmp_path) == ROWS


def test_the_next_hold_is_compared_with_the_last_usual_run(tmp_path):
    usual(tmp_path)
    data(tmp_path, paid=2, other=31)
    held(tmp_path)
    run(tmp_path, accept=True)
    again = held(tmp_path)
    assert again.held["step"] == "paid" and again.held["usual"] == ROWS
    found = last_good.since_success(tmp_path, "daily", again.run_id)
    assert found["good"]["run"] != found["usual"]["good"]["run"]
    assert {s["step"]: s["rows"] for s in found["steps"]}["paid"] == [2, 2]
    assert {s["step"]: s["rows"] for s in found["usual"]["steps"]}["paid"] == [ROWS, 2]


def test_a_date_for_all_jobs_is_no_exception_for_a_job_without_one(tmp_path):
    usual(tmp_path)
    data(tmp_path, "other")
    dated = write(tmp_path, "other", top="run_date: {days_ago: 1}\n")
    jobs.apply(tmp_path, dated, validate=False)
    data(tmp_path, paid=0)
    assert chains.run_all(tmp_path, date="2026-12-01")["status"] == "held"
    assert table(tmp_path) == ROWS and table(tmp_path, "other") == ROWS


def test_table_care_is_no_load(tmp_path):
    data(tmp_path)
    path = write(tmp_path, mode="append", top="hold: true\n")
    jobs.apply(tmp_path, path, validate=False)
    for n in range(8):
        data(tmp_path, first=n * 100 + 1)
        run(tmp_path)
    data(tmp_path, paid=1, other=0, first=9001)
    said = held(tmp_path)
    before = snapshot(tmp_path)
    cli = "from icebrewer.entry import main; main()"
    subprocess.run(
        [sys.executable, "-c", cli, "--root", str(tmp_path), "maintain", "--all", "--yes"],
        check=True,
        capture_output=True,
    )
    assert snapshot(tmp_path) != before
    last = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert last["accept"] == dict(available=True, reason=None)
    run(tmp_path, run_id=said.run_id, accept=True)
    assert table(tmp_path) == 8 * ROWS + 1
