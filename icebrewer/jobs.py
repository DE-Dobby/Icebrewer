"""Project-local definitions, dependency scheduling and durable run summaries."""

import fcntl
import json
import os
import re
import sqlite3
import sys
import time
from threading import Condition
from contextlib import closing, contextmanager, nullcontext, suppress
from datetime import datetime, timezone
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from . import connections, engine, files, job_versions, memory, notify, run_date
from . import resume as recovery
from .i18n import step_names, strings
from .job_versions import revision
from .pipeline import compile_graph, parse, require
from .schema import check_schema
from .state import Changed, StoreError, sqlite_store, state_path, utf8_text


@contextmanager
def database(root):
    folder = state_path(root, "jobs.db").parent
    folder.mkdir(parents=True, exist_ok=True)
    with (
        sqlite_store(folder / "jobs.db"),
        closing(sqlite3.connect(folder / "jobs.db", timeout=10)) as db,
        db,
    ):
        # Polls on a current store need no writer lock. Check again under
        # the lock before migrating in case another process just upgraded.
        db.row_factory = sqlite3.Row
        if db.execute("PRAGMA user_version").fetchone()[0] == 3:
            check_schema(db)
            yield db
            return
        db.execute("BEGIN IMMEDIATE")
        check_schema(db)
        db.execute(
            "CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,path TEXT,version TEXT)"
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS runs(job TEXT,run_id TEXT,started TEXT,status TEXT,duration REAL,steps TEXT,sources TEXT,memory TEXT,revision TEXT)"""
        )
        db.execute("CREATE INDEX IF NOT EXISTS run_lookup ON runs(job,run_id)")
        db.execute("PRAGMA user_version = 3")
        db.commit()
        yield db


def identifier(name):
    require(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name), "Expected an ASCII job ID")
    return name


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def lock(root, name, *, on_wait=None):
    folder = state_path(root, "locks")
    folder.mkdir(parents=True, exist_ok=True)
    with state_path(root, "locks", identifier(name) + ".lock").open(
        "a", encoding="utf-8"
    ) as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            if on_wait is None:
                raise AlreadyRunning(f"{name} is already running") from e
            on_wait(name)
            fcntl.flock(handle, fcntl.LOCK_EX)
        # macOS and a Linux VM may each grant flock on the same bind mount.
        # Publish a complete marker in one exclusive step. A kill before
        # link() can only leave an unreferenced temporary file.
        owner = state_path(root, "locks", name + ".owner")
        with NamedTemporaryFile(dir=folder) as staged:
            staged.write(sys.platform.encode())
            staged.flush()
            # Or a power cut may leave the marker empty, which no platform is.
            os.fsync(staged.fileno())
            try:
                owner.hardlink_to(staged.name)
            except FileExistsError:
                # On the same platform, flock proves the old holder exited.
                if owner.read_bytes() != sys.platform.encode():
                    raise AlreadyRunning(f"{name} is already running") from None
        try:
            yield
        finally:
            owner.unlink()


def definitions(db):
    return {r["id"]: dict(r) for r in db.execute("SELECT * FROM jobs ORDER BY id")}


def graph(jobs):
    return {k: parse(job["version"]).get("after", []) for k, job in jobs.items()}


def another_project(folder, root):
    """Whether folder holds Icebrewer state and is not root under another name."""
    state = folder / ".icebrewer"
    return state.is_dir() and not os.path.samefile(state, root / ".icebrewer")


def rows(path, query):
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(query).fetchall()


def copy_warnings(root, lang, target=None, *, gone=True):
    """What a copied or moved project still looks for in its earlier folder.

    ``target`` is the job about to run, with those which run after it, or the
    file of one which is read from where it is. Without it, every job, and with
    ``gone`` also those whose file is not there.
    """
    t = strings(lang)
    found = []
    try:
        root = root.resolve()
        if not (root / ".icebrewer").is_dir():
            return found
        original = None
        for (location,) in rows(
            state_path(root, "catalog.db"),
            "SELECT metadata_location FROM iceberg_tables",
        ):
            folder, state, _ = str(location).rpartition("/.icebrewer/")
            folder = Path(folder.removeprefix("file://"))
            if not state:
                continue
            if not (folder / ".icebrewer").is_dir():
                found.append(t["movedProject"].format(folder=folder))
                break
            if another_project(folder, root):
                original = folder
                found.append(t["copyProject"].format(folder=original))
                break
        if isinstance(target, Path):
            return found
        registered = {
            key: (Path(path), version)
            for key, path, version in rows(
                state_path(root, "jobs.db"), "SELECT id, path, version FROM jobs"
            )
        }
        wanted = set(registered) if target is None else {target}
        while more := {
            key
            for key, (_, version) in registered.items()
            if key not in wanted and set(parse(version).get("after", [])) & wanted
        }:
            wanted |= more
        for key in sorted(wanted & set(registered)):
            path = registered[key][0]
            if target is None and not path.is_file():
                # The editor has nothing to show for it. A run does not care.
                if gone:
                    found.append(t["jobFileGone"].format(job=key, file=path))
                continue
            if path.resolve().is_relative_to(root):
                continue
            for folder in path.parents:
                if not another_project(folder, root):
                    continue
                local = root / path.relative_to(folder)
                if local.is_file():
                    found.append(
                        t["copyJob"].format(job=key, file=path)
                        + " "
                        + t["copyApply"].format(file=local)
                    )
                elif folder == original:
                    found.append(t["copyJob"].format(job=key, file=path))
                break
    except (OSError, ValueError, sqlite3.Error):
        return found  # A warning stops nothing. The command says what is wrong.
    return found


def lookup(root, name):
    with database(root) as db:
        item = definitions(db).get(name)
        require(item, f"Unknown job {name}")
        return item


def file_id(root, path):
    with database(root) as db:
        for k, item in definitions(db).items():
            if item["path"] == str(path.resolve()):
                return k
    from .project_files import job_id

    return job_id(path)


def checked_graph(jobs, name):
    deps = graph(jobs)
    for parent in deps[name]:
        require(parent in jobs, f"Unknown job {parent} in after")
    try:
        list(TopologicalSorter(deps).static_order())
    except CycleError as exc:
        raise ValueError("Job cycle: " + " -> ".join(exc.args[1])) from exc
    return deps


def apply(
    root,
    path,
    name=None,
    text=None,
    *,
    validate=True,
    commit_editor=None,
    defer_update=False,
    date=None,
    on_replace=None,
):
    """Register ``path``. ``on_replace`` is told the ID and the other file when
    the ID was registered for a file which is still there."""
    path = path.resolve()
    if name is None:
        # The stem, as before. A name which is no ID, such as 매출.yaml, gets
        # the ID which run and the editor give the file.
        from .project_files import job_id

        stem = path.stem
        name = stem if job_id(path) == stem else file_id(root, path)
    name = identifier(name)
    from_file = text is None
    if from_file:
        text = utf8_text(path)
    doc = compile_graph(parse(text))
    engine.order(doc["steps"])
    item = dict(id=name, path=str(path), version=text)
    with lock(root, name), database(root) as db:
        jobs = definitions(db)
        jobs[name] = item
        deps = checked_graph(jobs, name)
        # A downstream job may reference a table its parent has yet to create.
        produced = {
            table
            for dep in deps[name]
            for table in parse(jobs[dep]["version"]).get("serve", {})
        }
        for dep in deps[name]:
            for source in parse(jobs[dep]["version"]).get("collect", {}).values():
                if isinstance(source, dict) and source.get("save_raw"):
                    produced.add(source["save_raw"])
        try:
            # Run evaluates the saved graph immediately under its own monitor.
            # Save and standalone apply still validate inputs before registering.
            if validate:
                from . import memory

                with (
                    connections.project(root),
                    memory.monitor(root, job=True),
                    run_date.bound(doc["run_date"], date),
                ):
                    engine.execute(doc, path.parent, validate=True, catalog_root=root)
        except ValueError as exc:
            from pyiceberg.exceptions import NoSuchTableError

            step = doc["steps"].get(str(exc).partition(":")[0], {})
            # The file of one day need not be there when the job is saved.
            if not waiting_for_file(step, exc) and (
                not isinstance(exc.__cause__, NoSuchTableError)
                or step.get("table") not in produced
            ):
                raise
        if from_file and utf8_text(path) != text:
            raise Changed()
        # The write lock only now. Validating can take minutes, and every run
        # in the project writes its history here. Other jobs may have changed
        # meanwhile, so check the graph again.
        db.execute("BEGIN IMMEDIATE")
        jobs = definitions(db)
        prior = jobs.get(name)
        jobs[name] = item
        checked_graph(jobs, name)
        if commit_editor:
            commit_editor(prior)
        # With no previous definition, register even the first attempt so
        # failures and interrupted runs are visible in Jobs.
        if prior and defer_update:
            return "deferred"
        if prior == item:
            return "unchanged"
        keep_replaced(root, db, prior, text)
        db.execute(
            "INSERT OR REPLACE INTO jobs VALUES (?,?,?)", (name, str(path), text)
        )
        if on_replace and prior and prior["path"] != str(path):
            old = Path(prior["path"])
            # Not a file which moved away, or this one spelled another way.
            if old.exists() and not old.samefile(path):
                on_replace(name, prior["path"])
        return "updated" if prior else "created"


def waiting_for_file(step, exc):
    return (
        step.get("type") == "file"
        and run_date.PATH.search(step.get("path", ""))
        and "No files match" in str(exc)
    )


def history_error(step, error, rule):
    """What history keeps. A missing dated file is named with its day, since
    both come from the job itself. Anything else keeps only a category."""
    if rule and waiting_for_file(step, error):
        if found := re.search(r"No files match (.+?)(?: \(Raw tables saved: .*)?$", error):
            name = re.split(r"[/\\]", found[1])[-1]
            return f"No file for run date {rule[1]}: {name}"
    return safe_error(error)


STORED_DATE = f"json_extract(sources, '$.\"{recovery.KEY}\".run_date')"
HANDED_DATE = f"json_extract(sources, '$.\"{recovery.KEY}\".handed_date')"


def loaded_date(root, name, day):
    """The run of this job which last loaded the date, else the last to try."""
    if not state_path(root, "jobs.db").exists():
        return None
    with database(root) as db:
        row = db.execute(
            f"SELECT started, status FROM runs WHERE job=? AND {STORED_DATE}=?"
            " ORDER BY status IN ('success','partial') DESC, rowid DESC LIMIT 1",
            (name, day),
        ).fetchone()
    return dict(date=day, at=row["started"], status=row["status"]) if row else None


def run_days(root, run_ids):
    """The stored run date of each of these runs that has one.

    Keyed by (run ID, job), and by (run ID, None) for a snapshot which names
    no job.
    """
    ids = sorted(i for i in run_ids if i)
    if not ids or not state_path(root, "jobs.db").exists():
        return {}
    marks = ",".join("?" * len(ids))
    with database(root) as db:
        rows = db.execute(
            f"SELECT run_id, {STORED_DATE} AS day,"
            f" json_extract(sources, '$.\"{recovery.KEY}\".job_file') AS job"
            f" FROM runs WHERE run_id IN ({marks})",
            ids,
        ).fetchall()
    return {
        (r["run_id"], job): r["day"]
        for r in rows
        if r["day"]
        for job in (r["job"], None)
    }


def notify_not_started(root, target, date=None):
    """Send the failure of a run which could not begin. What keeps the job from
    being read is left to the error of the command."""
    with suppress(Exception):
        name = file_id(root, target) if isinstance(target, Path) else target
        text = (
            utf8_text(target.resolve())
            if isinstance(target, Path)
            else lookup(root, name)["version"]
        )
        doc = compile_graph(parse(text))
        rule = doc.get("run_date")
        chain = notify.Chain()
        day = rule and (date or run_date.today(rule).isoformat())
        chain.record(name, doc, {}, day)
        chain.finish(False)


def date_info(root, name, rule, chosen=None):
    """What an editor reply says about the run date of a job."""
    if not rule:
        return None
    day = (
        run_date.parse_date(chosen) if chosen else run_date.today(rule)
    ).isoformat()
    return dict(date=day, **rule, previous=loaded_date(root, name, day))


def delete(root, name, *, expected=None):
    with lock(root, name), database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        jobs = definitions(db)
        require(name in jobs, f"Unknown job {name}")
        if expected is not None and expected != applied(jobs[name]):
            raise Changed("stateChanged")
        for k, parents in graph(jobs).items():
            require(name not in parents, f"Cannot delete {name}. Job {k} depends on it")
        db.execute("DELETE FROM jobs WHERE id=?", (name,))


def name_interruption(steps):
    """A stop between two steps finds none running. Name the next one, so that
    history can say where the run was interrupted."""
    if any(step.get("status") == "failed" for step in steps.values()):
        return
    for step in steps.values():
        if step.get("status") == "waiting" and not step.get("outcome"):
            step.update(
                status="failed",
                error="Interrupted",
                failure_code="retry_after_restore",
            )
            return


def recover(db, name, root):
    for row in db.execute(
        "SELECT rowid,run_id,steps,sources FROM runs WHERE job=? AND status='running'",
        (name,),
    ):
        sources = json.loads(row["sources"])
        state = sources.get(recovery.KEY)
        steps = json.loads(row["steps"])
        status = "interrupted"
        if state:
            from .preview import readonly

            try:
                with connections.project(root):
                    if cat := readonly(root):
                        recovery.reconcile(cat, state, row["run_id"])
            except Exception:
                # The process may have died after the swap but before the
                # journal write. Resume checks the catalog again under lock.
                state["uncertain"] = [
                    k
                    for k in state["targets"]
                    if k not in state["loaded"]
                    and steps.get(k, {}).get("status") == "running"
                ]
            status = "partial" if state["loaded"] else "failed"
            for key, step in steps.items():
                if step.get("status") == "running":
                    if key in state["loaded"]:
                        step.update(
                            status="done",
                            committed=state["loaded"][key],
                            **state.get("changes", {}).get(state["targets"][key], {}),
                        )
                    else:
                        step.update(
                            status="failed",
                            error="Interrupted",
                            failure_code="retry_after_restore",
                        )
            name_interruption(steps)
            state["interrupted"] = True
            for step in steps.values():
                if step.get("status") == "waiting":
                    step.update(status="skipped")
        db.execute(
            "UPDATE runs SET status=?,steps=?,sources=? WHERE rowid=?",
            (status, json.dumps(steps), json.dumps(sources), row["rowid"]),
        )


def applied(item):
    return (
        sha256((item["path"] + "\0" + item["version"]).encode()).hexdigest()
        if item
        else "missing"
    )


def keep_replaced(root, db, prior, text):
    """A run from before contents were kept is still explained by the text
    which is registered, until that is replaced."""
    if not prior or prior["version"] == text:
        return
    ran = db.execute(
        "SELECT 1 FROM runs WHERE job=? AND revision=?",
        (prior["id"], revision(prior["version"])),
    ).fetchone()
    if ran:
        job_versions.keep(root, prior["version"])


def stored_day(doc, state):
    """Bind the date and time zone a run started with."""
    rule, day = doc.get("run_date"), state.get("run_date")
    if not rule or not day:
        return run_date.bound(None)
    zone = state.get("run_timezone", rule["timezone"])
    return run_date.bound(dict(rule, timezone=zone), day)


def zone_changed(doc, state):
    """Whether the job's time zone differs from the one a run started with.

    The stored date names another day in another zone.
    """
    rule, zone = doc.get("run_date"), state.get("run_timezone")
    return bool(rule and zone and rule["timezone"] != zone)


def loaded_appends(state, steps):
    """Match publication receipts to the write modes at the time of the run."""
    targets = state.get("append_targets")
    if targets is None:  # Older receipts only kept the target names.
        targets = append_targets(steps)
    return [
        state["targets"][k]
        for k in [*state["loaded"], *state.get("uncertain", [])]
        if state["targets"][k] in targets
    ]


def append_targets(steps):
    return [
        s["table"]
        for s in steps.values()
        if s["type"] == "load" and s["mode"] == "append"
    ]


def logs(root, name, run_id=None, *, latest=False, editor_steps=None, editor_path=None):
    with database(root) as db:
        if db.execute(
            "SELECT 1 FROM runs WHERE job=? AND status='running'", (name,)
        ).fetchone():
            try:
                with lock(root, name):
                    recover(db, name, root)
                    # Reading the history below can hash large sources. Runs
                    # must not wait for that to write.
                    db.commit()
            except RuntimeError:
                pass
        cols = "rowid,job,run_id,started,status,duration,memory,steps,sources"
        newest = db.execute(
            "SELECT max(rowid) FROM runs WHERE job=?", (name,)
        ).fetchone()[0]
        if latest:
            cols += ",revision"
        query = f"SELECT {cols} FROM runs WHERE job=?"
        if run_id:
            query += " AND run_id=?"
        query += " ORDER BY rowid DESC"
        if latest or run_id:
            query += " LIMIT 1"
        rows = db.execute(query, (name, run_id) if run_id else (name,))

        def summary(row):
            r = dict(row)
            r["memory"] = json.loads(r["memory"]) if r["memory"] else None
            raw = r.pop("steps")
            sources = json.loads(r.pop("sources"))
            state = sources.pop(recovery.KEY, None)
            if state and state.get("run_date"):
                r["run_date"] = state["run_date"]
            older = r.pop("rowid") != newest
            # The peak may fall into a check, whose key nobody wrote into the job.
            if raw and (peak := (r["memory"] or {}).get("peak_step")):
                recorded = json.loads(raw)
                for k, table in (state["targets"] if state else {}).items():
                    if k in recorded:
                        recorded[k].setdefault("table", table)
                if (called := step_names(recorded).get(peak, peak)) != peak:
                    r["memory"]["peak_name"] = called
            r.update(
                tables_loaded=len(state["loaded"]) if state else 0,
                tables_total=len(state["targets"]) if state else 0,
            )
            reason = None
            failed = r["status"] in ("failed", "partial", "interrupted")
            if failed and state:
                r["loaded_appends"] = loaded_appends(state, editor_steps or {})
                if r["status"] == "partial" and r["tables_loaded"] == r["tables_total"]:
                    r["published_tables"] = [
                        state["targets"][k] for k in state["loaded"]
                    ]
                if state.get("uncertain"):
                    r["needs_reconciliation"] = [
                        state["targets"][k] for k in state["uncertain"]
                    ]
            if failed:
                reason = "newer_run" if older else recovery.reason(root, state)
                if not reason:
                    item = db.execute(
                        "SELECT path,version FROM jobs WHERE id=?", (name,)
                    ).fetchone()
                    path = Path(item["path"]) if item else root / (name + ".yaml")
                    try:
                        document = compile_graph(
                            parse(
                                path.read_text(encoding="utf-8")
                                if path.exists()
                                else item["version"]
                                if item
                                else ""
                            )
                        )
                        graph = document["steps"]
                        if zone_changed(document, state):
                            reason = "timezone_changed"
                        with connections.project(root), stored_day(document, state):
                            if reason:
                                pass
                            elif item and state.get("job_file") != recovery.job_file(
                                root, path
                            ):
                                reason = "source_changed"
                            else:
                                reason = recovery.reason(
                                    root, state, graph, path.parent
                                )
                    except (OSError, ValueError):
                        pass
            if failed and state and editor_path and reason in (None, "source_changed"):
                here = recovery.job_file(root, editor_path)
                if state.get("job_file") not in (None, here):
                    reason = "different_file"
            r["resume"] = dict(available=failed and not reason, reason=reason)
            errors = {s.get("error") for s in json.loads(raw or "{}").values()}
            # A stop after the last step leaves no step to carry the reason.
            errors -= {None}
            r["interrupted"] = failed and (
                errors == {"Interrupted"}
                or not errors
                and bool(state and state.get("interrupted"))
            )
            if raw and (
                run_id or latest or editor_steps is not None or r["status"] == "running"
            ):
                r["steps"] = json.loads(raw)
                for k, step in r["steps"].items():
                    # A run which succeeded has no step it never reached. Older
                    # records, and runs with no new files, do not mark these.
                    if r["status"] == "success" and step.get("status") == "skipped":
                        step["outcome"] = step.get("outcome") or "already_loaded"
                    if state and k in state["targets"]:
                        step.setdefault("table", state["targets"][k])
                    if step.get("committed") is not None and "inserted" in step.get(
                        "account", {}
                    ):
                        account = step["account"]
                        step.update(
                            added=account["inserted"],
                            updated=account["updated"],
                            deleted=account["deleted"],
                        )
                if editor_steps is not None and not (
                    run_id or latest or r["status"] == "running"
                ):
                    r["tables"] = [
                        {
                            k: s[k]
                            for k in (
                                "table",
                                "rows",
                                "added",
                                "updated",
                                "deleted",
                                "status",
                                "outcome",
                            )
                            if k in s
                        }
                        for s in r.pop("steps").values()
                        if s.get("table")
                    ]
            if run_id:
                r["sources"] = sources
            if r["status"] == "running":
                seconds = (
                    datetime.now(timezone.utc) - datetime.fromisoformat(r["started"])
                ).total_seconds()
                steps = r["steps"]
                current = next(
                    (k for k, v in steps.items() if v.get("status") == "running"), None
                )
                for value in steps.values():
                    if value.get("status") == "running":
                        value["duration"] = (
                            datetime.now(timezone.utc)
                            - datetime.fromisoformat(value["started"])
                        ).total_seconds()
                r.update(
                    current=current,
                    duration=max(seconds, r["duration"]),
                    completed=sum(
                        v.get("status") in ("success", "done", "skipped")
                        for v in steps.values()
                    ),
                    total=len(steps),
                )
            elif r["status"] == "interrupted" and "steps" in r:
                for step in r["steps"].values():
                    if step.get("status") == "running":
                        step["status"] = "interrupted"
            return r

        if run_id:
            row = rows.fetchone()
            if not row:
                raise ValueError(f"Unknown run {run_id} for {name}")
            return summary(row)
        return [summary(r) for r in rows]


def last_load(root, name, targets):
    """Find the last successful publication, skipping retries and equal upserts."""
    with database(root) as db:
        for row in db.execute(
            "SELECT started, steps, revision FROM runs WHERE job=? AND status='success' ORDER BY rowid DESC",
            (name,),
        ):
            steps = json.loads(row["steps"])
            for key, title in targets.items():
                step = steps.get(key, {})
                line = step.get("lineage", [])
                if (
                    step.get("status") in ("success", "done")
                    and step.get("outcome") != "unchanged"
                    and step.get("committed") is not None
                    and line
                    and line[-1]["title"] == title
                    and any(step["account"].get("inputs", {}).values())
                ):
                    return {
                        "started": row["started"],
                        "steps": steps,
                        "revision": row["revision"],
                    }
    return None


def listing(root):
    with database(root) as db:
        jobs = definitions(db)
    deps = graph(jobs)
    result = []
    for name, item in jobs.items():
        try:
            changed = utf8_text(Path(item["path"])) != item["version"]
        except (OSError, ValueError):
            changed = True
        last = next(iter(logs(root, name, latest=True)), None)
        if last:
            last.pop("revision")
            if last["status"] != "running":
                last.pop("steps", None)
        document = parse(item["version"])
        rule = document.get("run_date")
        dated = {}
        if rule:
            with suppress(ValueError):
                dated["run_date"] = date_info(root, name, run_date.parse(rule))
        result.append(
            dict(
                **dated,
                id=name,
                name=parse(item["version"]).get("name", name),
                changed=changed,
                last=last,
                next=[k for k, v in deps.items() if name in v],
            )
        )
    return result


def changes(value):
    result = {"table": value["table"]} if "table" in value else {}
    if value.get("committed") is not None or value.get("outcome") == "no_new_files":
        result.update(
            {k: value[k] for k in ("added", "updated", "deleted") if k in value}
        )
    return result


def safe_error(message):
    # Never persist arbitrary exception strings, SQL, samples or credentials.
    # Conversion messages carry one data value. Keep only the category, and
    # look at them first so a value cannot pose as another diagnostic.
    for category in ("Cannot convert value", "Required column"):
        if category in message:
            return category
    # A stop signal, not a fault of the step.
    if message == "Interrupted":
        return message
    # A refused replace_date names dates and counts. Its example row does not.
    if match := re.fullmatch(
        r"((?:No incoming rows for|[0-9]+ incoming rows are not on) [0-9-]{10})"
        r"(?:, for example .*)?\. Nothing was replaced",
        message,
        re.S,
    ):
        return match[1] + ". Nothing was replaced"
    if engine.database.localized_failure(message):
        return message
    if re.fullmatch(r"Expected at least [0-9]+ rows, found [0-9]+", message):
        return message
    if match := re.search(r"CSV line ([0-9]+) has ", message):
        return "CSV line " + match[1]
    # The sentence is ours and holds only the folder, which is what to fix.
    if match := re.match(
        r"Cannot read the folder .+?\. Check its permissions", message
    ):
        return match[0]
    if "Schema error: No field named " in message:
        return "Unknown column"
    for expression in (
        "Duplicate key",
        "Null key",
        "Unknown column",
        "Publication conflict",
        "Table already exists",
        "missing input",
        "Expected at least",
        "Incompatible join key types",
    ):
        if expression in message:
            return expression
    return "Step failed"


def mark_checks(steps, results):
    """A check step is named by no one in the job. Keep the table it guards."""
    for step in steps.values():
        if step["type"] == "load" and (parent := step["inputs"][0]) in results:
            if steps.get(parent, {}).get("type") == "check":
                results[parent]["check_of"] = step["table"]


def step_record(step, value, rule, observed=None):
    """What history keeps of one step, while the run goes on and after it."""
    error = value.get("error")
    account = dict(value.get("account", {}))
    if "warnings" in account:
        # Column names are no data, and say what to look at.
        account["warnings"] = [
            {f: w[f] for f in ("kind", "columns") if f in w}
            for w in account["warnings"]
        ]
    record = dict(
        account=account,
        lineage=value.get("lineage", []),
        committed=value.get("committed"),
        checks=[
            {
                key: v
                for key, v in c.items()
                if key in ("rule", "columns", "ok", "new", "existing")
                # What search found names documents and questions, no rows.
                or c["rule"] == "search"
                and key in ("top", "min", "total", "found", "failed")
            }
            for c in value.get("checks", [])
        ],
        status="failed" if error else value.get("status", "skipped"),
        outcome=value.get("outcome"),
        started=value.get("started"),
        finished=value.get("finished"),
        blocked_by=value.get("blocked_by"),
        file_counts={
            key: len(paths) for key, paths in value.get("files", {}).items()
        },
        rows=value.get("rows"),
        duration=value.get("duration", 0),
        error=history_error(step, error, rule) if error else None,
    )
    record.update(changes(value))
    if error:
        record["failure_code"] = value.get("failure_code", "unknown")
    for field in (
        "raw",
        "raw_status",
        "raw_rows",
        "snapshot",
        "check_of",
        "missing",
        "documents",
        "unreadable",
    ):
        if field in value:
            record[field] = value[field]
    if observed is not None:
        record["source_schema"] = observed
    return record


def unneeded_steps(steps, results):
    """A table with no new files drops the steps which lead to it. They have
    no result, though the run did not leave them behind."""
    return set().union(
        *(
            files.ancestors(steps, k)
            for k, v in results.items()
            if v.get("outcome") in ("no_new_files", "already_loaded") and k in steps
        )
    ) - set(results)


def fixed_date(db, name, doc, run_id, chain, *, state=None):
    """The rule and date of this run, fixed before it reads anything.

    ``state`` is the failed run being resumed.
    """
    rule = doc["run_date"]
    root_job = name == chain.target
    if root_job and chain.chosen and not rule:
        raise ValueError(
            "The job has no run_date, so a date cannot be chosen. "
            "Add run_date: {days_ago: 1}"
        )
    if state is not None:
        stored = state.get("run_date")
        if root_job and chain.chosen and chain.chosen != stored:
            raise ValueError(
                f"This run used run date {stored}. Resume it without another date"
            )
        if zone_changed(doc, state):
            raise ValueError(run_date.ZONE_CHANGED)
        if rule and not stored:
            raise ValueError(
                "The job gained run_date after this run. Start a new run"
            )
        chain.handed[name] = stored or state.get("handed_date")
        if not rule:
            return None
        return dict(rule, timezone=state["run_timezone"]), stored
    # A date goes along the after edges, when the jobs waited for agree.
    dates = {chain.handed.get(parent) for parent in doc.get("after", [])}
    inherited = dates.pop() if len(dates) == 1 else None
    if not rule:
        # A job without a rule shows no date, and hands on what it would have got.
        first = None
        if chain.requested:
            first = db.execute(
                f"SELECT {HANDED_DATE} AS day FROM runs WHERE job=? AND run_id=?"
                f" AND {HANDED_DATE} IS NOT NULL ORDER BY rowid LIMIT 1",
                (name, run_id),
            ).fetchone()
        chain.handed[name] = first["day"] if first else inherited
        return None
    chosen = chain.chosen
    if chain.requested:
        # The date of a run ID is the one it first started with.
        row = db.execute(
            f"SELECT {STORED_DATE} AS day FROM runs WHERE job=? AND run_id=?"
            f" AND {STORED_DATE} IS NOT NULL ORDER BY rowid LIMIT 1",
            (name, run_id),
        ).fetchone()
        if row:
            if chosen and chosen != row["day"]:
                raise ValueError(
                    f"Run ID {run_id} used run date {row['day']}, not {chosen}. "
                    "Use a new run ID for another date"
                )
            chosen = row["day"]
    day = chosen or inherited or run_date.today(rule, chain.now).isoformat()
    chain.handed[name] = day
    return rule, day


def chained(deps, done):
    """The jobs which a chain runs once these have succeeded, in order."""
    done, found = set(done), []
    for k in TopologicalSorter(deps).static_order():
        if k not in done and deps[k] and set(deps[k]) <= done:
            found.append(k)
            done.add(k)
    return found


def left_out(jobs, deps, done, failed, chain):
    """What a failure keeps from running, and which of it Resume of the failed
    job does not reach, with the run date the chain would have given."""
    missed = chained(deps, done | {failed})
    covered = set(chained(deps, {failed}))
    handed, by_hand = dict(chain.handed), []
    for k in missed:
        doc = parse(jobs[k]["version"])
        dates = {handed.get(parent) for parent in deps[k]}
        day = dates.pop() if len(dates) == 1 else None
        if rule := doc.get("run_date"):
            with suppress(ValueError):
                rule = run_date.parse(rule)
                day = chain.chosen or day or run_date.today(rule, chain.now).isoformat()
        handed[k] = day
        if k not in covered:
            by_hand.append(dict(job=k, date=day if rule else None))
            covered |= {k, *chained(deps, {k})}
    return dict(
        failed=failed,
        jobs=missed,
        by_hand=by_hand,
        transform_only=chain.transform_only,
    )


def execute_one(root, item, run_id, results, chain):
    from . import memory

    name = item["id"]
    chain.current = name
    try:
        doc = compile_graph(parse(item["version"]))
    except ValueError as exc:
        failure = ValueError(f"{name}: {exc}")
        failure.steps = results
        failure.run_id = run_id
        failure.memory = None
        raise failure from exc
    # Before the row which names it, and without the lock of the history.
    definition = job_versions.keep(root, item["version"])
    if definition == "failed":
        if chain.on_unkept:
            chain.on_unkept()
            chain.on_unkept = None
    # The caller holds the lock of this job.
    with database(root) as live:
        started = datetime.now(timezone.utc).isoformat()
        retry = chain.resume and name == chain.target
        with live:
            recover(live, name, root)
            if retry:
                previous = live.execute(
                    "SELECT rowid,* FROM runs WHERE job=? ORDER BY rowid DESC LIMIT 1",
                    (name,),
                ).fetchone()
                require(previous, "No failed run to resume")
                if chain.requested and previous["run_id"] != chain.requested:
                    older = live.execute(
                        "SELECT 1 FROM runs WHERE job=? AND run_id=?",
                        (name, chain.requested),
                    ).fetchone()
                    require(older, f"Unknown run {chain.requested} for {name}")
                    raise ValueError("newer_run")
                require(
                    previous["status"] in ("partial", "failed", "interrupted"),
                    "No failed run to resume",
                )
                run_id = previous["run_id"]
                row = previous["rowid"]
                state = json.loads(previous["sources"]).get(recovery.KEY)
                require(state, "not_kept")
                state.pop("interrupted", None)
                require(
                    state.get("job_file")
                    == recovery.job_file(root, Path(item["path"])),
                    "source_changed",
                )
                # Resume reads as the run did. It cannot become one which
                # reads no external source.
                require(
                    state["transform_only"] or not chain.transform_only,
                    "This run also read external sources. "
                    "Resume it without --transform-only",
                )
                chain.transform_only = state["transform_only"]
                rule = fixed_date(live, name, doc, run_id, chain, state=state)
            else:
                rule = fixed_date(live, name, doc, run_id, chain)
                state = recovery.create(
                    doc["steps"], chain.transform_only, Path(item["path"]).parent
                )
                state["job_file"] = recovery.job_file(root, Path(item["path"]))
                state["append_targets"] = append_targets(doc["steps"])
                state["definition"] = definition
                if rule:
                    state.update(run_date=rule[1], run_timezone=rule[0]["timezone"])
                elif day := chain.handed.get(name):
                    state["handed_date"] = day
                row = live.execute(
                    "INSERT INTO runs(job,run_id,started,status,duration,steps,sources,revision) VALUES (?,?,?,'running',0,'{}',?,?)",
                    (
                        name,
                        run_id,
                        started,
                        json.dumps({recovery.KEY: state}),
                        revision(item["version"]),
                    ),
                ).lastrowid
        if not retry:
            recovery.sweep(root, live, name)
        with run_date.bound(*(rule or (None,))):
            start = time.monotonic()

            def save():
                with database(root) as db:
                    db.execute(
                        "UPDATE runs SET sources=? WHERE rowid=?",
                        (json.dumps({recovery.KEY: state}), row),
                    )

            journal = recovery.Journal(
                root, Path(item["path"]).parent, state, save, doc["steps"]
            )

            if retry:
                with connections.project(root):
                    journal.remaining = journal.prepare(
                        engine.storage.catalog(root), run_id, results
                    )
                state["append_targets"] = append_targets(doc["steps"])
                state["definition"] = definition
                now = revision(item["version"])
                # The row keeps one hash. What it said before stays beside it.
                if previous["revision"] and previous["revision"] != now:
                    state.setdefault("revisions", []).append(previous["revision"])
                with live:
                    live.execute(
                        "UPDATE runs SET status='running',started=?,revision=?,sources=? WHERE rowid=?",
                        (started, now, json.dumps({recovery.KEY: state}), row),
                    )

            def progress(key, steps, execution_order):
                # Do not replace a signal exception already unwinding the CLI.
                if sys.exception() is None:
                    check_stop()
                plan = {}
                mark_checks(doc["steps"], results)
                unneeded = unneeded_steps(doc["steps"], results)
                for k in dict.fromkeys([*execution_order, *results, *unneeded]):
                    step = steps.get(k, doc["steps"].get(k, {}))
                    value = (
                        dict(outcome="already_loaded")
                        if k in unneeded
                        else results[k]
                    )
                    plan[k] = dict(
                        title=step.get("name") or step.get("table") or k,
                        **step_record(step, value, rule, observations.get(k)),
                    )
                    if step.get("save_raw") and not plan[k].get("raw"):
                        # The raw table to show while the step runs. What
                        # happened to it is known only when the step ends.
                        plan[k]["raw"] = step["save_raw"]
                        if chain.transform_only:
                            plan[k]["raw_status"] = "rawUsed"
                try:
                    with database(root) as db:
                        db.execute(
                            "UPDATE runs SET steps=?,duration=? WHERE rowid=?",
                            (
                                json.dumps(plan, default=str),
                                time.monotonic() - start,
                                row,
                            ),
                        )
                except (sqlite3.Error, StoreError):
                    pass

            result = {}
            observations = {}
            meter = None
            report = None
            status = "failed"

            def record():
                """Write how the run ended. Return what its steps said."""
                mark_checks(doc["steps"], results)
                unneeded = unneeded_steps(doc["steps"], results)
                steps = {}
                for k in dict.fromkeys([*doc.get("steps", {}), *results]):
                    value = results.get(k, {})
                    if k in unneeded:
                        value = dict(outcome="already_loaded")
                    steps[k] = step_record(
                        doc["steps"].get(k, {}), value, rule, observations.get(k)
                    )
                chain_steps.update(steps)
                with database(root) as db:
                    db.execute(
                        "UPDATE runs SET status=?,duration=?,steps=?,sources=?,memory=? WHERE rowid=?",
                        (
                            status,
                            time.monotonic() - start,
                            json.dumps(steps, default=str),
                            json.dumps(
                                {**result.get("sources", {}), recovery.KEY: state}
                            ),
                            json.dumps(report),
                            row,
                        ),
                    )

            chain_steps = {}
            try:
                try:
                    with connections.project(root), memory.monitor(root, job=True) as meter:
                        result = engine.execute(
                            doc,
                            Path(item["path"]).parent,
                            run_id,
                            results=results,
                            catalog_root=root,
                            progress=progress,
                            published_rows=chain.published,
                            transform_only=chain.transform_only,
                            observations=observations,
                            journal=journal,
                            retry=retry,
                            job=state["job_file"],
                            parallel=chain.parallel,
                            on_repeat=chain.on_repeat,
                        )
                finally:
                    if meter is not None:
                        report = meter.report()
                journal.prune()
                result.update(
                    memory=report,
                    tables_loaded=len(state["loaded"]),
                    tables_total=len(state["targets"]),
                    status="success",
                )
                if rule:
                    result["run_date"] = rule[1]
                status = "success"
                # A success which cannot be written is reported like a
                # failure, with the tables which are loaded.
                record()
                return result
            except (Exception, SystemExit, KeyboardInterrupt) as exc:
                status = "failed"
                # A catalog can commit and lose the reply, or the SQLite write
                # can fail. All workers have stopped before we inspect receipts.
                for k, value in results.items():
                    if not value.pop("publishing", False):
                        continue
                    if "committed" in value:
                        state["loaded"][k] = value["committed"]
                    else:
                        try:
                            with connections.project(root):
                                recovery.reconcile(
                                    engine.storage.catalog(root), state, run_id, only=k
                                )
                        except Exception:
                            state.setdefault("uncertain", []).append(k)
                            value["outcome"] = "needs_reconciliation"
                        if k in state["loaded"]:
                            value["committed"] = state["loaded"][k]
                if state["loaded"]:
                    status = "partial"
                if isinstance(exc, (KeyboardInterrupt, SystemExit, InterruptedError)):
                    for k, value in results.items():
                        if value.get("status") == "running":
                            if k in state["loaded"]:
                                value.update(status="done", committed=state["loaded"][k])
                            else:
                                value.update(
                                    status="failed",
                                    error="Interrupted",
                                    failure_code="retry_after_restore",
                                )
                    name_interruption(results)
                    state["interrupted"] = True
                    for value in results.values():
                        if value.get("status") == "waiting":
                            value["status"] = "skipped"
                    if not isinstance(exc, Exception):
                        raise
                loc = doc.get("locations", {}).get(str(exc).partition(":")[0], name)
                saved = [
                    v["raw"] for v in results.values() if v.get("raw_status") == "rawSaved"
                ]
                suffix = f" (Raw tables saved: {', '.join(saved)})" if saved else ""
                text = f"{exc}{suffix}"
                if not isinstance(exc, engine.Several):
                    text = f"{loc}: {text}"
                failure = ValueError(text)
                failure.status = status
                failure.resume_target = name if name != chain.target else None
                reason = recovery.reason(root, state)
                failure.resume = dict(available=reason is None, reason=reason)
                failure.loaded = [state["targets"][k] for k in state["loaded"]]
                failure.appended = loaded_appends(state, doc["steps"])
                failure.needs_reconciliation = [
                    state["targets"][k] for k in state.get("uncertain", [])
                ]
                failure.total = len(state["targets"])
                failure.locations = doc.get("locations", {})
                failure.steps = results
                failure.run_id = run_id
                failure.memory = report
                if rule:
                    failure.run_date = rule[1]
                raise failure from exc
            finally:
                # A history which cannot be written must not take the place of
                # the report. The row stays running, and the next command reads
                # from the catalog what happened. After a success this is the
                # second write, and without a row nothing else is at stake.
                with suppress(sqlite3.Error, StoreError):
                    record()
                chain.record(name, doc, chain_steps, rule and rule[1])


# HTTP requests run on daemon threads. Keep the process alive while they
# finish recording their last commit and release their project locks.
_activity = Condition()
_running = 0
_stopping = False


def request_stop():
    global _stopping
    _stopping = True


def stop():
    with _activity:
        _activity.wait_for(lambda: _running == 0, timeout=5)


@contextmanager
def active_run():
    global _running
    with _activity:
        check_stop()
        _running += 1
    try:
        yield
    finally:
        with _activity:
            _running -= 1
            _activity.notify_all()


def check_stop():
    if _stopping:
        raise InterruptedError("Interrupted")


@active_run()
def run(
    root,
    target,
    run_id=None,
    only=False,
    results=None,
    *,
    transform_only=False,
    resume=False,
    parallel=None,
    expected=None,
    candidate=None,
    on_wait=None,
    on_repeat=None,
    on_unkept=None,
    date=None,
):
    if date is not None:
        date = run_date.parse_date(date).isoformat()
    if parallel is not None:
        from .memory import parallel as settings

        settings(root, value=parallel)
    # Editor counts give way until this run and the ones after it have ended.
    with memory.running():
        chain = notify.Chain()
        chain.resume = resume
        chain.parallel = parallel
        chain.on_repeat = on_repeat
        chain.on_unkept = on_unkept
        chain.requested = run_id
        # One instant, so that jobs which run next agree about today.
        chain.now = datetime.now(timezone.utc)
        chain.chosen = date
        chain.target = file_id(root, target) if isinstance(target, Path) else target
        chain.transform_only = transform_only
        success = False
        try:
            # Keep the editor job locked through its downstream runs. Never hold
            # a database write transaction while executing a pipeline.
            with lock(root, target) if candidate else nullcontext():
                result = _run(
                    root,
                    target,
                    run_id,
                    only,
                    results,
                    chain,
                    expected,
                    candidate,
                    on_wait,
                )
                if candidate:
                    with database(root) as db:
                        db.execute("BEGIN IMMEDIATE")
                        current = definitions(db)
                        if applied(current.get(target)) != expected:
                            raise Changed("stateChanged")
                        current[target] = candidate
                        checked_graph(current, target)
                        keep_replaced(
                            root, db, definitions(db).get(target), candidate["version"]
                        )
                        db.execute(
                            "UPDATE jobs SET path=?, version=? WHERE id=?",
                            (candidate["path"], candidate["version"], target),
                        )
            success = True
            return result
        finally:
            chain.finish(success)


def _run(root, target, run_id, only, results, chain, expected, candidate, on_wait):
    if run_id is None:
        run_id = uuid4().hex
    require(bool(run_id.strip()), "Expected a nonempty run id")
    if results is None:
        results = {}
    # A timer must read the definition promoted by the preceding run.
    # Release its lock before following downstream jobs.
    name = file_id(root, target) if isinstance(target, Path) else target
    with nullcontext() if candidate else lock(root, name, on_wait=on_wait):
        if isinstance(target, Path):
            path = target.resolve()
            item = dict(
                id=name, path=str(path), version=utf8_text(path)
            )
            return execute_one(root, item, run_id, results, chain)
        with database(root) as db:
            jobs = definitions(db)
        require(target in jobs, f"Unknown job {target}")
        if expected is not None and expected != applied(jobs[target]):
            raise Changed("stateChanged")
        if candidate:
            jobs[target] = candidate
        deps = checked_graph(jobs, target) if candidate else graph(jobs)
        try:
            result = execute_one(root, jobs[target], run_id, results, chain)
        except Exception as exc:
            if not only:
                exc.not_run = left_out(jobs, deps, set(), target, chain)
            raise
    run_id = result.get("run_id", run_id)
    done = {target}
    if not only:
        for k in TopologicalSorter(deps).static_order():
            if k not in done and deps[k] and set(deps[k]) <= done:
                chain.current = (
                    k  # Notify the correct job even if lock acquisition fails.
                )
                with lock(root, k, on_wait=on_wait):
                    with database(root) as db:
                        current = definitions(db).get(k)
                    parents = (
                        parse(current["version"]).get("after", []) if current else []
                    )
                    if not parents or not set(parents) <= done:
                        result.setdefault("skipped_downstream", {})[k] = (
                            "removed" if not current else "dependencies_changed"
                        )
                        continue
                    try:
                        result.setdefault("downstream", {})[k] = execute_one(
                            root, current, run_id, {}, chain
                        )
                    except Exception as exc:
                        # The caller ran another job, and must not take this
                        # failure for one of its own steps.
                        exc.downstream = k
                        exc.not_run = left_out(jobs, deps, done, k, chain)
                        raise
                    done.add(k)
    return result
