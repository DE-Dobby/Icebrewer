"""What the record of who did what shows beside its entries, taken from what the
project keeps: the names of the jobs, what a run did and the change history."""

import json
from contextlib import suppress
from pathlib import Path

from . import day_history, git_run, job_history, jobs
from .i18n import translate_error

# The records of one state of one history, so a page asks Git once.
_RECORDS = {}


def named(root, wanted):
    """{job: its name and file} for those of ``wanted`` which are still there."""
    with jobs.database(root) as db:
        registered = jobs.definitions(db)
    there = {job: registered[job] for job in wanted if job in registered}
    names = day_history.names(there)
    return {
        job: dict(name=names[job], file=Path(item["path"]).name)
        for job, item in there.items()
    }


def describe(root, rows, lang):
    """Add to the entries what is known of them, and take away what only said
    where to look. Returns the jobs which the entries speak of."""
    found = dict(jobs=named(root, {row["job"] for row in rows if row["job"]}))
    ran = _runs(root, {row["run_id"] for row in rows if row["run_id"]}, lang)
    saves = _saves(root) if any(row["version"] for row in rows) else {}
    for row in rows:
        run_id, version = row.pop("run_id"), row.pop("version")
        if said := ran.get((row["job"], run_id)):
            row["ran"] = said
        if saved := saves.get((row["job"], version)):
            record, number = saved
            row["change"] = dict(record=record)
            if number:
                row["detail"] = f"v{number}"
    return found


def _runs(root, wanted, lang):
    """{(job, run): the rows it wrote, or why it failed}."""
    if not wanted:
        return {}
    marks = ",".join("?" * len(wanted))
    with jobs.database(root) as db:
        rows = db.execute(
            f"SELECT job, run_id, status, steps FROM runs WHERE run_id IN ({marks})"
            " ORDER BY rowid",
            tuple(wanted),
        ).fetchall()
    found = {}
    for row in rows:
        steps = list(json.loads(row["steps"] or "{}").values())
        error = next((s["error"] for s in steps if s.get("error")), None)
        written = [
            s.get("added", s["committed"])
            for s in steps
            if s.get("committed") is not None and s.get("table")
        ]
        key = row["job"], row["run_id"]
        if error:
            found[key] = dict(error=translate_error(str(error), lang)[:200])
        elif row["status"] == "success" and written:
            found[key] = dict(rows=sum(written))
    return found


def _saves(root):
    """{(job, what a save wrote): (its record, the number of that record)}."""
    root = Path(root).resolve()
    with suppress(git_run.GitError, OSError, ValueError):
        if not git_run.available():
            return {}
        job_history.flush(root)
        repo = job_history.find(root)
        tip = repo and repo.tip()
        if not tip:
            return {}
        numbered = job_history.numbered(root)
        key = str(root), tip, numbered
        if key not in _RECORDS:
            records = job_history.log(repo, tip)
            left = job_history.counted(repo).copy()
            found = {}
            for item in records:  # The newest first.
                for job in item["jobs"]:
                    if item["wrote"]:
                        number = left[job] if numbered else None
                        found.setdefault((job, item["wrote"]), (item["id"], number))
                    left[job] -= 1
            _RECORDS.clear()
            _RECORDS[key] = found
        return _RECORDS[key]
    return {}
