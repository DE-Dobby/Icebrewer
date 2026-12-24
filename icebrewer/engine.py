import re
import sqlite3
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import suppress
from contextvars import copy_context
from datetime import datetime, timezone
from functools import partial
from graphlib import CycleError, TopologicalSorter
from itertools import product
from pathlib import Path
from threading import Lock
from uuid import uuid4

import pyarrow as pa
from datafusion import SQLOptions

from . import (
    chosen,
    combine,
    dates,
    database,
    files,
    integrity,
    memory,
    raw,
    resume,
    run_date,
    safe_sql,
    snapshots,
    step_keys,
    storage,
    table_step,
    unread,
    vector_store,
)
from .formats import read_file
from .state import SettingsError, StoreError, failure_code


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
            len(deps) != count and not (kind == "sql" and deps)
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


def transform(s, inputs, stats=None):
    def run(data, stats=None):
        # The SQL names the inputs a step had before any was renamed.
        named = data
        if "_original" in s:
            named = {old: data[new] for old, new in zip(s["_original"], s["inputs"])}
        with run_date.reading(named) as doubts:
            return _transform(s, data, stats), doubts

    result, doubts = run(inputs, stats)
    if stats and "_left_out" in stats:
        s["_left_out"] = stats.pop("_left_out")
    if doubts:
        run_date.certify(
            lambda data: run(data)[0], inputs, result, run_date.step_texts(s)
        )
    return result


# A column with no value on any row has no type of its own, and some functions
# refuse that. These are the types tried in its place, a number first.
STAND_INS = (pa.int64(), pa.large_string(), pa.timestamp("us"), pa.bool_())
REFUSED_EMPTY = re.compile(r"\bNull\b|requires numeric|must be boolean")
INTERVAL = pa.month_day_nano_interval()


def _transform(s, inputs, stats):
    """Run a step. An empty column must not fail what works once it has values."""
    try:
        result, failure = _step(s, inputs, stats), None
    except memory.LimitExceeded:
        raise
    except Exception as exc:
        # Only such a failure is tried again, so a mistake keeps its message.
        if not REFUSED_EMPTY.search(str(exc)):
            raise
        result, failure = None, exc
    # Adding an interval to an empty date column makes a column of intervals.
    if not failure and INTERVAL not in result.schema.types:
        return result
    for typed in _typed_stand_ins(s, inputs):
        try:
            found = _emptied(_step(s, typed, stats), inputs)
        except memory.LimitExceeded:
            raise
        except Exception:
            continue
        if INTERVAL not in found.schema.types:
            return found
    if failure:
        raise failure
    return result


def _typed_stand_ins(s, inputs):
    """The inputs with types given to the empty columns which the step names."""
    text = str(s).casefold()
    names = list(
        dict.fromkeys(
            field.name
            for data in inputs.values()
            for field in data.schema
            if pa.types.is_null(field.type) and field.name.casefold() in text
        )
    )
    if not names:
        return
    # Each its own type for a few columns, else one for all.
    choices = (
        product(STAND_INS, repeat=len(names))
        if len(names) <= 3
        else ((t,) * len(names) for t in STAND_INS)
    )
    for types in choices:
        chosen = dict(zip(names, types))
        yield {
            key: pa.table(
                {
                    field.name: pa.nulls(len(data), chosen[field.name])
                    if pa.types.is_null(field.type) and field.name in chosen
                    else data[field.name]
                    for field in data.schema
                }
            )
            for key, data in inputs.items()
        }


def _emptied(result, inputs):
    """A result column without a value is empty again, not of the stand-in type."""
    typed = {
        field.name
        for data in inputs.values()
        for field in data.schema
        if not pa.types.is_null(field.type)
    }
    for i, name in enumerate(result.column_names):
        if name not in typed and result.column(i).null_count == len(result):
            result = result.set_column(i, name, pa.nulls(len(result)))
    return result


