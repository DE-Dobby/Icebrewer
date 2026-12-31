"""What the page of a held run asks for: the rows a filter dropped, read again
from the source, and whether a job holds runs back.

Rows go to the page which asked and nowhere else. They are read only where the
source is still what the run read, and else the answer says that they cannot be.
"""

import json
import re
from contextlib import suppress
from pathlib import Path

import pyarrow.compute as pc

from . import (
    ai_line,
    connections,
    files,
    job_history,
    job_versions,
    jobs,
    memory,
    pipeline,
    resume,
    run_date,
    snapshots,
    storage,
)
from . import hold as holding
from .calculation import transform
from .engine import order
from .formats import read_file

SHOWN = 5
TALLIED = 3
READS = ("file", "database", "iceberg")
CALCULATED = ("filter", "sql", "join", "union", "aggregate", "tidy", "dedupe")


class Cannot(Exception):
    """The rows cannot be read again. ``args[0]`` names why."""


def _run(root, job, run_id):
    with jobs.database(root) as db:
        row = db.execute(
            "SELECT revision,steps,sources FROM runs WHERE job=? AND run_id=?"
            " ORDER BY rowid DESC",
            (job, run_id),
        ).fetchone()
        item = jobs.definitions(db).get(job)
    if not row:
        raise ValueError(f"Unknown run {run_id} for {job}")
    state = json.loads(row["sources"] or "{}").get(resume.KEY) or {}
    return row, state, item


def _document(root, row, item):
    text = job_versions.read(root, row["revision"])
    if text is None and item and jobs.revision(item["version"]) == row["revision"]:
        text = item["version"]
    if text is None:
        raise Cannot("version")
    return pipeline.compile_graph(pipeline.parse(text))


def _entry(state, step):
    """What the run kept of the source which step ``step`` read."""
    for receipt in state.get("receipts", ()):
        if receipt["step"] == step:
            return receipt, state["inputs"].get(receipt["outcome"], {})
    return None, {}


def _read(root, base, key, step, state, doc):
    """One source once more, as it was, or Cannot."""
    receipt, entry = _entry(state, key)
    if step["type"] == "database" and "checksum" in entry:
        return resume.verify(root, entry)
    if step.get("save_raw"):
        cat = storage.catalog(root)
        if "snapshot" not in entry or not cat.table_exists(step["save_raw"]):
            raise Cannot("gone")
        table = cat.load_table(step["save_raw"])
        if str(table.metadata.table_uuid) != entry["uuid"]:
            raise Cannot("changed")
        return snapshots.scan(table, entry["snapshot"], schema_id=entry.get("schema"))
    if step["type"] == "file":
        if step.get("only_new") or "fingerprint" not in entry:
            raise Cannot("new" if step.get("only_new") else "gone")
        step = dict(step)
        if resume.fingerprint(base, step) != entry["fingerprint"]:
            raise Cannot("changed")
        return files.read(step, base, read_file)
    if step["type"] == "iceberg":
        cat = storage.catalog(root)
        table = cat.load_table(storage.name(step["table"]))
        if not entry or str(table.metadata.table_uuid) != entry["uuid"]:
            raise Cannot("changed")
        if "snapshot" not in entry or not table.snapshot_by_id(entry["snapshot"]):
            raise Cannot("gone")
        return snapshots.scan(table, entry["snapshot"], schema_id=entry.get("schema"))
    # A database which was read by a mark moved on, and collected rows are not
    # collected again to be looked at.
    raise Cannot("gone")


def _rows(root, row, state, item, step):
    doc = _document(root, row, item)
    steps = doc["steps"]
    if steps.get(step, {}).get("type") != "filter":
        raise Cannot("filter")
    path = Path(item["path"]) if item else root / "job.yaml"
    base = path.parent
    wanted, waiting = {step}, [step]
    while waiting:
        for parent in steps[waiting.pop()].get("inputs", ()):
            if parent not in wanted:
                wanted.add(parent)
                waiting.append(parent)
    data = {}
    rule = doc.get("run_date")
    if rule and state.get("run_date"):
        rule = dict(rule, timezone=state.get("run_timezone", rule["timezone"]))
    with (
        connections.project(root),
        run_date.bound(rule, state.get("run_date")),
    ):
        for k in order(steps):
            if k not in wanted or k == step:
                continue
            memory.step(k)
            s = steps[k]
            if s["type"] in READS:
                data[k] = _read(root, base, k, s, state, doc)
            elif s["type"] in CALCULATED:
                data[k] = transform(s, {d: data[d] for d in s["inputs"]}, {})
            else:
                raise Cannot("step")
        memory.step(step)
        filtered = steps[step]
        inputs = {d: data[d] for d in filtered["inputs"]}
        incoming = next(iter(inputs.values()))
        kept = transform(filtered, inputs, {})
        condition = filtered["condition"]
        other = dict(filtered, condition=f"NOT coalesce(({condition}\n), false)")
        dropped = transform(other, inputs, {})
        memory.check()
    record = json.loads(row["steps"] or "{}").get(step, {})
    if holding.rows_of(record) != len(kept) or len(kept) + len(dropped) != len(
        incoming
    ):
        raise Cannot("changed")
    return condition, dropped


def _cell(value):
    if value is None or isinstance(value, (bool, int, str)):
        return value
    return str(value)


ROUTES = ("/held_rows", "/hold_setting")


def request(root, operation, body):
    return (held_rows if operation == "held_rows" else setting)(root, body)


