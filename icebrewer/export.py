"""Manual, snapshot-pinned exports. Only the CLI accepts filesystem paths."""

import base64
import errno
import gzip
import json
import math
import os
import stat
from contextlib import ExitStack
from datetime import date, time
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pyarrow as pa
from pyarrow import csv, parquet

from . import memory, preview, snapshots, storage

FORMATS = (".parquet", ".csv", ".csv.gz", ".jsonl")


class ExportMemoryError(memory.LimitExceeded):
    pass


def json_value(value):
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if (
        isinstance(value, UUID)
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


def plain_digits(column):
    """Arrow writes a small decimal as 1.00E-8."""
    return pa.array(
        [None if v is None else format(v, "f") for v in column.to_pylist()],
        pa.string(),
    )


def write_batches(stream, output, ext, excel):
    schema = stream.schema
    total = 0
    small = []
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
            # Only more than six places can bring out an exponent.
            small = [
                i
                for i, f in enumerate(schema)
                if pa.types.is_decimal(f.type) and f.type.scale > 6
            ]
            for i in small:
                schema = schema.set(i, schema.field(i).with_type(pa.string()))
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
                for i in small:
                    batch = batch.set_column(
                        i, schema.field(i), plain_digits(batch.column(i))
                    )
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
        with storage.reading(name, table):
            with snapshots.scan(table, pin).to_arrow_batch_reader() as stream:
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
    if path.is_dir():
        raise ValueError(f"Cannot export to {path}, a folder. Give a file name")
    if not path.parent.is_dir():
        raise ValueError(
            f"Cannot export to {path}: its folder does not exist. Create it first"
        )
    temporary = path.parent / f".{uuid4().hex}.tmp"
    try:
        # The user's usual permissions, which NamedTemporaryFile narrows.
        with open(temporary, "xb") as output:
            try:
                result = write(root, name, output, ext, snapshot, excel)
            except memory.LimitExceeded:
                # The advice for a job, to keep fewer rows earlier, has no place.
                raise ExportMemoryError(
                    f"The export of {name} reached the memory limit. No file was "
                    "written. Raise the limit with --memory"
                ) from None
        if overwrite:
            if path.is_file():
                os.chmod(temporary, stat.S_IMODE(path.stat().st_mode))
            os.replace(temporary, path)
        else:
            # Atomic no-clobber publication, including a concurrent file creation.
            try:
                os.link(temporary, path)
            except OSError as exc:
                # exFAT, FAT32 and some network shares have no hard links.
                if exc.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM):
                    raise
                with open(path, "xb"):  # Claims the name, replacing nothing.
                    pass
                try:
                    os.replace(temporary, path)
                except BaseException:
                    path.unlink(missing_ok=True)
                    raise
    except OSError as exc:
        if exc.errno not in (errno.EACCES, errno.EPERM, errno.EROFS, errno.ENOSPC):
            raise
        raise OSError(
            f"Cannot write {path}. Check the permissions and free space of its folder"
        ) from None
    finally:
        temporary.unlink(missing_ok=True)
    return dict(result, file=str(path))
