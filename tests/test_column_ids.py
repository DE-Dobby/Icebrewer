"""Column IDs carried by a source never decide where values are written."""

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import jobs, memory, storage


def numbered(name, kind, number, key=b"PARQUET:field_id"):
    return pa.field(name, kind, metadata={key: str(number).encode()})


def parquet_source(root, name="p.parquet"):
    """k is column 1 and cat column 2, as Spark and Iceberg would write them."""
    schema = pa.schema([numbered("k", pa.int64(), 1), numbered("cat", pa.int64(), 2)])
    pq.write_table(pa.table([[7, 8], [700, 800]], schema=schema), root / name)


def run(root, text):
    path = root / "job.yaml"
    path.write_text(text)
    jobs.run(root, path)


def rows(root, table, order="k"):
    value = storage.catalog(root).load_table(table).scan().to_arrow()
    return value.sort_by(order).select(sorted(value.column_names)).to_pylist()


SWAPPED = [{"cat": 700, "k": 7}, {"cat": 800, "k": 8}]


@pytest.mark.parametrize(
    "serve",
    [
        "mode: overwrite",
        "mode: append",
        "mode: create",
        "mode: upsert, key: k",
    ],
)
@pytest.mark.parametrize("source", ["p.parquet", "{path: p.parquet, save_raw: raw.p}"])
def test_reordered_columns_of_a_numbered_file(tmp_path, serve, source):
    parquet_source(tmp_path)
    text = (
        f"collect: {{p: {source}}}\n"
        'transform: {j: {from: p, sql: "SELECT cat, k FROM p"}}\n'
        f"serve: {{out.p: {{from: j, {serve}}}}}\n"
    )
    run(tmp_path, text)
    assert rows(tmp_path, "out.p") == SWAPPED
    if "create" in serve:
        return
    # A second write goes into the existing table.
    run(tmp_path, text)
    expected = SWAPPED
    if "append" in serve:
        expected = [SWAPPED[0], SWAPPED[0], SWAPPED[1], SWAPPED[1]]
    assert rows(tmp_path, "out.p") == expected


@pytest.mark.parametrize("mode", ["overwrite", "append", "upsert, key: id"])
def test_reordered_and_joined_iceberg_sources(tmp_path, mode):
    (tmp_path / "l.csv").write_text("id,n,k\n1,20,a\n2,30,b\n")
    (tmp_path / "r.csv").write_text("k,cat\na,x\nb,y\n")
    run(
        tmp_path,
        "collect: {l: l.csv, r: r.csv}\n"
        "serve: {a.l: {from: l, mode: overwrite}, a.r: {from: r, mode: overwrite}}\n",
    )
    text = (
        "collect: {l: {table: a.l}, r: {table: a.r}}\n"
        "transform:\n"
        "  j: {from: [l, r], sql: 'SELECT r.cat, l.n, l.k, l.id"
        " FROM l JOIN r ON l.k = r.k'}\n"
        f"serve: {{out.j: {{from: j, mode: {mode}}}}}\n"
    )
    run(tmp_path, text)
    assert rows(tmp_path, "out.j", "id") == [
        {"cat": "x", "id": 1, "k": "a", "n": 20},
        {"cat": "y", "id": 2, "k": "b", "n": 30},
    ]


def test_nested_fields_of_a_numbered_file(tmp_path):
    inner = pa.struct(
        [numbered("x", pa.int64(), 2), numbered("y", pa.int64(), 1)],
    )
    schema = pa.schema(
        [
            numbered("k", pa.int64(), 9),
            numbered("s", inner, 1),
            numbered("l", pa.list_(numbered("element", inner, 3)), 4),
        ]
    )
    value = {"x": 10, "y": 20}
    pq.write_table(
        pa.table([[1], [value], [[value]]], schema=schema), tmp_path / "n.parquet"
    )
    run(
        tmp_path,
        "collect: {n: n.parquet}\n"
        "transform: {j: {from: n, sql: 'SELECT l, s, k FROM n'}}\n"
        "serve: {out.n: {from: j, mode: overwrite}}\n",
    )
    assert rows(tmp_path, "out.n") == [{"k": 1, "l": [value], "s": value}]


