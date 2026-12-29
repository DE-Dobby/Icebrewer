import re
import sqlite3
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager, nullcontext, suppress
from contextvars import copy_context
from datetime import datetime, timezone
from functools import partial
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from threading import Lock
from uuid import uuid4

import pyarrow as pa

from .arrow_values import readable
from . import (
    care_lock,
    chosen,
    database,
    files,
    formats,
    incremental,
    integrity,
    memory,
    new_columns,
    raw,
    resume,
    retry as retries,
    run_date,
    snapshots,
    storage,
    table_step,
    turns,
    unread,
    vector_store,
)
from .calculation import part, transform
from .formats import read_file
from .state import StoreError, failure_code

# Loaded with the engine, so that memory.monitor counts it from the start.
part()


def order(steps):
    if not isinstance(steps, dict) or not steps:
        raise ValueError("Expected a nonempty steps mapping")
    graph = {}
    targets = set()
    for key, s in steps.items():
        if not isinstance(key, str) or not re.fullmatch("[a-z_][a-z_0-9]*", key):
            raise ValueError(f"Invalid step id: {key}")
        if not isinstance(s, dict) or not isinstance(s.get("type"), str):
            raise ValueError(f"{key}: expected a step mapping with a type")
    for key, s in steps.items():
        deps = s.get("inputs", [])
        kind = s["type"]
        count = {"database": 0, "file": 0, "iceberg": 0, "join": 2}.get(kind, 1)
        if kind == "union":
            if not isinstance(deps, list) or len(deps) < 2:
                raise ValueError(f"{key}: Union requires at least two inputs")
        elif not isinstance(deps, list) or (
            len(deps) != count and not (kind in ("sql", "python") and deps)
        ):
            raise ValueError(f"{key}: expected {count} input(s)")
        for dep in deps:
            if not isinstance(dep, str) or dep not in steps:
                raise ValueError(f"{key}: missing input {dep}")
            parent = steps[dep]["type"]
            if parent == "load" or (parent == "check" and kind != "load"):
                raise ValueError(f"{key}: invalid input from {parent}")
        if "save_raw" in s:
            if kind not in ("database", "file"):
                raise ValueError(f"{key}: invalid raw source")
            name = storage.name(s["save_raw"])
            if name in targets:
                raise ValueError(f"{key}: duplicate raw or target table {name}")
            targets.add(name)
        if kind == "load":
            storage.name(s.get("table"))
            if s["table"] in targets:
                raise ValueError(f"{key}: duplicate target")
            targets.add(s["table"])
        graph[key] = deps
    try:
        ordered = list(TopologicalSorter(graph).static_order())
        files.validate(steps)
        incremental.check(steps)
        return ordered
    except CycleError as e:
        raise ValueError(f"Cycle: {' -> '.join(e.args[1])}") from e


class Several(ValueError):
    """The errors of more than one step. Each part names its own table."""


def joined(steps, errors):
    """One text for several errors, in the order of the file.

    Each error begins with a step key, or with a table where files were being
    chosen. A table step is named by its table, which the job wrote.
    """
    keys = list(steps)
    tables = {s["table"]: k for k, s in steps.items() if s["type"] == "load"}
    parts = []
    for error in errors:
        name, _, message = error.partition(": ")
        key = tables.get(name, name)
        step = steps.get(key, {})
        if step.get("type") == "load":
            name, parent = step["table"], step["inputs"][0]
            message = message.removeprefix(key + ": ")
            if steps.get(parent, {}).get("type") == "check":
                message = message.removeprefix(parent + ": ")
        else:
            message = message.removeprefix(key + ": ")
        order_of = keys.index(key) if key in keys else len(keys)
        parts.append((order_of, name, message))
    parts.sort(key=lambda part: part[0])
    if len({message for *_, message in parts}) == 1:
        return f"{', '.join(name for _, name, _ in parts)}: {parts[0][2]}"
    return "; ".join(f"{name}: {message}" for _, name, message in parts)


def quote(key):
    return '"' + key.replace('"', '""') + '"'


def left_out(steps, k):
    """The columns which steps before this one, or itself, leave out by choice."""
    return set().union(
        *(
            {*steps[a].get("skip", ()), *steps[a].get("_left_out", ())}
            for a in files.ancestors(steps, k)
        )
    )


