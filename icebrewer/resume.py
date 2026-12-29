"""Run-scoped source receipts. Only generated file names recorded in SQLite are owned."""

import base64
import codecs
import fcntl
import hashlib
import json
import os
import re
import stat
import time
from functools import wraps
from threading import RLock
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

from . import evaluation, files, storage
from .state import state_path

TTL = 7 * 86400
KEY = "icebrewer:resume"
KEPT_NAME = re.compile(r"[a-f0-9]{32}\.parquet")


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str).encode()
    ).hexdigest()


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def job_file(root, path):
    # Keep project-relative identity stable across host/container mounts.
    path = path.resolve()
    root = root.resolve()
    return (
        digest(("project", path.relative_to(root)))
        if path.is_relative_to(root)
        else digest(("external", path))
    )


def fingerprint(root, step, consumed=None):
    paths = (
        sorted(consumed, key=str if step["path"].startswith("s3://") else None)
        if consumed is not None
        else files.matches(files.pattern_for(root, step["path"]), root)
    )
    if step["path"].startswith("s3://"):
        return [[digest(str(p)), digest(str(p)), digest(p.identity)] for p in paths]
    actual_root = files.canonical(root)
    mapped = (
        files.representatives(paths)
        if step.get("only_new")
        else {p: files.canonical(p) for p in paths}
    )
    return [
        [
            digest(files.anchored(root, p)),
            digest(files.anchored(actual_root, identity)),
            consumed[p] if consumed is not None else files.content_digest(p),
        ]
        for p, identity in mapped.items()
    ]


def request(root, steps, k):
    from . import database

    step = steps[k]
    kind = step["type"]
    if kind == "file":
        pattern = files.pattern_for(root, step["path"])
        result = {
            "pattern": pattern
            if isinstance(pattern, str)
            else files.anchored(root, pattern),
            "location": files.request_path(root, step["path"]),
            "only_new": bool(step.get("only_new")),
        }
    elif kind == "database":
        result = {"database": database.request_key(step)}
    elif kind == "iceberg":
        return {
            "table": step["table"],
            "selector": str(int(step["snapshot"])) if "snapshot" in step else "current",
        }
    elif kind == "embed":
        return {"embed": signature(steps, k)}
    else:
        return None
    if step.get("save_raw"):
        result["raw"] = step["save_raw"]
        if kind == "file":
            result["reading"] = reading(step)
    return result


def reading(step):
    """The settings which decide what a file becomes, as the saved copy has it.

    Only their digest: the names of parts are text of a document."""
    settings = {
        "header": step.get("header", True),
        "delimiter": step.get("delimiter", ","),
        "encoding": codecs.lookup(step.get("encoding", "utf-8")).name,
        "types": step.get("types", {}),
        "parts": step.get("parts", {}),
    }
    return digest(settings)


def check_files(root, req, records, previous):
    # A newly selected subset must not conceal additions to the old glob.
    names = {v for row in records for v in row[:2]}
    for _, old, outcome in previous:
        if "fingerprint" not in outcome:
            continue
        prior = outcome["fingerprint"]
        if old["location"] == req["location"]:
            if prior != records:
                raise ValueError("source_changed")
        elif any(name in names for row in prior for name in row[:2]):
            # Overlap is with the files the run actually read. A corrected
            # path to a previously unseen file is a new request.
            source = {"path": old["pattern"], "only_new": old["only_new"]}
            if fingerprint(root, source) != prior:
                raise ValueError("source_changed")


def undelivered(entry):
    """Whether the run stopped before any step received what this read got.

    A read is marked so until its raw snapshot or its kept copy is recorded,
    and only then handed on.
    """
    return entry.get("lost") == "unrecorded"


