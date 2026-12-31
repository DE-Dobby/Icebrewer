"""One calculation of a draft or preview at a time on this computer.

Each runs in a process of its own with a limit of memory, so one at a time is
also the limit of their sum. The others wait in line. A preview which its tab
has asked for again is stopped: only the last one is looked at.
"""

import contextvars
import fcntl
import os
import threading
import time
from contextlib import contextmanager

from . import memory, turns

HEADER = "X-Icebrewer-Tab"
_latest = {}  # tab -> the number of its newest preview
_lock = threading.Lock()
_mine = contextvars.ContextVar("ai_line", default=None)


@contextmanager
def preview_of(tab):
    """The work in here is stopped once ``tab`` asks for another preview."""
    if not tab:
        yield
        return
    tab = str(tab)[:80]
    with _lock:
        number = _latest.pop(tab, 0) + 1
        _latest[tab] = number
        while len(_latest) > 100:
            _latest.pop(next(iter(_latest)))
    token = _mine.set((tab, number))
    try:
        yield
    finally:
        _mine.reset(token)


def check():
    """Raises ``memory.Stopped`` where a Stop or a newer preview ends the work."""
    memory.check()
    ended()


def ended():
    """The same, for ``memory.until``, which is itself asked at each check."""
    if mine := _mine.get():
        tab, number = mine
        if _latest.get(tab, number) != number:
            raise memory.Stopped


@contextmanager
def turn():
    fd = os.open(turns.place() / "ai-calculation.lock", os.O_RDWR | os.O_CREAT, 0o666)
    try:
        while True:
            check()
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)  # The lock goes with it.