def test_removes_ids_at_every_depth():
    inner = pa.struct([numbered("a", pa.int64(), 2, b"iceberg.id")])
    table = pa.schema(
        [
            numbered("s", inner, 1),
            numbered("m", pa.map_(pa.string(), numbered("value", inner, 5)), 3),
        ]
    ).empty_table()
    clean = memory.without_column_ids(table)
    text = clean.schema.to_string(show_field_metadata=True)
    assert "field_id" not in text and "iceberg.id" not in text


def test_files_that_disagree_with_the_table_are_not_published(tmp_path, monkeypatch):
    (tmp_path / "a.csv").write_text("id,n\n1,2\n")
    text = "collect: {a: a.csv}\nserve: {out.a: {from: a, mode: overwrite}}\n"
    run(tmp_path, text)
    before = storage.catalog(tmp_path).load_table("out.a").current_snapshot()

    def renamed(stream):
        return pa.schema([numbered("other", pa.int64(), 1)])

    monkeypatch.setattr(storage.parquet, "read_schema", renamed)
    (tmp_path / "a.csv").write_text("id,n\n1,3\n")
    with pytest.raises(ValueError, match="do not match"):
        run(tmp_path, text)
    table = storage.catalog(tmp_path).load_table("out.a")
    assert table.current_snapshot().snapshot_id == before.snapshot_id
    assert table.scan().to_arrow().to_pylist() == [{"id": 1, "n": 2}]


@pytest.mark.parametrize("mode", ["overwrite", "append", "upsert, key: k"])
def test_unusual_names_and_nested_columns_are_published(tmp_path, mode):
    item = pa.struct([("a.b", pa.int64()), ("1x", pa.string())])
    value = {"a.b": 1, "1x": "y"}
    source = pa.table(
        {
            "k": [1],
            "a.b": [2],
            "a b": [3],
            "한글": [4],
            "1x": [5],
            "l": pa.array([[value]], type=pa.list_(item)),
            "m": pa.array([[("key", value)]], type=pa.map_(pa.string(), item)),
        }
    )
    pq.write_table(source, tmp_path / "u.parquet")
    text = f"collect: {{u: u.parquet}}\nserve: {{out.u: {{from: u, mode: {mode}}}}}\n"
    run(tmp_path, text)
    run(tmp_path, text)
    result = storage.catalog(tmp_path).load_table("out.u").scan().to_arrow()
    expected = source.to_pylist() * (2 if mode == "append" else 1)
    assert result.to_pylist() == expected


def test_names_with_dots_from_csv_are_published(tmp_path):
    (tmp_path / "n.csv").write_text("a.b,a b,한글,1x,key,element\n1,2,3,4,5,6\n")
    run(tmp_path, "collect: {n: n.csv}\nserve: {t.n: {from: n, mode: overwrite}}\n")
    result = storage.catalog(tmp_path).load_table("t.n").scan().to_arrow()
    assert result.to_pylist() == [
        {"a.b": 1, "a b": 2, "한글": 3, "1x": 4, "key": 5, "element": 6}
    ]


def test_nested_names_with_dots_are_published(tmp_path):
    item = pa.struct([("x.y", pa.int64()), ("z", pa.string())])
    value = {"x.y": 1, "z": "a"}
    source = pa.table(
        {
            "id": [1, 2],
            "m": pa.array([[("k1", value)], []], type=pa.map_(pa.string(), item)),
            "l": pa.array([[value], None], type=pa.list_(item)),
            "s.t": pa.array([value, None], type=item),
        }
    )
    pq.write_table(source, tmp_path / "nest.parquet")
    run(
        tmp_path,
        "collect: {n: nest.parquet}\nserve: {t.n: {from: n, mode: overwrite}}\n",
    )
    result = storage.catalog(tmp_path).load_table("t.n").scan().to_arrow()
    assert result.sort_by("id").to_pylist() == source.to_pylist()
