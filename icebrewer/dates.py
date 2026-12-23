"""``date_trunc`` over the whole range of dates and timestamps.

DataFusion calculates it in nanoseconds, which only reach from 1677 to 2262.
A step which fails that way is run again with those calls written as date
arithmetic. A step which works is left exactly as it is, and so is its text.
"""

import re
from datetime import date, datetime, timedelta

import pyarrow as pa

from . import memory, run_date
from .state import SettingsError

FIRST, LAST = date(1677, 9, 22), date(2262, 4, 11)
TOKEN = re.compile(
    r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|--[^\n]*|/\*.*?\*/|\w+|\s+|.""", re.S
)
CALLS = ("date_trunc", "datetrunc")
PARTS = ("day", "week", "month", "quarter", "year")
SHORTER = ("hour", "minute", "second", "millisecond", "microsecond")


def out_of_range(exc):
    return bool(
        re.search(r"Cannot cast Date32 value|out of range|to Nanosecond", str(exc))
    )


def closing(tokens, opening):
    """The closing parenthesis and the commas between it and ``opening``."""
    depth, commas = 0, []
    for i in range(opening, len(tokens)):
        if tokens[i] == "(":
            depth += 1
        elif tokens[i] == ")":
            depth -= 1
            if not depth:
                return i, commas
        elif tokens[i] == "," and depth == 1:
            commas.append(i)
    return None, commas


def arithmetic(part, value, dtype, as_dates):
    """``date_trunc(part, value)`` without nanoseconds, or None to keep it."""
    if pa.types.is_date(dtype):
        if part in SHORTER:
            part = "day"
        zone = "None"
    elif pa.types.is_timestamp(dtype) and dtype.tz in (None, "UTC"):
        # Without a zone, days of a timestamp already reach every date.
        if part == "day" and dtype.tz is None:
            return None
        zone = "None" if dtype.tz is None else 'Some("UTC")'
        as_dates = False
    else:
        return None
    if part not in PARTS:
        return None
    day = f"arrow_cast(({value}), 'Date32')"
    year = f"date_part('year', ({value}))"
    month = f"date_part('month', ({value}))"
    number = f"arrow_cast({day}, 'Int32')"
    result = {
        "day": day,
        # 1 January 1970 was a Thursday.
        "week": f"arrow_cast({number} - ({number} % 7 + 10) % 7, 'Date32')",
        "month": f"make_date({year}, {month}, 1)",
        "quarter": f"make_date({year}, (CAST({month} AS INT) - 1) / 3 * 3 + 1, 1)",
        "year": f"make_date({year}, 1, 1)",
    }[part]
    if as_dates:
        return result
    return f"arrow_cast({result}, 'Timestamp(Microsecond, {zone})')"


def widen(ctx, source, query, as_dates=False):
    """The query with each ``date_trunc`` it can rewrite, the rest verbatim."""
    tokens = TOKEN.findall(query)
    name = '"' + source.replace('"', '""') + '"'

    def walk(start, end):
        out, i = [], start
        while i < end:
            token = tokens[i]
            opening = i + 1
            while opening < end and tokens[opening].isspace():
                opening += 1
            if (
                token.lower() in CALLS
                and (not i or tokens[i - 1] != ".")
                and opening < end
                and tokens[opening] == "("
            ):
                close, commas = closing(tokens, opening)
                if close is not None and len(commas) == 1:
                    part = "".join(tokens[opening + 1 : commas[0]]).strip().lower()
                    value = walk(commas[0] + 1, close).strip()
                    if part[:1] == "'" == part[-1:]:
                        try:
                            plan = run_date.plan(ctx, f"SELECT {value}\n FROM {name}")
                            dtype = plan.schema().field(0).type
                        except Exception:
                            dtype = pa.null()
                        if made := arithmetic(part[1:-1], value, dtype, as_dates):
                            out.append(made)
                            i = close + 1
                            continue
                    out.append(f"{token}({part}, {value})")
                    i = close + 1
                    continue
            out.append(token)
            i += 1
        return "".join(out)

    return walk(0, len(tokens))


def explain(exc):
    """Name the value which is too early or too late, when the engine does."""
    message = str(exc)
    value = None
    try:
        if found := re.search(r"Date32 value (-?\d+)", message):
            value = date(1970, 1, 1) + timedelta(days=int(found[1]))
        elif found := re.search(r"Overflow converting (.+?) to Nanosecond", message):
            value = found[1]
        elif found := re.search(r"Timestamp (-?\d+) out of range", message):
            value = datetime(1970, 1, 1) + timedelta(microseconds=int(found[1]))
    except OverflowError:
        value = found[1]
    if value is None:
        return exc
    return SettingsError(
        f"Cannot calculate with {value}. This operation only reaches {FIRST} to {LAST}"
    )


def collect(ctx, source, query, plan, options, *, as_dates=False):
    """Collect ``plan``, made from ``query``, over the whole range if need be.

    Without ``source`` the query is not rewritten, only its failure explained.
    """
    try:
        return memory.collect(plan)
    except Exception as exc:
        if isinstance(exc, memory.LimitExceeded) or not out_of_range(exc):
            raise
        failure = exc
    if source and (wider := widen(ctx, source, query, as_dates)) != query:
        try:
            result = memory.collect(run_date.plan(ctx, wider, options=options))
            # Unnamed expressions are named after their text.
            return result.rename_columns(plan.schema().names)
        except Exception as exc:
            if isinstance(exc, memory.LimitExceeded) or not out_of_range(exc):
                raise
            failure = exc
    raise explain(failure) from failure
