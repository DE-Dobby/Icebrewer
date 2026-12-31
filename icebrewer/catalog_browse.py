"""What the table step's finder shows: names, one table's metadata, and the
columns the step before a target delivers. No table data is read for the first two."""

import threading
from contextvars import copy_context
from decimal import Decimal

import pyarrow as pa

from .arrow_values import readable
from . import (
    connections,
    files,
    memory,
    preview,
    step_input,
    storage,
    table_step,
    vectors,
)
from . import run_date
from .i18n import strings
from .pipeline import compile_graph, parse, render

SCHEMA_LIMIT = 200
TABLE_LIMIT = 2000
TIMEOUT = 20
_slots = threading.BoundedSemaphore(4)


def bounded(fn):
    """A catalog that hangs must not hold the request, or pile up threads."""
    if not _slots.acquire(blocking=False):
        raise ValueError(strings("en")["catalogSlow"])
    outcome = {}

    def work():
        try:
            outcome["value"] = fn()
        except Exception as exc:  # noqa: BLE001 - never show catalog text
            outcome["error"] = exc
        finally:
            _slots.release()

    thread = threading.Thread(target=copy_context().run, args=(work,), daemon=True)
    thread.start()
    thread.join(TIMEOUT)
    if thread.is_alive():
        raise ValueError(strings("en")["catalogSlow"])
    if error := outcome.get("error"):
        from pyiceberg.exceptions import NoSuchTableError

        key = (
            "catalogNoTable"
            if isinstance(error, NoSuchTableError)
            else "catalogUnavailable"
        )
        raise ValueError(strings("en")[key]) from None
    return outcome["value"]


def guarded(root, steps, run):
    """Run a preview for the editor, with the catalog's short message if it is down."""
    if connections.catalog(root) != "local":
        names = []
        for step in steps.values():
            if step.get("type") in ("load", "iceberg"):
                try:
                    names.append(storage.name(step.get("table")))
                except (ValueError, TypeError, AttributeError):
                    pass  # An unfinished name is reported by the preview.

        def reach():
            cat = preview.readonly(root)
            for name in names:
                if cat.table_exists(name):
                    cat.load_table(name)

        # The same short messages as the table list.
        bounded(reach)
    return run()


def selectable(namespace, table="x"):
    try:
        storage.name(f"{namespace}.{table}")
        return True
    except ValueError:
        return False


def tables(root):
    def read():
        from pyiceberg.exceptions import ForbiddenError

        result = dict(
            catalog=connections.catalog(root), schemas=[], tables=[], capped=False
        )
        cat = preview.readonly(root)
        if cat is None:
            return result
        found = list(cat.list_namespaces())
        # REST lists one level. Show the children too, without walking deeper.
        for parent in found[:SCHEMA_LIMIT]:
            if len(parent) == 1:
                try:
                    found.extend(n for n in cat.list_namespaces(parent) if n != parent)
                except Exception:  # noqa: BLE001 - optional on some catalogs
                    pass
        names = sorted({".".join(n) for n in found if n})
        result["capped"] = len(names) > SCHEMA_LIMIT
        for name in names[:SCHEMA_LIMIT]:
            usable = selectable(name)
            entry = dict(name=name, tables=0, selectable=usable)
            if not usable:
                result["schemas"].append(entry)
                continue
            try:
                found = cat.list_tables(name)
            except ForbiddenError:
                continue  # Not one this user may look into. Show the others.
            result["schemas"].append(entry)
            listed = sorted(
                item[-1] for item in found if ".".join(item[:-1]) == name
            )
            entry["tables"] = len(listed)
            room = TABLE_LIMIT - len(result["tables"])
            result["capped"] |= len(listed) > room
            result["tables"].extend(
                dict(schema=name, name=t, selectable=selectable(name, t))
                for t in listed[: max(0, room)]
            )
        return result

    return bounded(read)


