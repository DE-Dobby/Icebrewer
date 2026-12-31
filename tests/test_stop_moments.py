"""Stop, pressed at any moment from Run to the end of the run, is obeyed, and a
table is loaded whole or not at all."""

import contextlib
import os
import signal
import subprocess
import sys
import threading
import time

import pytest

from icebrewer import jobs, turns, worker
from test_turns import RUN, line, root, table, until, write_job  # noqa: F401

# How long every load takes before it replaces anything.
SLOW = 4


@pytest.fixture
def slow(tmp_path, monkeypatch):
    """Loads of the job "b" take a while, in every process started from here."""
    patched = tmp_path / "patched"
    patched.mkdir()
    (patched / "sitecustomize.py").write_text(
        "import time\nfrom icebrewer import memory\nold = memory.publish\n"
        "def publish(name, commit):\n"
        f"    if name == 'shop.b':\n        time.sleep({SLOW})\n"
        "    return old(name, commit)\n"
        "memory.publish = publish\n"
    )
    path = os.pathsep.join(filter(None, (str(patched), os.environ.get("PYTHONPATH"))))
    monkeypatch.setenv("PYTHONPATH", path)


@pytest.fixture
def server(monkeypatch):
    """This process takes turns as the server of the pages does."""
    monkeypatch.setattr(turns, "stoppable", True)
    runs = worker.Runs()
    yield runs
    runs.close()


@pytest.fixture(params=["idle", "loaded"])
def load(request):
    burner = None
    if request.param == "loaded":
        burner = subprocess.Popen([sys.executable, "-c", "while True: pass"])
    yield request.param
    if burner:
        burner.kill()
        burner.wait()


class Run:
    """A run of the pages, going on beside the test."""

    def __init__(self, function):
        self.error = self.result = None

        def work():
            try:
                self.result = function()
            except BaseException as exc:
                self.error = exc

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def end(self):
        self.thread.join(60)
        assert not self.thread.is_alive()


def entry(job):
    found = turns.look()
    return next(
        (e for e in found["running"] + found["waiting"] if e["job"] == job), None
    )


def registered(root, name, after=()):  # noqa: F811
    """A registered job which has run once, so that its table holds one row."""
    path = write_job(root, name, after=after)
    jobs.apply(root, path)
    jobs.run(root, path)


# From the press itself, closely around where a process takes over, to 2 s.
MOMENTS = [
    0,
    0.02,
    0.05,
    0.1,
    0.15,
    0.2,
    0.25,
    0.3,
    0.4,
    0.5,
    0.65,
    0.8,
    1,
    1.2,
    1.4,
    1.6,
    1.8,
    2,
]


@pytest.mark.parametrize("moment", MOMENTS)
def test_stop_at_any_moment_leaves_the_table(root, slow, server, load, moment):  # noqa: F811
    registered(root, "b")
    turn = worker.claim(root, "b")
    run = Run(lambda: server.run(root, "b", turn=turn))
    time.sleep(moment)
    assert turns.act("stop", turn.id) is True
    run.end()
    assert isinstance(run.error, (turns.Cancelled, InterruptedError)), run.error
    assert table(root, "b") == 1
    assert entry("b") is None
    # And once it is over, that is what is said.
    assert turns.act("stop", turn.id) is None


def test_stop_as_the_process_turns_to_the_job_is_said(
    root,  # noqa: F811
    tmp_path,
    slow,
    server,  # noqa: F811
):
    registered(root, "b")
    # A Stop which arrives once it is listened for, and before the job has begun.
    with (tmp_path / "patched" / "sitecustomize.py").open("a") as patch:
        patch.write(
            "import os, signal\n"
            "from icebrewer import cli\n"
            "listen = cli.interruptible\n"
            "def interruptible(work, *rest):\n"
            "    def pressed():\n"
            "        os.kill(os.getpid(), signal.SIGTERM)\n"
            "        time.sleep(30)\n"
            "    return listen(pressed, *rest)\n"
            "cli.interruptible = interruptible\n"
        )
    with pytest.raises(InterruptedError):
        server.run(root, "b")
    assert table(root, "b") == 1
    assert entry("b") is None


