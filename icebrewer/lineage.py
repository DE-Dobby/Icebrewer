"""Schema-only lineage.

steps[step][column] and tables[table][column] contain direct dependencies
(inputs), terminal value/influence sources, candidate sources, unknown
expressions, calculation text and the path of step IDs. Qualified source
strings use the first dot to separate step and column. Applied upstream
steps use job:step. "*" represents a schema that could not be obtained.
"""

import csv
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pyarrow as pa
from pyarrow import orc, parquet

from . import (
    connections,
    engine,
    files,
    formats,
    head,
    jobs,
    pipeline,
    preview,
    source_schema,
    step_keys,
)
from .combine import pairs, right_aliases, wider
from .calculation import Flow, merge, part, ref
from . import run_date, snapshots
from .state import sqlite_store, state_path


def file_schema(base, step, *, paths=None):
    path = run_date.fill_path(step["path"])
    kind, compression = formats.extensions(path)
    if kind in formats.DOCUMENTS:
        return pa.schema(
            [(c, pa.string()) for c in ("document_id", "path", "text", "content_hash")]
        )
    if (
        compression
        or path.startswith("s3://")
        or (kind in (".csv", ".tsv") and not step.get("header", True))
    ):
        raise ValueError(path)
    schemas, named = [], files.listed(step)
    if paths is None:
        paths = files.with_names(files.matches(base / path, base), step)
    for p in paths:
        if kind == ".avro":
            from .avro import read_avro

            with p.open("rb") as stream:
                schema = read_avro(stream, 0).schema
        elif kind == ".parquet":
            schema = parquet.read_schema(p)
        elif kind == ".orc":
            schema = orc.ORCFile(p).schema
        elif named:
            data, delimiter = head.top(p, step)
            fields = formats.find_header(data, named, delimiter)[2]
            schema = pa.schema(
                [(c, pa.int64()) for c in dict.fromkeys([*named, *fields])]
            )
            if schemas:  # The columns of all files, as a run reads them.
                more = [f for f in schema if f.name not in schemas[0].names]
                schemas = [pa.schema([*schemas[0], *more])]
                continue
        elif kind in (".csv", ".tsv") and step.get("header", True):
            with p.open(encoding=step.get("encoding", "utf-8"), newline="") as f:
                names = next(
                    csv.reader(
                        f,
                        delimiter=step.get(
                            "delimiter", "\t" if kind == ".tsv" else ","
                        ),
                        strict=True,
                    )
                )
            names[0] = names[0].removeprefix("\ufeff")
            # Binding placeholders only. Never expose these as inferred CSV types.
            schema = pa.schema([(c, pa.int64()) for c in names])
        else:
            raise ValueError(path)
        if len(set(schema.names)) != len(schema) or (schemas and schemas[0] != schema):
            raise ValueError(path)
        schemas.append(schema)
    return schemas[0]


