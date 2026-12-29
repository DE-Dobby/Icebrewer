"""Publish one source before transforms, retaining the exact input snapshot."""

import hashlib
import json

import pyarrow as pa

from . import (
    care_keep,
    database,
    files,
    memory,
    run_date,
    snapshots,
    source_schema,
    storage,
    table_step,
)
from .i18n import strings

DAY = "icebrewer.run-date"
COLUMNS = "icebrewer.raw-columns"


def binding(key, step, root):
    """Match saved inputs without resolving a file or opening a connection."""
    settings = {
        k: v
        for k, v in step.items()
        if k not in ("overwrite_raw", "read", "name", "inputs")
        and not k.startswith("_")
    }
    if step["type"] == "file":
        settings["path"] = str(files.key_for(root.absolute(), step["path"]))
    return hashlib.sha256(
        json.dumps([key, settings], sort_keys=True).encode()
    ).hexdigest()


def owner_settings(step, root):
    """Write normalized ownership and recognize pre-normalization marks."""
    clean = {k: v for k, v in step.items() if k not in ("overwrite_raw", "read")}
    if files.listed(clean):
        # Another header is no other source: the raw table goes on.
        names = clean.pop("header")
        yield from owner_settings(clean, root)
        yield from owner_settings(dict(clean, header=True), root)
        yield dict(clean, header=names)
        return
    if step["type"] != "database":
        dated = run_date.PATH.search(step["path"])
        place = None if dated else files.request_path(root, step["path"])
        if isinstance(place, list):
            folder, suffix = place
            yield dict(clean, path=str(files.canonical(root) / folder / suffix))
        yield clean
        return
    normalized = {
        k: v for k, v in clean.items() if k not in ("query", "table", "row_limit")
    }
    yield dict(normalized, request=database.request_key(step))


def owners(key, step, root):
    for settings in owner_settings(step, root):
        yield (
            binding(key, settings, root) + ":" + source_schema.identity(settings, root)
        )


def as_collected(step, snapshot, table):
    """The raw copy without what only earlier files had.

    A run without only_new writes the raw table anew, but the table keeps every
    column which it had. The snapshot names those which its files have.
    """
    if not files.listed(step) or step.get("only_new"):
        return table
    if not (names := (snapshot.summary or {}).get(COLUMNS)):
        return table
    names = json.loads(names)
    return table.select([c for c in table.column_names if c in names])


def has_header(step, table, refusal):
    """Refuse a raw copy which was read with another header and lacks its names."""
    if not {*(files.listed(step) or ())} <= {*table.column_names}:
        raise ValueError(refusal)
    return table


