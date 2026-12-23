"""The run date (기준일자): the rule saved in a job and the day one run works on.

A job keeps ``run_date: {days_ago, timezone}``. A run fixes one date from it
and binds it while the job is read: ``{run_date}`` in file paths, ``$run_date``
in SQL, ``date_column`` of a database source and of a replace_date target.
"""

import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

import pyarrow as pa
import pyarrow.compute as pc

from . import memory
from .state import SettingsError

NAME = "run_date"
MAX_DAYS_AGO = 366
ZONE_CHANGED = (
    "The time zone of the run date changed after this run. "
    "Run from the start to use the new zone"
)
NEEDS_RULE = "needs run_date in the job. Add run_date: {days_ago: 1} to use it"


def zone(name):
    if (
        not isinstance(name, str)
        or name in ("localtime", "posixrules")
        or name not in available_timezones()
    ):
        raise ValueError(
            f"Unknown time zone {name}. Use an IANA name such as Asia/Seoul"
        )
    return ZoneInfo(name)


def parse(value):
    """The rule of a job, with the time zone filled in."""
    if not isinstance(value, dict) or not set(value) <= {"days_ago", "timezone"}:
        raise ValueError("run_date accepts days_ago and timezone")
    days = value.get("days_ago")
    if type(days) is bool or not isinstance(days, int) or not 0 <= days <= MAX_DAYS_AGO:
        raise ValueError(f"days_ago must be a whole number from 0 to {MAX_DAYS_AGO}")
    name = value.get("timezone", "UTC")
    zone(name)
    return {"days_ago": int(days), "timezone": str(name)}


def parse_date(value):
    """A chosen date, written YYYY-MM-DD."""
    try:
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", value):
            raise ValueError
        result = date.fromisoformat(value)
        # The day after must exist, for the half open range of timestamps.
        if not date(1, 1, 2) <= result < date.max:
            raise ValueError
    except ValueError:
        raise ValueError(f"Bad run date {value}. Write it as YYYY-MM-DD") from None
    return result


def today(rule, now=None):
    """The day a run starting now works on."""
    now = now or datetime.now(timezone.utc)
    return now.astimezone(zone(rule["timezone"])).date() - timedelta(rule["days_ago"])


@dataclass(frozen=True)
class Bound:
    date: date
    timezone: str

    def range(self, zoned):
        """``[start, end)`` of the day. Instants in UTC for a column with a zone,
        wall clock times for one without. A daylight saving day has 23 or 25 hours.
        """
        days = (self.date, self.date + timedelta(1))
        if not zoned:
            return tuple(datetime.combine(day, time()) for day in days)
        here = zone(self.timezone)
        return tuple(
            datetime.combine(day, time(), here).astimezone(timezone.utc) for day in days
        )


_bound = ContextVar("icebrewer_run_date", default=None)


def current():
    return _bound.get()


@contextmanager
def bound(rule, chosen=None, now=None):
    """Bind the day of one run. A job without a rule has none."""
    value = None
    if rule:
        day = parse_date(chosen) if isinstance(chosen, str) else chosen
        value = Bound(day or today(rule, now), rule["timezone"])
    elif chosen is not None:
        raise ValueError("The job has no run_date, so a date cannot be chosen")
    token = _bound.set(value)
    try:
        yield value
    finally:
        _bound.reset(token)


# File paths

PATH = re.compile(r"\{run_date(?::([^{}]*))?\}")
FORMAT = re.compile(r"(?:[^%/]|%[YymdjbBaAGVuU%])+")


def check_path(path):
    """Refuse a misspelled placeholder when the job is read, not when it runs."""
    for found in PATH.finditer(path):
        if found[1] is not None and not FORMAT.fullmatch(found[1]):
            raise ValueError(f"Bad date format in {found[0]}. Use one like %Y%m%d")


def fill_path(path):
    if not PATH.search(path):
        return path
    check_path(path)
    value = current()
    if not value:
        raise ValueError(f"{{run_date}} {NEEDS_RULE}")

    def written(found):
        if found[1] is None:
            return value.date.isoformat()
        # %Y drops leading zeros of early years on some systems.
        return value.date.strftime(found[1].replace("%Y", f"{value.date.year:04d}"))

    return PATH.sub(written, path)


# SQL


