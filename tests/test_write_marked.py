"""A Stop waits for every commit, because none is made without the mark."""

import threading
from datetime import datetime, timedelta, timezone

import pytest
from pyiceberg.catalog.rest import RestCatalog
from pyiceberg.catalog.sql import SqlCatalog
from sqlalchemy import event
from sqlalchemy.orm import Session

from icebrewer import care, engine, pipeline, storage, turns

JOB = """
run_date: {days_ago: 1}
collect:
  o:
    path: 'data/*.csv'
  kept:
    path: 'kept/*.csv'
    save_raw: raw.kept
serve:
  shop.kept: {from: kept, mode: overwrite}
  shop.made: {from: o, mode: create}
  shop.added: {from: o, mode: append}
  shop.over: {from: o, mode: overwrite}
  shop.keyed: {from: o, mode: upsert, key: id}
  shop.dated: {from: o, mode: replace_date, date_column: day}
  shop.wider: {from: o, mode: append, new_columns: add}
"""
NEW = """
collect:
  o:
    path: 'new/*.csv'
    only_new: true
serve:
  shop.new: {from: o, mode: append}
"""


def graph(text):
    return pipeline.compile_graph(pipeline.parse(text))


@pytest.fixture
def commits():
    """What every commit to a catalog's database finds: how many marks hold it.
    Below the catalog's methods, so that one which is forgotten shows too."""
    depths = []

    def seen(session):
        me = threading.get_ident()
        depths.append(sum(by == me for by, _ in turns._marks.values()))

    event.listen(Session, "before_commit", seen)
    yield depths
    event.remove(Session, "before_commit", seen)


def test_every_commit_is_marked(tmp_path, commits, one_day):
    def put(folder, name, *rows):
        (tmp_path / folder).mkdir(exist_ok=True)
        (tmp_path / folder / name).write_text(
            "".join(",".join(map(str, r)) + "\n" for r in rows)
        )

    def data_commits(work, least=1):
        """``work`` commits tables, each with room for the note of it."""
        commits.clear()
        work()
        assert len(commits) >= least and min(commits, default=1) >= 1, commits
        return list(commits)

    day = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    put("data", "a.csv", ("id", "day"), (1, day), (2, day))
    put("kept", "a.csv", ("id",), (1,))
    first = data_commits(lambda: engine.execute(graph(JOB), tmp_path, "one"), 7)
    # A table and its namespace are made under one mark, a load under two: the
    # mark of the commit inside the one which also holds its note.
    assert sum(d >= 2 for d in first) >= 7, first
    # Every mode again over a table which is there, then a new column.
    again = JOB.replace("  shop.made: {from: o, mode: create}\n", "")
    later = data_commits(lambda: engine.execute(graph(again), tmp_path, "two"), 6)
    assert min(later) >= 2, later
    put("data", "a.csv", ("id", "day", "more"), (3, day, "x"))
    wider = "\n".join(
        line for line in again.split("\n") if "shop." not in line or "wider" in line
    )
    data_commits(lambda: engine.execute(graph(wider), tmp_path, "wider"))
    assert (
        "more"
        in storage.catalog(tmp_path).load_table("shop.wider").schema().column_names
    )
    put("new", "1.csv", ("id",), (1,))
    data_commits(lambda: engine.execute(graph(NEW), tmp_path, "three"))
    # Nothing new: whatever keeps the position, if anything, is marked too.
    data_commits(lambda: engine.execute(graph(NEW), tmp_path, "four"), 0)
    for part in ("compact", "expire"):
        data_commits(
            lambda: care.run(tmp_path, "shop.added", [part], keep_days=0, keep=1)
        )
    cat = storage.catalog(tmp_path)
    kept = storage.published(cat.load_table("shop.over"))
    data_commits(lambda: storage.rollback(cat, "shop.over", kept[0].snapshot_id))
    data_commits(lambda: cat.drop_table("shop.over"))


@pytest.mark.parametrize("kind", [SqlCatalog, RestCatalog])
def test_every_change_of_a_catalog_is_marked(kind):
    for name in (
        "commit_table",
        "create_table",
        "create_table_transaction",
        "create_namespace",
        "drop_namespace",
        "drop_table",
        "purge_table",
        "rename_table",
        "register_table",
        "update_namespace_properties",
    ):
        method = getattr(kind, name)
        assert method.__code__ is storage._marked(len).__code__, name


def test_after_a_stop_nothing_is_committed(tmp_path, commits, monkeypatch):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("shop")
    monkeypatch.setattr(turns, "_closed", True)
    commits.clear()
    with pytest.raises(InterruptedError):
        cat.create_namespace("other")
    assert not commits
    # What was inside the mark before the Stop is finished.
    here = threading.get_ident(), None
    monkeypatch.setitem(turns._marks, "before the stop", here)
    cat.create_namespace("other")
    assert commits
