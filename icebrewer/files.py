"""Local file selection and immutable, snapshot-scoped ingestion manifests."""

import base64
import errno
import fcntl
import fnmatch
import glob
import hashlib
import json
import os
import re
import stat
import sys
import time
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from uuid import uuid4

import pyarrow as pa
from pyiceberg.table.update import SetPropertiesUpdate

from . import (
    care_keep,
    combine,
    connections,
    formats,
    memory,
    new_columns,
    own_files,
    parts,
    run_date,
    s3,
    table_step,
)
from .state import RestoreError, failure_code, nfc

PROPERTY = "icebrewer.files.v1"


def key_for(root, path):
    """The path as the job spells it, the same whatever the run date."""
    return path if path.startswith("s3://") else root / path


def pattern_for(root, path):
    return key_for(root, run_date.fill_path(path))


# What a listing may skip. Any other failure could hide files which are there.
ABSENT = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ENAMETOOLONG)


def unreadable(folder, exc):
    """Fail on the outermost folder which cannot be searched."""
    while (parent := os.path.dirname(folder)) != folder:
        try:
            os.stat(os.path.join(parent or ".", "."))
            break
        except OSError:
            folder = parent
    raise RestoreError(
        f"Cannot read the folder {in_project(folder)}. Check its permissions"
    ) from exc


def in_project(folder):
    """A folder of the project by its name there, not from the top of the disk.

    The sentence is kept in the history and sent with notifications, where a
    home folder has no place.
    """
    if root := connections.bound_project():
        # A link which refuses is named where it leads, links resolved.
        for top in (Path(root), Path(os.path.realpath(root))):
            if Path(folder).is_relative_to(top):
                inside = Path(folder).relative_to(top)
                return str(inside) if inside.parts else top.name
    return folder or "."


def present(path):
    """The status of a path, or None where there is nothing."""
    try:
        return os.stat(path)
    except ValueError:
        return None
    except OSError as exc:
        if exc.errno in ABSENT:
            return None
        # A link is refused where it leads, not where it sits.
        real = os.path.realpath(path) if os.path.islink(path) else path
        unreadable(os.path.dirname(real), exc)


def entries(folder):
    try:
        with os.scandir(folder or ".") as found:
            listed = list(found)
        # Names without search permission cannot be told apart from no files.
        os.stat(os.path.join(folder or ".", "."))
        return listed
    except OSError as exc:
        if exc.errno in ABSENT:
            return []
        unreadable(folder, exc)


def hidden(name):
    return name.startswith(".")


def below(folder):
    """What ``**`` means: the folder and everything under it, hidden names apart."""
    yield folder
    for entry in entries(folder):
        if hidden(entry.name):
            continue
        try:
            nested = entry.is_dir()
        except OSError as exc:
            if exc.errno in ABSENT:
                continue
            unreadable(folder, exc)
        path = os.path.join(folder, entry.name)
        if nested:
            yield from below(path)
        else:
            yield path


def named(folder, part):
    """The paths which a part of a pattern without wildcards means."""
    path = os.path.join(folder, part)
    name = nfc(part)
    # The Mac opens a name in either form, and it is kept as written there.
    if name == unicodedata.normalize("NFD", part) or os.path.lexists(path):
        return [path]
    try:
        with os.scandir(folder or ".") as listed:
            found = [
                os.path.join(folder, e.name)
                for e in listed
                if nfc(e.name) == name
            ]
    except OSError:
        found = []
    return found or [path]


def walk(start, parts):
    """What the pattern ``parts`` under ``start`` may mean.

    Not ``glob``, which compares spellings. A folder which a wildcard has to
    search and cannot fails here, so that no file is passed over.
    """
    found = [start]
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        if part == "**":
            found = [p for folder in found for p in below(folder)]
        elif glob.has_magic(part):
            wanted = nfc(part)
            found = [
                os.path.join(folder, e.name)
                for folder in found
                for e in entries(folder)
                if (hidden(part) or not hidden(e.name))
                and fnmatch.fnmatchcase(nfc(e.name), wanted)
            ]
        else:
            found = [p for folder in found for p in named(folder, part)]
            if not last:
                # This names a folder which cannot be searched.
                found = [p for p in found if present(p)]
        if not last:
            found = [p for p in found if os.path.isdir(p or ".")]
    return found


def of_project(root):
    """Name folders from the project of the caller, or else from ``root``."""
    return connections.project(connections.bound_project() or root)


def matches(pattern, root=None):
    if isinstance(pattern, str):
        return s3.objects(pattern)
    with of_project(root):
        return local_matches(pattern, root)


def local_matches(pattern, root):
    # The project directory is taken as it is, brackets and wildcards included.
    if root is not None and pattern.is_relative_to(root):
        start, parts = str(root), pattern.relative_to(root).parts
    else:
        start = pattern.anchor
        parts = pattern.parts[1 if start else 0 :]
    endings = None
    if parts and (listed := formats.ENDINGS.search(parts[-1])):
        endings = {f".{e.lower()}" for e in listed[1].split(",")}
        parts = (*parts[:-1], parts[-1][: listed.start()] + ".*")
    literal = not any(glob.has_magic(part) for part in parts)
    found = []
    for path in sorted({Path(p) for p in walk(start, parts)}):
        # Word keeps a "~$" file beside a document which is open.
        if endings and (
            path.suffix.lower() not in endings or path.name.startswith("~$")
        ):
            continue
        if not (status := present(path)):
            continue
        try:
            own_files.refuse(path, connections.bound_project() or root)
        except ValueError:
            if literal:
                raise
            continue
        if stat.S_ISREG(status.st_mode):
            found.append(path)
        elif literal:
            # A pipe is read once and a read of it can wait for ever.
            if not stat.S_ISDIR(status.st_mode):
                raise ValueError(
                    f"{in_project(path)} is not a regular file. Write its contents to a file and use that"
                )
            found.append(path)
    return found


def canonical(path):
    """Use the filesystem's spelling, including APFS case and normalization."""
    if sys.platform != "darwin":
        return path.resolve()
    fd = os.open(path, os.O_RDONLY)
    try:
        name = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
        return Path(os.fsdecode(name.split(b"\0", 1)[0]))
    finally:
        os.close(fd)


def anchored(root, path):
    """Retain parents after symlinks, even when recording an absolute match."""
    return str(path.relative_to(root) if path.is_relative_to(root) else path)


