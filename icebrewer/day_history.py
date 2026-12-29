"""The run history page: the runs of one week by day, and one run.

A week is read at a time, so the page stays quick however long the history is.
The day is the day of the screen's time zone, so the page sends the moments at
which its days begin. History keeps counts only, and so does this.
"""

import json
from contextlib import suppress
from datetime import datetime, timezone

from . import chains, job_versions, jobs, overview, project_files, resume
from .pipeline import RULES, compile_graph, parse
from .state import state_path

DAYS = 7
SHOWN = 200
ATTENTION = ("failed", "partial", "interrupted", "not_run")
COUNTS = ("committed", "added", "updated", "deleted", "outcome")


def moment(text):
    """A moment of the page, written as the history writes its own."""
    found = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    if found.tzinfo is None:
        raise ValueError("Expected a moment with a time zone")
    return found.astimezone(timezone.utc).isoformat()


def names(definitions):
    """What the job list calls each job."""
    found = {}
    for job, item in definitions.items():
        title = None
        with suppress(ValueError):
            title = overview.definition(item["version"])[0]
        found[job] = job if title is None else str(title)
    return found


def recover(db, root, running):
    """A killed process leaves its run marked running. Close those first."""
    for job in running:
        with suppress(RuntimeError, ValueError):
            with jobs.lock(root, job):
                jobs.recover(db, job, root)
                db.commit()


def week(root, edges, day, *, job=None, only=None, limit=SHOWN):
    """How many runs each of the seven days had, and the runs of one of them.

    ``edges`` are the eight moments at which the seven days begin and the last
    one ends, ``day`` the one whose runs are listed, newest first.
    """
    edges = [moment(e) for e in edges]
    if len(edges) != DAYS + 1 or sorted(edges) != edges:
        raise ValueError("Expected the beginnings of seven days")
    if type(day) is not int or not 0 <= day < DAYS:
        raise ValueError("Expected a day of the week")
    empty = dict(
        days=[dict(total=0, attention=0) for _ in range(DAYS)],
        runs=[],
        more=0,
        choices=[],
        first=None,
        latest=None,
        any=False,
    )
    if not state_path(root, "jobs.db").exists():
        return empty
    # The row of a run of all jobs says what was planned and is no run of a job.
    where, values = "job!='' AND started>=? AND started<?", [edges[0], edges[-1]]
    if job:
        where, values = where + " AND job=?", [*values, str(job)]
    with jobs.database(root) as db:
        definitions = jobs.definitions(db)
        query = f"SELECT rowid,job,started,status FROM runs WHERE {where}"
        found = db.execute(query, values).fetchall()
        if running := {r["job"] for r in found if r["status"] == "running"}:
            recover(db, root, running)
            found = db.execute(query, values).fetchall()
        # What the arrows and the filter offer. Neither reads a run's record.
        first = db.execute("SELECT min(started) FROM runs WHERE job!=''").fetchone()[0]
        latest = None
        if job:
            query = "SELECT max(started) FROM runs WHERE job=?"
            latest = db.execute(query, (str(job),)).fetchone()[0]
        ran = [r[0] for r in db.execute("SELECT DISTINCT job FROM runs WHERE job!=''")]
        chosen = []
        for row in found:
            at = next(i for i in range(DAYS) if row["started"] < edges[i + 1])
            bad = row["status"] in ATTENTION
            empty["days"][at]["total"] += 1
            empty["days"][at]["attention"] += bad
            if at != day:
                continue
            if only == "attention" and not bad:
                continue
            if only == "success" and row["status"] != "success":
                continue
            chosen.append((row["started"], row["rowid"]))
        chosen.sort(reverse=True)
        limit = max(1, int(limit))
        shown = [rowid for _, rowid in chosen[:limit]]
        rows = []
        if shown:
            rows = db.execute(
                "SELECT rowid,job,run_id,started,status,duration,steps,sources"
                f" FROM runs WHERE rowid IN ({overview.marks(shown)})",
                shown,
            ).fetchall()
    called = names(definitions)
    place = {rowid: i for i, rowid in enumerate(shown)}
    empty.update(
        runs=[
            summary(row, called) for row in sorted(rows, key=lambda r: place[r["rowid"]])
        ],
        more=len(chosen) - len(shown),
        choices=sorted(
            (
                dict(id=k, name=called.get(k, k))
                for k in dict.fromkeys([*definitions, *ran])
            ),
            key=lambda j: (j["name"].lower(), j["id"]),
        ),
        first=first,
        latest=latest,
        any=bool(definitions) or first is not None,
    )
    return empty


