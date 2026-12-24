import bz2
import gzip
import io
import json
import lzma
from datetime import date, datetime, timezone
from decimal import Decimal

import pyarrow as pa
import pyarrow.orc as orc
import pytest
import zstandard

from icebrewer import engine, jobs, pipeline, preview, storage


def graph(path, **extra):
    return pipeline.compile_graph(
        pipeline.parse(
            "collect:\n  orders: "
            + json.dumps({"path": path, **extra})
            + "\nserve:\n  sales.orders: {from: orders, mode: append}\n"
        )
    )


def load(tmp_path, doc):
    check = preview.verify(doc, tmp_path, tmp_path, 1)
    assert check["ok"], check
    assert check["targets"]["sales.orders"]["incoming"] == 1
    result = engine.execute(doc, tmp_path)
    data = storage.catalog(tmp_path).load_table("sales.orders").scan().to_arrow()
    assert result["steps"]["orders"]["account"]["output"] == len(data)
    return data


def avro_bytes(empty=False):
    fastavro = pytest.importorskip("fastavro")
    schema = {
        "type": "record",
        "name": "Order",
        "fields": [
            {"name": "id", "type": "long"},
            {"name": "note", "type": ["null", "string"]},
            {
                "name": "customer",
                "type": {
                    "type": "record",
                    "name": "Customer",
                    "fields": [{"name": "name", "type": "string"}],
                },
            },
            {
                "name": "amount",
                "type": {
                    "type": "bytes",
                    "logicalType": "decimal",
                    "precision": 12,
                    "scale": 2,
                },
            },
            {"name": "day", "type": {"type": "int", "logicalType": "date"}},
            {"name": "ts", "type": {"type": "long", "logicalType": "timestamp-micros"}},
        ],
    }
    row = {
        "id": 1,
        "note": None,
        "customer": {"name": "Kim"},
        "amount": Decimal("123.45"),
        "day": date(2024, 1, 1),
        "ts": datetime(2024, 1, 1, 1, 2, 3, 4444, tzinfo=timezone.utc),
    }
    buf = io.BytesIO()
    fastavro.writer(buf, schema, [] if empty else [row])
    return buf.getvalue(), row


def test_avro(tmp_path):
    data, row = avro_bytes()
    path = tmp_path / "a.avro"
    path.write_bytes(data)
    batch = engine.read_file(path)
    assert batch.to_pylist() == [row]
    assert batch["note"].type == pa.string()
    assert batch["amount"].type == pa.decimal128(12, 2)
    assert load(tmp_path, graph("*.avro")).to_pylist() == [row]
    path.write_bytes(data[:-1])
    with pytest.raises(Exception):
        engine.read_file(path)
    path.write_bytes(avro_bytes(True)[0])
    assert engine.read_file(path).schema == batch.schema


def test_orc(tmp_path):
    path = tmp_path / "a.orc"
    data = pa.table({"id": [1, 2], "item": ["우유", None]})
    orc.write_table(data, path)
    assert load(tmp_path, graph("*.orc")).to_pylist() == data.to_pylist()
    orc.write_table(data.slice(0, 0), path)
    assert len(engine.read_file(path)) == 0


@pytest.mark.parametrize(
    "ext,compress",
    [
        ("gz", gzip.compress),
        ("zst", zstandard.ZstdCompressor(write_checksum=True).compress),
        ("xz", lzma.compress),
        ("bz2", bz2.compress),
    ],
)
@pytest.mark.parametrize(
    "kind,raw",
    [
        ("csv", b"id\n1\n2\n"),
        ("json", b'[{"id":1},{"id":2}]'),
        ("jsonl", b'{"id":1}\n{"id":2}\n'),
    ],
)
def test_compressed(tmp_path, kind, raw, ext, compress):
    path = tmp_path / f"orders.{kind}.{ext}"
    buf = compress(raw)
    path.write_bytes(buf)
    doc = graph(path.name)
    assert load(tmp_path, doc)["id"].to_pylist() == [1, 2]
    for bad in [buf[:-1], buf[:-3] + bytes([buf[-3] ^ 255]) + buf[-2:], b""]:
        path.write_bytes(bad)
        assert not preview.verify(doc, tmp_path, tmp_path, 1)["ok"]
        with pytest.raises(ValueError, match="compressed"):
            engine.execute(doc, tmp_path)
    assert len(storage.catalog(tmp_path).load_table("sales.orders").snapshots()) == 1


