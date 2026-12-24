"""Use the Avro writer schema even for empty files and all-null columns."""

import re
import zlib
from contextlib import contextmanager
from itertools import islice
from uuid import UUID

import pyarrow as pa

from . import memory

TIMESTAMPS = tuple(
    f"{zone}timestamp-{unit}"
    for zone in ("", "local-")
    for unit in ("millis", "micros", "nanos")
)
# What Python says where fastavro makes a date of a number beyond its years.
FAR_DATE = re.compile(
    r"date value out of range|^year |^ordinal must be|"
    r"^signed integer is (greater|less) than|too large to convert to C int$"
)


def read_avro(stream, limit):
    try:
        from fastavro import read, reader
    except ImportError:
        raise ValueError("Install icebrewer[avro] to read Avro files") from None
    # fastavro knows a UUID as text only; the specification also as 16 bytes.
    read.LOGICAL_READERS.setdefault("fixed-uuid", fixed_uuid)
    check_snappy(read.BLOCK_READERS)
    with readable():
        records = reader(stream)
    top = records.writer_schema
    kind = top["type"] if isinstance(top, dict) else top
    if kind != "record":
        raise ValueError(
            f"This Avro file holds {'union' if isinstance(kind, list) else kind} "
            "values, not records. Write records with named fields"
        )
    schema = pa.schema(convert(top, {}))
    records = islice(records, limit)
    batches = []
    while True:
        with readable():
            rows = list(islice(records, 8192))
        if not rows:
            break
        memory.check()
        rows = [spelled(row) for row in rows]
        batches.append(pa.RecordBatch.from_pylist(rows, schema=schema))
        del rows
        memory.check()
    return pa.Table.from_batches(batches, schema=schema)


def check_snappy(blocks):
    """fastavro reads past the CRC32 which ends each snappy block, so that a
    damaged block can give other values without a word."""
    plain = blocks["snappy"]
    if getattr(plain, "checked", False):
        return

    def checked(stream):
        block = plain(stream)
        end = stream.tell()
        stream.seek(end - 4)
        if zlib.crc32(block.getvalue()) != int.from_bytes(stream.read(4), "big"):
            raise ValueError("snappy_checksum")  # readable() says it.
        return block

    checked.checked = True
    blocks["snappy"] = checked


@contextmanager
def readable():
    """Say what is wrong where fastavro fails on the file."""
    try:
        yield
    except Exception as exc:
        missing = re.match(r"(\w+) codec is supported but .*'(\w+)'", str(exc))
        if missing:
            codec, package = missing.groups()
            raise ValueError(
                f"This Avro file is compressed with {codec}, which needs the "
                f"{package} package. Add it where Icebrewer is installed, "
                "or write the file with deflate"
            ) from None
        if FAR_DATE.search(str(exc)):
            raise ValueError(
                "This Avro file has a date or time before year 1 or after 9999. "
                "Correct the value, or write the column as text or a plain number"
            ) from None
        raise ValueError(
            "Cannot read this Avro file, which may be damaged or cut off. "
            "Write it again"
        ) from None


def spelled(value):
    """fastavro makes a UUID object of the logical type, which is text here."""
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {k: spelled(v) for k, v in value.items()}
    if isinstance(value, list):
        return [spelled(v) for v in value]
    return value


def unsupported(kind, column):
    return ValueError(
        f"Unsupported Avro type {kind} in column {column}. "
        "Write that column with another type"
    )


def fixed_uuid(data, *schemas):
    return UUID(bytes=data) if len(data) == 16 else data


def convert(spec, names, column=None):
    """The Arrow type of a schema, inside the named column of the file."""
    if isinstance(spec, list):
        variants = [x for x in spec if x != "null"]
        if len(variants) != 1:
            raise ValueError(
                f"Column {column} has an Avro union of several types. "
                "Write it with one type and null"
            )
        return convert(variants[0], names, column)
    if isinstance(spec, str):
        if spec in names:
            return names[spec]
        primitives = {
            "boolean": pa.bool_(),
            "int": pa.int32(),
            "long": pa.int64(),
            "float": pa.float32(),
            "double": pa.float64(),
            "bytes": pa.binary(),
            "string": pa.string(),
            "null": pa.null(),
        }
        if spec not in primitives:
            raise unsupported(spec, column)
        return primitives[spec]
    kind = spec["type"]
    logical = spec.get("logicalType")
    # A logical type which is unknown, or on a type it is not made for, is read
    # as the underlying type, as the specification says.
    if logical == "decimal" and kind in ("bytes", "fixed"):
        if spec["precision"] > 38:
            raise unsupported(f"decimal with {spec['precision']} digits", column)
        result = pa.decimal128(spec["precision"], spec.get("scale", 0))
    elif (logical, kind) == ("date", "int"):
        result = pa.date32()
    elif kind == "long" and logical in TIMESTAMPS:
        # Nanoseconds are narrowed to microseconds with those of other formats.
        unit = "ns" if logical.endswith("nanos") else "us"
        zone = None if logical.startswith("local") else "UTC"
        result = pa.timestamp(unit, tz=zone)
    elif (logical, kind) in (("time-millis", "int"), ("time-micros", "long")):
        result = pa.time64("us")
    elif logical == "uuid" and (kind == "string" or spec.get("size") == 16):
        result = pa.string()
    elif (logical, kind) in (("duration", "fixed"), ("big-decimal", "bytes")):
        raise unsupported(logical, column)
    elif kind == "record":
        result = pa.struct(
            [
                pa.field(f["name"], convert(f["type"], names, column or f["name"]))
                for f in spec["fields"]
            ]
        )
    elif kind == "array":
        result = pa.list_(convert(spec["items"], names, column))
    elif kind == "map":
        result = pa.map_(pa.string(), convert(spec["values"], names, column))
    elif kind == "enum":
        result = pa.string()
    elif kind == "fixed":
        result = pa.binary(spec["size"])
    else:
        return convert(kind, names, column)
    if "name" in spec:
        names[spec["name"]] = result
    return result
