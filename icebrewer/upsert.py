"""Plan the same key match for preview and staged copy-on-write."""

import math
from contextlib import suppress
import re
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from io import StringIO

import pyarrow as pa
import pyarrow.compute as pc

from pyiceberg.catalog import Catalog
from pyiceberg.exceptions import ResolveError
from pyiceberg.expressions import (
    AlwaysTrue,
    And,
    GreaterThanOrEqual,
    LessThanOrEqual,
)
from pyiceberg.schema import Schema, promote
from pyiceberg.io.pyarrow import (
    ArrowScan,
    _check_pyarrow_schema_compatible,
    _dataframe_to_data_files,
    pyarrow_to_schema,
    schema_to_pyarrow,
)

from . import datafusion_session, memory, table_step, unread
from .integrity import normalized


def keys(step):
    key = step.get("key")
    columns = [key] if isinstance(key, str) else key
    if (
        not isinstance(columns, list)
        or not columns
        or any(not isinstance(c, str) or not c.strip() for c in columns)
        or len(set(columns)) != len(columns)
    ):
        raise ValueError("Upsert requires one key or a list of distinct key columns")
    if "replace_by" in step and step["replace_by"] not in columns:
        raise ValueError("replace_by must be one of the upsert key columns")
    return columns


def brake(step):
    """The share of the groups which remove_missing may remove, None for any."""
    value = step["remove_missing"]
    if isinstance(value, bool):
        return None
    found = isinstance(value, str) and re.fullmatch(r"([0-9]+(\.[0-9]+)?) ?%", value)
    if not found or Fraction(found[1]) > 100:
        raise ValueError(
            "remove_missing must be true, false or a share from 0% to 100%, "
            "such as 20%"
        )
    return Fraction(found[1]) / 100


def check_removal(step, old, incoming, columns, stale, kept=()):
    """Stop when the input looks too incomplete to remove what it lacks."""
    target = step.get("table")
    if not len(incoming):
        raise ValueError(
            f"The input of {target} has no rows, which remove_missing never accepts. "
            "Check the input of the job. Nothing was changed"
        )
    share = brake(step)
    if share is None or not stale:
        return
    if group := step.get("replace_by"):
        values = normalized(old[group])
        held = pc.unique(values)
        lost = held.filter(
            pc.invert(pc.is_in(held, value_set=normalized(incoming[group])))
        )
        if kept:
            # A document which cannot be read is still there.
            here = values.take(pa.array(sorted(kept), pa.int64()))
            lost = lost.filter(pc.invert(pc.is_in(lost, value_set=here)))
        total, gone = len(held), len(lost)
    else:
        total, gone = len(old), len(stale)
    may = math.floor(share * total)
    # One may always go where that leaves something, as in a folder of three.
    if not may and share and total > 1:
        may = 1
    if gone <= may:
        return
    # A path says more about a document than its hashed ID.
    path = table_step.renames(step).get("path", "path")
    named = [path] if path in old.column_names else ([group] if group else columns)
    if group:
        rows = pc.index_in(lost, value_set=values).to_pylist()
    else:
        rows = sorted(stale)
    examples = old.select(named).take(pa.array(rows, pa.int64())).to_pylist()
    # A document has many rows but one name.
    every = list(dict.fromkeys(" ".join(str(v) for v in r.values()) for r in examples))
    names = every[:5]
    listed = ", ".join(names) + (", …" if len(every) > 5 else "")
    error = ValueError(
        f"remove_missing would remove {gone} of {total} values of "
        f"{group or ', '.join(columns)} from {target}, "
        f"more than {step['remove_missing']}: {listed}. "
        "Nothing was changed. If they are really gone, raise the share or set "
        "remove_missing: true for one run"
    )
    # The editor shows these beside the message.
    error.missing = dict(
        total=total, count=gone, limit=str(step["remove_missing"]), names=names
    )
    raise error


def validate_keys(data, columns, side):
    missing = set(columns) - set(data.column_names)
    if missing:
        raise ValueError(
            f"Unknown key {', '.join(sorted(missing))} in {side} available {', '.join(data.column_names)}"
        )
    if any(pa.types.is_nested(data[c].type) for c in columns):
        raise ValueError("Upsert keys must be scalar columns")
    fields = {f"k{i}": normalized(data[c]) for i, c in enumerate(columns)}
    frame = pa.table(fields)
    if any(a.null_count for a in fields.values()):
        bad = ", ".join(c for c in columns if data[c].null_count)
        raise ValueError(
            f"Null key in {side} column {bad}. Supply a value for every key"
        )
    return frame


