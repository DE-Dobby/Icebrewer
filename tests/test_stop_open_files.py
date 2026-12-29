"""A long run keeps no file and no thread for each job which has ended, and a
Stop for any of them is still obeyed."""

import gc
import os
import resource
import threading
import time

import psutil
import pytest

from icebrewer import turns


@pytest.fixture
def root(tmp_path, monkeypatch):
    folder = tmp_path / "line"
    folder.mkdir(mode=0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(folder))
    monkeypatch.setattr(turns, "stoppable", True)  # As where a command runs.
    project = tmp_path / "project"
    project.mkdir()
    return project


@pytest.fixture
def few_files():
    """Room for some forty files more than are open now."""
    before = resource.getrlimit(resource.RLIMIT_NOFILE)
    top = max(int(fd) for fd in os.listdir("/dev/fd")) + 40
    resource.setrlimit(resource.RLIMIT_NOFILE, (top, before[1]))
    yield
    resource.setrlimit(resource.RLIMIT_NOFILE, before)


def one_job(root, name="b"):
    with turns.Turn(root, name) as turn:
        turn.start()
    return turn.id


def open_files(process, most=None):
    """The files held. Where there are more than ``most``, look again for a short
    while: the watcher of the run has the line open only for the moment in which
    it reads it, and a file which a job left behind stays."""
    for _ in range(100):
        found = process.num_fds()
        if most is None or found <= most:
            break
        time.sleep(0.01)
    return found


def test_open_files_and_threads_do_not_grow_with_the_jobs_of_a_run(root, few_files):
    gc.collect()  # Close what earlier tests no longer hold, before counting.
    process = psutil.Process()
    counts = []
    with turns.span():
        ids = []
        for _ in range(100):
            ids.append(one_job(root))
            most = counts[4][0] if len(counts) > 4 else None
            counts.append((open_files(process, most), threading.active_count()))
        # Only growth counts: what earlier tests left may be closed meanwhile.
        files, threads = zip(*counts[4:])
        assert max(files) <= files[0] and max(threads) <= threads[0], counts
        with turns.book() as entries:
            assert [e["id"] for e in entries] == ids
    with turns.book() as entries:
        assert not entries
    left = {p.name for p in turns.place().iterdir()} - {"lock", "line.json"}
    assert not [name for name in left if name.endswith((".run", ".turn"))]
    assert open_files(process, counts[4][0]) <= counts[4][0]


@pytest.mark.parametrize("which", [0, 50, -1])
def test_a_stop_for_any_ended_job_ends_the_run(root, few_files, which):
    with turns.span():
        ids = [one_job(root) for _ in range(100)]
        assert turns.act("stop", ids[which]) is True
        with pytest.raises(InterruptedError):
            one_job(root)
    assert turns.act("stop", ids[which]) is None


def test_the_entries_are_kept_after_a_cleaner_took_the_files(root):
    with turns.span():
        first = one_job(root)
        for path in turns.place().iterdir():
            path.unlink()
        for _ in range(100):
            turns.time.sleep(0.1)
            with turns.book() as entries:
                if [e["id"] for e in entries] == [first]:
                    break
        assert turns.act("stop", first) is True
