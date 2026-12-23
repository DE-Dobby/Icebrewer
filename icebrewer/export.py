"""Manual, snapshot-pinned exports. Only the CLI accepts filesystem paths."""

import base64
import gzip
import json
import math
import os
from contextlib import ExitStack
from datetime import date, time
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

import pyarrow as pa
from pyarrow import csv, parquet

from . import memory, preview, storage

FORMATS = (".parquet", ".csv", ".csv.gz", ".jsonl")


def json_value(value):
    if isinstance(value, (date, time)):
        return value.isoformat()
    if (
        isinstance(value, (Decimal, UUID))
        or isinstance(value, float)
        and not math.isfinite(value)
    ):
        return str(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, dict):
        return {k: json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(v) for v in value]
    return value


def write_batches(stream, output, ext, excel):
    schema = stream.schema
    total = 0
    with ExitStack() as stack:
        if ext == ".parquet":
            writer = stack.enter_context(parquet.ParquetWriter(output, schema))
        elif ext in (".csv", ".csv.gz"):
            unsupported = [
                f.name
                for f in schema
                if pa.types.is_nested(f.type)
                or pa.types.is_binary(f.type)
                or pa.types.is_large_binary(f.type)
                or pa.types.is_fixed_size_binary(f.type)
                or pa.types.is_binary_view(f.type)
                or isinstance(f.type, pa.BaseExtensionType)
            ]
            if unsupported:
                raise ValueError(
                    f"CSV cannot represent columns {', '.join(unsupported)}. Use Parquet or JSONL."
                )
            if ext == ".csv.gz":
                output = stack.enter_context(
                    gzip.GzipFile(filename="", mode="wb", fileobj=output)
                )
            if excel:
                output.write(b"\xef\xbb\xbf")
            writer = stack.enter_context(csv.CSVWriter(output, schema))
        for batch in stream:
            memory.check()
            if ext == ".jsonl":
                # Bound Python object expansion independently of the Arrow batch size.
                for start in range(0, len(batch), 256):
                    for row in batch.slice(start, 256).to_pylist():
                        line = json.dumps(
                            json_value(row), ensure_ascii=False, allow_nan=False
                        )
                        output.write((line + "\n").encode("utf-8"))
                    memory.check()
            else:
                writer.write_batch(batch)
            total += len(batch)
            memory.check()
    return total


def write(root, name, output, ext, snapshot=None, excel=False):
    storage.name(name)
    if ext not in FORMATS:
        raise ValueError("Expected .parquet, .csv, .csv.gz or .jsonl")
    if excel and ext not in (".csv", ".csv.gz"):
        raise ValueError("--excel requires CSV")
    with memory.monitor(root) as meter:
        memory.step(name)
        cat = preview.readonly(root)
        if not cat or not cat.table_exists(name):
            raise ValueError(f"Missing table {name}")
        table = cat.load_table(name)
        pin = table.metadata.current_snapshot_id
        if snapshot is not None:
            if not str(snapshot).isdecimal() or not any(
                s and str(s.snapshot_id) == str(snapshot)
                for s in storage.published(table)
            ):
                raise ValueError(f"Unknown snapshot: {snapshot}")
            pin = int(snapshot)
        with table.scan(snapshot_id=pin).to_arrow_batch_reader() as stream:
            rows = write_batches(stream, output, ext, excel)
        output.flush()
        memory.check()
        return {
            "table": name,
            "snapshot": str(pin) if pin is not None else None,
            "rows": rows,
            "memory": meter.report(),
        }


def export_file(root, name, file, *, snapshot=None, overwrite=False, excel=False):
    path = Path(file)
    ext = next((s for s in FORMATS if path.name.lower().endswith(s)), None)
    if not overwrite and os.path.lexists(path):
        raise FileExistsError(
            f"File already exists: {path}. Use --overwrite to replace it."
        )
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            result = write(root, name, output, ext, snapshot, excel)
            output.close()
            if overwrite:
                os.replace(temporary, path)
            else:
                # Atomic no-clobber publication, including a concurrent file creation.
                os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return dict(result, file=str(path))
