"""Row accounting and target checks shared by preview and execution."""

from collections import Counter
from decimal import Decimal

import pyarrow as pa
import pyarrow.compute as pc

from . import combine, memory, run_date

RULES = ("unique", "min_rows", "not_null", "values", "range", "exists_in")


def normalized(col):
    if pa.types.is_floating(col.type):
        return pc.if_else(
            pc.equal(col, 0),
            pa.scalar(0, type=col.type),
            pc.if_else(pc.is_nan(col), pa.scalar(float("nan"), type=col.type), col),
        )
    return col


def join_stats(left, right, how, out):
    if left.type != right.type:
        dtype = (
            pa.large_string()
            if left.type in (pa.string(), pa.large_string(), pa.string_view())
            else pa.int64()
        )
        left, right = left.cast(dtype), right.cast(dtype)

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


def paired_stats(left, right, mapping, how, out):
    if len(mapping) == 1:
        lk, rk = next(iter(mapping.items()))
        return join_stats(left[lk], right[rk], how, out)
    # Encode each pair together. Only nonnegative dictionary indices are
    # concatenated, so embedded delimiters cannot collide and nulls stay null.
    codes, dictionaries = [], []
    for lk, rk in mapping.items():
        a, b = left[lk], right[rk]
        dtype = combine.wider(a.type, b.type)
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
    stats = join_stats(
        combined.slice(0, len(left)), combined.slice(len(left)), how, out
    )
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
            self.cache[name] = memory.scan(table.scan(snapshot_id=pin))
        return self.cache[name][key]


def literal(v, t):
    if v == "$run_date" and pa.types.is_date(t):
        day = run_date.current()
        if not day:
            raise ValueError(f"$run_date {run_date.NEEDS_RULE}")
        return pa.scalar(day.date, type=t)
    if pa.types.is_boolean(t):
        ok = type(v) is bool
    elif pa.types.is_integer(t):
        ok = isinstance(v, int) and not isinstance(v, bool)
    elif pa.types.is_floating(t) or pa.types.is_decimal(t):
        ok = isinstance(v, (int, float)) and not isinstance(v, bool)
    elif t in combine.STRINGS:
        ok = isinstance(v, str)
    else:
        ok = False
    if not ok:
        raise ValueError(f"Incompatible value for {t}")
    return pa.scalar(Decimal(str(v)) if pa.types.is_decimal(t) else v, type=t)


def bad_mask(kind, col, arg, refs):
    if pa.types.is_string_view(col.type):
        col = col.cast(pa.large_string())
    t = col.type
    if kind == "not_null":
        return pc.is_null(col)
    if kind == "range":
        # A date column has a range only up to or from the run date.
        dated = pa.types.is_date(t) and isinstance(arg, list) and "$run_date" in arg
        if not (
            dated
            or pa.types.is_integer(t)
            or pa.types.is_floating(t)
            or pa.types.is_decimal(t)
        ):
            raise ValueError(f"range requires a numeric column, got {t}")
        if not isinstance(arg, list) or len(arg) != 2:
            raise ValueError("Expected [minimum, maximum]")
        mask = pc.is_nan(col) if pa.types.is_floating(t) else pc.is_null(col)
        lo, hi = arg
        if lo is not None:
            mask = pc.or_(mask, pc.less(col, literal(lo, t)))
        if hi is not None:
            mask = pc.or_(mask, pc.greater(col, literal(hi, t)))
        if (
            lo is not None
            and hi is not None
            and literal(hi, t).as_py() < literal(lo, t).as_py()
        ):
            raise ValueError("Reversed range")
    else:
        if kind == "values":
            if not isinstance(arg, list) or not arg:
                raise ValueError("Expected allowed values")
            allowed = pa.array([literal(v, t) for v in arg], type=t)
        else:
            allowed = refs.get(arg)
            if t != allowed.type:
                if pa.types.is_signed_integer(t) and pa.types.is_signed_integer(
                    allowed.type
                ):
                    col, allowed = col.cast(pa.int64()), allowed.cast(pa.int64())
                elif all(x in combine.STRINGS for x in (t, allowed.type)):
                    allowed = allowed.cast(t)
                else:
                    raise ValueError(
                        f"Incompatible reference types {t} and {allowed.type}"
                    )
        mask = pc.invert(pc.is_in(col, value_set=allowed))
    return pc.fill_null(pc.and_(col.is_valid(), mask), False)


def violations(kind, cols, arg, full, new, refs):
    if kind != "unique":
        col = full[cols[0]]
        mask = bad_mask(kind, col, arg, refs)
        if not pc.any(mask).as_py():
            return [], [], None
        fresh = (
            new[cols[0]].cast(col.type)
            if cols[0] in new.column_names
            else pa.nulls(len(new), type=col.type)
        )
        bad = pc.filter(col, mask).to_pylist()
        incoming = pc.filter(fresh, bad_mask(kind, fresh, arg, refs)).to_pylist()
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

        def bad(arr):
            return pc.filter(
                arr, pc.or_(arr.is_null(), pc.is_in(arr, value_set=duplicates))
            ).to_pylist()

        incoming = (
            normalized(new[cols[0]].cast(col.type))
            if cols[0] in new.column_names
            else pa.nulls(len(new), type=col.type)
        )
        return (
            bad(col),
            bad(incoming),
            "Null key" if col.null_count else "Duplicate key",
        )

    def keys(table):
        return list(zip(*(normalized(table[c]).to_pylist() for c in cols)))

    rows = keys(full)
    counts = Counter(map(repr, rows))

    def bad(rows):
        return [row for row in rows if None in row or counts[repr(row)] > 1]

    return (
        bad(rows),
        bad(keys(new)),
        "Null key" if any(a.null_count for a in arrays) else "Duplicate key",
    )


def evaluate(rule, full, new, refs, planning=False):
    extra = rule.keys() - {"type", "inputs", "name", "x", "y", *RULES}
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
            if not cols or not all(isinstance(c, str) and c for c in cols):
                raise ValueError(f"{kind} must name a column")
            for c in cols:
                if c not in full.column_names:
                    raise ValueError(f"Unknown column {c}")
            if planning:
                return
            if (
                kind == "values"
                and full[cols[0]].type in combine.STRINGS
                and isinstance(arg, list)
                and any(not isinstance(v, str) for v in arg)
            ):
                raise ValueError(
                    f"Column {cols[0]} is text. Use quotes around each allowed value"
                )
            all_bad, fresh, reason = violations(kind, cols, arg, full, new, refs)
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
                raise ValueError(f"{reason}: {', '.join(cols)}")
        except (ValueError, KeyError, TypeError, OverflowError) as e:
            item.update(ok=False, error=str(e))

    for kind in RULES:
        if kind not in rule:
            continue
        arg = rule[kind]
        if kind == "min_rows":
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