def transform(step, schemas):
    kind = step["type"]
    deps = step["inputs"]
    left = deps[0]
    schema = schemas[left]
    src = engine.quote(left)
    if kind == "sql":
        return part().lineage(step["query"], schemas)
    if kind == "aggregate":
        found, flows, rows = part().lineage(step_keys.aggregate_query(step, left), schemas)
        if isinstance(step.get("group_by"), dict):
            found = pa.schema(
                [
                    f.with_type(microseconds(f.type))
                    if f.name in step["group_by"]
                    else f
                    for f in found
                ]
            )
        return found, flows, rows
    if kind == "tidy":
        return tidy(step, left, schema, schemas)
    if kind == "filter":
        return part().lineage(f"SELECT * FROM {src} WHERE {step['condition']}", schemas)
    controls = Flow()
    out = {c: ref(left, c) for c in schema.names}
    if kind == "union":
        out = {}
        types = {}
        for key, s in schemas.items():
            for field in s:
                name = field.name
                types.setdefault(name, field.type)
                out[name] = merge(out.get(name, Flow()), ref(key, name))
        schema = pa.schema(list(types.items()))
    elif kind == "join":
        right = deps[1]
        other = schemas[right]
        mapping = pairs(step["key"])
        aliases = right_aliases(schema.names, other.names, mapping, right)
        keys = Flow()
        for lk, rk in mapping.items():
            out[lk] = merge(ref(left, lk), ref(right, rk))
            keys = merge(keys, out[lk])
            if lk in schema.names and rk in other.names:
                dtype = wider(schema.field(lk).type, other.field(rk).type)
                if dtype:
                    schema = schema.set(schema.get_field_index(lk), pa.field(lk, dtype))
        take = step.get("take")
        known(other, take or [])
        for field in other:
            if field.name not in mapping.values() and (
                take is None or field.name in take
            ):
                name = aliases.get(field.name, field.name)
                out[name] = ref(right, field.name)
                schema = schema.append(pa.field(name, field.type))
        controls = keys.control()
        out = {c: merge(f, keys.control()) for c, f in out.items()}
    elif kind == "dedupe":
        used = step_keys.keys(step) + list(step.get("keep", {}).values())
        known(schema, used)
        keys = merge(*(ref(left, c) for c in used)).control()
        controls = keys
        out = {c: merge(f, keys) for c, f in out.items()}
    elif kind == "split":
        text = ref(left, "text")
        schema = schema.remove(schema.get_field_index("text"))
        for c in ("piece_id", "position", "char_start", "char_end", "text"):
            schema = schema.append(
                pa.field(c, pa.string() if c in {"piece_id", "text"} else pa.int64())
            )
            out[c] = merge(text, ref(left, "document_id")) if c == "piece_id" else text
        if step.get("cite"):
            for c, dtype in (("heading", pa.string()), ("page", pa.int64())):
                schema = schema.append(pa.field(c, dtype))
                out[c] = text
        controls = text.control()
        out = {c: merge(f, text.control()) for c, f in out.items()}
    elif kind == "embed":
        from .vectors import NEW, TYPE

        # Which model it is does not change the columns or their types.
        for c, v in dict(**NEW.meta, vector_column=step["embed"]).items():
            schema = schema.append(pa.field(c, pa.scalar(v).type))
            out[c] = Flow()
        schema = schema.append(pa.field("vector", TYPE))
        out["vector"] = ref(left, step["embed"])
    elif kind == "load" and (step.get("columns") or step.get("skip")):
        from . import table_step

        mapping = table_step.renames(step)
        kept = []
        out = {}
        for field in schema:
            if field.name in step.get("skip", []):
                continue
            name = mapping.get(field.name, field.name)
            target = step.get("columns", {}).get(name, {}).get("type")
            kept.append(
                pa.field(
                    name, table_step.arrow_type(target) if target else field.type
                )
            )
            out[name] = ref(left, field.name)
        schema = pa.schema(kept)
    elif kind not in {"load", "check"}:
        raise ValueError(kind)
    return schema, out, merge(controls, Flow(row_inputs=frozenset(deps)))


def known(schema, names):
    for name in names:
        if name not in schema.names:
            raise ValueError(
                f"Unknown column {name}, available {', '.join(schema.names)}"
            )


def microseconds(dtype):
    """The engine narrows the timestamps of new mappings the same way."""
    if pa.types.is_timestamp(dtype) and dtype.unit == "ns":
        return pa.timestamp("us", dtype.tz)
    return dtype


def tidy(step, left, schema, schemas):
    """Renamed columns keep their source. SQL columns are read from the plan."""
    from . import table_step

    spec, skip = step["columns"], step.get("skip", [])
    mapping = {
        c.get("from", name): name for name, c in spec.items() if "sql" not in c
    }
    known(schema, [*mapping, *skip])
    fields, out = [], {}

    def typed(name, dtype):
        target = spec.get(name, {}).get("type")
        return pa.field(name, table_step.arrow_type(target) if target else dtype)

    for field in schema:
        if field.name not in skip:
            name = mapping.get(field.name, field.name)
            fields.append(typed(name, field.type))
            out[name] = ref(left, field.name)
    for name, column in spec.items():
        if "sql" in column:
            selected = f"{column['sql']}\n AS {engine.quote(name)}"
            try:
                result, flows, _ = part().lineage(
                    f"SELECT {selected} FROM {engine.quote(left)}", schemas
                )
                dtype = microseconds(result.field(0).type)
                flow = replace(flows[name], row_inputs=frozenset(), computed=True)
            except Exception:  # noqa: BLE001 - only this column stays unknown
                dtype, flow = pa.null(), Flow(unknown=frozenset([column["sql"]]))
            fields.append(typed(name, dtype))
            out[name] = flow
    return pa.schema(fields), out, Flow(row_inputs=frozenset(step["inputs"]))


