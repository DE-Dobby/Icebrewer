"""Tables which other engines wrote: delete files and newer format versions."""

import json
import os
import subprocess
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pyarrow as pa
import pyarrow.parquet as parquet
import pytest
from pyiceberg.catalog.rest import RestCatalog
from pyiceberg.exceptions import ForbiddenError
from pyiceberg.manifest import (
    DataFile,
    DataFileContent,
    FileFormat,
    ManifestContent,
    ManifestWriterV2,
)
from pyiceberg.table.snapshots import Operation, Summary
from pyiceberg.table.update import snapshot as writing
from pyiceberg.typedef import Record
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

from icebrewer import (
    catalog_browse,
    cli,
    engine,
    export,
    i18n,
    integrity,
    pipeline,
    preview,
    run_date,
    retrieval,
    storage,
)


class DeleteManifest(ManifestWriterV2):
    def content(self):
        return ManifestContent.DELETES

    @property
    def _meta(self):
        return {**super()._meta, "content": "deletes"}


def delete_rows(table, positions, monkeypatch, tmp_path):
    """Remove rows of the only data file as a merge-on-read engine does."""
    (task,) = table.scan().plan_files()
    path = str(tmp_path / "delete.parquet")
    ids = lambda n: {b"PARQUET:field_id": str(n).encode()}
    schema = pa.schema(
        [
            pa.field("file_path", pa.string(), False, ids(2147483546)),
            pa.field("pos", pa.int64(), False, ids(2147483545)),
        ]
    )
    rows = [[task.file.file_path] * len(positions), positions]
    parquet.write_table(pa.table(rows, schema=schema), path)
    deletes = DataFile.from_args(
        content=DataFileContent.POSITION_DELETES,
        file_path="file://" + path,
        file_format=FileFormat.PARQUET,
        partition=Record(),
        record_count=len(positions),
        file_size_in_bytes=(tmp_path / "delete.parquet").stat().st_size,
    )
    deletes._spec_id = 0
    with monkeypatch.context() as patch:
        patch.setattr(
            writing,
            "write_manifest",
            lambda format_version, **kwargs: DeleteManifest(**kwargs),
        )
        with table.transaction() as tx, tx.update_snapshot().fast_append() as append:
            append.append_data_file(deletes)


@pytest.fixture
def merged(tmp_path, monkeypatch):
    """Six rows of which another engine has deleted two."""
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    cat = storage.catalog(tmp_path)
    cat.create_namespace("sales")
    days = [date(2026, 12, 20), date(2026, 12, 21)] * 3
    data = pa.table({"id": pa.array(range(6)), "day": pa.array(days)})
    table = cat.create_table("sales.orders", data.schema)
    table.append(data)
    delete_rows(table, [0, 1], monkeypatch, tmp_path)
    assert len(cat.load_table("sales.orders").scan().to_arrow()) == 4
    return cat


def write(cat, step, rows):
    days = pa.array([date(2026, 12, 20)] * len(rows))
    data = pa.table({"id": pa.array(rows, pa.int64()), "day": days})
    storage.load(cat, step, data, "run", {}, lambda *_: None)
    table = cat.load_table("sales.orders")
    return table, table.current_snapshot().summary


def test_replace_date_beside_delete_files(merged):
    step = dict(table="sales.orders", mode="replace_date", date_column="day")
    with run_date.bound({"days_ago": 0, "timezone": "UTC"}, date(2026, 12, 20)):
        table, summary = write(merged, step, [100])
    assert sorted(table.scan().to_arrow()["id"].to_pylist()) == [3, 5, 100]
    assert summary["icebrewer.deleted"] == "2"


def test_overwrite_counts_the_rows_which_were_there(merged):
    step = dict(table="sales.orders", mode="overwrite")
    table, summary = write(merged, step, [100])
    assert table.scan().to_arrow()["id"].to_pylist() == [100]
    assert summary["icebrewer.deleted"] == "4"


def test_finder_gives_no_row_count_beside_delete_files(merged, tmp_path):
    assert catalog_browse.table(tmp_path, "sales.orders")["rows"] is None


