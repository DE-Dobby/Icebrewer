"""``mode: replace_from``: remove the rows from a value on and add the new ones,
in one commit. The value comes from the collect step, never from the rows."""

import itertools
import re
from datetime import date, datetime, timedelta, timezone

import pyarrow as pa
import pyarrow.compute as pc
from pyiceberg.conversions import from_bytes
from pyiceberg.expressions import AlwaysTrue, GreaterThanOrEqual
from pyiceberg.io.pyarrow import ArrowScan, _dataframe_to_data_files, schema_to_pyarrow

from . import memory
from .replace_day import conform
from .upsert import drop_dead_manifests

UNSAVED = "Nothing was saved"
EPOCH = date(1970, 1, 1)
# How far back ReplaceFrom may lie where a job says nothing.
NUMBERS, TIMES = 1000, "7d"
NEEDS = (
    "{table}: yield ReplaceFrom(value) before the rows, as the table uses "
    "replace_from"
)


def max_back(value):
    """``max_back`` as a number of the column, or as a timedelta."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str) and (found := re.fullmatch(r"(\d+) ?([dh])", value)):
        unit = "days" if found[2] == "d" else "hours"
        return timedelta(**{unit: int(found[1])})
    raise ValueError("max_back must be a whole number, or a time such as 7d or 12h")


def kind(dtype, column):
    if pa.types.is_integer(dtype):
        return "number"
    if pa.types.is_date(dtype):
        return "date"
    if pa.types.is_timestamp(dtype):
        return "time"
    raise ValueError(
        f"replace_from column {column} is {dtype}, not a whole number, date or "
        f"timestamp. {UNSAVED}"
    )


def scalar(value, dtype, column):
    """``ReplaceFrom(value)`` as the column types it."""
    sort = kind(dtype, column)
    try:
        if sort == "number" and type(value) is int:
            return pa.scalar(value, dtype)
        if sort == "date" and type(value) is date:
            return pa.scalar(value, dtype)
        if sort == "time" and isinstance(value, datetime):
            if (value.tzinfo is None) == (dtype.tz is None):
                return pa.scalar(value, dtype)
    except (pa.ArrowInvalid, OverflowError):
        pass
    raise ValueError(
        f"ReplaceFrom({value}) does not fit column {column}, which is {dtype}. "
        f"{UNSAVED}"
    )


def check_rows(table_name, column, value, data):
    """Refuse rows which the next replacement would not find."""
    if column not in data.column_names:
        raise ValueError(f"replace_from column {column} does not reach the table")
    if not len(data):
        return
    found = scalar(value, data.schema.field(column).type, column)
    values = data[column]
    bad = values.null_count + (pc.sum(pc.less(values, found)).as_py() or 0)
    if bad:
        raise ValueError(
            f"{bad} rows of {table_name} are below ReplaceFrom({value}) or have "
            f"no {column}. {UNSAVED}"
        )


def newest(table, column, tasks, lowest=False):
    """The highest value of the column in the table, or the lowest, from the
    file bounds."""
    field = table.schema().find_field(column)
    best = None
    for task in tasks:
        bounds = task.file.lower_bounds if lowest else task.file.upper_bounds
        raw = (bounds or {}).get(field.field_id)
        if raw is None:
            # A file without statistics. Read its column.
            found = (pc.min if lowest else pc.max)(
                ArrowScan(
                    table.metadata,
                    table.io,
                    table.schema().select(column),
                    AlwaysTrue(),
                ).to_table([task])[column]
            ).as_py()
        else:
            found = from_bytes(field.field_type, raw)
            sort = str(field.field_type)
            if sort == "date":
                found = EPOCH + timedelta(days=found)
            elif sort.startswith("timestamp"):
                found = datetime(1970, 1, 1) + timedelta(microseconds=found)
                if sort.startswith("timestamptz"):
                    found = found.replace(tzinfo=timezone.utc)
        if found is not None and (
            best is None or (found < best if lowest else found > best)
        ):
            best = found
    return best


def _ends(*found):
    """The lowest and highest of what is there."""
    values = [v for v in found if v is not None]
    return (min(values), max(values)) if values else (None, None)


def _distinct(values):
    return pc.count_distinct(values).as_py()


def _filter(table, column, value):
    text = value.isoformat() if isinstance(value, date) else value
    return GreaterThanOrEqual(column, text)


def reaching(table, column, value):
    """The files which may hold a row from ``value`` on."""
    return list(table.scan(row_filter=_filter(table, column, value)).plan_files())


def anything(table, column, value):
    """Whether a ReplaceFrom alone would remove rows."""
    schema = schema_to_pyarrow(table.schema(), include_field_ids=False)
    found = scalar(value, schema.field(column).type, column)
    reader = ArrowScan(
        table.metadata, table.io, table.schema().select(column), AlwaysTrue()
    )
    return any(
        pc.sum(pc.greater_equal(reader.to_table([task])[column].cast(found.type), found))
        .as_py()
        for task in reaching(table, column, value)
    )


def brake(table_name, column, value, highest, limit):
    if highest is None or limit is None:
        return
    if isinstance(limit, str):
        limit = max_back(limit)
    if isinstance(value, datetime) or type(value) is date:
        if not isinstance(limit, timedelta):
            raise ValueError("max_back must be a time such as 7d for this column")
    elif isinstance(limit, timedelta):
        raise ValueError("max_back must be a whole number for this column")
    if highest - value > limit:
        raise ValueError(
            f"ReplaceFrom({value}) lies further below the newest {column} of "
            f"{table_name} ({highest}) than max_back allows. {UNSAVED}. If this is "
            "right, raise max_back"
        )


class Plan:
    """Which files to drop, and the surviving and new rows to write."""

    def __init__(
        self, remove, survivors, incoming, removed, highest, above, ends, distinct
    ):
        self.remove, self.survivors, self.incoming = remove, survivors, incoming
        self.counts = dict(added=len(incoming), updated=0, deleted=removed)
        self.highest, self.above = highest, above
        # Of the column: the ends in the table after, and how many values go,
        # come, and come above what was there.
        self.ends, self.distinct = ends, distinct

    def stage(self, table, tx, branch, props, arrange):
        if not self.remove:
            tx.append(
                arrange(tx.table_metadata, self.incoming),
                branch=branch,
                snapshot_properties=props,
            )
            return
        with tx.update_snapshot(
            branch=branch, snapshot_properties=props
        ).overwrite() as op:
            drop_dead_manifests(op)
            for file in self.remove:
                op.delete_data_file(file)
            # One counter for both, or the second file takes the name of the
            # first and overwrites it.
            counter = itertools.count()
            for part in (*self.survivors, self.incoming):
                if not len(part):
                    continue
                for file in _dataframe_to_data_files(
                    table_metadata=tx.table_metadata,
                    io=table.io,
                    df=arrange(tx.table_metadata, part),
                    write_uuid=op.commit_uuid,
                    counter=counter,
                ):
                    op.append_data_file(file)


def _ordered(text):
    """A value as an account writes it, to be compared."""
    try:
        return int(text)
    except ValueError:
        return datetime.fromisoformat(text)


def _typed(text, dtype):
    """A value as an account writes it, as the column types it."""
    sort = kind(dtype, "")
    read = {"number": int, "date": date.fromisoformat, "time": datetime.fromisoformat}
    return scalar(read[sort](text), dtype, "")


def joined(before, after):
    """The replacements of two rounds of a run as one, said against the table as
    it was before the first: rows which the run wrote and replaced again count
    once, and none of them among those which it removed."""
    if after["value"] is None:
        return dict(before, table_rows=after.get("table_rows"))
    # Below every value so far, a round takes rows from before the run as well
    # as all which the run wrote. Otherwise it takes only rows of the run.
    lower = before["value"] is None or _ordered(after["value"]) < _ordered(
        before["value"]
    )

    def net(old, new):
        if lower:
            return old["removed"] + new["removed"] - old["added"], new["added"]
        return old["removed"], old["added"] + new["added"] - new["removed"]

    removed, added = net(before, after)
    values_removed, values_added = net(before["distinct"], after["distinct"])
    new_table = before["highest_before"] is None
    return dict(
        after,
        value=after["value"] if lower else before["value"],
        highest_before=before["highest_before"],
        removed=removed,
        added=added,
        above=added if new_table else before["above"] + after["above"],
        distinct=dict(
            removed=values_removed,
            added=values_added,
            above=values_added
            if new_table
            else before["distinct"]["above"] + after["distinct"]["above"],
        ),
    )


def account(step, data, value, replaced):
    """What the report of a load says about its replacement."""
    highest = replaced.highest if replaced else None
    column = step["column"]
    if replaced:
        low, high = replaced.ends
        distinct = replaced.distinct
    else:
        # A table which this load makes.
        found = data[column] if column in data.column_names and len(data) else None
        ends = pc.min_max(found).as_py() if found is not None else {}
        low, high = ends.get("min"), ends.get("max")
        count = _distinct(found) if found is not None else 0
        distinct = dict(removed=0, added=count, above=count)
    return dict(
        lowest=None if low is None else str(low),
        highest=None if high is None else str(high),
        distinct=distinct,
        column=step["column"],
        value=None if value is None else str(value),
        removed=replaced.counts["deleted"] if replaced else 0,
        added=len(data),
        highest_before=None if highest is None else str(highest),
        above=replaced.above if replaced else len(data),
    )


def plan(table, step, incoming, value, from_start=False):
    column = step["column"]
    schema = schema_to_pyarrow(table.schema(), include_field_ids=False)
    if column not in schema.names:
        raise ValueError(f"The table has no replace_from column {column}. {UNSAVED}")
    found = scalar(value, schema.field(column).type, column)
    every = list(table.scan().plan_files())
    highest = newest(table, column, every)
    if not from_start:
        default = TIMES if not pa.types.is_integer(found.type) else NUMBERS
        brake(
            step["table"], column, value, highest, step.get("max_back", default)
        )
    reader = ArrowScan(table.metadata, table.io, table.schema(), AlwaysTrue())
    remove, survivors, removed, taken = [], [], 0, []
    for task in reaching(table, column, value):
        memory.check(extra_bytes=task.file.file_size_in_bytes)
        part = reader.to_table([task]).cast(schema)
        gone = pc.fill_null(pc.greater_equal(part[column], found), False)
        count = pc.sum(gone).as_py() or 0
        if count:
            removed += count
            taken.append(part[column].filter(gone))
            remove.append(task.file)
            survivors.append(part.filter(pc.invert(gone)))
    rows = conform(incoming, schema)
    new = rows[column]
    dtype = schema.field(column).type
    old = pa.chunked_array([c for t in taken for c in t.chunks], dtype)
    # New is what lies above the highest value of before the run. A later round
    # takes away again what an earlier one wrote above it.
    first = step.get("_highest_before")
    if first is not None:
        mark = _typed(first, dtype)
    else:
        mark = None if highest is None else pa.scalar(highest, dtype)
    higher, gone_higher = new, old.slice(0, 0)
    if mark is not None:
        higher = new.filter(pc.greater(new, mark))
        if first is not None:
            gone_higher = old.filter(pc.greater(old, mark))
    above = 0 if highest is None and first is None else len(higher) - len(gone_higher)
    gone = {file.file_path for file in remove}
    stay = [task for task in every if task.file.file_path not in gone]
    left = [newest(table, column, stay, True), newest(table, column, stay)]
    for part in (*(s[column] for s in survivors), new):
        if len(part):
            left += pc.min_max(part).as_py().values()
    distinct = dict(
        removed=_distinct(old),
        added=_distinct(new),
        above=_distinct(higher) - _distinct(gone_higher),
    )
    return Plan(
        remove, survivors, rows, removed, highest, above, _ends(*left), distinct
    )
