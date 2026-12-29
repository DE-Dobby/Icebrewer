"""What must not go wrong around the line: retries, chains and broken files."""

import errno
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from icebrewer import budget, engine, entry, i18n, jobs, memory, notify, server, turns, worker

from test_turns import GIB, RUN, command, line, order, root, starts, suspend, table, until, write_history, write_job  # noqa: F401


def crowded(monkeypatch, root, *, publish=False):  # noqa: F811
    """A run which meets its limit because another job holds the rest."""
    budget.choose("custom", 4 * GIB, 2)
    neighbour = turns.Turn(root, "b")
    starts(neighbour)
    execute, tries = engine.execute, []

    def noted(*args, **kwargs):
        tries.append(1)
        return execute(*args, **kwargs)

    def grows(meter):
        late = getattr(meter, "latest", None) and (not publish or meter.published)
        return 3 * GIB if meter.job and late else GIB // 4

    monkeypatch.setattr(engine, "execute", noted)
    monkeypatch.setattr(memory.Meter, "resident", grows)
    return neighbour, tries


@pytest.mark.parametrize("wait", [0, 0.5])
def test_the_longest_wait_is_over_once_a_job_has_started(root, monkeypatch, wait):  # noqa: F811
    path = write_job(root, "a")
    neighbour, tries = crowded(monkeypatch, root)
    release = threading.Timer(1, neighbour.close)

    def told(item):
        # Counted from when the first try has ended, and longer than ``wait``.
        if item and tries and not release.ident:
            release.start()

    try:
        result = jobs.run(root, path, parallel=1, on_wait=told, wait=wait)
    finally:
        neighbour.close()
    assert result["status"] == "success" and len(tries) == 2


TWICE = """name: a
collect:
  s: {path: "s*.csv", header: [id, amount]%s}
serve:
  shop.one: {from: s, mode: append}
  shop.two: {from: s, mode: append}
"""


@pytest.mark.parametrize("raw", ["", ", save_raw: raw.s"], ids=["read", "kept"])
def test_a_second_try_keeps_what_the_first_one_said(root, monkeypatch, raw):  # noqa: F811
    """One table is loaded, and the memory of the next is another job's."""
    path = root / "a.yaml"
    path.write_text(TWICE % raw)
    first = root / "s1.csv"
    first.write_text("id,amount\n1,2\n")
    jobs.run(root, path, parallel=1)
    first.unlink()
    (root / "s2.csv").write_text("id,amount,fee\n2,3,9\n")
    neighbour, tries = crowded(monkeypatch, root)
    until_second = memory.Meter.resident
    monkeypatch.setattr(
        memory.Meter,
        "resident",
        lambda m: until_second(m) if getattr(m, "latest", None) == "shop.two" else GIB // 4,
    )

    def told(item):
        # The first try has ended, and waits for what the other job holds.
        if item and tries:
            neighbour.close()

    try:
        result = jobs.run(root, path, parallel=1, on_wait=told)
    finally:
        neighbour.close()
    assert len(tries) == 2 and result["status"] == "success"
    assert (table(root, "one"), table(root, "two")) == (2, 2)
    history = jobs.logs(root, "a", result["run_id"])["steps"]
    for steps in (result["steps"], history):
        said = {
            k: [w["kind"] for w in v["account"]["warnings"]] for k, v in steps.items()
        }
        assert said == {
            "s": ["newColumns"],
            "publish": ["newColumnsLeftOut"],
            "publish_2": ["newColumnsLeftOut"],
        }
        assert steps["publish"]["status"] == "done" and steps["publish"]["added"] == 1
        if raw:
            assert (steps["s"]["raw_status"], steps["s"]["raw_rows"]) == ("rawSaved", 1)


