"""What the jobs table shows, read from history in a fixed number of queries.

No catalog is opened here. Row counts come from the publications that runs
recorded, so loading the page stays fast however many tables there are.
"""

import json
import time
from contextlib import suppress
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from . import chains, drafts, jobs, resume, run_date
from .pipeline import compile_graph, parse
from .state import utf8_text, shown_name

HISTORY = 7
FAILED = ("failed", "partial", "interrupted")
# The names which the drawings of the steps have.
KINDS = dict(
    database="db",
    iceberg="ice",
    tidy="cols",
    filter="filt",
    aggregate="agg",
    dedupe="dd",
    check="chk",
    python="py",
)
# So many drawings stand in one row of the job list.
DRAWN = 5


@lru_cache(maxsize=2048)
def definition(version):
    """Name, prerequisites and target tables. YAML parsing is the slow part."""
    doc = parse(version)
    try:
        steps = compile_graph(doc)["steps"]
    except ValueError:
        steps = {}
    tables = dict.fromkeys(
        s["table"] for s in steps.values() if s["type"] == "load" and s.get("table")
    )
    rule = doc.get("run_date")
    return (
        doc.get("name"),
        tuple(doc.get("after") or ()),
        tuple(tables),
        dict(rule) if isinstance(rule, dict) else rule,
    )


@lru_cache(maxsize=2048)
def shape(version):
    """The kinds of a job's steps in their order, for the job list."""
    try:
        steps = compile_graph(parse(version), editor=True)["steps"]
    except (ValueError, AttributeError, TypeError, RecursionError):
        return ()
    found = []
    for step in steps.values():
        kind = KINDS.get(step["type"], step["type"])
        if not found or found[-1] != kind:
            found.append(kind)
    if len(found) > DRAWN:
        found[DRAWN - 2 : -1] = ["more"]
    return tuple(found)


def load_modes(version):
    """The load types of a job, for what the run dialog says will happen."""
    try:
        steps = compile_graph(parse(version), editor=True)["steps"]
    except ValueError:
        return []
    return [s.get("mode") for s in steps.values() if s["type"] == "load"]


def marks(values):
    return ",".join("?" * len(values))


def recent(db, ids):
    """The last few runs of every job, oldest first."""
    rows = db.execute(
        "SELECT rowid,job,run_id,started,status,duration,"
        f"{jobs.STORED_DATE} AS run_date,"
        " json_extract(sources, ?) AS stopped FROM runs WHERE rowid IN"
        " (SELECT rowid FROM (SELECT rowid, row_number() OVER"
        " (PARTITION BY job ORDER BY rowid DESC) AS n FROM runs) WHERE n<=?)"
        " ORDER BY rowid",
        (f'$."{resume.KEY}".stopped', HISTORY),
    )
    result = {}
    for row in rows:
        if row["job"] in ids:
            result.setdefault(row["job"], []).append(dict(row))
    return result


def recover(db, root, history):
    """A killed process leaves its run marked running. Close those first."""
    stale = False
    for name, runs in history.items():
        if not any(r["status"] == "running" for r in runs):
            continue
        with suppress(RuntimeError, ValueError):
            with jobs.lock(root, name):
                jobs.recover(db, name, root)
                db.commit()
                stale = True
    return stale


def split(replaced):
    """What a replace_from run did, told as the page of the run tells it: rows
    written again, rows above all that was there, and rows which went."""
    first = replaced["highest_before"] is None
    new = replaced["added"] if first else replaced["above"]
    return dict(
        again=replaced["added"] - new, new=new, removed=replaced["removed"]
    )


