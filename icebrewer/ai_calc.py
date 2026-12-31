"""A draft calculated over the real data. Nothing is saved.

This is the preview of the command line. Steps which run code or call a model
are never run for a draft, and nor is what follows them.
"""

import re
import time

import pyarrow as pa
import pyarrow.compute as pc

from . import (
    ai_bounded,
    ai_sums,
    connections,
    engine,
    files,
    flow,
    integrity,
    memory,
    pipeline,
    preview,
    privacy,
    step_action,
    step_input,
    table_step,
)
from .ai_draft import Rejected, bare

NOT_RUN = ("python", "collect", "split", "embed")
ROWS = 20
# What says that today's data breaks a rule of the table, not that the draft
# is wrong.
DATA_ERRORS = re.compile(r"Duplicate key|Null key|already exists")
IDENTIFIER = re.compile(r"(?i)(^|_)id$|번호|코드|(^|_)code$|(^|_)no$")


class Calculation:
    def __init__(self):
        self.data, self.records = {}, {}
        self.loaded = {}  # Load -> the rows as its table would get them.
        self.errors = {}  # Step -> why it could not be calculated.
        self.checks = {}  # Load -> the outcome of each of its rules.
        self.skipped, self.blocked = set(), set()
        self.other = []  # Errors of no step.
        # Load -> the existing table has other columns than the result.
        self.columns = {}
        self.memory = False
        # "time" or "memory": the limit of a preview was reached, so nothing
        # was calculated and nothing checked.
        self.late = None


def check_of(graph, load):
    above = graph[load].get("inputs", [None])[0]
    return above if graph.get(above, {}).get("type") == "check" else None


def source_of(graph, load):
    """The step whose rows a table is given."""
    check = check_of(graph, load)
    return graph[check or load]["inputs"][0]


def differ(result, steps, cat):
    """Loads which stop because the table they fill has other columns."""
    used = {s["table"] for s in steps.values() if s["type"] == "load"}
    for key, step in steps.items():
        if step["type"] != "load" or key not in result.errors or cat is None:
            continue
        above = source_of(steps, key)
        name = step["table"]
        if above not in result.data or not cat.table_exists(name):
            continue
        held = cat.load_table(name).schema().as_arrow().names
        renamed = table_step.renames(step)
        given = [
            renamed.get(n, n) for n in result.data[above].column_names
            if n not in step.get("skip", ())
        ]
        missing = [n for n in held if n not in given]
        new = [n for n in given if n not in held]
        if not (missing or new):
            continue
        number = 2
        while f"{name}_{number}" in used or cat.table_exists(f"{name}_{number}"):
            number += 1
        result.columns[key] = dict(
            table=name, missing=missing, new=new, free=f"{name}_{number}"
        )


def calculate(graph, root, base, rule=None, date=None):
    """``calculate_here`` in a process which has a time and a memory limit."""
    if rule is pipeline.KEEP:
        rule = None
    try:
        kind, value, secrets = ai_bounded.run(
            ("calculate_here",
             ({k: bare(s) for k, s in graph.items()}, root, base, rule, date)),
            root,
        )
    except ai_bounded.Late as reached:
        return unfinished(str(reached))
    except ai_bounded.Broke:
        raise Rejected.why("aiWhyCalculation") from None
    privacy._read.update(secrets)
    if kind == "late":
        return unfinished(value)
    if kind == "rejected":
        message, key, words = value
        raise Rejected(message, key, **words)
    if kind == "failed":
        raise ValueError(value)
    if value.memory:
        return unfinished("memory")
    return value


PROBING = 20  # Seconds for trying the choices of a draft.


def probe(graphs, root, base, rule=None, date=None, ask_columns=False):
    """Whether each graph can be calculated: True, False, or None where there
    was no time to find out."""
    if rule is pipeline.KEEP:
        rule = None
    graphs = [{k: bare(s) for k, s in g.items()} for g in graphs]
    try:
        kind, value, secrets = ai_bounded.run(
            ("probe_here", (graphs, root, base, rule, date, ask_columns, PROBING)),
            root,
        )
    except (ai_bounded.Late, ai_bounded.Broke):
        return [None] * len(graphs)
    privacy._read.update(secrets)
    return value if kind == "done" else [None] * len(graphs)


def probe_here(graphs, root, base, rule, date, ask_columns, seconds):
    began, found = time.monotonic(), []
    for graph in graphs:
        if time.monotonic() - began > seconds:
            found.append(None)
            continue
        try:
            calc = calculate_here(graph, root, base, rule, date)
            found.append(None if calc.memory else not failed(calc, ask_columns))
        except memory.LimitExceeded:
            found.append(None)
        except Exception:
            found.append(False)
    return found


def unfinished(reason):
    found = Calculation()
    found.late = reason
    return found