def shown(root, path):
    """A file as a message names it: from the project where it lies inside."""
    return anchored(root, path) if isinstance(path, Path) else str(path)


def request_path(root, path):
    """Resolve only literal directories. A glob and a reader need the original spelling."""
    pattern = pattern_for(root, path)
    if isinstance(pattern, str):
        return pattern
    parts = Path(anchored(root, pattern)).parts
    cut = next(
        (i for i, part in enumerate(parts) if glob.has_magic(part)), len(parts) - 1
    )
    folder = root.joinpath(*parts[:cut])
    try:
        folder = canonical(folder.resolve(strict=True))
        suffix = "/".join(parts[cut:])
        # Python glob matches directory entries by spelling even on APFS.
        # Only a literal filename follows Darwin's _PC_CASE_SENSITIVE.
        if (
            not glob.has_magic(suffix)
            and sys.platform == "darwin"
            and not os.pathconf(folder, 11)
        ):
            suffix = unicodedata.normalize("NFD", suffix.lower())
        return [anchored(canonical(root), folder), suffix]
    except (OSError, RuntimeError, ValueError):
        # An empty incremental glob can have no existing directory yet.
        return None


def representatives(paths):
    # Preserve the last matched spelling in sorted glob order, as in 7deb50b.
    # Only the tracking key is resolved. Reader and document IDs use the match.
    by_identity = {canonical(p): p for p in sorted(paths)}
    return dict(sorted((p, identity) for identity, p in by_identity.items()))


def listed(step):
    """The column names which the header of a CSV must have, or None."""
    header = step.get("header")
    return header if isinstance(header, list) else None


def lacks_names(path, step):
    """Whether a CSV file has no header with these names. A file which cannot be
    read says so where it is read."""
    from . import head

    names = listed(step)
    if not names or formats.extensions(path)[0] not in (".csv", ".tsv"):
        return False
    try:
        data, delimiter = head.top(path, step)
        return formats.seek_header(data, names, delimiter)[0] is None
    except (ValueError, OSError):
        return False


def with_names(paths, step):
    """The files which tell the columns of a step without running it.

    With only_new, files loaded before the header changed are not read again,
    and the names need not be in them. A run still checks each file it reads."""
    if not step.get("only_new") or not listed(step):
        return paths
    return [p for p in paths if not lacks_names(p, step)] or paths


def unlisted(step, table):
    """The columns of a CSV which its header setting does not name."""
    names = listed(step)
    return [c for c in table.column_names if c not in names] if names else []


def noted(step, table):
    """What a run and a preview say about them."""
    new = unlisted(step, table)
    return [dict(kind="newColumns", columns=new)] if new else []


def new_above(steps, key, found):
    """The columns of the files above a table step which no header setting names.

    ``found`` holds them for each step, since a run lets go of the rows of a file
    once the next step has them."""
    return {c for k in ancestors(steps, key) for c in found.get(k, ())}


def earlier(schema, names):
    """What earlier files had, by the names which the header setting has now."""
    if names is None:
        return schema
    known = {f.name: f for f in schema}
    more = [f for f in schema if f.name not in names]
    return pa.schema(
        [known.get(name, pa.field(name, pa.string())) for name in names]
        + (more if known.keys() >= set(names) else [])
    )


def same_columns(batches, names, types):
    """Give every file the columns of all: these names first, then the others.

    Return the files and a function which does the same for one read again.
    """
    every = dict.fromkeys([*names, *(c for b in batches for c in b.column_names)])

    def fill(batch, types=types, text=()):
        for name in every:
            if name not in batch.column_names:
                kind = types.get(name)
                dtype = (
                    pa.decimal128(38, 0)
                    if kind == "decimal"
                    else formats.CSV_TYPES[kind]
                    if kind
                    else pa.string()
                    if name in text
                    else pa.null()
                )
                batch = batch.append_column(name, pa.nulls(len(batch), dtype))
        return batch.select(list(every))

    return [fill(batch) for batch in batches], fill


def read(step, root, reader, limit=None, record=None, *, schema_only=False):
    with of_project(root):
        return watched_read(step, root, reader, limit, record, schema_only)


def watched_read(step, root, reader, limit, record, schema_only):
    pattern = pattern_for(root, step["path"])
    paths = step.get("_paths")
    if paths is None:
        paths = matches(pattern, root)
    if isinstance(pattern, str) and "_watches" in step:
        # S3 GET is conditional on the inventory ETag. Keep the identity
        # used by that GET rather than listing a second generation.
        step["_objects"] = step["_inventory"].hashes if "_inventory" in step else paths
    if isinstance(pattern, str) or (not paths and "_inventory" not in step):
        return _read(step, root, reader, limit, record, schema_only, pattern, paths)
    inventory = step.get("_inventory")
    try:
        watched = inventory.stamps.copy() if inventory else {p: stamp(p) for p in paths}
    except FileNotFoundError as exc:
        raise formats.changed(exc.filename) from exc
    watch = ReadWatch(
        pattern, root, watched, {}, inventory.identities if inventory else None
    )
    watch.settling = bool(step.get("only_new"))
    if inventory:
        watch.check()
    track = inventory is not None or "_digests" in step
    token = formats.capture.set(watch.hashes if track else None)
    try:
        # The watch above goes on over the files which are left out here.
        used = with_names(paths, step) if schema_only else paths
        result = _read(step, root, reader, limit, record, schema_only, pattern, used)
    finally:
        formats.capture.reset(token)
        # Very recent writes on a VM bind mount can initially return a
        # consistent but stale length. Allow one short interval per batch.
        if (
            sys.platform == "linux"
            and Path("/.dockerenv").exists()
            and any(time.time_ns() - s[3] < 2_000_000_000 for s in watched.values())
        ):
            time.sleep(0.1)
        watch.check()
    if inventory:
        for p, h in watch.hashes.items():
            if h != inventory.hashes[p]:
                raise formats.changed(p)
        watch.hashes.update(inventory.hashes)
    if "_digests" in step:
        step["_digests"].update(
            {str(p): watch.hashes[p] for p in paths if p in watch.hashes}
        )
    if "_watches" in step:
        step["_watches"].append(watch)
    return result


