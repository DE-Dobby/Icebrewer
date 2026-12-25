import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import database, engine, i18n, memory, server, source_schema, storage
from icebrewer.i18n import translate_error


def describe(root, steps, key, observed=None):
    return server.request(
        None, "schema", dict(steps=steps, key=key), root, observed=observed
    )


def test_schema(tmp_path, monkeypatch):
    (tmp_path / "a.csv").write_text("id,total\n001,143\n")
    pq.write_table(
        pa.table({"code": pa.array([], pa.string()), "v": pa.array([], pa.float64())}),
        tmp_path / "b.parquet",
    )
    steps = dict(
        a=dict(type="file", path="a.csv"),
        b=dict(type="file", path="b.parquet"),
        joined=dict(type="join", inputs=["a", "b"], key={"id": "code"}),
        calc=dict(
            type="sql",
            inputs=["joined"],
            query="SELECT id, total+1 AS amount FROM joined",
        ),
        agg=dict(
            type="aggregate", inputs=["calc"], group_by="id", metrics="n: count(*)"
        ),
        check=dict(type="check", inputs=["agg"]),
        output=dict(type="load", inputs=["check"], table="sales.total", mode="append"),
    )
    monkeypatch.setattr(engine, "execute", lambda *a, **kw: pytest.fail("ran"))
    monkeypatch.setattr(
        engine, "transform", lambda *a, **kw: pytest.fail("transformed")
    )
    result = describe(tmp_path, steps, "joined")
    assert result["columns"] == [
        {"name": "id", "type": "string"},
        {"name": "total", "type": "int64"},
        {"name": "v", "type": "double"},
    ], result
    assert "001" not in str(result) and "143" not in str(result)
    assert result["inputs"]["b"][0]["name"] == "code"
    output = describe(tmp_path, steps, "output")
    assert [c["name"] for c in output["columns"]] == ["id", "n"], output
    del steps["joined"]["key"]
    assert set(describe(tmp_path, steps, "joined")["inputs"]) == {"a", "b"}
    assert not (tmp_path / ".icebrewer").exists()


def test_database_without_query(tmp_path, monkeypatch):
    step = dict(type="database", connection="local", query="SELECT * FROM orders")
    monkeypatch.setattr(database, "read", lambda *a, **kw: pytest.fail("query"))
    assert describe(tmp_path, {"a": step}, "a")["needs_preview"]
    seen = {}
    source_schema.observe(seen, "a", step, tmp_path, pa.schema([("id", pa.int64())]))
    assert describe(tmp_path, {"a": dict(step, x=10, y=12)}, "a", seen)["columns"] == [
        {"name": "id", "type": "int64"}
    ]
    assert not (tmp_path / ".icebrewer").exists()


def test_iceberg_and_header(tmp_path):
    storage.load(
        storage.catalog(tmp_path),
        dict(table="qa.orders", mode="append"),
        pa.table({"id": [1]}),
        "one",
        {},
        lambda *a: None,
    )
    assert describe(tmp_path, {"a": dict(type="iceberg", table="qa.orders")}, "a")[
        "columns"
    ] == [{"name": "id", "type": "int64"}]
    (tmp_path / "a.csv").write_text("id,price\n")
    report = describe(
        tmp_path, {"a": dict(type="file", path="a.csv", types={"id": "text"})}, "a"
    )
    assert report["columns"] == [
        {"name": "id", "type": "string"},
        {"name": "price", "type": "unknown"},
    ]


def test_boundaries(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    external = tmp_path / "data.csv"
    external.write_text("private\n123\n")
    (root / ".env.csv").write_text(external.read_text())
    (root / "file.csv").symlink_to(external)
    (root / "link").symlink_to(tmp_path, target_is_directory=True)
    for path in [
        ".env.csv",
        str(external),
        "../data.csv",
        "file.csv",
        "link/data.csv",
        "**/*.csv",
    ]:
        result = describe(root, {"a": dict(type="file", path=path)}, "a")
        assert result.get("error") and "private" not in str(result), result


def test_database_table_metadata_only(tmp_path, monkeypatch):
    step = dict(type="database", connection="local", table="orders")

    def describe_table(step, sample):
        assert sample == 0
        return database.collect(
            [("number", pa.int64())], lambda n: pytest.fail("fetched"), 100, sample
        )

    monkeypatch.setattr(database, "read", describe_table)
    assert describe(tmp_path, {"a": step}, "a")["columns"] == [
        {"name": "number", "type": "int64"}
    ]


def test_the_memory_limit_stops_a_lookup_and_is_said(tmp_path):
    (tmp_path / "a.csv").write_text("id\n1\n")
    steps = dict(rows=dict(type="file", path="a.csv"))
    # Below what this process holds already, so that the first read stops.
    with memory.override("1MB"):
        stopped = describe(tmp_path, steps, "rows")
    assert stopped["error"].startswith(
        "Memory limit 1000000 bytes reached outside a job at rows"
    )
    said = translate_error(stopped["error"], "ko")
    assert "메모리 한도" in said and "rows" in said
    # Nothing is left behind for the next one.
    assert describe(tmp_path, steps, "rows")["columns"][0]["name"] == "id"


def test_an_unreadable_file_still_gives_no_reason(tmp_path):
    (tmp_path / "a.csv").write_text('id\n"secret cell\n')
    error = describe(tmp_path, dict(rows=dict(type="file", path="a.csv")), "rows")
    assert error["error"] == i18n.strings("en")["noFileSchema"]


def test_a_list_of_endings_is_read_as_a_run_reads_it(tmp_path):
    (tmp_path / "docs").mkdir()
    for name in ("a.md", "b.TXT", "c.csv", "~$d.md"):
        (tmp_path / "docs" / name).write_text("# A\n\ntext\n")
    # What "Make document search" writes.
    steps = dict(docs=dict(type="file", path="docs/*.{md,txt}"))
    result = describe(tmp_path, steps, "docs")
    assert "error" not in result, result
    assert "text" in [c["name"] for c in result["columns"]]
