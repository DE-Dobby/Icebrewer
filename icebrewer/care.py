"""Table care: expire old snapshots, merge small files, remove unused files.

It deletes files, so where something is not certain the file is kept and the
reason is said. A preview reads and writes nothing. Each action commits first
and deletes after, so that one which is killed leaves only files which nothing
refers to.
"""

import json
import os
import re
import sqlite3
import time
from contextlib import closing, suppress
from datetime import datetime, timezone
from uuid import uuid4

from pyiceberg.expressions import AlwaysTrue
from pyiceberg.io.pyarrow import ArrowScan, _dataframe_to_data_files
from pyiceberg.table import FileScanTask
from pyiceberg.table.update import RemoveSnapshotsUpdate
from pyiceberg.table.update.snapshot import ManageSnapshots

from . import care_guard, care_keep, care_lock, care_store, care_trim, files, memory
from . import hold, storage, table_step
from .care_guard import Refused
from .state import state_path

PARTS = ("expire", "compact", "orphans")
KEEP_DAYS = 30
KEEP = 10
ORPHAN_DAYS = 3
SMALL = 32 * 1024 * 1024
GROUP = 64 * 1024 * 1024
# What says that a table needs care.
FREEABLE = 100 * 1024 * 1024
MANY_SMALL = 100
DAY = 24 * 60 * 60 * 1000
INCREMENTAL = "icebrewer.incremental"
# Only these names are ever unused files. Whatever else lies there is kept.
UNUSED = {
    "data": re.compile(r".+\.parquet"),
    "metadata": re.compile(
        r".+\.avro|.+\.metadata\.json|icebrewer-[0-9a-f]{32}\.json"
    ),
}


class Stopped(Exception):
    pass


def now_ms():
    return int(time.time() * 1000)


# What a table is


class Table:
    """One table with what care may do to it. ``blocked`` refuses everything,
    ``keeping`` refuses whatever deletes a file."""

    def __init__(self, root, cat, name):
        self.root, self.cat, self.name = root, cat, storage.name(name)
        self.store = self.folder = self.keeping = self.blocked = None
        if not cat.table_exists(name):
            raise Refused("careNoTable", table=name)
        self.table = cat.load_table(name)
        self._manifests, self._lists, self._read = {}, {}, {}
        try:
            self.store = care_store.store_for(root, cat)
            if care_guard.foreign(self.table):
                raise Refused("careForeign")
            self.folder = self.store.folder(name, self.table)
            if self.store.shared(name, self.folder):
                self.keeping = Refused("careShared")
        except Refused as refusal:
            self.blocked = refusal

    def reload(self):
        self.table = self.cat.load_table(self.name)

    def refusal(self, part):
        if self.blocked:
            return self.blocked
        return self.keeping if part != "compact" else None

    # References

    def manifests(self, snapshot):
        """The manifests of a snapshot. A list never changes once written, and
        a preview asks for each of them more than once."""
        found = self._lists.get(snapshot.manifest_list)
        if found is None:
            found = self._lists[snapshot.manifest_list] = [
                self._read.setdefault(m.manifest_path, m)
                for m in snapshot.manifests(self.table.io)
            ]
        return found

    def entries(self, manifest):
        found = self._manifests.get(manifest.manifest_path)
        if found is None:
            found = self._manifests[manifest.manifest_path] = [
                (e.data_file.file_path, e.data_file.file_size_in_bytes)
                for e in manifest.fetch_manifest_entry(
                    self.table.io, discard_deleted=True
                )
            ]
        return found

    def references(self, snapshots):
        """Each file which these snapshots read, with its size."""
        found = {}
        statistics = {s.snapshot_id: s for s in self.table.metadata.statistics}
        partitions = {
            s.snapshot_id: s for s in self.table.metadata.partition_statistics
        }
        for snapshot in snapshots:
            found[snapshot.manifest_list] = self.store.size(snapshot.manifest_list)
            for manifest in self.manifests(snapshot):
                found[manifest.manifest_path] = manifest.manifest_length
                found.update(self.entries(manifest))
            for kind in (statistics, partitions):
                if one := kind.get(snapshot.snapshot_id):
                    found[one.statistics_path] = one.file_size_in_bytes
            ref = snapshot.summary.get(files.PROPERTY) if snapshot.summary else None
            if ref:
                location = ref.split(" ", 1)[1]
                found[location] = self.store.size(location)
        for name, ref in self.table.properties.items():
            if name.startswith(files.PROPERTY + "."):
                location = ref.split(" ", 1)[1]
                found[location] = self.store.size(location)
        return found

    def old_metadata(self):
        """The metadata files which the next commit deletes."""
        if not care_trim.ours(self.table):
            return 0, 0
        log = self.table.metadata.metadata_log[: -care_trim.KEEP or None]
        sizes = [self.store.size(e.metadata_file) for e in log]
        return len([s for s in sizes if s]), sum(sizes)

    def borrowed(self):
        """The files which a table of another tool reads. A tool may add files
        of this folder to a table of its own."""
        found = set()
        for other, metadata in self.store.others(self.name):
            try:
                table = self.store.read(metadata)
                if not care_guard.foreign(table):
                    continue
                # Its metadata files too: it may have written them here.
                named = [table.metadata_location]
                named += [e.metadata_file for e in table.metadata.metadata_log]
                named += [s.statistics_path for s in table.metadata.statistics]
                for snapshot in table.metadata.snapshots:
                    named.append(snapshot.manifest_list)
                    for manifest in snapshot.manifests(table.io):
                        named.append(manifest.manifest_path)
                        named += [
                            e.data_file.file_path
                            for e in manifest.fetch_manifest_entry(table.io)
                        ]
                found |= _identities(named)
            except Exception as exc:
                raise Refused("careOtherUnread", table=other) from exc
        return found


