"""Going back with the tables which were saved together."""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from pyiceberg.exceptions import CommitStateUnknownException

from icebrewer import group_rollback, jobs, storage, table_view, together
from icebrewer.state import Changed
from test_together import rows
from tests.rest_fake import RestFake

REPO = Path(__file__).resolve().parents[1]
TABLES = ("c.blocks", "c.txs")

COLLECT = """
from pathlib import Path
import pyarrow as pa
from icebrewer import Position, ReplaceFrom

def collect(position=None):
    start = 0 if position is None else position + 1
    tip = int(Path("tip").read_text())
    if tip < start:
        return
    yield ReplaceFrom(start)
    heights = pa.array(range(start, tip + 1), pa.int64())
    table = pa.table({"height": heights})
    yield {"blocks": table, "txs": table}
    yield Position(tip, label=f"block {tip}")
"""
JOB = """
collect:
  chain: {python: collect.py, tables: [blocks, txs]}
serve:
  c.blocks: {from: chain.blocks, mode: replace_from, column: height}
  c.txs: {from: chain.txs, mode: replace_from, column: height}
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A project whose job has saved blocks 0-1 and then 2-3."""
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "collect.py").write_text(COLLECT)
    (tmp_path / "chain.yaml").write_text(JOB)
    jobs.apply(tmp_path, tmp_path / "chain.yaml", "chain")
    for tip in (1, 3):
        load(tmp_path, tip)
    return tmp_path


def load(root, tip, ok=True):
    """A run by the command line, the only one which reads the environment's
    word that project Python may run."""
    (root / "tip").write_text(str(tip))
    done = command(root, "run", "chain.yaml")
    assert (done.returncode == 0) is ok, done.stdout + done.stderr
    return done.stdout + done.stderr


def heights(root, name):
    table = storage.catalog(root).load_table(name)
    return sorted(table.scan().to_arrow()["height"].to_pylist())


def snapshots(root, name):
    table = storage.catalog(root).load_table(name)
    return [s.snapshot_id for s in storage.published(table)]


