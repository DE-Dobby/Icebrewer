"""The optional keys of the transform steps: parsing and the operations.

A tidy step has ``columns`` and ``skip``, a join ``take``, a dedupe a list of
keys and ``keep``, an aggregate a ``group_by`` mapping. A step without them is
parsed and executed exactly as before.
"""

import re

import pyarrow as pa
import pyarrow.compute as pc
from datafusion import SQLOptions

from . import dates, memory, run_date, safe_sql, table_step
from .integrity import normalized
from .state import SettingsError

# Today's metric names. Editors keep the "name: expr" text for these only.
PLAIN = r"[a-zA-Z_]\w*"
VOLATILE = r"(?<![\w.])(random|uuid)\(\)"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def quote(name):
    return '"' + name.replace('"', '""') + '"'


# Parsing


def new_name(value, label="column name"):
    """Any text can name a column, apart from blank text and control characters."""
    require(
        isinstance(value, str)
        and value.strip()
        and not any(ord(c) < 32 or ord(c) == 127 for c in value),
        f"Expected text for {label} (quote numeric or boolean text)",
    )
    return str(value)


def old_name(value, label):
    require(
        isinstance(value, str) and value,
        f"Expected text for {label} (quote numeric or boolean text)",
    )
    return str(value)


def names(value, label, *, empty=False):
    require(
        isinstance(value, list) and (value or empty),
        f"Expected a list of column names for {label}",
    )
    result = [old_name(v, label) for v in value]
    for name in result:
        require(result.count(name) == 1, f"Duplicate column {name} in {label}")
    return result


def parse_tidy(step):
    require("columns" in step or "skip" in step, "Missing value for columns")
    value = step.get("columns", {})
    require(isinstance(value, dict), "Expected columns as a mapping")
    columns, folded, sources = {}, set(), set()
    for name, spec in value.items():
        name = new_name(name)
        require(name.casefold() not in folded, f"Duplicate column {name}")
        folded.add(name.casefold())
        require(
            isinstance(spec, dict) and set(spec) <= {"from", "type", "sql"},
            f"Column {name} accepts from, type and sql",
        )
        out = {}
        if "sql" in spec:
            require("from" not in spec, f"Column {name} cannot have both from and sql")
            require(
                isinstance(spec["sql"], str) and spec["sql"].strip(),
                f"Expected text for {name}.sql (quote numeric or boolean text)",
            )
            out["sql"] = str(spec["sql"])
        if "from" in spec:
            out["from"] = old_name(spec["from"], f"{name}.from")
        if "type" in spec:
            out["type"] = table_step.type_text(spec["type"])
        if "sql" not in out:
            source = out.get("from", name)
            require(source not in sources, f"Duplicate column source {source}")
            sources.add(source)
        columns[name] = out
    result = dict(columns=columns)
    if "skip" in step:
        result["skip"] = names(step["skip"], "skip")
        both = sorted(sources.intersection(result["skip"]))
        require(not both, f"Duplicate column: {', '.join(both)} is used and skipped")
    require(columns or result.get("skip"), "Expected columns or skip")
    return result


def parse_take(value, key):
    """Columns wanted from the second input of a join, whose keys are ``key``."""
    result = names(value, "take", empty=True)
    taken = [key] if isinstance(key, str) else key.values()
    for name in result:
        require(name not in taken, f"Column {name} is a join key, do not list it")
    return result


def parse_dedupe(key, keep):
    result = {}
    if isinstance(key, list):
        result["key"] = names(key, "dedupe")
    if keep is not None:
        require(
            isinstance(keep, dict)
            and len(keep) == 1
            and set(keep) <= {"latest", "oldest"},
            "Expected keep as {latest: column} or {oldest: column}",
        )
        order, column = next(iter(keep.items()))
        result["keep"] = {str(order): old_name(column, f"keep.{order}")}
    return result


def parse_metrics(value):
    require(isinstance(value, dict) and value, "Expected metrics as a mapping")
    result = {}
    for name, expr in value.items():
        name = new_name(name, "metric name")
        require(
            isinstance(expr, str) and expr.strip(),
            "Expected text for metric (quote numeric or boolean text)",
        )
        result[name] = str(expr)
    return result


def parse_groups(value, metrics):
    """``group_by`` text as before, or a mapping of name to expression."""
    if isinstance(value, str):
        return value
    require(
        isinstance(value, dict),
        'Write group_by as text such as "name, d", or as a mapping of names to expressions',
    )
    result = {}
    for name, expr in value.items():
        name = new_name(name, "group name")
        require(name not in metrics, f"Duplicate column name {name}")
        require(
            isinstance(expr, str) and expr.strip(),
            f"Expected text for group_by.{name} (quote numeric or boolean text)",
        )
        result[name] = str(expr)
    return result