@pytest.mark.parametrize("why", ["file", "stop", "memory"])
def test_a_failed_second_try_says_what_the_first_one_loaded(root, monkeypatch, why):  # noqa: F811
    path = root / "a.yaml"
    path.write_text(TWICE % "")
    (root / "s1.csv").write_text("id,amount\n1,2\n")
    neighbour, tries = crowded(monkeypatch, root)
    monkeypatch.setattr(
        memory.Meter,
        "resident",
        lambda m: 9 * GIB // (4 - len(tries)) if getattr(m, "latest", 0) == "shop.two" else GIB // 4,
    )
    ended = []
    monkeypatch.setattr(notify.Chain, "finish", lambda chain, ok: ended.append((ok, len(chain.jobs))))

    def told(item):
        if item and tries:
            if why == "file":
                (root / "s2.csv").write_text("id,amount\n5,5\n")
            if why == "stop":
                raise KeyboardInterrupt
            neighbour.close()

    results = {}
    try:
        with pytest.raises(KeyboardInterrupt if why == "stop" else ValueError) as error:
            jobs.run(root, path, parallel=1, on_wait=told, results=results)
    finally:
        neighbour.close()
    assert (table(root, "one"), table(root, "two")) == (1, None)
    assert results["publish"]["status"] == "done" and ended == [(False, 1)]
    if why == "file":
        exc = error.value
        assert str(exc) == "source_changed" and exc.status == "partial"
        assert exc.loaded == ["shop.one"] and not exc.resume["available"]
    if why == "memory":
        assert len(tries) == 2 and "Already published shop.one" in str(error.value)


def test_a_job_which_meets_its_share_runs_again_with_all(root, monkeypatch):  # noqa: F811
    """The rest of the memory is free, so nothing else crowds it."""
    budget.choose("custom", 4 * GIB, 2)
    path = write_job(root, "a")
    execute, limits = engine.execute, []

    def meets(*args, **kwargs):
        meter = memory._active.get()
        limits.append(meter.limit)
        if meter.limit < 4 * GIB:
            meter.exceeded()
        return execute(*args, **kwargs)

    monkeypatch.setattr(engine, "execute", meets)
    assert jobs.run(root, path)["status"] == "success"
    assert limits == [2 * GIB, 4 * GIB] and table(root, "a") == 1


def test_a_lost_answer_does_not_ask_for_another_run():
    """The run may have loaded tables, or may still go on."""
    said = str(worker.Lost())
    assert "Look at the run history" in said
    assert "실행 기록" in i18n.translate_error(said, "ko")


def test_a_cancelled_second_try_is_a_failure(root, monkeypatch):  # noqa: F811
    path = write_job(root, "a")
    neighbour, tries = crowded(monkeypatch, root)

    def told(item):
        if item and tries:
            turns.act("cancel", item["id"])

    try:
        with pytest.raises(ValueError, match="Memory limit") as error:
            jobs.run(root, path, parallel=1, on_wait=told)
    finally:
        neighbour.close()
    assert not isinstance(error.value, turns.NotStarted)
    assert jobs.logs(root, "a")[0]["status"] == "failed"


def test_a_job_of_a_chain_can_be_taken_out_while_another_run_of_it_goes_on(root):  # noqa: F811
    for name, after in (("a", ()), ("b", ["a"])):
        jobs.apply(root, write_job(root, name, after))

    def told(item):
        if item and item["job"] == "b":
            turns.act("cancel", item["id"])

    with jobs.lock(root, "b"):
        result = jobs.run(root, "a", on_wait=told)
    assert result["skipped_downstream"] == {"b": "cancelled"}
    assert (table(root, "a"), table(root, "b")) == (1, None)


def test_a_second_run_of_a_job_lets_others_pass_while_the_first_goes_on(root):  # noqa: F811
    budget.choose("custom", 4 * GIB, 2)
    first, again, other = (turns.Turn(root, name) for name in ("a", "a", "b"))
    assert starts(first)
    assert not starts(again)
    t = i18n.strings("en")
    said = turns.said(turns.look()["waiting"][0], t)
    assert said == "Waiting, number 1 · " + t["lineSame"]
    assert starts(other)
    first.close()
    assert starts(again)
    again.close()
    other.close()


@pytest.mark.parametrize(
    "text", ["[1]", "[{}]", '[{"id": 3}]', '[{"id": "zz"}]', '{"a": 1}', "", "x", "[null]"]
)
def test_a_damaged_line_starts_anew(root, line, text):  # noqa: F811
    (line / "line.json").write_text(text)
    with turns.Turn(root, "a") as turn:
        assert starts(turn)