def publications(db, where, values, found):
    """Fill in the newest recorded publication of each job's tables."""
    rows = db.execute(
        "SELECT r.job, r.run_id, r.started, s.key,"
        " json_extract(s.value,'$.table') AS named,"
        " json_extract(r.sources, ?) AS targets,"
        # A record from before says in committed only what the run wrote.
        " COALESCE(json_extract(s.value,'$.replaced.table_rows'),"
        " json_extract(s.value,'$.committed')) AS rows,"
        " json_extract(s.value,'$.replaced') AS replaced,"
        " json_extract(s.value,'$.added') AS added,"
        " json_extract(s.value,'$.updated') AS updated,"
        " json_extract(s.value,'$.deleted') AS deleted,"
        " json_extract(s.value,'$.gap') AS gap"
        " FROM runs AS r, json_each(r.steps) AS s"
        f" WHERE {where} AND json_extract(s.value,'$.committed') IS NOT NULL"
        " ORDER BY r.rowid DESC",
        (f'$."{resume.KEY}".targets', *values),
    )
    for row in rows:
        table = row["named"]
        if not table and row["targets"]:
            table = json.loads(row["targets"]).get(row["key"])
        if table:
            count = {
                k: row[k]
                for k in ("rows", "added", "updated", "deleted", "run_id", "started")
            }
            if row["gap"]:
                count["gap"] = json.loads(row["gap"])
            if row["replaced"]:
                count["replaced"] = split(json.loads(row["replaced"]))
            found.setdefault(row["job"], {}).setdefault(table, count)


def latest(row, steps, sources):
    """The newest run of one job, with what its row needs to explain it."""
    last = {k: row[k] for k in ("run_id", "started", "status", "duration")}
    if row["run_date"]:
        last["run_date"] = row["run_date"]
    steps = json.loads(steps) if steps else {}
    sources = json.loads(sources) if sources else {}
    state = sources.get(resume.KEY)
    if last["status"] == "not_run":
        held = sources.get(chains.HELD) or {}
        last["blocked_by"] = dict(job=held.get("job"), name=held.get("name"))
        if held.get("held"):
            last["blocked_by"]["held"] = True
    if last["status"] == "held" and state and state.get("held"):
        # A table and two counts, for the line which says why.
        last["held"] = state["held"]
        if state.get("refused"):
            last["held_refused"] = state["refused"]
    last["tables_loaded"] = len(state.get("loaded", ())) if state else 0
    last["tables_total"] = len(state.get("targets", ())) if state else 0
    uncertain = []
    if last["status"] in FAILED and state:
        uncertain = [state["targets"][k] for k in state.get("uncertain", [])]
        if uncertain:
            last["needs_reconciliation"] = uncertain
        if state.get("interrupted"):
            last["interrupted"] = True
        last.update(jobs.stop_said(state))
    if last["status"] == "running":
        if state and state.get("retry"):
            last["retry"] = state["retry"]
        seconds = (
            datetime.now(timezone.utc) - datetime.fromisoformat(last["started"])
        ).total_seconds()
        last.update(
            steps=steps,
            duration=max(seconds, last["duration"] or 0),
            current=next(
                (k for k, v in steps.items() if v.get("status") == "running"), None
            ),
            completed=sum(
                v.get("status") in ("success", "done", "skipped")
                for v in steps.values()
            ),
            total=len(steps),
        )
    elif last["status"] in FAILED:
        last["steps"] = steps
    elif last["status"] == "success" and nothing_new(steps.values()):
        last["nothing_new"] = True
    return last


NOTHING_NEW = ("unchanged", "nothing_new", "no_new_files", "already_loaded")


def nothing_new(records):
    """Whether a run wrote no table because there was nothing to write."""
    written = any(
        v.get("committed") is not None and v.get("outcome") not in NOTHING_NEW
        for v in records
    )
    return not written and any(v.get("outcome") in NOTHING_NEW for v in records)