def command(root, *args):
    env = dict(
        os.environ,
        PYTHONPATH=str(REPO),
        ICEBREWER_CATALOG="local",
        ICEBREWER_PYTHON="trust",
    )
    return subprocess.run(
        [sys.executable, "-c", "from icebrewer.cli import main; main()", *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_the_next_run_goes_on_after_the_command_went_back(root):
    done = command(root, "rollback", "c.blocks", str(snapshots(root, "c.blocks")[0]))
    assert done.returncode == 0, done.stderr
    assert "c.blocks, c.txs" in done.stderr
    assert heights(root, "c.blocks") == heights(root, "c.txs") == [0, 1]
    load(root, 5)
    assert heights(root, "c.blocks") == heights(root, "c.txs") == [0, 1, 2, 3, 4, 5]


def test_the_page_says_what_goes_and_goes_back_with_both(root):
    first = snapshots(root, "c.blocks")[0]
    plan = table_view.back_plan(root, "c.blocks", str(first))
    assert [(t["table"], t["rows"], t["then"]) for t in plan["tables"]] == [
        ("c.blocks", 4, 2),
        ("c.txs", 4, 2),
    ]
    assert plan["positions"] == [dict(step="chain", now="block 3", then="block 1")]
    current = {t["table"]: t["current"] for t in plan["tables"]}
    done = table_view.rollback(root, "c.blocks", str(first), current)
    assert done["tables"] == list(TABLES)
    assert heights(root, "c.txs") == [0, 1]
    load(root, 5)
    assert heights(root, "c.txs") == [0, 1, 2, 3, 4, 5]


def test_a_partner_which_was_loaded_meanwhile_is_not_undone(root):
    first = snapshots(root, "c.blocks")[0]
    plan = table_view.back_plan(root, "c.blocks", str(first))
    seen = {t["table"]: t["current"] for t in plan["tables"]}
    load(root, 4)
    with pytest.raises(Changed):
        table_view.rollback(root, "c.blocks", str(first), seen)
    assert heights(root, "c.blocks") == heights(root, "c.txs") == [0, 1, 2, 3, 4]


def test_tables_which_were_already_split_are_matched_again(root):
    cat = storage.catalog(root)
    storage.rollback(cat, "c.blocks", snapshots(root, "c.blocks")[0])
    assert "do not hold the same run" in load(root, 5, ok=False)
    assert table_view.view(root, "c.txs", "en")["apart"]
    group_rollback.rollback(root, cat, "c.txs", snapshots(root, "c.txs")[0])
    assert not table_view.view(root, "c.txs", "en")["apart"]
    load(root, 5)
    assert heights(root, "c.blocks") == [0, 1, 2, 3, 4, 5]


def test_a_second_writer_between_leaves_both_where_they_were(root, monkeypatch):
    cat = storage.catalog(root)
    commit = together.commit

    def meanwhile(found, commits):
        load(root, 4)
        commit(found, commits)

    monkeypatch.setattr(together, "commit", meanwhile)
    with pytest.raises(ValueError, match="Publication conflict"):
        group_rollback.rollback(root, cat, "c.blocks", snapshots(root, "c.blocks")[0])
    assert heights(root, "c.blocks") == heights(root, "c.txs") == [0, 1, 2, 3, 4]


KILL = """
import os, signal, sys
from pathlib import Path
from icebrewer import group_rollback, storage
cat = storage.catalog(Path("."))
write, written = cat._write_metadata, []
def killed(*a):
    write(*a)
    written.append(1)
    if len(written) == int(sys.argv[2]):
        os.kill(os.getpid(), signal.SIGKILL)
cat._write_metadata = killed
group_rollback.rollback(Path("."), cat, "c.blocks", int(sys.argv[1]))
"""


@pytest.mark.parametrize("at", [1, 2])
def test_a_crash_between_the_commits_moves_neither(root, at):
    first = snapshots(root, "c.blocks")[0]
    env = dict(os.environ, PYTHONPATH=str(REPO), ICEBREWER_CATALOG="local")
    done = subprocess.run(
        [sys.executable, "-c", KILL, str(first), str(at)],
        cwd=root,
        env=env,
        timeout=120,
    )
    assert done.returncode == -signal.SIGKILL
    assert heights(root, "c.blocks") == heights(root, "c.txs") == [0, 1, 2, 3]
    load(root, 5)
    assert heights(root, "c.txs") == [0, 1, 2, 3, 4, 5]


def test_a_catalog_which_saves_one_of_two_is_taken_back(root, monkeypatch):
    cat = storage.catalog(root)

    def half(found, commits):
        commits[0]()
        raise CommitStateUnknownException("lost")

    monkeypatch.setattr(together, "commit", half)
    with pytest.raises(ValueError, match="Nothing was rolled back|lost"):
        group_rollback.rollback(root, cat, "c.blocks", snapshots(root, "c.blocks")[0])
    assert heights(root, "c.blocks") == heights(root, "c.txs") == [0, 1, 2, 3]


def test_a_partner_without_that_load_is_said_and_nothing_moves(root):
    cat = storage.catalog(root)
    txs = cat.load_table("c.txs")
    old = txs.history()[0].snapshot_id
    txs.maintenance.expire_snapshots().by_id(old).commit()
    first = snapshots(root, "c.blocks")[0]
    assert group_rollback.plan(root, cat, "c.blocks", first)["missing"] == ["c.txs"]
    with pytest.raises(ValueError, match="c.txs no longer holds"):
        group_rollback.rollback(root, cat, "c.blocks", first)
    assert heights(root, "c.blocks") == [0, 1, 2, 3]


def test_on_a_rest_catalog_in_one_request(tmp_path):
    fake = RestFake(tmp_path / "server")
    try:
        cat = storage.RestCatalog("fake", uri=fake.url, warehouse="w")
        for run, data in enumerate((rows(range(2)), rows(range(2, 4), "b")), 1):
            deferred = []
            for name in TABLES:
                step = dict(
                    table=name,
                    mode="replace_from",
                    column="height",
                    _together=True,
                    _collect=dict(
                        properties={
                            "icebrewer.collect.position": str(run),
                            "icebrewer.collect.batch": f"b{run}",
                            "icebrewer.collect.tables": json.dumps(TABLES),
                        },
                        replace_from=(run - 1) * 2,
                        moved=True,
                        from_start=False,
                    ),
                )
                storage.load(
                    cat, step, data, f"r{run}", {}, lambda *_: None,
                    defer=deferred.append,
                )
            together.commit(cat, deferred)
        table = cat.load_table("c.txs")
        first = storage.published(table)[0].snapshot_id
        group_rollback.rollback(tmp_path, cat, "c.txs", first)
        for name in TABLES:
            found = cat.load_table(name).scan().to_arrow()["height"].to_pylist()
            assert sorted(found) == [0, 1]
    finally:
        fake.close()


def test_a_table_without_partners_goes_back_as_before(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "one.yaml").write_text(
        "collect: {a: a.csv}\nserve:\n  c.one: {from: a, mode: append}\n"
    )
    jobs.apply(tmp_path, tmp_path / "one.yaml", "one")
    jobs.run(tmp_path, "one")
    jobs.run(tmp_path, "one")
    first = snapshots(tmp_path, "c.one")[0]
    assert [t["table"] for t in table_view.back_plan(tmp_path, "c.one", first)["tables"]] == [
        "c.one"
    ]
    done = table_view.rollback(tmp_path, "c.one", str(first), None)
    assert done["tables"] == ["c.one"]
    table = storage.catalog(tmp_path).load_table("c.one")
    assert table.scan().to_arrow().num_rows == 1