def test_damage_while_a_job_runs_keeps_its_memory_counted(root, line):  # noqa: F811
    with turns.Turn(root, "a") as a, turns.Turn(root, "b") as b:
        starts(a)
        (line / "line.json").write_text("[1]")
        until(lambda: turns.look()["running"])
        assert not starts(b)


def test_a_line_which_cannot_be_written_does_not_fail_what_ran(root, line, monkeypatch):  # noqa: F811
    path = write_job(root, "a")
    execute = engine.execute

    def then(*args, **kwargs):
        try:
            return execute(*args, **kwargs)
        finally:
            line.chmod(0o500)

    monkeypatch.setattr(engine, "execute", then)
    try:
        assert jobs.run(root, path)["status"] == "success"
    finally:
        line.chmod(0o700)
    assert turns.look()["running"] == []


def test_a_next_job_which_gets_no_turn_is_named(root, line, monkeypatch):  # noqa: F811
    for name, after in (("a", []), ("b", ["a"])):
        jobs.apply(root, write_job(root, name, after=after))
    execute = jobs.execute_one

    def then(*args):
        try:
            return execute(*args)
        finally:
            line.chmod(0o500)

    monkeypatch.setattr(jobs, "execute_one", then)
    try:
        with pytest.raises(Exception, match="shared folder") as failed:
            jobs.run(root, "a")
    finally:
        line.chmod(0o700)
    # The first job went well, and is not the one which failed.
    assert failed.value.downstream == "b"
    assert [r["status"] for r in jobs.logs(root, "a")] == ["success"]


def test_the_advice_is_about_the_limit_which_binds(root, monkeypatch):  # noqa: F811
    path = write_job(root, "a")
    monkeypatch.setattr(
        memory.Meter,
        "resident",
        lambda meter: 5 * GIB if getattr(meter, "latest", None) else GIB // 4,
    )
    (root / ".icebrewer").mkdir(exist_ok=True)
    (root / ".icebrewer/memory.txt").write_text("20GB")
    with pytest.raises(ValueError, match="which all jobs share to 8GB"):
        jobs.run(root, path, parallel=1)


def test_an_unusable_choice_is_the_default(line):  # noqa: F811
    for text in ('{"choice": "custom", "memory": 1e999, "jobs": 1}', "[]", '{"choice": []}'):
        (line / "memory.json").write_text(text)
        assert budget.current()["choice"] == "light"


def test_two_projects_at_the_same_path_are_not_one(tmp_path):
    """Containers mount different projects at the same place, and share the line."""
    work = tmp_path / "work"
    work.mkdir()
    with turns.Turn(tmp_path, "busy") as busy, turns.Turn(work, "load"):
        starts(busy)
        work.rename(tmp_path / "one")
        work.mkdir()
        with turns.Turn(work, "load", skip=True):  # The other one waits, not this.
            found = turns.look()["waiting"]
            assert [e["job"] for e in found] == ["load", "load"]
            assert [turns.of(e, work) for e in found] == [False, True]
        with turns.Turn(work, "load"), pytest.raises(turns.AlreadyWaiting):
            turns.Turn(work, "load", skip=True)


DATED = "run_date: {days_ago: 0, timezone: UTC}\n"