@dataclass
class ReadWatch:
    pattern: Path
    root: Path
    stamps: dict
    hashes: dict
    identities: dict | None = None
    settling: bool = False  # Files still being written are not part of it.

    def found(self):
        paths = matches(self.pattern, self.root)
        left = _unsettled.get()
        if self.settling and left is not None:
            paths = [p for p in _resting(paths) if p not in left]
        return paths

    def check(self):
        if self.identities is not None:
            if representatives(self.found()) != self.identities:
                raise formats.changed(self.pattern)
        elif glob.has_magic(str(self.pattern)) and set(self.found()) != set(
            self.stamps
        ):
            raise formats.changed(self.pattern)
        for path, expected in self.stamps.items():
            try:
                if stamp(path) != expected:
                    raise formats.changed(path)
            except OSError as exc:
                raise formats.changed(path) from exc


def _read(step, root, reader, limit, record, schema_only, pattern, paths):
    # A caller which wants to know what was left out puts a list on the step.
    lost = step.get("_skipped")
    if record is not None and (glob.has_magic(step["path"]) or step.get("only_new")):
        record["files"] = [str(p) for p in paths]
    bindings = step.get("_schemas", [])
    previous = [
        pa.ipc.read_schema(pa.BufferReader(base64.b64decode(x[pattern_key])))
        for x, pattern_key in bindings
        if pattern_key in x
    ]
    names_of = listed(step)
    if not paths and previous:
        return earlier(previous[0], names_of).empty_table()
    if not paths:
        raise RestoreError(f"No files match {shown(root, pattern)}")
    from . import chosen

    # documents.read finds the choice of each file here.
    chosen.CHOICES.set(step.get("parts"))
    if step.get("parts"):
        chosen.known(step["parts"], matches(pattern, root), root)
    settings = formats.options(step)
    if "_digests" in step and isinstance(pattern, str):
        settings["fingerprints"] = step["_digests"]
    delimited = all(formats.extensions(p)[0] in (".csv", ".tsv") for p in paths)
    sample = limit
    if delimited:
        # A late part may change how the first part must be read.
        if len(paths) > 1:
            limit = None
        for kind in HINTS:
            if step.get(kind):
                settings[kind[1:]] = step[kind]
    batches, taken = [], []
    # With new_columns: add, files may differ by the columns some have gained.
    gaining = step.get("_adds_columns")
    for path in paths:
        memory.check()
        try:
            if isinstance(path, Path) and path.suffix.lower() in formats.DOCUMENTS:
                from . import documents

                if step.get("unreadable") == "skip":
                    batch, reason = documents.read_or_reason(path, root)
                    if reason:
                        if lost is not None:
                            name = documents.document_name(path, root)
                            lost.append(dict(name=name, reason=reason))
                        continue
                else:
                    batch = documents.read(path, root, formats.payload(path))
            else:
                batch = (
                    reader(path, limit, **settings)
                    if limit is not None
                    else reader(path, **settings)
                )
            if not batch.num_columns:
                raise ValueError(
                    "Input has no columns. Include at least one named field"
                )
            names = (
                previous[0].names
                if previous
                else batches[0].column_names
                if batches
                else batch.column_names
            )
            # The order of keys in JSON says nothing.
            if (
                formats.extensions(path)[0] in (".json", ".jsonl")
                and batch.column_names != names
                and sorted(batch.column_names) == sorted(names)
            ):
                batch = batch.select(names)
            if names_of:
                pass  # Matched by name below. The reader has refused a missing one.
            elif not gaining and any(
                prev.names != batch.column_names for prev in previous
            ):
                raise ValueError(
                    f"Columns differ from previously loaded files: {batch.column_names}"
                )
            elif (
                not gaining
                and batches
                and batches[0].column_names != batch.column_names
            ):
                raise ValueError(
                    f"Columns differ from {shown(root, paths[0])}: expected {batches[0].column_names}, found {batch.column_names}"
                )
            memory.check()
            batches.append(batch)
            taken.append(path)
            if limit is not None:
                limit -= len(batch)
                if not limit:
                    break
        except memory.LimitExceeded:
            raise
        except Exception as e:
            # The message names the file as the job would, not the folders above.
            said = str(e).replace(str(path), shown(root, path))
            raise ValueError(f"{shown(root, path)}: {said}") from e
    if gaining and not names_of:
        batches, reader = new_columns.align(
            batches, previous, [shown(root, p) for p in taken], reader
        )
    if delimited and names_of:
        batches, fill = same_columns(batches, names_of, settings.get("types", {}))
        for name in settings.get("types", {}):
            if name not in batches[0].column_names and not any(
                name in schema.names for schema in previous
            ):
                raise ValueError(f"Unknown CSV column in types: {name}")
        read_again = reader

        def reader(path, **options):
            return fill(
                read_again(path, **options),
                options.get("types", {}),
                options.get("text_columns", ()),
            )

    if delimited:
        if len(batches) > 1:
            parts.missing_words(batches)
            numbers = exponents(batches, paths, reader, settings)
            if numbers:
                settings["number_columns"] = numbers
            # Decide all token overrides together. A whole-file reread after
            # scale alignment would undo the casts on unrelated fields.
            text = set(settings.get("text_columns", ()))
            decimals = []
            for name in batches[0].column_names:
                if any(
                    pa.types.is_string(t[name].type) and formats.identifier(t[name])
                    for t in batches
                ):
                    text.add(name)
                elif any(pa.types.is_decimal(t[name].type) for t in batches) and all(
                    # Text which is no code must not be read as a number.
                    not pa.types.is_string(t[name].type)
                    or t[name].null_count == len(t)
                    for t in batches
                ):
                    decimals.append(name)
            for i, batch in enumerate(batches):
                if any(
                    not pa.types.is_string(batch[k].type)
                    for k in text
                    if k in batch.column_names
                ) or any(not pa.types.is_decimal(batch[k].type) for k in decimals):
                    memory.check()
                    options = dict(
                        settings,
                        text_columns=text,
                        types={
                            **settings.get("types", {}),
                            **dict.fromkeys(decimals, "decimal"),
                        },
                    )
                    batches[i] = reader(paths[i], **options)
            for name in decimals:
                scale = max(t[name].type.scale for t in batches)
                for i, batch in enumerate(batches):
                    try:
                        column = combine.cast(batch[name], pa.decimal128(38, scale))
                    except pa.ArrowInvalid:
                        raise ValueError(
                            f"Column {name} exceeds decimal range. Use types: text or reduce the precision to 38 digits"
                        ) from None
                    batches[i] = batch.set_column(
                        batch.schema.get_field_index(name), name, column
                    )
            # A part which was read again has its words as text once more.
            parts.missing_words(batches)
    if not batches and lost:
        from . import documents

        return documents.no_documents()
    batches = parts.combine(batches, [shown(root, p) for p in paths])
    schema = batches[0].schema
    if delimited:
        if not schema_only and not any(len(batch) for batch in batches):
            unknown = [f.name for f in schema if pa.types.is_null(f.type)]
            # Nothing new to add to what earlier files have typed.
            if unknown and previous:
                schema = earlier(previous[0], names_of)
                batches = [schema.empty_table()]
            elif unknown:
                raise ValueError(
                    f"{shown(root, pattern)}: CSV header only. Add rows or set types: for {', '.join(unknown)}"
                )
    if bindings:
        step["_inventory"].check()
        for schemas, key in bindings:
            schemas[key] = base64.b64encode(
                schema.remove_metadata().serialize()
            ).decode()
    result = pa.concat_tables(batches) if len(batches) > 1 else batches[0]
    return result.slice(0, sample) if sample is not None else result


