"""A draft which was not calculated: said until a run of the job has succeeded,
and a join with no condition, which is often why, said by name."""

import json
import os
from datetime import datetime, timezone

from . import ai_history, calculation, jobs

FILE = ".icebrewer/ai_unproven.json"
ENDLESS = 10_000_000  # Rows of a join with no condition which are worth saying.
LARGE = 1000  # Rows of an input which counts in it.


def _read(root):
    return ai_history.read_kept(root / FILE) or {}


def _write(root, data):
    path = root / FILE
    path.parent.mkdir(exist_ok=True)
    if ai_history.read_kept(path) is None:
        ai_history.put_aside(path)
    draft = path.with_name(f"{path.name}.{os.getpid()}")
    draft.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(draft, path)


def mark(root, job):
    with ai_history.locked(root):
        _write(root, {**_read(root), job: datetime.now(timezone.utc).isoformat()})


def unproven(root, job, name):
    """Whether the job of the file ``job``, run as ``name``, was given a draft
    which was not calculated and has not succeeded since."""
    data = _read(root)
    since = data.get(job)
    if since is None:
        return False
    if name and (root / ".icebrewer" / "jobs.db").exists():
        with jobs.database(root) as db:
            rows = db.execute(
                "SELECT started FROM runs WHERE job=? AND status='success'"
                " ORDER BY rowid DESC LIMIT 1",
                (name,),
            ).fetchall()
        if rows and datetime.fromisoformat(rows[0]["started"]) >= datetime.fromisoformat(since):
            with ai_history.locked(root):
                data = _read(root)
                data.pop(job, None)
                _write(root, data)
            return False
    return True


def endless(graph, sources):
    """(step, rows) of each SQL step which joins large inputs with no condition.
    ``sources`` gives the rows of each source step, as they were read."""
    found = []
    for key, step in graph.items():
        sql = step.get("query") if step.get("type") == "sql" else None
        if not isinstance(sql, str):
            continue
        inputs = {}
        for name in step.get("inputs", ()):
            above = name
            # The rows of a source, however many steps lie between: at most.
            while above in graph and above not in sources and len(graph[above].get("inputs", ())) == 1:
                above = graph[above]["inputs"][0]
            if above in sources:
                inputs[name] = sources[above]
        if not inputs:
            continue
        try:
            schemas = {name: table.schema for name, table in inputs.items()}
            counts = {name: len(table) for name, table in inputs.items()}
            rows = calculation.part().crossed(sql, schemas, counts, LARGE)
        except BaseException as exc:
            if not isinstance(exc, Exception) and type(exc).__name__ != "PanicException":
                raise
            continue
        if rows >= ENDLESS:
            found.append((key, rows))
    return found