@pytest.mark.parametrize(
    "waits, skipped",
    [
        (["run", "a", "--date", "2026-03-02"], True),
        (["run", "a", "--date", "2026-03-01"], False),
        (["run", "a", "--date", "2026-03-02", "--transform-only"], False),
        (["run", "a", "--date", "2026-03-02", "--only"], False),
        (["run", "a.yaml", "--date", "2026-03-02"], False),
        (["run", "a", "--resume"], False),
        (["apply", "a.yaml"], False),
    ],
    ids=["same", "day", "transforms", "only", "file", "resume", "apply"],
)
def test_only_a_run_which_does_the_same_is_waited_for(root, monkeypatch, capsys, waits, skipped):  # noqa: F811
    """A scheduler takes status 0 for loaded, so nothing else may stand for it."""
    jobs.apply(root, write_job(root, "a", extra=DATED))
    now = datetime(2026, 3, 2, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(entry, "began", (now, time.monotonic()))
    with turns.Turn(root, "b") as other:
        starts(other)
        first = subprocess.Popen(
            [*RUN, *waits], cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        try:
            until(lambda: [e["job"] for e in turns.look()["waiting"]] == ["a"])
            args = ("run", "a", "--skip-if-waiting", "--wait", "0")
            status, _ = command(monkeypatch, capsys, root, *args)
        finally:
            first.kill()
            first.wait()
    assert status == (0 if skipped else 75)


def test_a_run_of_the_list_waits_for_a_registration_which_came_later(root, monkeypatch):  # noqa: F811
    """The registration has the lock of the job before the run gets its turn."""
    path = write_job(root, "a")
    item = dict(id="a", path=str(path.resolve()), version=path.read_text())
    execute, going, go = engine.execute, threading.Event(), threading.Event()

    def held(*args, **kwargs):
        if kwargs.get("validate"):
            going.set()
            go.wait(20)
        return execute(*args, **kwargs)

    monkeypatch.setattr(engine, "execute", held)
    other = threading.Thread(target=jobs.apply, args=(root, path))
    other.start()
    going.wait(20)
    try:
        jobs.run(
            root, "a", candidate=item, expected="missing", on_wait=lambda item: go.set()
        )
    finally:
        go.set()
        other.join()
    assert table(root, "a") == 1 and [j["id"] for j in jobs.listing(root)] == ["a"]


WAIT = """
import sys
from icebrewer import turns
turns.spare = lambda: 64 << 30
turns.Turn(sys.argv[1], "asleep").start()
"""


def test_a_suspended_job_does_not_hold_up_the_line(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(turns, "STALL", 1)
    with turns.Turn(root, "a") as a:
        starts(a)
        process = subprocess.Popen([sys.executable, "-c", WAIT, str(root)])
        try:
            until(lambda: [e["job"] for e in turns.look()["waiting"]] == ["asleep"])
            with turns.Turn(root, "b") as b, turns.Turn(root, "c") as c:
                suspend(process)
                a.close()
                assert not starts(b)  # It may only be slow.
                time.sleep(1.2)
                assert starts(b) and not starts(c)
                t = i18n.strings("en")
                first, second = (turns.said(e, t) for e in turns.look()["waiting"])
                assert first == "Waiting, number 1 · " + t["lineStalled"]
                assert second == "Waiting, number 2 · starts after b"
                process.send_signal(signal.SIGCONT)
                time.sleep(0.5)
                b.close()
                # It still has its place.
                assert not starts(c)
                assert process.wait(10) == 0
                assert starts(c)
        finally:
            process.kill()


def test_a_folder_where_tmp_cannot_be_written(monkeypatch, tmp_path):
    monkeypatch.delenv("ICEBREWER_SHARED")
    made = []

    def make(folder):
        made.append(str(folder))
        if folder.parent == Path("/tmp"):
            raise OSError(errno.EROFS, "Read-only file system", str(folder))

    monkeypatch.setattr(turns, "_make", make)
    monkeypatch.setattr(budget, "checked", lambda folder: folder)
    monkeypatch.setattr(Path, "is_dir", lambda path: True)
    name = f"icebrewer-{os.getuid()}"
    assert str(turns.place()) == "/dev/shm/" + name
    assert made == ["/tmp/" + name, "/dev/shm/" + name]


def test_an_account_without_a_home_folder(monkeypatch):
    monkeypatch.delenv("ICEBREWER_SHARED")

    def nobody():
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", nobody)
    assert budget.current()["choice"] == "light"


@pytest.mark.parametrize("text", ["90000GB", "banana"])
def test_a_limit_which_cannot_be_used_can_be_taken_away(root, line, text):  # noqa: F811
    (root / ".icebrewer").mkdir()
    (root / ".icebrewer/memory.txt").write_text(text)
    found = server.request(root / "a.yaml", "budget", {"choice": "light"}, root)
    assert found["choice"] == "light" and found["job_limit_unusable"]
    body = dict(value="auto", revision=found["job_limit_revision"])
    server.request(root / "a.yaml", "memory", body, root)
    assert "job_limit_unusable" not in server.request(root / "a.yaml", "budget", {}, root)


def test_what_is_said_when_the_command_ends_while_a_job_waits(capsys):
    t = i18n.strings("en")
    entry_of = lambda job: dict(  # noqa: E731
        job=job, name=job, state="waiting", place=1, blocked=False, after=None, how=None
    )
    teller = entry.Teller("en", None, "a")
    teller.left()
    assert not capsys.readouterr().err
    teller(entry_of("a"))
    teller.left()
    assert capsys.readouterr().err.splitlines()[-1] == t["lineCancelled"]
    teller(None)
    teller(entry_of("b"))
    teller.left()
    # The table of the first job is not as it was.
    assert capsys.readouterr().err.splitlines()[-1] == t["skippedCancelled"].format(job="b")


def test_counts_give_way_to_a_run_in_another_process_and_previews_do_not():
    with memory.apart():
        assert memory.busy()
        with pytest.raises(memory.RunStarted), memory.yielding(to_apart=True):
            pass
        with memory.yielding():
            memory.check()
    assert not memory.busy()
    with pytest.raises(memory.RunStarted), memory.yielding(to_apart=True):
        with memory.apart():
            memory.check()


def test_the_clock_may_change(root, monkeypatch):  # noqa: F811
    write_history(root, "a", GIB)
    now = time.time
    with turns.Turn(root, "a") as a, turns.Turn(root, "b") as b:
        starts(a)
        for shift in (-86400, 86400):
            monkeypatch.setattr(time, "time", lambda: now() + shift)
            assert not starts(b)
            found = turns.look()
            assert [e["job"] for e in found["running"]] == ["a"]
            left = found["running"][0]["left"]
            assert left is None or left <= 121
        a.close()
        assert starts(b)


def test_a_suspended_run_does_not_stand_for_another(root, monkeypatch, capsys):  # noqa: F811
    """It loads nothing before somebody brings it back, which may be never."""
    monkeypatch.setattr(turns, "STALL", 1)
    monkeypatch.setattr(turns, "LOOK", 1)
    jobs.apply(root, write_job(root, "a"))
    args = ("run", "a", "--skip-if-waiting")
    with turns.Turn(root, "b") as other:
        starts(other)
        first = subprocess.Popen([*RUN, "run", "a"], cwd=root, stderr=subprocess.DEVNULL)
        try:
            until(lambda: order() == ["a"])
            suspend(first)
            time.sleep(1.2)
            other.close()
            assert command(monkeypatch, capsys, root, *args)[0] == 0
            assert table(root, "a") == 1
        finally:
            first.kill()
            first.wait()


def test_a_computer_which_slept_skips_as_before(root, monkeypatch, capsys):  # noqa: F811
    jobs.apply(root, write_job(root, "a"))
    with turns.Turn(root, "b") as other, turns.Turn(root, "a") as first:
        starts(other)
        os.utime(first.fd, (0, 0))
        threading.Timer(0.5, os.utime, [first.fd]).start()
        args = ("run", "a", "--skip-if-waiting", "--wait", "0")
        assert command(monkeypatch, capsys, root, *args)[0] == 0


def test_a_cancelled_run_does_not_stand_for_another(root, monkeypatch, capsys):  # noqa: F811
    jobs.apply(root, write_job(root, "a"))
    with turns.Turn(root, "b") as other, turns.Turn(root, "a") as first:
        starts(other)
        turns.act("cancel", first.id)
        args = ("run", "a", "--skip-if-waiting", "--wait", "0")
        assert command(monkeypatch, capsys, root, *args)[0] == 75


def test_a_run_goes_on_past_a_suspended_one_of_its_job(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(turns, "STALL", 1)
    monkeypatch.setattr(budget, "current", lambda: dict(memory=4 << 30, jobs=2))
    jobs.apply(root, write_job(root, "a"))
    with jobs.lock(root, "a"):
        first = subprocess.Popen([*RUN, "run", "a"], cwd=root, stderr=subprocess.DEVNULL)
        until(lambda: order() == ["a"])
        suspend(first)
        ended = []
        run = threading.Thread(
            target=lambda: ended.append(
                jobs.run(root, "a", on_wait=lambda item: None, wait=20)
            )
        )
        run.start()
        until(lambda: order() == ["a", "a"])
    try:
        run.join(15)
        assert ended and table(root, "a") == 1
        # Brought back, it takes its turn as well.
        first.send_signal(signal.SIGCONT)
        assert first.wait(20) == 0 and table(root, "a") == 2
    finally:
        first.kill()
        first.wait()
        run.join()


def test_a_run_id_which_ran_before_does_not_stand_for_a_new_run(root, monkeypatch, capsys):  # noqa: F811
    """It keeps the date of then, and leaves out what it has loaded."""
    jobs.apply(root, write_job(root, "a", extra=DATED))
    jobs.run(root, "a", run_id="old", date="2025-01-01")
    args = ("run", "a", "--skip-if-waiting", "--wait", "0")
    for known, status in (("old", 75), ("new", 0)):
        with turns.Turn(root, "b") as other:
            starts(other)
            first = subprocess.Popen(
                [*RUN, "run", "a", "--run-id", known], cwd=root, stderr=subprocess.DEVNULL
            )
            try:
                until(lambda: order() == ["a"])
                assert command(monkeypatch, capsys, root, *args)[0] == status
            finally:
                first.kill()
                first.wait()


def test_every_job_which_a_cancelled_one_keeps_from_running_is_named(root):  # noqa: F811
    for name, after in (("a", ()), ("b", ["a"]), ("c", ["b"]), ("d", ["c"]), ("e", ["a"])):
        jobs.apply(root, write_job(root, name, after))

    def told(item):
        if item and item["job"] == "b":
            turns.act("cancel", item["id"])

    with jobs.lock(root, "b"):
        result = jobs.run(root, "a", on_wait=told)
    assert result["skipped_downstream"] == dict(b="cancelled", c="not_reached", d="not_reached")
    assert list(result["downstream"]) == ["e"]


@pytest.mark.parametrize("wrong", [("--date", "2025-13-01"), ("--parallel", "x")])
def test_a_wrong_option_is_said_before_the_wait(root, wrong):  # noqa: F811
    jobs.apply(root, write_job(root, "a", extra=DATED))
    with turns.Turn(root, "b") as other:
        starts(other)
        done = subprocess.run(
            [*RUN, "run", "a", *wrong, "--wait", "1"], cwd=root, capture_output=True, text=True
        )
    assert done.returncode == 1 and "Waiting" not in done.stderr


def test_a_job_alone_goes_on_where_linux_can_swap(root, monkeypatch):  # noqa: F811
    """It did before jobs shared their memory. Beside others it would slow them."""
    budget.choose("custom", 4 * GIB, 2)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(budget, "left", lambda: 4 * GIB)
    # Also not what this test process holds, which grows with the tests before.
    process = turns.psutil.Process
    small = SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=GIB // 8))
    monkeypatch.setattr(turns.psutil, "Process", lambda *pid: process(*pid) if pid else small)
    swap = [0]
    monkeypatch.setattr(budget, "swap", lambda: swap[0])
    with turns.Turn(root, "a") as a:
        starts(a)
        assert a.borrow(3 * GIB) < 3 * GIB and a.tight
        swap[0] = 8 * GIB
        with turns.Turn(root, "b") as b:
            starts(b)
            b.give_back()
            assert a.borrow(3 * GIB) >= 3 * GIB
            # What was chosen for all jobs still holds.
            assert a.borrow(5 * GIB) == a.limit <= 4 * GIB
    for name in "ab":
        write_history(root, name, GIB)
    with turns.Turn(root, "a") as a, turns.Turn(root, "b") as b:
        assert starts(a) == starts(b) == GIB * 6 // 5
        assert a.borrow(2 * GIB) < 2 * GIB


def test_the_swap_of_a_container(tmp_path, monkeypatch):
    limit = tmp_path / "memory.max"
    monkeypatch.setattr(memory, "limit_files", lambda: {limit})
    whole = budget.psutil.swap_memory()._replace(free=900)
    monkeypatch.setattr(budget.psutil, "swap_memory", lambda: whole)
    assert budget.swap() == 900
    limit.write_text("max\n")
    assert budget.swap() == 900
    limit.write_text("5000\n")
    assert budget.swap() == 0  # Nothing says that there is any.
    (tmp_path / "memory.swap.max").write_text("700\n")
    (tmp_path / "memory.swap.current").write_text("100\n")
    assert budget.swap() == 600
    (tmp_path / "memory.swap.max").write_text("max\n")
    assert budget.swap() == 900


HOLDS = """
import os, signal, sys, time
from icebrewer import turns
with turns.Turn(sys.argv[1], "slow") as turn:
    with turns.book() as entries:
        turn._mine(entries)["name"] = "changed"
        print("held", flush=True)
        sys.stdin.readline()
    print("left", flush=True)
    turn.start()
"""


def holder(root):  # noqa: F811
    """A process which has the lock of the line until it is told to go on."""
    process = subprocess.Popen(
        [sys.executable, "-c", HOLDS, str(root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        process_group=0,  # Else a Ctrl+Z would suspend the tests as well.
    )
    assert process.stdout.readline() == "held\n"
    return process


def test_a_slow_process_keeps_the_lock_of_the_line(root, monkeypatch):  # noqa: F811
    """A computer short of memory can take long for a moment of work."""
    monkeypatch.setattr(turns, "FROZEN", 0.5, raising=False)
    process, looked = holder(root), []
    thread = threading.Thread(target=lambda: looked.append(turns.look()), daemon=True)
    try:
        thread.start()
        thread.join(2)
        assert not looked
        process.communicate("\n", timeout=30)
        assert process.returncode == 0
        thread.join(10)
        assert looked
    finally:
        process.kill()
        process.wait()


def test_ctrl_z_waits_until_the_line_is_free(root):  # noqa: F811
    process = holder(root)
    status = psutil.Process(process.pid).status
    try:
        process.send_signal(signal.SIGTSTP)
        time.sleep(0.5)
        assert status() != psutil.STATUS_STOPPED
        process.stdin.write("\n")
        process.stdin.flush()
        until(lambda: status() == psutil.STATUS_STOPPED)
        assert [e["name"] for e in turns.look()["running"]] == ["changed"]
        process.send_signal(signal.SIGCONT)
        assert process.wait(30) == 0
    finally:
        process.kill()
        process.wait()


WANTS_THE_LINE = """
import sys, threading, time
from icebrewer import turns
if sys.argv[1] == "threads":
    threading.Thread(target=time.sleep, args=(60,), daemon=True).start()
print(flush=True)
with turns.book():
    print(flush=True)
    time.sleep(float(sys.argv[2]))
print(flush=True)
sys.stdin.read()
"""


def stopped(process):
    return psutil.Process(process.pid).status() == psutil.STATUS_STOPPED


@pytest.fixture
def wanting():
    started = []

    def start(*args):
        # A group of its own, where SIGTSTP stops as it does from a terminal.
        process = subprocess.Popen(
            [sys.executable, "-c", WANTS_THE_LINE, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            process_group=0,
        )
        started.append(process)
        process.stdout.readline()
        return process

    yield start
    for process in started:
        process.kill()
        process.communicate()


def line_is_free():
    fd = turns._open(turns.place(), "lock")
    try:
        return turns._free(fd)
    finally:
        os.close(fd)


@pytest.mark.skipif(os.name != "posix", reason="suspends a process")
def test_a_process_stopped_while_it_waits_for_the_line_does_not_get_it(wanting):
    with turns.book():
        waiter = wanting("one", "0")
        time.sleep(0.3)
        waiter.send_signal(signal.SIGSTOP)
        until(lambda: stopped(waiter))
    assert line_is_free()


@pytest.mark.skipif(os.name != "posix", reason="suspends a process")
def test_ctrl_z_with_more_than_one_thread_waits_until_the_line_is_left(wanting):
    holder = wanting("threads", "1")
    holder.stdout.readline()
    holder.send_signal(signal.SIGTSTP)
    until(lambda: stopped(holder))
    assert line_is_free()
    holder.send_signal(signal.SIGCONT)
    assert holder.stdout.readline() == "\n"