def verify(s, data, validate, refs=None):
    # The search rule reads the table as it is loaded, so its step runs it.
    if "search" in s:
        s = {k: v for k, v in s.items() if k != "search"}
        if not set(s).intersection(integrity.RULES):
            return
    integrity.enforce(integrity.evaluate(s, data, data, refs, validate))


# The run and the preview calculate and check a step with these. Neither can
# publish: they take no run, journal or commit.


def calculate(
    k, s, steps, data, stats, root, cat, *, validate, project=None, home=None
):
    """The result of a step which is made from the results above it. ``validate``
    and ``project`` say what an Embed step may keep. ``home`` is the project
    folder, where the owner's switch for Python code is looked up."""
    deps = s["inputs"]
    match s["type"]:
        case "split":
            from .documents import split

            value = split(
                data[deps[0]], dict(s, _parts=chosen.of_step(steps, k)), root
            )
            stats["pieces"] = len(value)
            return value
        case "embed":
            from .vectors import embed

            return embed(data[deps[0]], steps, k, cat, stats, validate, project)
        case "python":
            from . import python_step

            day, notes = run_date.current(), []
            value, output = python_step.run(
                s,
                [(d, data[d]) for d in deps],
                base=root,
                project=home or root,
                run_date=day and day.date.isoformat(),
                notes=notes,
            )
            from . import python_consent

            if python_consent.trusted(home or root):
                notes.insert(0, python_consent.TRUSTED_NOTE)
            if notes:
                stats["python_notes"] = notes
            if output:
                stats["_output"] = output
            return value
        case _:
            return transform(s, {d: data[d] for d in deps}, stats)


def printed(stats, record):
    """What a Python step printed, for the screen. The history does not keep it."""
    if output := stats.pop("_output", None):
        record["output"] = output


def checked(value, stats, wrapped):
    """What the result of every step must pass. ``wrapped`` are the fields which
    were read as lists."""
    if wrapped:
        stats["wrapped_list"] = wrapped[0]
    if len(set(value.column_names)) != value.num_columns:
        raise ValueError("Duplicate column names, use distinct aliases")


def hold(k, s, value, data, unlisted):
    """Keep a result for the steps below, without what it brought from its
    source."""
    unlisted[k] = files.unlisted(s, value)
    data[k] = value = memory.without_column_ids(value)
    return value


def execute(doc, *args, **kwargs):
    if not isinstance(doc, dict) or "steps" not in doc:
        raise ValueError("Expected a pipeline with steps")
    with run_date.ensure(doc.get("run_date")) as day, _writing(doc, *args, **kwargs):
        run_date.require_rule(doc["steps"])
        result = _execute(doc, *args, **kwargs)
    if day:
        result["run_date"] = day.date.isoformat()
    return result


def _writing(doc, root=None, run_id=None, validate=False, results=None, **kwargs):
    """Hold the tables which a run writes or reads against table care, from
    before they are read."""
    if validate:
        return nullcontext()
    tables = [
        step[key]
        for step in doc["steps"].values()
        if isinstance(step, dict)
        for key, kinds in (("table", ("load", "iceberg")), ("save_raw", None))
        if isinstance(step.get(key), str) and (not kinds or step.get("type") in kinds)
    ]
    # A name which is none is refused by the run, with its own words.
    named = [t for t in tables if re.fullmatch(r"[a-zA-Z_]\w*\.[a-zA-Z_]\w*", t)]
    if not named:
        return nullcontext()
    return care_lock.writing(kwargs.get("catalog_root") or root or Path.cwd(), named)


