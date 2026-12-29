"""One line and one amount of memory for every job of a computer."""

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from icebrewer import budget, cli, engine, entry, i18n, jobs, memory, storage, turns
from icebrewer.state import StoreError

GIB = 1 << 30


@pytest.fixture(autouse=True)
def line(tmp_path, monkeypatch):
    """A line of its own, with 4 GB and one job at a time."""
    folder = tmp_path / "line"
    folder.mkdir(mode=0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(folder))
    # What the computer has left would make these depend on its other programs.
    monkeypatch.setattr(turns, "spare", lambda: 64 * GIB)
    monkeypatch.setattr(budget, "left", lambda: 64 * GIB)
    monkeypatch.setattr(memory, "total_memory", lambda *a: 64 * GIB)
    monkeypatch.setattr(turns, "stoppable", False)
    budget.choose("custom", 4 * GIB, 1)
    made, init = [], turns.Turn.__init__

    def noted(self, *args, **kwargs):
        init(self, *args, **kwargs)
        made.append(self)

    monkeypatch.setattr(turns.Turn, "__init__", noted)
    yield folder
    # A test which failed before it closed its turns would otherwise keep their
    # memory, and they would enter the line of the next test.
    for turn in made:
        turn.close()


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    return folder


def write_job(root, name, after=(), rows="id\n1\n", extra=""):
    path = root / f"{name}.yaml"
    path.write_text(
        f"name: {name} job\nafter: {list(after)}\n{extra}"
        f"collect:\n  source: {name}.csv\n"
        f"serve:\n  shop.{name}:\n    from: source\n    mode: append\n"
    )
    (root / f"{name}.csv").write_text(rows)
    return path


def starts(turn):
    """Whether the job may start now, without waiting."""
    try:
        return turn.start(deadline=time.monotonic())
    except turns.TimedOut:
        return 0


def order():
    return [e["job"] for e in turns.look()["waiting"]]


def test_jobs_start_in_the_order_they_came(root):
    a, b, c = (turns.Turn(root, name) for name in "abc")
    assert not starts(b) and not starts(c)
    assert starts(a) == 4 * GIB
    assert not starts(b)
    assert order() == ["b", "c"]
    a.close()
    assert not starts(c)
    assert starts(b)
    b.close()
    assert starts(c)
    c.close()
    assert turns.look()["running"] == []


