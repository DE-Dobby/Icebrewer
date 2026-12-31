"""The page "Tables": the tables of the project, and what one of them holds.

It reads the rows and the snapshots of the table, and what history keeps of the
job which loads it. It writes only at a rollback, as the command ``rollback``
does.
"""

import json
from contextlib import suppress

from . import (
    care_api,
    catalog_browse,
    day_history,
    group_rollback,
    job_history,
    job_versions,
    jobs,
    preview,
    resume,
    storage,
    table_rows,
)
from .i18n import language, strings
from .state import Changed, state_path

SNAPSHOTS = 100
# So many records of a job are looked through for the one a run was made of.
VERSIONS = 30
FAILED = ("failed", "partial", "interrupted")


def request(root, action, body):
    if action == "table_tree":
        return tree(root)
    if action == "table_rows_stop":
        table_rows.stop(root, str(body.get("request")))
        return {}
    name = storage.name(body["table"])
    lang = language(body.get("lang"))
    if action == "table_view":
        return view(root, name, lang)
    if action == "table_state":
        return state(root, name)
    if action == "table_rows":
        return rows(root, name, body, lang)
    if action == "table_back_plan":
        return back_plan(root, name, body["snapshot"])
    if action == "table_dropped":
        cat, table = _loaded(root, name)
        return table_rows.dropped(table, body["snapshot"])
    if action == "table_rollback":
        return rollback(
            root, name, body["snapshot"], body.get("current"), lang
        )
    raise ValueError("Unknown action")


def _loaded(root, name):
    cat = preview.readonly(root)
    if cat is None or not cat.table_exists(name):
        raise Changed("tableChanged")
    return cat, cat.load_table(name)


def _wrote(sources, name):
    """Whether the run of these sources saved ``name``."""
    record = json.loads(sources or "{}").get(resume.KEY) or {}
    targets = record.get("targets") or {}
    return any(targets.get(k) == name for k in record.get("loaded") or ())


def _how(row, name):
    """How a run went for one table: ok, failed, stopped, held, not_run or
    running. A table which was saved before the run failed elsewhere is ok."""
    status = row["status"]
    if status in ("running", "held", "not_run"):
        return status
    if status not in FAILED:
        return "ok"
    if _wrote(row["sources"], name):
        return "ok"
    record = json.loads(row["sources"] or "{}").get(resume.KEY) or {}
    return "stopped" if record.get("stopped") else "failed"


def recent(root, job):
    """The newest runs of a job, the newest first."""
    if not state_path(root, "jobs.db").exists():
        return []
    with jobs.database(root) as db:
        return [
            dict(row)
            for row in db.execute(
                "SELECT run_id,started,status,steps,sources,revision FROM runs"
                " WHERE job=? ORDER BY rowid DESC LIMIT 50",
                (job,),
            )
        ]


def loads(root, names):
    """``(job, its runs)`` of the job which last ran among those of a table."""
    found = [(job, recent(root, job)) for job in names]
    return max(
        found,
        key=lambda f: f[1][0]["started"] if f[1] else "",
        default=(None, []),
    )


def good_run(root, job, runs, name):
    """The newest run of the job which loaded the table, however long ago."""
    if found := next((r for r in runs if _how(r, name) == "ok"), None):
        return found
    if not runs:
        return None
    with jobs.database(root) as db:
        rows = db.execute(
            "SELECT run_id,started,status,sources FROM runs WHERE job=?"
            " ORDER BY rowid DESC",
            (job,),
        )
        # Read one by one, and no further than the one looked for.
        return next((dict(r) for r in rows if _how(r, name) == "ok"), None)


def tree(root):
    """Every table with how the last load into it went."""
    listed = catalog_browse.tables(root)
    writers = care_api.writers(root)
    definitions = {}
    if state_path(root, "jobs.db").exists():
        with jobs.database(root) as db:
            definitions = jobs.definitions(db)
    titles = day_history.names(definitions)
    runs = {j: recent(root, j) for names in writers.values() for j in names}
    found = []
    for item in listed["tables"]:
        name = item["schema"] + "." + item["name"]
        job = max(
            writers.get(name, ()),
            key=lambda j: runs[j][0]["started"] if runs[j] else "",
            default=None,
        )
        of = runs.get(job) or []
        good = good_run(root, job, of, name)
        found.append(
            dict(
                table=name,
                status=_how(of[0], name) if of else None,
                job=job and titles.get(job, job),
                good=good and good["started"],
            )
        )
    return dict(tables=found, capped=listed["capped"])