def _scanner(dialect):
    mysql = dialect == "mysql"
    quoted = r"(?:\\.|[^\\{0}]|{0}{0})*" if mysql else r"(?:[^{0}]|{0}{0})*"
    parts = [
        r"(?<!\w)[Ee]'(?:\\.|[^\\']|'')*'",
        "'" + quoted.format("'") + "'",
        '"' + quoted.format('"') + '"',
        r"`(?:[^`]|``)*`",
        r"--(?=\s|$)[^\n]*" if mysql else r"--[^\n]*",
        r"#[^\n]*" if mysql else None,
        r"/\*.*?\*/",
        None if mysql else r"(?<![\w$])\$(?P<tag>(?:[A-Za-z_]\w*)?)\$.*?\$(?P=tag)\$",
        r"(?P<param>(?<![\w$])\$run_date(?!\w))",
        r"\w+|.",
    ]
    return re.compile("|".join(p for p in parts if p), re.S)


SCANNERS = {name: _scanner(name) for name in ("datafusion", "postgres", "mysql")}


def spans(sql, dialect="datafusion"):
    """Where ``$run_date`` stands as a value, not inside quotes or comments."""
    if "$run_date" not in sql:
        return []
    return [
        found.span()
        for found in SCANNERS[dialect].finditer(sql)
        if found.lastgroup == "param"
    ]


def replaced(sql, text, dialect="datafusion"):
    for start, end in reversed(spans(sql, dialect)):
        sql = sql[:start] + text + sql[end:]
    return sql


def uses(sql):
    return isinstance(sql, str) and bool(spans(sql))


# The shapes of a date which the screen writes: the day, the first of its month,
# each with or without whole days.
_DATE = (
    r"(?:CAST\s*\(\s*\$run_date\s+AS\s+DATE\s*\)"
    r"|CAST\s*\(\s*date_trunc\s*\(\s*'month'\s*,\s*\$run_date\s*\)\s*AS\s+DATE\s*\)"
    r"|\$run_date(?:\s*::\s*DATE\b)?)"
    r"(?:\s*[+-]\s*INTERVAL\s*'\s*\d+\s*days?\s*')?"
)
_NAME = r'(?:"[^"]+"|\b[A-Za-z_]\w*)'
_COLUMN = rf"(?:{_NAME}\s*\.\s*)?(?P<col>{_NAME})"
_TRUNC = rf"date_trunc\s*\(\s*'day'\s*,\s*{_COLUMN}\s*\)"
# A column, or the day of one.
_SIDES = (
    ("day", rf"CAST\s*\(\s*{_TRUNC}\s*AS\s+DATE\s*\)"),
    ("day", rf"CAST\s*\(\s*{_COLUMN}\s+AS\s+DATE\s*\)"),
    ("day", rf"{_TRUNC}(?:\s*::\s*DATE\b)?"),
    ("day", rf"{_COLUMN}\s*::\s*DATE\b"),
    ("plain", _COLUMN),
)
_OP = r"(?P<op><=|>=|<>|!=|=|<|>)"
_REVERSED = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}
_COMPARISONS = tuple(
    (form, re.compile("(?i)" + pattern))
    for form, side in _SIDES
    for pattern in (
        rf"{side}\s*{_OP}\s*(?P<a>{_DATE})",
        rf"(?P<a>{_DATE})\s*{_OP}\s*{side}",
        rf"{side}(?P<not>\s+NOT)?\s+BETWEEN\s+(?P<a>{_DATE})\s+AND\s+(?P<b>{_DATE})",
    )
)
_tables = ContextVar("run_date_tables", default=None)


@contextmanager
def reading(tables):
    """The inputs of a step, while its SQL runs.

    Yields a list which gets an entry for each query whose use of the date
    could not be proven to keep the job's day.
    """
    doubts = []
    token = _tables.set((tables, doubts))
    try:
        yield doubts
    finally:
        _tables.reset(token)


def _day(text):
    """The day a date expression of ``_DATE`` names."""
    day = current().date
    if "date_trunc" in text.lower():
        day = day.replace(day=1)
    if days := re.search(r"(?i)([+-])\s*INTERVAL\s*'\s*(\d+)", text):
        day += timedelta(int(days[1] + days[2]))
    return day