def test_a_stop_while_a_thread_of_a_pool_starts_ends_the_process(
    root,  # noqa: F811
    tmp_path,
    slow,
    server,  # noqa: F811
):
    registered(root, "b")
    # The Stop arrives when the thread has begun and the pool has not noted it.
    with (tmp_path / "patched" / "sitecustomize.py").open("a") as patch:
        patch.write(
            "import os, signal, threading\n"
            "from concurrent.futures import ThreadPoolExecutor\n"
            "start = threading.Thread.start\n"
            "def pressed(thread):\n"
            "    threading.Thread.start = start\n"
            "    start(thread)\n"
            "    os.kill(os.getpid(), signal.SIGTERM)\n"
            "    time.sleep(30)\n"
            "def publish(name, commit):\n"
            "    threading.Thread.start = pressed\n"
            "    ThreadPoolExecutor(1).submit(int)\n"
            "memory.publish = publish\n"
        )
    run = Run(lambda: server.run(root, "b"))
    run.thread.join(30)
    assert not run.thread.is_alive(), "The stopped process did not end"
    assert isinstance(run.error, InterruptedError), run.error
    assert table(root, "b") == 1
    assert entry("b") is None


# Where a load would publish: a thread which nothing ever ends.
ENDLESS = (
    "import os, signal, threading\n"
    "def publish(name, commit):\n"
    "    threading.Thread(target=threading.Event().wait).start()\n"
)


def test_a_stopped_process_waits_for_no_thread(root, tmp_path, slow, server):  # noqa: F811
    registered(root, "b")
    with (tmp_path / "patched" / "sitecustomize.py").open("a") as patch:
        patch.write(
            ENDLESS + "    os.kill(os.getpid(), signal.SIGTERM)\n"
            "    time.sleep(30)\n"
            "memory.publish = publish\n"
        )
    run = Run(lambda: server.run(root, "b"))
    run.thread.join(15)  # Sooner than the server would end it.
    assert not run.thread.is_alive(), "The stopped process did not end"
    assert isinstance(run.error, InterruptedError), run.error
    assert table(root, "b") == 1
    assert entry("b") is None


def test_a_stopped_command_waits_for_no_thread(root, tmp_path, slow):  # noqa: F811
    path = write_job(root, "b")
    jobs.run(root, path)
    with (tmp_path / "patched" / "sitecustomize.py").open("a") as patch:
        patch.write(
            ENDLESS + "    os.kill(os.getpid(), signal.SIGTERM)\n"
            "    time.sleep(30)\n"
            "memory.publish = publish\n"
        )
    process = subprocess.run(
        [*RUN, "--root", str(root), "run", str(path)],
        capture_output=True,
        timeout=40,
    )
    assert process.returncode == 128 + signal.SIGTERM, process.stderr
    assert table(root, "b") == 1
    assert entry("b") is None


def test_stop_for_a_job_which_has_ended_stops_those_after_it(root, slow, server):  # noqa: F811
    registered(root, "a")
    registered(root, "b", after=["a"])
    turn = worker.claim(root, "a")
    run = Run(lambda: server.run(root, "a", turn=turn))
    until(lambda: entry("b"), 30)  # "a" has ended, and its page may not know.
    assert turns.act("stop", turn.id) is True
    run.end()
    assert isinstance(run.error, InterruptedError), run.error
    assert (table(root, "a"), table(root, "b")) == (2, 1)
    assert turns.look()["running"] == turns.look()["waiting"] == []


def test_stop_for_an_earlier_job_ends_a_run_of_all(
    root,  # noqa: F811
    tmp_path,
    slow,
    server,  # noqa: F811
):
    registered(root, "a")
    registered(root, "b", after=["a"])
    # The first job takes a while too, so that its entry is surely seen.
    patch = tmp_path / "patched" / "sitecustomize.py"
    text = patch.read_text()
    patch.write_text(text.replace("== 'shop.b'", "in ('shop.a', 'shop.b')"))
    run = Run(lambda: server.run(root, None, night=True, resume=False, run_id="n"))
    seen = []
    until(lambda: seen.append(entry("a")) or entry("b") or seen[-1], 30)
    first = next(e for e in seen if e)
    until(lambda: entry("b"), 30)
    assert turns.act("stop", first["id"]) is True
    run.end()
    assert isinstance(run.error, InterruptedError), run.error
    assert table(root, "b") == 1