def _execute(
    doc,
    root=None,
    run_id=None,
    validate=False,
    results=None,
    *,
    catalog_root=None,
    progress=None,
    published_rows=None,
    observations=None,
    transform_only=False,
    journal=None,
    retry=False,
    parallel=None,
    on_repeat=None,
    job=None,
    from_start=False,
):
    if from_start and not incremental.sources(doc["steps"]):
        raise ValueError("--from-start needs a source with incremental. Run without it")
    # A step which is none is refused below, with its own words.
    coded = [
        s
        for s in doc["steps"].values()
        if isinstance(s, dict) and s.get("type") == "python"
    ]
    if not validate and coded:
        from . import python_step

        # Before any source is read or table touched.
        python_step.allow_steps(coded, root, catalog_root or root or Path.cwd())
    if run_id is not None and (not isinstance(run_id, str) or not run_id.strip()):
        raise ValueError("Expected a nonempty run id")
    from .source_schema import observe

    steps = doc["steps"]
    keys = order(steps)
    if transform_only:
        for key, step in steps.items():
            if step["type"] in ("file", "database") and not step.get("save_raw"):
                raise ValueError(
                    f"{key}: --transform-only requires save_raw on every external source"
                )
    if root is None:
        root = Path.cwd()
    if validate:
        from .preview import readonly

        cat = readonly(catalog_root or root) or storage.LocalCatalog(
            "validation", uri="sqlite:///:memory:"
        )
    else:
        cat = storage.catalog(catalog_root or root)
    run_id = None if validate else run_id or uuid4().hex
    project = None if validate else catalog_root or root
    if project:
        vector_store.expire(project)
    made = {}  # By Embed step, the model and the hashes of its texts.
    published = set()
    data = {}
    unlisted = {}  # By file step, the columns which its header setting lacks.
    sources = {}
    refs = integrity.References(cat, steps, sources)
    refs.base = root
    # The rows which fail a check, to show beside those of the step.
    refs.shown = 10
    # A resumed run reads files as the whole job does, not as the rest of it would.
    hints = files.reading_hints(steps, cat)
    if journal and retry:
        steps = journal.remaining
        keys = order(steps) if steps else []
    steps = new_columns.mark(doc["steps"], steps)
    memory.call_steps(
        {
            s["inputs"][0]: s["table"] + ".check"
            for s in steps.values()
            if s["type"] == "load" and steps.get(s["inputs"][0], {}).get("type") == "check"
        }
    )
    if not validate:
        for k, s in steps.items():
            for ref in s.get("exists_in", {}).values():
                try:
                    memory.step(k)
                    refs.get(ref)
                except memory.LimitExceeded:
                    raise
                except (ValueError, KeyError):
                    pass  # Report missing references alongside other rule failures.
    check_errors, stopped = [], []
    pending = {}
    if results is None:
        results = {}

    selection = dict(partial=False, targets={}, errors=[], causes=[])
    skipped = {}
    original = steps
    steps = files.prepare(
        steps,
        keys,
        cat,
        root,
        results,
        run_id,
        selection,
        skipped=skipped,
        hints=hints,
        job=job,
    )
    # A no-op target can disappear from the execution graph altogether.
    # Other sources are pinned only after a successful read.
    if journal:
        for key, inventory in skipped.items():
            journal.file_read(
                key, resume.fingerprint(root, original[key], inventory.hashes)
            )
    # Before any source is read, since a table may refuse what is to come.
    steps = incremental.bind(cat, steps, from_start=from_start, lenient=validate)
    if not validate:
        steps = {k: dict(s) for k, s in steps.items()}
        for key, step in steps.items():
            if step["type"] == "file":
                step["_watches"] = []
                if journal:
                    step["_digests"] = {}
            for source in files.append_sources(steps, key):
                steps[source]["_digests"] = {}
    check_errors.extend(selection["errors"])
    for key, value in results.items():
        value.update(started=None, finished=None, duration=0)
        value.setdefault("rows", None)
        if journal and value.get("status") == "already_loaded":
            journal.already_loaded(cat, key, run_id)
        if value.get("status") in ("no_new_files", "already_loaded"):
            if value["status"] == "no_new_files":
                value.update(added=0, updated=0, deleted=0)
            value.update(outcome=value["status"], status="skipped")
        if value.get("error"):
            value.update(status="failed")
    keys = order(steps) if steps else []

    def shown(sample):
        # Python datetime cannot represent sub-microsecond values.
        for i, f in enumerate(sample.schema):
            if pa.types.is_timestamp(f.type) and f.type.unit == "ns":
                sample = sample.set_column(
                    i, f.name, sample.column(i).cast(pa.string())
                )
        return readable(sample).to_pylist()

    def record(k, value):
        results.setdefault(k, {}).update(
            rows=len(value),
            columns=value.num_columns,
            preview=shown(value.slice(0, 10)),
        )

    execution_order = keys
    for k in keys:
        results.setdefault(k, {}).update(
            status="waiting", rows=None, started=None, finished=None, duration=0
        )

    progress_lock = Lock()

    def update(k):
        if progress:
            with progress_lock:
                progress(k, steps, execution_order)

    def run_step(k):
        s = steps[k]
        deps = s.get("inputs", [])
        stats = {}
        out = results[k]
        if s["type"] == "load":
            out["table"] = s["table"]
        cause = next(
            (
                results[d].get("blocked_by", d)
                for d in deps
                if results[d].get("status") in ("failed", "blocked")
            ),
            None,
        )
        if cause:
            out.update(status="blocked", blocked_by=cause)
            update(k)
            return
        # Saving a job runs no code of the project: a Python step is read as
        # text, and it and what comes of it stay unchecked.
        if validate and (
            s["type"] == "python"
            or any(results[d].get("status") == "unchecked" for d in deps)
        ):
            if s["type"] == "python":
                from . import python_step

                try:
                    python_step.check(s, root, catalog_root or root)
                except ValueError as exc:
                    out.update(status="failed", error=str(exc))
                    raise ValueError(f"{k}: {exc}") from exc
            out.update(status="unchecked")
            update(k)
            return
        started = time.monotonic()
        out.update(status="running", started=datetime.now(timezone.utc).isoformat())
        update(k)
        entry = journal.replay.get(k, {}) if journal else {}
        fields = []
        noting = formats.wrapped.set(fields)
        if s["type"] == "file" and formats.ignores_unreadable(s):
            stats["unreadable_ignored"] = True
        try:
            memory.step(s.get("table") or s.get("title") or k)
            match "raw" if s.get("save_raw") else s["type"]:
                case "raw":
                    if "snapshot" in entry:
                        pin = entry["snapshot"]
                        table = cat.load_table(s["save_raw"])
                        if str(table.metadata.table_uuid) != entry[
                            "uuid"
                        ] or not table.snapshot_by_id(pin):
                            raise ValueError("source_changed")
                        with storage.reading(s["save_raw"], table):
                            value = memory.scan(
                                snapshots.scan(
                                    table, pin, schema_id=entry.get("schema")
                                )
                            )
                        value = raw.as_collected(s, table.snapshot_by_id(pin), value)
                        out.update(
                            raw=s["save_raw"],
                            raw_status="rawUsed",
                            snapshot=pin,
                            raw_rows=0,
                        )
                    elif transform_only:
                        value = raw.saved_copy(
                            cat, s, results.setdefault(k, {}), k, root
                        )
                    else:
                        value = raw.collect(
                            k,
                            s,
                            cat,
                            root,
                            run_id,
                            results.setdefault(k, {}),
                            read_file,
                            journal=journal,
                            job=job,
                        )
                    if "snapshot" in results[k]:
                        sources[k] = results[k]["snapshot"]
                        if "_digests" in s and not s["_digests"]:
                            snap = cat.load_table(s["save_raw"]).snapshot_by_id(
                                sources[k]
                            )
                            s["_digests"] = dict(
                                enumerate(
                                    filter(
                                        None,
                                        (snap.summary.get(files.CONTENT) or "").split(
                                            ","
                                        ),
                                    )
                                )
                            )
                        if journal and "snapshot" not in entry:
                            saved = cat.load_table(s["save_raw"])
                            journal.pin(
                                k,
                                snapshot=sources[k],
                                uuid=str(saved.metadata.table_uuid),
                                schema=snapshots.schema(saved, sources[k]).schema_id,
                            )
                case "embed":
                    from .vectors import MODELS

                    value = (
                        resume.verify(journal.root, entry)
                        if "checksum" in entry
                        else calculate(
                            k, s, steps, data, stats, root, cat,
                            validate=validate, project=project,
                        )
                    )
                    if project and len(value):
                        model = MODELS[value["vector_model"][0].as_py()]
                        made[k] = model, {
                            vector_store.digest(model, text)
                            for text in value[s["embed"]].to_pylist()
                        }
                    if journal and "checksum" not in entry and stats.get("embedded"):
                        journal.keep(k, value)
                case "database":
                    if plan := s.get("_incremental"):
                        plan.ready()
                    value = journal.database(k, s) if journal else database.read(s)
                    if plan := s.get("_incremental"):
                        plan.rows = len(value)
                case "file":
                    s["_skipped"] = found = []
                    value = files.read(s, root, read_file)
                    if new := files.noted(s, value):
                        results.setdefault(k, {})["notes"] = new
                    if found:
                        results.setdefault(k, {})["unreadable"] = found
                    if journal:
                        journal.collected(k, s)
                case "iceberg":
                    table = cat.load_table(storage.name(s["table"]))
                    if entry and str(table.metadata.table_uuid) != entry["uuid"]:
                        raise ValueError("source_changed")
                    if "snapshot" in entry:
                        snapshot = entry["snapshot"]
                        if not table.snapshot_by_id(snapshot):
                            raise ValueError("source_changed")
                    elif "snapshot" in s:
                        pin = s["snapshot"]
                        if (
                            type(pin) not in (str, int)
                            or not str(pin).isdecimal()
                            or not table.snapshot_by_id(int(pin))
                        ):
                            raise ValueError(f"Unknown snapshot: {pin}")
                        snapshot = int(pin)
                    else:
                        snapshot = table.metadata.current_snapshot_id
                    if "empty_schema" in entry:
                        if (
                            str(table.metadata.table_uuid) != entry["uuid"]
                            or entry["empty_schema"] not in table.schemas()
                        ):
                            raise ValueError("source_changed")
                        value = (
                            table.schemas()[entry["empty_schema"]]
                            .as_arrow()
                            .empty_table()
                        )
                    elif snapshot is None:
                        schema = table.schema()
                        if journal:
                            journal.pin(
                                k,
                                empty_schema=schema.schema_id,
                                uuid=str(table.metadata.table_uuid),
                            )
                        value = schema.as_arrow().empty_table()
                    else:
                        sources[k] = snapshot
                        columns = entry.get("schema")
                        with storage.reading(s["table"], table):
                            value = memory.scan(
                                snapshots.scan(table, snapshot, schema_id=columns)
                            )
                        if journal and not entry:
                            journal.pin(
                                k,
                                snapshot=snapshot,
                                uuid=str(table.metadata.table_uuid),
                                schema=snapshots.schema(table, snapshot).schema_id,
                            )
                case "check":
                    value = data[deps[0]]
                    verify(
                        s,
                        value,
                        any(
                            other["type"] == "load" and k in other["inputs"]
                            for other in steps.values()
                        )
                        or validate,
                        refs,
                    )
                case "load":
                    parent = deps[0]

                    def check(full, planning, parent=parent, load=s):
                        # A table may sum up vectors and keep none of them.
                        if (
                            not planning
                            and "vector" in full.column_names
                            and any(
                                steps[ancestor]["type"] == "embed"
                                for ancestor in files.ancestors(steps, parent)
                            )
                        ):
                            from .vectors import followed
                            from .vectors import validate as validate_vectors

                            if cat.table_exists(load["table"]):
                                target = cat.load_table(load["table"])
                                full = followed(full, target, target.schema().fields)
                            validate_vectors(full)
                        if steps[parent]["type"] == "check":
                            record(parent, table_step.incoming_view(load, full))
                            try:
                                checks = table_step.evaluate(
                                    load,
                                    steps[parent],
                                    full,
                                    load["_shaped"]
                                    if load.get("columns") or load.get("skip")
                                    else data[parent],
                                    data[parent],
                                    refs,
                                    planning,
                                )
                                results[parent]["checks"] = checks
                                results.setdefault(k, {})["checks"] = checks
                                # Of the first rule which was broken, as the page
                                # says that one.
                                for item in checks:
                                    found = next(
                                        (r for i, r in refs.failed if i is item), None
                                    )
                                    if found is not None:
                                        results[parent]["preview_failed"] = shown(found)
                                        break
                                integrity.enforce(checks)
                            except ValueError as e:
                                # Beside other steps: as it is, and nothing noted, so
                                # that the table is tried again alone.
                                if isinstance(e, memory.LimitExceeded) and memory.speculative():
                                    raise
                                results[parent].update(
                                    error=str(e), failure_code=failure_code(e)
                                )
                                raise ValueError(f"{parent}: {e}") from e

                    if not validate and s["mode"] == "append":
                        s["_hashes"] = {
                            h
                            for source in files.append_sources(steps, k)
                            for h in steps[source]["_digests"].values()
                        }
                        s["_on_repeat"] = on_repeat
                    s["_job"] = job
                    s["_unreadable"] = unread.above(steps, k, results)
                    s["_left_out"] = left_out(steps, k)
                    s["_new_columns"] = files.new_above(steps, k, unlisted)
                    if plan := s.get("_incremental"):
                        results.setdefault(k, {})["incremental"] = plan.report()
                    value = storage.load(
                        cat,
                        s,
                        data[parent],
                        run_id,
                        {
                            key: val
                            for key, val in sources.copy().items()
                            if key in files.ancestors(steps, k)
                            or key.startswith("exists_in:")
                        },
                        check,
                        defer=partial(pending.__setitem__, k),
                        report=results.setdefault(k, {}),
                    )
                    if journal and results[k].get("status") == "already_loaded":
                        journal.already_loaded(cat, k, run_id)
                case _:
                    value = calculate(
                        k, s, steps, data, stats, root, cat,
                        validate=validate, home=catalog_root or root,
                    )
            printed(stats, out)
            memory.check()
            checked(value, stats, fields)
            if not transform_only or not s.get("save_raw"):
                observe(observations, k, s, root, value.schema)
            value = hold(k, s, value, data, unlisted)
            record(k, value)
            if "_files" in s:
                results[k]["files"] = s["_files"]
            integrity.account(s, {d: data[d] for d in deps}, value, stats)
            if notes := results[k].pop("notes", None):
                stats.setdefault("warnings", []).extend(notes)
            if found := incremental.new_files_warnings(steps).get(k):
                stats.setdefault("warnings", []).extend(found)
            if s.get("mode") == "upsert":
                stats.update(
                    {
                        field: results[k][field]
                        for field in ("inserted", "updated", "unchanged", "deleted")
                    }
                )
            memory.check()
            results[k]["account"] = stats
            if s["type"] == "load" and "checks" in results[deps[0]]:
                results[k]["checks"] = results[deps[0]]["checks"]
            if s["type"] == "load":
                results[k]["lineage"] = integrity.lineage(steps, results, k)
                if k in pending:
                    # A run killed right after the commit keeps what is known.
                    update(k)
                    publish(k, pending.pop(k))
            if out["status"] != "running":
                out["outcome"] = out["status"]
            out["status"] = (
                "skipped" if out.get("outcome") == "already_loaded" else "done"
            )
        except Exception as exc:
            if (
                isinstance(exc, memory.LimitExceeded)
                and memory.speculative()
                and not out.get("publishing")
                and "committed" not in out
            ):
                # Drop private staging before a serial retry. Receipts guard raw writes.
                data.pop(k, None)
                pending.pop(k, None)
                memory.unstage(s.get("table"))
                out.clear()
                out.update(status="waiting", rows=None)
                return False
            if s["type"] == "load" and "committed" not in out and "account" in out:
                # Nothing was published, so nothing lost its rows.
                out["account"]["warnings"] = [
                    w
                    for w in out["account"].get("warnings", ())
                    if w["kind"]
                    not in ("emptied", "newColumns", "addedColumns", "widenedColumns", "emptyColumns")
                ]
            if s["type"] == "load" and "committed" not in out:
                out.pop("added_columns", None)
                out.pop("widened_columns", None)
            if s["type"] == "load" and results[deps[0]].get("error"):
                results[deps[0]]["status"] = "failed"
                out.update(status="blocked", blocked_by=deps[0])
            else:
                out.update(
                    status="failed", error=str(exc), failure_code=failure_code(exc)
                )
                if "unreadable_ignored" in stats:
                    out["account"] = {"unreadable_ignored": True}
                if differ := getattr(exc, "columns_differ", None):
                    out["columns_differ"] = differ
                if missing := getattr(exc, "missing", None):
                    out["missing"] = missing
                if details := getattr(exc, "details", None):
                    out["python"] = details
            if validate:
                raise ValueError(f"{k}: {exc}") from exc
            check_errors.append(f"{k}: {exc}")
            stopped.append(exc)
        finally:
            formats.wrapped.reset(noting)
            # The converted rows are only for this target's check.
            s.pop("_shaped", None)
            out.update(
                duration=time.monotonic() - started,
                finished=datetime.now(timezone.utc).isoformat(),
            )
            update(k)

    def forget_made(k):
        """Once every table which an Embed step fills is published, its kept
        vectors are no more needed."""
        published.add(k)
        for step in files.ancestors(steps, k):
            if step in made and all(
                other in published
                for other, s in steps.items()
                if s["type"] == "load" and step in files.ancestors(steps, other)
            ):
                vector_store.forget(project, *made[step])

    def publish(k, commit):
        # The checked row count is known before the pointer swap. Record
        # publication before any readback, including the no-op receipt case.
        out = results[k]
        out["publishing"] = True

        def checked_commit():
            from .jobs import check_stop

            turns.heed()
            check_stop()
            for key in files.ancestors(steps, k):
                for watch in steps[key].get("_watches", ()):
                    watch.check()
            turns.wrote()
            commit()

        with turns.writing():
            memory.publish(steps[k]["table"], checked_commit)
            out["committed"] = out["rows"]
            forget_made(k)
            if journal:
                # The table is loaded even where the receipt cannot be written.
                # The journal keeps it in memory for the run's last record, and
                # a resume asks the catalog.
                with suppress(sqlite3.Error, StoreError):
                    journal.loaded(k, out["rows"])
            del out["publishing"]
            if all(
                other in published
                for other, step in steps.items()
                if step["type"] == "load"
            ):
                turns.complete()
        # Reading the table back is a read, which a Stop ends.
        if results[k].get("status") == "unchanged":
            results[k].update(
                added=0, updated=0, deleted=0, committed=results[k]["rows"]
            )
            return
        if published_rows is not None:
            if steps[k]["mode"] == "upsert":
                published_rows.append(results[k]["inserted"] + results[k]["updated"])
            else:
                published_rows.append(len(data[steps[k]["inputs"][0]]))
        table = cat.load_table(steps[k]["table"])
        committed = files.run_snapshot(table, run_id, job)
        actual = table.scan(snapshot_id=committed.snapshot_id).count()
        results[k].update(storage.changes(committed.summary), committed=actual)
        if actual != results[k]["rows"]:
            raise ValueError(
                f"Committed snapshot {committed.snapshot_id} has {actual} rows, expected {results[k]['rows']}"
            )

    limit = (
        1
        if validate
        else memory.parallel(catalog_root or root, value=parallel)["limit"]
    )
    schedule(steps, data, run_step, limit)
    if check_errors:
        # What stopped on a chosen part is kept, for the screen to name it.
        cause = next((e for e in stopped if chosen.missing_parts(e)), None)
        failure = (
            Several(joined(original, check_errors))
            if len(check_errors) > 1
            else ValueError(check_errors[0])
        )
        # Run again by itself only where every failure may pass by itself.
        causes = [*selection["causes"], *stopped]
        failure.transient = len(causes) == len(check_errors) and all(
            map(retries.transient, causes)
        )
        raise failure from cause
    return {"run_id": run_id, "sources": sources, "steps": results}