def exact(query):
    """Compare instants with the job's midnights, where that says the same.

    Return the query, the values to bind, and whether anything else of the run
    date may meet an instant in it.
    """
    from .run_date_use import analyse

    found = spans(query)
    tables = _tables.get()
    if not found or not tables or not _zoned_columns(tables[0]):
        return query, {}, False
    columns, safe = analyse(query, found, tables[0])
    values = {}

    def instant(day):
        value = current()
        name = f"{NAME}_{day:%Y%m%d}"
        start = Bound(day, value.timezone).range(True)[0]
        values[name] = pa.scalar(start, pa.timestamp("us", value.timezone))
        return "$" + name

    edits, taken = [], set()
    for form, pattern in _COMPARISONS:
        position = 0
        while match := pattern.search(query, position):
            position = match.start() + 1
            start = match.start("col")
            if start in taken or columns.get(start) != form:
                continue
            taken.add(start)
            name = match.group(0)
            column = query[start : match.end("col")]
            if qualifier := re.search(rf"({_NAME})\s*\.\s*$", query[:start]):
                column = f"{qualifier[1]}.{column}"
            a = _day(match["a"])
            later = timedelta(1) if form == "day" else timedelta(0)
            if "b" in match.groupdict():
                b = _day(match["b"])
                if form == "day":
                    text = f"({column} >= {instant(a)} AND {column} < {instant(b + later)})"
                    if match["not"]:
                        text = f"(NOT {text})"
                else:
                    word = "NOT BETWEEN" if match["not"] else "BETWEEN"
                    text = f"({column} {word} {instant(a)} AND {instant(b)})"
            else:
                op = match["op"]
                if match.start("a") < start:
                    op = _REVERSED.get(op, op)
                if form == "plain":
                    text = f"({column} {op} {instant(a)})"
                elif op == "=":
                    text = f"({column} >= {instant(a)} AND {column} < {instant(a + later)})"
                elif op in ("<>", "!="):
                    text = (
                        f"({column} < {instant(a)} OR {column} >= {instant(a + later)})"
                    )
                else:
                    day = a + later if op in ("<=", ">") else a
                    op = {"<=": "<", ">": ">="}.get(op, op)
                    text = f"({column} {op} {instant(day)})"
            edits.append((match.start(), match.end(), text, name))
    done = len(query) + 1
    for start, end, text, _ in sorted(edits, reverse=True):
        if end > done:  # Two readings of the same text.
            return query, {}, True
        query = query[:start] + text + query[end:]
        done = start
    return query, values, not safe or len(taken) < len(columns)


def plan(ctx, query, **kwargs):
    """``ctx.sql`` with ``$run_date`` bound by DataFusion as a DATE value.

    A placeholder which meets a timestamp is read as that day's 00:00.
    DataFusion would otherwise compare a date with a zoned timestamp at
    midnight UTC, and drop the hours of ``$run_date + INTERVAL '23 hours'``.
    The others say that they are dates: DataFusion types a SELECT list before
    it binds, and would read ``$run_date + INTERVAL '1 day'`` there as an
    interval. The value is never written into the text.
    """
    if spans(query) and not current():
        raise ValueError(f"$run_date {NEEDS_RULE}")
    query, values, doubt = exact(query)
    if doubt:
        _tables.get()[1].append(query)
    if values:
        kwargs["param_values"] = values
    found = _without_date_casts(query, spans(query))
    if found:
        value = current()
        stamped = _meet_timestamps(ctx, query, found)
        for i, (start, end) in reversed(list(enumerate(found))):
            text = "CAST($run_date AS DATE)"
            if i in stamped:
                text = f"CAST({text} AS TIMESTAMP)"
            query = query[:start] + text + query[end:]
        values[NAME] = pa.scalar(value.date, pa.date32())
        kwargs["param_values"] = values
    return ctx.sql(query, **kwargs)


def _without_date_casts(query, found):
    """Widen each place over a cast to DATE, which changes nothing."""
    result = []
    for start, end in found:
        before = re.search(r"(?i)\bCAST\s*\(\s*$", query[:start])
        after = re.match(r"(?i)\s+AS\s+DATE\s*\)", query[end:])
        if before and after:
            start, end = before.start(), end + after.end()
        elif short := re.match(r"(?i)\s*::\s*DATE\b", query[end:]):
            end += short.end()
        result.append((start, end))
    return result


