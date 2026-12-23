"""``mode: replace_date``: replace exactly one day of a table, in one commit."""

from datetime import timezone

import pyarrow as pa
import pyarrow.compute as pc
from pyiceberg.expressions import (
    AlwaysTrue,
    And,
    EqualTo,
    GreaterThanOrEqual,
    LessThan,
)
from pyiceberg.io.pyarrow import ArrowScan, schema_to_pyarrow

from . import memory, upsert
from .run_date import NEEDS_RULE, current

NOTHING = "Nothing was replaced"


def day():
    value = current()
    if not value:
        raise ValueError(f"mode: replace_date {NEEDS_RULE}")
    return value


def check_column(step, data, table=None):
    """The date column is there and holds dates, in the rows and in the table."""
    column = step["date_column"]
    if column not in data.column_names:
        raise ValueError(
            f"Unknown date_column {column}, available {', '.join(data.column_names)}"
        )
    dtype = data.schema.field(column).type
    if not (pa.types.is_date(dtype) or pa.types.is_timestamp(dtype)):
        raise ValueError(
            f"date_column {column} is {dtype}, not a date or timestamp. {NOTHING}"
        )
    if table is None:
        return
    fields = {f.name: f for f in table.schema().fields}
    if column not in fields:
        raise ValueError(f"The table has no date_column {column}. {NOTHING}")
    kind = str(fields[column].field_type)
    if kind != "date" and not kind.startswith("timestamp"):
        raise ValueError(
            f"date_column {column} is {kind} in the table, "
            f"not a date or timestamp. {NOTHING}"
        )


def mask(column):
    """True for the values on the bound day, never NULL."""
    value = day()
    if pa.types.is_date(column.type):
        found = pc.equal(column, pa.scalar(value.date, column.type))
    else:
        start, end = value.range(column.type.tz is not None)
        found = pc.and_(
            pc.greater_equal(column, pa.scalar(start, column.type)),
            pc.less(column, pa.scalar(end, column.type)),
        )
    return pc.fill_null(found, False)


def check_rows(step, data):
    """Refuse before writing: no rows, another day or no date at all."""
    column, value = step["date_column"], day()
    if not len(data):
        raise ValueError(f"No incoming rows for {value.date}. {NOTHING}")
    values = data[column]
    if values.null_count:
        raise ValueError(
            f"{values.null_count} incoming rows have no {column}. {NOTHING}"
        )
    outside = pc.invert(mask(values))
    count = pc.sum(outside).as_py()
    if count:
        example = values.filter(outside).slice(0, 1).cast(pa.string())[0].as_py()
        raise ValueError(
            f"{count} incoming rows are not on {value.date}, "
            f"for example {column} {example}. {NOTHING}"
        )


def row_filter(column, dtype):
    """The day as an Iceberg expression, to open only files which may hold it."""
    value = day()
    if str(dtype) == "date":
        return EqualTo(column, value.date.isoformat())
    zoned = str(dtype).startswith("timestamptz")
    start, end = (
        (t.astimezone(timezone.utc) if zoned else t).isoformat()
        for t in value.range(zoned)
    )
    return And(GreaterThanOrEqual(column, start), LessThan(column, end))


def day_files(table, column):
    """Each data file which may hold the day, with its rows."""
    schema = table.schema()
    expression = row_filter(column, schema.find_field(column).field_type)
    reader = ArrowScan(table.metadata, table.io, schema, AlwaysTrue())
    for task in table.scan(row_filter=expression).plan_files():
        memory.check(extra_bytes=task.file.file_size_in_bytes)
        yield task.file, reader.to_table([task])


def day_rows(table, column):
    """The rows the table holds for the day now."""
    schema = schema_to_pyarrow(table.schema(), include_field_ids=False)
    found = [schema.empty_table()]
    if table.current_snapshot():
        for _, part in day_files(table, column):
            part = part.cast(schema)
            found.append(part.filter(mask(part[column])))
    return pa.concat_tables(found)


def conform(data, schema):
    """Incoming rows as the table types them, so they can join surviving rows."""
    columns = [
        data[f.name].cast(f.type, safe=not pa.types.is_timestamp(f.type))
        if f.name in data.column_names
        else pa.nulls(len(data), type=f.type)
        for f in schema
    ]
    return pa.Table.from_arrays(columns, schema=schema)


def plan(table, step, incoming):
    """Which files to drop and what to write. Rows of other days are copied."""
    column = step["date_column"]
    remove, survivors, removed = [], [], 0
    schema = schema_to_pyarrow(table.schema(), include_field_ids=False)
    for file, part in day_files(table, column):
        part = part.cast(schema)
        found = mask(part[column])
        count = pc.sum(found).as_py() or 0
        if count:
            removed += count
            remove.append(file)
            survivors.append(part.filter(pc.invert(found)))
    write = (
        pa.concat_tables([*survivors, conform(incoming, schema)])
        if remove
        else incoming
    )
    counts = dict(added=len(incoming), updated=0, deleted=removed)
    return upsert.Plan(None, write, remove, counts, [])