@pytest.mark.parametrize("encoding", ["cp949", "euc-kr", "utf-8-sig", "utf-16"])
def test_encoding(tmp_path, encoding):
    path = tmp_path / "orders.csv.gz"
    path.write_bytes(gzip.compress("id;item\n1;우유\n2;주문\n".encode(encoding)))
    doc = graph(path.name, delimiter=";", encoding=encoding)
    assert load(tmp_path, doc)["item"].to_pylist() == ["우유", "주문"]


def test_header(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("1\t우유\n2\t주문\n")
    assert load(
        tmp_path, graph(path.name, delimiter="\t", header=False)
    ).column_names == ["f0", "f1"]
    path.write_text("id,name\n")
    assert engine.read_file(path).num_rows == 0
    path.write_bytes(b"")
    with pytest.raises(ValueError, match="a.csv"):
        engine.execute(graph(path.name), tmp_path)
    path.write_bytes(b"id\n\xff\n")
    with pytest.raises(ValueError, match="a.csv.*byte 3"):
        engine.execute(graph(path.name), tmp_path)


def test_settings(tmp_path):
    with pytest.raises(ValueError, match="CSV"):
        graph("a.orc", delimiter=";")
    with pytest.raises(ValueError, match="delimiter"):
        graph("a.csv", delimiter="::")
    (tmp_path / "a.csv.gz").write_bytes(gzip.compress(b"id\n1\n"))
    (tmp_path / "b.csv.gz").write_bytes(gzip.compress(b"customer\n2\n"))
    with pytest.raises(ValueError, match="b.csv.gz.*Columns"):
        engine.execute(graph("*.csv.gz"), tmp_path)


def test_job_and_editor_settings(tmp_path):
    from icebrewer import server

    data = "1\t우유\n2\t과일\n".encode("cp949")
    (tmp_path / "legacy.csv.zst").write_bytes(zstandard.ZstdCompressor().compress(data))
    path = tmp_path / "orders.yaml"
    path.write_text(
        'collect:\n  orders: {path: legacy.csv.zst, delimiter: "\\t", encoding: cp949, header: false}\nserve:\n  sales.orders: {from: orders, mode: append}\n'
    )
    opened = server.request(path, "open", {}, tmp_path)
    assert opened["steps"]["orders"]["delimiter"] == "\t"
    server.request(path, "save", opened, tmp_path)
    assert pipeline.read_pipeline(path)["steps"]["orders"]["header"] is False
    report = preview.run(tmp_path, "orders", 1)
    assert report["targets"]["sales.orders"]["preview"] == [{"f0": 1, "f1": "우유"}]
    assert jobs.run(tmp_path, "orders")["steps"]["publish"]["committed"] == 2


def test_bom_and_header_only_glob(tmp_path):
    (tmp_path / "a.csv").write_text("id,item\n", encoding="utf-8-sig")
    (tmp_path / "b.csv").write_text("id,item\n1,우유\n", encoding="utf-8-sig")
    assert load(tmp_path, graph("*.csv")).to_pylist() == [{"id": 1, "item": "우유"}]


@pytest.mark.parametrize("ext", ["avro", "orc", "csv", "jsonl.gz", "json.zst"])
def test_empty_binary_or_text(tmp_path, ext):
    path = tmp_path / ("orders." + ext)
    path.write_bytes(b"")
    with pytest.raises(ValueError, match="orders[.]"):
        engine.execute(graph(path.name), tmp_path)
    assert not storage.catalog(tmp_path).table_exists("sales.orders")


def test_uninstalled_readers(tmp_path, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "fastavro", None)
    monkeypatch.setitem(sys.modules, "botocore.session", None)
    (tmp_path / "a.avro").touch()
    for path, extra in [("a.avro", "avro"), ("s3://orders/a.csv", "s3")]:
        with pytest.raises(ValueError) as e:
            engine.execute(graph(path), tmp_path)
        assert f"icebrewer[{extra}]" in str(e.value)


def test_orc_timestamp_precision(tmp_path):
    path = tmp_path / "orders.orc"
    data = pa.table({"id": [1], "placed": [datetime(2024, 1, 1, 12, 34, 56, 123456)]})
    orc.write_table(data, path)
    assert load(tmp_path, graph(path.name)).to_pylist() == data.to_pylist()
    orc.write_table(
        pa.table({"id": [2], "placed": pa.array([1234], type=pa.timestamp("ns"))}), path
    )
    with pytest.raises(ValueError, match="placed.*finer than a microsecond"):
        engine.execute(graph(path.name), tmp_path)