def lookup(state, steps, needed, root, cat=None):
    """Resolve only earlier attempts. Never share reads between running steps."""
    used = set().union(
        *(files.ancestors(steps, k) for k in loaded_steps(state, steps, root))
    )
    prior = []
    for r in state["receipts"]:
        entry = state["inputs"][r["outcome"]]
        if not undelivered(entry):
            prior.append((r["step"], r["request"], entry))
        elif r["step"] in used:
            raise ValueError("source_changed")
    selected = {}
    for k in needed:
        req = request(root, steps, k)
        if req is None:
            continue
        matches = []
        if cat is not None and "selector" in req:
            table = cat.load_table(storage.name(req["table"]))
            uid = str(table.metadata.table_uuid)
        for name, old, outcome in prior:
            if "reading" in req and old.get("raw") == req["raw"]:
                # The saved copy was read with the settings of then. Runs of
                # earlier versions do not say which those were.
                old = {"reading": req["reading"], **old}
                if old["reading"] != req["reading"]:
                    raise ValueError("source_changed")
            if "pattern" in req and "pattern" in old:
                if not req["location"]:
                    # An archived folder cannot be resolved. Only an exact raw
                    # request can be served without reading the files again.
                    if (
                        "raw" in req
                        and old.get("location")
                        and dict(old, location=None) == req
                    ):
                        matches.append((name, outcome))
                    continue
                if not old.get("location"):
                    raise ValueError("source_changed")
                if (
                    old["pattern"] == req["pattern"]
                    and old["location"] != req["location"]
                ):
                    raise ValueError("source_changed")
                if old != dict(req, pattern=old["pattern"]):
                    continue
            elif cat is not None and "selector" in req:
                if old.get("table") == req["table"] and outcome["uuid"] != uid:
                    raise ValueError("source_changed")
                if old.get("selector") != req["selector"] or outcome["uuid"] != uid:
                    continue
            elif old != req:
                continue
            matches.append((name, outcome))
        if "pattern" in req and not req["location"] and not matches:
            raise ValueError("source_changed")
        own = [e for name, e in matches if name == k]
        candidates = own or [e for _, e in matches]
        if candidates:
            if len({e.get("checksum") or digest(e) for e in candidates}) != 1:
                raise ValueError("source_changed")
            selected[k] = candidates[0]
        if (
            "pattern" in req
            and not ("raw" in req and candidates)
            and any("fingerprint" in entry for _, _, entry in prior)
        ):
            records = fingerprint(root, steps[k])
            check_files(root, req, records, prior)
            selected[k] = {"fingerprint": records}
    return selected


def in_order(step):
    """Keep the column order of new mappings, which sorted JSON would lose."""
    found = {
        field: list(step[field].items())
        for field in ("columns", "group_by")
        if step["type"] in ("tidy", "aggregate") and isinstance(step.get(field), dict)
    }
    return {**step, **found} if found else step


def signature(steps, k, base=None):
    branch = {a: steps[a] for a in files.ancestors(steps, k)}
    # Other questions are another check. They are named from the job's folder.
    for a, step in branch.items():
        if "search" in step:
            path = evaluation.listed(base, step["search"]["questions"])
            rule = dict(step["search"], sha256=evaluation.digest(path))
            branch[a] = dict(step, search=rule)
    # Table options act only when a table is created, so a loaded target
    # stays loaded when they change.
    # So are other contents of a code file, or of one beside it.
    for a, step in branch.items():
        if step["type"] == "python":
            from . import python_step  # only a job which has such a step

            found = python_step.fingerprint(base, step["code"])
            branch[a] = dict(step, sha256=found)
    display = {
        "name",
        "title",
        "notes",
        "x",
        "y",
        "position",
        "language",
        "table_options",
    }
    branch = {
        a: {key: v for key, v in step.items() if key not in display}
        for a, step in branch.items()
    }
    branch = {a: in_order(step) for a, step in branch.items()}
    if steps[k]["type"] != "load":
        return digest(branch)
    # Publish and verify IDs are allocated in serve order, unlike named
    # sources and transforms. Use stable internal names for these two nodes.
    load = branch.pop(k)
    parent = load["inputs"][0]
    if steps[parent]["type"] == "check":
        branch[":check"] = branch.pop(parent)
        load = dict(load, inputs=[":check"])
    branch[":load"] = load
    return digest(branch)


def loaded_steps(state, steps, base):
    by_table = {name: key for key, name in targets(steps).items()}
    loaded = {}
    for old, rows in state["loaded"].items():
        key = by_table.get(state["targets"][old])
        if key is None:
            raise ValueError("upstream_changed")
        if state["signatures"][old] != signature(steps, key, base):
            raise ValueError("upstream_changed")
        loaded[key] = rows
    return loaded