@pytest.mark.parametrize("mode", ["append", "upsert"])
@pytest.mark.parametrize("run_id", [None, "run"])
def test_format_version_3_is_refused_before_it_is_written(
    merged, monkeypatch, mode, run_id
):
    # PyIceberg cannot make such a table itself.
    table = merged.load_table("sales.orders")
    table.metadata = table.metadata.model_copy(update={"format_version": 3})
    monkeypatch.setattr(merged, "load_table", lambda name: table)
    step = dict(table="sales.orders", mode=mode, key="id")
    data = pa.table({"id": [100], "day": [date(2026, 12, 20)]})
    with pytest.raises(ValueError, match="format version 3") as refusal:
        storage.load(merged, step, data, run_id, {}, lambda *_: None)
    assert "새 테이블" in i18n.translate_error(str(refusal.value), "ko")


@pytest.mark.parametrize("there", [True, False])
def test_new_table_needs_no_right_to_make_an_existing_namespace(
    tmp_path, monkeypatch, there
):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    cat = storage.catalog(tmp_path)
    if there:
        cat.create_namespace("sales")

    def refuse(namespace):
        raise ForbiddenError("not authorized for op CREATE_NAMESPACE")

    monkeypatch.setattr(cat, "create_namespace_if_not_exists", refuse)
    step = dict(table="sales.orders", mode="append")
    data = pa.table({"id": [1]})
    if not there:
        with pytest.raises(ForbiddenError):
            storage.load(cat, step, data, "run", {}, lambda *_: None)
        return
    storage.load(cat, step, data, "run", {}, lambda *_: None)
    assert cat.load_table("sales.orders").scan().to_arrow().num_rows == 1