@contextmanager
def ending(pool, active):
    """Wait for the steps of ``pool`` at the end. A Stop of a process which ends
    with it does not wait for what only calculates or reads."""
    wait_for_them = True
    try:
        yield
    except (KeyboardInterrupt, SystemExit, InterruptedError):
        if turns.listening:
            wait_for_them = False
            turns.abandon(list(active))
        raise
    finally:
        pool.shutdown(wait=wait_for_them, cancel_futures=True)


def schedule(steps, data, run_step, limit):
    graph = {k: s.get("inputs", []) for k, s in steps.items()}
    remaining = Counter(d for deps in graph.values() for d in deps)
    sorter = TopologicalSorter(graph)
    sorter.prepare()
    ready = []
    active = {}

    def complete(k):
        sorter.done(k)
        for dep in graph[k]:
            remaining[dep] -= 1
            if not remaining[dep]:
                data.pop(dep, None)
        if not remaining[k]:
            data.pop(k, None)

    meter = memory._active.get()
    draining = False
    pool = ThreadPoolExecutor(max_workers=limit, thread_name_prefix="icebrewer")
    with (
        ending(pool, active),
        database.stops_reads(),  # or Ctrl+C waits for the queries to end
    ):
        while sorter.is_active():
            ready.extend(sorter.get_ready())
            if draining and not active:
                meter.serial_retry()
                limit = 1
                draining = False
            while ready and not draining and len(active) < memory.admission(limit):
                key = ready.pop(0)
                if meter:
                    meter.width = min(
                        memory.admission(limit), len(active) + len(ready) + 1
                    )
                if not active and (
                    not ready or limit == 1 or memory.admission(limit) == 1
                ):
                    if run_step(key) is False:
                        draining = True
                        ready.insert(0, key)
                    else:
                        complete(key)
                    break
                active[pool.submit(copy_context().run, run_step, key)] = key
            if active:
                done, _ = wait(active, return_when=FIRST_COMPLETED)
                for task in done:
                    key = active.pop(task)
                    if task.result() is False:
                        draining = True
                        ready.insert(0, key)
                    else:
                        complete(key)
