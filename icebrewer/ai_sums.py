"""Which numbers of a result may be added up. The sum of averages, of ratios,
of running totals, of prices of one piece or of years says nothing, and saying
it misleads: only what is certainly additive is summed.

SQL is read by the engine's own parser, from the plan it makes of it, so that
how it is written makes no difference. Where the plan holds anything which is
not known to add up, there is no sum."""

import re

import pyarrow as pa
import pyarrow.compute as pc

from . import ai_edit, calculation
from .calculation import CONST, NO

# Names which say that a number of the data is no amount. A name of rows is
# another rule (ai_calc.ID_COLUMN).
NOT_ADDED = re.compile(
    r"(?i)(?<![a-z])(?:avg|average|mean|median|min|max|rate|ratio|pct|percent|"
    r"share|age|year|month|day|rank|unit_?price)(?![a-z])"
    r"|평균|비율|율$|률$|단가|최대|최소|순위|연도|년도|나이|월$"
)


def counts(table, column):
    """Whether the values of a column are nearly all different and rise like a
    counter: the numbers of rows, whatever they are called."""
    if table is None or column not in table.column_names:
        return False
    values = table[column]
    if pa.types.is_dictionary(values.type):
        values = values.cast(values.type.value_type)
    kind = values.type
    if not (pa.types.is_integer(kind) or pa.types.is_decimal(kind) and not kind.scale):
        return False
    values = values.drop_null()
    size = len(values)
    different = pc.unique(values)
    if size < 3 or len(different) < 0.95 * size:
        return False
    # Counted on by one: most numbers have the next one among the others.
    ordered = different.take(pc.sort_indices(different)).cast(pa.int64(), safe=False)
    steps = pc.pairwise_diff(ordered).drop_null()
    return (pc.sum(pc.equal(steps, 1)).as_py() or 0) >= 0.5 * len(steps)


def additive(graph, key, column, data, chosen=False, depth=0):
    """Whether the sum of ``column``, as the step ``key`` gives it, means
    something. Followed back to the step which made the number.

    ``data``: {step: its rows}. ``chosen``: the number is summed by a step of
    the job, so a column of the data is as the person chose to add it."""
    step = graph.get(key)
    if step is None or depth > 50:
        return False
    kind, inputs = step["type"], step.get("inputs") or []

    def up(name, wanted=column):
        return additive(graph, name, wanted, data, chosen, depth + 1)

    if kind in ("load", "check") and isinstance(step.get("columns"), dict):
        column = (step["columns"].get(column) or {}).get("from", column)
    if not inputs:  # The data.
        return kind != "python" and (
            chosen or not (NOT_ADDED.search(column) or counts(data.get(key), column))
        )
    if kind in ("load", "check", "filter", "dedupe"):
        return up(inputs[0], column)
    if kind == "union":
        # Parts which count different things, a total beside its rows say,
        # would be added twice.
        from .ai_tables import grouping

        if len({tuple(grouping(graph, n)) for n in inputs}) > 1:
            return False
    if kind in ("join", "union"):
        having = [
            n for n in inputs if n in data and column in data[n].column_names
        ] or inputs[:1]
        if kind == "join":
            having = having[:1]
        return all(up(n, column) for n in having)
    if kind == "aggregate":
        metrics = ai_edit.metric_lines(step.get("metrics") or {})
        if column not in metrics:
            return False  # A column it groups by.
        return _judged(
            graph, data, {"t": inputs[0]}, (column, str(metrics[column])), chosen, depth
        )
    if kind == "tidy":
        spec = (step.get("columns") or {}).get(column)
        if spec and "sql" in spec:
            return _judged(
                graph, data, {"t": inputs[0]}, (column, str(spec["sql"])), chosen, depth
            )
        return up(inputs[0], (spec or {}).get("from", column))
    if kind == "sql":
        return _judged(
            graph, data, {n: n for n in inputs}, (column, None, step.get("query", "")),
            chosen, depth,
        )
    return False


def _judged(graph, data, names, wanted, chosen, depth):
    """Whether the column of one query adds up. ``names``: {name in the query:
    step}. ``wanted``: (column, expression) or (column, None, query)."""
    column = wanted[0]
    try:
        schemas = {name: data[step].schema for name, step in names.items()}
        query = wanted[2] if len(wanted) == 3 else None
        value = calculation.part().adds_up(schemas, column, wanted[1], query)
    except BaseException as exc:  # What cannot be read is not added up.
        if not isinstance(exc, Exception) and type(exc).__name__ != "PanicException":
            raise
        return False
    if value in (NO, CONST):
        return False
    how, refs = value
    chosen = chosen or how != "row"
    found = [
        additive(graph, names[name], source, data, chosen, depth + 1)
        for name, source in refs
    ]
    return any(found) if how == "product" else all(found)


def added_up(graph, load, totals, data):
    """The totals of a table without those which mean nothing."""
    return {
        name: value for name, value in totals.items()
        if additive(graph, load, name, data)
    }
