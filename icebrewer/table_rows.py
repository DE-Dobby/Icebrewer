"""Rows of one snapshot of a table, filtered and sorted over all of it.

It reads file by file and keeps only the first rows of the order, so that its
memory does not grow with the table. It stops at a limit of rows or of time, or
when the person says so, and says how much it read.
"""

import hashlib
import heapq
import re
import sys
import threading
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from datetime import time as time_of_day

import pyarrow as pa
import pyarrow.compute as pc
from pyiceberg.expressions import AlwaysTrue
from pyiceberg.io.pyarrow import ArrowScan

from . import catalog_browse, snapshots, storage

ROWS = 50
MAX_ROWS = 2_000_000
SECONDS = 8
# Rows of files which differ between two snapshots, compared value by value.
MAX_COMPARED = 200_000
SHOWN_DROPPED = 20
# What the text of a long cell ends with, and how long it then is.
CUT, SHOWN_LENGTH = "…", 80

_stops = {}
_lock = threading.Lock()

COMPARE = dict(
    eq=pc.equal, gt=pc.greater, ge=pc.greater_equal, lt=pc.less, le=pc.less_equal
)


class Unfit(ValueError):
    """A filter or an order which does not fit its column."""

    def __init__(self, column):
        self.column = column
        super().__init__(column)


def stop(root, request):
    with _lock:
        if event := _stops.get((str(root), request)):
            event.set()


def _mask(batch, one):
    name, op = one["column"], one["op"]
    if name not in batch.schema.names:
        raise Unfit(name)
    column = batch.column(name)
    if op == "null":
        return pc.is_null(column)
    if op == "notnull":
        return pc.is_valid(column)
    try:
        typed = str(one["value"])
        if op == "contains":
            found = _contains(column, typed)
        else:
            found = _compare(column, op, typed)
    except (pa.ArrowException, ArithmeticError, KeyError, ValueError, TypeError) as exc:
        raise Unfit(name) from exc
    return pc.fill_null(found, False)


def _is_text(dtype):
    return pa.types.is_string(dtype) or pa.types.is_large_string(dtype)


def _is_number(dtype):
    return (
        pa.types.is_integer(dtype)
        or pa.types.is_floating(dtype)
        or pa.types.is_decimal(dtype)
    )


def _whole_text(value):
    """A value as the page shows it, uncut."""
    return catalog_browse.text(value, limit=sys.maxsize)


def _shown(column):
    return pa.array([_whole_text(v) for v in column.to_pylist()], pa.string())


def _contains(column, typed):
    if _is_number(column.type):
        # A number is shown with its thousands marked.
        typed = typed.replace(",", "")
    if pa.types.is_timestamp(column.type):
        typed = re.sub(r"(\d{4}-\d\d-\d\d) (?=\d)", r"\1T", typed)
    plain = _is_text(column.type) or pa.types.is_integer(column.type)
    shown = column.cast(pa.string()) if plain else _shown(column)
    found = pc.match_substring(shown, typed, ignore_case=True)
    if typed.endswith(CUT) and _is_text(column.type):
        # Copied from a cell which shows the beginning of a longer text.
        found = pc.or_kleene(found, pc.starts_with(shown, typed[:-1]))
    return found


def _compare(column, op, typed):
    """``column <op> typed``, as values of the column's type."""
    dtype, compare = column.type, COMPARE[op]
    if _is_text(dtype):
        # Blanks are part of a text.
        return compare(column, pa.scalar(typed, dtype))
    typed = typed.strip()
    if _is_number(dtype):
        return compare(column, pa.scalar(typed.replace(",", "")).cast(dtype))
    if pa.types.is_boolean(dtype):
        return compare(column, pa.scalar(typed.lower()).cast(dtype))
    if pa.types.is_timestamp(dtype):
        return _moment(column, op, typed)
    if pa.types.is_date(dtype):
        return compare(column, pa.scalar(date.fromisoformat(typed), dtype))
    if pa.types.is_time(dtype):
        return compare(column, pa.scalar(time_of_day.fromisoformat(typed), dtype))
    # Bytes, lists and the like have no order here: only what is shown is known.
    if op != "eq":
        raise ValueError(op)
    return pc.equal(_shown(column), typed)


def _moment(column, op, typed):
    """A time of a timestamp column. A date means the whole day, and a time
    without an offset is one of the zone which the page shows: UTC."""
    zone = timezone.utc if column.type.tz else None
    if re.fullmatch(r"\d{4}-\d\d-\d\d", typed):
        first = datetime.combine(date.fromisoformat(typed), time_of_day(), zone)
        start = pa.scalar(first, column.type)
        end = pa.scalar(first + timedelta(days=1), column.type)
        if op == "eq":
            return pc.and_(pc.greater_equal(column, start), pc.less(column, end))
        if op in ("ge", "lt"):
            return COMPARE[op](column, start)
        return (pc.greater_equal if op == "gt" else pc.less)(column, end)
    moment = datetime.fromisoformat(typed)
    if zone and moment.tzinfo is None:
        moment = moment.replace(tzinfo=zone)
    elif not zone and moment.tzinfo:
        raise ValueError(typed)
    return COMPARE[op](column, pa.scalar(moment, column.type))


