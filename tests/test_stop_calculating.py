"""A Stop is felt during every calculation and read, before, between and after
the writes of tables. Only a write under way is finished."""

import os
import signal
import subprocess
import sys
import time
from uuid import uuid4

import pytest

from icebrewer import budget, jobs, memory, storage, turns
from test_stop_runs import line, load, serve  # noqa: F401

# A second table whose calculation in DataFusion would take hours.
JOB = """collect:
  o: o.csv
transform:
  f1: {from: o, filter: id >= 0}
  f2: {from: f1, filter: id >= 0}
  slow:
    from: f2
    sql: >-
      SELECT CAST(sum(a.id % 7 + b.id % 11 + c.id % 13) AS BIGINT) AS n
      FROM f2 a CROSS JOIN f2 b CROSS JOIN f2 c
serve:
  shop.a: {from: o, mode: overwrite}
  shop.b: {from: slow, mode: overwrite}
"""
AT_ONCE = 6  # Seconds, on a busy computer too.


def job(root, side_by_side):
    # A step beside another needs a gigabyte of its own.
    budget.choose("custom", min(8 << 30, memory.total_memory()), 1)  # A Mac of CI has 7.
    (root / "daily.yaml").write_text(JOB)
    # Registering calculates the job, so it is done with a source of one row.
    (root / "o.csv").write_text("id\n1\n")
    jobs.apply(root, root / "daily.yaml")
    (root / "o.csv").write_text("id\n" + "".join(f"{i}\n" for i in range(20000)))
    memory.parallel(root, save=True, value=str(side_by_side))


def count(root, name):
    try:
        return storage.catalog(root).load_table(f"shop.{name}").scan().count()
    except Exception as exc:
        if type(exc).__name__ not in ("NoSuchTableError", "NoSuchNamespaceError"):
            raise
        return 0


def until(ready, seconds=60):
    end = time.monotonic() + seconds
    while not (found := ready()):
        assert time.monotonic() < end, "Waited in vain"
        time.sleep(0.05)
    return found


@pytest.fixture
def command(tmp_path):
    started = []

    def start(patch=""):
        env = dict(os.environ)
        if patch:
            folder = tmp_path / "patched"
            folder.mkdir()
            (folder / "sitecustomize.py").write_text("import time\n" + patch)
            env["PYTHONPATH"] = os.pathsep.join(
                filter(None, (str(folder), env.get("PYTHONPATH")))
            )
        process = subprocess.Popen(
            [sys.executable, "-c", "from icebrewer.cli import main; main()",
             "--root", str(tmp_path), "run", "daily"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        started.append(process)
        return process

    yield start
    for process in started:
        process.kill()
        process.wait()


def stop(process):
    """Press Stop, and say how long the process went on."""
    (entry,) = turns.look()["running"]
    began = time.monotonic()
    assert turns.act("stop", entry["id"]) is True
    assert process.wait(30) == 128 + signal.SIGTERM
    return time.monotonic() - began


def recorded(root):
    found = jobs.logs(root, "daily", latest=True)[0]
    return found["status"], found["tables_loaded"], found["tables_total"]


@pytest.mark.parametrize("side_by_side", [1, 2])
def test_a_stop_during_the_second_calculation_acts_at_once(
    tmp_path, command, load, side_by_side  # noqa: F811
):
    job(tmp_path, side_by_side)
    process = command()
    until(lambda: count(tmp_path, "a") == 20000)
    time.sleep(1)
    assert stop(process) < AT_ONCE
    assert (count(tmp_path, "a"), count(tmp_path, "b")) == (20000, 0)
    assert recorded(tmp_path) == ("partial", 1, 2)
    assert jobs.logs(tmp_path, "daily", latest=True)[0]["stopped"]


# Around the write of the first table: while the second one calculates beside it.
BEFORE_IT = (
    "from icebrewer import memory\nold = memory.publish\n"
    "def publish(*args):\n"
    "    open('at_the_edge', 'w').close()\n"
    "    time.sleep(3)\n"
    "    return old(*args)\n"
    "memory.publish = publish\n"
)
INSIDE_IT = (
    "from icebrewer import turns\nold = turns.wrote\n"
    "def wrote():\n"
    "    old()\n"
    "    open('at_the_edge', 'w').close()\n"
    "    time.sleep(3)\n"
    "turns.wrote = wrote\n"
)


@pytest.mark.parametrize("patch,written", [(BEFORE_IT, 0), (INSIDE_IT, 1)])
@pytest.mark.parametrize("side_by_side", [1, 2])
def test_a_stop_at_the_edge_of_a_write(
    tmp_path, command, load, monkeypatch, patch, written, side_by_side  # noqa: F811
):
    job(tmp_path, side_by_side)
    monkeypatch.chdir(tmp_path)
    process = command(patch)
    until(lambda: (tmp_path / "at_the_edge").exists())
    assert stop(process) < AT_ONCE + 3  # The write, or the wait before it.
    assert count(tmp_path, "a") == 20000 * written and count(tmp_path, "b") == 0
    status, loaded, total = recorded(tmp_path)
    assert (loaded, total) == (written, 2)
    assert status == ("partial" if written else "failed"), status
    assert jobs.logs(tmp_path, "daily", latest=True)[0]["stopped"]


@pytest.mark.parametrize("threads", [1, 2, 3])
def test_a_stop_is_felt_on_few_processors(
    tmp_path, command, monkeypatch, threads  # noqa: F811
):
    # DataFusion runs its work on one thread for each processor. With few of
    # them busy it did not hand control back, and the signal of a Stop waited.
    monkeypatch.setenv("TOKIO_WORKER_THREADS", str(threads))
    job(tmp_path, 1)
    monkeypatch.chdir(tmp_path)
    process = command(INSIDE_IT)
    until(lambda: (tmp_path / "at_the_edge").exists())
    (entry,) = turns.look()["running"]
    assert stop(process) < AT_ONCE + 3
    assert turns.act("stop", entry["id"]) is None  # A second press finds nothing.
    assert turns.look()["running"] == turns.look()["waiting"] == []
    assert (count(tmp_path, "a"), count(tmp_path, "b")) == (20000, 0)
    assert recorded(tmp_path) == ("partial", 1, 2)


@pytest.mark.parametrize("threads", [1, 3])
def test_the_stop_of_a_page_is_felt_on_few_processors(
    tmp_path, serve, monkeypatch, threads  # noqa: F811
):
    monkeypatch.setenv("TOKIO_WORKER_THREADS", str(threads))
    test_the_stop_of_a_page_ends_a_calculation_beside_others(tmp_path, serve, None)


def test_the_stop_of_a_page_ends_a_calculation_beside_others(
    tmp_path, serve, load  # noqa: F811
):
    job(tmp_path, 2)
    server = serve("    pass\n")
    revision = jobs.applied(jobs.lookup(tmp_path, "daily"))
    server.post(
        "start", job="daily", revision=revision, run_id=uuid4().hex, detach=True
    )
    until(lambda: count(tmp_path, "a") == 20000)
    time.sleep(1)
    entry = server.entry()
    began = time.monotonic()
    assert "error" not in server.post("line", op="stop", id=entry["id"])
    server.until(server.over)
    assert time.monotonic() - began < AT_ONCE
    until(lambda: recorded(tmp_path) == ("partial", 1, 2), 10)
    assert jobs.logs(tmp_path, "daily", latest=True)[0]["stopped"]
