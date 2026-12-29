"""Faults found by reading the joined 0.4.0 base. Each test fails until repaired."""

import os
import subprocess

import pytest

from icebrewer import jobs, memory, turns
from test_turns import RUN, line, root, table  # noqa: F401


def two_loads(root):  # noqa: F811
    path = root / "b.yaml"
    path.write_text(
        "name: b job\ncollect:\n  source: b.csv\n  other: c.csv\n"
        "serve:\n  shop.b:\n    from: source\n    mode: append\n"
        "  shop.c:\n    from: other\n    mode: append\n"
    )
    (root / "b.csv").write_text("id\n1\n")
    (root / "c.csv").write_text("id\n1\n")
    return path


def test_heed_raises_once_the_stop_has_been_signalled(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(turns, "stoppable", True)
    monkeypatch.setattr(turns, "listening", True)
    monkeypatch.setattr(os, "kill", lambda *a: None)
    with turns.Turn(root, "b") as turn:
        turn.start()
        assert turns.act("stop", turn.id) is True
        with pytest.raises(InterruptedError):
            turn.heed()


@pytest.mark.parametrize("steps_at_once", [1, 2])
def test_stop_just_before_a_table_is_replaced(root, tmp_path, monkeypatch, steps_at_once):  # noqa: F811
    path = two_loads(root)
    memory.parallel(root, save=True, value=str(steps_at_once))
    jobs.run(root, path)
    # Stop arrives in the instant before the first table is replaced.
    patched = tmp_path / "patched"
    patched.mkdir()
    (patched / "sitecustomize.py").write_text(
        "from icebrewer import turns\nold = turns.heed\n"
        "def heed():\n"
        "    turn = turns.active.get()\n"
        "    turns.act('stop', turn.id)\n"
        "    return old()\n"
        "turns.heed = heed\n"
    )
    paths = os.pathsep.join(filter(None, (str(patched), os.environ.get("PYTHONPATH"))))
    monkeypatch.setenv("PYTHONPATH", paths)
    done = subprocess.run(
        [*RUN, "--root", str(root), "run", str(path)], capture_output=True, timeout=60
    )
    assert (table(root, "b"), table(root, "c")) == (1, 1), done.returncode