def _step(s, inputs, stats):
    if "_original" in s:
        inputs = {old: inputs[new] for old, new in zip(s["_original"], s["inputs"])}
        s = dict(s, inputs=s["_original"])
    if s["type"] == "union":
        return combine.union(s, inputs)
    if s["type"] == "tidy":
        return step_keys.tidy(s, inputs)
    if s["type"] == "dedupe" and "keep" in s:
        return step_keys.keep(s, next(iter(inputs.values())), stats)
    inputs, localized = run_date.localize(inputs, run_date.step_texts(s))
    ctx = memory.session()
    for key, data in inputs.items():
        ctx.from_arrow(data, name=key)
    src = quote(next(iter(inputs)))
    match s["type"]:
        case "sql":
            query = s["query"]
        case "filter":
            # A name no input column has.
            taken = {c for data in inputs.values() for c in data.column_names}
            match = "__icebrewer_match"
            while match in taken:
                match += "_"
            query = f"SELECT *, ({s['condition']}) AS {match} FROM {src}"
        case "aggregate":
            step_keys.check_groups(s, ctx, next(iter(inputs)))
            query = step_keys.aggregate_query(s, next(iter(inputs)))
        case "join":
            how = s.get("how", "inner").upper()
            if how not in ("LEFT", "INNER", "FULL", "RIGHT"):
                raise ValueError("Invalid join type")
            left, right = (inputs[d] for d in s["inputs"])
            keys = combine.pairs(s["key"])
            conditions = []
            for lk, rk in keys.items():
                for source, key in zip(s["inputs"], (lk, rk)):
                    data = inputs[source]
                    if key not in data.column_names:
                        raise ValueError(
                            f"Unknown key {key} in {source} available {', '.join(data.column_names)}"
                        )
                conditions.append(f"l.{quote(lk)} = r.{quote(rk)}")
            left, right = combine.join_keys(left, right, keys)
            # DataFusion reads the cast keys under the same names.
            # One input joined with itself is left to DataFusion.
            for source, data in zip(s["inputs"], (left, right)):
                if data is not inputs[source] and len(set(s["inputs"])) == 2:
                    ctx.deregister_table(source)
                    ctx.from_arrow(data, name=source)
            aliases = combine.right_aliases(
                left.column_names, right.column_names, keys, s["inputs"][1]
            )
            if aliases and stats is not None:
                stats["renamed"] = aliases
            fields = [
                f"coalesce(l.{quote(col)}, r.{quote(keys[col])}) AS {quote(col)}"
                if col in keys
                else f"l.{quote(col)}"
                for col in left.column_names
            ]
            take = s.get("take")
            if take is not None and stats is not None:
                stats["_left_out"] = sorted(set(right.column_names) - set(take))
            for col in take or ():
                if col not in right.column_names:
                    raise ValueError(
                        f"Unknown column {col} in take, {step_keys.available(right)}"
                    )
            fields.extend(
                f"r.{quote(col)} AS {quote(aliases.get(col, col))}"
                for col in right.column_names
                if col not in keys.values() and (take is None or col in take)
            )
            query = f"SELECT {', '.join(fields)} FROM {src} l {how} JOIN {quote(s['inputs'][1])} r ON {' AND '.join(conditions)}"
        case "dedupe":
            columns = step_keys.keys(s)
            if isinstance(s["key"], list):
                data = next(iter(inputs.values()))
                for col in columns:
                    if col not in data.column_names:
                        raise ValueError(
                            f"Unknown key {col}, {step_keys.available(data)}"
                        )
            on = ", ".join(map(quote, columns))
            query = f"SELECT DISTINCT ON ({on}) * FROM {src}"
        case _:
            raise ValueError(f"Unknown step type {s['type']}")
    options = (
        SQLOptions()
        .with_allow_ddl(False)
        .with_allow_dml(False)
        .with_allow_statements(False)
    )
    if run_date.uses(query) and not run_date.current():
        raise ValueError(f"$run_date {run_date.NEEDS_RULE}")
    try:
        plan = run_date.plan(ctx, query, options=options)
    except Exception as exc:
        raise SettingsError(str(exc)) from exc
    if s["type"] == "aggregate":
        step_keys.distinct_names(plan.schema().names, inputs)
    if s["type"] in ("sql", "filter", "aggregate"):
        safe_sql.check(plan, inputs, {match: None} if s["type"] == "filter" else {})
    result = dates.collect(
        ctx,
        next(iter(inputs)) if s["type"] in ("filter", "aggregate") else None,
        query,
        plan,
        options,
        # A filter's dates are only compared, so they can stay dates.
        as_dates=s["type"] == "filter",
    )
    if s["type"] != "filter":
        for i, field in enumerate(result.schema):
            column = step_keys.storable(result.column(i))
            if column.type != field.type:
                result = result.set_column(i, field.with_type(column.type), column)
    if s["type"] == "filter":
        mask = result.column(-1)
        if stats is not None:
            stats["null_removed"] = mask.null_count
        if len(result) and pa.types.is_boolean(mask.type):
            memory.check(
                extra_bytes=result.nbytes
                * (pa.compute.sum(mask).as_py() or 0)
                // len(result)
            )
        result = result.remove_column(result.num_columns - 1).filter(mask)
    return run_date.restore(result) if localized else result


