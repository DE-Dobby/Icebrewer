"""A run which somebody stopped is said as stopped, not as failed."""

import os
import signal
import subprocess
import sys
import time

import pytest

from icebrewer import budget, chains, jobs, overview, turns

# The second table waits before it is written, until Stop is pressed.
HELD = """
import sys, time
from pathlib import Path
from icebrewer import cli, storage, turns
turns.spare = lambda: 64 << 30
load = storage.load

def held(cat, step, *args, **kwargs):
    if step["table"] == "shop.b":
        Path("going").touch()
        while True:
            time.sleep(0.05)
    return load(cat, step, *args, **kwargs)

storage.load = held
sys.argv = ["icebrewer", "--root", sys.argv[1], *sys.argv[2:]]
cli.main()
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    line = tmp_path / "line"
    line.mkdir(mode=0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(line))
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    for name in ("first", "second"):
        (tmp_path / f"{name}.csv").write_text("id\n1\n2\n")
    (tmp_path / "both.yaml").write_text(
        "collect:\n  first: first.csv\n  second: second.csv\n"
        "transform:\n  a: {from: first, filter: id > 0}\n"
        "  b: {from: second, filter: id > 0}\n"
        "serve:\n  shop.a: {from: a, mode: append}\n"
        "  shop.b: {from: b, mode: append}\n"
    )
    jobs.apply(tmp_path, tmp_path / "both.yaml")
    budget.choose("custom", 4 << 30, 2)
    return tmp_path


@pytest.mark.skipif(os.name != "posix", reason="stops by a signal")
def test_a_stopped_run_says_which_tables_were_loaded(root, capfd):
    child = subprocess.Popen(
        [sys.executable, "-c", HELD, str(root), "run", "both"], cwd=root
    )
    try:
        for _ in range(1200):
            if (root / "going").exists():
                break
            time.sleep(0.05)
        (running,) = turns.look()["running"]
        assert turns.act("stop", running["id"])
        assert child.wait(40) == 128 + signal.SIGTERM
    finally:
        child.kill()
        child.wait()
    (run,) = jobs.logs(root, "both")
    assert run["stopped"] and run["stopped_loaded"] == ["shop.a"]
    with jobs.database(root) as db:
        last = overview.summaries(db, root, {"both": ["shop.a", "shop.b"]})
    assert last["both"]["last"]["stopped_loaded"] == ["shop.a"]
    night = chains.view(root, run["run_id"])
    assert night is None or night["jobs"][0].get("stopped")
    done = subprocess.run(
        [sys.executable, "-c", "from icebrewer.cli import main; main()",
         "--root", str(root), "logs", "both"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert "Stopped" in done.stdout and "Loaded before that: shop.a." in done.stdout
    assert "Failed" not in done.stdout and "Partially" not in done.stdout
