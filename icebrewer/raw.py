"""Publish one source before transforms, retaining the exact input snapshot."""

import hashlib
import json

import pyarrow as pa

from . import database, files, memory, run_date, source_schema, storage

DAY = "icebrewer.run-date"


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
    # Legacy hashes cannot be reversed. Try the original settings and both
    # equivalent spellings for the optional limit and trailing semicolon.
    variants = [clean]
    if "query" in clean:
        query = clean["query"].strip().removesuffix(";")
        variants.extend(dict(clean, query=q) for q in (query, query + ";"))
    for variant in variants:
        yield variant
        if variant.get("row_limit", database.DEFAULT_LIMIT) == database.DEFAULT_LIMIT:
            yield dict(variant, row_limit=database.DEFAULT_LIMIT)
            yield {k: v for k, v in variant.items() if k != "row_limit"}


def owners(key, step, root):
    for settings in owner_settings(step, root):
        yield (
            binding(key, settings, root) + ":" + source_schema.identity(settings, root)
        )


def collect(key, step, cat, root, run_id, record, reader, sample=None, *, journal=None):
    name = step["save_raw"]
    memory.step(name)
    append = step.get("only_new", False)
    marks = owners(key, step, root)
    owner = next(marks)
    conflict = f"{name} belongs to another source. Choose a different save_raw table for this source."
    load = dict(table=name, mode="append" if append else "overwrite", _owner=owner)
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

    def saved(pin, status, incoming):
        record.update(raw=name, raw_status=status, raw_rows=incoming, snapshot=pin)
        return memory.scan(table.scan(snapshot_id=pin, limit=sample))

    if run_id and current:
        for snap in reversed(storage.published(table)):
            if snap and snap.summary and snap.summary.get("run-id") == run_id:
                if snap.summary.get("icebrewer.raw") not in owners(key, step, root):
                    raise ValueError(conflict)
                return saved(snap.snapshot_id, "rawUsed", 0)
    if append:
        inventories = {}
        selection, pending, _ = files.select(
            cat, name, run_id, {key: step}, root, {key}, inventories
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
    before = table.scan().count() if append and current else 0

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
            previous = memory.scan(table.scan(limit=sample))
            return pa.concat_tables([previous, incoming.cast(previous.schema)]).slice(
                0, sample
            )
        return incoming

    report = {}
    if run_date.depends(step) and not append:
        # Which day the saved table holds, for --transform-only.
        load["_day"] = run_date.current().date.isoformat()
    load["_hashes"] = set(step.get("_digests", {}).values())
    storage.load(cat, load, incoming, run_id, {}, check, report=report)
    record.update(
        raw=name, raw_status="rawSaved", raw_rows=count, snapshot=report["snapshot"]
    )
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
    if not any(
        marker.partition(":")[0] == binding(key, v, root)
        for v in owner_settings(step, root)
    ):
        raise ValueError(f"{name} belongs to another source. Run the full job first.")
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
    return memory.scan(table.scan(snapshot_id=current.snapshot_id))