def verify(s, data, validate, refs=None):
    # The search rule reads the table as it is loaded, so its step runs it.
    if "search" in s:
        s = {k: v for k, v in s.items() if k != "search"}
        if not set(s).intersection(integrity.RULES):
            return
    integrity.enforce(integrity.evaluate(s, data, data, refs, validate))


def execute(doc, *args, **kwargs):
    if not isinstance(doc, dict) or "steps" not in doc:
        raise ValueError("Expected a pipeline with steps")
    with run_date.ensure(doc.get("run_date")) as day:
        run_date.require_rule(doc["steps"])
        result = _execute(doc, *args, **kwargs)
    if day:
        result["run_date"] = day.date.isoformat()
    return result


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
):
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
    sources = {}
    refs = integrity.References(cat, steps, sources)
    refs.base = root
    # A resumed run reads files as the whole job does, not as the rest of it would.
    hints = files.reading_hints(steps, cat)
    if journal and retry:
        steps = journal.remaining
        keys = order(steps) if steps else []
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

    selection = dict(partial=False, targets={}, errors=[])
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

    def record(k, value):
        sample = value.slice(0, 10)
        # Python datetime cannot represent sub-microsecond values.
        for i, f in enumerate(sample.schema):
            if pa.types.is_timestamp(f.type) and f.type.unit == "ns":
                sample = sample.set_column(
                    i, f.name, sample.column(i).cast(pa.string())
                )
        results.setdefault(k, {}).update(rows=len(value), preview=sample.to_pylist())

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
        started = time.monotonic()
        out.update(status="running", started=datetime.now(timezone.utc).isoformat())
        update(k)
        entry = journal.replay.get(k, {}) if journal else {}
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
                case "split":
                    from .documents import split

                    value = split(
                        data[deps[0]],
                        dict(s, _parts=chosen.of_step(steps, k)),
                        root,
                    )
                    stats["pieces"] = len(value)
                case "embed":
                    from .vectors import MODELS, embed

                    value = (
                        resume.verify(journal.root, entry)
                        if "checksum" in entry
                        else embed(
                            data[deps[0]], steps, k, cat, stats, validate, project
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
                    value = journal.database(k, s) if journal else database.read(s)
                case "file":
                    s["_skipped"] = found = []
                    value = files.read(s, root, read_file)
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
                    value = transform(s, {d: data[d] for d in deps}, stats)
            memory.check()
            if len(set(value.column_names)) != value.num_columns:
                raise ValueError("Duplicate column names, use distinct aliases")
            if not transform_only or not s.get("save_raw"):
                observe(observations, k, s, root, value.schema)
            data[k] = value = memory.without_column_ids(value)
            record(k, value)
            if "_files" in s:
                results[k]["files"] = s["_files"]
            integrity.account(s, {d: data[d] for d in deps}, value, stats)
            if notes := results[k].pop("notes", None):
                stats.setdefault("warnings", []).extend(notes)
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
            if s["type"] == "load" and results[deps[0]].get("error"):
                results[deps[0]]["status"] = "failed"
                out.update(status="blocked", blocked_by=deps[0])
            else:
                out.update(
                    status="failed", error=str(exc), failure_code=failure_code(exc)
                )
                if missing := getattr(exc, "missing", None):
                    out["missing"] = missing
            if validate:
                raise ValueError(f"{k}: {exc}") from exc
            check_errors.append(f"{k}: {exc}")
            stopped.append(exc)
        finally:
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

            check_stop()
            for key in files.ancestors(steps, k):
                for watch in steps[key].get("_watches", ()):
                    watch.check()
            commit()

        memory.publish(steps[k]["table"], checked_commit)
        out["committed"] = out["rows"]
        forget_made(k)
        if journal:
            # The table is loaded even where the receipt cannot be written.
            # The journal keeps it in memory for the run's last record, and a
            # resume asks the catalog.
            with suppress(sqlite3.Error, StoreError):
                journal.loaded(k, out["rows"])
        del out["publishing"]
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
        if len(check_errors) > 1:
            raise Several(joined(original, check_errors)) from cause
        raise ValueError(check_errors[0]) from cause
    return {"run_id": run_id, "sources": sources, "steps": results}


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
    with (
        ThreadPoolExecutor(max_workers=limit, thread_name_prefix="icebrewer") as pool,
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
                    run_step(key)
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