def calculation(s):
    if s["type"] == "tidy":
        parts = [
            f"{c['sql']} AS {name}"
            if "sql" in c
            else " ".join(filter(None, [c.get("from", name), "AS", name, c.get("type")]))
            for name, c in s["columns"].items()
        ]
        if s.get("skip"):
            parts.append("skip " + ", ".join(s["skip"]))
        return "; ".join(parts)
    if s["type"] == "dedupe" and (isinstance(s["key"], list) or "keep" in s):
        kept = [f"{order} {column}" for order, column in s.get("keep", {}).items()]
        return " ".join(["dedupe", ", ".join(step_keys.keys(s)), *kept])
    if s["type"] == "aggregate" and s["group_by"]:
        group = s["group_by"]
        if isinstance(group, dict):
            group = ", ".join(f"{expr} AS {name}" for name, expr in group.items())
        return f"{s['metrics']} GROUP BY {group}"
    if s["type"] == "python":
        # Its columns are whatever the code returns. Nothing is guessed.
        return "python " + s["code"]
    for k in ("query", "condition", "metrics", "table", "path"):
        if k in s:
            return s[k]
    return " ".join(
        str(s[k]) for k in ("type", "how", "key", "split", "overlap", "embed") if k in s
    )


def describe(key, col, expr, flow, parents, previous_rows, source=False):
    result = {k: set() for k in ("value", "influence", "candidates", "unknown", "path")}
    calculations = {}
    for p in sorted(flow.row_inputs):
        prev = previous_rows[p]
        for field, values in result.items():
            values.update(prev[field])
        calculations.update(prev["calculations"])
    result["path"].add(key)
    if source:
        result["value"].add(f"{key}.{col}")
    result["unknown"].update(flow.unknown)
    if flow.unknown:
        result["unknown"].add(expr)
    references = {
        "value": flow.value,
        "influence": flow.influence,
        "candidates": {(p, c) for p, cols in parents.items() for c in cols}
        if flow.unknown
        else set(),
    }
    for role, refs in references.items():
        for p, c in refs:
            prev = parents[p][c]
            calculations.update(prev["calculations"])
            result["path"].update(prev["path"])
            result["unknown"].update(prev["unknown"])
            result[role].update(prev["value"])
            result["candidates" if role == "candidates" else "influence"].update(
                prev["influence"]
            )
            result["candidates"].update(prev["candidates"])
    if flow.unknown and not parents:
        result["candidates"].add(f"{key}.*")
    return dict(
        expression=expr,
        calculations={**calculations, key: expr},
        inputs={
            r: sorted(f"{p}.{c}" for p, c in refs) for r, refs in references.items()
        },
        **{k: sorted(v) for k, v in result.items()},
    )


def trace_step(key, expr, names, rows, flows, parents, previous_rows, source):
    def qualify(refs):
        return frozenset((names[d], c) for d, c in refs)

    def trace(c, f):
        qualified = Flow(
            qualify(f.value),
            qualify(f.influence),
            f.unknown,
            frozenset(names[p] for p in rows.row_inputs),
        )
        return describe(
            key,
            c,
            expr,
            qualified,
            parents,
            previous_rows,
            source and c is not None,
        )

    previous_rows[key] = trace(None, rows)
    return {c: trace(c, f) for c, f in flows.items()}