def describe(table):
    schema = table.schema()

    def column(source_id):
        return schema.find_column_name(source_id) or f"#{source_id}"

    partition = []
    for field in table.spec().fields:
        kind = str(field.transform)
        if kind == "void":
            continue
        name = column(field.source_id)
        partition.append(name if kind == "identity" else f"{kind}({name})")
    order = []
    for field in table.sort_order().fields:
        name = column(field.source_id)
        kind = str(field.transform)
        if kind != "identity":
            name = f"{kind}({name})"
        order.append(name + (" desc" if field.direction.value == "desc" else ""))
    snapshot = table.current_snapshot()
    return dict(
        columns=[
            dict(
                name=f.name,
                type=table_step.iceberg_name(f.field_type),
                required=f.required,
            )
            for f in schema.fields
        ],
        partition=partition,
        sort=order,
        rows=storage.stored_rows(snapshot) if snapshot else 0,
        updated=snapshot.timestamp_ms if snapshot else None,
        format=f"Iceberg v{table.format_version}",
    )


def table(root, name):
    # Two parts of 255 bytes and a dot. Do not repeat a longer value back.
    if isinstance(name, str) and len(name) > 511:
        raise ValueError("Table name is too long")
    name = storage.name(name)

    def read():
        cat = preview.readonly(root)
        if cat is None:
            from pyiceberg.exceptions import NoSuchTableError

            raise NoSuchTableError(name)
        return describe(cat.load_table(name))

    return bounded(read)


def text(value, limit=80):
    """A value as every panel of the editor shows it. NULL stays null."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, bytes):
        value = value[:32].hex()
    elif isinstance(value, Decimal):
        value = format(value, "f")
    elif hasattr(value, "isoformat"):
        value = value.isoformat()
    value = str(value)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def example(column):
    for chunk in readable(column).chunks:
        if chunk.null_count == len(chunk):
            continue
        for value in chunk:
            if value.is_valid:
                return text(value.as_py())
    return None


def table_fields(root, name):
    """The columns of the table a step loads, if there is one."""
    cat = preview.readonly(root)
    try:
        if not name or not cat or not cat.table_exists(storage.name(name)):
            return ()
    except ValueError:
        return ()  # An unfinished name, which the panel says itself.
    return cat.load_table(name).schema().fields


def incoming(root, base, steps, target, load_code=False):
    """Evaluate only what feeds one load step, as Preview would. ``load_code``
    says that the person asked, so that Python steps among them run."""
    if not isinstance(steps, dict) or target not in steps:
        raise ValueError("Unknown target step")
    load = steps[target]
    if load.get("type") != "load" or len(load.get("inputs", [])) != 1:
        raise ValueError("Connect one step to the table")
    source = load["inputs"][0]
    if source in steps and steps[source].get("type") == "check":
        source = steps[source]["inputs"][0]
    needed = files.ancestors(steps, source)
    # The code of a Python step does not run by merely opening the table's panel.
    if not load_code and any(
        steps[k].get("type") in ("python", "collect") and steps[k].get("code")
        for k in needed
    ):
        return dict(columns=[], deferred=True)
    subset = {k: dict(s) for k, s in steps.items() if k in needed}
    doc = run_date.inherit(compile_graph(parse(render("{}", subset))))

    def read():
        with connections.project(root), memory.monitor(root):
            data = {}
            # Files are read as a run of the whole job would read them.
            hints = step_input.job_hints(root, steps)
            report = preview.verify(doc, base, root, keep=data, hints=hints)
            if source not in data:
                raise ValueError(
                    report["errors"][0] if report["errors"] else "Preview failed"
                )
            value = data[source]
            columns = [
                dict(
                    name=field.name,
                    type=table_step.arrow_name(field.type),
                    example=example(value.column(i)),
                )
                for i, field in enumerate(value.schema)
            ]
            if fields := table_fields(root, load.get("table")):
                # The panel does not judge types by a rule of its own.
                for i, column in enumerate(columns):
                    values = value.column(i)
                    # A preview computes no vectors. A run has them.
                    embedded = "vector_model" in value.column_names
                    if embedded and column["name"] == "vector":
                        if values.null_count == len(values):
                            values = pa.chunked_array([pa.array([[0.0]], vectors.TYPE)])
                    found = {f.name: table_step.takes(values, f) for f in fields}
                    column["into"] = [k for k, v in found.items() if v[0]]
                    column["converted"] = [k for k, v in found.items() if v[1]]
            return dict(columns=columns)

    with connections.project(root):
        return guarded(root, {**subset, target: load}, read)