def seconds(row):
    if row["status"] != "running":
        return row["duration"]
    since = datetime.now(timezone.utc) - datetime.fromisoformat(row["started"])
    return max(since.total_seconds(), row["duration"] or 0)


def summary(row, called):
    """One line of the day: the counts of each table, or why it stopped."""
    steps = json.loads(row["steps"] or "{}")
    sources = json.loads(row["sources"] or "{}")
    state = sources.get(resume.KEY) or {}
    targets = state.get("targets", {})
    found = dict(
        job=row["job"],
        name=called.get(row["job"], row["job"]),
        run_id=row["run_id"],
        started=row["started"],
        status=row["status"],
        run_date=state.get("run_date"),
        duration=seconds(row),
        tables=[
            dict(
                table=step.get("table") or targets.get(key),
                **{k: step[k] for k in COUNTS if k in step},
            )
            for key, step in steps.items()
            if step.get("table") or key in targets
        ],
        tables_loaded=len(state.get("loaded", ())),
        tables_total=len(targets),
    )
    failed = next((k for k, v in steps.items() if v.get("error")), None)
    if failed:
        found.update(
            step=steps[failed].get("title") or steps[failed].get("table") or failed,
            error=steps[failed]["error"],
        )
    elif state.get("interrupted") and row["status"] in ATTENTION:
        found["error"] = "Interrupted"
    if row["status"] in ATTENTION:
        found.update(jobs.stop_said(state))
    if held := sources.get(chains.HELD):
        blocker = held.get("job")
        found["blocked_by"] = dict(
            job=blocker, name=called.get(blocker, held.get("name") or blocker)
        )
    if row["status"] == "running" and state.get("retry"):
        found["retry"] = state["retry"]
    return found


def rules(step):
    """The rules of a check step and the columns each one names."""
    found = []
    for kind in RULES:
        if kind not in step:
            continue
        named = step[kind]
        if kind in ("min_rows", "search"):
            columns = []
        elif isinstance(named, (dict, list)):
            columns = [str(column) for column in named]
        else:
            columns = [str(named)]
        found.append(dict(rule=kind, columns=columns))
    return found


def graph(text):
    """The steps of a job and what each reads, for the drawing of a run."""
    steps = compile_graph(parse(text), editor=True)["steps"]
    return [
        dict(
            key=key,
            kind=overview.KINDS.get(step["type"], step["type"]),
            name=step.get("name") or step.get("table") or key,
            inputs=list(step.get("inputs", ())),
            **({"table": step["table"]} if step.get("table") else {}),
            **(
                {"rules": rules(step)}
                if step["type"] == "check"
                else {}
            ),
        )
        for key, step in steps.items()
    ]


def run(root, job, run_id):
    """One run as history keeps it, with the flow as it was then.

    ``flow`` is None where the job file of that time was not kept; ``changed``
    says that the job is not the same any more.
    """
    job, run_id = str(job), str(run_id)
    detail = jobs.logs(root, job, run_id)
    with jobs.database(root) as db:
        row = db.execute(
            "SELECT revision,sources FROM runs WHERE job=? AND run_id=?"
            " ORDER BY rowid DESC",
            (job, run_id),
        ).fetchone()
        item = jobs.definitions(db).get(job)
    state = json.loads(row["sources"] or "{}").get(resume.KEY) or {}
    current = job_versions.revision(item["version"]) if item else None
    text = job_versions.read(root, row["revision"])
    if text is None and current and current == row["revision"]:
        text = item["version"]
    flow = None
    if text is not None:
        with suppress(ValueError):
            flow = graph(text)
    if not item:
        # A job which only has a file here goes on from the editor.
        detail["file"] = next(
            (
                name
                for name in project_files.discover(root)
                if project_files.job_id(root / name) == job
            ),
            None,
        )
    detail.update(
        job=job,
        name=names({job: item}).get(job) if item else job,
        registered=bool(item),
        flow=flow,
        changed=bool(item) and current != row["revision"],
        # Why the file of that time is missing, where it is.
        kept=state.get("definition"),
    )
    if detail.get("night"):
        detail["night_view"] = chains.view(root, run_id)
    if detail.get("night") or detail.get("attempts"):
        detail["together"] = chains.together(root, job, run_id)
    return detail