def index(data, columns, side):
    frame = validate_keys(data, columns, side)
    freq = frame.group_by(frame.column_names).aggregate([([], "count_all")])
    if len(freq) != len(frame):
        sample = freq.filter(pc.greater(freq["count_all"], 1)).slice(0, 3)
        raise ValueError(
            f"Duplicate key: {side} {sample.select(frame.column_names).rename_columns(columns).to_pylist()}"
        )
    return frame.append_column(side, pa.array(range(len(frame)), type=pa.int64()))


def surplus(data, columns):
    """How many rows share their key with a row before them."""
    frame = validate_keys(data, columns, "incoming")
    return len(frame) - len(frame.group_by(frame.column_names).aggregate([]))


def same(a, b):
    if (
        isinstance(a, float)
        and isinstance(b, float)
        and math.isnan(a)
        and math.isnan(b)
    ):
        return True
    if isinstance(a, float) and isinstance(b, float) and a == b == 0:
        return math.copysign(1, a) == math.copysign(1, b)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, (tuple, list)) and isinstance(b, (tuple, list)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def drop_dead_manifests(op):
    """A rewrite in PyIceberg 0.12 carries manifests which hold no file any more,
    so that they grow with every run. Leave them out."""
    inner = op._existing_manifests

    def alive():
        return [m for m in inner() if m.added_files_count or m.existing_files_count]

    op._existing_manifests = alive


@dataclass
class Plan:
    full: pa.Table
    write: pa.Table
    remove: list
    counts: dict
    changes: list
    documents: dict | None = None
    rewrite: bool = False  # Leave dead manifests behind, for a collect step.

    def stage(self, table, tx, branch, props):
        if not self.remove:
            tx.append(
                table_step.arrange(tx.table_metadata, self.write),
                branch=branch,
                snapshot_properties=props,
            )
            return
        # The 0.12 public overwrite filter would expand every composite key
        # into a disjunction. Use PyIceberg's partition-aware file writer.
        with tx.update_snapshot(
            branch=branch, snapshot_properties=props
        ).overwrite() as op:
            if self.rewrite:
                drop_dead_manifests(op)
            for file in self.remove:
                op.delete_data_file(file)
            # Removing whole files may leave nothing to write.
            if len(self.write):
                for file in _dataframe_to_data_files(
                    table_metadata=tx.table_metadata,
                    io=table.io,
                    df=table_step.arrange(tx.table_metadata, self.write),
                    write_uuid=op.commit_uuid,
                ):
                    op.append_data_file(file)


def unnumbered(field_type):
    """A nested type without the field IDs, which mean nothing to a reader."""
    return re.sub(r"(?<=<)-?\d+: |(?<=, )-?\d+: ", "", str(field_type))


def compatible(schema, incoming):
    """The answer of ``check_types``, without the table PyIceberg prints."""
    from pyiceberg.schema import _SchemaCompatibilityVisitor, pre_order_visit
    from rich.console import Console

    provided = pyarrow_to_schema(incoming, name_mapping=schema.name_mapping)
    visitor = _SchemaCompatibilityVisitor(provided)
    visitor.console = Console(record=True, file=StringIO())
    try:
        pre_order_visit(schema, visitor)
    except ValueError:
        return False
    return True


def check_types(schema, incoming, **options):
    """Use Iceberg's compatibility rules, but identify the fields without Rich output."""
    try:
        _check_pyarrow_schema_compatible(schema, incoming, **options)
    except ValueError as exc:
        dest = schema_to_pyarrow(schema, include_field_ids=False)
        missing = sorted(set(dest.names) - set(incoming.names))
        extra = sorted(set(incoming.names) - set(dest.names))
        if missing or extra:
            differs = ValueError(
                f"Source columns differ: missing {missing}, new {extra}"
            )
            # As values, so that nothing reads the names back out of the words.
            differs.columns_differ = dict(missing=missing, new=extra)
            raise differs from exc
        if "Mismatch in fields" not in str(exc):
            raise
        # Converted Arrow fields can all have the same temporary Iceberg ID.
        source = {f.name: f for f in Catalog._convert_schema_if_needed(incoming).fields}
        differences = []
        for field in schema.fields:
            other = source[field.name]
            if field.required and not other.required:
                differences.append(f"Required column {field.name} is nullable")
            if field.field_type == other.field_type:
                continue
            # A struct or list differs by its temporary IDs alone. Ask about
            # this column, not about the whole table.
            try:
                _check_pyarrow_schema_compatible(
                    Schema(field),
                    pa.schema([incoming.field(field.name)]),
                    **options,
                )
                continue
            except ValueError:
                pass
            try:
                promote(other.field_type, field.field_type)
            except ResolveError:
                if (
                    str(field.field_type) in ("int", "long")
                    and str(other.field_type) == "string"
                ):
                    differences.append(
                        f"Type mismatch for {field.name}: the target is an integer. "
                        f"To preserve text or leading zeros, use a new table with {field.name} as text"
                    )
                    continue
                differences.append(
                    f"Type mismatch for {field.name} expected "
                    f"{unnumbered(field.field_type)} incoming "
                    f"{unnumbered(other.field_type)}"
                )
        if not differences:
            raise
        raise ValueError("; ".join(differences)) from exc


def candidates(table, step, incoming):
    """The files which hold a key of the incoming rows. Only the key columns of
    a file whose bounds may hold one are read."""
    if not table or not table.current_snapshot() or not len(incoming):
        return []
    columns = list(keys(step))
    schema = table.schema()
    wanted = schema_to_pyarrow(
        schema.select(*columns), include_field_ids=False
    )
    found = incoming.select(wanted.names).cast(wanted)
    expression = AlwaysTrue()
    for name in columns:
        try:
            bounds = pc.min_max(found[name]).as_py()
            low, high = bounds["min"], bounds["max"]
            low, high = (
                v.isoformat() if isinstance(v, date) else v for v in (low, high)
            )
            expression = And(
                expression,
                And(GreaterThanOrEqual(name, low), LessThanOrEqual(name, high)),
            )
        except Exception:  # noqa: BLE001 - no range: the file is read instead
            pass
    reader = ArrowScan(table.metadata, table.io, schema.select(*columns), AlwaysTrue())
    matching = []
    for task in table.scan(row_filter=expression).plan_files():
        memory.check(extra_bytes=task.file.file_size_in_bytes)
        held = reader.to_table([task]).cast(wanted)
        try:
            if not len(held.join(found, keys=wanted.names, join_type="left semi")):
                continue
        except pa.ArrowException:
            pass  # A type Arrow cannot join: read the whole file.
        matching.append(task)
    return matching


def plan(table, step, incoming, tasks=None):
    """``tasks`` limits the files of the table which are read and rewritten."""
    columns = keys(step)
    # Report all-null keys before Iceberg rejects an untyped null column.
    validate_keys(incoming, columns, "incoming")
    schema = (
        table.schema() if table else Catalog._convert_schema_if_needed(incoming.schema)
    )
    dest = schema_to_pyarrow(schema, include_field_ids=False)
    missing = set(dest.names) - set(incoming.column_names)
    extra = set(incoming.column_names) - set(dest.names)
    if missing or extra:
        raise ValueError(
            f"Upsert columns differ: missing {sorted(missing)}, new {sorted(extra)}"
        )
    if table:
        check_types(
            schema, incoming.schema, format_version=table.metadata.format_version
        )
    incoming = incoming.select(dest.names).cast(dest)
    try:
        fresh = index(incoming, columns, "incoming")
    except ValueError as e:
        if str(e).startswith("Duplicate key"):
            # What the editor says beside the message: the rows which keeping one
            # per key would drop, and whether the table has the same trouble,
            # which no step before it can repair.
            held = False
            if table and table.current_snapshot():
                with suppress(Exception):
                    held = surplus(table.scan(selected_fields=tuple(columns)).to_arrow(), columns) > 0
            e.duplicate = dict(extra=surplus(incoming, columns), table=held)
        raise
    parts = []
    views = set()
    if table and table.current_snapshot():
        scan = ArrowScan(table.metadata, table.io, schema, AlwaysTrue())
        for task in table.scan().plan_files() if tasks is None else tasks:
            memory.check(extra_bytes=task.file.file_size_in_bytes)
            part = scan.to_table([task])
            views.update(
                field.name
                for field in part.schema
                if pa.types.is_string_view(field.type)
            )
            parts.append((task.file, part.cast(dest)))
    old = pa.concat_tables([part for _, part in parts]) if parts else dest.empty_table()
    try:
        existing = index(old, columns, "existing")
    except ValueError as e:
        if str(e).startswith("Duplicate key"):
            e.duplicate = dict(extra=0, table=True)
        raise
    matches = {}
    if len(old) and len(incoming):
        # Our own key matching, not the user's engine: see compare.matched.
        ctx = datafusion_session.session()
        ctx.register_record_batches("src", [fresh.to_batches()])
        ctx.register_record_batches("dst", [existing.to_batches()])
        on = " AND ".join(f"src.k{i} = dst.k{i}" for i in range(len(columns)))
        hits = datafusion_session.collect(
            ctx.sql(f"SELECT incoming, existing FROM src JOIN dst ON {on}")
        )
        # Two lists of boxed integers plus the matching dictionary.
        memory.check(extra_bytes=100 * len(hits))
        matches = dict(zip(hits["incoming"].to_pylist(), hits["existing"].to_pylist()))

    # Compare only matched rows, including nested nulls and NaNs. Keep
    # untouched rows in their original files whenever possible.
    changed = []
    remove_rows = set()
    examples = []
    for start in range(0, len(incoming), 4096):
        memory.check()
        batch = incoming.slice(start, 4096).to_pylist(maps_as_pydicts="strict")
        before = old.take(
            pa.array(
                [matches.get(i) for i in range(start, start + len(batch))],
                type=pa.int64(),
            )
        ).to_pylist(maps_as_pydicts="strict")
        for i, (a, b) in enumerate(zip(before, batch), start):
            if i in matches:
                if same(a, b):
                    continue
                remove_rows.add(matches[i])
            changed.append(i)
            if len(examples) < 5:
                examples.append({"before": a if i in matches else None, "after": b})

    updated = len(remove_rows)
    stale = set()
    group = step.get("replace_by")
    kept = unread.protected(step, old, incoming)
    if step.get("remove_missing"):
        memory.check(extra_bytes=100 * len(old))
        stale = set(range(len(old))).difference(matches.values(), kept)
        check_removal(step, old, incoming, columns, stale, kept)
    elif group:
        # The key includes the group. Identify obsolete pieces separately
        # from updates.
        selected = pc.is_in(
            normalized(old[group]), value_set=normalized(incoming[group])
        )
        stale = set(pc.indices_nonzero(selected).to_pylist()).difference(
            matches.values(), kept
        )
    documents = None
    if group:
        documents = unread.states(step, old, incoming, changed, stale)
        # Replace every piece of each changed document.
        touched = pa.concat_arrays(
            [
                normalized(incoming[group])
                .take(pa.array(changed, type=pa.int64()))
                .combine_chunks(),
                normalized(old[group])
                .take(pa.array(sorted(stale), type=pa.int64()))
                .combine_chunks(),
            ]
        )
        remove_rows = set(
            pc.indices_nonzero(
                pc.is_in(normalized(old[group]), value_set=touched)
            ).to_pylist()
        ).difference(kept)
        changed = pc.indices_nonzero(
            pc.is_in(normalized(incoming[group]), value_set=touched)
        ).to_pylist()
    else:
        remove_rows |= stale
    for i in sorted(stale)[: 5 - len(examples)]:
        examples.append({"before": old.slice(i, 1).to_pylist()[0], "after": None})

    remove = []
    rewrite = []
    untouched = []
    offset = 0
    removed = sorted(remove_rows)
    for file, part in parts:
        lo, hi = offset, offset + len(part)
        offset = hi
        start = bisect_left(removed, lo)
        stop = bisect_left(removed, hi, start)
        if stop > start:
            positions = pc.is_in(
                pa.array(range(lo, hi), type=pa.int64()),
                value_set=pa.array(removed[start:stop], type=pa.int64()),
            )
            remove.append(file)
            rewrite.append(part.filter(pc.invert(positions)))
        else:
            untouched.append(part)
    rewrite.append(incoming.take(pa.array(changed, type=pa.int64())))
    write = pa.concat_tables(rewrite)
    counts = {
        "inserted": len(incoming) - len(matches),
        "updated": updated,
        "unchanged": len(matches) - updated,
        "deleted": len(stale),
    }
    full = pa.concat_tables([*untouched, write])
    # A pre-existing CAST AS VARCHAR may have stored string_view. Match
    # surviving files until a full replacement normalizes the representation.
    if untouched and views:
        for name in views:
            i = write.schema.get_field_index(name)
            write = write.set_column(
                i,
                write.field(i).with_type(pa.string_view()),
                write.column(i).cast(pa.string_view()),
            )
    return Plan(full, write, remove, counts, examples, documents)
