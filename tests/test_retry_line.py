"""A run which waits to be tried again, in the line of the computer."""

import os
import signal
import subprocess
import sys
import threading
import time

import pytest
from test_turns import line, order, root, starts, suspend, write_job  # noqa: F401

from icebrewer import chains, jobs, retry, server, turns


def resting(root):  # noqa: F811
    turn = turns.Turn(root, "a")
    assert starts(turn)
    turn.rest("first")
    return turn


def entry(key):
    with turns.book() as entries:
        return next(dict(e) for e in entries if e["id"] == key)


def until(found):
    end = time.monotonic() + 30
    while not found():
        assert time.monotonic() < end
        time.sleep(0.05)


def test_cancel_before_the_next_attempt_ends_the_retrying(root):  # noqa: F811
    turn = resting(root)
    assert turns.act("cancel", turn.id)
    with pytest.raises(turns.Cancelled):
        turn.rise()
    turn.close()


def test_cancel_after_the_next_attempt_started_leaves_it_running(root):  # noqa: F811
    turn = resting(root)
    assert turn.rise()
    assert not turns.act("cancel", turn.id)
    retry.request_stop(root, "a", "first")
    found = entry(turn.id)
    assert found["state"] == "running" and not found.get("cancel")
    assert "retry" not in found and "due" not in found
    turn.close()


def test_stop_reaches_an_attempt_which_is_due_and_waits_for_a_place(root):  # noqa: F811
    turn = resting(root)
    other = turns.Turn(root, "b")
    assert starts(other)
    ended = []

    def rise():
        try:
            ended.append(turn.rise(time.monotonic() + 30))
        except turns.NotStarted as exc:
            ended.append(type(exc))

    thread = threading.Thread(target=rise)
    thread.start()
    until(lambda: entry(turn.id).get("due"))
    retry.request_stop(root, "a", "first")
    thread.join(40)
    assert ended == [turns.Cancelled]
    other.close()
    turn.close()


RETRYING = """
import sys
from icebrewer import retry, turns
turns.spare = lambda: 64 << 30
turn = turns.Turn(sys.argv[1], "a")
turn.start()
print(flush=True)
# Longer than it takes to give the memory back, which counts as part of the wait.
again = retry.wait(turn, "first", 8, OSError("away"))
print(again, turn.limit > 0, flush=True)
sys.stdin.read()
"""


@pytest.mark.skipif(os.name != "posix", reason="suspends a process")
def test_a_suspended_retry_keeps_its_place_and_is_not_taken_for_dead(root):  # noqa: F811
    child = subprocess.Popen(
        [sys.executable, "-c", RETRYING, str(root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        child.stdout.readline()
        until(lambda: any(e.get("retry") for e in turns._read(turns.place())))
        suspend(child)
        with turns.Turn(root, "b") as other:
            turns.look()
            time.sleep(turns.STALL + 1)
            # The place which the resting job left is free for another.
            assert starts(other)
            assert order() == ["a"]
        later = turns.Turn(root, "c")
        os.kill(child.pid, signal.SIGCONT)
        assert child.stdout.readline() == "True True\n"
        assert order() == ["c"] and not starts(later)
        later.close()
    finally:
        os.kill(child.pid, signal.SIGCONT)
        child.communicate("")


SLOW_NIGHT = """
import sys, time
from icebrewer import cli, engine, turns
turns.spare = lambda: 64 << 30
real = engine.execute

def execute(doc, *args, **kwargs):
    if "serve.shop.first " in str(doc.get("locations")):
        print("loading", file=sys.stderr, flush=True)
        time.sleep(60)
    return real(doc, *args, **kwargs)

engine.execute = execute
sys.argv = ["icebrewer", "--root", sys.argv[1], "run", "--all"]
cli.main()
"""


def night_of_two(root):  # noqa: F811
    for name in ("first", "second"):
        jobs.apply(root, write_job(root, name), validate=False)


@pytest.mark.skipif(os.name != "posix", reason="stops by a signal")
def test_stop_on_the_running_job_of_a_night_ends_the_night(root):  # noqa: F811
    night_of_two(root)
    child = subprocess.Popen(
        [sys.executable, "-c", SLOW_NIGHT, str(root)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        for said in child.stderr:
            if said == "loading\n":
                break
        (running,) = turns.look()["running"]
        assert running["job"] == "first" and running["stoppable"]
        # The page names the button after what it ends.
        (shown,) = server.line_shown(root, "en")["running"]
        assert shown["night"]
        assert turns.act("stop", running["id"])
        assert child.wait(40) == 128 + signal.SIGTERM
    finally:
        child.kill()
        child.communicate()
    # The job which needs nothing from it did not run either, and a resume has both.
    assert not jobs.logs(root, "second")
    report = chains.run_all(root, resume=True)
    assert report["status"] == "success", (report["jobs"], report["failed"], report["not_run"], report.get("skipped"), report.get("errors"), list(report))
    assert [r["status"] for r in jobs.logs(root, "second")] == ["success"]