def test_a_small_job_does_not_pass_a_large_one(root, line):
    budget.choose("custom", 4 * GIB, 3)
    write_history(root, "big", 3 * GIB)
    write_history(root, "small", GIB // 2)
    write_history(root, "half", 2 * GIB)
    half, big, small = (turns.Turn(root, name) for name in ("half", "big", "small"))
    assert starts(half)
    # There is room for the small one, but the large one came first.
    assert not starts(big) and not starts(small)
    found = turns.look()
    assert found["short"]["job"] == "big"
    t = i18n.strings("en")
    first, second = (turns.said(e, t, root) for e in found["waiting"])
    assert first == "Waiting, number 1 · starts after half · needs 3.6GB of memory"
    assert second == "Waiting, number 2 · next after big"
    turns.act("first", small.id)
    assert starts(small)
    for turn in (half, big, small):
        turn.close()


def test_first_and_cancel(root):
    a, b, c = (turns.Turn(root, name) for name in "abc")
    starts(a)
    assert turns.act("first", c.id) and order() == ["c", "b"]
    assert [e["job"] for e in turns.look()["running"]] == ["a"]  # It goes on.
    assert turns.act("cancel", c.id)
    with pytest.raises(turns.Cancelled):
        c.start()
    c.close()
    assert order() == ["b"]
    # It has its place, so its process is about to start: nothing passes it.
    with turns.Turn(root, "d") as d, turns.Turn(root, "e") as e:
        a.close()
        turns.act("cancel", b.id)
        b.close()
        assert [i["job"] for i in turns.look()["running"]] == ["d"]
        assert turns.act("first", e.id) and order() == ["e"]
        assert not starts(e) and starts(d)
    a, b = turns.Turn(root, "a"), turns.Turn(root, "b")
    starts(a)
    # What runs is not in the line any more, and this process cannot be stopped.
    assert not turns.act("cancel", a.id) and not turns.act("stop", a.id)
    assert not turns.act("first", "gone")
    a.close()
    b.close()


HOLD = """
import sys, time
from icebrewer import budget, turns
turns.spare = lambda: 64 << 30
turn = turns.Turn(sys.argv[1], sys.argv[2])
turn.start()
print("started", flush=True)
time.sleep(60)
"""


def hold(root, name):
    process = subprocess.Popen(
        [sys.executable, "-c", HOLD, str(root), name],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout.readline() == "started\n"
    return process


def test_a_killed_process_leaves_the_line_at_once(root, line):
    running = hold(root, "a")
    waiting = subprocess.Popen([sys.executable, "-c", HOLD, str(root), "b"])
    try:
        with turns.Turn(root, "c") as turn:
            until(lambda: len(order()) == 2)
            waiting.kill()
            waiting.wait()
            until(lambda: order() == ["c"])
            assert not starts(turn)
            running.kill()
            running.wait()
            assert starts(turn) == 4 * GIB
        assert not list(line.glob("*.turn"))
    finally:
        running.kill()
        waiting.kill()


def until(ready, seconds=10):
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "Waited in vain"
        time.sleep(0.05)


def suspend(process):
    """Stop a process while it does not hold the line, or the test would wait for
    that for ever. SIGSTOP cannot be put off, as Ctrl+Z can."""
    with turns.book():
        process.send_signal(signal.SIGSTOP)
        os.waitpid(process.pid, os.WUNTRACED)


def test_projects_share_the_line(tmp_path):
    shop, warehouse = tmp_path / "shop", tmp_path / "warehouse"
    shop.mkdir()
    warehouse.mkdir()
    with turns.Turn(shop, "load", "Load") as a, turns.Turn(warehouse, "load", "Load") as b:
        assert starts(a) and not starts(b)
        (item,) = turns.look()["waiting"]
        t = i18n.strings("ko")
        assert turns.said(item, t, warehouse) == "대기 1번째 · Load (shop) 다음에 시작"


def write_history(root, job, peak, status="success", **more):
    report = dict(peak_bytes=peak, limit_bytes=peak, **more)
    with jobs.database(root) as db, db:
        db.execute(
            "INSERT INTO runs(job,run_id,started,status,duration,steps,sources,memory)"
            " VALUES (?,?,?,?,120,'{}','{}',?)",
            (job, os.urandom(4).hex(), "2026-01-01T00:00:00+00:00", status, json.dumps(report)),
        )


def test_the_share_of_a_job_comes_from_its_runs(root, monkeypatch):
    budget.choose("custom", 6 * GIB, 2)

    def share(**options):
        with turns.Turn(root, "a") as turn:
            return starts(turn)

    assert share() == 3 * GIB  # What all may use, for each at a time.
    write_history(root, "a", GIB)
    assert share() == GIB * 6 // 5
    write_history(root, "a", 2 * GIB, "failed", short=True)
    assert share() == 3 * GIB  # It was stopped at 2 GB.
    write_history(root, "a", 20 * GIB)
    assert share() == 6 * GIB  # Never more than the user has chosen.
    # The limit which a project had for one of its jobs stays the most one gets.
    memory.settings(root, save=True, value="1GB", expected=memory.settings(root)["revision"])
    assert share() == 10**9
    # A limit given for this run is its share.
    monkeypatch.setenv("ICEBREWER_MEMORY", "2GB")
    assert share() == 2 * 10**9
    with memory.override("3GB"):
        assert share() == 3 * 10**9


def test_other_programs_delay_a_job_only_beside_another(root, monkeypatch):
    budget.choose("custom", 4 * GIB, 2)
    monkeypatch.setattr(turns, "spare", lambda: GIB)
    monkeypatch.setattr(turns.psutil.Process, "memory_info", lambda p: SimpleNamespace(rss=GIB // 8))
    a, b = turns.Turn(root, "a"), turns.Turn(root, "b")
    # Alone it starts with what is left and what its process holds already.
    assert GIB < starts(a) < 4 * GIB
    assert not starts(b)
    assert turns.look()["short"]["job"] == "b"
    a.close()
    # The process of the other job may need a moment to end.
    assert not starts(b)
    monkeypatch.setattr(turns, "GRACE", 0)
    assert GIB < starts(b) < 4 * GIB
    b.close()


@pytest.mark.skipif(sys.platform == "darwin", reason="a Mac gets slower instead")
def test_memory_of_a_job_which_just_ended_is_not_of_other_programs(root, monkeypatch):
    budget.choose("custom", 4 * GIB, 2)
    monkeypatch.setattr(budget, "left", lambda: 0)
    monkeypatch.setattr(budget, "swap", lambda: 0)  # Alone, a job may use it too.
    a, b = turns.Turn(root, "a"), turns.Turn(root, "b")
    starts(a), starts(b)
    a.close()
    b.borrow(3 * GIB)
    assert b.crowded and not b.tight
    b._beside -= turns.GRACE
    b.borrow(3 * GIB)
    assert b.tight and not b.crowded
    b.close()


def test_a_job_borrows_what_nobody_holds(root):
    budget.choose("custom", 4 * GIB, 2)
    write_history(root, "a", GIB)
    a, b = turns.Turn(root, "a"), turns.Turn(root, "b")
    starts(a)
    assert starts(b) == 2 * GIB
    assert a.borrow(3 * GIB // 2) >= 3 * GIB // 2
    held = a.limit
    assert a.borrow(3 * GIB) == held and a.crowded  # At once or not at all.
    # Another thread which needs less does not hide why the first was refused.
    assert a.borrow(held + 1) > held and a.crowded
    b.close()
    assert a.borrow(3 * GIB) >= 3 * GIB
    assert a.borrow(5 * GIB) == a.limit <= 4 * GIB and not a.crowded
    a.close()


def test_a_neighbour_never_fails_a_job(root, monkeypatch):
    """A job which could not borrow runs again once the memory is its own."""
    budget.choose("custom", 4 * GIB, 2)
    path = write_job(root, "a")
    neighbour = turns.Turn(root, "b")
    starts(neighbour)
    seen = []

    # Whatever the process of the tests holds itself.
    def grows(meter):
        if not (meter.job and getattr(meter, "latest", None)):
            return GIB // 4
        if meter.limit < 4 * GIB:
            seen.append(meter.limit)
            if len(seen) == 1:
                threading.Timer(0.5, neighbour.close).start()
        return 3 * GIB

    monkeypatch.setattr(memory.Meter, "resident", grows)
    told = []
    result = jobs.run(root, path, parallel=1, on_wait=told.append, wait=60)
    assert result["status"] == "success"
    assert seen and max(seen) <= 2 * GIB + turns.MARGIN
    (row,) = jobs.logs(root, "a")
    assert row["status"] == "success"
    assert table(root, "a") == 1
    assert told and told[-1] is None


def table(root, name):
    cat = storage.catalog(root)
    if not cat.table_exists("shop." + name):
        return None
    return cat.load_table("shop." + name).scan().count()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_job_which_needs_more_says_how_much(root, monkeypatch, lang):
    path = write_job(root, "a")
    monkeypatch.setattr(
        memory.Meter,
        "resident",
        lambda meter: 5 * GIB if getattr(meter, "latest", None) else GIB // 4,
    )
    with pytest.raises(ValueError, match="Memory limit") as error:
        jobs.run(root, path, parallel=1)
    said = i18n.translate_error(str(error.value), lang)
    assert i18n.strings(lang)["memRaiseShared"].format(size="8GB") in said
    # The tool never takes more than was chosen by itself.
    assert budget.current()["memory"] == 4 * GIB
    assert jobs.logs(root, "a")[0]["status"] == "failed" and not table(root, "a")
    (root / ".icebrewer/memory.txt").write_text("1GB")
    with pytest.raises(ValueError, match="memory limit of this project to 8GB"):
        jobs.run(root, path, parallel=1)
    with memory.override("2GB"), pytest.raises(ValueError, match="--memory 8GB"):
        jobs.run(root, path, parallel=1)


def test_a_chain_gives_its_memory_back_after_each_job(root, monkeypatch):
    for name, after in (("a", ()), ("b", ["a"])):
        jobs.apply(root, write_job(root, name, after))
    ran, execute = [], engine.execute

    def noted(doc, *args, **kwargs):
        ran.append(doc["name"])
        if doc["name"] == "a job":
            between = turns.Turn(root, "other")

            def other():
                with between:
                    between.start()
                    ran.append("other")

            threading.Thread(target=other).start()
        return execute(doc, *args, **kwargs)

    monkeypatch.setattr(engine, "execute", noted)
    result = jobs.run(root, "a")
    # Whoever came while the first job ran is before the second.
    assert ran == ["a job", "other", "b job"]
    assert list(result["downstream"]) == ["b"]


def test_a_job_of_a_chain_can_be_taken_out(root, monkeypatch):
    for name, after in (("a", ()), ("b", ["a"]), ("c", ["b"])):
        jobs.apply(root, write_job(root, name, after))
    other = turns.Turn(root, "other")
    execute = engine.execute

    def then(*args, **kwargs):
        result = execute(*args, **kwargs)
        turns.act("first", other.id)
        return result

    monkeypatch.setattr(engine, "execute", then)

    def cancel(item):
        if item and item["job"] == "b":
            turns.act("cancel", item["id"])

    threading.Timer(0, other.start).start()
    until(lambda: turns.look()["running"])
    threading.Timer(0.5, other.close).start()
    blocker = []

    def told(item):
        if item is None and not blocker:
            # The first job starts now. Hold the place after it.
            blocker.append(turns.Turn(root, "blocker"))
            threading.Thread(target=blocker[0].start, daemon=True).start()
        cancel(item)

    result = jobs.run(root, "a", on_wait=told)
    blocker[0].close()
    assert result["skipped_downstream"] == {"b": "cancelled", "c": "not_reached"}
    assert (table(root, "a"), table(root, "b"), table(root, "c")) == (1, None, None)


def test_the_same_job_twice_runs_one_after_the_other(root):
    budget.choose("custom", 4 * GIB, 2)
    path = write_job(root, "a")
    going, most, execute = [], [], engine.execute

    def noted(*args, **kwargs):
        going.append(1)
        most.append(len(going))
        time.sleep(0.3)
        try:
            return execute(*args, **kwargs)
        finally:
            going.pop()

    told = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(engine, "execute", noted)
        threads = [
            threading.Thread(target=jobs.run, args=(root, path), kwargs=dict(on_wait=told.append))
            for _ in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
    assert most == [1, 1]
    assert [r["status"] for r in jobs.logs(root, "a")] == ["success", "success"]
    t = i18n.strings("en")
    assert t["lineSame"] in turns.said(next(filter(None, told)), t)


def command(monkeypatch, capsys, root, *args):
    monkeypatch.setattr(sys, "argv", ["icebrewer", "--root", str(root), *map(str, args)])
    status = 0
    try:
        cli.main()
    except SystemExit as exc:
        status = exc.code
    return status, capsys.readouterr()


def test_the_longest_wait_ends_with_status_75(root, monkeypatch, capsys):
    path = write_job(root, "a")
    jobs.run(root, path)
    with turns.Turn(root, "b") as other:
        starts(other)
        status, said = command(monkeypatch, capsys, root, "run", path, "--wait", "0.5s")
        assert status == 75 and not said.out
        lines = said.err.splitlines()
        assert lines[0].startswith("Waiting, number 1 · starts after b")
        assert lines[-1] == i18n.strings("en")["lineTimedOut"].format(job="a job")
        status, said = command(
            monkeypatch, capsys, root, "run", path, "--wait", "0", "--json", "--lang", "ko"
        )
        assert status == 75 and json.loads(said.out)["started"] is False
    # Nothing of the run is kept, since there was none.
    assert table(root, "a") == 1 and len(jobs.logs(root, "a")) == 1
    status, said = command(monkeypatch, capsys, root, "run", path, "--wait", "soon")
    assert status == 1 and "90s" in said.err
    status, said = command(monkeypatch, capsys, root, "run", path, "--wait", "1h")
    assert status == 0 and "Waiting" not in said.err


def test_a_failed_job_keeps_its_own_status_after_waiting(root, monkeypatch, capsys):
    path = write_job(root, "a")
    (root / "a.csv").unlink()
    other = turns.Turn(root, "b")
    starts(other)
    threading.Timer(0.5, other.close).start()
    status, said = command(monkeypatch, capsys, root, "run", path)
    assert status == 1 and i18n.strings("en")["lineStarted"] in said.err


def test_skip_where_the_same_job_waits_already(root, monkeypatch, capsys):
    path = write_job(root, "a")
    with turns.Turn(root, "b") as other, turns.Turn(root, "a"):
        starts(other)
        args = ("run", path, "--skip-if-waiting")
        status, said = command(monkeypatch, capsys, root, *args)
        assert status == 0
        assert i18n.strings("en")["lineSkipped"].format(job="a job") in said.err
        status, said = command(monkeypatch, capsys, root, *args, "--json")
        assert status == 0 and json.loads(said.out) == {"started": False, "skipped": True}
        assert order() == ["a"]
    assert not table(root, "a")


def test_the_date_is_of_the_moment_the_run_was_asked_for(root, monkeypatch, capsys):
    path = write_job(root, "a", extra="run_date: {days_ago: 0, timezone: UTC}\n")
    asked = datetime(2026, 3, 1, 23, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(entry, "began", (asked, time.monotonic()))
    status, said = command(monkeypatch, capsys, root, "run", path, "--json")
    assert status == 0 and json.loads(said.out)["run_date"] == "2026-03-01"


RUN = [sys.executable, "-c", "import sys; from icebrewer.entry import main; sys.exit(main())"]


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_a_signal_takes_a_waiting_command_out(root, sig):
    path = write_job(root, "a")
    with turns.Turn(root, "b") as other:
        starts(other)
        process = subprocess.Popen(
            [*RUN, "--root", str(root), "run", str(path), "--lang", "ko"],
            stderr=subprocess.PIPE,
            text=True,
        )
        assert process.stderr.readline().startswith("대기 1번째 · b 다음에 시작")
        (item,) = turns.look()["waiting"]
        assert item["origin"] == "schedule"  # It has no terminal.
        # A process which waits has not loaded the engine.
        assert item["used"] == 0 and rss(process.pid) < 80 << 20
        process.send_signal(sig)
        assert process.wait(5) == 128 + sig
        assert i18n.strings("ko")["lineCancelled"] in process.stderr.read()
        assert order() == []
    assert not (root / ".icebrewer/jobs.db").exists()


def test_a_signal_while_a_line_is_written_still_says_goodbye(root, monkeypatch):
    """Ctrl+C or a stop can come while the place in the line is being printed."""
    read, written = os.pipe()

    class Busy:  # What the handler meets: the buffer is in use below it.
        encoding = "utf-8"

        def write(self, text):
            raise RuntimeError("reentrant call inside <_io.BufferedWriter>")

        def fileno(self):
            return written

    monkeypatch.setattr(sys, "stderr", Busy())
    entry.Teller("en", root).write("Cancelled")
    assert os.read(read, 100) == b"Cancelled\n"
    os.close(read)
    os.close(written)


def rss(pid):
    import psutil

    return psutil.Process(pid).memory_info().rss


def test_a_waiting_command_runs_when_its_turn_comes(root):
    path = write_job(root, "a")
    spoken = root / "said.txt"
    with turns.Turn(root, "b") as other, spoken.open("w") as err:
        starts(other)
        process = subprocess.Popen(
            [*RUN, "--root", str(root), "run", str(path), "--json"],
            stdout=subprocess.PIPE,
            stderr=err,
            text=True,
        )
        # It is in the line a moment before it says so.
        until(lambda: order() == ["a"] and spoken.read_text(), 30)
    out, _ = process.communicate(timeout=60)
    # The words of the line never get into the report.
    assert process.returncode == 0 and json.loads(out)["steps"]
    assert spoken.read_text().splitlines()[-1] == i18n.strings("en")["lineStarted"]
    assert table(root, "a") == 1


def test_stop_from_another_window_leaves_the_table(root, tmp_path):
    path = write_job(root, "a")
    jobs.run(root, path)
    patched = tmp_path / "patched"
    patched.mkdir()
    (patched / "sitecustomize.py").write_text(
        "import time\nfrom icebrewer import storage\nold = storage.load\n"
        "def load(*a, **k):\n    time.sleep(30)\n    return old(*a, **k)\n"
        "storage.load = load\n"
    )
    inherited = filter(None, [os.environ.get("PYTHONPATH")])
    process = subprocess.Popen(
        [*RUN, "--root", str(root), "run", str(path)],
        env=dict(os.environ, PYTHONPATH=os.pathsep.join([str(patched), *inherited])),
        stderr=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
    )
    try:
        until(lambda: any(r["status"] == "running" for r in jobs.logs(root, "a")), 20)
        until(lambda: [e for e in turns.look()["running"] if e["stoppable"]])
        (item,) = turns.look()["running"]
        assert turns.act("stop", item["id"])
        assert process.wait(15) == 128 + signal.SIGTERM
    finally:
        process.kill()
    assert jobs.logs(root, "a")[0]["interrupted"]
    assert table(root, "a") == 1
    assert turns.look()["running"] == []


def test_a_shared_folder_is_not_for_everyone(line, monkeypatch, tmp_path):
    line.chmod(0o777)
    with pytest.raises(StoreError, match="other accounts"):
        turns.look()
    line.chmod(0o770)
    turns.look()
    monkeypatch.setenv("ICEBREWER_SHARED", str(tmp_path / "gone"))
    with pytest.raises(StoreError, match="must exist"):
        turns.look()


def test_the_choice(tmp_path, monkeypatch, line):
    (line / "memory.json").write_text("{broken")
    monkeypatch.setattr(memory, "total_memory", lambda *a: 16 * GIB)
    monkeypatch.setattr(budget, "contained", lambda: False)
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    found = budget.current()
    assert found == dict(choice="light", chosen=False, memory=4 * GIB, jobs=1)
    assert budget.choose("normal") == dict(
        choice="normal", chosen=True, memory=8 * GIB, jobs=2
    )
    assert budget.choose("much")["memory"] == 16 * GIB * 7 // 10
    assert budget.choose("custom", "6GB", 3)["memory"] == 6 * GIB
    for wrong in (("custom", "6GB", 0), ("custom", 17 * GIB, 1), ("huge", None, None)):
        with pytest.raises(ValueError):
            budget.choose(*wrong)
    assert budget.current()["memory"] == 6 * GIB
    monkeypatch.setattr(memory, "total_memory", lambda *a: 4 * GIB)
    assert budget.presets()["light"] == (2 * GIB, 1)
    monkeypatch.setattr(budget, "contained", lambda: True)
    assert budget.presets()["light"] == (4 * GIB * 7 // 10, 1)


def test_the_choice_is_kept_for_the_user_and_not_the_project(
    root, line, tmp_path, monkeypatch, capsys
):
    monkeypatch.delenv("ICEBREWER_SHARED")
    monkeypatch.setattr(turns, "place", lambda: line)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    path = write_job(root, "a")
    monkeypatch.setattr(entry, "_noticed", False)
    monkeypatch.setattr(budget, "contained", lambda: False)
    status, said = command(monkeypatch, capsys, root, "run", path)
    assert status == 0 and said.err.count("icebrewer memory") == 1
    status, said = command(monkeypatch, capsys, root, "memory", "6GB", "--jobs", "2")
    assert status == 0 and "* custom" in said.out and "6GB · 2 at a time" in said.out
    assert (tmp_path / "home/.config/icebrewer/memory.json").is_file()
    other = tmp_path / "other"
    other.mkdir()
    status, said = command(monkeypatch, capsys, other, "memory", "--json")
    assert json.loads(said.out)["memory"] == 6 * GIB
    monkeypatch.setattr(entry, "_noticed", False)
    status, said = command(monkeypatch, capsys, root, "run", path)
    assert status == 0 and "icebrewer memory" not in said.err
    status, said = command(monkeypatch, capsys, root, "memory", "light", "--jobs", "2")
    assert status == 1


def test_left_is_said_only_from_history(root):
    write_history(root, "a", GIB)
    with turns.Turn(root, "a") as a:
        starts(a)
        t = i18n.strings("ko")
        (item,) = turns.look()["running"]
        assert turns.said(item, t) == "실행 중 · 약 2분 남음"
    with turns.Turn(root, "new") as new:
        starts(new)
        (item,) = turns.look()["running"]
        assert turns.said(item, i18n.strings("ko")) == "실행 중"


def test_an_unreadable_history_does_not_stop_a_job(root):
    (root / ".icebrewer").mkdir()
    with sqlite3.connect(root / ".icebrewer/jobs.db") as db:
        db.execute("CREATE TABLE runs(job TEXT)")
    with turns.Turn(root, "a") as turn:
        assert starts(turn)


@pytest.mark.parametrize(
    "text,seconds", [("90s", 90), ("30m", 1800), ("2h", 7200), ("0", 0), ("1.5m", 90)]
)
def test_duration(text, seconds):
    assert turns.duration(text) == seconds