def keys(step):
    key = step["key"]
    return [key] if isinstance(key, str) else list(key)


# Operations


def available(data):
    return f"available {', '.join(data.column_names)}"


def reading():
    """Expressions can read and nothing else."""
    return (
        SQLOptions()
        .with_allow_ddl(False)
        .with_allow_dml(False)
        .with_allow_statements(False)
    )


def selection(expressions, source):
    """``SELECT expr AS name, ...`` over one registered input."""
    # The newline keeps a trailing comment from hiding the alias.
    fields = ", ".join(f"{expr}\n AS {quote(name)}" for name, expr in expressions)
    return f"SELECT {fields} FROM {quote(source)}"


def select(ctx, expressions, source):
    query = selection(expressions, source)
    return run_date.plan(ctx, query, options=reading())


def reason(exc):
    return str(exc).removeprefix("DataFusion error: ")


def single(ctx, source, expr, label):
    """One expression, so that it cannot add columns or clauses of its own."""
    try:
        ctx.table(source).parse_sql_expr(expr)
    except Exception as exc:
        raise SettingsError(f"{label}: {reason(exc)}") from exc


def row_expression(ctx, source, name, expr):
    """Allow one value per row, the same on every run."""
    label = f"Column {name}"
    single(ctx, source, expr, label)
    try:
        plan = select(ctx, [("__value", expr)], source).logical_plan()
    except Exception as exc:
        raise SettingsError(f"{label}: {reason(exc)}") from exc
    children = plan.inputs()
    text = plan.display_indent()
    if (
        type(plan.to_variant()).__name__ != "Projection"
        or len(plan.to_variant().projections()) != 1
        or len(children) != 1
        or type(children[0].to_variant()).__name__ != "TableScan"
        or re.search(r"(?m)^ *Subquery:", text)
    ):
        raise SettingsError(
            f"{label} must be calculated row by row. "
            "Aggregates, windows, subqueries and unnest are not allowed"
        )
    if found := re.search(VOLATILE, re.sub(r'Utf8\w*\("(?:[^"\\]|\\.)*"\)', "", text)):
        raise SettingsError(
            f"{label} cannot use {found[1]}() because it changes between runs"
        )


class Unconvertible(ValueError):
    """A strict conversion failure which knows how many values it concerns."""

    def __init__(self, message, bad):
        super().__init__(message)
        self.bad = bad


def convert(name, values, target):
    try:
        return table_step.convert(name, values, target)
    except ValueError as exc:
        if isinstance(exc, memory.LimitExceeded):
            raise
        bad = table_step.unconvertible(values, target)
        raise Unconvertible(str(exc), bad) from None


def tidy(step, inputs):
    """Rename, retype, drop and add columns. The row count never changes."""
    source, data = next(iter(inputs.items()))
    spec, skip = step["columns"], step.get("skip", [])
    mapping = {
        c.get("from", name): name for name, c in spec.items() if "sql" not in c
    }
    for column in [*mapping, *skip]:
        if column not in data.column_names:
            raise SettingsError(
                f"Unknown column {column} in the step columns, {available(data)}"
            )
    computed = [(name, c["sql"]) for name, c in spec.items() if "sql" in c]
    table_step.kept(data.column_names, skip, len(computed))
    # Untouched columns may already differ only by case. A rename or a new
    # column may not add another such pair.
    final = [mapping.get(c, c) for c in data.column_names if c not in skip]
    final += [name for name, _ in computed]
    changed = {n for o, n in mapping.items() if n != o} | {n for n, _ in computed}
    folded = [n.casefold() for n in final]
    for name in changed:
        if folded.count(name.casefold()) > 1:
            raise SettingsError(f"Duplicate column name {name} in the step columns")
    arrays, out = [], []
    for incoming, field in zip(data.column_names, data.schema):
        if incoming in skip:
            continue
        name = mapping.get(incoming, incoming)
        values = data[incoming]
        dtype = field.type
        if target := spec.get(name, {}).get("type"):
            if "sql" not in spec[name]:
                values = convert(name, values, target)
                dtype = values.type
        arrays.append(values)
        out.append(pa.field(name, dtype, field.nullable))
    if computed:
        # One partition keeps the rows in their incoming order.
        ctx = memory.session(partitions=1)
        local, localized = run_date.localize(
            {source: data}, [expr for _, expr in computed]
        )
        ctx.from_arrow(local[source], name=source)
        for name, expr in computed:
            row_expression(ctx, source, name, expr)
        temporary = [(f"__value{i}", expr) for i, (_, expr) in enumerate(computed)]
        try:
            plan = select(ctx, temporary, source)
        except Exception as exc:
            raise SettingsError(reason(exc)) from exc
        names = {f"__value{i}": name for i, (name, _) in enumerate(computed)}
        safe_sql.check(plan, local, names)
        query = selection(temporary, source)
        values = dates.collect(ctx, source, query, plan, reading())
        if localized:
            values = run_date.restore(values)
        for i, (name, _) in enumerate(computed):
            column = storable(values.column(i))
            if target := spec[name].get("type"):
                column = convert(name, column, target)
            arrays.append(column)
            out.append(pa.field(name, column.type))
    result = pa.Table.from_arrays(arrays, schema=pa.schema(out))
    return table_step.follow_embedding(result, mapping)


