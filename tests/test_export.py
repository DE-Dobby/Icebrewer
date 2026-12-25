import errno
import gzip
import io
import json
import os
import sys
from datetime import UTC, date, datetime, time
from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from pyarrow import csv

from icebrewer import cli, export, memory, server, storage
from icebrewer.i18n import translate_error

NAME = "shop.orders"


def load(root, data, mode="append", **options):
    cat = storage.catalog(root)
    storage.load(
        cat,
        dict(table=NAME, mode=mode, **options),
        data,
        str(len(cat.load_table(NAME).history()) if cat.table_exists(NAME) else 0),
        {},
        lambda *_: None,
    )
    return cat.load_table(NAME)


def sample():
    return pa.table(
        {
            "id": [1, 2, 3, 4],
            "city": ["서울,\n한국", None, "", "=1+2"],
            "valid": [True, None, False, True],
            "n": pa.array([1, 2, 3, 4], type=pa.int32()),
            "amount": pa.array([Decimal("12.30")] * 4, type=pa.decimal128(11, 2)),
            "measure": [1.25, 2.0, None, 0.0],
            "score": pa.array([1.5] * 4, type=pa.float32()),
            "date": [date(2026, 1, 2)] * 4,
            "time": [time(23, 59, 1, 123456)] * 4,
            "ts": [datetime(2025, 1, 1, 10, 11, 12, 123456)] * 4,
            "utc": [datetime(2025, 1, 1, tzinfo=UTC)] * 4,
        }
    )


@pytest.mark.parametrize("ext", export.FORMATS)
def test_roundtrip(tmp_path, ext):
    table = load(tmp_path, sample())
    expected = table.scan().to_arrow()
    path = tmp_path / ("orders" + ext)
    result = export.export_file(tmp_path, NAME, path)
    assert result["rows"] == 4
    assert result["memory"]["peak_bytes"] > 0
    if ext == ".parquet":
        actual = pq.read_table(path)
        assert actual.schema.equals(table.scan().to_arrow_batch_reader().schema)
        assert actual.to_pylist() == expected.to_pylist()
    elif ext == ".jsonl":
        data = [json.loads(line) for line in path.read_text().splitlines()]
        assert data == export.json_value(expected.to_pylist())
        assert data[0]["amount"] == "12.30"
    else:
        data = (
            gzip.decompress(path.read_bytes())
            if ext.endswith("gz")
            else path.read_bytes()
        )
        assert data.startswith(b'"id"')
        actual = csv.read_csv(
            io.BytesIO(data),
            convert_options=csv.ConvertOptions(
                column_types=expected.schema,
                strings_can_be_null=True,
                quoted_strings_can_be_null=False,
                null_values=[""],
            ),
        )
        assert actual.equals(expected)
    assert len(table.refresh().history()) == 1


def test_nested(tmp_path):
    data = pa.table(
        {
            "vector": [[1.0, 2.0]],
            "binary": [b"abc"],
            "struct": [{"name": "a"}],
            "fixed": pa.array([b"123"], type=pa.binary(3)),
            "props": pa.array([[("a", 3)]], type=pa.map_(pa.string(), pa.int64())),
        }
    )
    table = load(tmp_path, data)
    path = tmp_path / "n.parquet"
    export.export_file(tmp_path, NAME, path)
    assert pq.read_table(path).to_pylist() == table.scan().to_arrow().to_pylist()
    path = tmp_path / "n.jsonl"
    export.export_file(tmp_path, NAME, path)
    assert json.loads(path.read_text()) == {
        "vector": [1.0, 2.0],
        "binary": "YWJj",
        "fixed": "MTIz",
        "struct": {"name": "a"},
        "props": [["a", 3]],
    }
    with pytest.raises(
        ValueError, match="vector, binary, struct, fixed, props.*Parquet or JSONL"
    ):
        export.export_file(tmp_path, NAME, tmp_path / "n.csv")


@pytest.mark.parametrize("ext", export.FORMATS)
def test_empty(tmp_path, ext):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("shop")
    cat.create_table(NAME, pa.schema([("id", pa.int64())]))
    path = tmp_path / ("empty" + ext)
    assert export.export_file(tmp_path, NAME, path)["rows"] == 0
    if ext == ".parquet":
        assert pq.read_table(path).column_names == ["id"]
    elif ext == ".jsonl":
        assert path.read_bytes() == b""
    else:
        data = (
            gzip.decompress(path.read_bytes())
            if ext.endswith("gz")
            else path.read_bytes()
        )
        assert data == b'"id"\n'


