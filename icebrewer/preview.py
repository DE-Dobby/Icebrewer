"""Read-only evaluation. No transaction, writer, or run record is created."""

import math
import time

import pyarrow as pa
import pyarrow.compute as pc
from pyiceberg.catalog import Catalog
from pyiceberg.io.pyarrow import schema_to_pyarrow

from . import (
    chosen,
    connections,
    database,
    engine,
    files,
    formats,
    integrity,
    memory,
    raw,
    replace_day,
    run_date,
    snapshots,
    storage,
    table_step,
    unread,
    upsert,
    versions,
)
from .compare import compare, pending_vectors
from .pipeline import require
from .state import failure_code, state_path


def readonly(root):
    if connections.catalog(root) != "local":
        return storage.catalog(root)
    db = state_path(root.resolve(), "catalog.db")
    if not db.exists():
        return None
    # A new catalog file can be visible before its tables exist.
    with storage.catalog_lock(db.parent):
        return storage.LocalCatalog(
            "local",
            store=db,
            uri=storage.URL.create(
                "sqlite",
                database=db.as_uri(),
                query={"mode": "ro", "uri": "true", "timeout": "30"},
            ),
            init_catalog_tables="false",
        )


def target(cat, s, new, rule, info, refs, key, tolerance, rows=None):
    if "_selection" in s:
        table = s["_selection"].table
    else:
        table = (
            cat.load_table(s["table"]) if cat and cat.table_exists(s["table"]) else None
        )
        if cat and not table:
            storage.refuse_view(cat, s["table"])
    original = new
    failed = []
    new = table_step.shape(s, new, table.schema() if table else None, failed=failed)
    new = storage.fit_decimals(formats.microseconds(new))
    new = storage.signed(new, table.schema() if table else None)
    if not failed:
        storage.concrete_types(new, s, not table)
    if s["mode"] in ("overwrite", "replace_date"):
        unread.check_replaced(s, table, new)
    old = None
    if table:
        with storage.reading(s["table"], table):
            old = memory.scan(table.scan())
    kept = None
    if s["mode"] == "replace_date":
        replace_day.check_column(s, new, table)
        now = None
        if old is not None:
            found = replace_day.mask(old[s["date_column"]])
            now = old.filter(found)
            kept = old.filter(pc.invert(found))
        info["day"] = dict(
            column=s["date_column"],
            date=replace_day.day().date.isoformat(),
            now=len(now) if now is not None else 0,
            after=len(new),
        )
        # Before the comparison, so that the reply counts even a refused day.
        replace_day.check_rows(s, new)
        info["comparison"] = compare(
            now, new, s["mode"], key, tolerance, rows=rows
        )
    elif not (s["mode"] == "create" and table and table.current_snapshot()):
        info["comparison"] = compare(
            old,
            new,
            s["mode"],
            key,
            tolerance,
            s.get("replace_by"),
            bool(s.get("remove_missing")),
            unread.protected(s, old, new)
            if s["mode"] == "upsert" and old is not None
            else (),
            rows,
        )
    if s["mode"] == "upsert":
        if failed:
            raise failed[0]
        require(
            not (info["partial"] and s.get("remove_missing")),
            "remove_missing cannot be checked on a sample. Run verify without --sample",
        )
        del old
        plan = upsert.plan(table, s, new)
        metadata = (
            table.metadata
            if table
            else table_step.planned_metadata(s.get("table_options", {}), new.schema)
        )
        if found := table_step.notes(s, plan.write, metadata, table):
            info["notes"] = found
        if pending_vectors(new):
            for change in plan.changes:
                if change["after"] and change["after"]["vector"] is None:
                    for row in change.values():
                        if row:
                            row.pop("vector", None)
        full = plan.full
        if plan.documents:
            info["documents"] = plan.documents
        elif s.get("_unreadable"):
            info["unreadable"] = s["_unreadable"]
        info.update(
            plan.counts,
            current=len(full) - plan.counts["inserted"] + plan.counts["deleted"],
            incoming=len(new),
            after=len(full),
            changes=plan.changes,
            schema={f.name: str(f.type) for f in full.schema},
            new_table=table is None,
            preview=new.slice(0, 10).to_pylist(),
        )
        if rule:
            info["checks"] = table_step.evaluate(s, rule, full, new, original, refs)
            for c in info["checks"]:
                c["partial"] = info["partial"]
            integrity.enforce(info["checks"])
        return full
    n = len(old) if old is not None else 0
    if s.get("_unreadable"):
        info["unreadable"] = s["_unreadable"]
    info.update(
        current=n,
        incoming=len(new),
        after=len(new) + (n if s["mode"] == "append" else 0),
        replaced=n if s["mode"] == "overwrite" else 0,
    )
    if s["mode"] == "replace_date":
        replaced = info["day"]["now"]
        info.update(after=n - replaced + len(new), replaced=replaced)
    schema = table.schema() if table else Catalog._convert_schema_if_needed(new.schema)
    dest = schema_to_pyarrow(schema, include_field_ids=False)
    info["schema"] = {f.name: str(f.type) for f in dest}
    info["new_table"] = table is None
    metadata = (
        table.metadata
        if table
        else table_step.planned_metadata(s.get("table_options", {}), new.schema)
    )
    if found := table_step.notes(s, new, metadata, table):
        info["notes"] = found
    if table:
        info["differences"] = {
            key: {
                "incoming": str(new.schema.field(key).type)
                if key in new.column_names
                else None,
                "target": info["schema"].get(key),
            }
            for key in dict.fromkeys(new.column_names + dest.names)
            if key not in new.column_names
            or key not in dest.names
            or new.schema.field(key).type != dest.field(key).type
        }
        if failed:
            raise failed[0]
        # The columns are applied already. Only the table's own rules remain.
        checked = {k: v for k, v in s.items() if k not in ("columns", "skip")}
        storage.load(cat, checked, new, None, {}, lambda *_: None)
    columns = [
        new[f.name].cast(f.type, safe=not pa.types.is_timestamp(f.type))
        if f.name in new.column_names
        else pa.nulls(len(new), type=f.type)
        for f in dest
    ]
    converted = pa.Table.from_arrays(columns, schema=dest)
    info["preview"] = converted.slice(0, 10).to_pylist()
    if kept is not None:
        old = kept
    full = (
        pa.concat_tables([old.cast(dest), converted])
        if old is not None and s["mode"] in ("append", "replace_date")
        else converted
    )
    if rule:
        info["checks"] = table_step.evaluate(s, rule, full, converted, original, refs)
        for c in info["checks"]:
            c["partial"] = info["partial"]
            if c["rule"] == "unique" and not c["ok"]:
                info["duplicates"] = c.get("new_examples") or c.get(
                    "existing_examples", []
                )
        integrity.enforce(info["checks"])
    return full