def unviewed(t):
    """The type without DataFusion's views, which Arrow cannot take rows from."""
    if pa.types.is_string_view(t):
        return pa.large_string()
    if pa.types.is_binary_view(t):
        return pa.large_binary()
    if pa.types.is_list(t) or pa.types.is_large_list(t):
        make = pa.list_ if pa.types.is_list(t) else pa.large_list
        return make(t.value_field.with_type(unviewed(t.value_type)))
    if pa.types.is_struct(t):
        return pa.struct([f.with_type(unviewed(f.type)) for f in t])
    if pa.types.is_map(t):
        item = t.item_field.with_type(unviewed(t.item_type))
        return pa.map_(unviewed(t.key_type), item)
    return t


def storable(column):
    """What a later step and a table can take.

    Views become plain types. Tables hold microseconds, so nanoseconds are
    narrowed when nothing is lost.
    """
    if (plain := unviewed(column.type)) != column.type:
        return column.cast(plain)
    if pa.types.is_timestamp(column.type) and column.type.unit == "ns":
        try:
            return column.cast(pa.timestamp("us", column.type.tz), safe=True)
        except pa.ArrowInvalid:
            pass
    return column


def groups(step):
    """The GROUP BY part and the leading SELECT list of an aggregate step."""
    group = step.get("group_by", "")
    if isinstance(group, str):
        return (group + ", " if group else ""), group
    items = list(group.items())
    return (
        "".join(f"{expr}\n AS {quote(name)}, " for name, expr in items),
        ", ".join(str(i) for i in range(1, len(items) + 1)),
    )


def aggregate_query(step, source):
    selected, group = groups(step)
    return f"SELECT {selected}{step['metrics']} FROM {quote(source)}" + (
        f" GROUP BY {group}" if group else ""
    )


def check_groups(step, ctx, source):
    group = step.get("group_by", "")
    if isinstance(group, dict):
        for name, expr in group.items():
            single(ctx, source, expr, f"Group {name}")


def distinct_names(names, inputs):
    """As in tidy: only columns which already differ by case alone may stay."""
    old = {name for data in inputs.values() for name in data.column_names}
    folded = [name.casefold() for name in names]
    for name in names:
        if name not in old and folded.count(name.casefold()) > 1:
            raise SettingsError(f"Duplicate column name {name} in the step columns")


def codes(data, column):
    """Equal values get one number. NULL is a value, and -0 equals 0."""
    values = data[column]
    if pa.types.is_dictionary(values.type):
        values = values.cast(values.type.value_type)
    if pa.types.is_string_view(values.type):
        values = values.cast(pa.large_string())
    elif pa.types.is_binary_view(values.type):
        values = values.cast(pa.large_binary())
    if pa.types.is_nested(values.type):
        raise SettingsError(f"Dedupe column {column} must hold single values")
    if pa.types.is_null(values.type):
        values = values.cast(pa.int64())
    encoded = pc.dictionary_encode(normalized(values), null_encoding="encode")
    return encoded.combine_chunks().indices


def sequence(length):
    return pc.subtract(pc.cumulative_sum(pa.repeat(pa.scalar(1, pa.int64()), length)), 1)


def changes(*columns):
    """Mark the first row of each run of equal values in sorted columns."""
    length = len(columns[0])
    mark = pa.repeat(False, length - 1)
    for column in columns:
        mark = pc.or_(
            mark, pc.not_equal(column.slice(1), column.slice(0, length - 1))
        )
    return pa.concat_arrays([pa.array([True]), mark])


def grouped(data, names_):
    """Rows ordered by key, with the number of each row's key group."""
    for name in names_:
        if name not in data.column_names:
            raise SettingsError(f"Unknown key {name}, {available(data)}")
    # Measured on 4.5 million rows. Refuse before allocating, not after.
    memory.check(extra_bytes=len(data) * (80 + 16 * len(names_)))
    table = pa.table(
        {f"k{i}": codes(data, name) for i, name in enumerate(names_)}
    )
    order = pc.sort_indices(
        table, sort_keys=[(c, "ascending") for c in table.column_names]
    )
    table = table.take(order)
    first = changes(*(c.combine_chunks() for c in table.columns))
    group = pc.subtract(pc.cumulative_sum(first.cast(pa.int64())), 1)
    return order, group