def targets(steps):
    return {k: s["table"] for k, s in steps.items() if s["type"] == "load"}


def required(steps, loaded):
    return set().union(
        *(files.ancestors(steps, k) for k in targets(steps) if k not in loaded)
    )


def create(steps, transform_only, base):
    return dict(
        created=time.time(),
        transform_only=transform_only,
        inputs={},
        receipts=[],
        loaded={},
        targets=targets(steps),
        signatures={k: signature(steps, k, base) for k in steps},
    )


def path(root, name):
    if not KEPT_NAME.fullmatch(name):
        raise ValueError("kept_data_missing")
    return state_path(root, "resume", name)


def identity(info):
    # A rename preserves these fields. Birth time also distinguishes recycled
    # inode numbers on filesystems that expose it.
    return [info.st_dev, info.st_ino, getattr(info, "st_birthtime", None)]


def owned(candidate, entry):
    try:
        info = candidate.lstat()
        if not stat.S_ISREG(info.st_mode) or identity(info) != entry.get("identity"):
            return False
        if "stamp" in entry and entry["stamp"] != [
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        ]:
            return False
        if "marker" in entry:
            return (
                os.getxattr(candidate, "user.icebrewer", follow_symlinks=False)
                == entry["marker"].encode()
            )
        return True
    except OSError:
        return False


def discard(root, entry):
    # Old journals recorded only a name. It is unsafe to infer ownership from
    # that name, even if an object with the expected suffix still exists.
    if not entry.get("identity"):
        return
    name = entry["file"]
    if not KEPT_NAME.fullmatch(name):
        return
    p = state_path(root, "resume") / name
    candidates = (p,) if "checksum" in entry else (p.with_suffix(".tmp"), p)
    for candidate in candidates:
        if owned(candidate, entry):
            candidate.unlink(missing_ok=True)


def sweep(root, db, name):
    # The current job is already locked. A resume takes its lock *before*
    # opening retained inputs and may still appear failed in SQLite.
    from .jobs import AlreadyRunning, lock

    sweep_job(root, db, name)
    candidates = db.execute(
        "SELECT job,sources FROM runs WHERE job<>? AND status<>'running' AND sources LIKE ?",
        (name, '%"file"%'),
    ).fetchall()
    expired = set()
    for row in candidates:
        state = json.loads(row["sources"]).get(KEY)
        if (
            state
            and time.time() - state["created"] > TTL
            and any("file" in entry for entry in state["inputs"].values())
        ):
            expired.add(row["job"])
    for job in expired:
        try:
            with lock(root, job):
                # Re-read after locking. Another process could have resumed
                # or retired this receipt since the first query.
                sweep_job(root, db, job, expired_only=True)
        except AlreadyRunning:
            continue


def sweep_job(root, db, name, expired_only=False):
    rows = db.execute(
        "SELECT rowid,job,status,sources FROM runs WHERE job=? AND sources LIKE '%\"icebrewer:resume\"%'",
        (name,),
    ).fetchall()
    for row in rows:
        sources = json.loads(row["sources"])
        state = sources.get(KEY)
        if state and (
            not expired_only
            or (
                row["status"] != "running"
                and time.time() - state.get("created", time.time()) > TTL
            )
        ):
            # A job which failed before it read anything kept nothing.
            for key, entry in list(state.get("inputs", {}).items()):
                if "file" not in entry:
                    continue
                discard(root, entry)
                del state["inputs"][key]
                with db:
                    db.execute(
                        "UPDATE runs SET sources=? WHERE rowid=?",
                        (json.dumps(sources), row["rowid"]),
                    )


def verify(root, entry):
    p = path(root, entry["file"])
    if checksum(p) != entry["checksum"]:
        raise ValueError("kept_data_missing")
    schema = pa.ipc.read_schema(pa.BufferReader(base64.b64decode(entry["schema"])))
    pf = pq.ParquetFile(p)
    if pf.metadata.num_rows != entry["rows"]:
        raise ValueError("kept_data_missing")
    value = pf.read()
    if len(value) != entry["rows"] or not value.schema.equals(
        schema, check_metadata=True
    ):
        raise ValueError("kept_data_missing")
    return value