def test_snapshots_and_upsert(tmp_path):
    old = (
        load(tmp_path, pa.table({"id": [1, 2], "group": [1, 1]}))
        .current_snapshot()
        .snapshot_id
    )
    new = (
        load(
            tmp_path,
            pa.table({"id": [2], "group": [1]}),
            "upsert",
            key=["group", "id"],
            replace_by="group",
        )
        .current_snapshot()
        .snapshot_id
    )
    path = tmp_path / "rows.jsonl"

    def ids(snapshot=None):
        export.export_file(tmp_path, NAME, path, snapshot=snapshot, overwrite=True)
        return sorted(json.loads(line)["id"] for line in path.read_text().splitlines())

    assert ids() == [2]
    assert ids(str(old)) == [1, 2]
    storage.rollback(storage.catalog(tmp_path), NAME, old)
    assert ids(str(new)) == [2]
    assert ids() == [1, 2]


@pytest.mark.parametrize(
    "exc", [OSError(28, "no space"), PermissionError(), KeyboardInterrupt()]
)
@pytest.mark.parametrize("exists", [True, False])
def test_interrupted(tmp_path, monkeypatch, exc, exists):
    load(tmp_path, sample())
    path = tmp_path / "out.csv"
    if exists:
        path.write_bytes(b"keep")
        with pytest.raises(FileExistsError):
            export.export_file(tmp_path, NAME, path)
    before = set(tmp_path.iterdir())

    def fail(stream, output, *a):
        output.write(b"half")
        raise exc

    monkeypatch.setattr(export, "write_batches", fail)
    with pytest.raises(type(exc)):
        export.export_file(tmp_path, NAME, path, overwrite=True)
    assert set(tmp_path.iterdir()) == before
    if exists:
        assert path.read_bytes() == b"keep"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_cli(tmp_path, monkeypatch, capsys, lang):
    table = load(tmp_path, sample())
    dest = tmp_path / "report.csv"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "icebrewer",
            "--lang",
            lang,
            "export",
            NAME,
            str(dest),
            "--root",
            str(tmp_path),
            "--excel",
            "--snapshot",
            str(table.current_snapshot().snapshot_id),
        ],
    )
    cli.main()
    assert str(dest) in capsys.readouterr().out
    assert dest.read_bytes().startswith(b"\xef\xbb\xbf")


def test_missing(tmp_path):
    with pytest.raises(ValueError, match="Missing table"):
        export.export_file(tmp_path, NAME, tmp_path / "x.csv")
    load(tmp_path, sample())
    with pytest.raises(ValueError, match="Unknown snapshot"):
        export.export_file(tmp_path, NAME, tmp_path / "x.csv", snapshot="7")
    with pytest.raises(ValueError, match="Expected .parquet"):
        export.export_file(tmp_path, NAME, tmp_path / "x.xls")
    with pytest.raises(ValueError, match="requires CSV"):
        export.export_file(tmp_path, NAME, tmp_path / "x.jsonl", excel=True)


def test_download(tmp_path):
    table = load(tmp_path, sample())
    data = {
        "table": NAME,
        "format": "csv",
        "snapshot": str(table.current_snapshot().snapshot_id),
    }
    out = io.BytesIO()
    name, size = server.download(data, tmp_path, out)
    assert name == "shop.orders.csv" and size == len(out.getvalue())
    for bad in [
        dict(data, path="anything"),
        dict(data, table='x.abc"\r\nInjected: yes'),
        dict(data, table="../orders"),
        dict(data, format="../../evil"),
    ]:
        with pytest.raises(ValueError):
            server.download(bad, tmp_path, io.BytesIO())


def test_stream(tmp_path, monkeypatch):
    from pyiceberg.table import DataScan

    data = pa.table({"id": range(300000)})
    load(tmp_path, data)
    monkeypatch.setattr(DataScan, "to_arrow", lambda *_: pytest.fail("full scan"))
    path = tmp_path / "out.csv"
    import psutil

    limit = psutil.Process().memory_info().rss // 10**6 + 64
    with memory.override(f"{limit}MB"):
        assert export.export_file(tmp_path, NAME, path)["rows"] == len(data)
    with memory.override("1MB"), pytest.raises(memory.LimitExceeded):
        export.export_file(tmp_path, NAME, path, overwrite=True)
    assert len(path.read_bytes().splitlines()) == len(data) + 1


def test_uuid_and_float(tmp_path):
    from uuid import uuid4

    uid = uuid4()
    data = pa.table(
        {"uuid": pa.array([uid.bytes], type=pa.uuid()), "number": [float("inf")]}
    )
    load(tmp_path, data)
    path = tmp_path / "row.jsonl"
    export.export_file(tmp_path, NAME, path)
    assert json.loads(path.read_bytes()) == {"uuid": str(uid), "number": "inf"}
    path = tmp_path / "row.parquet"
    export.export_file(tmp_path, NAME, path)
    assert pq.read_table(path).to_pylist() == data.to_pylist()


