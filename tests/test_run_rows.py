"""The rows of this run, asked for on a source which reads only changed rows."""

import pyarrow as pa
import pytest

from icebrewer import database, flow, pipeline

from incremental_source import MINUTE, NOON, Source, doc, mark, run, table, write

FILTERED = "transform:\n  kept: {from: orders, filter: id > 0}\n"


@pytest.fixture(autouse=True)
def fresh():
    flow._tabs.clear()


def source_of(monkeypatch, root, count):
    source = Source(monkeypatch, root, id=pa.int64(), updated_at=pa.timestamp("us"), v=pa.string())
    for i in range(1, count + 1):
        source.put(i, updated_at=NOON + i * 60 * MINUTE, v=f"v{i}")
    return source


def ask(root, text, seq=1):
    steps = pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]
    return flow.request(
        root, root, dict(tab="t-rows", seq=seq, read="head", only="orders", steps=steps)
    )


@pytest.mark.parametrize("transform", ["", FILTERED])
def test_the_rows_are_those_a_run_would_read(tmp_path, monkeypatch, transform):
    source = source_of(monkeypatch, tmp_path, 4)
    text = doc(transform=transform)
    found = ask(tmp_path, text)["changed"]
    assert found["since"] is None and found["total"] == 4 and not found["more"]
    assert found["column"] == "updated_at"
    assert [c["name"] for c in found["columns"]] == ["id", "updated_at", "v"]
    assert [r[0] for r in found["rows"]] == ["1", "2", "3", "4"]

    path = write(tmp_path, text)
    run(tmp_path, path)
    before = mark(tmp_path), table(tmp_path).current_snapshot().snapshot_id
    source.put(5, updated_at=NOON + 300 * MINUTE, v="new")
    source.put(2, updated_at=NOON + 301 * MINUTE, v="changed")
    source.reads.clear()
    found = ask(tmp_path, text, 2)["changed"]
    # The last row of the run before is read again, as far back as the overlap.
    assert [r[0] for r in found["rows"]] == ["2", "4", "5"]
    assert found["since"] == before[0]
    assert source.reads == [[2, 4, 5]]
    # Nothing was loaded and the mark stays where it was.
    assert (mark(tmp_path), table(tmp_path).current_snapshot().snapshot_id) == before


def test_only_the_first_rows_are_read(tmp_path, monkeypatch):
    source = source_of(monkeypatch, tmp_path, 9)
    monkeypatch.setattr(flow, "ROWS", 5)
    monkeypatch.setattr(flow, "SHOWN", 3)
    found = ask(tmp_path, doc())["changed"]
    assert found["total"] == 5 and found["more"] and len(found["rows"]) == 3
    assert len(source.reads) == 1


def test_it_is_refused_as_a_run_is(tmp_path, monkeypatch):
    source = source_of(monkeypatch, tmp_path, 3)
    run(tmp_path, write(tmp_path, doc()))
    source.reads.clear()
    with pytest.raises(ValueError, match="has changed since the last read"):
        ask(tmp_path, doc(column="id"))
    assert source.reads == []


def test_an_older_press_and_a_broken_source(tmp_path, monkeypatch):
    source_of(monkeypatch, tmp_path, 3)
    assert ask(tmp_path, doc(), 5)["changed"]["total"] == 3
    assert ask(tmp_path, doc(), 4) == dict(seq=4, superseded=True)

    def down(*args, **kwargs):
        raise database.SourceError("The database does not answer")

    monkeypatch.setattr(database, "read", down)
    with pytest.raises(ValueError, match="does not answer"):
        ask(tmp_path, doc(), 6)
    with pytest.raises(ValueError, match="does not answer"):  # The turn is free again.
        ask(tmp_path, doc(), 7)