# Which snapshots stay


def _job_texts(root):
    """Every text which can name a snapshot: job files, applied and not, and
    the drafts of the editor."""
    from . import jobs

    for _, path, version in jobs.rows(
        state_path(root, "jobs.db"), "SELECT id, path, version FROM jobs"
    ):
        yield version
        if os.path.isfile(path):
            yield _read(path)
    seen = set()
    # A job file may lie in a linked folder, and each folder is read once.
    for folder, inner, names in os.walk(root, onerror=_unreadable, followlinks=True):
        found = os.stat(folder)
        if (found.st_dev, found.st_ino) in seen:
            inner.clear()
            continue
        seen.add((found.st_dev, found.st_ino))
        inner[:] = [n for n in inner if not n.startswith(".") and n != "node_modules"]
        for name in names:
            if name.lower().endswith((".yaml", ".yml")):
                path = os.path.join(folder, name)
                if os.path.isfile(path):
                    yield _read(path)
    drafts = state_path(root, "drafts")
    if drafts.is_dir():
        for path in drafts.iterdir():
            if path.is_file():
                yield _read(path)


def _unreadable(exc):
    raise Refused("careUnreadable", file=exc.filename) from exc


def _read(path):
    try:
        with open(path, "rb") as stream:
            return stream.read(8 * 1024 * 1024).decode(errors="replace")
    except OSError as exc:
        _unreadable(exc)


