"""Use the Avro writer schema even for empty files and all-null columns."""

from itertools import islice

import pyarrow as pa

from . import memory


def read_avro(stream, limit):
    try:
        from fastavro import reader
    except ImportError:
        raise ValueError("Install icebrewer[avro] to read Avro files") from None
    records = reader(stream)
    names = {}
    fields = convert(records.writer_schema, names)
    schema = pa.schema(fields)
    records = islice(records, limit)
    batches = []
    while rows := list(islice(records, 8192)):
        memory.check()
        batches.append(pa.RecordBatch.from_pylist(rows, schema=schema))
        del rows
        memory.check()
    return pa.Table.from_batches(batches, schema=schema)


def convert(spec, names):
    if isinstance(spec, list):
        variants = [x for x in spec if x != "null"]
        if len(variants) != 1:
            raise ValueError("Expected an Avro union with one non-null type")
        return convert(variants[0], names)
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
            raise ValueError(f"Unsupported Avro type {spec}")
        return primitives[spec]
    kind = spec["type"]
    logical = spec.get("logicalType")
    if logical == "decimal":
        result = pa.decimal128(spec["precision"], spec.get("scale", 0))
    elif logical == "date":
        result = pa.date32()
    elif logical in (
        "timestamp-millis",
        "timestamp-micros",
        "local-timestamp-millis",
        "local-timestamp-micros",
    ):
        result = pa.timestamp("us", tz=None if logical.startswith("local") else "UTC")
    elif logical in ("time-millis", "time-micros"):
        result = pa.time64("us")
    elif logical:
        raise ValueError(f"Unsupported Avro type {logical}")
    elif kind == "record":
        result = pa.struct(
            [pa.field(f["name"], convert(f["type"], names)) for f in spec["fields"]]
        )
    elif kind == "array":
        result = pa.list_(convert(spec["items"], names))
    elif kind == "map":
        result = pa.map_(pa.string(), convert(spec["values"], names))
    elif kind == "enum":
        result = pa.string()
    elif kind == "fixed":
        result = pa.binary(spec["size"])
    else:
        return convert(kind, names)
    if "name" in spec:
        names[spec["name"]] = result
    return result