def _meet_timestamps(ctx, query, found):
    """Which placeholders DataFusion would turn into a timestamp.

    Plan once with a different marker date in each place, and look for the
    markers the analyzer casts to a timestamp.
    """
    from .safe_sql import analyzer

    markers = {
        f"{NAME}_{i}": date(3000, 1, 1) + timedelta(i) for i in range(len(found))
    }
    for i, (start, end) in reversed(list(enumerate(found))):
        query = f"{query[:start]}CAST(${NAME}_{i} AS DATE){query[end:]}"
    values = {name: pa.scalar(day, pa.date32()) for name, day in markers.items()}
    try:
        probe = ctx.sql(query, param_values=values).logical_plan()
        text = (
            analyzer()
            .create_dataframe_from_logical_plan(probe)
            .optimized_logical_plan()
            .display_indent()
        )
    except Exception:
        return set()  # The real plan reports what is wrong.
    casts = list(_casts(text))
    return {
        i
        for i, day in enumerate(markers.values())
        if any(f'Date32("{day}")' in inner for inner in casts)
    }


def _casts(text):
    """The insides of the casts to a timestamp in a printed plan."""
    tokens = list(re.finditer(r'"(?:[^"\\]|\\.)*"|CAST\(|\(|\)', text))
    opened = []
    for token in tokens:
        if token[0].endswith("("):
            opened.append(token)
        elif token[0] == ")" and opened:
            start = opened.pop()
            if start[0] == "CAST(":
                inner = text[start.end() : token.start()]
                if re.search(r" AS Timestamp\([^()]*\)$", inner):
                    yield inner


UTC_NAMES = frozenset(("UTC", "Etc/UTC", "Etc/UCT", "UCT", "Etc/Zulu", "Zulu"))


def localize(inputs, texts):
    """Read instants in the job's time zone for SQL which asks about the day.

    The values do not change. A comparison with ``$run_date``, a cast to a date
    and a date part then mean the local day. ``restore`` puts results back.
    """
    if not _asks(inputs, texts):
        return inputs, False
    value = current()
    result = {name: _zoned(table, value.timezone) for name, table in inputs.items()}
    return result, True


def _zoned_columns(tables):
    return any(
        pa.types.is_timestamp(field.type) and field.type.tz
        for table in tables.values()
        for field in table.schema
    )


def _asks(inputs, texts):
    """Whether SQL asks about the day of instants some zone could disagree on."""
    value = current()
    if not value or not any(uses(t) for t in texts):
        return False
    zones = {
        field.type.tz
        for table in inputs.values()
        for field in table.schema
        if pa.types.is_timestamp(field.type) and field.type.tz
    }
    return bool(zones) and not (zones | {value.timezone}) <= UTC_NAMES


def certify(run, inputs, result, texts):
    """Refuse a result of ``run`` which does not follow the job's days.

    DataFusion compares some mixtures of dates and zoned timestamps in UTC,
    and SQL has too many forms to judge by its text. A timestamp without a
    zone has no such doubt. So the same step runs again on the job's wall
    clock time, on these rows and on rows placed at both ends of the day, and
    both answers must agree. ``result`` is what ``run`` gave for ``inputs``.
    """
    if not _asks(inputs, texts):
        return
    zone = current().timezone
    column = next(
        field.name
        for table in inputs.values()
        for field in table.schema
        if pa.types.is_timestamp(field.type) and field.type.tz
    )
    refusal = SettingsError(
        f"$run_date cannot be given the time zone of column {column} with "
        f"certainty in this step. Write {column} >= $run_date AND {column} < "
        f"$run_date + INTERVAL '1 day', or CAST({column} AS DATE) = $run_date"
    )
    edges = {name: _edges(table) for name, table in inputs.items()}
    for data, answer in ((inputs, result), (edges, None)):
        try:
            if answer is None:
                answer = run(data)
            expected = run({k: _wall(v, zone) for k, v in data.items()})
            same = _same(_wall(answer, zone), _wall(expected, zone))
        except memory.LimitExceeded:
            raise
        except Exception:
            raise refusal from None
        if not same:
            raise refusal


def _wall(table, zone):
    """Instants as the clock in ``zone`` showed them, without a zone."""
    for i, field in enumerate(table.schema):
        dtype = field.type
        if not pa.types.is_timestamp(dtype):
            continue
        column = table.column(i)
        if dtype.tz:
            column = pc.local_timestamp(column.cast(pa.timestamp(dtype.unit, zone)))
        column = column.cast(pa.timestamp("us"), safe=False)
        table = table.set_column(i, field.name, column)
    return table


