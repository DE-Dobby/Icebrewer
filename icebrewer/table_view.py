"""The page "Tables": the tables of the project, and what one of them holds.

It reads the first rows and the snapshots of the table, and what history
keeps of the job which loads it. It writes only at a rollback, as the command
``rollback`` does.
"""

import json
from contextlib import suppress

from . import (
    care_api,
    care_lock,
    catalog_browse,
    day_history,
    jobs,
    preview,
    resume,
    snapshots,
    storage,
)
from .state import Changed, state_path

ROWS = 50
SNAPSHOTS = 100


def request(root, action, body):
    if action == "table_tree":
        return tree(root)
    name = storage.name(body["table"])
    if action == "table_view":
        return view(root, name)
    if action == "table_rollback":
        return rollback(root, name, body["snapshot"], body.get("current"))
    raise ValueError("Unknown action")


def newest_runs(root, names):
    """The newest run of each of these jobs: its ID, start, status and steps."""
    if not names or not state_path(root, "jobs.db").exists():
        return {}
    found = {}
    with jobs.database(root) as db:
        for job in names:
            row = db.execute(
                "SELECT run_id,started,status,steps FROM runs WHERE job=?"
                " ORDER BY rowid DESC LIMIT 1",
                (job,),
            ).fetchone()
            if row:
                found[job] = dict(row)
    return found


def tree(root):
    """Every table with how the last load into it went."""
    listed = catalog_browse.tables(root)
    writers = care_api.writers(root)
    runs = newest_runs(root, {j for names in writers.values() for j in names})
    found = []
    for item in listed["tables"]:
        name = item["schema"] + "." + item["name"]
        last = max(
            (runs[j] for j in writers.get(name, ()) if j in runs),
            key=lambda r: r["started"],
            default=None,
        )
        found.append(dict(table=name, status=last and last["status"]))
    return dict(tables=found, capped=listed["capped"])


def history(root, table):
    """The published snapshots, the newest first, and how many rows each
    one added or took away."""
    published = storage.published(table)
    found, before = [], None
    for snap in published:
        summary = snap.summary
        rows = storage.stored_rows(snap)
        found.append(
            dict(
                id=str(snap.snapshot_id),
                time=snap.timestamp_ms,
                rows=rows,
                change=None
                if rows is None or (before is None and found)
                else rows - (before or 0),
                run_id=summary.get("run-id") if summary else None,
                current=snap.snapshot_id == table.metadata.current_snapshot_id,
            )
        )
        before = rows
    total = len(found)
    found = found[::-1][:SNAPSHOTS]
    days = run_days(root, [s["run_id"] for s in found if s["run_id"]])
    for snap in found:
        if day := days.get(snap["run_id"]):
            snap["run_date"] = day
    return found, total


def run_days(root, run_ids):
    """The run date of each run which had one."""
    if not run_ids or not state_path(root, "jobs.db").exists():
        return {}
    with jobs.database(root) as db:
        rows = db.execute(
            "SELECT run_id, json_extract(sources, ?) FROM runs WHERE run_id IN"
            f" ({','.join('?' * len(run_ids))})",
            (f'$."{resume.KEY}".run_date', *run_ids),
        )
        return {run_id: day for run_id, day in rows if day}


def data(table):
    """The first rows as text, with the names and types of their columns."""
    columns = catalog_browse.describe(table)["columns"]
    values = []
    if table.current_snapshot():
        current = table.metadata.current_snapshot_id
        found = snapshots.scan(table, current, limit=ROWS).to_arrow()
        cells = [found.column(i).to_pylist() for i in range(found.num_columns)]
        values = [
            [catalog_browse.text(v) for v in row] for row in zip(*cells)
        ]
    return columns, values


def writer(root, name):
    """The job which loads the table, with its flow, its checks and what its
    newest run counted at each step."""
    names = care_api.writers(root).get(name, [])
    if not names:
        return None
    runs = newest_runs(root, names)
    job = max(names, key=lambda j: runs.get(j, {}).get("started", ""))
    with jobs.database(root) as db:
        definitions = jobs.definitions(db)
    last = runs.get(job)
    steps = json.loads(last.pop("steps") or "{}") if last else {}
    flow = []
    with suppress(ValueError):
        flow = day_history.graph(definitions[job]["version"])
    keep = ("rows", "status", "outcome", "checks", "account")
    return dict(
        job=job,
        name=day_history.names({job: definitions[job]})[job],
        names=names,
        last=last,
        flow=flow,
        steps={k: {f: v[f] for f in keep if f in v} for k, v in steps.items()},
    )


def view(root, name):
    def read():
        cat = preview.readonly(root)
        if cat is None or not cat.table_exists(name):
            return dict(missing=True)
        table = cat.load_table(name)
        columns, values = data(table)
        found, total = history(root, table)
        return dict(
            table=name,
            columns=columns,
            values=values,
            rows=found[0]["rows"] if found else 0,
            snapshots=found,
            total=total,
        )

    answer = catalog_browse.bounded(read)
    if not answer.get("missing"):
        answer["writer"] = writer(root, name)
    return answer


def rollback(root, name, snapshot, current):
    """Make an older snapshot the current one. ``current`` is the one the page
    showed as such, so that it does not undo a load it has not seen."""
    with care_lock.writing(root, [name], wait=False):
        catalog = storage.catalog(root)
        now = catalog.load_table(name).metadata.current_snapshot_id
        if current is not None and str(now) != str(current):
            raise Changed("tableChanged")
        storage.rollback(catalog, name, int(snapshot))
    return {}