def digest(data):
    return hashlib.sha256(data).hexdigest()


# A load belongs to a job and a run ID together. Jobs of one chain share the ID,
# and a user may give two jobs the same one.
JOB = "icebrewer.job"


def noop_key(run_id, job=None):
    """The table property which records a run that changed no data."""
    key = "icebrewer.noop." + digest(run_id.encode())
    return f"{key}.{job}" if job else key


def same_run(properties, run_id, job):
    """Whether these snapshot properties record this run of this job.

    A record of 0.1.0 names no job, so there the run ID counts alone.
    """
    return properties.get("run-id") == run_id and (
        job is None or properties.get(JOB) in (None, job)
    )


def noop(table, run_id, job):
    """The record of a run of this job which changed no data, or None."""
    value = table.properties.get(noop_key(run_id, job))
    if value is not None:
        return json.loads(value)
    value = table.properties.get(noop_key(run_id))
    if value is not None:
        record = json.loads(value)
        if job is None or record.get(JOB) in (None, job):
            return record
    # Table care may have removed the snapshot which recorded it.
    return {} if care_keep.expired_run(table.properties, run_id, job) else None


def run_snapshot(table, run_id, job):
    """The newest published snapshot of this run of this job, or None."""
    for entry in reversed(table.history()):
        snap = table.snapshot_by_id(entry.snapshot_id)
        if snap and snap.summary and same_run(snap.summary, run_id, job):
            return snap
    return None


# The two kinds of scheduled runs: the schedule of this computer, and Airflow.
SCHEDULED = ("sched-", "af-")


def scheduled_run(run_id):
    return str(run_id).startswith(SCHEDULED)


# What table care keeps of the scheduled appends whose snapshots it removes, one
# property for each job, and the oldest snapshot which was left by it.
DELIVERED = "icebrewer.delivered."
DELIVERED_TO = "icebrewer.delivered-to"


def _history(table):
    """The snapshots from the current one back, and whether older ones are gone."""
    found = []
    snapshot = table.current_snapshot()
    while snapshot:
        found.append(snapshot)
        parent = snapshot.parent_snapshot_id
        older = None if parent is None else table.snapshot_by_id(parent)
        # A later snapshot than the first with nothing before it: older ones
        # were removed, and the parent ID may have been cleared with them.
        if older is None and (
            parent is not None or (snapshot.sequence_number or 1) > 1
        ):
            return found, True
        snapshot = older
    return found, False


def _since_replaced(snapshots):
    """Those after the whole table was last replaced, and whether it was."""
    for i, snapshot in enumerate(snapshots):
        summary = snapshot.summary
        if not summary:
            continue
        mode = summary.get("load-mode")
        # Another tool empties the table before it writes it anew.
        if mode in ("overwrite", "collect_overwrite") or (
            mode is None and summary.get("total-records") == "0"
        ):
            return snapshots[:i], True
    return snapshots, False


def _appended(snapshot):
    """(job, run date or None, run ID) of an append of a scheduled run, or None."""
    summary = snapshot.summary
    if (
        summary
        and summary.get("load-mode") in ("append", "collect_append")
        and scheduled_run(summary.get("run-id"))
    ):
        day = summary.get("icebrewer.run-date")
        return summary.get(JOB), day, summary.get("run-id")


def _delivered_key(job):
    return DELIVERED + digest(str(job).encode())


def delivered_updates(table, expired):
    """The properties to set when ``expired`` snapshots are removed, so that
    what a scheduled run delivered is still known afterwards."""
    snapshots, trimmed = _history(table)
    since, replaced = _since_replaced(snapshots)
    properties = table.properties
    notes = {
        k: {} if replaced else json.loads(v)
        for k, v in properties.items()
        if k.startswith(DELIVERED) and k != DELIVERED_TO
    }
    for snapshot in since:
        if snapshot.snapshot_id in expired and (found := _appended(snapshot)):
            job, day, run_id = found
            note = notes.setdefault(_delivered_key(job), {})
            note[day or "?" + run_id] = [run_id, snapshot.timestamp_ms]
    changed = {
        k: text
        for k, v in notes.items()
        if (text := json.dumps(v, separators=(",", ":"))) != properties.get(k)
    }
    # The notes are whole only if nothing but this took history away.
    known = not trimmed or (
        properties.get(DELIVERED_TO) == str(snapshots[-1].sequence_number)
    )
    if known:
        kept = None
        for snapshot in snapshots:
            if snapshot.snapshot_id in expired:
                break
            kept = snapshot
        if kept and kept is not snapshots[-1]:
            changed[DELIVERED_TO] = str(kept.sequence_number)
    return (SetPropertiesUpdate(updates=changed),) if changed else ()


