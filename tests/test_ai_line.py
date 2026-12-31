"""One calculation of a draft or preview at a time, and the last preview of a tab."""

import threading
import time

import pytest

from icebrewer import ai_bounded, ai_line, memory


def test_one_calculation_at_a_time(tmp_path, monkeypatch):
    running, most = [], []

    def work(task, root):
        running.append(task)
        most.append(len(running))
        time.sleep(0.1)
        running.pop()

    monkeypatch.setattr(ai_bounded, "_run", work)
    threads = [threading.Thread(target=ai_bounded.run, args=(i, tmp_path)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert len(most) == 4 and max(most) == 1


def waits(tab, found, started):
    with ai_line.preview_of(tab):
        started.set()
        try:
            with ai_line.turn():
                found.append((tab, "ran"))
        except memory.Stopped:
            found.append((tab, "stopped"))


def test_a_newer_preview_of_a_tab_stops_the_older():
    found, threads = [], []
    with ai_line.turn():  # Another calculation holds the line.
        for tab in ("one", "two", "one"):
            started = threading.Event()
            threads.append(threading.Thread(target=waits, args=(tab, found, started)))
            threads[-1].start()
            assert started.wait(5)
        threads[0].join(5)
        assert found == [("one", "stopped")]
    for thread in threads[1:]:
        thread.join(5)
    assert sorted(found[1:]) == [("one", "ran"), ("two", "ran")]


def test_a_stop_ends_the_wait():
    def stop():
        raise memory.Stopped

    with ai_line.turn(), pytest.raises(memory.Stopped), memory.until(stop):
        with ai_line.turn():
            pass