@pytest.mark.parametrize("moment", [0, 0.1, 0.3, 0.6, 1, 1.5, 2])
def test_stop_of_a_command_at_any_moment(root, slow, moment):  # noqa: F811
    path = write_job(root, "b")
    jobs.run(root, path)
    process = subprocess.Popen(
        [*RUN, "--root", str(root), "run", str(path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        until(lambda: entry("b"), 30)
        time.sleep(moment)
        # What another window does with what it shows.
        item = entry("b")
        assert item["state"] == "waiting" or item["stoppable"], item
        assert turns.act("stop", item["id"]) is True
        assert process.wait(30) in (75, 128 + signal.SIGTERM)
    finally:
        process.kill()
    assert table(root, "b") == 1


def test_a_stop_at_no_moment_leaves_a_write_counted(monkeypatch):
    """A write which stays counted is one for which every later Stop waits. The
    Stop is raised before each instruction of a write in turn."""
    ours = {
        turns.writing.__wrapped__.__code__,
        contextlib._GeneratorContextManager.__enter__.__code__,
        contextlib._GeneratorContextManager.__exit__.__code__,
    }

    def say(turn, now):
        turn._said = now

    def write(at):
        seen = [0]

        def trace(frame, event, arg):
            if frame.f_code not in ours:
                return None
            frame.f_trace_opcodes = True
            if event == "opcode":
                seen[0] += 1
                if seen[0] == at:
                    raise SystemExit(143)
            return trace

        kinds = dict(_said=False, _complete=False, _writes=0, say_writing=say)
        token = turns.active.set(type("Told", (), kinds)())
        monkeypatch.setattr(turns, "_closed", False)
        # 3.12 reports no instruction unless some frame asked before settrace.
        sys._getframe().f_trace_opcodes = True
        sys.settrace(trace)
        try:
            with turns.writing():
                pass
        except SystemExit as stop:
            # Held, as while a run unwinds: nothing is taken apart by itself.
            return seen[0], stop
        finally:
            sys.settrace(None)
            turns.active.reset(token)
        return seen[0], None

    wrong = []

    def walk():
        try:
            for at in range(1, 500):
                seen, stop = write(at)
                while turns._gate._is_owned():  # No signal comes there, a trace does.
                    turns._gate.release()
                turns.abandon([])
                assert turns.writes() == 0, at
                if seen < at:
                    break
            assert at > 30
        except BaseException as error:
            wrong.append(error)

    # In a thread of its own: Python keeps an exception which was being handled
    # at such a stop, and later tests would find it in theirs.
    thread = threading.Thread(target=walk, daemon=True)
    thread.start()
    thread.join(60)
    assert not thread.is_alive(), "abandon waits for a write which is over"
    assert not wrong, wrong


def test_a_stop_before_the_run_can_record_its_end_is_said(tmp_path, monkeypatch):
    """The row of the run is there, and what records how it ended is not yet."""
    (tmp_path / "o.csv").write_text("id\n1\n")
    (tmp_path / "a.yaml").write_text(
        "collect:\n  o: o.csv\nserve:\n  shop.t: {from: o, mode: overwrite}\n"
    )

    def stop(*args):
        raise SystemExit(143)

    monkeypatch.setattr(jobs.recovery, "Journal", stop)
    monkeypatch.setattr(turns.Turn, "stopped", lambda self: True)
    with pytest.raises(SystemExit):
        jobs.run(tmp_path, tmp_path / "a.yaml")
    said = jobs.logs(tmp_path, "a", latest=True)[0]
    assert (said["status"], said["stopped"]) == ("failed", True)