def run(root, target, column=None, *, steps=None, observed=None, present=False):
    registry = {}
    docs = {}
    history = {}
    provenance = {}
    missing = set()
    db_path = state_path(root.resolve(), "jobs.db")
    if db_path.exists():
        with (
            sqlite_store(db_path),
            closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db,
        ):
            db.row_factory = sqlite3.Row
            registry = jobs.definitions(db)
            history = source_schema.latest(db)
    for item in (observed or {}).values():
        history[item["settings"]] = (item, None)
    producers = defaultdict(list)
    applied = {}
    titles = {}
    metadata = {}
    for job, item in registry.items():
        doc = pipeline.compile_graph(pipeline.parse(item["version"]))
        graph = doc["steps"]
        titles[job + ":"] = doc["name"] or job
        applied[job] = graph
        docs[job] = doc
        for k, s in graph.items():
            if s.get("save_raw"):
                producers[s["save_raw"]].append((job, k))
            if s["type"] == "load":
                producers[s["table"]].append((job, k))

    results = {}
    tables = {}
    schemas = {}
    previous_rows = {}
    # A load is shown as its table. Its own ID is one the file does not have.
    loads = set()
    headers = set()
    active = set()

    def build(graph, base, prefix):
        for k in engine.order(graph):
            key = prefix + k
            if key in results:
                continue
            step = graph[k]
            kind = step["type"]
            if present:
                metadata[key] = dict(
                    title=step.get("name") or step.get("table") or k,
                    job=titles.get(prefix),
                    source=step.get("path") or step.get("table"),
                )
            deps = step.get("inputs", [])
            names = {d: prefix + d for d in deps}
            expr = calculation(step)
            source = False
            rows = Flow()
            try:
                if kind in ("file", "database", "iceberg"):
                    saved = history.get(source_schema.identity(step, base))

                def recorded():
                    if not saved:
                        missing.add(key)
                        raise ValueError(expr)
                    item, stamp = saved
                    provenance[key] = stamp
                    return source_schema.restore(item)

                if kind in ("file", "database"):
                    if kind == "database":
                        schema = recorded()
                    else:
                        try:
                            schema = file_schema(base, step)
                        except (
                            ValueError,
                            OSError,
                            IndexError,
                            StopIteration,
                            csv.Error,
                        ):
                            schema = recorded()
                        else:
                            if formats.extensions(step["path"])[0] in (".csv", ".tsv"):
                                if saved and schema.names == list(saved[0]["columns"]):
                                    schema = recorded()
                                else:
                                    headers.add(key)
                    source = True
                elif kind == "iceberg":
                    table = step["table"]
                    writers = [] if "snapshot" in step else producers[table]
                    for job, dest in writers:
                        if job in active:
                            continue
                        active.add(job)
                        try:
                            build_job(job, job + ":")
                        finally:
                            active.remove(job)
                        parent = job + ":" + dest
                        names[parent] = parent
                    if len(writers) == 1 and names:
                        schema = schemas[parent]
                        rows = Flow(row_inputs=frozenset([parent]))
                        flows = {c: ref(parent, c) for c in schema.names}
                    elif len(writers) > 1 and len(names) == len(writers):
                        # Ambiguous producer. Keep every candidate and no asserted edge.
                        rows = Flow(unknown=frozenset([table]))
                        schema = pa.unify_schemas([schemas[p] for p in names])
                        flows = dict.fromkeys(schema.names, rows)
                    elif (
                        not writers
                        and connections.catalog(root) == "local"
                        and state_path(root.resolve(), "catalog.db").exists()
                    ):
                        iceberg = preview.readonly(root).load_table(table)
                        ice_schema = iceberg.schema()
                        if "snapshot" in step:
                            ice_schema = snapshots.schema(
                                iceberg, int(step["snapshot"])
                            )
                        schema = ice_schema.as_arrow()
                        source = True
                    elif not writers:
                        schema = recorded()
                        source = True
                    else:
                        raise ValueError(table)
                elif kind == "python":
                    raise ValueError(expr)
                else:
                    schema, flows, rows = transform(
                        step, {d: schemas[p] for d, p in names.items()}
                    )
                if source:
                    flows = dict.fromkeys(schema.names, Flow())
                parents = {d: results[p] for d, p in names.items()}
                if any(
                    c not in parents[d]
                    for f in flows.values()
                    for d, c in f.value | f.influence
                ):
                    raise ValueError(expr)
                schemas[key] = schema
            except Exception:  # noqa: BLE001 - unavailable schemas must remain visible
                rows = Flow(unknown=frozenset([expr]))
                flows = {"*": rows}
            parents = {p: results[p] for p in names.values()}

            if present:
                metadata[key]["changed"] = [
                    col
                    for col, flow in flows.items()
                    if (
                        kind in ("aggregate", "sql")
                        and (flow.computed or any(c != col for _, c in flow.value))
                    )
                    or (kind == "join" and any(p == deps[1] for p, _ in flow.value))
                    or (
                        kind == "tidy"
                        and (
                            flow.computed
                            or any(c != col for _, c in flow.value)
                            or "type" in step["columns"].get(col, {})
                        )
                    )
                    or kind == "union"
                    or (kind == "embed" and col == "vector")
                    or (
                        kind == "split"
                        and col
                        in (
                            "text",
                            "piece_id",
                            "position",
                            "char_start",
                            "char_end",
                            "heading",
                            "page",
                        )
                    )
                ]
            results[key] = trace_step(
                key, expr, names, rows, flows, parents, previous_rows, source
            )
            if step.get("save_raw"):
                tables[step["save_raw"]] = results[key]
                if present:
                    metadata[key]["title"] += " → " + step["save_raw"]
                    metadata[key]["source"] = (
                        (metadata[key]["source"] or k) + " → " + step["save_raw"]
                    )
            if kind == "load":
                tables[step["table"]] = results[key]
                loads.add(key)

    def build_job(job, prefix):
        # {run_date} paths and $run_date need the day the job would run now.
        with run_date.ensure(docs[job]["run_date"]):
            build(applied[job], Path(registry[job]["path"]).parent, prefix)

    if not isinstance(target, Path):
        if target not in applied:
            raise ValueError(f"Unknown job {target}")
        active.add(target)
        build_job(target, "")
    elif steps is not None:
        # The editor has bound the date it shows.
        build(steps, target.parent, "")
    else:
        doc = pipeline.read_pipeline(target)
        with run_date.ensure(doc["run_date"]):
            build(doc["steps"], target.parent, "")
    details = dict(
        headers=sorted(headers), recorded=provenance, missing=sorted(missing)
    )
    if present:
        details["labels"] = metadata
        details["loads"] = sorted(loads)
        for key, cols in results.items():
            for col, info in cols.items():
                info.update(value_route(key, col, results, metadata))
    if column:
        choices = {
            f"{k}.{c}": (k, c, v)
            for k, cols in {**results, **tables}.items()
            for c, v in cols.items()
        }
        if column not in choices:
            owner, _, field = column.rpartition(".")
            fallback = {**results, **tables}.get(owner, {}).get("*")
            if not fallback or not field:
                matches = sorted(
                    name
                    for name, (owner, _, _) in choices.items()
                    if owner not in loads and name.endswith("." + column)
                )
                if matches:
                    raise ValueError(
                        f"Use a full column name for {column}: {', '.join(matches)}"
                    )
                raise ValueError(
                    f"Unknown column {column}. Use a full name such as sales.orders.amount"
                )
            choices[column] = (owner, field, fallback)
        k, c, v = choices[column]
        results = {p: results[p] for p in v["path"]}
        tables = {k: {c: v}} if k in tables else {}
        return {
            "steps": results,
            "tables": tables,
            **details,
            "selected": {column: v},
        }
    return {"steps": results, "tables": tables, **details}


