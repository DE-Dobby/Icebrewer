import gzip
import importlib
import sys

import pyarrow as pa
import pytest

from icebrewer import database, files, formats, jobs, pipeline, preview, storage

DOC = """collect:
  ids: ids.csv
serve:
  sales.codes: {from: ids, mode: upsert, key: id}
"""


@pytest.mark.parametrize("sql", [False, True])
def test_accounts(tmp_path, sql, monkeypatch):
    # A SQL step imports this module, and it imports SQLGlot. Load it first, so
    # that hiding SQLGlot does not depend on which tests this process ran before.
    importlib.import_module("icebrewer.run_date_use")
    monkeypatch.setitem(sys.modules, "sqlglot", None)
    source = tmp_path / "ids.csv"
    path = tmp_path / "codes.yaml"
    path.write_text(
        DOC.replace(
            "serve:", "transform:\n  paid: {from: ids, sql: SELECT * FROM ids}\nserve:"
        ).replace("from: ids, mode", "from: paid, mode")
        if sql
        else DOC
    )
    for key, amount in [("001", 11), ("1", 22), ("007", 33)]:
        source.write_text(f"id,value\n{key},{amount}\n")
        doc = pipeline.compile_graph(pipeline.parse(path.read_text()))
        report = preview.verify(doc, tmp_path, tmp_path, 1)
        assert report["ok"], report
        assert report["targets"]["sales.codes"]["preview"][0]["id"] == key
        jobs.run(tmp_path, path)
    table = storage.catalog(tmp_path).load_table("sales.codes").scan().to_arrow()
    assert sorted(zip(*table.to_pydict().values())) == [
        ("001", 11),
        ("007", 33),
        ("1", 22),
    ]


def test_integer_target(tmp_path):
    path = tmp_path / "codes.yaml"
    path.write_text(DOC)
    source = tmp_path / "ids.csv"
    source.write_text("id,value\n1,11\n")
    jobs.run(tmp_path, path)
    source.write_text("id,value\n001,22\n")
    with pytest.raises(ValueError, match="id.*integer.*text"):
        jobs.run(tmp_path, path)
    assert storage.catalog(tmp_path).load_table(
        "sales.codes"
    ).scan().to_arrow().to_pydict() == {"id": [1], "value": [11]}


def test_late_glob(tmp_path):
    for name, data in [("a", "1\t0\n"), ("b", "2\t0\n" * 300000 + '"007"\t0\n')]:
        (tmp_path / (name + ".tsv.gz")).write_bytes(
            gzip.compress(("code\tvalue\n" + data).encode())
        )
    for limit in [1, None]:
        t = files.read({"path": "*.tsv.gz"}, tmp_path, formats.read_file, limit)
        assert t.schema.types == [pa.string(), pa.int64()]
        assert t["code"][0].as_py() == "1"
        assert t["code"][-1].as_py() == ("1" if limit else "007")


def test_explicit(tmp_path):
    p = tmp_path / "ids.csv"
    p.write_text(
        "x;y;z;a;b;c;d;e;f\n0;0.5;9223372036854775808;+1;1;2024-01-01;007;-9223372036854775809;9223372036854775807\n"
    )
    s = pipeline.source(
        dict(path=p.name, delimiter=";", types={"b": "text", "c": "text"})
    )
    t = files.read(s, tmp_path, formats.read_file)
    assert list(t.to_pylist()[0].values()) == [
        0,
        0.5,
        "9223372036854775808",
        "+1",
        "1",
        "2024-01-01",
        "007",
        "-9223372036854775809",
        9223372036854775807,
    ]
    with pytest.raises(ValueError, match="types"):
        pipeline.source(dict(path=p.name, types={"x": "invalid"}))
    with pytest.raises(ValueError, match="Unknown CSV column"):
        formats.read_file(p, types={"bogus": "text"})
    with pytest.raises(ValueError, match="text"):
        formats.read_file(p, delimiter=";", types={"d": "integer"})


def test_kept_text(tmp_path, monkeypatch):
    path = tmp_path / "codes.yaml"
    path.write_text("""collect:
  ids: ids.csv
  other: {connection: local, table: accounts}
transform:
  both: {join: [ids, other], by: id}
serve:
  sales.codes: {from: both, mode: upsert, key: id, check: {min_rows: 2}}
""")
    (tmp_path / "ids.csv").write_text("id,value\n001,11\n")
    monkeypatch.setattr(database, "read", lambda s: pa.table({"id": ["001", "1"]}))
    with pytest.raises(ValueError, match="Expected at least"):
        jobs.run(tmp_path, path, "first")
    monkeypatch.setattr(database, "read", lambda s: pytest.fail("reread"))
    path.write_text(path.read_text().replace("min_rows: 2", "min_rows: 1"))
    assert jobs.run(tmp_path, path, resume=True)["run_id"] == "first"
    assert storage.catalog(tmp_path).load_table("sales.codes").scan().to_arrow()[
        "id"
    ].to_pylist() == ["001"]
