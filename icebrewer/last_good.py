"""What differs in a run from the last success of its job: facts which the run
history holds, never a guess and no row of the data."""

import json
from contextlib import suppress
from pathlib import Path

from . import job_history, job_versions, jobs, resume
from .git_run import GitError
from .hold import rows_of, usual_run
from .pipeline import compile_graph, parse
from .state import state_path

SOURCES = ("file", "database", "iceberg", "collect")
LOOKED = 100  # Records of a job which are looked through for its number.


def status(row, state):
    if row["status"] == "success":
        return "ok"
    if row["status"] == "held":
        return "held"
    if row["status"] in ("failed", "partial", "interrupted"):
        return "stopped" if state.get("stopped") else "failed"
    return None


def graph(root, revision):
    """The steps of the job file which a run was made of, where it was kept."""
    if text := job_versions.read(root, revision):
        with suppress(ValueError):
            return compile_graph(parse(text))["steps"]
    return {}


def version(root, job, revision):
    """The number of the job file in the history of changes, or None."""
    with suppress(GitError, OSError, ValueError):
        root = Path(root).resolve()
        if not job_history.numbered(root):
            return None
        repo = job_history.find(root)
        if not repo:
            return None
        mine = [item for item in job_history.log(repo) if job in item["jobs"]]
        for place, item in enumerate(mine[:LOOKED]):
            path = item["jobs"][job]
            data = repo.blobs([(item["id"], path)]).get((item["id"], path))
            if data is None:
                continue
            text = data.decode("utf-8", "replace")
            if job_versions.revision(text) == revision:
                return len(mine) - place
    return None


def read(row):
    state = json.loads(row["sources"] or "{}").get(resume.KEY) or {}
    return state, json.loads(row["steps"] or "{}")


def compare(before, now):
    """What one source read then and now. A number or a list which one of the
    two runs did not record is None."""
    old = (before.get("source_schema") or {}).get("columns")
    new = (now.get("source_schema") or {}).get("columns")
    found = dict(rows=[rows_of(before), rows_of(now)])
    if old is None or new is None:
        return dict(found, columns_gone=None, columns_new=None, types=None)
    return dict(
        found,
        columns_gone=[n for n in old if n not in new],
        columns_new=[n for n in new if n not in old],
        types=[[n, old[n], new[n]] for n in old if n in new and old[n] != new[n]],
    )


def against(root, job, row, good, steps):
    """What differs in the run ``row``, with its ``steps``, from the run
    ``good``."""
    _, earlier = read(good)
    doc = graph(root, row["revision"]) or graph(root, good["revision"])

    def kind(key, record):
        if key in doc:
            return doc[key]["type"]
        return "file" if "source_schema" in record else None

    sources, changed = [], []
    for key, record in steps.items():
        type_ = kind(key, record)
        if key not in earlier or type_ in ("load", "check", None):
            continue
        if type_ in SOURCES:
            sources.append(dict(step=key, **compare(earlier[key], record)))
        else:
            rows = [rows_of(earlier[key]), rows_of(record)]
            changed.append(dict(step=key, rows=rows))
    return dict(
        good=dict(run=good["run_id"], at=good["started"]),
        job_changed=bool(row["revision"]) and row["revision"] != good["revision"],
        version=[
            version(root, job, good["revision"]),
            version(root, job, row["revision"]),
        ],
        sources=sources,
        steps=changed,
    )


def since_success(root, job, run_id):
    """The differences of this run to the last success before it, or None where
    there is no earlier success or nothing was recorded of the run."""
    root = Path(root)
    if not state_path(root, "jobs.db").exists():
        return None
    with jobs.database(root) as db:
        row = db.execute(
            "SELECT rowid,* FROM runs WHERE job=? AND run_id=? ORDER BY rowid DESC",
            (str(job), str(run_id)),
        ).fetchone()
        if not row:
            return None
        good = db.execute(
            "SELECT rowid,* FROM runs WHERE job=? AND status='success' AND rowid<?"
            " AND steps NOT IN ('', '{}') ORDER BY rowid DESC LIMIT 1",
            (str(job), row["rowid"]),
        ).fetchone()
        usually = usual_run(db, str(job), row["rowid"])
    state, steps = read(row)
    said = status(row, state)
    if not good or not said:
        return None
    facts = against(root, str(job), row, good, steps)
    # Where the last success is not a usual one, such as a held run which was
    # loaded once, the last usual run is given too.
    usual = None
    if usually and usually["rowid"] != good["rowid"]:
        usual = against(root, str(job), row, usually, steps)
    stopped_at = next((k for k, v in steps.items() if v.get("error")), None)
    reason = steps[stopped_at]["error"] if stopped_at else None
    if said == "held" and (held := state.get("held")):
        from .hold import message

        stopped_at, reason = held["step"], message(held)
    return dict(
        job=str(job),
        run=str(run_id),
        status=said,
        at=row["started"],
        **facts,
        usual=usual,
        stopped_at=stopped_at,
        reason=reason,
    )