@dataclass(frozen=True)
class DateGuard:
    """Keeps a scheduled run from appending a date to a table a second time.

    A date was delivered when an append of it by a scheduled run is in the
    history of the table which exists now. Later corrections and deletions were
    made on purpose; only replacing the whole table takes the delivery back.
    """

    # The name of the job, as its commands take it.
    name: str
    # The run date which the journal has for a run ID of this job, "" for a run
    # without one, None for a run which it does not know.
    day_of: Callable
    # Whether the journal says that another scheduled run stored the date in it.
    stored: Callable
    # Says on stderr what was held back, where the output does not (--json).
    say: Callable | None = None

    def holds(self, table, job, day, run_id):
        """"held", "no", or "unknown" when nothing tells."""
        snapshots, trimmed = _history(table)
        since, replaced = _since_replaced(snapshots)
        found = [
            (stored, other, snapshot.timestamp_ms)
            for snapshot in since
            if (said := _appended(snapshot))
            for owner, stored, other in [said]
            if owner == job
        ]
        if not replaced:
            note = json.loads(table.properties.get(_delivered_key(job), "{}"))
            found += [
                (None if stored.startswith("?") else stored, other, ms)
                for stored, (other, ms) in note.items()
            ]
        # A run date is never more than a day after the commit, counted in UTC.
        earliest = date.fromisoformat(day) - timedelta(days=1)
        unsure = False
        for stored, other, ms in found:
            if other == run_id:
                continue
            stored = stored or self.day_of(other)
            if stored == day:
                return "held"
            if stored is None:
                unsure |= datetime.fromtimestamp(ms / 1000, timezone.utc).date() >= earliest
        if trimmed and not replaced:
            noted = table.properties.get(DELIVERED_TO)
            if noted != str(snapshots[-1].sequence_number):
                unsure |= self.stored(table.name(), day, run_id)
        return "unknown" if unsure else "no"


def manifest_key(table):
    return f"{PROPERTY}.{table.metadata.current_snapshot_id}"


def manifest(table):
    snapshot = table.current_snapshot() if table else None
    ref = table.properties.get(manifest_key(table)) if table else None
    while snapshot or ref:
        summary = snapshot.summary if snapshot and snapshot.summary else {}
        # An external append may omit our pointer. A metadata-only receipt
        # on its parent supersedes the original snapshot summary.
        if snapshot:
            ref = table.properties.get(
                f"{PROPERTY}.{snapshot.snapshot_id}"
            ) or summary.get(PROPERTY)
        if ref:
            expected, location = ref.split(" ", 1)
            with table.io.new_input(location).open() as stream:
                data = stream.read()
            if digest(data) != expected:
                raise ValueError(f"File manifest checksum mismatch: {location}")
            return json.loads(data)
        if (
            summary.get("load-mode") == "overwrite"
            or snapshot.parent_snapshot_id is None
        ):
            break
        snapshot = table.snapshot_by_id(snapshot.parent_snapshot_id)
        if not snapshot:
            raise ValueError("Missing snapshot history for file tracking")
    return {"hashes": {}, "schemas": {}}


def stamp(path):
    try:
        s = path.stat()
    except OSError:
        present(path)  # Name a folder which cannot be read.
        raise
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


@dataclass
class Inventory:
    hashes: dict
    stamps: dict
    identities: dict

    @classmethod
    def scan(cls, paths):
        if paths and isinstance(paths[0], s3.Object):
            # GET uses If-Match against the inventory, so a local quiet
            # interval and filesystem checks aren't needed for objects.
            return cls({p: p.identity for p in paths}, {}, {p: str(p) for p in paths})
        # A symlink and its target are one resolved file.
        paths = representatives(paths)
        stamps = {p: stamp(p) for p in paths}
        hashes = {}
        for p in paths:
            with p.open("rb") as stream:
                hashes[p] = hashlib.file_digest(stream, "sha256").hexdigest()
                if stream.tell() != stamps[p][2]:
                    raise formats.changed(p)
        # One quiet interval per inventory, never one sleep per file.
        if stamps:
            time.sleep(0.1)
        result = cls(hashes, stamps, paths)
        result.check()
        return result

    def check(self):
        for path, before in self.stamps.items():
            try:
                if stamp(path) != before or canonical(path) != self.identities[path]:
                    raise formats.changed(path)
            except OSError as exc:
                raise formats.changed(path) from exc


@dataclass
class Selection:
    table: object
    loaded: dict
    inventories: list

    def save(self, table):
        for inventory in self.inventories:
            inventory.check()
        data = json.dumps(self.loaded, sort_keys=True, separators=(",", ":")).encode()
        location = f"{table.location()}/metadata/icebrewer-{uuid4().hex}.json"
        with table.io.new_output(location).create() as stream:
            stream.write(data)
        return f"{digest(data)} {location}"


def ancestors(steps, key):
    found = set()
    todo = [key]
    while todo:
        current = todo.pop()
        if current not in found:
            found.add(current)
            todo.extend(steps[current].get("inputs", []))
    return found


def validate(steps):
    tracked_raw = {
        key for key, s in steps.items() if s.get("only_new") and s.get("save_raw")
    }
    for key, step in steps.items():
        if step["type"] == "file" and ".icebrewer" in re.split(r"[\\/]", step["path"]):
            raise ValueError(
                f"{key}: a file source cannot point into .icebrewer, whose files "
                "change and go by themselves"
            )
        if step.get("unreadable") == "skip":
            # A file left out would count as loaded, or vanish from the raw table.
            for other in ("only_new", "save_raw"):
                if step.get(other):
                    raise ValueError(
                        f"{key}: unreadable: skip does not work with {other}. "
                        f"Remove {other} or unreadable"
                    )
        if step["type"] != "load":
            continue
        if step.get("mode") == "replace_date" and any(
            steps[k].get("only_new") and not steps[k].get("save_raw")
            for k in ancestors(steps, key)
        ):
            # Later files of a day would replace the rows of its earlier files.
            raise ValueError(f"{key}: only_new cannot feed a replace_date target")
        if (
            tracked_raw
            and step.get("mode") == "append"
            and tracked_raw.intersection(ancestors(steps, key))
        ):
            raise ValueError(
                f"{key}: {step['table']} would append the whole saved table on every run with save_raw and only_new. Choose overwrite or upsert."
            )
        if step.get("remove_missing"):
            above = [steps[k] for k in ancestors(steps, key)]
            # Rows which this run does not read would look gone.
            if any(s.get("only_new") for s in above):
                raise ValueError(
                    f"{key}: remove_missing of {step['table']} does not work with "
                    "only_new, because a run then does not see which files are gone. "
                    "Remove only_new or remove_missing"
                )
            if any(run_date.depends(s) for s in above):
                raise ValueError(
                    f"{key}: remove_missing of {step['table']} does not work with "
                    "a run date, because a run for one day does not read the other rows. "
                    "Remove the run date or remove_missing"
                )
        if step.get("mode") == "overwrite":
            if any(
                steps[k].get("only_new") and not steps[k].get("save_raw")
                for k in ancestors(steps, key)
            ):
                raise ValueError(f"{key}: only_new cannot feed an overwrite target")


