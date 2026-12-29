"""Who may touch a table's files: any number of loads, or table care alone.

A run holds the lock of each table it writes, shared, from before it reads the
table until it has published. Table care holds it alone and never waits: it
refuses while a load holds it. A load waits for care to end. This reaches runs
of a job file which was never applied too, which have no job lock to name.
"""

import fcntl
import os
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar

from .state import state_path

# What care writes into a lock. A load writes the name of its job.
CARE = "\x01"

_job = ContextVar("care_job", default=None)


@contextmanager
def named(job):
    """Name the job of the loads inside, for care to say who it waits for."""
    token = _job.set(job)
    try:
        yield
    finally:
        _job.reset(token)


class Busy(Exception):
    """``job`` is the job which loads, ``None`` where it has no name.
    ``care`` says that it is table care which holds the table."""

    def __init__(self, table, holder):
        self.care = holder == CARE
        self.job = None if self.care else holder or None
        super().__init__(table)


def _open(root, table):
    folder = state_path(root, "locks", "tables")
    folder.mkdir(parents=True, exist_ok=True)
    # A dot divides the two parts, and neither part can hold a slash. The
    # names which differ only in case share a lock, which only locks more.
    path = state_path(root, "locks", "tables", table.lower() + ".lock")
    return os.open(path, os.O_RDWR | os.O_CREAT, 0o666)


def _write(handle, holder):
    data = holder.encode()
    os.pwrite(handle, data, 0)
    os.ftruncate(handle, len(data))


@contextmanager
def writing(root, tables, *, wait=True):
    """Hold the tables which a load writes. Waits for table care to end,
    unless ``wait`` is false, where ``Busy`` is raised at once."""
    from .jobs import check_stop

    held = []
    try:
        # One order for every run, so that no two wait for each other.
        for table in sorted({t.lower() for t in tables}):
            handle = _open(root, table)
            held.append(handle)
            said = False
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if not wait:
                        from .care_guard import Refused

                        raise Refused("careTaken") from None
                    if not said:
                        said = True
                        from .i18n import language, strings

                        words = strings(language(None))["careWaiting"]
                        print(words.format(table=table), file=sys.stderr, flush=True)
                    check_stop()
                    time.sleep(0.2)
            _write(handle, _job.get() or "")
        yield
    finally:
        for handle in held:
            fcntl.flock(handle, fcntl.LOCK_UN)
            os.close(handle)


def taken(root, table):
    """Whether care holds a table now. Takes it shared, so that no load and no
    other look is disturbed."""
    handle = _open(root, table)
    try:
        fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except BlockingIOError:
        return True
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        os.close(handle)


@contextmanager
def tidying(root, table):
    """Hold a table for care alone, or raise ``Busy`` without waiting."""
    handle = _open(root, table)
    try:
        for attempt in range(10):
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                holder = os.pread(handle, 4096, 0).decode(errors="replace")
                # A load which has just taken the lock writes its name next.
                if attempt < 9 and not holder:
                    time.sleep(0.02)
                    continue
                raise Busy(table, holder) from None
        _write(handle, CARE)
        try:
            yield
        finally:
            _write(handle, "")
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        os.close(handle)