def summaries(db, root, targets):
    """History, the newest run and table rows for each {job id: [tables]}."""
    history = recent(db, targets)
    if recover(db, root, history):
        history = recent(db, targets)
    newest = {runs[-1]["rowid"]: n for n, runs in history.items()}
    details = {}
    if newest:
        for row in db.execute(
            f"SELECT rowid,steps,sources FROM runs WHERE rowid IN ({marks(newest)})",
            tuple(newest),
        ):
            details[newest[row["rowid"]]] = (row["steps"], row["sources"])
    found = {}
    shown = [r["rowid"] for runs in history.values() for r in runs]
    if shown:
        publications(db, f"r.rowid IN ({marks(shown)})", shown, found)
    # A table that none of the recent runs wrote, after failures or runs
    # without new files, still has the rows of an older publication.
    older = [
        name
        for name, tables in targets.items()
        if len(history.get(name, ())) == HISTORY
        and not set(tables) <= found.get(name, {}).keys()
    ]
    if older:
        publications(db, f"r.job IN ({marks(older)})", older, found)
    result = {}
    for name, tables in targets.items():
        runs = history.get(name, [])
        last = latest(runs[-1], *details[name]) if runs else None
        unknown = (last or {}).get("needs_reconciliation", ())
        counts = found.get(name, {})
        result[name] = dict(
            last=last,
            history=[
                {
                    **{k: r[k] for k in ("run_id", "started", "status", "duration")},
                    **({"run_date": r["run_date"]} if r["run_date"] else {}),
                    # Ended by a person: nothing failed.
                    **({"stopped": True} if r["stopped"] else {}),
                }
                for r in runs
            ],
            targets=[
                dict(table=t, **({} if t in unknown else counts.get(t, {})))
                for t in tables
            ],
        )
    return result


# Whether a failed run can go on reads the job and its sources, too much for
# every poll: asked anew when a run starts or ends, else after half a minute.
_resumable = {}
RESUMABLE_FOR = 30


def resumable(root, name, last, runs):
    """``runs`` changes when any run of the project starts or ends."""
    key = (str(root), name, last["run_id"], last["status"], last["duration"], runs)
    found = _resumable.get(key)
    if not found or time.monotonic() - found[0] > RESUMABLE_FOR:
        said = None
        with suppress(Exception):
            said = jobs.logs(root, name, run_id=last["run_id"])["resume"]
        if len(_resumable) > 1000:
            _resumable.clear()
        found = _resumable[key] = (time.monotonic(), said)
    return found[1]


def listing(root):
    """Registered jobs as the editor's jobs table shows them."""
    with jobs.database(root) as db:
        registered = jobs.definitions(db)
        described = {k: definition(v["version"]) for k, v in registered.items()}
        data = summaries(db, root, {k: d[2] for k, d in described.items()})
        runs = tuple(
            db.execute(
                "SELECT max(rowid), sum(status='running') FROM runs"
            ).fetchone()
        )
    deps = {name: parents for name, (_, parents, _t, _r) in described.items()}
    for name, found in data.items():
        if blocked := (found["last"] or {}).get("blocked_by"):
            # By the name which the list shows for it now.
            if known := described.get(blocked["job"]):
                blocked["name"] = shown_name(
                    blocked["job"], registered[blocked["job"]]["path"], known[0]
                )
    result = []
    for name, item in registered.items():
        path = Path(item["path"])
        try:
            changed = utf8_text(path) != item["version"]
        except (OSError, ValueError):
            changed = True
        title = described[name][0]
        rule = None
        with suppress(ValueError):
            if found := described[name][3]:
                rule = jobs.date_info(root, name, run_date.parse(found))
                # The run dialog shows the command line, which takes the file.
                rule["file"] = drafts.location(root, Path(item["path"]))
                rule["modes"] = load_modes(item["version"])
        last = data[name].get("last")
        if last and (last["status"] in FAILED):
            if said := resumable(root, name, last, runs):
                last["resume"] = said
        result.append(
            dict(
                id=name,
                name=shown_name(name, item["path"], title),
                file=path.name,
                changed=changed,
                revision=jobs.applied(item),
                next=jobs.runs_next(deps, name),
                run_date=rule,
                # What this job waits for: it runs after them, without a time.
                after=deps[name],
                flow=shape(item["version"]),
                **data[name],
            )
        )
    return result