def verify(doc, base, root, sample=None, *, date=None, **options):
    # A date already bound for this job stays when no other one is asked for.
    bound = (
        run_date.bound(doc.get("run_date"), date)
        if date is not None
        else run_date.ensure(doc.get("run_date"))
    )
    with connections.project(root), memory.monitor(root, job=True), bound as day:
        report = _verify(doc, base, root, sample, **options)
    if day:
        report["run_date"] = day.date.isoformat()
    return report


def _verify(
    doc,
    base,
    root,
    sample=None,
    *,
    key=None,
    tolerance=0,
    against=None,
    observations=None,
    keep=None,
    then=None,
    hints=None,
    heads=None,
    progress=None,
    loads=None,
    rows=None,
):
    """Preview the pipeline. ``then=(key, call)`` stops after that step's
    ancestors and adds ``call(table)`` to the report.

    ``heads`` reads only the first rows of the sources it names. ``progress``
    is told each step before it starts, and may still change its settings.
    ``loads`` names the only target tables to compare. ``rows`` is how many
    rows to show of each change, and what takes them for each table."""
    from .source_schema import observe

    require(
        math.isfinite(tolerance) and tolerance >= 0,
        "Expected a finite non-negative tolerance",
    )
    baseline = versions.definition(root, against) if against else None
    watched = {}
    require(sample is None or sample > 0, "--sample must be positive")
    cat = readonly(root)
    steps = doc["steps"]
    data = {}
    partial = sample is not None
    result = dict(
        ok=True, partial=partial, sample=sample, steps={}, targets={}, errors=[]
    )
    result["sources"] = {}
    if baseline:
        result["against"] = str(against)
        for source in steps.values():
            if source["type"] == "file":
                pattern = files.pattern_for(base, source["path"])
                watched[pattern] = versions.stamps(pattern, base)
    refs = integrity.References(cat, steps, result["sources"])
    refs.base, refs.later = base, True
    steps = files.prepare(
        steps,
        engine.order(steps),
        cat,
        base,
        result["steps"],
        report=result,
        hints=hints,
    )
    keys = engine.order(steps) if steps else []
    if then:
        wanted = files.ancestors(steps, then[0]) if then[0] in steps else set()
        keys = [k for k in keys if k in wanted]
    if loads is not None:
        keys = [k for k in keys if steps[k]["type"] != "load" or k in loads]
    if rows:
        refs.shown = rows[0]
    for k in keys:
        s = steps[k]
        deps = s.get("inputs", [])
        record = result["steps"][k] = {"partial": partial}
        if s["type"] == "check":
            record["check_step"] = True
        if s["type"] == "load":
            result["targets"][s["table"]] = record
            record.update(mode=s["mode"], step=k, table=s["table"])
            if "_files" in s:
                record["files"] = s["_files"]
        stats, changes = {}, {}
        started = time.monotonic()
        try:
            memory.step(s.get("table") or s.get("title") or k)
            for dep in deps:
                source = (
                    steps[dep]["inputs"][0] if steps[dep]["type"] == "check" else dep
                )
                require(dep in data, f"Input {source} failed")
            if progress:
                progress(k, keys, s, data, result["steps"])
            kind = "raw" if s.get("save_raw") else s["type"]
            match "head" if k in (heads or ()) else kind:
                case "head":
                    value = heads[k](s, record)
                case "raw":
                    value = raw.collect(
                        k, s, cat, base, None, record, engine.read_file, sample
                    )
                case "split":
                    from .documents import split

                    value = split(
                        data[deps[0]],
                        dict(s, _parts=chosen.of_step(steps, k)),
                        base,
                    )
                    stats["pieces"] = len(value)
                case "embed":
                    from .vectors import embed

                    value = embed(data[deps[0]], steps, k, cat, stats, True)
                case "database":
                    value = database.read(s, sample)
                case "file":
                    s["_skipped"] = found = []
                    value = files.read(
                        s,
                        base,
                        engine.read_file,
                        sample,
                        record,
                    )
                    # The step is compared with that of a past run as it was written.
                    del s["_skipped"]
                    if found:
                        record["unreadable"] = found
                case "iceberg":
                    require(
                        cat and cat.table_exists(s["table"]),
                        f"Missing table {s['table']}",
                    )
                    table = cat.load_table(s["table"])
                    snap = (
                        int(s["snapshot"])
                        if "snapshot" in s
                        else table.metadata.current_snapshot_id
                    )
                    if snap is not None:
                        require(table.snapshot_by_id(snap), f"Unknown snapshot: {snap}")
                    result["sources"][k] = snap
                    with storage.reading(s["table"], table):
                        value = memory.scan(
                            snapshots.scan(table, snap, limit=sample)
                        )
                case "check":
                    value = data[deps[0]]
                case "load":
                    if s["mode"] == "append" and any(
                        steps[a].get("save_raw") for a in files.ancestors(steps, k)
                    ):
                        stats.setdefault("warnings", []).append(dict(kind="rawAppend"))
                    parent = steps[deps[0]]
                    rule = parent if parent["type"] == "check" else None
                    identity = s.get("key") or key
                    mapping = table_step.renames(s)
                    if not identity and (unique := (rule or {}).get("unique")):
                        columns = unique if isinstance(unique, list) else [unique]
                        # The check itself reports a rule which names no column.
                        if all(isinstance(c, str) for c in columns) and not set(
                            columns
                        ) & set(s.get("skip", [])):
                            identity = [mapping.get(c, c) for c in columns]
                    if baseline:
                        try:
                            # Before and after are compared as the step
                            # delivers them, under the incoming names.
                            back = {v: k for k, v in mapping.items()}
                            keys = key or identity
                            if keys:
                                keys = [keys] if isinstance(keys, str) else keys
                                keys = [back.get(c, c) for c in keys]
                            before = versions.replay(
                                baseline,
                                doc["steps"],
                                steps,
                                k,
                                data,
                                base,
                                cat,
                                sample,
                            )
                            record["edit"] = compare(
                                before,
                                data[deps[0]],
                                "edit",
                                keys,
                                tolerance,
                            )
                            del before
                        except memory.LimitExceeded:
                            raise
                        except Exception as exc:
                            result["ok"] = False
                            result["errors"].append(f"{s['table']}: {exc}")
                    s = dict(
                        s,
                        _left_out=engine.left_out(steps, k),
                        _unreadable=unread.above(steps, k, result["steps"]),
                    )
                    value = target(
                        cat,
                        s,
                        data[deps[0]],
                        rule,
                        record,
                        refs,
                        identity,
                        tolerance,
                        rows and (rows[0], changes),
                    )
                    memory.check()
                    record["rows"] = record["after"]
                    integrity.account(s, {d: data[d] for d in deps}, value, stats)
                    if s["mode"] == "upsert":
                        stats.update(
                            {
                                field: record[field]
                                for field in (
                                    "inserted",
                                    "updated",
                                    "unchanged",
                                    "deleted",
                                )
                            }
                        )
                    if found := record.pop("notes", None):
                        stats.setdefault("warnings", []).extend(found)
                    record["account"] = stats
                    record["lineage"] = integrity.lineage(steps, result["steps"], k)
                    continue
                case _:
                    value = engine.transform(s, {d: data[d] for d in deps}, stats)
            require(
                len(set(value.column_names)) == value.num_columns,
                "Duplicate column names, use distinct aliases",
            )
            observe(observations, k, s, base, value.schema)
            if then and k == then[0]:
                record["seconds"] = time.monotonic() - started
            data[k] = value = memory.without_column_ids(value)
            integrity.account(s, {d: data[d] for d in deps}, value, stats)
            if notes := record.pop("notes", None):
                stats.setdefault("warnings", []).extend(notes)
            record["account"] = stats
            memory.check()
            record.update(rows=len(value), preview=value.slice(0, 10).to_pylist())
        except Exception as exc:
            result["ok"] = False
            record["failure_code"] = failure_code(exc)
            if (bad := getattr(exc, "bad", None)) is not None:
                record["bad"] = bad
            if missing := getattr(exc, "missing", None):
                record["missing"] = missing
            record["error"] = f"{doc['locations'].get(k, k)}: {exc}"
            result["errors"].append(record["error"])
            if isinstance(exc, memory.LimitExceeded):
                break
        finally:
            if rows and s["type"] == "load":
                rows[1](k, record, changes, refs.failed)
                refs.failed = []
    if keep is not None:
        keep.update(data)
    if then and result["ok"] and then[0] in data:
        try:
            result["then"] = then[1](data[then[0]])
        except Exception as exc:
            result["ok"] = False
            result["errors"].append(str(exc))
    for pattern, initial in watched.items():
        try:
            if versions.stamps(pattern, base) == initial:
                continue
        except OSError:
            pass
        result["ok"] = False
        result["errors"].append(f"File changed while reading: {pattern}")
    return result


def run(root, target, sample, **options):
    doc, base = versions.definition(root, target)
    return verify(doc, base, root, sample, **options)