def _ordered(table, sort):
    name = sort["column"]
    if name not in table.schema.names:
        raise Unfit(name)
    order = "descending" if sort.get("desc") else "ascending"
    try:
        # Empty values come last, which is what Arrow does unless told otherwise.
        at = pc.sort_indices(table, sort_keys=[(name, order)])
    except pa.ArrowException as exc:
        raise Unfit(name) from exc
    return table.take(at[:ROWS])


def _cells(table):
    columns = [table.column(i).to_pylist() for i in range(table.num_columns)]
    return [[catalog_browse.text(v) for v in row] for row in zip(*columns)]


def _batches(table, snapshot):
    """One file at a time. PyIceberg's own reader of a whole scan asks for every
    file at once, and holds what arrived until it is taken."""
    scan = snapshots.scan(table, snapshot)
    reader = ArrowScan(table.metadata, table.io, scan.projection(), AlwaysTrue())
    for task in scan.plan_files():
        yield from reader.to_record_batches([task])


def read(root, table, snapshot, *, sort=None, filters=(), request=""):
    """The first ``ROWS`` rows which match, in the order asked for, and what of
    the table was read for them."""
    snapshot = storage.snapshot_id(table, snapshot)
    columns = [
        dict(name=f.name, type=str(f.field_type))
        for f in snapshots.schema(table, snapshot).fields
    ]
    answer = dict(
        columns=columns, values=[], snapshot=None, read=0, total=0, matched=0,
        complete=True, stopped=None,
    )
    if snapshot is None:
        return answer
    total = storage.stored_rows(table.snapshot_by_id(snapshot))
    answer.update(snapshot=str(snapshot), total=total)
    asked = bool(sort or filters)
    if not asked:
        found = snapshots.scan(table, snapshot, limit=ROWS).to_arrow()
        answer.update(
            values=_cells(found), read=found.num_rows, matched=None,
            complete=total is not None and total <= ROWS,
        )
        return answer
    event = threading.Event()
    key = str(root), request
    with _lock:
        _stops[key] = event
    best, seen, matched, why = None, 0, 0, None
    end = time.monotonic() + SECONDS
    try:
        for batch in _batches(table, snapshot):
            why = (
                "person" if event.is_set()
                else "time" if time.monotonic() > end
                else "rows" if seen >= MAX_ROWS
                else None
            )
            if why:
                break
            # A limit inside a file leaves the rest of it unread.
            cut = batch.num_rows > MAX_ROWS - seen
            batch = batch.slice(0, MAX_ROWS - seen)
            seen += batch.num_rows
            for one in filters:
                batch = batch.filter(_mask(batch, one))
            matched += batch.num_rows
            found = pa.Table.from_batches([batch])
            if best is not None:
                found = pa.concat_tables([best, found], promote_options="permissive")
            best = _ordered(found, sort) if sort else found.slice(0, ROWS)
            best = best.combine_chunks()
            if cut:
                why = "rows"
                break
    finally:
        with _lock:
            _stops.pop(key, None)
    # A limit reached with the last rows left nothing out.
    if total is not None and seen >= total:
        why = None
    answer.update(
        values=[] if best is None else _cells(best),
        read=seen,
        matched=matched,
        complete=why is None,
        stopped=why,
    )
    return answer


def _files(table, snapshot):
    return {
        (t.file.file_path, tuple(sorted(d.file_path for d in t.delete_files))): t
        for t in snapshots.scan(table, snapshot).plan_files()
    }


def dropped(table, snapshot):
    """The rows which are in the table now and were not at ``snapshot``: the
    files which differ are read, and equal rows are matched one to one."""
    snapshot = storage.snapshot_id(table, snapshot)
    current = table.metadata.current_snapshot_id
    now, then = _files(table, current), _files(table, snapshot)
    only_now = [now[k] for k in now.keys() - then.keys()]
    only_then = [then[k] for k in then.keys() - now.keys()]
    size = sum(t.file.record_count for t in only_now + only_then)
    if size > MAX_COMPARED:
        return dict(too_many=size)
    schema = table.schema()
    scan = ArrowScan(table.metadata, table.io, schema, AlwaysTrue())

    def rows(tasks):
        if not tasks:
            return []
        found = scan.to_table(tasks)
        return zip(*(column.to_pylist() for column in found.columns))

    # Whole values are matched, never the text which a cell has room for.
    left = Counter(_key(row) for row in rows(only_then))
    gone = []
    for row in rows(only_now):
        key = _key(row)
        if left[key]:
            left[key] -= 1
            continue
        gone.append(row)
    # In the order of the values, so that every table lists its rows alike.
    shown = heapq.nsmallest(SHOWN_DROPPED, gone, key=_order)
    values = [[catalog_browse.text(v) for v in row] for row in shown]
    types = [str(field.field_type) for field in schema.fields]
    return dict(
        columns=schema.column_names, types=types, values=values, count=len(gone)
    )


def _key(row):
    return hashlib.sha256(repr(row).encode("utf-8", "surrogatepass")).digest()


class _order:
    """Orders rows by their values, and those without an order by their text."""

    def __init__(self, row):
        self.row = row

    def __lt__(self, other):
        for a, b in zip(self.row, other.row):
            if a == b:
                continue
            if a is None or b is None:
                return b is None
            try:
                return a < b
            except TypeError:
                return repr(a) < repr(b)
        return False