def test_racing_creator(tmp_path, monkeypatch):
    load(tmp_path, sample())
    dest = tmp_path / "orders.csv"
    write = export.write

    def race(*args):
        result = write(*args)
        dest.write_bytes(b"new file")
        return result

    monkeypatch.setattr(export, "write", race)
    with pytest.raises(FileExistsError):
        export.export_file(tmp_path, NAME, dest)
    assert dest.read_bytes() == b"new file"


def test_profile(tmp_path, monkeypatch):
    load(tmp_path, sample())
    cat = storage.catalog(tmp_path)
    monkeypatch.setenv("ICEBREWER_CATALOG", "demo")
    monkeypatch.setenv(
        "PYICEBERG_CATALOG__DEMO__URI", "http://127.0.0.1:8181/api/catalog"
    )
    monkeypatch.setattr(storage, "RestCatalog", lambda profile, **kwargs: cat)
    root = tmp_path / "other"
    root.mkdir()
    assert export.export_file(root, NAME, root / "copy.csv")["rows"] == 4
    assert not (root / ".icebrewer").exists()


def test_http_download(tmp_path, monkeypatch):
    import tempfile
    from http.client import HTTPConnection

    table = load(tmp_path, sample())
    data = {
        "table": NAME,
        "format": "csv",
        "snapshot": str(table.current_snapshot().snapshot_id),
    }
    handles = []

    def temporary():
        handles.append(tempfile.TemporaryFile())  # noqa: SIM115 - the HTTP handler owns this context
        return handles[-1]

    monkeypatch.setattr(server, "TemporaryFile", temporary)

    def exercise(http):
        host = "127.0.0.1:" + str(http.server_port)
        headers = {
            "Host": host,
            "Origin": "http://" + host,
            "Content-Type": "application/json",
        }

        def post(body, extra=None):
            client = HTTPConnection(*http.server_address, timeout=60)
            client.request(
                "POST",
                "/export",
                body=json.dumps(body),
                headers=headers | (extra or {}),
            )
            http.handle_request()
            response = client.getresponse()
            content = response.read()
            client.close()
            return response, content

        for key in ["Host", "Origin"]:
            assert post(data, {key: "invalid"})[0].status == 403
        assert not handles
        assert "error" in json.loads(post(dict(data, path="report.csv"))[1])
        assert "error" in json.loads(post(dict(data, snapshot="9"))[1])
        response, content = post(data)
        assert (
            response.getheader("Content-Disposition")
            == 'attachment; filename="shop.orders.csv"'
        )
        assert content.startswith(b'"id"')
        client = HTTPConnection(*http.server_address, timeout=60)
        client.request("POST", "/export", body=json.dumps(data), headers=headers)
        client.close()
        http.handle_request()

    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", exercise)
    monkeypatch.setattr(server.ThreadingHTTPServer, "daemon_threads", False)
    server.serve(None, 0, tmp_path)
    assert len(handles) == 4 and all(h.closed for h in handles)
    assert not (tmp_path / "report.csv").exists()


@pytest.mark.parametrize("code", [errno.ENOTSUP, errno.EPERM])
def test_no_hard_links(tmp_path, monkeypatch, code):
    load(tmp_path, pa.table({"a": [1]}))

    def link(*args):
        raise OSError(code, "Operation not supported")

    monkeypatch.setattr(os, "link", link)
    export.export_file(tmp_path, NAME, tmp_path / "o.csv")
    assert (tmp_path / "o.csv").read_text() == '"a"\n1\n'
    with pytest.raises(FileExistsError):
        export.export_file(tmp_path, NAME, tmp_path / "o.csv")
    assert not list(tmp_path.glob(".*.tmp"))


def test_the_page_names_only_an_export_it_offers(tmp_path):
    data = pa.table({"vector": [[1.0]]})
    storage.catalog(tmp_path).create_namespace_if_not_exists("a")
    storage.catalog(tmp_path).create_table("a.b", schema=data.schema).append(data)
    for format in ("csv", "excel"):
        body = dict(table="a.b", snapshot=None, format=format)
        with pytest.raises(ValueError) as said:
            server.download(body, tmp_path, io.BytesIO())
        assert str(said.value).endswith("vector. Use Parquet.")
        assert translate_error(str(said.value), "ko").endswith(
            "(vector). Parquet을 선택하세요."
        )