def test_finder_leaves_out_a_namespace_it_may_not_list(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    cat = storage.catalog(tmp_path)
    for name in ("closed", "sales"):
        cat.create_namespace(name)
    cat.create_table("sales.orders", pa.schema([("id", pa.int64())]))
    listing = type(cat).list_tables

    def list_tables(self, namespace):
        if namespace == "closed":
            raise ForbiddenError("not authorized for op LIST_TABLES")
        return listing(self, namespace)

    monkeypatch.setattr(type(cat), "list_tables", list_tables)
    found = catalog_browse.tables(tmp_path)
    assert [s["name"] for s in found["schemas"]] == ["sales"]
    assert [t["name"] for t in found["tables"]] == ["orders"]


@pytest.mark.parametrize("run_id", [None, "run"])
def test_a_view_is_not_taken_for_a_table_made_meanwhile(monkeypatch, run_id):
    cat = RestCatalog.__new__(RestCatalog)
    monkeypatch.setattr(cat, "table_exists", lambda name: False)
    monkeypatch.setattr(cat, "view_exists", lambda name: True)
    step = dict(table="sales.orders", mode="append")
    with pytest.raises(ValueError, match="is a view") as refusal:
        storage.load(cat, step, pa.table({"id": [1]}), run_id, {}, None)
    assert "뷰" in i18n.translate_error(str(refusal.value), "ko")


@pytest.mark.parametrize("mode", ["append", "overwrite", "upsert"])
def test_unsigned_numbers_in_lists_and_structs_keep_their_values(
    tmp_path, monkeypatch, mode
):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    cat = storage.catalog(tmp_path)
    large = 4294967295
    data = pa.table(
        {
            "id": [1],
            "l": pa.array([[large]], pa.list_(pa.uint32())),
            "s": pa.array([{"a": large}], pa.struct([("a", pa.uint32())])),
            "m": pa.array([[("k", large)]], pa.map_(pa.string(), pa.uint32())),
        }
    )
    step = dict(table="sales.orders", mode=mode, key="id")
    storage.load(cat, step, data, "run", {}, lambda *_: None)
    (row,) = cat.load_table("sales.orders").scan().to_arrow().to_pylist()
    assert (row["l"], row["s"], row["m"]) == ([large], {"a": large}, [("k", large)])


@pytest.mark.parametrize("mode", ["append", "upsert"])
def test_zones_and_narrow_decimals_load_without_being_told(
    tmp_path, monkeypatch, mode
):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    cat = storage.catalog(tmp_path)
    moment = datetime(2026, 12, 24, 1, tzinfo=timezone.utc)
    data = pa.table(
        {
            "id": [1],
            "ts": pa.array([moment], pa.timestamp("us", "Asia/Seoul")),
            "d32": pa.array([Decimal("1.25")], pa.decimal32(5, 2)),
            "d64": pa.array([Decimal("2.5")], pa.decimal64(12, 1)),
        }
    )
    step = dict(table="sales.orders", mode=mode, key="id")
    for run in ("first", "second"):
        storage.load(cat, step, data, run, {}, lambda *_: None)
    rows = cat.load_table("sales.orders").scan().to_arrow().to_pylist()
    assert len(rows) == (2 if mode == "append" else 1)
    assert rows[0]["ts"] == moment
    assert (rows[0]["d32"], rows[0]["d64"]) == (Decimal("1.25"), Decimal("2.5"))


@pytest.mark.parametrize("mode", ["append", "upsert"])
def test_a_deleted_data_file_is_named_by_its_table(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    cat = storage.catalog(tmp_path)
    step = dict(table="sales.orders", mode=mode, key="id")
    data = pa.table({"id": [1]})
    storage.load(cat, step, data, "first", {}, lambda *_: None)
    for path in tmp_path.glob(".icebrewer/sales/orders/data/*.parquet"):
        path.unlink()
    with pytest.raises(FileNotFoundError, match="table sales.orders") as failure:
        storage.load(cat, step, data, "second", {}, lambda *_: None)
    assert "데이터 파일" in i18n.translate_error(str(failure.value), "ko")


def test_a_deleted_data_file_of_a_referenced_table_names_that_table(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    cat = storage.catalog(tmp_path)
    cat.create_namespace("sales")
    data = pa.table({"id": [1]})
    cat.create_table("sales.members", data.schema).append(data)
    for path in tmp_path.glob(".icebrewer/sales/members/data/*.parquet"):
        path.unlink()
    (tmp_path / "o.csv").write_text("id\n1\n")
    doc = pipeline.compile_graph(
        pipeline.parse(
            "collect: {o: o.csv}\nserve:\n  sales.orders:\n    from: o\n"
            "    mode: append\n    check: {exists_in: {id: sales.members.id}}\n"
        )
    )
    with pytest.raises(FileNotFoundError, match="table sales.members "):
        engine.execute(doc, tmp_path)


def uuids(*numbers):
    values = [UUID(int=n).bytes for n in numbers]
    return pa.ExtensionArray.from_storage(pa.uuid(), pa.array(values, pa.binary(16)))


@pytest.mark.parametrize(
    "step",
    [
        "mode: upsert\n    key: u",
        "mode: upsert\n    key: [u, id]\n    replace_by: u",
        "mode: append\n    check: {unique: u}",
        "mode: append\n    check: {unique: [u, id]}",
    ],
)
def test_uuid_columns_are_keys_and_are_checked(tmp_path, monkeypatch, step):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    cat = storage.catalog(tmp_path)
    cat.create_namespace("s")
    data = pa.table({"id": [1, 2], "u": uuids(1, 2)})
    cat.create_table("s.src", data.schema).append(data)
    doc = pipeline.compile_graph(
        pipeline.parse(
            "collect: {c: {table: s.src}}\ntransform: {d: {from: c, dedupe: u}}\n"
            f"serve:\n  s.out:\n    from: d\n    {step}\n"
        )
    )
    engine.execute(doc, tmp_path)
    if "upsert" in step:
        engine.execute(doc, tmp_path)
    else:  # The check reads the keys of the table as well.
        with pytest.raises(ValueError, match="Duplicate key"):
            engine.execute(doc, tmp_path)
    found = cat.load_table("s.out").scan().to_arrow()["u"].to_pylist()
    assert sorted(found) == [UUID(int=1), UUID(int=2)]


def test_a_repeated_uuid_is_shown_as_a_uuid():
    rows = pa.table({"u": uuids(2, 2)})
    for columns in (["u"], ["u", "u"]):
        bad, fresh, _ = integrity.violations("unique", columns, None, rows, rows, None)
        assert str(UUID(int=2)) in str(bad[0]) or UUID(int=2) in bad[0]


def test_the_preview_refuses_a_view_as_the_run_does(monkeypatch):
    cat = RestCatalog.__new__(RestCatalog)
    monkeypatch.setattr(cat, "table_exists", lambda name: False)
    monkeypatch.setattr(cat, "view_exists", lambda name: True)
    step = dict(table="sales.orders", mode="append")
    with pytest.raises(ValueError, match="is a view"):
        preview.target(cat, step, pa.table({"id": [1]}), {}, {}, None, None, 0)


def test_overwriting_a_merge_on_read_table_warns_of_nothing(tmp_path):
    # A process of its own: pytest sets the warning filters aside.
    code = """
import sys, pyarrow as pa
from pathlib import Path
from icebrewer import storage
cat = storage.catalog(Path(sys.argv[1]))
cat.create_namespace("s")
data = pa.table({"id": [1]})
mor = {"write.delete.mode": "merge-on-read"}
cat.create_table("s.t", data.schema, properties=mor).append(data)
step = dict(table="s.t", mode="overwrite")
storage.load(cat, step, data, "run", {}, lambda *_: None)
"""
    done = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        capture_output=True,
        text=True,
        env={**os.environ, "ICEBREWER_CATALOG": "local"},
    )
    assert (done.returncode, done.stderr) == (0, "")


def test_history_gives_no_count_beside_delete_files(merged, tmp_path, capsys):
    args = ["history", "sales.orders", "--root", str(tmp_path)]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "argv", ["icebrewer", *args, "--json"])
        cli.main()
        first, deleted = json.loads(capsys.readouterr().out)
        assert (first["rows"], deleted["rows"]) == ("6", None)
        patch.setattr(sys, "argv", ["icebrewer", *args])
        cli.main()
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split("\t")[2] == "6" and lines[1].split("\t")[2] == "—"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_editor_gives_no_count_beside_delete_files(
    merged, tmp_path, browser, lang  # noqa: F811
):
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: a.csv}\nserve:\n  sales.orders: {from: a, mode: append}\n"
    )
    (tmp_path / "a.csv").write_text("id,day\n7,2026-12-20\n")
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=publish]").click()
        with page.expect_response("**/run") as response:
            page.click("#go")
        assert "error" not in response.value.json()
        current = page.locator(".sn.cur")
        current.wait_for()
        foot = page.locator("#ins .ft").inner_text()
        for text in (current.inner_text(), foot):
            assert "null" not in text and "—" not in text
        assert i18n.strings(lang)["rowsEnd"] not in foot
        page.click(".sn[data-s='0']")
        assert "6" in page.locator("#ins .ft").inner_text()


