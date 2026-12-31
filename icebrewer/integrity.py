"""Row accounting and target checks shared by preview and execution."""

import json
import math
import re
import sys
from collections import Counter
from contextlib import suppress
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from zoneinfo import available_timezones

import pyarrow as pa
import pyarrow.compute as pc

from . import combine, evaluation, memory, privacy, run_date, snapshots

RULES = (
    "unique",
    "min_rows",
    "not_null",
    "values",
    "range",
    "exists_in",
    "search",
)


class Written(float):
    """A float which keeps the text it was written as.

    A float holds only about 17 digits, and a decimal column up to 76.
    """

    def __new__(cls, value, text=""):
        self = super().__new__(cls, value)
        self.text = text
        return self


def written(value):
    """The number as it was written, to compare with an exact column."""
    if isinstance(value, Written) and math.isfinite(value):
        return Decimal(value.text.replace("_", ""))
    return value


def shown(value):
    """A value of a check, as a job writes it."""
    if isinstance(value, Written):
        return value.text
    if isinstance(value, date):
        return value.isoformat()
    return json.dumps(value, ensure_ascii=False, default=str)


def normalized(col):
    if isinstance(col.type, pa.BaseExtensionType):  # A uuid. Arrow cannot group it.
        col = col.cast(col.type.storage_type)
    if pa.types.is_floating(col.type):
        return pc.if_else(
            pc.equal(col, 0),
            pa.scalar(0, type=col.type),
            pc.if_else(pc.is_nan(col), pa.scalar(float("nan"), type=col.type), col),
        )
    return col


def readable(column, compared):
    """What an example gives: a uuid as itself, not as the bytes compared."""
    return column if isinstance(column.type, pa.BaseExtensionType) else compared


def join_stats(left, right, how, out):
    dtype = combine.comparable(left.type, right.type)
    if left.type != dtype:
        left = left.cast(dtype)
    if right.type != dtype:
        right = right.cast(dtype)

    def counts(key):
        freq = pc.value_counts(normalized(key))
        return freq.field("values"), freq.field("counts")

    a, na = counts(left)
    b, nb = counts(right)

    def side(keys, counts, other, other_counts):
        index = pc.index_in(keys, value_set=other, skip_nulls=True)
        missing = index.is_null()
        repeated = pc.greater(pc.take(other_counts, index), 1)
        return (
            pc.sum(pc.filter(counts, missing)).as_py() or 0,
            pc.filter(keys, missing).slice(0, 3).to_pylist(),
            pc.filter(keys, repeated).slice(0, 3).to_pylist(),
        )

    l, lk, lr = side(a, na, b, nb)
    r, rk, rr = side(b, nb, a, na)
    pairs = (
        out
        - (l if how in ("left", "full") else 0)
        - (r if how in ("right", "full") else 0)
    )
    # Count repeated matches from the perspective of the driving input.
    # Full joins preserve both sides, so report both baselines independently.
    extra_l = pairs - (len(left) - l) if how != "right" else 0
    extra_r = pairs - (len(right) - r) if how in ("right", "full") else 0
    dropped = (l if how in ("inner", "right") else 0) + (
        r if how in ("inner", "left") else 0
    )
    warnings = []
    if extra_l or extra_r:
        examples = (lr if extra_l else []) + (rr if extra_r else [])
        warnings.append(dict(kind="multiplied", keys=list(dict.fromkeys(examples))[:5]))
    if dropped and how == "inner":
        warnings.append(dict(kind="dropped", keys=lk + rk))
    return dict(
        unmatched_left=l,
        unmatched_right=r,
        dropped=dropped,
        added_left=extra_l,
        added_right=extra_r,
        warnings=warnings,
    )


def join_codes(left, right, mapping):
    """Several keys as one text on each side, and what its parts stand for."""
    # Encode each pair together. Only nonnegative dictionary indices are
    # concatenated, so embedded delimiters cannot collide and nulls stay null.
    codes, dictionaries = [], []
    for lk, rk in mapping.items():
        a, b = left[lk], right[rk]
        dtype = combine.comparable(a.type, b.type)
        both = pa.concat_arrays(
            [
                normalized(a.cast(dtype)).combine_chunks(),
                normalized(b.cast(dtype)).combine_chunks(),
            ]
        )
        encoded = pc.dictionary_encode(both)
        dictionaries.append(encoded.dictionary)
        codes.append(encoded.indices.cast(pa.string()))
    combined = pc.binary_join_element_wise(*codes, ":")
    return combined.slice(0, len(left)), combined.slice(len(left)), dictionaries


