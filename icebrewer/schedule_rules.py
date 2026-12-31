"""What a schedule may run. A job which would double or lose rows when nobody
looks at its runs is left out, with the jobs which wait for it."""

from contextlib import suppress
from pathlib import Path

from . import files, incremental, run_date
from .jobs import chained, graph
from .pipeline import compile_graph, parse

SOURCES = ("file", "database", "iceberg", "collect")


def compiled(item):
    doc = compile_graph(parse(item["version"]))
    # Only the code of a collect step says whether it reads on from a position.
    with suppress(ImportError):
        from . import collect

        base = Path(item["path"]).parent
        collect.annotate(doc["steps"], base, item.get("root", base))
    return doc


def scope(deps, entry):
    """The jobs which an entry runs, parents first where it is one job."""
    if entry.key == "all":
        return list(deps)
    if entry.job not in deps:
        return []
    return [entry.job, *chained(deps, {entry.job})]


def excluded(deps, out):
    """``out`` with every job which waits for one of them."""
    out = set(out)
    while more := {k for k, parents in deps.items() if k not in out and set(parents) & out}:
        out |= more
    return out


def _full(step):
    """Whether a source gives all it has at every run."""
    if step["type"] == "file":
        return not step.get("only_new")
    if step["type"] == "database":
        return "incremental" not in step
    if step["type"] == "collect":
        return not step.get("position")
    return True


def _dated(step):
    """Whether the run date chooses what a source gives."""
    if step["type"] == "file":
        return "{run_date" in step["path"]
    if step["type"] == "database":
        return "date_column" in step or run_date.uses(step.get("query", ""))
    return False


def judge(doc, entry):
    """``(refusals, warnings)`` of one job in one entry, each a list of
    ``(message, values)``."""
    steps = doc["steps"]
    refused, noted = [], []
    for step, table in incremental.schedule_refusals(steps):
        refused.append(("scheduleWalk", dict(step=step, table=table)))
    rule = doc.get("run_date")
    for target, load in steps.items():
        if load["type"] != "load":
            continue
        if load["mode"] == "create":
            refused.append(("scheduleCreate", dict(table=load["table"])))
        if load["mode"] != "append":
            continue
        full = [
            steps[k]
            for k in files.adding(steps, target)
            if steps[k]["type"] in SOURCES and _full(steps[k])
        ]
        if not full:
            continue
        # The daily delivery: each date is read once, after it has ended.
        if (
            rule
            and run_date.parse(rule)["days_ago"] >= 1
            and entry.kind in ("daily", "weekdays")
            and all(map(_dated, full))
        ):
            noted.append(("scheduleDaily", {}))
        else:
            refused.append(("scheduleAppend", dict(table=load["table"])))
    return refused, noted


def review(definitions, entry):
    """What an entry runs and what it leaves out.

    Returns ``(jobs, refused, warnings)``: the jobs of its scope, and per job
    the messages which leave it out or go with it.
    """
    deps = graph(definitions)
    found = scope(deps, entry)
    if not found:
        return [], {entry.name: [("scheduleUnknown", {})]}, {}
    refused, noted = {}, {}
    for name in found:
        try:
            doc = compiled(definitions[name])
        except Exception as exc:  # Code which cannot be read or may not run.
            refused[name] = [("scheduleInvalid", dict(problem=str(exc)))]
            continue
        no, said = judge(doc, entry)
        if no:
            refused[name] = no
        if said:
            noted[name] = said
    return found, refused, noted