# A file which changed this lately may still be being written.
SETTLE = 60
_unsettled = ContextVar("unsettled", default=None)


@contextmanager
def settled(wanted):
    """Leave files which changed in the last minute to the next run, where
    nobody watches this one. Gives the set of those left."""
    left = set() if wanted else None
    token = _unsettled.set(left)
    try:
        yield left
    except Exception as exc:
        if left:
            exc.transient = True  # They will be read once they rest.
        raise
    finally:
        _unsettled.reset(token)


def _resting(paths):
    left = _unsettled.get()
    if left is None:
        return paths
    found, cutoff = [], time.time() - SETTLE
    for path in paths:
        if isinstance(path, Path):
            try:
                if path.stat().st_mtime > cutoff:
                    left.add(path)
                    continue
            except FileNotFoundError:
                continue
        found.append(path)
    return found


def select(cat, name, run_id, steps, root, tracked, inventories, job=None):
    # Pin the exact metadata used for selection. The later write must use
    # this same table object so a racing append fails the main assertion.
    table = cat.load_table(name) if cat and cat.table_exists(name) else None
    state = manifest(table)
    loaded = state["hashes"]
    # A manifest keeps the spelling a file had when it was loaded. macOS takes
    # Data and data for one name unless the volume tells them apart, so a
    # change of case alone must not read as a new file and load its rows again.
    # Only the filesystem may say that two spellings are the same file.
    by_folded = {}
    if sys.platform == "darwin":
        for name in loaded:
            if name.startswith("/"):
                by_folded.setdefault(
                    unicodedata.normalize("NFD", name).casefold(), []
                ).append(name)
    pending = {}
    repeated = (
        table
        and run_id
        and (
            noop(table, run_id, job) is not None
            or run_snapshot(table, run_id, job) is not None
        )
    )
    chosen_hashes = {}
    for source in sorted(tracked):
        pattern = pattern_for(root, steps[source]["path"])
        parts = steps[source].get("parts")
        if source not in inventories:
            try:
                inventories[source] = Inventory.scan(_resting(matches(pattern, root)))
            except OSError as exc:
                if exc.filename:
                    exc.filename = shown(root, Path(exc.filename))
                raise
        paths = []
        for p, sha in inventories[source].hashes.items():
            identity = str(inventories[source].identities[p])
            if parts and isinstance(p, Path):
                from . import chosen

                choice = chosen.of(
                    parts,
                    str(p.relative_to(root)) if p.is_relative_to(root) else str(p),
                )
                if choice:
                    sha = digest((sha + json.dumps(choice, sort_keys=True)).encode())
                    chosen_hashes[source, p] = sha
            if by_folded and identity not in loaded and isinstance(p, Path):
                for alias in by_folded.get(
                    unicodedata.normalize("NFD", identity).casefold(), ()
                ):
                    try:
                        if str(canonical(Path(alias))) == identity:
                            identity = alias
                            break
                    except FileNotFoundError:
                        continue
            if identity in loaded:
                if sha != loaded[identity]:
                    raise ValueError(f"Previously loaded file changed: {shown(root, p)}")
            elif not repeated:
                paths.append(p)
        pending[source] = tuple(paths)

    for source, paths in pending.items():
        inventory = inventories[source]
        loaded.update(
            {
                str(inventory.identities[p]): chosen_hashes.get(
                    (source, p), inventory.hashes[p]
                )
                for p in paths
            }
        )
    return Selection(table, state, [inventories[k] for k in tracked]), pending, repeated


def mentions(expression, name):
    return re.search(rf"(?i)(?<!\w){re.escape(name)}(?!\w)", expression) is not None


def only_carried(steps, key, name, child):
    """The files to read ``name`` from as text, or None to leave it as it is.

    A type declared as text after some steps must not change what those steps,
    or their other readers, do with the column.
    """
    step = steps[key]
    if any(
        other != child and key in s.get("inputs", s.get("depends", ()))
        for other, s in steps.items()
    ):
        return None
    kind, inputs = step["type"], step.get("inputs", ())
    if kind == "file":
        return None if step.get("save_raw") else [(key, name)]
    if kind == "filter":
        if mentions(step["condition"], name):
            return None
    elif kind == "dedupe":
        used = step["key"] if isinstance(step["key"], list) else [step["key"]]
        if name in [*used, *step.get("keep", {}).values()]:
            return None
    elif kind == "join":
        pairs = combine.pairs(step["key"])
        if name in pairs or name in pairs.values():
            return None
    elif kind == "union":
        # A typed input beside a text one would no longer union.
        if not all(
            formats.extensions(steps[d].get("path", ""))[0] in (".csv", ".tsv")
            for d in inputs
        ):
            return None
    elif kind == "tidy":
        spec = step["columns"]
        if name in spec and "sql" in spec[name]:
            return []
        source = spec.get(name, {}).get("from", name)
        if spec.get(name, {}).get("type", "string") != "string" or any(
            mentions(c["sql"], source) for c in spec.values() if "sql" in c
        ):
            return None
        name = source
    elif kind == "sql" and len(inputs) == 1:
        from sqlglot import exp, parse_one
        from sqlglot.errors import SqlglotError

        try:
            query = parse_one(step["query"])
        except SqlglotError:
            return None
        if not isinstance(query, exp.Select) or query.args.get("distinct"):
            return None
        source, plain, star = None, 0, False
        for item in query.expressions:
            col = item.unalias()
            if col.is_star:
                star = True
            elif isinstance(col, exp.Column) and item.alias_or_name == name:
                source, plain = col.name, plain + 1
        if source is None:
            if not star:
                return []
            source = name
        if sum(c.name == source for c in query.find_all(exp.Column)) != plain:
            return None
        name = source
    else:
        return None
    found = []
    for d in inputs:
        more = only_carried(steps, d, name, key)
        if more is None:
            return None
        found.extend(more)
    return found


# What a table column says about reading a file: it is text, it holds fractions
# or it is anything but text.
HINTS = ("_text_columns", "_number_columns", "_typed_columns")
FRACTIONS = ("float", "double", "decimal")
TYPED = (*FRACTIONS, "int", "long", "date", "timestamp", "time", "boolean")