def _count(summary, *keys):
    for key in keys:
        value = summary.get(key) if summary else None
        if value is not None and str(value).isdecimal():
            return int(value)
    return None


def history(root, table):
    """The published snapshots, the newest first, with the rows which each one
    added, changed and removed."""
    published = storage.published(table)
    found, before = [], None
    for snap in published:
        summary = snap.summary
        rows = storage.stored_rows(snap)
        mode = summary and summary.get("load-mode")
        # Merged files hold the same rows.
        tidied = mode == "compact" or bool(
            summary and summary.operation.value == "replace"
        )
        added = _count(summary, "icebrewer.added", "added-records")
        deleted = _count(summary, "icebrewer.deleted", "deleted-records")
        run_id = summary.get("run-id") if summary else None
        found.append(
            dict(
                id=str(snap.snapshot_id),
                time=snap.timestamp_ms,
                rows=rows,
                change=None
                if rows is None or (before is None and found)
                else rows - (before or 0),
                added=None if tidied else added or 0,
                updated=None if tidied else _count(summary, "icebrewer.updated") or 0,
                deleted=None if tidied else deleted or 0,
                tidied=tidied,
                run_id=run_id and run_id.split("~")[0],
                # Where a collect step had read to.
                position=summary.get("icebrewer.collect.label") if summary else None,
                current=snap.snapshot_id == table.metadata.current_snapshot_id,
            )
        )
        before = rows
    total = len(found)
    found = found[::-1]
    # The present one is listed however far back it lies.
    found = found[:SNAPSHOTS] + [s for s in found[SNAPSHOTS:] if s["current"]]
    days = runs_of(root, [s["run_id"] for s in found if s["run_id"]])
    for snap in found:
        job, day = days.get(snap["run_id"], (None, None))
        if day:
            snap["run_date"] = day
        if job:
            snap["job"] = job
        else:
            snap["run_id"] = None
    return found, total


def runs_of(root, run_ids):
    """``{run ID: (job, run date)}`` of the runs which history still holds."""
    if not run_ids or not state_path(root, "jobs.db").exists():
        return {}
    with jobs.database(root) as db:
        rows = db.execute(
            "SELECT run_id, job, json_extract(sources, ?) FROM runs WHERE job<>''"
            f" AND run_id IN ({','.join('?' * len(run_ids))})",
            (f'$."{resume.KEY}".run_date', *run_ids),
        )
        return {run_id: (job, day) for run_id, job, day in rows}


def _said(root, job, run, lang):
    """Why a run did not load, in the words of the jobs list."""
    from .server import list_failure

    with suppress(Exception):
        steps = json.loads(run["steps"] or "{}")
        for step in steps.values():
            if step.get("status") == "failed" and step.get("error"):
                return list_failure(step["error"], lang)
    return None


def _held(root, job, run):
    """What history says of a held run, where it says it."""
    with suppress(Exception):
        return jobs.logs(root, job, run["run_id"])[0].get("held")
    return None


def writer(root, name, lang):
    """The job which loads the table, with its flow, its checks and how its
    newest run and its newest load went."""
    names = care_api.writers(root).get(name, [])
    if not names:
        return None
    job, runs = loads(root, names)
    job = job or names[0]
    with jobs.database(root) as db:
        definitions = jobs.definitions(db)
    newest = runs[0] if runs else None
    good = good_run(root, job, runs, name)
    last, steps = None, {}
    if newest:
        how = _how(newest, name)
        steps = json.loads(newest["steps"] or "{}")
        last = dict(
            run_id=newest["run_id"],
            started=newest["started"],
            status=how,
            reason=_said(root, job, newest, lang)
            if how in ("failed", "held")
            else None,
        )
        if how == "held":
            last["held"] = _held(root, job, newest)
    flow = []
    with suppress(ValueError):
        flow = day_history.graph(definitions[job]["version"])
    keep = ("rows", "status", "outcome", "checks", "account")
    return dict(
        job=job,
        name=day_history.names({job: definitions[job]})[job],
        names=names,
        last=last,
        good=good and dict(run_id=good["run_id"], started=good["started"]),
        flow=flow,
        steps={k: {f: v[f] for f in keep if f in v} for k, v in steps.items()},
    )