def value_route(key, col, results, metadata):
    """Follow direct value references only, even when a card has both roles."""
    path, edges, changes, seen = [], [], [], set()

    def visit(step, field):
        if (step, field) in seen:
            return
        seen.add((step, field))
        inputs = results[step][field]["inputs"]["value"]
        for ref_name in inputs:
            parent, _, name = ref_name.partition(".")
            visit(parent, name)
            if [parent, step] not in edges:
                edges.append([parent, step])
        if step not in path:
            path.append(step)
        if field in metadata[step]["changed"] and step not in changes:
            changes.append(step)

    visit(key, col)
    return dict(value_path=path, value_edges=edges, changes=changes)


def display(report, labels, lang="en"):
    from .i18n import format_time

    def title(step, source=False):
        spec = report["labels"][step]
        name = (spec["source"] if source else None) or spec["title"]
        if spec["job"]:
            name = f"{spec['job']} / {name}"
        return name

    def reference(ref, source=False):
        key, _, col = ref.partition(".")
        separator = labels["lineOf"] if source else "."
        return f"{title(key, source)}{separator}{col}"

    steps = {k: v for k, v in report["steps"].items() if k not in report["loads"]}
    columns = report.get("selected") or {
        f"{k}.{c}": v
        for k, cols in {**steps, **report["tables"]}.items()
        for c, v in cols.items()
    }
    used = set()
    for name, info in columns.items():
        print(name)
        used.update(info["path"])
        for field in ("value", "influence", "unknown", "candidates"):
            values = info[field]
            if field != "unknown":
                values = [reference(ref, field == "value") for ref in values]
            if values:
                print("  ", labels["line" + field.title()], ", ".join(values))
        if not info["value"] and not info["unknown"]:
            print("  ", labels["lineEmpty"])
        for step in info["changes"]:
            label = title(step)
            if label != step:
                label += f" ({step})"
            print("  ", label, "·", info["calculations"][step])
    for stamp in dict.fromkeys(v for k, v in report["recorded"].items() if k in used):
        print(labels["lineRun"], format_time(stamp, lang))
    for field, label in (("missing", "lineMissing"), ("headers", "lineHeaders")):
        names = [title(k) for k in report[field] if k in used]
        if names:
            print(labels[label], ", ".join(names))


def editor(root, path, submitted, *, observed=None, text=None):
    if text is None:
        text = path.read_text(encoding="utf-8") if path.exists() else "{}"
    graph = pipeline.compile_graph(pipeline.parse(pipeline.render(text, submitted)))[
        "steps"
    ]
    # Unsaved target and check IDs can differ from generated YAML IDs.
    rename = {new: old for old, new in pipeline.saved_ids(submitted, graph).items()}
    steps = {
        rename.get(k, k): dict(
            s, inputs=[rename.get(d, d) for d in s.get("inputs", [])]
        )
        for k, s in graph.items()
    }
    return run(root, path, steps=steps, observed=observed, present=True)