def held_rows(root, body):
    """The first rows which the filter of a held run dropped, or why they cannot
    be read again."""
    root = Path(root).resolve()
    job, run_id = str(body.get("job")), str(body.get("run_id"))
    row, state, item = _run(root, job, run_id)
    held = state.get("held")
    if not held:
        raise ValueError(holding.ACCEPT_NONE)
    step = held["step"]
    try:
        # Within the memory of a job, and until the page says to stop, or asks
        # for the rows again.
        with ai_line.preview_of(body.get("tab")):
            if body.get("stop"):
                return dict(step=step, cannot="stopped")
            with memory.monitor(root), memory.until(ai_line.ended):
                condition, dropped = _rows(root, row, state, item, step)
    except memory.LimitExceeded as exc:
        memory.release(exc)
        return dict(step=step, cannot="large")
    except memory.Stopped:
        memory.release()
        return dict(step=step, cannot="stopped")
    except Cannot as exc:
        return dict(step=step, cannot=str(exc.args[0]))
    except (OSError, ValueError, KeyError):
        # A source which is gone, or cannot be read any more.
        return dict(step=step, cannot="changed")
    named = [
        c
        for c in dropped.column_names
        if re.search(rf"(?<![\w.]){re.escape(c)}(?!\w)", re.sub("'[^']*'", "", condition))
    ]
    tally = None
    if named and len(dropped):
        counted = pc.value_counts(dropped[named[0]]).to_pylist()
        counted.sort(key=lambda x: -x["counts"])
        tally = dict(
            column=named[0],
            values=[[_cell(x["values"]), x["counts"]] for x in counted[:TALLIED]],
            others=sum(x["counts"] for x in counted[TALLIED:]),
        )
    shown = dropped.slice(0, SHOWN)
    return dict(
        step=step,
        condition=condition,
        columns=dropped.column_names,
        marked=named,
        rows=[[_cell(v) for v in r.values()] for r in shown.to_pylist()],
        total=len(dropped),
        tally=tally,
    )


def rule_of(text):
    """What a page shows of a job: on or off, the fraction, and whether the job
    says so itself."""
    return holding.setting(
        pipeline.compile_graph(pipeline.parse(text))["hold"]
    )


def applies(text):
    """Whether any table of the job can be held as the rule stands."""
    doc = pipeline.compile_graph(pipeline.parse(text))
    rule = holding.setting(doc["hold"])
    return rule["on"] and any(
        s["type"] == "load" and holding.how(doc["steps"], k, rule)
        for k, s in doc["steps"].items()
    )


def adding_tables(text):
    """The tables of the job which are added to or merged into, and are held
    only where the job says ``adding``."""
    steps = pipeline.compile_graph(pipeline.parse(text))["steps"]
    replaced = dict(on=True, below=holding.BELOW, adding=False)
    return [
        s["table"]
        for k, s in steps.items()
        if s["type"] == "load"
        and holding.how(steps, k, dict(replaced, adding=True))
        and not holding.how(steps, k, replaced)
    ]


def _said(rule):
    """``hold`` of a job file which means ``rule``, or None to say nothing."""
    if not rule["on"]:
        return False
    if rule["below"] != holding.BELOW:
        adding = {"adding": True} if rule["adding"] else {}
        return dict(below=rule["below"], **adding)
    return True if rule["adding"] else None


def _changed(text, changes):
    """The job text with the changes to its rule, or None where they change
    nothing of what it says."""
    before = rule_of(text)
    after = dict(before, **changes)
    return None if after == before else _with_hold(text, _said(after))


def table_rows(root, tables):
    """The rows each of the held tables has now: what was left as it was."""
    found = {}
    cat = storage.catalog(root)
    for name in tables:
        with suppress(Exception):
            said = cat.load_table(name).current_snapshot().summary
            found[name] = int(said["total-records"])
    return found


def _with_hold(text, value):
    raw = pipeline.parse(text)
    if value is None:
        raw.pop("hold", None)
    elif "hold" in raw:
        raw["hold"] = value
    else:
        # Above the sections, where the other settings of the job stand.
        place = next(
            (i for i, k in enumerate(raw) if k in pipeline.BANDS), len(raw)
        )
        raw.insert(place, "hold", value)
    result = pipeline.dump(raw)
    pipeline.compile_graph(pipeline.parse(result))
    return pipeline.scalar_edits(text, result)


def setting(root, body):
    """Change the rule of one job: whether it is on, its fraction, or whether it
    holds the tables which are added to. Only what is given changes. It is
    written to the job file, and to the applied job which runs by its ID."""
    root = Path(root).resolve()
    job = jobs.identifier(str(body.get("job")))
    with jobs.lock(root, job):
        with jobs.database(root) as db:
            item = jobs.definitions(db).get(job)
        if not item:
            raise ValueError(f"Unknown job {job}")
        changes = {k: body[k] for k in ("on", "below", "adding") if k in body}
        for name, value in changes.items():
            # One at a time, so the words are those of the job file.
            if name == "below":
                holding.parse({"below": value})
            else:
                pipeline.require(isinstance(value, bool), f"{name}: expected true or false")
        if changes:
            path = Path(item["path"])
            written = None
            with suppress(OSError):
                written = path.read_bytes()
            text = _changed(item["version"], changes)
            # What the file says besides is its own: only the change is made.
            if written is not None:
                edited = _changed(written.decode("utf-8"), changes)
                if edited is not None:
                    pipeline.atomic(path, edited)
                    job_history.saved(root, job, path, before=written)
            if text is not None:
                with jobs.database(root) as db:
                    db.execute("UPDATE jobs SET version=? WHERE id=?", (text, job))
                item = dict(item, version=text)
    return dict(job=job, **rule_of(item["version"]), applies=applies(item["version"]))