def reason(root, state, steps=None, source_root=None, *, replay=None, cat=None):
    # Of a job which failed in a run of all before it began, only that the run
    # was one is noted.
    if not state or state.keys() <= {"night"}:
        return "not_kept"
    if "job_file" not in state or "inputs" not in state:
        return "source_changed"
    if time.time() - state["created"] > TTL:
        return "expired"
    inputs = state["inputs"]
    if steps is not None:
        try:
            loaded = loaded_steps(state, steps, source_root)
        except ValueError:
            return "upstream_changed"
        needed = required(steps, loaded)
        if not needed and state["targets"]:
            return None
        if not state["targets"]:
            needed = set(steps)
        try:
            inputs = lookup(state, steps, needed, source_root, cat)
        except Exception:
            return "source_changed"
        if replay is not None:
            replay.update(inputs)
    for entry in inputs.values():
        # Such a read is made again. A raw snapshot it left is used instead.
        if undelivered(entry):
            continue
        if entry.get("lost"):
            return "not_kept"
        if "file" in entry and "checksum" not in entry:
            return "not_kept"
        if "checksum" in entry:
            try:
                if checksum(path(root, entry["file"])) != entry["checksum"]:
                    return "kept_data_missing"
            except (OSError, ValueError, KeyError):
                return "kept_data_missing"
    return None


def reconcile(cat, state, run_id, only=None):
    """A catalog commit can win the race with a crash before SQLite is updated."""
    job = state.get("job_file")
    for k, name in state["targets"].items():
        if only is not None and only != k:
            continue
        table = cat.load_table(name) if cat.table_exists(name) else None
        snap = files.run_snapshot(table, run_id, job) if table else None
        record = None if snap or not table else files.noop(table, run_id, job)
        if snap or record is not None:
            summary = snap.summary if snap else record
            if counts := storage.changes(summary):
                state.setdefault("changes", {})[name] = counts
            if k not in state["loaded"]:
                total = storage.stored_rows(snap) if snap else None
                state["loaded"][k] = (
                    int(total)
                    if total is not None
                    else table.scan(
                        snapshot_id=snap.snapshot_id if snap else None
                    ).count()
                )
        elif k in state["loaded"]:
            raise ValueError("upstream_changed")


def serialized(fn):
    @wraps(fn)
    def wrapped(self, *args, **kwargs):
        with self.lock:
            return fn(self, *args, **kwargs)

    return wrapped


