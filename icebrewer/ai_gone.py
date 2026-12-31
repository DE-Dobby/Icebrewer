"""A column which is gone from a file: what our code can do about it itself.

The AI needs the data or the column to work with. These need neither: the job
reads another column in its place, or it calculates without the column.
"""

import pyarrow as pa
import pyarrow.compute as pc

from . import ai_edit, ai_guess, ai_sums
from .ai_calc import source_of

NOWHERE = "\x00"  # A name which no column has.


def mentions(graph, column):
    """Whether a step of the job reads the column."""
    return ai_edit.rename_column(graph, column, NOWHERE) != ai_edit.copy(graph)


def without(graph, column):
    """The job without what reads the column, or None where that cannot be done:
    a sum or a group of it goes, and so does a condition on it."""
    said = lambda sql: ai_edit.rename_identifier(str(sql), column, NOWHERE) != str(sql)
    found = ai_edit.copy(graph)
    for key in list(found):
        step = found[key]
        if step["type"] == "filter" and said(step.get("condition", "")):
            found = ai_edit.remove_node(found, key)
        elif step["type"] == "aggregate":
            metrics, groups = step.get("metrics"), step.get("group_by")
            if isinstance(metrics, dict):
                metrics = {n: v for n, v in metrics.items() if not said(v)}
            elif isinstance(metrics, str):
                metrics = "\n".join(
                    line for line in metrics.split("\n")
                    if not said(line.partition(":")[2] or line)
                )
            if isinstance(groups, dict):
                groups = {n: v for n, v in groups.items() if not said(v)}
            elif isinstance(groups, list):
                groups = [v for v in groups if v != column and not said(v)]
            elif isinstance(groups, str) and (groups == column or said(groups)):
                groups = []
            if step.get("metrics") and not metrics:
                return None  # Nothing would be left to add up.
            for name, value in (("metrics", metrics), ("group_by", groups)):
                if name in step:
                    step[name] = value
        elif step["type"] == "tidy":
            step["columns"] = {
                name: spec for name, spec in (step.get("columns") or {}).items()
                if not (
                    spec.get("from", name) == column or said(spec.get("sql", ""))
                )
            }
    if found == ai_edit.copy(graph) or mentions(found, column):
        return None
    return found


def asked(now, column, mended, calculate):
    """A way without ``column`` which takes a filter out counts rows the filter
    kept out: that is asked first, with the numbers.

    Returns the graph to show, its calculation and the questions. Where another
    column of the same source holds all the filter compares with, the graph
    shown keeps the filter on that column. ``calculate`` calculates a graph."""
    gone = [
        k for k, s in now.items()
        if s["type"] == "filter" and k not in mended
        and mentions({k: s}, column)
    ]
    calc = calculate(mended)
    if not gone or calc.late:
        return mended, calc, []
    key = gone[0]
    condition = str(now[key]["condition"])
    shown, shown_calc = mended, calc
    options = []
    other = holding(now, key, column, calc)
    if other:
        kept = ai_edit.rename_column(now, column, other)
        kept_calc = calculate(kept)
        if not (kept_calc.late or kept_calc.errors):
            shown, shown_calc = kept, kept_calc
            options.append((
                "with",
                ("aiQFilterGoneKeep", dict(column=other, **numbers(kept, kept_calc, key))),
                ai_guess.keep,
            ))
    options.append((
        "without",
        # What the filter read is what is counted without it.
        ("aiQFilterGoneDrop", numbers(mended, calc, now[key]["inputs"][0])),
        ai_guess.keep if not options else lambda graph: ai_edit.copy(mended),
    ))
    item = ai_guess.question(
        f"gone:{key}",
        ("aiQFilterGone", dict(condition=condition, column=column)),
        options,
        # Nothing is chosen for the person where only the larger result is left.
        selected="with" if len(options) > 1 else None,
    )
    return shown, shown_calc, [dict(item, important=True)]


def holding(now, key, column, calc):
    """A column of the same source which no step names and which holds every
    value the filter compares with."""
    values = set(ai_guess.literals(str(now[key]["condition"])))
    values = {v[1:-1] if v.startswith("'") else v for v in values}
    above = key
    while now[above].get("inputs"):
        above = now[above]["inputs"][0]
    table = calc.data.get(above)
    if table is None or not values:
        return None
    for name in table.column_names:
        if mentions(now, name):
            continue
        kind = table[name].type
        if pa.types.is_dictionary(kind):
            kind = kind.value_type
        if not (pa.types.is_string(kind) or pa.types.is_large_string(kind)
                or pa.types.is_string_view(kind)):
            continue
        if values <= set(pc.unique(table[name].cast(pa.string())).to_pylist()):
            return name
    return None


def numbers(graph, calc, counted):
    """The rows of the step ``counted``, and the totals each table is given."""
    rows = calc.data.get(counted)
    totals = []
    for load, step in graph.items():
        if step["type"] != "load":
            continue
        table = calc.data.get(source_of(graph, load))
        if table is None:
            continue
        for name in table.column_names:
            kind = table[name].type
            if not ai_sums.additive(graph, load, name, calc.data):
                continue
            if pa.types.is_integer(kind) or pa.types.is_floating(kind) or pa.types.is_decimal(kind):
                totals.append(f"{name} {pc.sum(table[name]).as_py() or 0:,}")
    return dict(
        rows="-" if rows is None else f"{len(rows):,}",
        totals=", ".join(totals[:4]) or "-",
    )