def exponents(batches, paths, reader, settings):
    """The fractions of one part say that the exponents of another are numbers.

    Parts which were read as codes for that reason are read again, and the
    columns which hold numbers are returned."""
    numbers = set(settings.get("number_columns", ()))
    for name in batches[0].column_names:
        types = [batch[name].type for batch in batches]
        if any(pa.types.is_floating(t) or pa.types.is_decimal(t) for t in types):
            numbers.add(name)
    for i, batch in enumerate(batches):
        if any(
            name in batch.column_names
            and pa.types.is_string(batch[name].type)
            and formats.identifier(batch[name])
            and not formats.identifier(batch[name], fractions=True)
            for name in numbers
        ):
            memory.check()
            batches[i] = reader(paths[i], **dict(settings, number_columns=numbers))
    return numbers


def reading_hints(steps, cat, *, tolerant=False):
    """The columns each file reads as text, decided from the whole job."""
    return {
        k: frozenset(s.get("_text_columns", ()))
        | {(kind, name) for kind in HINTS[1:] for name in s.get(kind, ())}
        for k, s in text_hints(steps, cat, tolerant=tolerant).items()
        if s["type"] == "file"
    }


def with_hints(steps, hints):
    """Read a part of a job as ``reading_hints`` says the whole job does."""
    result = dict(steps)
    for k, names in hints.items():
        if k not in result or not names:
            continue
        step = result[k] = dict(result[k])
        for name in names:
            kind, name = name if isinstance(name, tuple) else (HINTS[0], name)
            step.setdefault(kind, set()).add(name)
    return result


def text_hints(steps, cat, *, tolerant=False):
    """Preserve existing text fields across name-preserving operations.

    ``tolerant`` passes over what an unfinished job in the editor cannot say yet.
    """
    unfinished = (
        (KeyError, ValueError, TypeError, IndexError, AttributeError)
        if tolerant
        else ()
    )
    if not cat and not any(s.get("columns") for s in steps.values()):
        return steps
    steps = {k: dict(s) for k, s in steps.items()}
    wanted, declared = [], []
    for key, step in steps.items():
        # A step that makes a column text reads its source as text.
        if step["type"] == "tidy":
            for name, c in step["columns"].items():
                source = c.get("from", name)
                if (
                    c.get("type") == "string"
                    and "sql" not in c
                    and not any(
                        mentions(other["sql"], source)
                        for other in step["columns"].values()
                        if "sql" in other
                    )
                ):
                    declared.extend((d, source, key) for d in step.get("inputs", ()))
        target = step.get("save_raw") or (
            step.get("table") if step["type"] == "load" else None
        )
        if not target:
            continue
        load = step if step["type"] == "load" else {}
        spec = load.get("columns", {})
        # Read a column as text when its table column is or will be text, so
        # the source spelling survives. Table names map back to incoming ones.
        text = {name for name, c in spec.items() if c.get("type") == "string"}
        back = {name: c.get("from", name) for name, c in spec.items()}
        declared.extend((d, back[n], key) for n in text for d in step.get("inputs", ()))
        held = {}
        try:
            if cat and cat.table_exists(target):
                held = {
                    f.name: str(f.field_type)
                    for f in cat.load_table(target).schema().fields
                }
        except unfinished:
            pass
        for kind, found in (
            ("_text_columns", {n for n, t in held.items() if t == "string"}),
            (
                "_number_columns",
                {n for n, t in held.items() if t.startswith(FRACTIONS)},
            ),
            ("_typed_columns", {n for n, t in held.items() if t.startswith(TYPED)}),
        ):
            wanted.append((key, {back.get(n, n) for n in found - text}, kind))
    for key, name, child in declared:
        try:
            found = only_carried(steps, key, name, child)
        except unfinished:
            continue
        for source, column in found or ():
            steps[source].setdefault("_text_columns", set()).add(column)
    seen = set()
    for root_step in wanted:
        todo = [root_step]
        while todo:
            k, names, kind = todo.pop()
            token = (k, frozenset(names), kind)
            if not names or token in seen:
                continue
            seen.add(token)
            try:
                current = steps[k]
                if current["type"] == "file":
                    current.setdefault(kind, set()).update(names)
                elif current["type"] == "sql" and len(current["inputs"]) == 1:
                    # Fast path for a direct projection.
                    if re.match(r"(?is)^\s*select\s+\*\s+from\s+", current["query"]):
                        todo.append((current["inputs"][0], names, kind))
                        continue
                    from sqlglot import exp, parse_one
                    from sqlglot.errors import SqlglotError

                    try:
                        query = parse_one(current["query"])
                    except SqlglotError:
                        continue
                    if isinstance(query, exp.Select):
                        projected = set()
                        for item in query.expressions:
                            col = item.unalias()
                            if col.is_star:
                                projected.update(names)
                            elif (
                                isinstance(col, exp.Column)
                                and item.alias_or_name in names
                            ):
                                projected.add(col.name)
                        todo.append((current["inputs"][0], projected, kind))
                elif current["type"] == "tidy":
                    spec = current["columns"]
                    back = {
                        name: c.get("from", name)
                        for name, c in spec.items()
                        if "sql" not in c
                    }
                    # Columns this step makes text were handled above.
                    new = {
                        name
                        for name, c in spec.items()
                        if "sql" in c or c.get("type") == "string"
                    }
                    todo.extend(
                        (d, {back.get(n, n) for n in names - new}, kind)
                        for d in current["inputs"]
                    )
                elif current["type"] == "join":
                    left, right = current["inputs"]
                    mapping = combine.pairs(current["key"])
                    other = {mapping.get(n, n) for n in names}
                    todo.extend([(left, names, kind), (right, other, kind)])
                elif current["type"] in (
                    "load",
                    "check",
                    "filter",
                    "dedupe",
                    "union",
                ):
                    todo.extend((d, names, kind) for d in current["inputs"])
            except unfinished:
                continue
    return steps