def unmatched(left, right, mapping):
    """Which rows of each side join_stats counts as unmatched, as two masks."""
    if len(mapping) == 1:
        lk, rk = next(iter(mapping.items()))
        a, b = left[lk], right[rk]
        dtype = combine.comparable(a.type, b.type)
        a, b = (normalized(c if c.type == dtype else c.cast(dtype)) for c in (a, b))
    else:
        a, b, _ = join_codes(left, right, mapping)
    return tuple(
        pc.index_in(x, value_set=y, skip_nulls=True).is_null()
        for x, y in ((a, b), (b, a))
    )


def paired_stats(left, right, mapping, how, out):
    if len(mapping) == 1:
        lk, rk = next(iter(mapping.items()))
        return join_stats(left[lk], right[rk], how, out)
    a, b, dictionaries = join_codes(left, right, mapping)
    stats = join_stats(a, b, how, out)
    for warning in stats["warnings"]:
        warning["keys"] = [
            tuple(d[int(i)].as_py() for d, i in zip(dictionaries, code.split(":")))
            if code is not None
            else None
            for code in warning["keys"]
        ]
    return stats


def account(step, inputs, output, stats):
    counts = {k: len(v) for k, v in inputs.items()}
    if step["type"] == "union":
        counts = dict.fromkeys(inputs, 0)
        for name in step["inputs"]:
            counts[name] += len(inputs[name])
        stats.update(inputs=counts, output=len(output))
        return
    stats.update(inputs=counts, output=len(output))
    if not counts:
        return
    first = next(iter(counts.values()))
    kind = step["type"]
    if kind != "sql":
        stats["delta"] = len(output) - first
    if kind == "join":
        a, b = (inputs[k] for k in step["inputs"])
        how = step.get("how", "inner").lower()
        if how == "right":
            stats["delta"] = len(output) - len(b)
        stats.update(paired_stats(a, b, combine.pairs(step["key"]), how, len(output)))
    if kind == "aggregate":
        stats.update(grouped=first, groups=len(output))
    if kind == "filter":
        stats["removed"] = first - len(output)
    if kind == "dedupe":
        stats["duplicates_removed"] = first - len(output)


def lineage(steps, records, k):
    chain = []
    while k:
        step = steps[k]
        if step["type"] != "check":
            info = records[k]
            if step.get("save_raw"):
                chain.append(
                    dict(
                        step=k,
                        title=step["save_raw"],
                        rows=info.get("rows"),
                        delta=None,
                    )
                )
            chain.append(
                {
                    "step": k,
                    "title": step.get("name", step.get("table", k)),
                    "rows": info.get("rows"),
                    "delta": info.get("account", {}).get("delta"),
                }
            )
        deps = step.get("inputs", [])
        if step["type"] == "join" and step.get("how", "").lower() == "right":
            k = deps[1]
        else:
            k = deps[0] if deps else None
    return chain[::-1]


class References:
    def __init__(self, cat, steps, sources):
        self.cat = cat
        self.targets = {s["table"] for s in steps.values() if s["type"] == "load"}
        self.cache = {}
        self.sources = sources
        # The folder of the job file, and whether vectors are only made later.
        self.base = None
        self.later = False
        # How many rows of each failed rule a preview shows, and those rows.
        self.shown = 0
        self.failed = []

    def get(self, ref):
        if not isinstance(ref, str) or ref.count(".") != 2:
            raise ValueError("Expected namespace.table.column")
        name, key = ref.rsplit(".", 1)
        if name in self.targets:
            raise ValueError(f"exists_in cannot reference a target: {name}")
        if name not in self.cache:
            if not self.cat or not self.cat.table_exists(name):
                raise ValueError(f"Missing table {name}")
            table = self.cat.load_table(name)
            pin = table.metadata.current_snapshot_id
            self.sources["exists_in:" + name] = pin
            from .storage import reading  # Which imports this module.

            with reading(name, table):
                self.cache[name] = memory.scan(snapshots.scan(table, pin))
        return self.cache[name][key]