def content(column):
    """A sortable form of a column, to choose among rows that tie."""
    if pa.types.is_dictionary(column.type):
        column = column.cast(column.type.value_type)
    if pa.types.is_string_view(column.type):
        column = column.cast(pa.large_string())
    elif pa.types.is_binary_view(column.type):
        column = column.cast(pa.large_binary())
    if not pa.types.is_nested(column.type):
        try:
            pc.sort_indices(column.slice(0, 1))
            return column
        except pa.ArrowException:
            pass
    return pa.chunked_array([pa.array([str(v) for v in column], pa.string())])


def winners(data, step):
    """Choose one row per key.

    Returns the chosen row numbers, the key groups in sorted order and, per
    chosen group, whether several rows had the winning value.
    """
    order, group = grouped(data, keys(step))
    ((direction, column),) = step["keep"].items()
    if column not in data.column_names:
        raise SettingsError(f"Unknown column {column} in keep, {available(data)}")
    values = data[column]
    if pa.types.is_dictionary(values.type):
        values = values.cast(values.type.value_type)
    if pa.types.is_string_view(values.type):
        values = values.cast(pa.large_string())
    if pa.types.is_nested(values.type):
        raise SettingsError(f"Column {column} cannot be ordered")
    if pa.types.is_null(values.type):
        values = values.cast(pa.int64())
    memory.check(extra_bytes=values.nbytes + len(data) * 120)
    # Ranks put NaN above every number and NULL above NaN.
    score = pc.rank(normalized(values), tiebreaker="dense").cast(pa.int64())
    latest = direction == "latest"
    if latest and values.null_count:
        score = pc.if_else(pc.is_valid(values.combine_chunks()), score, 0)
    if isinstance(score, pa.ChunkedArray):
        score = score.combine_chunks()
    table = pa.table(dict(group=group, score=score.take(order), row=order))
    table = table.take(
        pc.sort_indices(
            table,
            sort_keys=[
                ("group", "ascending"),
                ("score", "descending" if latest else "ascending"),
                ("row", "ascending"),
            ],
        )
    ).combine_chunks()
    memory.check()
    sorted_group = table["group"].combine_chunks()
    sorted_score = table["score"].combine_chunks()
    best = sorted_score.filter(changes(sorted_group)).take(sorted_group)
    top = table.filter(pc.equal(sorted_score, best)).combine_chunks()
    top_group = top["group"].combine_chunks()
    count = pc.value_counts(top_group)
    tied_groups = count.field("values").filter(pc.greater(count.field("counts"), 1))
    chosen = top["row"].combine_chunks().filter(changes(top_group))
    if len(tied_groups):
        # The same rows in any order give the same choice: compare contents.
        tied = top.filter(pc.is_in(top_group, value_set=tied_groups))
        rows = tied["row"].combine_chunks()
        memory.check(extra_bytes=data.nbytes * len(rows) // len(data))
        compared = pa.table(
            [tied["group"], *(content(data[c].take(rows)) for c in data.column_names)],
            names=["group", *(f"c{i}" for i in range(data.num_columns))],
        )
        ranked = pc.sort_indices(
            compared, sort_keys=[(c, "ascending") for c in compared.column_names]
        )
        picked = rows.take(ranked).filter(
            changes(compared["group"].combine_chunks().take(ranked))
        )
        single_group = pc.invert(
            pc.is_in(top_group.filter(changes(top_group)), value_set=tied_groups)
        )
        chosen = pa.concat_arrays([chosen.filter(single_group), picked])
    return chosen, order, group, tied_groups


def keep(step, data, stats=None):
    """One row per key: the latest or oldest, in the incoming order."""
    if not len(data):
        for name in [*keys(step), *step["keep"].values()]:
            if name not in data.column_names:
                raise SettingsError(f"Unknown column {name}, {available(data)}")
        if stats is not None:
            stats.update(duplicate_keys=0, ties=0)
        return data
    chosen, _, group, tied = winners(data, step)
    if stats is not None:
        size = pc.value_counts(group).field("counts")
        stats.update(
            duplicate_keys=pc.sum(pc.greater(size, 1)).as_py() or 0, ties=len(tied)
        )
    memory.check(extra_bytes=data.nbytes * len(chosen) // len(data))
    mask = pc.is_in(sequence(len(data)), value_set=chosen)
    return data.filter(mask)
