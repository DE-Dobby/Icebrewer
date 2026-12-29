"""A process which was stopped waits for a write of any length, and says so."""

import itertools
import threading

from icebrewer import cli, i18n, turns


def test_a_write_which_takes_long_is_waited_for(monkeypatch, capsys):
    began, over = threading.Event(), threading.Event()
    left = []

    def write():
        with turns.writing():
            began.set()
            over.wait(30)

    writer = threading.Thread(target=write)
    writer.start()
    assert began.wait(30)
    # Each look at the clock finds that a minute more has passed.
    clock = itertools.count(0, 60)
    monkeypatch.setattr(cli.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(cli, "end_now", lambda status: left.append(turns.writes()))
    threading.Timer(0.5, over.set).start()
    cli.end_stopped(SystemExit(143), None)
    writer.join(30)
    assert left == [0], "the process ended inside the write"
    assert i18n.strings("en")["stopWaitsWrite"] in capsys.readouterr().err