def loaded_version(root, job, run_id):
    """None where the stored values were made by the job as it is registered,
    else the numbers of both, where the change history knows them."""
    with jobs.database(root) as db:
        registered = jobs.definitions(db).get(job)
        row = db.execute(
            "SELECT revision FROM runs WHERE job=? AND run_id=?", (job, run_id)
        ).fetchone()
    if not registered:
        return None
    now = job_versions.revision(registered["version"])
    then = row and row["revision"]
    if then == now:
        return None
    found = dict(registered=None, loaded=None, known=bool(then))
    with suppress(Exception):
        records = job_history.listing(root, job, limit=VERSIONS)["records"]
        for record in records:
            text = job_history.read(root, job, record["id"])["yaml"]
            made = job_versions.revision(text)
            for key, wanted in (("registered", now), ("loaded", then)):
                if made == wanted and found[key] is None:
                    found[key] = record.get("version")
            if found["registered"] and found["loaded"]:
                break
    return found


def view(root, name, lang):
    def read():
        cat = preview.readonly(root)
        if cat is None or not cat.table_exists(name):
            return dict(missing=True)
        table = cat.load_table(name)
        current = table.current_snapshot()
        found, total = history(root, table)
        states = {name: storage.collect_state(table)}
        partners = group_rollback.partners(cat, table, name)
        for other in partners:
            if cat.table_exists(other):
                states[other] = storage.collect_state(cat.load_table(other))
        from .collect import torn

        return dict(
            table=name,
            rows=0 if current is None else storage.stored_rows(current),
            snapshots=found,
            partners=partners,
            apart=bool(torn(states)),
            **table_rows.read(root, table, None) | dict(total=total),
        )

    answer = catalog_browse.bounded(read)
    if not answer.get("missing"):
        answer["writer"] = writer(root, name, lang)
        current = next((s for s in answer["snapshots"] if s["current"]), None)
        if current and current.get("run_id"):
            answer["version"] = loaded_version(root, current["job"], current["run_id"])
    return answer


def state(root, name):
    """What says that the page is out of date: the newest run and the current
    snapshot."""
    job, runs = loads(root, care_api.writers(root).get(name, []))

    def read():
        cat = preview.readonly(root)
        if cat is None or not cat.table_exists(name):
            return None
        current = cat.load_table(name).current_snapshot()
        return current and str(current.snapshot_id)

    return dict(
        newest=[runs[0]["run_id"], _how(runs[0], name)] if runs else None,
        snapshot=catalog_browse.bounded(read),
    )


def rows(root, name, body, lang):
    cat, table = _loaded(root, name)
    try:
        return table_rows.read(
            root,
            table,
            body.get("snapshot"),
            sort=body.get("sort"),
            filters=body.get("filters") or (),
            request=str(body.get("request")),
        )
    except table_rows.Unfit as exc:
        said = strings(lang)["tablesUnfit"].format(column=exc.column)
        return dict(error=said)


def back_plan(root, name, snapshot):
    """What the dialog shows before anything is changed."""

    def read():
        cat = preview.readonly(root)
        if cat is None or not cat.table_exists(name):
            raise Changed("tableChanged")
        return group_rollback.plan(root, cat, name, snapshot)

    found = read()
    moved = [t["table"] for t in found["tables"]]
    found["pauses"], found["airflow"] = (
        ([], False)
        if group_rollback.refused(found)
        else group_rollback.pauses(root, moved, dry=True)
    )
    return found


def rollback(root, name, snapshot, current, lang="en"):
    """Make an older snapshot the current one, with its partners. ``current`` is
    what the page showed as such, one ID or by table, so that it does not undo a
    load it has not seen."""
    if current is not None and not isinstance(current, dict):
        current = {name: current}
    found = group_rollback.rollback(
        root,
        storage.catalog(root),
        name,
        snapshot,
        expected=current,
        lang=lang,
    )
    moved = [t["table"] for t in found["tables"]]
    return dict(tables=moved, paused=found["paused"], airflow=found["airflow"])
