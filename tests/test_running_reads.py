"""A job opens and reads right while its collect step is still reading, between
two rounds, during the save, and after the run was killed."""

import datetime as dt
import json
import os
import signal
import subprocess
import textwrap
import time

import pytest

from icebrewer import day_history, jobs, overview, schedule
from tests.test_collect_runs import command, icebrewer

# The run waits where a file of this name stands, and says that it got there.
CODE = """
import pathlib
import time

import pyarrow as pa
from icebrewer import Position


def wait(name):
    hold = pathlib.Path({gates!r})
    if (hold / name).exists():
        (hold / (name + ".reached")).touch()
    while (hold / name).exists():
        time.sleep(0.02)


def collect(position=None):
    number = (position or 0) + 1
    wait(f"read{{number}}")
    yield pa.table({{"id": [number]}})
    yield Position(number, more=number < 2)
"""

SAVING = """
import pathlib, time
from icebrewer import memory
real = memory.publish

def publish(target, commit):
    hold = pathlib.Path({gates!r})
    if (hold / "save").exists():
        (hold / "save.reached").touch()
    while (hold / "save").exists():
        time.sleep(0.02)
    return real(target, commit)

memory.publish = publish
from icebrewer.entry import main
main()
"""


@pytest.fixture
def held(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    root, gates = tmp_path / "project", tmp_path / "gates"
    (root / "code").mkdir(parents=True)
    gates.mkdir()
    (root / "code" / "slow.py").write_text(CODE.format(gates=str(gates)))
    (root / "slow.yaml").write_text(
        textwrap.dedent("""
            collect:
              items: {python: code/slow.py}
            serve:
              s.items: {from: items, mode: append}
        """)
    )
    jobs.apply(root, root / "slow.yaml")
    for name in ("read1", "save", "read2"):
        (gates / name).touch()
    args = command(root, "run", "slow", "--run-id", "one")
    args[2] = SAVING.format(gates=str(gates))
    process = subprocess.Popen(
        args,
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    yield root, gates, process
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGKILL)
    process.communicate()


def reached(gates, name, process):
    until = time.monotonic() + 120
    while not (gates / f"{name}.reached").exists():
        assert process.poll() is None, process.communicate()
        assert time.monotonic() < until, name
        time.sleep(0.02)


def text(root, *args):
    done = subprocess.run(
        command(root, *args), cwd=root, capture_output=True, text=True, timeout=240
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "fromisoformat" not in done.stdout + done.stderr
    return done.stdout


def readers(root):
    """Everything which tells of a run. Each must answer at any moment."""
    now = dt.datetime.now(dt.timezone.utc)
    edges = [(now + dt.timedelta(days=i - 6, hours=-1)).isoformat() for i in range(8)]
    listed = jobs.logs(root, "slow")
    found = dict(
        one=jobs.logs(root, "slow", "one"),
        latest=jobs.logs(root, "slow", latest=True)[0],
        kept=day_history.run(root, "slow", "one"),
    )
    assert [r["run_id"] for r in listed] == ["one"]
    assert [r["run_id"] for r in day_history.week(root, edges, 6)["runs"]] == ["one"]
    assert [j["last"]["run_id"] for j in overview.listing(root)] == ["one"]
    schedule.status(root)
    for args in (("logs", "slow"), ("logs", "slow", "one"), ("list",)):
        text(root, *args)
        json.loads(text(root, *args, "--json"))
    return found


def running(root, steps=True):
    """The run as it goes on: each step which runs says since when."""
    found = readers(root)
    for name, run in found.items():
        assert run["status"] == "running", name
    going = [s for s in found["one"]["steps"].values() if s["status"] == "running"]
    assert bool(going) is steps
    for step in going:
        assert step["started"] and step["duration"] >= 0, step
    return found["one"]


def test_read_while_it_collects_saves_and_after_a_kill(held):
    root, gates, process = held
    reached(gates, "read1", process)
    first = running(root)
    began = {k: s["started"] for k, s in first["steps"].items() if s["started"]}
    time.sleep(0.3)
    assert running(root)["duration"] > first["duration"]

    # History written before this has running steps without a start.
    with jobs.database(root) as db:
        kept = db.execute("SELECT steps FROM runs").fetchone()[0]
        bare = {
            k: {f: v for f, v in s.items() if f not in ("started", "duration", "rows")}
            for k, s in json.loads(kept).items()
        }
        db.execute("UPDATE runs SET steps=?", (json.dumps(bare),))
    readers(root)
    with jobs.database(root) as db:
        db.execute("UPDATE runs SET steps=?", (kept,))

    (gates / "read1").unlink()
    reached(gates, "save", process)
    saving = running(root)
    # The collect step keeps the start which it was given, and its time.
    assert saving["steps"]["items"]["started"] == began["items"]
    assert saving["steps"]["items"]["duration"] >= 0.3

    (gates / "save").unlink()
    reached(gates, "read2", process)
    # A further round reports no step of its own while it runs.
    between = running(root, steps=False)
    (open_,) = [
        r
        for r in between["steps"]["items"]["rounds"]
        if r["state"] == "running"
    ]
    assert open_["round"] == 2 and open_["started"] and "finished" not in open_

    os.killpg(process.pid, signal.SIGKILL)
    process.communicate()
    for name, run in readers(root).items():
        assert run["status"] in ("partial", "failed", "interrupted"), name
    (gates / "read2").unlink()
    again = icebrewer(root, "run", "slow")
    assert again["status"] == "success"
    step = again["steps"]["items"]
    assert step["started"] <= step["finished"] and step["duration"] >= 0