def day(v):
    """The day a check names for a date or timestamp column."""
    if v == "$run_date":
        bound = run_date.current()
        if not bound:
            raise ValueError(f"$run_date {run_date.NEEDS_RULE}")
        return bound.date
    if type(v) is date:  # An unquoted date in the YAML. A date and time is not one.
        return v
    if isinstance(v, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", v):
        try:
            return date.fromisoformat(v)
        except ValueError:
            pass
    raise ValueError(f"Expected a date such as 2026-01-31 or $run_date, got {v}")


def day_span(v, t):
    """``[start, end)`` of that day in a timestamp column, as for the run date.

    The last day of the calendar stands for "no end", so its end is None.
    """
    bound = run_date.current()
    name = bound.timezone if bound else t.tz if t.tz in available_timezones() else "UTC"
    found = day(v)
    last = found == date.max
    # The last day has no next midnight: its own is where the day before ends.
    one = run_date.Bound(found - timedelta(1) if last else found, name)
    start, end = (pa.scalar(x, type=t) for x in one.range(bool(t.tz)))
    return (end, None) if last else (start, end)


def literal(v, t, column):
    if pa.types.is_date(t):
        try:
            return pa.scalar(day(v), type=t)
        except ValueError:
            # What $run_date still needs is said by day() itself.
            if v == "$run_date":
                raise
            raise ValueError(
                f"Column {column}: Expected a date such as 2026-01-31 or $run_date, got {shown(v)}"
            ) from None
    if pa.types.is_boolean(t):
        if type(v) is not bool:
            raise ValueError(
                f"Column {column} is {t}. Write true or false without quotes, got {shown(v)}"
            )
    elif pa.types.is_integer(t) or pa.types.is_floating(t) or pa.types.is_decimal(t):
        ok = number(v) and (not pa.types.is_integer(t) or isinstance(v, int))
        if not ok or (pa.types.is_decimal(t) and not math.isfinite(v)):
            raise ValueError(
                f"Column {column} is {t}. Write a number without quotes, got {shown(v)}"
            )
    elif t in combine.STRINGS:
        if not isinstance(v, str):
            raise ValueError(
                f"Column {column} is {t}. Write text in quotes, got {shown(v)}"
            )
    else:
        raise ValueError(f"Column {column} is {t}, which this check cannot compare")
    if pa.types.is_decimal(t):
        v = Decimal(str(v))
    elif pa.types.is_floating(t):
        v = float(v)
    return pa.scalar(v, type=t)


def exact(t):
    return pa.types.is_integer(t) or pa.types.is_decimal(t)


def number(value):
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def beyond(value, t):
    """1 for a number above everything a column of this type holds, -1 below."""
    # NaN is neither above nor below, and a decimal refuses to be compared with it.
    if not number(value) or value != value:
        return 0
    if pa.types.is_integer(t):
        signed = pa.types.is_signed_integer(t)
        top = 2 ** (t.bit_width - signed) - 1
        bottom = -top - 1 if signed else 0
    elif pa.types.is_decimal(t):
        top = Decimal((0, (9,) * t.precision, -t.scale))
        bottom = top.copy_negate()
    elif pa.types.is_floating(t) and isinstance(value, int):
        top = sys.float_info.max
        bottom = -top
    else:
        return 0
    return (value > top) - (value < bottom)


def fitted(value, t, rounding):
    """A number rounded to what an exact column can hold.

    A day's values decide whether a column is whole, or how many decimals it
    has. Anything but a finite number is left to ``literal``.
    """
    # A job's numbers are subclasses of float and int.
    if not number(value) or not math.isfinite(value):
        return value
    step = Decimal(1).scaleb(-(t.scale if pa.types.is_decimal(t) else 0))
    with localcontext() as context:
        context.prec = 400
        if not isinstance(value, Decimal):
            value = Decimal(str(float(value) if isinstance(value, float) else int(value)))
        found = value.quantize(step, rounding=rounding)
    return int(found) if pa.types.is_integer(t) else found


def bad_mask(kind, col, arg, refs, column=""):
    if pa.types.is_dictionary(col.type):
        col = col.cast(col.type.value_type)
    if pa.types.is_string_view(col.type):
        col = col.cast(pa.large_string())
    t = col.type
    if kind == "not_null":
        return pc.is_null(col)
    # A column without a value has no type, and nothing in it to refuse.
    if pa.types.is_null(t):
        return pa.chunked_array([pa.repeat(False, len(col))], pa.bool_())
    timed = pa.types.is_timestamp(t)
    if exact(t) and kind in ("range", "values") and isinstance(arg, list):
        arg = [written(v) for v in arg]
    if kind == "range":
        if not (
            timed
            or pa.types.is_date(t)
            or pa.types.is_integer(t)
            or pa.types.is_floating(t)
            or pa.types.is_decimal(t)
        ):
            raise ValueError(f"range requires a numeric or date column, got {t}")
        if not isinstance(arg, list) or len(arg) != 2:
            raise ValueError("Expected [minimum, maximum]")
        mask = pc.is_nan(col) if pa.types.is_floating(t) else pc.is_null(col)
        lo, hi = arg
        # A day with only whole numbers reads as integers. A bound with a
        # fraction means the same there as the whole number inside it.
        low, high = beyond(lo, t), beyond(hi, t)
        bounds = all(number(v) and v == v for v in arg)
        if (exact(t) or low or high) and bounds and hi < lo:
            raise ValueError("Reversed range")
        # A bound past what the type holds lets every value pass, or none.
        if low == 1 or high == -1:
            mask = pc.is_valid(col)
        lo, hi = None if low else lo, None if high else hi
        if exact(t):
            lo, hi = fitted(lo, t, ROUND_CEILING), fitted(hi, t, ROUND_FLOOR)
        if lo is not None:
            first = day_span(lo, t)[0] if timed else literal(lo, t, column)
            mask = pc.or_(mask, pc.less(col, first))
        if hi is not None:
            # A day includes every time in it.
            if not timed:
                mask = pc.or_(mask, pc.greater(col, literal(hi, t, column)))
            elif (end := day_span(hi, t)[1]) is not None:
                mask = pc.or_(mask, pc.greater_equal(col, end))
        if not exact(t) and lo is not None and hi is not None:
            value = day if timed else lambda v: literal(v, t, column).as_py()
            if value(hi) < value(lo):
                raise ValueError("Reversed range")
    else:
        if kind == "values":
            if not isinstance(arg, list) or not arg:
                raise ValueError("Expected allowed values")
            if timed:
                inside = pa.scalar(False)
                for v in arg:
                    start, end = day_span(v, t)
                    this = pc.greater_equal(col, start)
                    if end is not None:
                        this = pc.and_(this, pc.less(col, end))
                    inside = pc.or_(this, inside)
                return pc.fill_null(pc.and_(col.is_valid(), pc.invert(inside)), False)
            # One which the type cannot hold is no value of the column.
            arg = [v for v in arg if not beyond(v, t)]
            if exact(t):
                # One with more decimals than the column is no value of it.
                arg = [
                    fitted(v, t, ROUND_FLOOR)
                    for v in arg
                    if fitted(v, t, ROUND_FLOOR) == fitted(v, t, ROUND_CEILING)
                ]
            allowed = pa.array([literal(v, t, column) for v in arg], type=t)
        else:
            allowed = refs.get(arg)
            if pa.types.is_nested(t):
                raise ValueError("exists_in requires scalar columns")
            if t != allowed.type:
                dtype = combine.comparable(t, allowed.type)
                if dtype is None or pa.types.is_nested(dtype):
                    raise ValueError(
                        f"Incompatible reference types {t} and {allowed.type}"
                    )
                col, allowed = col.cast(dtype), allowed.cast(dtype)
        # -0.0 is 0.0, as in the other rules.
        mask = pc.invert(pc.is_in(normalized(col), value_set=normalized(allowed)))
    return pc.fill_null(pc.and_(col.is_valid(), mask), False)


def violations(kind, cols, arg, full, new, refs, stays=None):
    if kind == "unique" and stays:
        # A collect step hands on the rows of one round. The rows which stay in
        # the table are read for these columns alone.
        held = stays(cols)
        if held is not None:
            incoming = full.select(cols)
            full = pa.concat_tables([incoming, held.cast(incoming.schema)])
    if kind != "unique":
        col = full[cols[0]]
        mask = bad_mask(kind, col, arg, refs, cols[0])
        if not pc.any(mask).as_py():
            return [], [], None
        fresh = (
            new[cols[0]].cast(col.type)
            if cols[0] in new.column_names
            else pa.nulls(len(new), type=col.type)
        )
        bad = pc.filter(col, mask).to_pylist()
        incoming = pc.filter(fresh, bad_mask(kind, fresh, arg, refs, cols[0])).to_pylist()
        return bad, incoming, f"{kind} failed"
    arrays = [normalized(full[c]) for c in cols]
    if any(pa.types.is_nested(a.type) for a in arrays):
        raise ValueError("unique requires scalar columns")
    if len(cols) == 1:
        col = arrays[0]
        freq = pc.value_counts(col)
        duplicates = pc.filter(
            freq.field("values"), pc.greater(freq.field("counts"), 1)
        )
        if not len(duplicates) and not col.null_count:
            return [], [], None

        def bad(arr, values):
            return pc.filter(
                readable(values, arr),
                pc.or_(arr.is_null(), pc.is_in(arr, value_set=duplicates)),
            ).to_pylist()

        incoming = (
            normalized(new[cols[0]].cast(col.type))
            if cols[0] in new.column_names
            else pa.nulls(len(new), type=col.type)
        )
        return (
            bad(col, full[cols[0]]),
            bad(incoming, new[cols[0]] if cols[0] in new.column_names else incoming),
            "Null key" if col.null_count else "Duplicate key",
        )

    def keys(table):
        return list(
            zip(*(readable(table[c], normalized(table[c])).to_pylist() for c in cols))
        )

    rows = keys(full)
    counts = Counter(map(repr, rows))

    def bad(rows):
        return [row for row in rows if None in row or counts[repr(row)] > 1]

    return (
        bad(rows),
        bad(keys(new)),
        "Null key" if any(a.null_count for a in arrays) else "Duplicate key",
    )


def repeated(fresh, found):
    """Three of the keys which stand in more than one row, those of the new
    rows first, each with how many rows hold it."""
    counts = Counter(map(repr, found))
    keys = {}
    for value in (*fresh, *found):
        keys.setdefault(repr(value), value)
        if len(keys) == 3:
            break

    def shown(value):
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return privacy.diagnostic(str(value))[:80]

    return [
        dict(
            values=[
                shown(v) for v in (value if isinstance(value, (list, tuple)) else [value])
            ],
            rows=counts[token],
        )
        for token, value in keys.items()
    ]


def breaking(cols, values, full):
    """The rows which hold the values a rule found, equal ones together."""
    if len(cols) == 1:
        col = full[cols[0]]
        found = pa.array(values, col.type)
        mask = pc.is_in(col, value_set=found)
    else:
        found = set(map(repr, values))
        rows = zip(*(readable(full[c], normalized(full[c])).to_pylist() for c in cols))
        mask = pa.array([repr(row) in found for row in rows], pa.bool_())
    return full.filter(mask).sort_by([(c, "ascending") for c in cols])


def evaluate(rule, full, new, refs, planning=False, stays=None):
    known = {"type", "inputs", "name", "x", "y", "warn_only", *RULES}
    extra = rule.keys() - known
    if extra:
        raise ValueError(f"Unknown check option: {next(iter(extra))}")
    results = []

    def check(kind, cols, arg):
        item = dict(rule=kind, columns=cols, ok=True, new=0, existing=0)
        results.append(item)
        try:
            if kind == "min_rows":
                if type(arg) is not int or arg < 0:
                    raise ValueError("min_rows must be a nonnegative integer")
                if not planning and len(full) < arg:
                    raise ValueError(f"Expected at least {arg} rows, found {len(full)}")
                return
            if kind == "search":
                # Previews make no vectors, so nothing can be searched yet.
                later = planning or refs.later
                evaluation.check(item, arg, full, refs.base, later)
                if later:
                    item["later"] = True
                return
            if not cols or not all(isinstance(c, str) and c for c in cols):
                raise ValueError(f"{kind} must name a column")
            for c in cols:
                if c not in full.column_names:
                    raise ValueError(f"Unknown column {c}")
            if planning:
                return
            all_bad, fresh, reason = violations(kind, cols, arg, full, new, refs, stays)
            if all_bad:
                # Staged file order is arbitrary. Subtract incoming violations
                # as a multiset, never by assuming a row offset.
                left = Counter(map(repr, fresh))
                examples = []
                for value in all_bad:
                    token = repr(value)
                    if left[token]:
                        left[token] -= 1
                    elif len(examples) < 3:
                        examples.append(value)
                item.update(
                    new=len(fresh),
                    existing=len(all_bad) - len(fresh),
                    new_examples=fresh[:3],
                    existing_examples=examples,
                )
                if kind == "unique" and reason == "Duplicate key":
                    item["repeated"] = repeated(fresh, all_bad)
                if getattr(refs, "shown", 0):
                    with suppress(Exception):  # The rule itself says what is wrong.
                        rows = breaking(cols, all_bad, full)
                        refs.failed.append((item, rows.slice(0, refs.shown)))
                raise ValueError(f"{reason}: {', '.join(cols)}")
        except memory.LimitExceeded:
            raise
        except (ValueError, KeyError, TypeError, OverflowError) as e:
            item.update(ok=False, error=str(e))

    for kind in RULES:
        if kind not in rule:
            continue
        arg = rule[kind]
        if kind in ("min_rows", "search"):
            check(kind, [], arg)
        elif kind == "unique":
            check(kind, arg if isinstance(arg, list) else [arg], None)
        elif kind == "not_null" and isinstance(arg, list) and arg:
            for col in arg:
                check(kind, [col], None)
        elif kind != "not_null" and isinstance(arg, dict) and arg:
            for col, v in arg.items():
                check(kind, [col], v)
        else:
            raise ValueError(f"Invalid {kind} rule")
    if not results:
        raise ValueError("Expected at least one check")
    return results


def enforce(results):
    errors = [c["error"] for c in results if not c["ok"]]
    if errors:
        raise ValueError("; ".join(errors))