class Journal:
    def __init__(self, root, source_root, state, save, steps):
        self.lock = RLock()
        self.root, self.source_root, self.state, self.save, self.steps = (
            root,
            source_root,
            state,
            save,
            steps,
        )

        self.slots = {}
        self.replay = {}

    def database(self, k, s):
        from . import database

        # The rows since the table's mark are read again, not kept: the mark
        # which goes with them must be the one of this read.
        if "_incremental" in s:
            return database.read(s)
        if entry := self.replay.get(k):
            return verify(self.root, entry)
        value = database.read(s)
        self.keep(k, value)
        return value

    def prepare(self, cat, run_id, results):
        state = self.state
        reconcile(cat, state, run_id)
        state.pop("uncertain", None)
        loaded = loaded_steps(state, self.steps, self.source_root)
        if time.time() - state["created"] > TTL:
            self.prune()
            raise ValueError("expired")
        if error := reason(
            self.root, state, self.steps, self.source_root, replay=self.replay, cat=cat
        ):
            raise ValueError(error)
        state.update(
            loaded=loaded,
            targets=targets(self.steps),
            signatures={
                k: signature(self.steps, k, self.source_root) for k in self.steps
            },
        )
        self.save()
        if not state["targets"]:
            return self.steps
        needed = required(self.steps, state["loaded"])
        for k, s in self.steps.items():
            if k not in needed:
                # Done before, which sets it apart from a step never reached.
                results[k] = dict(status="skipped", outcome="already_loaded")
                if k in state["loaded"]:
                    results[k].update(
                        table=s["table"],
                        rows=state["loaded"][k],
                        committed=state["loaded"][k],
                        **state.get("changes", {}).get(s["table"], {}),
                    )
        return {k: s for k, s in self.steps.items() if k in needed}

    def prune(self):
        # Only after success: until then a repair can reuse any previously
        # read place, even after all its former consumers have committed.
        for k, e in list(self.state["inputs"].items()):
            discard(self.root, e)
            del self.state["inputs"][k]
            self.save()

    @serialized
    def already_loaded(self, cat, k, run_id):
        """A table which holds this run from an earlier attempt counts as loaded."""
        if k in self.state["targets"]:
            reconcile(cat, self.state, run_id, only=k)
            self.save()

    @serialized
    def loaded(self, k, rows):
        self.state["loaded"][k] = rows
        self.save()

    def collected(self, k, step):
        consumed = step["_watches"][-1].hashes if step["_watches"] else step["_objects"]
        self.file_read(
            step.get("_source_key", k), fingerprint(self.source_root, step, consumed)
        )

    def file_read(self, k, actual):
        if self.replay.get(k, {}).get("fingerprint", actual) != actual:
            raise ValueError("source_changed")
        self.pin(
            k,
            fingerprint=actual,
            **({"lost": "unrecorded"} if self.steps[k].get("save_raw") else {}),
        )

    @serialized
    def pin(self, k, **values):
        inputs = self.state["inputs"]
        if k not in self.slots:
            self.slots[k] = k if k not in inputs else ":" + uuid4().hex
            if k in self.steps:
                self.state["receipts"].append(
                    {
                        "step": k,
                        "request": request(self.source_root, self.steps, k),
                        "outcome": self.slots[k],
                    }
                )
        slot = self.slots[k]
        if "snapshot" in values and "fingerprint" in inputs.get(slot, {}):
            values["fingerprint"] = inputs[slot]["fingerprint"]
        inputs[slot] = values
        self.save()

    @serialized
    def keep(self, k, value):
        folder = state_path(self.root, "resume")
        name = uuid4().hex + ".parquet"
        receipt = {}
        try:
            p = path(self.root, name)
            tmp = p.with_suffix(".tmp")
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            cap = int(os.getenv("ICEBREWER_KEEP_BYTES", str(4 << 30)))
            if cap <= 0:
                raise ValueError("not_kept")
            with os.fdopen(
                os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
            ) as stream:
                receipt = dict(file=name, identity=identity(os.fstat(stream.fileno())))
                if receipt["identity"][2] is None and hasattr(os, "setxattr"):
                    marker = uuid4().hex
                    try:
                        os.setxattr(stream.fileno(), "user.icebrewer", marker.encode())
                    except OSError:
                        pass  # Some volumes do not support extended attributes.
                    else:
                        receipt["marker"] = marker
                self.pin(k, lost="unrecorded", **receipt)
                pq.write_table(
                    value, stream, version="2.6", use_compliant_nested_type=False
                )
                stream.flush()
                os.fsync(stream.fileno())
            # Serialize the cap check and rename across jobs in this project.
            fd = os.open(folder, os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                if (
                    sum(f.stat().st_size for f in folder.glob("*.parquet"))
                    + tmp.stat().st_size
                    > cap
                ):
                    raise ValueError("not_kept")
                # Atomic no-replace publication. A crash between link and
                # unlink leaves two names for the recorded inode.
                if not owned(tmp, receipt):
                    raise ValueError("not_kept")
                os.link(tmp, p, follow_symlinks=False)
                if owned(tmp, receipt):
                    tmp.unlink()
                os.fsync(fd)
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)
            info = p.lstat()
            if not owned(p, receipt):
                raise ValueError("not_kept")
            self.pin(
                k,
                **receipt,
                stamp=[info.st_size, info.st_mtime_ns, info.st_ctime_ns],
                checksum=checksum(p),
                rows=len(value),
                schema=base64.b64encode(value.schema.serialize()).decode(),
            )
        except (OSError, ValueError, pa.ArrowException):
            discard(self.root, receipt)
            self.pin(k, lost=True)
