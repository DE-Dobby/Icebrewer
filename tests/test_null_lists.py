"""A NULL list or map of structs stays NULL, in the table and in its data files."""

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import jobs, storage

S = pa.struct([("p", pa.string())])
TYPES = {
    "ls": pa.list_(S),
    "big": pa.large_list(S),
    "ms": pa.map_(pa.string(), S),
    "ll": pa.list_(pa.list_(S)),
    "lm": pa.list_(pa.map_(pa.string(), S)),
    "ml": pa.map_(pa.string(), pa.list_(S)),
    "st": pa.struct([("in", pa.list_(S))]),
}
ONE = {"p": "a"}
FILLED = {
    "ls": [ONE, None],
    "big": [ONE],
    "ms": [("k", ONE)],
    "ll": [[ONE], None, []],
    "lm": [[("k", ONE)], None, []],
    "ml": [("k", [ONE]), ("n", None)],
    "st": {"in": [ONE]},
}
EMPTY = {name: [] for name in TYPES} | {"st": {"in": []}}
NULL = {name: None for name in TYPES} | {"st": {"in": None}}


def rows(*kinds, start=1, group="x"):
    return [{"id": i, "g": group, **kind} for i, kind in enumerate(kinds, start)]


def arrow(data):
    schema = pa.schema([("id", pa.int64()), ("g", pa.string()), *TYPES.items()])
    return pa.Table.from_pylist(data, schema=schema)


def plain(data):
    # Lists and large lists read back alike.
    return sorted(data, key=lambda r: r["id"])


def check(root, expected):
    table = storage.catalog(root).load_table("t.t")
    assert plain(table.scan().to_arrow().to_pylist()) == expected
    files = [t.file.file_path.removeprefix("file://") for t in table.scan().plan_files()]
    stored = [r for f in files for r in pq.ParquetFile(f).read().to_pylist()]
    assert plain(stored) == expected


def load(root, data, serve="mode: overwrite"):
    pq.write_table(arrow(data), root / "s.parquet")
    job = root / "j.yaml"
    job.write_text(f"collect: {{s: s.parquet}}\nserve:\n  t.t: {{from: s, {serve}}}\n")
    jobs.run(root, job)


@pytest.mark.parametrize(
    "serve", ["mode: overwrite", "mode: overwrite, table: {partition: [g]}"]
)
def test_null_empty_and_filled(tmp_path, serve):
    data = rows(FILLED, NULL, EMPTY, NULL, FILLED)
    load(tmp_path, data, serve)
    check(tmp_path, data)


def test_slices(tmp_path):
    data = rows(FILLED, NULL, EMPTY, NULL, FILLED, EMPTY)
    cat = storage.catalog(tmp_path)
    cat.create_namespace("t")
    table = cat.create_table("t.t", schema=arrow(data).schema)
    table.append(arrow(data).slice(1, 4))
    check(tmp_path, data[1:5])


@pytest.mark.parametrize("serve", ["mode: append", "mode: upsert, key: id"])
def test_second_load(tmp_path, serve):
    first = rows(NULL, FILLED, EMPTY)
    load(tmp_path, first, serve)
    second = rows(NULL, start=10) + rows(FILLED, NULL, start=11)
    if "upsert" in serve:
        second = rows(FILLED, NULL, start=1) + rows(NULL, start=4)
        expected = second + first[2:]
    else:
        expected = first + second
    load(tmp_path, second, serve)
    check(tmp_path, plain(expected))


def test_left_join(tmp_path):
    pq.write_table(pa.table({"id": [1, 2]}), tmp_path / "l.parquet")
    right = arrow(rows(FILLED)).drop_columns(["g"])
    pq.write_table(right, tmp_path / "r.parquet")
    job = tmp_path / "j.yaml"
    job.write_text(
        "collect: {l: l.parquet, r: r.parquet}\n"
        "transform:\n  t: {join: [l, r], by: id, how: left}\n"
        "serve:\n  t.t: {from: t, mode: overwrite}\n"
    )
    jobs.run(tmp_path, job)
    unmatched = {name: None for name in TYPES}
    check(tmp_path, [{"id": 1, **FILLED}, {"id": 2, **unmatched}])
