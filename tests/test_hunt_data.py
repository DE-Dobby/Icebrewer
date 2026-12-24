"""Faults found by reading the code through which every value goes."""

import os
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import engine, files, integrity, pipeline, storage, vectors


def job(root, path, **target):
    steps = {
        "a": dict(type="file", path=path),
        "t": dict(type="load", inputs=["a"], table="d.t", mode="overwrite", **target),
    }
    return engine.execute({"steps": steps}, root)


def loaded(root):
    return storage.catalog(root).load_table("d.t").scan().to_arrow()


def test_view_columns_of_a_file_are_loaded_and_checked(tmp_path):
    pq.write_table(
        pa.table(
            {
                "s": pa.array(["a", "a"], pa.string_view()),
                "b": pa.array([b"b", b"b"], pa.binary_view()),
                "l": pa.array([["a"], None], pa.large_list(pa.string_view())),
            }
        ),
        tmp_path / "x.parquet",
    )
    job(tmp_path, "x.parquet")
    assert loaded(tmp_path).to_pylist() == [
        {"s": "a", "b": b"b", "l": ["a"]},
        {"s": "a", "b": b"b", "l": None},
    ]
    for column in ("s", "b"):
        steps = {
            "a": dict(type="file", path="x.parquet"),
            "c": dict(type="check", inputs=["a"], unique=column),
            "t": dict(type="load", inputs=["c"], table="d.u", mode="overwrite"),
        }
        with pytest.raises(ValueError, match=f"Duplicate key: {column}"):
            engine.execute({"steps": steps}, tmp_path)


def test_csv_value_longer_than_a_read_block(tmp_path):
    long = "x" * 3_000_000 + "\nsecond line"
    (tmp_path / "x.csv").write_text(f'id,v\n1,"{long}"\n2,y\n')
    job(tmp_path, "x.csv")
    assert loaded(tmp_path).sort_by("id")["v"].to_pylist() == [long, "y"]


def test_ragged_csv_line_after_a_long_value(tmp_path):
    (tmp_path / "x.csv").write_text("id,v\n1," + "x" * 200_000 + "\n2,y,z\n")
    with pytest.raises(ValueError, match="CSV line 3 has 3 fields instead of 2"):
        job(tmp_path, "x.csv")


def test_named_pipe_is_refused(tmp_path):
    os.mkfifo(tmp_path / "x.csv")
    # A writer, so that the old code reads and does not wait for one forever.
    writer = os.open(tmp_path / "x.csv", os.O_RDWR)
    try:
        with pytest.raises(ValueError, match="x.csv is not a regular file"):
            files.matches(tmp_path / "x.csv")
    finally:
        os.close(writer)


@pytest.mark.parametrize("word", ["NaN", "Infinity"])
def test_json_fractions_beside_a_bare_non_finite_number(tmp_path, word):
    (tmp_path / "x.json").write_text(f'[{{"v":1.5}},{{"v":{word}}},{{"v":2}}]')
    job(tmp_path, "x.json")
    assert [repr(v) for v in loaded(tmp_path)["v"].to_pylist()] == [
        "1.5",
        repr(float(word)),
        "2.0",
    ]


def test_exists_in_on_a_list_column_says_why(tmp_path):
    column = pa.chunked_array([pa.array([[1]], pa.list_(pa.int64()))])

    class Refs:
        def get(self, ref):
            return column

    table = pa.table({"v": column})
    result = integrity.evaluate({"exists_in": {"v": "d.t.v"}}, table, table, Refs())
    assert result[0]["error"] == "exists_in requires scalar columns"


def test_empty_fields_beside_words_for_a_missing_value(tmp_path):
    (tmp_path / "p1.csv").write_text("i,c\n0,\n1,NA\n")
    (tmp_path / "p2.csv").write_text("i,c\n2,2\n")
    job(tmp_path, "p?.csv")
    assert loaded(tmp_path).sort_by("i")["c"].to_pylist() == [None, None, 2]
    # And in a later file, beside the number column of the table.
    (tmp_path / "p2.csv").unlink()
    job(tmp_path, "p?.csv")
    assert loaded(tmp_path).sort_by("i")["c"].to_pylist() == [None, None]


def test_a_second_table_beside_vectors_needs_no_vector_columns(tmp_path, monkeypatch):
    monkeypatch.setattr(vectors, "NEW", vectors.E5)
    monkeypatch.setattr(
        vectors, "encode", lambda model, batch: [[1.0] + [0.0] * 383] * len(batch)
    )
    monkeypatch.setattr(
        vectors,
        "tokenizer",
        lambda model, preview=False: SimpleNamespace(encode=lambda t: SimpleNamespace(ids=t)),
    )
    (tmp_path / "s.csv").write_text("id,body\n1,one\n2,two\n")
    doc = pipeline.compile_graph(
        pipeline.parse(
            "collect: {s: s.csv}\n"
            "transform:\n"
            "  v: {from: s, embed: body}\n"
            "  counts: {from: v, group_by: id, metrics: {n: count(*)}}\n"
            "serve:\n"
            "  d.vectors: {from: v, mode: overwrite}\n"
            "  d.counts: {from: counts, mode: overwrite}\n"
        )
    )
    engine.execute(doc, tmp_path)
    cat = storage.catalog(tmp_path)
    assert cat.load_table("d.counts").scan().to_arrow().num_rows == 2
    assert cat.load_table("d.vectors").scan().to_arrow().num_rows == 2