def collect(
    key,
    step,
    cat,
    root,
    run_id,
    record,
    reader,
    sample=None,
    *,
    journal=None,
    job=None,
):
    name = step["save_raw"]
    memory.step(name)
    append = step.get("only_new", False)
    marks = owners(key, step, root)
    owner = next(marks)
    conflict = f"{name} belongs to another source. Choose a different save_raw table for this source."
    load = dict(
        table=name, mode="append" if append else "overwrite", _owner=owner, _job=job
    )
    if files.listed(step):
        load["_grows"] = True
    table = cat.load_table(name) if cat and cat.table_exists(name) else None
    current = table.current_snapshot() if table else None
    marker = (
        (current.summary or {}).get("icebrewer.raw")
        if current
        else table.properties.get("icebrewer.raw")
        if table
        else None
    )
    if (
        table
        and marker != owner
        and marker not in marks
        and (append or not step.get("overwrite_raw"))
    ):
        raise ValueError(conflict)
    load["_base"] = table
    if step.get("_adds_columns"):
        load["new_columns"] = "add"

    def saved(pin, status, incoming):
        record.update(raw=name, raw_status=status, raw_rows=incoming, snapshot=pin)
        with storage.reading(name, table):
            value = memory.scan(snapshots.scan(table, pin, limit=sample))
        value = as_collected(step, table.snapshot_by_id(pin), value)
        return has_header(step, value, conflict)

    if run_id and current and (snap := files.run_snapshot(table, run_id, job)):
        if snap.summary.get("icebrewer.raw") not in owners(key, step, root):
            raise ValueError(conflict)
        return saved(snap.snapshot_id, "rawUsed", 0)
    if (
        run_id
        and table
        and care_keep.expired_run(table.properties, run_id, job)
    ):
        # The rows this run saved are no more a snapshot of their own.
        raise ValueError(strings("en")["careRawGone"].format(table=name))
    if append:
        inventories = {}
        selection, pending, _ = files.select(
            cat, name, run_id, {key: step}, root, {key}, inventories, job
        )
        if (selection.table.metadata_location if selection.table else None) != (
            table.metadata_location if table else None
        ):
            raise ValueError(f"{name}: raw table changed during file selection")
        load["_selection"] = selection
        paths = pending[key]
        if not paths and current:
            return saved(current.snapshot_id, "rawUsed" if run_id else "rawPreview", 0)
        step = dict(
            step,
            _paths=paths,
            _inventory=inventories[key],
            _schemas=[
                (
                    selection.loaded["schemas"],
                    str(files.key_for(root.absolute(), step["path"])),
                )
            ],
        )
    if step["type"] == "file":
        incoming = files.read(step, root, reader, sample)
        if journal:
            journal.collected(key, step)
    else:
        incoming = database.read(step, sample)
        if journal:
            journal.pin(key, lost="unrecorded")
    count = len(incoming)
    found = files.noted(step, incoming)
    if current:
        found += table_step.missing_columns(step, incoming, table)
    if found:
        record["notes"] = found
    before = table.scan().count() if append and current else 0
    if current and not append and not run_id and not count and sample is None:
        record.setdefault("notes", []).extend(table_step.emptied(load, table))

    def check(full, planning):
        for watch in step.get("_watches", ()):
            watch.check()
        if not planning and len(full) != before + count:
            raise ValueError(
                f"{name}: expected {before + count} staged rows, got {len(full)}"
            )

    if not run_id:
        record.update(raw=name, raw_status="rawPreview", raw_rows=count)
        if cat:
            storage.load(cat, load, incoming, None, {}, check)
        if before:
            with storage.reading(name, table):
                previous = memory.scan(table.scan(limit=sample))
            added = load.get("_shaped", incoming)
            if "new_columns" in load:
                # By name, with the columns either of them lacks left empty.
                return pa.concat_tables(
                    [previous, added], promote_options="permissive"
                ).slice(0, sample)
            if not files.listed(step):
                added = added.cast(previous.schema)
            else:
                for i, field in enumerate(added.schema):
                    if field.name in previous.column_names:
                        same = previous.schema.field(field.name)
                        column = added.column(i).cast(same.type)
                        added = added.set_column(i, same, column)
            return pa.concat_tables(
                [previous, added], promote_options="default"
            ).slice(0, sample)
        return incoming

    report = {}
    if run_date.depends(step) and not append:
        # Which day the saved table holds, for --transform-only.
        load["_day"] = run_date.current().date.isoformat()
    if files.listed(step) and not append:
        load["_columns"] = json.dumps(incoming.column_names)
    load["_hashes"] = set(step.get("_digests", {}).values())

    def landed():
        record.update(
            raw=name,
            raw_status="rawSaved",
            raw_rows=count,
            snapshot=report["snapshot"],
        )

    storage.load(
        cat, load, incoming, run_id, {}, check, report=report, landed=landed
    )
    kept = ("emptied", "newColumns", "addedColumns", "widenedColumns", "emptyColumns")
    if gone := [w for w in report.get("notes", ()) if w["kind"] in kept]:
        record.setdefault("notes", []).extend(gone)
    del incoming
    table = cat.load_table(name)
    return saved(report["snapshot"], "rawSaved", count)


def saved_copy(cat, step, record, key, root):
    name = step["save_raw"]
    memory.step(name)
    table = cat.load_table(name) if cat.table_exists(name) else None
    current = table.current_snapshot() if table else None
    if not current:
        raise ValueError(f"Missing raw table {name}. Run the full job first.")
    marker = (current.summary or {}).get("icebrewer.raw", "")
    conflict = f"{name} belongs to another source. Run the full job first."
    if not any(
        marker.partition(":")[0] == binding(key, v, root)
        for v in owner_settings(step, root)
    ):
        raise ValueError(conflict)
    if run_date.depends(step) and not step.get("only_new"):
        saved = (current.summary or {}).get(DAY)
        wanted = run_date.current().date.isoformat()
        if saved != wanted:
            raise ValueError(
                f"{name} holds run date {saved}, not {wanted}. Run the full job."
            )
    record.update(
        raw=name, raw_status="rawUsed", snapshot=current.snapshot_id, raw_rows=0
    )
    with storage.reading(name, table):
        value = memory.scan(snapshots.scan(table, current.snapshot_id))
    return has_header(step, as_collected(step, current, value), conflict)
