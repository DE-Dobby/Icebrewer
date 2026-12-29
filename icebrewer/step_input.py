"""What a step editor asks about its input: columns, examples, values, counts.

Everything is read through the same path as Preview. Nothing is published.
"""

from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc

from .arrow_values import readable
from . import (
    catalog_browse,
    connections,
    engine,
    files,
    memory,
    pipeline,
    preview,
    run_date,
    storage,
)

# Inputs up to this size on local disk are read without asking.
SMALL = 10 * 1024 * 1024
# Inputs up to this size are still read while a run has the memory.
TINY = 1024 * 1024
VALUES = 200


def small(root, base, steps, keys, limit=None):
    """Whether reading these steps is cheap and stays on this computer."""
    limit = SMALL if limit is None else limit
    if connections.catalog(root) != "local":
        return False
    size = 0
    catalog = None
    for k in keys:
        step = steps[k]
        if step["type"] in ("database", "embed", "python"):
            return False
        if step["type"] == "file":
            pattern = files.pattern_for(base, step["path"])
            if not isinstance(pattern, Path):
                return False
            # As a run finds them, also names which the disk holds decomposed.
            for path in files.matches(pattern, base):
                size += path.stat().st_size
                if size > limit:
                    return False
        elif step["type"] == "iceberg":
            catalog = catalog or preview.readonly(root)
            name = storage.name(step["table"])
            if not catalog or not catalog.table_exists(name):
                return False
            table = catalog.load_table(name)
            snapshot = (
                table.snapshot_by_id(int(step["snapshot"]))
                if step.get("snapshot")
                else table.current_snapshot()
            )
            if snapshot:
                total = snapshot.summary.get("total-files-size")
                if total is None:
                    return False
                size += int(total)
    return size <= limit


def within_budget(root, base, steps, needed, load, work):
    """Read now, later on request, or after the run which has the memory."""
    waiting = {"deferred": True, "busy": True}
    tiny = small(root, base, steps, needed, TINY)
    if memory.busy() and (load or not tiny):
        return waiting
    if not load and not small(root, base, steps, needed):
        return {"deferred": True}
    if tiny:
        return work()
    try:
        with memory.yielding(to_apart=True):
            return work()
    except memory.RunStarted:
        return waiting


def job_hints(root, submitted):
    """How a run of the whole job reads its files, as far as it is written."""
    steps = {
        k: {n: v for n, v in s.items() if n not in ("x", "y") and not n.startswith("_")}
        for k, s in submitted.items()
    }
    try:
        document = pipeline.render("{}", steps)
        steps = pipeline.compile_graph(pipeline.parse(document))["steps"]
    except (KeyError, ValueError, TypeError, IndexError, AttributeError):
        pass  # An unfinished job cannot run yet.
    with connections.project(root):
        return files.reading_hints(steps, preview.readonly(root), tolerant=True)


def with_loads(steps, needed):
    """The needed steps, plus the loads that decide which files are new."""
    keep = set(needed)
    if any(steps[k].get("only_new") for k in needed):
        for k, s in steps.items():
            if s["type"] == "load" and s.get("table"):
                path = files.ancestors(steps, k)
                if needed & path:
                    keep |= path
    return keep


def subgraph(submitted, key, index=0):
    """The steps that produce one input of a step, as an executable document."""
    steps = {
        k: {n: v for n, v in s.items() if n not in ("x", "y") and not n.startswith("_")}
        for k, s in submitted.items()
    }
    step = steps.get(key)
    inputs = step.get("inputs", []) if step else []
    if not 0 <= index < len(inputs):
        raise ValueError("Choose an input for this step")
    parent = inputs[index]
    needed = files.ancestors(steps, parent)
    keep = with_loads(steps, needed)
    # The step being edited may be unfinished and is never executed here.
    # A pass-through filter keeps its place on the way to the load.
    stub = dict(type="filter", condition="TRUE", inputs=[parent])
    chosen = {k: stub if k == key else steps[k] for k in steps if k in keep}
    return chosen, parent, needed


def values(table, column, search):
    data = table[column]
    if pa.types.is_dictionary(data.type):
        data = data.cast(data.type.value_type)
    data = data.cast(pa.large_string())
    blank = data.null_count + (pc.sum(pc.equal(data, "")).as_py() or 0)
    counts = pc.value_counts(data.filter(pc.not_equal(data, "")))
    found = pa.table(
        dict(value=counts.field("values"), count=counts.field("counts"))
    ).combine_chunks()
    if search:
        found = found.filter(
            pc.match_substring(found["value"], search, ignore_case=True)
        )
    memory.check()
    top = found.sort_by([("count", "descending"), ("value", "ascending")])
    return dict(
        values=[[r["value"], r["count"]] for r in top.slice(0, VALUES).to_pylist()],
        distinct=len(found),
        blank=blank,
    )


def examples(table):
    result = {}
    for name in table.column_names:
        data = readable(table[name].slice(0, 100)).drop_null()
        if len(data) and not pa.types.is_nested(data.type):
            value = data[0].as_py()
            if value != "" and not isinstance(value, bytes):
                result[name] = catalog_browse.text(value, 40)
    return result


def count(table, parent, condition):
    kept = engine.transform(
        dict(type="filter", condition=condition, inputs=[parent]), {parent: table}
    )
    return dict(kept=len(kept), total=len(table))


def request(root, base, body, observed=None):
    """Answer a step editor about one input. Nothing is written or published."""
    mode = body["mode"]
    steps, parent, needed = subgraph(
        body["steps"], body["key"], int(body.get("input", 0))
    )

    def answer(table):
        if mode == "count":
            return count(table, parent, body["condition"])
        if mode == "values":
            return values(table, body["column"], str(body.get("search", "")))
        return dict(
            columns=[
                dict(
                    name=f.name,
                    type="unknown" if pa.types.is_null(f.type) else str(f.type),
                )
                for f in table.schema
            ],
            examples=examples(table),
            rows=len(table),
        )

    def work():
        doc = run_date.inherit(
            pipeline.compile_graph(pipeline.parse(pipeline.render("{}", steps)))
        )
        report = preview.verify(
            doc,
            base,
            root,
            observations=observed,
            then=(parent, answer),
            hints=job_hints(root, body["steps"]),
        )
        if "then" in report:
            return report["then"]
        errors = report["errors"] or ["Cannot read the input of this step"]
        return {"error": errors[0]}

    with connections.project(root):
        return catalog_browse.guarded(
            root,
            steps,
            lambda: within_budget(root, base, steps, needed, body.get("load"), work),
        )