def calculate_here(graph, root, base, rule=None, date=None):
    result = Calculation()
    steps = step_action.cleaned({k: bare(s) for k, s in graph.items()})
    dropped = {k for k, s in steps.items() if s["type"] in NOT_RUN}
    result.skipped = {
        k for k in steps if dropped & files.ancestors(steps, k)
    }
    run = {}
    for k, s in steps.items():
        if k in result.skipped or s["type"] == "check":
            continue
        if s["type"] == "load":
            # The rules are judged here, so that the rows are seen even when
            # one of them fails.
            s = dict(s, inputs=[source_of(steps, k)])
        run[k] = s
    if not run:
        return result
    text = pipeline.render("{}", run, pipeline.KEEP if rule is None else rule)
    with connections.project(root):
        doc = flow.same_names(pipeline.compile_graph(pipeline.parse(text)), run)
        shaped, left = {}, {}
        try:
            report = preview.verify(
                doc,
                base,
                root,
                keep=result.data,
                shaped=shaped,
                left=left,
                hints=step_input.job_hints(root, steps),
                date=date if doc.get("run_date") else None,
            )
        except BaseException as exc:
            # A fault inside the engine is no Exception, and would end the
            # thread of a request without a word.
            if type(exc).__name__ != "PanicException":
                raise
            raise Rejected.why("aiWhyCalculation") from exc
        result.records = report["steps"]
        result.loaded = {
            k: shaped[s["table"]]
            for k, s in steps.items()
            if s["type"] == "load" and s["table"] in shaped
        }
        said = set()
        for k in engine.order(doc["steps"]):
            error = result.records.get(k, {}).get("error")
            if not error:
                continue
            said.add(error)
            if "Memory limit " in error:
                result.memory = True
            if any(d not in result.data for d in run[k].get("inputs", ())):
                result.blocked.add(k)
                continue
            place = doc["locations"].get(k, k)
            table = result.records[k].get("table")
            result.errors[k] = error.removeprefix(f"{place}: ").removeprefix(
                f"{table}: "
            )
        result.other = [e for e in report["errors"] if e not in said]
        if any("Memory limit " in e for e in result.other):
            result.memory = True
        cat = preview.readonly(root)
        differ(result, steps, cat)
        refs = integrity.References(cat, steps, {})
        refs.base, refs.later = base, True
        for k, s in steps.items():
            if s["type"] != "load" or k in result.skipped:
                continue
            check, above = check_of(steps, k), source_of(steps, k)
            if not check or above not in result.data:
                continue
            rule_of_table = {
                n: v for n, v in steps[check].items() if n in integrity.RULES and n != "search"
            }
            if rule_of_table:
                # As a run judges it: over what the table would then hold.
                table = result.data[above]
                new = shaped.get(s["table"])
                if new is None or s["table"] not in left:
                    new, full = table, table
                    load = dict(s, columns={}, skip=[])
                else:
                    full, load = left[s["table"]], s
                result.checks[k] = table_step.evaluate(
                    load, dict(rule_of_table, type="check"), full, new, table, refs
                )
    return result


def failed(calc, ask_columns=False):
    """The errors which make a draft unusable: not those of today's data, nor,
    with ``ask_columns``, other columns in a table, which the person decides."""
    found = [
        f"{k}: {error}"
        for k, error in calc.errors.items()
        if not (ask_columns and k in calc.columns)
        and not (
            calc.records.get(k, {}).get("table") and DATA_ERRORS.search(error)
        )
    ]
    return found + calc.other


def cells(table):
    return flow.cells(table)


def ordered(table):
    """The newest first where the first column is a date, else the largest
    first by the last number."""
    if not len(table) or not table.num_columns:
        return table
    first = table.schema.field(0)
    if pa.types.is_date(first.type) or pa.types.is_timestamp(first.type):
        return table.take(pc.sort_indices(table, [(first.name, "descending")]))
    for field in reversed(table.schema):
        if number(field):
            return table.take(pc.sort_indices(table, [(field.name, "descending")]))
    return table


def sorts(graph, key):
    """Whether the rows of ``key`` come in an order which a step asked for."""
    while key in graph:
        step = graph[key]
        if step["type"] == "sql":
            # Not the ORDER BY inside brackets, as of a window.
            query = step["query"]
            while (cut := re.sub(r"\([^()]*\)", " ", query)) != query:
                query = cut
            return bool(re.search(r"(?i)\border\s+by\b", query))
        if step["type"] != "check":
            return False
        key = step["inputs"][0]
    return False


def number(field):
    kind = field.type
    return (
        pa.types.is_integer(kind) or pa.types.is_floating(kind) or pa.types.is_decimal(kind)
    ) and not IDENTIFIER.search(field.name)


ID_COLUMN = re.compile(r"(^|_)(id|no)$|[a-z]Id$|번호$")