def prepare(
    steps,
    keys,
    cat,
    root,
    results,
    run_id=None,
    report=None,
    *,
    skipped=None,
    hints=None,
    job=None,
):
    """Specialize only paths whose pending file sets differ between targets.

    Keep original SQL relation names even if a shared node needs another copy.
    """
    # ``hints`` come from the whole job when ``steps`` are only a part of it.
    steps = text_hints(steps, cat) if hints is None else with_hints(steps, hints)
    sources = {
        k for k, s in steps.items() if s.get("only_new") and not s.get("save_raw")
    }
    if not sources:
        return steps
    inventories = {}
    output = {}
    variants = {}
    covered = set()
    for key in keys:
        load = steps[key]
        if load["type"] != "load":
            continue
        path = ancestors(steps, key)
        covered.update(path)
        tracked = path & sources
        if not tracked:
            output.update({k: steps[k] for k in keys if k in path})
            continue
        name = load["table"]
        try:
            selection, pending, repeated = select(
                cat, name, run_id, steps, root, tracked, inventories, job
            )
            table = selection.table
            labels = {k: [str(p) for p in paths] for k, paths in pending.items()}
            if not any(pending.values()):
                if skipped is not None:
                    skipped.update({k: inventories[k] for k in tracked})
                count = table.scan().count() if table else 0
                info = dict(
                    files=labels,
                    rows=count,
                    preview=[],
                    incoming=0,
                    after=count,
                    current=count,
                    table=name,
                    mode=load["mode"],
                    step=key,
                    status="already_loaded" if repeated else "no_new_files",
                )
                if load["mode"] == "upsert":
                    info["account"] = dict(
                        inserted=0, updated=0, unchanged=0, deleted=0
                    )
                    info.update(info["account"])
                if table and table_step.differs(load.get("table_options"), table):
                    info.setdefault("account", {})["warnings"] = [
                        dict(kind="tableOptionsIgnored")
                    ]
                results[key] = info
                if report is not None:
                    info["partial"] = report["partial"]
                    report["targets"][name] = info
                continue
        except Exception as exc:
            if report is not None and "causes" in report:
                report["causes"].append(exc)
            results[key] = dict(
                error=str(exc),
                failure_code=failure_code(exc),
                table=name,
                mode=load["mode"],
            )
            if report is None:
                raise ValueError(f"{key}: {exc}") from exc
            report["targets"][name] = dict(
                table=name,
                mode=load["mode"],
                step=key,
                error=str(exc),
                failure_code=failure_code(exc),
            )
            report["ok"] = False
            report["errors"].append(f"{name}: {exc}")
            continue
        bound = {}
        for k in keys:
            if k not in path:
                continue
            step = steps[k]
            deps = step.get("inputs", [])
            inputs = tuple(bound[d] for d in deps)
            signature = (k, pending.get(k), inputs)
            if k in tracked:
                binding = (
                    selection.loaded["schemas"],
                    str(key_for(root.absolute(), step["path"])),
                )
            if signature in variants:
                bound[k] = variants[signature]
                if k in tracked:
                    output[bound[k]]["_schemas"].append(binding)
                continue
            alias = k
            while alias in output and (k in tracked or tuple(deps) != inputs):
                alias += "_batch"
                while alias in steps:
                    alias += "_"
            bound[k] = variants[signature] = alias
            node = dict(step)
            if k in tracked:
                node.update(
                    _paths=pending[k],
                    _inventory=inventories[k],
                    _schemas=[binding],
                    _source_key=k,
                )
            if tuple(deps) != inputs:
                node["inputs"] = list(inputs)
                if step["type"] not in ("check", "load"):
                    node["_original"] = deps
            if k == key:
                node.update(_selection=selection, _files=labels)
            output[alias] = node
    for k in keys:
        if k not in covered:
            for dep in ancestors(steps, k):
                output.setdefault(dep, steps[dep])
    return output


CONTENT = "icebrewer.file-sha256"


def content_digest(path):
    if isinstance(path, Path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    return digest(path.read_bytes())


def append_sources(steps, key):
    if steps[key].get("mode") != "append":
        return []
    return [k for k in adding(steps, key) if steps[k]["type"] == "file"]


def adding(steps, key):
    """The steps whose rows can reach a load. A file or table which is only
    looked up cannot add its rows again: the other side of a left or right join,
    and the tables a check refers to."""
    found, todo = set(), [key]
    while todo:
        current = todo.pop()
        if current in found:
            continue
        found.add(current)
        step = steps[current]
        inputs = step.get("inputs", [])
        if step["type"] == "check" or step["type"] == "join" and step.get("how") == "left":
            inputs = inputs[:1]
        elif step["type"] == "join" and step.get("how") == "right":
            inputs = inputs[1:]
        todo.extend(inputs)
    return found


def repeated(table, hashes):
    # Walk only the current branch. A rollback or replacement can discard rows.
    current = table.current_snapshot()
    while current and current.summary:
        if current.summary.get("load-mode") in ("overwrite", "create"):
            break
        if hashes.intersection((current.summary.get(CONTENT) or "").split(",")):
            return True
        carried = table.properties.get(care_keep.CONTENT + str(current.snapshot_id))
        if carried and hashes.intersection(carried.split(",")):
            return True
        current = (
            table.snapshot_by_id(current.parent_snapshot_id)
            if current.parent_snapshot_id
            else None
        )
    return False


def append_risk(steps, base, cat):
    receipt = []
    warnings = []
    named = {}
    cache = {}
    inventories = {}
    for key, step in steps.items():
        sources = append_sources(steps, key)
        if not sources or not cat or not cat.table_exists(step["table"]):
            continue
        tracked = {k for k in sources if steps[k].get("only_new")}
        pending = {}
        if tracked:
            _, pending, _ = select(
                cat, step["table"], None, steps, base, tracked, inventories
            )
            if not any(pending.values()):
                continue
        hashes = set()
        for k in sources:
            if k in pending:
                for p in pending[k]:
                    value = (
                        inventories[k].hashes[p]
                        if isinstance(p, Path)
                        else content_digest(p)
                    )
                    receipt.append((key, k, str(p), value))
                    hashes.add(value)
                continue
            if k not in cache:
                cache[k] = {
                    str(path): content_digest(path)
                    for path in matches(pattern_for(base, steps[k]["path"]), base)
                }
            receipt.extend((key, k, path, v) for path, v in cache[k].items())
            hashes.update(cache[k].values())
        if not hashes:
            continue
        table = cat.load_table(step["table"])
        if repeated(table, hashes):
            warnings.append(step["table"])
            named[step["table"]] = sorted(
                {
                    Path(path).name
                    for target, _, path, value in receipt
                    if target == key and value in hashes and repeated(table, {value})
                }
            )
    # Return one opaque comparison token, never paths or individual hashes.
    return {
        "repeated_appends": warnings,
        "repeated_files": named,
        "input_revision": digest(
            json.dumps([sorted(receipt), sorted(warnings)]).encode()
        ),
    }
