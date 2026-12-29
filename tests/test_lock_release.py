"""A lock which was given back is free, also while a process which another
thread started just then has not yet become its program. Until then it has a
copy of every open file, and closing ours does not give the lock back."""

import fcntl
import os

import pytest

from icebrewer import (
    care_lock,
    chains,
    connections,
    day_range,
    drafts,
    entry,
    job_history,
    jobs,
    memory,
    python_consent,
    start,
    storage,
    turns,
)
from test_job_versions import failed

LOCK = fcntl.flock


@pytest.fixture
def forked(monkeypatch):
    """``forked(path)``: from now on a process is forked right after the lock of
    ``path`` is taken, and stays as it is until the test is over."""
    held = []

    def watch(path):
        def flock(file, how):
            LOCK(file, how)
            if held or how & fcntl.LOCK_UN:
                return
            fd = file if isinstance(file, int) else file.fileno()
            if not os.path.exists(path) or not os.path.samestat(os.fstat(fd), os.stat(path)):
                return
            wait, release = os.pipe()
            child = os.fork()
            if not child:
                os.close(release)
                os.read(wait, 1)
                os._exit(0)
            os.close(wait)
            held.append((child, release))

        monkeypatch.setattr(fcntl, "flock", flock)
        return held

    yield watch
    for child, release in held:
        os.close(release)
        os.waitpid(child, 0)


def free(path):
    """Whether another holder gets the lock at once."""
    fd = os.open(path, os.O_RDONLY)
    try:
        LOCK(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        LOCK(fd, fcntl.LOCK_UN)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


def state(*parts):
    return lambda root: root.joinpath(".icebrewer", *parts)


def made(path):
    """A lock file which a probe finds."""

    def at(root):
        found = state(*path)(root)
        found.parent.mkdir(parents=True, exist_ok=True)
        found.touch()
        return found

    return at


def held(context):
    def act(root, monkeypatch):
        with context(root):
            pass

    return act


def done(call):
    return lambda root, monkeypatch: call(root)


# The file which is locked, and what takes its lock and gives it back.
LOCKS = {
    "a job": (state("locks", "q.lock"), held(lambda r: jobs.lock(r, "q"))),
    "a look at a job": (made(("locks", "q.lock")), done(lambda r: jobs.locked(r, "q"))),
    "a look before the program": (
        made(("locks", "q.lock")),
        done(lambda r: entry.lock_probe(r, "q")()),
    ),
    "a look at the night": (made(("locks", ".all.lock")), done(chains.running)),
    "several days": (state("locks", "q.range"), held(lambda r: day_range.lock(r, "q"))),
    "a load into a table": (
        state("locks", "tables", "a.b.lock"),
        held(lambda r: care_lock.writing(r, ["a.b"])),
    ),
    "a look at a table": (
        state("locks", "tables", "a.b.lock"),
        done(lambda r: care_lock.taken(r, "a.b")),
    ),
    "table care": (
        state("locks", "tables", "a.b.lock"),
        held(lambda r: care_lock.tidying(r, "a.b")),
    ),
    "connections": (
        state("connections.lock"),
        done(lambda r: connections.handle(r, dict(action="noai", name="x"))),
    ),
    "drafts": (state("drafts"), held(drafts.locked)),
    "history settings": (
        state("history", "settings.lock"),
        done(lambda r: job_history.update(r, lambda data: None)),
    ),
    "history records": (state("history", "lock"), held(job_history.locked)),
    "memory": (
        state("memory.lock"),
        done(lambda r: memory.settings(r, save=True, value="auto")),
    ),
    "parallel steps": (
        state("parallel.lock"),
        done(lambda r: memory.parallel(r, save=True, value="2")),
    ),
    "the Python switch": (
        lambda root: python_consent._file().with_suffix(".lock"),
        held(python_consent._changing),
    ),
    "kept data of a failed run": (state("resume"), lambda r, patch: failed(r, patch)),
    "the example": (lambda root: root, held(start.one_at_a_time)),
    "the catalog": (lambda root: root, held(storage.catalog_lock)),
    "the line of jobs": (
        lambda root: turns.place() / "lock",
        held(lambda r: turns.book()),
    ),
}


@pytest.mark.parametrize("at, act", LOCKS.values(), ids=LOCKS)
def test_it_is_free_once_it_is_given_back(at, act, tmp_path, monkeypatch, forked):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    root = tmp_path / "project"
    root.mkdir()
    path = at(root)
    children = forked(path)
    act(root, monkeypatch)
    assert children, "the lock was not taken"
    assert free(path)