def totals(table):
    """The sum of each column of amounts and counts, as text."""
    found = {}
    for field in table.schema:
        # The sum of the numbers which name rows says nothing.
        if not number(field) or len(table) == 0 or ID_COLUMN.search(field.name):
            continue
        column = table[field.name]
        try:
            if pa.types.is_integer(field.type):
                column = column.cast(pa.decimal128(38, 0))
            value = pc.sum(column).as_py()
        except (pa.ArrowException, OverflowError):
            continue
        if value is not None:
            found[field.name] = str(value)
    return found


def columns(table):
    return [
        dict(name=f.name, type="unknown" if pa.types.is_null(f.type) else str(f.type))
        for f in table.schema
    ]


def table_target(graph, calc, load):
    """What a table would get, for the page."""
    step = graph[load]
    record = calc.records.get(load, {})
    above = source_of(graph, load)
    found = dict(
        key=load,
        table=step["table"],
        mode=step["mode"],
        new_table=False if load in calc.columns else record.get("new_table"),
        existing_rows=record.get("current") if record.get("new_table") is False else None,
        rows=None,
        columns=[],
        new_columns=[],
        sample=[],
        nulls={},
        totals={},
        before_totals=None,
        checks=[
            {k: c[k] for k in ("rule", "columns", "ok", "new", "existing") if k in c}
            for c in calc.checks.get(load, [])
        ],
        error=calc.errors.get(load),
    )
    if above not in calc.data:
        return found
    table = calc.loaded.get(load, calc.data[above])
    if not sorts(graph, above):
        table = ordered(table)
    found.update(
        rows=len(table),
        columns=columns(table),
        sample=cells(table.slice(0, ROWS)),
        totals=ai_sums.added_up(graph, load, totals(table), calc.data),
        nulls={
            n: table[n].null_count for n in table.column_names if table[n].null_count
        },
    )
    return found


def node_states(graph, calc):
    found = {}
    # Where there is no new file, the steps after say that too.
    idle = set()
    for k, record in calc.records.items():
        if record.get("status") == "no_new_files" and k in graph:
            idle |= {k, *files.ancestors(graph, k)}
    for k, s in graph.items():
        if calc.late or k in calc.skipped:
            found[k] = dict(state="not_calculated")
            continue
        if k in calc.errors:
            found[k] = dict(state="error", error=calc.errors[k])
            continue
        if k in calc.blocked:
            found[k] = dict(state="blocked")
            continue
        if s["type"] == "check":
            load = next(
                (n for n, t in graph.items() if t["type"] == "load" and t["inputs"] == [k]),
                None,
            )
            bad = any(not c["ok"] for c in calc.checks.get(load, ()))
            found[k] = dict(state="check_failed" if bad else "ok")
            continue
        above = source_of(graph, k) if s["type"] == "load" else k
        if above in calc.data:
            found[k] = dict(state="ok", rows=len(calc.data[above]))
        else:
            found[k] = dict(state="blocked")
    for k, state in found.items():
        if state["state"] == "blocked" and k in idle:
            found[k] = dict(state="no_new_files")
    return found


def step_difference(before, after):
    """The rows of one step before and after its change, some of each."""
    from collections import Counter

    cap = 200_000
    same_columns = before.column_names == after.column_names
    result = dict(
        columns=after.column_names,
        rows=[],
        marks=[],
        before=len(before),
        after=len(after),
        removed=None,
        added=None,
    )
    if not same_columns or len(before) > cap or len(after) > cap:
        result["rows"] = cells(after.slice(0, ROWS))
        result["marks"] = ["same"] * len(result["rows"])
        return result
    keys = lambda table: [tuple(row) for row in step_action.cells(table, 1000)]
    old, new = keys(before), keys(after)
    left = Counter(new)
    marks = []
    for row in old:
        if left[row]:
            left[row] -= 1
            marks.append("same")
        else:
            marks.append("removed")
    extra = +left
    result["removed"] = marks.count("removed")
    result["added"] = sum(extra.values())
    removed = [i for i, m in enumerate(marks) if m == "removed"]
    kept = [i for i, m in enumerate(marks) if m == "same"]
    shown = sorted(removed[: ROWS // 2] + kept[: ROWS - min(len(removed), ROWS // 2)])
    chosen = cells(before.take(pa.array(shown, pa.int64())))
    result["rows"] = chosen
    result["marks"] = [marks[i] for i in shown]
    if extra:
        positions = []
        remaining = Counter(extra)
        for i, row in enumerate(new):
            if remaining[row]:
                remaining[row] -= 1
                positions.append(i)
            if len(positions) >= ROWS // 2:
                break
        result["rows"] += cells(after.take(pa.array(positions, pa.int64())))
        result["marks"] += ["added"] * len(positions)
    return result