def _numbers_in(value):
    if isinstance(value, dict):
        for key, inner in value.items():
            if key == "snapshot" and isinstance(inner, int):
                yield inner
            else:
                yield from _numbers_in(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _numbers_in(inner)


def _runs(root):
    """The runs which did not succeed, and the snapshots they pinned."""
    from . import jobs

    path = state_path(root, "jobs.db")
    try:
        rows = jobs.rows(
            path, "SELECT run_id, sources FROM runs WHERE status != 'success'"
        )
        pins = set()
        for _, sources in rows:
            pins.update(_numbers_in(json.loads(sources or "{}")))
    except (sqlite3.Error, ValueError) as exc:
        raise Refused("careUnreadable", file=path) from exc
    return {run for run, _ in rows}, pins


def _marks(snapshot):
    summary = snapshot.summary
    if not summary:
        return {}
    return {
        name: value
        for name, value in summary.additional_properties.items()
        # And the position of a collect step, which a merge must carry over.
        if name.startswith((INCREMENTAL + ".", "icebrewer.collect."))
    }


def _keeps_rows(snapshot):
    """Whether no row of its parent is gone after this snapshot. A look back
    for an incremental mark stops where this is not so."""
    summary = snapshot.summary
    if not summary:
        return False
    if summary.operation.value in ("append", "replace"):
        return True
    mode = summary.get("load-mode")
    if mode == "compact":
        return True
    return mode in ("upsert", "append") and summary.get("icebrewer.deleted") == "0"


def _back_to_mark(table, snapshot):
    """The snapshots from this one back to the nearest with a mark, or none."""
    path, seen = [], set()
    while snapshot and snapshot.snapshot_id not in seen:
        seen.add(snapshot.snapshot_id)
        path.append(snapshot)
        if _marks(snapshot):
            return path
        if not _keeps_rows(snapshot):
            break
        parent = snapshot.parent_snapshot_id
        snapshot = None if parent is None else table.snapshot_by_id(parent)
    return []


def _for_marks(table, staying):
    """What must stay so that the next incremental load finds its mark, from the
    current snapshot and from any a rollback may return to. Removing a snapshot
    between them would cut the way back."""
    newest = {}
    for snapshot in sorted(
        table.metadata.snapshots, key=lambda s: (s.timestamp_ms, s.sequence_number or 0)
    ):
        for name in _marks(snapshot):
            newest[name, snapshot.summary.get(files.JOB)] = snapshot.snapshot_id
    if not newest:
        return set()
    found = set(newest.values())
    for snapshot_id in staying | found:
        found.update(
            s.snapshot_id
            for s in _back_to_mark(table, table.snapshot_by_id(snapshot_id))
        )
    return found


def _as_of(as_of):
    """The time of the preview which is followed, never later than now."""
    return now_ms() if as_of is None else min(as_of, now_ms())


def expiring(care, keep_days, keep, as_of):
    """The snapshots which care would remove."""
    table = care.table
    snapshots = sorted(
        table.metadata.snapshots,
        key=lambda s: (s.timestamp_ms, s.sequence_number or 0),
        reverse=True,
    )
    as_of = _as_of(as_of)
    cutoff = as_of - keep_days * DAY
    # What came after the preview stays, and takes none of the places of the
    # newest ones: what was shown is what goes.
    staying = {s.snapshot_id for s in snapshots if s.timestamp_ms > as_of}
    shown = [s for s in snapshots if s.timestamp_ms <= as_of]
    staying.update(s.snapshot_id for s in shown[: max(keep, 1)])
    # So was the one which was current then: a rollback had returned to it, and
    # a load since has left it behind.
    then = [e for e in table.metadata.snapshot_log if e.timestamp_ms <= as_of]
    if then:
        staying.add(then[-1].snapshot_id)
    staying.update(s.snapshot_id for s in snapshots if s.timestamp_ms >= cutoff)
    staying.update(ref.snapshot_id for ref in table.metadata.refs.values())
    if table.metadata.current_snapshot_id is not None:
        staying.add(table.metadata.current_snapshot_id)
    failed, pins = _runs(care.root)
    staying.update(pins)
    staying.update(
        s.snapshot_id
        for s in snapshots
        if s.summary and s.summary.get("run-id") in failed
    )
    named = set()
    for text in _job_texts(care.root):
        named.update(re.findall(r"\d{10,}", text))
    staying.update(s.snapshot_id for s in snapshots if str(s.snapshot_id) in named)
    staying.update(_for_marks(table, staying))
    # An overwrite is a delete and an append, and history reads them as one.
    for snapshot in snapshots:
        if snapshot.snapshot_id not in staying or not snapshot.parent_snapshot_id:
            continue
        parent = table.snapshot_by_id(snapshot.parent_snapshot_id)
        if (
            parent
            and parent.summary
            and parent.summary.operation.value == "delete"
            and parent.summary.get("run-id") == snapshot.summary.get("run-id")
        ):
            staying.add(parent.snapshot_id)
    return {s.snapshot_id for s in snapshots} - staying


def plan_expiry(care, keep_days, keep, as_of):
    table = care.table
    ids = expiring(care, keep_days, keep, as_of)
    staying = [s for s in table.metadata.snapshots if s.snapshot_id not in ids]
    gone = care.references(
        [s for s in table.metadata.snapshots if s.snapshot_id in ids]
    )
    kept = care.references(staying)
    free = {path: size for path, size in gone.items() if path not in kept}
    count, size = care.old_metadata()
    published = [s.timestamp_ms for s in storage.published(table) if s in staying]
    return dict(
        ids=ids,
        files=free,
        count=len(ids),
        bytes=sum(free.values()) + (size if ids else 0),
        since=min(published, default=None),
    )


def expire(care, keep_days, keep, as_of, progress, stop):
    plan = plan_expiry(care, keep_days, keep, as_of)
    if not plan["ids"]:
        return dict(count=0, bytes=0)
    table = care.table
    updates = (
        RemoveSnapshotsUpdate(snapshot_ids=sorted(plan["ids"])),
        *care_keep.carry(table, plan["ids"], storage.published(table)),
    )
    if stop():
        raise Stopped
    old = care.old_metadata()[1]
    borrowed = care.borrowed()
    storage.commit_main(table, None, updates)
    care.reload()
    if any(care.table.snapshot_by_id(i) for i in plan["ids"]):
        raise Refused("careMoved")
    kept = care.references(care.table.metadata.snapshots)
    blob = _named(care.table)
    deleted = old - care.old_metadata()[1]
    held = borrowed | _identities(kept)
    for location in plan["files"]:
        if location in kept or os.path.basename(location) in blob:
            continue
        with suppress(Refused, OSError):
            path = care_store.local(location)
            if care_store.identity(path) not in held:
                deleted += care.store.delete(care.folder, path) or 0
    return dict(count=len(plan["ids"]), bytes=max(deleted, 0))


def _identities(locations):
    found = set()
    for location in locations:
        with suppress(Refused, OSError):
            found.add(care_store.identity(care_store.local(location)))
    return found


def _named(table):
    """Every word of the summaries and properties, where a file can be named."""
    words = [str(v) for v in table.properties.values()]
    for snapshot in table.metadata.snapshots:
        if snapshot.summary:
            words.extend(map(str, snapshot.summary.additional_properties.values()))
    return "\n".join(words)


# Small files


def plan_compaction(care):
    """The groups of small files which become one file each."""
    table = care.table
    if table.current_snapshot() is None:
        return [], 0
    small, partitions = 0, {}
    spec = table.spec().spec_id
    for task in table.scan().plan_files():
        if task.file.file_size_in_bytes >= SMALL:
            continue
        small += 1
        if not task.delete_files and task.file.spec_id == spec:
            partitions.setdefault(repr(task.file.partition), []).append(task)
    groups = []
    for tasks in partitions.values():
        group, size = [], 0
        for task in sorted(tasks, key=lambda t: t.file.file_path):
            if group and size + task.file.file_size_in_bytes > GROUP:
                groups.append(group)
                group, size = [], 0
            group.append(task)
            size += task.file.file_size_in_bytes
        groups.append(group)
    return [g for g in groups if len(g) > 1], small


def _same(written, read):
    """Whether the rows read back are the rows written, in their order."""
    if len(written) != len(read) or written.column_names != read.column_names:
        return False
    for old, new in zip(written.columns, read.columns):
        if old.type != new.type:
            new = new.cast(old.type)
        # NaN is not equal to NaN, but reads the same.
        if not old.equals(new) and repr(old.to_pylist()) != repr(new.to_pylist()):
            return False
    return True


def _arrow(table, metadata, tasks):
    return ArrowScan(metadata, table.io, metadata.schema(), AlwaysTrue()).to_table(
        tasks
    )


def _carried(table, base):
    """What the new snapshot says again, for those who read the current one."""
    summary = base.summary
    props = {
        "load-mode": "compact",
        "icebrewer.added": "0",
        "icebrewer.updated": "0",
        "icebrewer.deleted": "0",
    }
    if last := hold.loaded(table, base)[0]:
        props[hold.LOADED] = last
    for name in ("icebrewer.run-date", "source-snapshots", files.JOB):
        if value := summary.get(name):
            props[name] = value
    for snapshot in (base, *care_keep.chain(table, base)):
        if value := (snapshot.summary.get("icebrewer.raw")):
            props["icebrewer.raw"] = value
            break
    # A raw table reads these from its current snapshot. Elsewhere an earlier
    # overwrite must go on hiding them from the check for a repeated append.
    raw = "icebrewer.raw" in props
    if (value := summary.get(files.CONTENT)) and (
        raw or care_keep.mode(base) not in ("overwrite", "create")
    ):
        props[files.CONTENT] = value
    if ref := care_keep.tracked(table, base):
        props[files.PROPERTY] = ref
    # The incremental marks of the newest snapshot which holds them, and never
    # one from before rows were replaced.
    if marked := _back_to_mark(table, base):
        props.update(_marks(marked[-1]))
    return props


def compact(care, keep_days, keep, as_of, progress, stop):
    groups, _ = plan_compaction(care)
    total = sum(map(len, groups))
    if not groups:
        return dict(count=0, into=0, bytes=0)
    table = care.table
    base = table.current_snapshot()
    tx = table.transaction()
    branch = "stage_" + uuid4().hex
    ManageSnapshots(tx).create_branch(base.snapshot_id, branch).commit()
    written, done, staged = [], 0, None
    try:
        with memory.monitor(care.root):
            memory.step(care.name)
            progress(0, total)
            for group in groups:
                if stop():
                    raise Stopped
                data = _arrow(table, table.metadata, group)
                memory.check(extra_bytes=data.nbytes)
                data = table_step.arrange(tx.table_metadata, data)
                new = []
                for data_file in _dataframe_to_data_files(
                    table_metadata=tx.table_metadata, df=data, io=table.io
                ):
                    # The writer leaves this to the commit, and a read asks.
                    data_file.spec_id = tx.table_metadata.default_spec_id
                    written.append(data_file)
                    new.append(data_file)
                tasks = [FileScanTask(f) for f in new]
                if not _same(data, _arrow(table, tx.table_metadata, tasks)):
                    raise Refused("careRows")
                del data
                memory.check()
                done += len(group)
                progress(done, total)
            if stop():
                raise Stopped
            props = _carried(table, base)
            with tx.update_snapshot(
                snapshot_properties=props, branch=branch
            ).overwrite() as change:
                for group in groups:
                    for task in group:
                        change.delete_data_file(task.file)
                for data_file in written:
                    change.append_data_file(data_file)
            staged = tx.table_metadata.refs[branch].snapshot_id
            after = tx.table_metadata.snapshot_by_id(staged)
            if storage.stored_rows(after) != storage.stored_rows(base):
                raise Refused("careRows")
            storage.check_files(table, tx.table_metadata, staged)
            storage.publish(table, tx, branch, staged)
    except BaseException as exc:
        # A lost answer may follow a commit which was made. Only a table which
        # does not hold the snapshot lets the files go.
        with suppress(Exception):
            now = care.cat.load_table(care.name)
            if staged is None or now.snapshot_by_id(staged) is None:
                for data_file in written:
                    care.store.delete(
                        care.folder, care_store.local(data_file.file_path)
                    )
        if isinstance(exc, ValueError) and "Publication conflict" in str(exc):
            raise Refused("careMoved") from exc
        raise
    care.reload()
    return dict(count=total, into=len(written), bytes=0)


# Unused files


def plan_orphans(care, as_of=None):
    """The files of the folder of a table which nothing refers to."""
    store, table, folder = care.store, care.table, care.folder
    referenced = care.references(table.metadata.snapshots)
    referenced[table.metadata_location] = 0
    named = [e.metadata_file for e in table.metadata.metadata_log]
    named += store.previous_metadata(care.name)
    protected = set()
    for location in referenced:
        try:
            protected.add(care_store.identity(care_store.local(location)))
        except FileNotFoundError:
            # Something the table reads is not there: its folder cannot be
            # judged by what is listed.
            raise Refused("careMissing") from None
    for location in named:
        with suppress(OSError):
            protected.add(care_store.identity(care_store.local(location)))
    protected |= care.borrowed()
    blob = _named(table)
    old = (_as_of(as_of) - ORPHAN_DAYS * DAY) / 1000
    unused = {}
    for part, pattern in UNUSED.items():
        if not (folder / part).is_dir():
            continue
        for path, found in store.files(folder / part):
            if (
                pattern.fullmatch(path.name)
                and found.st_mtime < old
                and (found.st_dev, found.st_ino) not in protected
                and path.name not in blob
            ):
                unused[path] = found.st_size
    return unused


def orphans(care, keep_days, keep, as_of, progress, stop):
    unused = plan_orphans(care, as_of)
    count = size = 0
    progress(0, len(unused))
    for done, path in enumerate(sorted(unused), 1):
        if stop():
            break
        if (removed := care.store.delete(care.folder, path)) is not None:
            count, size = count + 1, size + removed
        if not done % 100 or done == len(unused):
            progress(done, len(unused))
    return dict(count=count, bytes=size)


ACTIONS = dict(expire=expire, compact=compact, orphans=orphans)


# What the page and the command show


def measure(care):
    """The size, snapshots and files of a table as it is."""
    table = care.table
    current = table.current_snapshot()
    result = dict(
        snapshots=len(table.metadata.snapshots),
        rows=storage.stored_rows(current) if current else 0,
        files=None,
        small=None,
        size=None,
    )
    if current and current.summary:
        with suppress(TypeError, ValueError):
            result["files"] = int(current.summary.get("total-data-files"))
        with suppress(TypeError, ValueError):
            result["size"] = int(current.summary.get("total-files-size"))
    elif not current:
        result.update(files=0, small=0, size=0)
    # Also a table which care refuses is read for what the list shows.
    if care.store:
        with suppress(Refused, OSError, ValueError):
            folder = care.folder or care.store.folder(care.name, table)
            result["size"] = sum(s.st_size for _, s in care.store.files(folder))
        if current:
            with suppress(Refused, OSError, ValueError):
                found = [t.file.file_size_in_bytes for t in table.scan().plan_files()]
                result.update(files=len(found), small=sum(s < SMALL for s in found))
    return result


def reason(refusal):
    return dict(key=refusal.key, values={k: str(v) for k, v in refusal.values.items()})


def preview(care, keep_days=KEEP_DAYS, keep=KEEP):
    """What each action would do now. Reads only."""
    as_of = now_ms()
    result = dict(
        table=care.name,
        as_of=as_of,
        days=keep_days,
        keep=keep,
        refused=reason(care.blocked) if care.blocked else None,
        **measure(care),
    )
    for part in PARTS:
        if refusal := care.refusal(part):
            result[part] = dict(refused=reason(refusal))
            continue
        try:
            if part == "expire":
                plan = plan_expiry(care, keep_days, keep, as_of)
                result[part] = {k: plan[k] for k in ("count", "bytes", "since")}
            elif part == "compact":
                groups, _ = plan_compaction(care)
                result[part] = dict(count=sum(map(len, groups)), into=len(groups))
            else:
                unused = plan_orphans(care, as_of)
                result[part] = dict(count=len(unused), bytes=sum(unused.values()))
        except Refused as refusal:
            result[part] = dict(refused=reason(refusal))
        except FileNotFoundError:
            result[part] = dict(refused=reason(Refused("careMissing")))
    freeable = sum(result[p].get("bytes", 0) for p in ("expire", "orphans"))
    result["freeable"] = freeable
    result["status"] = (
        "skip"
        if care.blocked
        else "need"
        if freeable >= FREEABLE or (result["small"] or 0) >= MANY_SMALL
        else "ok"
    )
    return result


def table_names(cat):
    names = []
    for namespace in cat.list_namespaces():
        for found in cat.list_tables(namespace):
            with suppress(ValueError):
                names.append(storage.name(".".join(found)))
    return sorted(names)


# History


def _database(root):
    path = state_path(root, "care.db")
    db = sqlite3.connect(path, timeout=10)
    db.execute(
        "CREATE TABLE IF NOT EXISTS care(table_name TEXT, action TEXT, time TEXT, "
        "status TEXT, counts TEXT)"
    )
    return db


def record(root, name, action, status, counts):
    state_path(root, "care.db").parent.mkdir(exist_ok=True)
    with closing(_database(root)) as db, db:
        db.execute(
            "INSERT INTO care VALUES (?,?,?,?,?)",
            (
                name,
                action,
                datetime.now(timezone.utc).isoformat(),
                status,
                json.dumps(counts),
            ),
        )


def _note(result, root, name, action, status, counts):
    """Keep the history. A history which cannot be written does not turn work
    which was done into a failure."""
    try:
        record(root, name, action, status, counts)
    except (sqlite3.Error, OSError):
        result["unrecorded"] = True


def history(root, name=None):
    """The newest care of one table, or the time of the last care of each.
    Nothing where the history cannot be read."""
    try:
        return _history(state_path(root, "care.db"), name)
    except (sqlite3.Error, ValueError):
        return [] if name else {}


def _history(path, name):
    if not path.exists():
        return [] if name else {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='care'"
        ).fetchone():
            return [] if name else {}
        if name is None:
            return dict(
                db.execute(
                    "SELECT table_name, max(time) FROM care WHERE status='done' "
                    "GROUP BY table_name"
                )
            )
        rows = db.execute(
            "SELECT action, time, status, counts FROM care WHERE table_name=? "
            "ORDER BY rowid DESC LIMIT 50",
            (name,),
        ).fetchall()
    return [
        dict(action=a, time=t, status=s, **json.loads(c))
        for a, t, s, c in reversed(rows)
    ]


# Doing it


def busy(exc, table):
    refusal = (
        Refused("careTaken")
        if exc.care
        else Refused("careBusy", job=exc.job)
        if exc.job
        else Refused("careBusyUnnamed")
    )
    refusal.busy = True
    return refusal


def open_catalog(root):
    """The catalog of the project for a look which writes nothing, or ``None``
    where it holds no table yet."""
    from .preview import readonly

    cat = readonly(root)
    if isinstance(cat, storage.LocalCatalog) and cat.lock_folder is None:
        # Table care asks where the tables are. Nothing commits through this.
        cat.lock_folder = state_path(root.resolve(), "catalog.db").parent
    return cat


def run(
    root,
    name,
    parts=PARTS,
    *,
    keep_days=KEEP_DAYS,
    keep=KEEP,
    as_of=None,
    progress=None,
    stop=None,
    finished=None,
):
    """Do ``parts`` to one table and say what changed. ``progress`` is told the
    part, how many of its files are done, and of how many, and ``finished``
    what each part did."""
    stop = stop or (lambda: False)
    name = storage.name(name)
    try:
        with care_lock.tidying(root, name):
            return _run(
                root, name, parts, keep_days, keep, as_of, progress, stop, finished
            )
    except care_lock.Busy as exc:
        raise busy(exc, name) from None


def _run(root, name, parts, keep_days, keep, as_of, progress, stop, finished):
    care = Table(root, storage.catalog(root), name)
    if care.blocked:
        raise care.blocked
    before = measure(care)
    result = dict(table=name, before=before, done=[], stopped=False)
    for part in (p for p in PARTS if p in parts):
        if refusal := care.refusal(part):
            result["done"].append(dict(part=part, refused=reason(refusal)))
            continue
        if stop():
            result["stopped"] = True
            break
        report = (lambda p: lambda n, total: progress and progress(p, n, total))(part)
        report(0, 0)
        try:
            counts = ACTIONS[part](care, keep_days, keep, as_of, report, stop)
        except Stopped:
            result["stopped"] = True
            break
        except (Refused, FileNotFoundError) as exc:
            refusal = exc if isinstance(exc, Refused) else Refused("careMissing")
            _note(result, root, name, part, "failed", dict(refused=reason(refusal)))
            result["done"].append(dict(part=part, refused=reason(refusal)))
            result["failed"] = True
            break
        except Exception as exc:
            _note(result, root, name, part, "failed", dict(error=str(exc)[:500]))
            result["done"].append(dict(part=part, error=str(exc)))
            result["failed"] = True
            break
        result["done"].append(dict(part=part, **counts))
        if finished:
            finished(result["done"][-1])
        if counts["count"]:
            _note(result, root, name, part, "done", counts)
        care.reload()
        if stop():
            result["stopped"] = True
            break
    care.reload()
    result["after"] = measure(care)
    return result
