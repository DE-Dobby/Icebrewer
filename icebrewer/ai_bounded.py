"""The calculation of a draft in a process of its own, within a time and a memory
limit.

A draft is a preview of what an AI wrote. Some of what SQL can do reaches no
memory check and no Cancel, so the work is done where it can be ended at any
moment. Nothing of it is left behind: its temporary files go with it.
"""

import os
import pickle
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil

from . import ai_line, memory, privacy

SECONDS = 60
MOST = 2 << 30  # Bytes a preview may hold, whatever the computer has.
LEAST = 1 << 29
SPARE = 1 << 28  # Over the limit of the process itself, before it is ended.

_START = (
    "import sys; sys.path.insert(0, sys.argv.pop(1)); "
    "from icebrewer.ai_bounded import main; main()"
)


class Late(Exception):
    """The limit which was reached: "time" or "memory"."""


class Broke(Exception):
    """The process ended without an answer."""


def limit(root):
    """Half of what a run may hold, and never much."""
    return max(LEAST, min(MOST, memory.aside(root) // 2))


def run(task, root):
    """``task`` is what ``ai_calc.calculate_here`` takes. Calls ``memory.check``
    as it waits, so that a Stop ends the process. One runs at a time."""
    with ai_line.turn():
        return _run(task, root)


def _run(task, root):
    most = limit(root)
    with tempfile.TemporaryDirectory(prefix="icebrewer-draft-") as folder:
        inlet, outlet = os.pipe()
        process = answer = None
        try:
            try:
                process = subprocess.Popen(
                    # -P: the project's folder must not lend its modules.
                    [sys.executable, "-P", "-c", _START,
                     str(Path(__file__).resolve().parent.parent), str(outlet)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    pass_fds=(outlet,),
                    env=dict(os.environ, TMPDIR=folder),
                    start_new_session=True,
                )
            finally:
                os.close(outlet)
            answer = _Reader(inlet)
            with process.stdin as stdin:
                pickle.dump((task, most, SECONDS, os.getpid()), stdin)
            return _wait(process, answer, most)
        except BrokenPipeError:
            raise Broke from None
        finally:
            if process:
                process.kill()
                process.wait()
            if answer:
                answer.join()
            else:
                os.close(inlet)
            shutil.rmtree(folder, ignore_errors=True)


class _Reader(threading.Thread):
    """Takes the answer while the process is watched: a pipe holds little."""

    def __init__(self, fd):
        super().__init__(daemon=True)
        self.fd, self.value = fd, None
        self.start()

    def run(self):
        with os.fdopen(self.fd, "rb") as pipe:
            try:
                self.value = pickle.load(pipe)
            except Exception:
                self.value = None


def _wait(process, answer, most):
    began = time.monotonic()
    child = psutil.Process(process.pid)
    while True:
        answer.join(0.05)
        if not answer.is_alive():
            break
        ai_line.check()
        if time.monotonic() - began > SECONDS:
            raise Late("time")
        try:
            held = child.memory_info().rss
        except (psutil.Error, OSError):
            held = 0
        if held > most + SPARE:
            raise Late("memory")
    if answer.value is None:
        # The system ends a process which it has no memory left for.
        if process.wait() == -signal.SIGKILL:
            raise Late("memory")
        if process.returncode == -signal.SIGALRM:
            raise Late("time")
        raise Broke
    return answer.value


def main():
    """The process which calculates. Its one argument is where to answer."""
    outlet = int(sys.argv[1])
    task, most, seconds, parent = pickle.load(sys.stdin.buffer)
    # It ends by itself too, should the server be gone or unable to end it.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(int(seconds) + 30)
    threading.Thread(target=_orphaned, args=(parent,), daemon=True).start()
    memory.aside = lambda root: most
    from . import ai_calc

    try:
        name, args = task
        found = getattr(ai_calc, name)(*args)
        said = "done", found, set(privacy._read)
    except memory.LimitExceeded:
        said = "late", "memory", set()
    except ai_calc.Rejected as exc:
        said = "rejected", (str(exc), exc.key, exc.words), set()
    except BaseException as exc:
        said = "failed", privacy.diagnostic(str(exc))[:1000], set()
    with os.fdopen(outlet, "wb") as pipe:
        pickle.dump(said, pipe)
    os._exit(0)


def _orphaned(parent):
    while os.getppid() == parent:
        time.sleep(0.5)
    os._exit(1)
