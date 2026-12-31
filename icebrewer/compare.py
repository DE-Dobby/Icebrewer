"""Compare Arrow batches without materializing a Python object per row."""

import math
from decimal import Decimal, localcontext

import pyarrow as pa
import pyarrow.compute as pc

from . import combine, datafusion_session, memory, step_keys, upsert
from .integrity import normalized


def equal(a, b, tolerance):
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(equal(a[k], b[k], tolerance) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(equal(x, y, tolerance) for x, y in zip(a, b))
    if (
        isinstance(a, float)
        and isinstance(b, float)
        and tolerance
        and abs(a - b) <= tolerance
    ):
        return True
    return upsert.same(a, b)


def difference(a, b, tolerance):
    if a.type.equals(b.type) and not pa.types.is_nested(a.type):
        try:
            same = pc.equal(a, b)
            if pa.types.is_floating(a.type):
                same = pc.or_(same, pc.and_(pc.is_nan(a), pc.is_nan(b)))
                if not tolerance:
                    bits = pa.int64() if a.type.bit_width == 64 else pa.int32()

                    def sign(x):
                        chunks = x.chunks if isinstance(x, pa.ChunkedArray) else [x]
                        return pc.less(
                            pa.chunked_array([chunk.view(bits) for chunk in chunks]), 0
                        )

                    same = pc.and_(
                        same, pc.or_(pc.not_equal(a, 0), pc.equal(sign(a), sign(b)))
                    )
                if tolerance:
                    same = pc.or_(
                        same, pc.less_equal(pc.abs(pc.subtract(a, b)), tolerance)
                    )
            return pc.invert(
                pc.or_(pc.fill_null(same, False), pc.and_(a.is_null(), b.is_null()))
            )
        except pa.ArrowNotImplementedError:
            pass
    return pa.array(
        [
            not equal(x, y, tolerance)
            for x, y in zip(
                a.to_pylist(maps_as_pydicts="strict"),
                b.to_pylist(maps_as_pydicts="strict"),
            )
        ],
        type=pa.bool_(),
    )


def pending_vectors(table):
    # Preview tokenizes new text but intentionally skips inference.
    return {
        "vector",
        "vector_column",
        "vector_model",
        "vector_revision",
        "vector_dimension",
    }.issubset(table.column_names) and table["vector"].null_count > 0


def totals(table):
    result = {}
    for name, col in zip(table.column_names, table.columns):
        item = result[name] = {"non_null": len(col) - col.null_count}
        if (
            pa.types.is_integer(col.type)
            or pa.types.is_floating(col.type)
            or pa.types.is_decimal(col.type)
        ):
            if pa.types.is_integer(col.type) and col.type.bit_width == 64:
                col = col.cast(pa.decimal128(20, 0))
            if pa.types.is_decimal(col.type) and col.type.precision > 57:
                # Decimal256 has no wider Arrow accumulator.
                with localcontext() as ctx:
                    ctx.prec = col.type.precision + 19
                    value = (
                        sum((v.as_py() for v in col if v.is_valid), Decimal(0))
                        if item["non_null"]
                        else None
                    )
            else:
                if pa.types.is_decimal128(col.type):
                    col = col.cast(pa.decimal256(76, col.type.scale))
                value = pc.sum(col).as_py()
            item["sum"] = (
                int(value)
                if value is not None and pa.types.is_integer(table[name].type)
                else value
            )
    return result


def matched(old, new, keys):
    left = upsert.index(old, keys, "existing")
    right = upsert.index(new, keys, "incoming")
    if not len(old) or not len(new):
        return pa.array([], pa.int64()), pa.array([], pa.int64())
    a, b = combine.join_keys(old, new, dict(zip(keys, keys)))
    if a is not old:
        left = upsert.index(a, keys, "existing")
    if b is not new:
        right = upsert.index(b, keys, "incoming")
    # Matching keys is a tool of our own, not the engine which runs the user's SQL,
    # so it stays on DataFusion whichever engine calculates.
    ctx = datafusion_session.session()
    ctx.register_record_batches("l", [left.to_batches()])
    ctx.register_record_batches("r", [right.to_batches()])
    on = " AND ".join(f"l.k{i} = r.k{i}" for i in range(len(keys)))
    hits = datafusion_session.collect(
        ctx.sql(f"SELECT existing,incoming FROM l JOIN r ON {on} ORDER BY incoming")
    )
    return hits["existing"], hits["incoming"]


def unviewed(table):
    plain = {pa.string_view(): pa.large_string(), pa.binary_view(): pa.large_binary()}
    for i, field in enumerate(table.schema):
        if field.type in plain:
            column = table.column(i).cast(plain[field.type])
            table = table.set_column(i, field.name, column)
    return table


def outside(count, chosen):
    """Which of so many rows are not among the chosen ones."""
    return pc.invert(pc.is_in(step_keys.sequence(count), value_set=chosen))


def compare(
    old,
    new,
    mode,
    key=None,
    tolerance=0,
    group=None,
    missing=False,
    kept=(),
    rows=None,
    emptied=False,
):
    """What a load changes. ``kept`` numbers old rows which it must not remove.

    With ``emptied`` the new rows take the place of old ones in a table which
    keeps its columns: a column which they lack is NULL in them, and counts as
    changed. ``schema`` still names it as missing from what arrives.

    ``rows`` is a limit and a dictionary, which receives the first rows behind
    each number: those of ``changed`` as they were, as they become, and which
    columns differ."""
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Expected a finite non-negative tolerance")
    keys = [key] if isinstance(key, str) else key
    before = {} if old is None else {f.name: str(f.type) for f in old.schema}
    after = {f.name: str(f.type) for f in new.schema}
    names = list(dict.fromkeys([*before, *after]))
    schema = {
        n: {"before": before.get(n), "after": after.get(n)}
        for n in names
        if before.get(n) != after.get(n)
    }
    if old is None:
        old = new.slice(0, 0)
    # Arrow cannot take rows out of a view column.
    old, new = unviewed(old), unviewed(new)
    if emptied:
        for field in old.schema:
            # A missing key matches no rows, and is said as it is below.
            if field.name not in new.column_names and field.name not in (keys or ()):
                new = new.append_column(field.name, pa.nulls(len(new), field.type))
    result = dict(
        scope=mode,
        key=keys,
        tolerance=tolerance,
        schema=schema,
        before=len(old),
        incoming=len(new),
    )
    if keys:
        try:
            upsert.keys({"key": keys})
            left, right = matched(old, new, keys)
            if mode == "append" and len(right):
                collisions = new.select(keys).take(right.slice(0, 3)).to_pylist()
                result["warning"] = f"Duplicate key: {collisions}"
                # Even with collisions, append never pairs or updates rows.
                left, right = left.slice(0, 0), right.slice(0, 0)
        except memory.LimitExceeded:
            raise
        except (ValueError, RuntimeError) as exc:
            result["warning"] = str(exc)
            keys = None
    pending = pending_vectors(old) or pending_vectors(new)
    if rows:
        rows[1]["pending"] = pending
    if not keys:
        result["totals"] = {"before": totals(old), "incoming": totals(new)}
        if pending:
            for side in result["totals"].values():
                side.pop("vector", None)
        if rows:
            limit, found = rows
            # Without a key nothing tells which row was there before.
            added = mode == "append" or not len(old)
            found["added" if added else "incoming"] = new.slice(0, limit)
            if mode == "append":
                found["same"] = old.slice(0, limit)
        return result
    # Which old rows the load removes when nothing comes for them.
    lost = None
    if mode == "append" or mode == "upsert" and not missing and not group:
        removed = 0
    else:
        lost = outside(len(old), left)
        if mode == "upsert" and not missing:
            selected = pc.is_in(
                normalized(old[group]), value_set=normalized(new[group])
            )
            lost = pc.and_(lost, selected)
        if kept:
            lost = pc.and_(
                lost, outside(len(old), pa.array(sorted(kept), pa.int64()))
            )
        removed = pc.sum(lost).as_py() or 0
    samples = []
    columns = {}
    changed = 0
    differ = []
    common = [n for n in names if n in before and n in new.column_names and n not in keys]
    for start in range(0, len(right), 65536):
        memory.check()
        a = old.take(left.slice(start, 65536))
        b = new.take(right.slice(start, 65536))
        masks = {}
        any_change = None
        for name in common:
            mask = difference(a[name], b[name], tolerance)
            if pending and name == "vector":
                mask = pc.and_(mask, pc.and_(a[name].is_valid(), b[name].is_valid()))
            count = pc.sum(mask).as_py()
            if count:
                columns[name] = columns.get(name, 0) + count
                masks[name] = mask
                any_change = mask if any_change is None else pc.or_(any_change, mask)
        if any_change is not None:
            changed += pc.sum(any_change).as_py()
            if rows:
                differ.append(left.slice(start, 65536).filter(any_change))
                found = rows[1].setdefault("changed", [])
                part = pc.indices_nonzero(any_change).slice(0, rows[0] - len(found))
                found.extend(
                    (a.slice(i, 1), b.slice(i, 1), [n for n in masks if masks[n][i].as_py()])
                    for i in part.to_pylist()
                )
            for i in (
                pc.indices_nonzero(any_change).slice(0, 5 - len(samples)).to_pylist()
            ):
                cells = {
                    n: {"before": a[n][i].as_py(), "after": b[n][i].as_py()}
                    for n, m in masks.items()
                    if m[i].as_py()
                }
                samples.append(
                    dict(key={k: b[k][i].as_py() for k in keys}, cells=cells)
                )
    result.update(
        added=len(new) - len(right),
        removed=removed,
        changed=changed,
        unchanged=len(right) - changed,
        columns=columns,
        samples=samples,
    )
    if rows:
        limit, found = rows
        found["added"] = new.filter(outside(len(new), right)).slice(0, limit)
        stays = pa.repeat(True, len(old)) if lost is None else pc.invert(lost)
        if lost is not None:
            found["removed"] = old.filter(lost).slice(0, limit)
        if differ:
            differ = pa.concat_arrays([c for part in differ for c in part.chunks])
            stays = pc.and_(stays, outside(len(old), differ))
        found["same"] = old.filter(stays).slice(0, limit)
    return result


def keeps(old, new):
    """Whether every row of the table is still there after it is replaced. The
    engine counts, within the job's memory: no row becomes a Python value."""
    names = old.column_names
    if not set(names) <= set(new.column_names):
        return False
    if len(new) < len(old):
        return False
    try:
        new = new.select(names).cast(old.schema)
        context = datafusion_session.session()
        context.register_record_batches("was", [old.to_batches() or _empty(old)])
        context.register_record_batches("now", [new.to_batches() or _empty(new)])
        columns = ", ".join('"' + n.replace('"', '""') + '"' for n in names)
        mark = "_icebrewer_count"
        while mark in names:
            mark += "_"
        found = datafusion_session.collect(
            context.sql(
                f"SELECT 1 FROM (SELECT {columns}, 1 AS {mark} FROM was UNION ALL "
                f"SELECT {columns}, -1 AS {mark} FROM now) "
                f"GROUP BY {columns} HAVING sum({mark}) > 0 LIMIT 1"
            )
        )
    except MemoryError:
        raise
    except Exception:  # DataFusion raises no class of its own.
        return False  # A kind which cannot be counted says nothing: ask.
    return not len(found)


def _empty(table):
    return [pa.RecordBatch.from_pylist([], schema=table.schema)]