def _edges(table):
    """Some rows, with each instant moved to where a wrong day would show.

    These are both sides of both ends of the job's day, and the midnights UTC
    would give it.
    """
    zoned = [
        i
        for i, field in enumerate(table.schema)
        if pa.types.is_timestamp(field.type) and field.type.tz
    ]
    if not zoned or not len(table):
        return table
    table = table.slice(0, 1000)
    day = current().date
    start, end = current().range(True)
    midnight = datetime.combine(day, time(), timezone.utc)
    tick = timedelta(microseconds=1)
    moments = [start, start - tick, end - tick, end]
    moments += [midnight, midnight + timedelta(days=1)]
    if len(table) < len(moments):
        table = pa.concat_tables([table] * len(moments)).slice(0, len(moments))
    for n, i in enumerate(zoned):
        field = table.schema.field(i)
        moved = pa.array(
            [moments[(row + n) % len(moments)] for row in range(len(table))],
            pa.timestamp("us", "UTC"),
        ).cast(pa.timestamp(field.type.unit, field.type.tz), safe=False)
        empty = pc.is_null(table.column(i))
        column = pc.if_else(empty, table.column(i), moved)
        table = table.set_column(i, field, column)
    return table


def _same(one, other):
    """The same rows, in any order, with sums equal to nine digits."""
    if one.column_names != other.column_names or len(one) != len(other):
        return False
    if one.equals(other):
        return True

    def plain(value):
        if isinstance(value, float):
            return f"{value:.9g}"
        if isinstance(value, datetime) and value.tzinfo:
            zone = ZoneInfo(current().timezone)
            return value.astimezone(zone).replace(tzinfo=None)
        if isinstance(value, list | tuple):
            return [plain(v) for v in value]
        if isinstance(value, dict):
            return {k: plain(v) for k, v in value.items()}
        return value

    def rows(table):
        columns = [column.to_pylist() for column in table.columns]
        return sorted(repr(plain(row)) for row in zip(*columns))

    return rows(one) == rows(other)


def restore(table):
    return _zoned(table, "UTC", only=current().timezone)


def _zoned(table, name, *, only=None):
    fields, changed = [], False
    for field in table.schema:
        dtype = field.type
        if pa.types.is_timestamp(dtype) and dtype.tz and (not only or dtype.tz == only):
            field = field.with_type(pa.timestamp(dtype.unit, name))
            changed = True
        fields.append(field)
    if not changed:
        return table
    return table.cast(pa.schema(fields, metadata=table.schema.metadata))


@contextmanager
def ensure(rule):
    """Keep the date already bound for this job, else bind today's.

    A job without a rule unbinds any date of the job which ran before it.
    """
    value = current()
    with bound(rule, value.date if rule and value else None) as result:
        yield result


def inherit(doc):
    """Give a document built from bare steps the rule of the bound date."""
    value = current()
    if value:
        doc["run_date"] = {"days_ago": 0, "timezone": value.timezone}
    return doc


def step_texts(step):
    """The SQL a transform or database step holds."""
    for field in ("query", "condition", "metrics", "group_by"):
        value = step.get(field)
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            yield from (v for v in value.values() if isinstance(v, str))
    for column in (step.get("columns") or {}).values():
        if isinstance(column, dict) and isinstance(column.get("sql"), str):
            yield column["sql"]


def usage(step):
    """What in this step needs a run date, or None."""
    if step.get("type") == "file" and PATH.search(step.get("path", "")):
        return "{run_date}"
    if any(uses(t) for t in step_texts(step)):
        return "$run_date"
    if step.get("date_column"):
        return "mode: replace_date" if step["type"] == "load" else "date_column"
    if step.get("mode") == "replace_date":
        return "mode: replace_date"
    if step.get("type") == "check":
        for rule in ("values", "range"):
            if isinstance(step.get(rule), dict):
                if any(
                    isinstance(v, list) and "$run_date" in v
                    for v in step[rule].values()
                ):
                    # Only a date column binds it, which is known with the data.
                    return None
    return None


def require_rule(steps):
    """Say so before anything is read when a step needs a date there is none of."""
    if current() or not isinstance(steps, dict):
        return
    for key, step in steps.items():
        if not isinstance(step, dict):
            continue  # The graph check names this.
        if found := usage(step):
            raise ValueError(f"{key}: {found} {NEEDS_RULE}")


def depends(step):
    """Whether what a source reads changes with the date."""
    return bool(usage(step))
