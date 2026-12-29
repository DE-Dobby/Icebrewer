"""The DataFusion calculation part, the one Icebrewer ships.

With :mod:`.datafusion_session`, :mod:`.safe_sql` (arithmetic which DataFusion
would wrap around without a word), :mod:`.dates` (the run date and the range of
its date functions) and :mod:`.lineage_plan` it holds all which works around
DataFusion's own behaviour. Nothing else runs the user's SQL.
"""

import re
from itertools import product

import pyarrow as pa
from datafusion import SessionConfig, SessionContext, SQLOptions

from . import (
    datafusion_session,
    dates,
    lineage_plan,
    memory,
    safe_sql,
    step_keys,
)
from .calculation import Part
from .datafusion_errors import ERRORS
from .state import SettingsError

VOLATILE = r"(?<![\w.])(random|uuid)\(\)"

# A column with no value on any row has no type of its own, and some functions
# refuse that. These are the types tried in its place, a number first.
STAND_INS = (pa.int64(), pa.large_string(), pa.timestamp("us"), pa.bool_())
REFUSED_EMPTY = re.compile(r"\bNull\b|requires numeric|must be boolean")
INTERVAL = pa.month_day_nano_interval()


def unemptied(calculate, s, inputs, stats):
    """Run a step. An empty column must not fail what works once it has values."""
    try:
        result, failure = calculate(s, inputs, stats), None
    except memory.LimitExceeded:
        raise
    except Exception as exc:
        # Only such a failure is tried again, so a mistake keeps its message.
        if not REFUSED_EMPTY.search(str(exc)):
            raise
        result, failure = None, exc
    # Adding an interval to an empty date column makes a column of intervals.
    if not failure and INTERVAL not in result.schema.types:
        return result
    for typed in _typed_stand_ins(s, inputs):
        try:
            found = _emptied(calculate(s, typed, stats), inputs)
        except memory.LimitExceeded:
            raise
        except Exception:
            continue
        if INTERVAL not in found.schema.types:
            return found
    if failure:
        raise failure
    return result


def _typed_stand_ins(s, inputs):
    """The inputs with types given to the empty columns which the step names."""
    text = str(s).casefold()
    names = list(
        dict.fromkeys(
            field.name
            for data in inputs.values()
            for field in data.schema
            if pa.types.is_null(field.type) and field.name.casefold() in text
        )
    )
    if not names:
        return
    # Each its own type for a few columns, else one for all.
    choices = (
        product(STAND_INS, repeat=len(names))
        if len(names) <= 3
        else ((t,) * len(names) for t in STAND_INS)
    )
    for types in choices:
        chosen = dict(zip(names, types))
        yield {
            key: pa.table(
                {
                    field.name: pa.nulls(len(data), chosen[field.name])
                    if pa.types.is_null(field.type) and field.name in chosen
                    else data[field.name]
                    for field in data.schema
                }
            )
            for key, data in inputs.items()
        }


def _emptied(result, inputs):
    """A result column without a value is empty again, not of the stand-in type."""
    typed = {
        field.name
        for data in inputs.values()
        for field in data.schema
        if not pa.types.is_null(field.type)
    }
    for i, name in enumerate(result.column_names):
        if name not in typed and result.column(i).null_count == len(result):
            result = result.set_column(i, name, pa.nulls(len(result)))
    return result


def options():
    """SQL can read and nothing else."""
    return (
        SQLOptions()
        .with_allow_ddl(False)
        .with_allow_dml(False)
        .with_allow_statements(False)
    )


def selection(expressions, source):
    """``SELECT expr AS name, ...`` over one registered input."""
    # The newline keeps a trailing comment from hiding the alias.
    fields = ", ".join(f"{expr}\n AS {step_keys.quote(name)}" for name, expr in expressions)
    return f"SELECT {fields} FROM {step_keys.quote(source)}"


def select(ctx, expressions, source):
    query = selection(expressions, source)
    return dates.bound_sql(ctx, query, options=options())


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


def empty_tables(ctx, schemas):
    for name, schema in schemas.items():
        ctx.from_arrow(pa.Table.from_batches([], schema=schema), name=name)
    return ctx


class DataFusion(Part):
    errors = ERRORS

    def calculate(self, step, inputs, stats):
        return unemptied(super().calculate, step, inputs, stats)

    def select(self, step, sql, tables, added=None):
        kind = step["type"]
        source = next(iter(tables))
        ctx = datafusion_session.session()
        for name, data in tables.items():
            ctx.from_arrow(data, name=name)
        if kind == "aggregate" and isinstance(groups := step.get("group_by"), dict):
            for name, expr in groups.items():
                single(ctx, source, expr, f"Group {name}")
        limits = options()
        try:
            plan = dates.bound_sql(ctx, sql, options=limits)
        except Exception as exc:
            # For a construct it lacks, DataFusion prints its whole parsed tree.
            said = re.sub(
                r"(Unsupported ast node \w+)\b.*", r"\1", str(exc), flags=re.S
            )
            raise SettingsError(said) from exc
        if kind == "aggregate":
            step_keys.distinct_names(plan.schema().names, tables)
        if kind in ("sql", "filter", "aggregate"):
            safe_sql.check(plan, tables, {added: None} if added else {})
        return dates.collect(
            ctx,
            source if kind in ("filter", "aggregate") else None,
            sql,
            plan,
            limits,
            # A filter's dates are only compared, so they can stay dates.
            as_dates=kind == "filter",
        )

    def compute(self, source, table, columns):
        # One partition keeps the rows in their incoming order.
        ctx = datafusion_session.session(partitions=1)
        ctx.from_arrow(table, name=source)
        for name, expr in columns:
            row_expression(ctx, source, name, expr)
        temporary = [(f"__value{i}", expr) for i, (_, expr) in enumerate(columns)]
        try:
            plan = select(ctx, temporary, source)
        except Exception as exc:
            raise SettingsError(reason(exc)) from exc
        names = {f"__value{i}": name for i, (name, _) in enumerate(columns)}
        safe_sql.check(plan, {source: table}, names)
        query = selection(temporary, source)
        return dates.collect(ctx, source, query, plan, options())

    def columns(self, sql, schemas):
        ctx = empty_tables(SessionContext(), schemas)
        try:
            return dates.bound_sql(ctx, sql, options=options()).schema()
        except Exception as exc:
            raise SettingsError(reason(exc)) from exc

    def lineage(self, sql, schemas):
        return lineage_plan.query(sql, schemas)

    def summarizes(self, sql, schemas):
        ctx = empty_tables(datafusion_session.session(), schemas)
        shown = ctx.sql(sql).logical_plan().display_indent()
        return bool(re.search(r"^\s*(Aggregate|WindowAggr|Distinct)\b", shown, re.M))

    def functions(self):
        ctx = SessionContext(SessionConfig().with_information_schema(True))
        found = ctx.sql("SELECT routine_name FROM information_schema.routines")
        return sorted(set(found.to_arrow_table().column(0).to_pylist()))