def test_a_summary_without_optional_totals_is_read():
    # PyIceberg's Summary.get never gives its default.
    snapshot = SimpleNamespace(
        summary=Summary(Operation.APPEND, **{"total-records": "3"})
    )
    assert storage.stored_rows(snapshot) == 3


@pytest.mark.parametrize("reader", ["source", "preview", "export", "search", "target"])
def test_every_reader_names_the_table_of_a_missing_file(
    tmp_path, monkeypatch, reader
):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    cat = storage.catalog(tmp_path)
    cat.create_namespace("s")
    data = pa.table({"id": [1]})
    cat.create_table("s.src", data.schema).append(data)
    for path in tmp_path.glob(".icebrewer/s/src/data/*.parquet"):
        path.unlink()
    target = "s.src" if reader == "target" else "s.out"
    source = "o.csv" if reader == "target" else "{table: s.src}"
    (tmp_path / "o.csv").write_text("id\n2\n")
    doc = pipeline.compile_graph(
        pipeline.parse(
            f"collect: {{c: {source}}}\n"
            f"serve: {{{target}: {{from: c, mode: append}}}}\n"
        )
    )

    def read():
        if reader == "source":
            engine.execute(doc, tmp_path)
        elif reader == "export":
            export.export_file(tmp_path, "s.src", tmp_path / "x.csv")
        elif reader == "search":
            retrieval.search(cat, "s.src", "words")
        else:
            report = preview.verify(doc, tmp_path, tmp_path)
            raise FileNotFoundError(" ".join(report["errors"]))

    # A run gathers what its steps raise into a ValueError.
    with pytest.raises(Exception, match="table s.src are missing") as failure:
        read()
    assert "Errno" not in str(failure.value)
