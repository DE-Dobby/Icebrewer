import io
from pathlib import Path

import fastavro
import pytest

from icebrewer import i18n
from icebrewer.avro import read_avro


def avro(schema, records, **options):
    stream = io.BytesIO()
    fastavro.writer(stream, schema, records, **options)
    stream.seek(0)
    return stream


def record(kind):
    return {"type": "record", "name": "r", "fields": [{"name": "a", "type": kind}]}


@pytest.mark.parametrize(
    "kind,value,expected",
    [
        ({"type": "string", "logicalType": "iso-date"}, "x", "x"),
        ({"type": "string", "logicalType": "date"}, "x", "x"),
        ({"type": "int", "logicalType": "timestamp-millis"}, 5, 5),
        ({"type": "long", "logicalType": "timestamp-nanos"}, 5000, 5),
        (
            {"type": "fixed", "name": "u", "size": 16, "logicalType": "uuid"},
            bytes(15) + b"\x05",
            "00000000-0000-0000-0000-000000000005",
        ),
    ],
)
def test_logical_types(kind, value, expected):
    column = read_avro(avro(record(kind), [{"a": value}]), None)["a"]
    if "nanos" in kind["logicalType"]:
        assert str(column.type) == "timestamp[ns, tz=UTC]"
        assert column.cast("int64")[0].as_py() == value
    else:
        assert column[0].as_py() == expected


@pytest.mark.parametrize(
    "kind,said",
    [
        ({"type": "fixed", "name": "d", "size": 12, "logicalType": "duration"}, "duration in column a"),
        ({"type": "bytes", "logicalType": "big-decimal"}, "big-decimal in column a"),
        ({"type": "bytes", "logicalType": "decimal", "precision": 40}, "40 digits in column a"),
        (["long", "string"], "Column a has an Avro union"),
    ],
)
def test_refused_types_name_the_column(kind, said):
    with pytest.raises(ValueError, match=said):
        read_avro(avro(record(kind), []), None)


@pytest.mark.parametrize(
    "schema,value",
    [
        ("string", "x"),
        ({"type": "array", "items": "int"}, [1]),
        (["null", record("int")], None),
    ],
)
def test_top_level_is_no_record(schema, value):
    with pytest.raises(ValueError, match="values, not records"):
        read_avro(avro(schema, [value]), None)


@pytest.mark.parametrize("length", [0, 30, -100])
def test_damaged_file(length):
    data = avro(record("long"), [{"a": i} for i in range(1000)]).getvalue()
    with pytest.raises(ValueError, match="damaged or cut off"):
        read_avro(io.BytesIO(data[:length]), None)


def test_missing_codec_package(monkeypatch):
    from fastavro import read

    def missing(stream):
        raise ValueError(
            "snappy codec is supported but you need to install one of the "
            "following libraries: ('cramjam',)"
        )

    monkeypatch.setitem(read.BLOCK_READERS, "snappy", missing)
    data = avro(record("long"), [{"a": 1}]).getvalue()
    data = data.replace(b"\x08null", b"\x0csnappy")
    with pytest.raises(ValueError, match="needs the cramjam package") as said:
        read_avro(io.BytesIO(data), None)
    korean = i18n.translate_error(str(said.value), "ko")
    assert "cramjam" in korean and "압축" in korean


def test_extra_reads_snappy():
    root = Path(__file__).parents[1]
    assert '"fastavro[snappy]>=1.10"' in (root / "pyproject.toml").read_text()


def test_snappy():
    pytest.importorskip("cramjam")
    rows = [{"a": f"account {i} " * 5} for i in range(20000)]
    data = avro(record("string"), rows, codec="snappy").getvalue()
    assert data.count(data[-16:]) > 3  # Several blocks.
    assert read_avro(io.BytesIO(data), None).to_pylist() == rows
    # The last four bytes of a block, before the marker, are its checksum.
    bad = bytearray(data)
    bad[-17] ^= 1
    with pytest.raises(ValueError, match="damaged or cut off"):
        read_avro(io.BytesIO(bytes(bad)), None)


@pytest.mark.parametrize(
    "logical,base,value",
    [
        ("date", "int", 2932897),
        ("date", "int", -719163),
        ("date", "int", 2**31 - 1),
        ("timestamp-millis", "long", 2**63 - 1),
        ("timestamp-millis", "long", -(2**63) + 1),
        ("timestamp-micros", "long", 253402300800000000),
        ("local-timestamp-millis", "long", -62135596800001),
        ("local-timestamp-micros", "long", 2**63 - 1),
    ],
)
def test_far_dates(logical, base, value):
    stream = avro(record({"type": base, "logicalType": logical}), [{"a": value}])
    with pytest.raises(ValueError, match="before year 1 or after 9999"):
        read_avro(stream, None)
