"""Plan the same key match for preview and staged copy-on-write."""

import math
import re
from bisect import bisect_left
from dataclasses import dataclass
from io import StringIO

import pyarrow as pa
import pyarrow.compute as pc

from pyiceberg.catalog import Catalog
from pyiceberg.exceptions import ResolveError
from pyiceberg.expressions import AlwaysTrue
from pyiceberg.schema import Schema, promote
from pyiceberg.io.pyarrow import (
    ArrowScan,
    _check_pyarrow_schema_compatible,
    _dataframe_to_data_files,
    pyarrow_to_schema,
    schema_to_pyarrow,
)

from . import memory, table_step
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
            f"Null key in {side} column {bad} (None). Supply a value for every key"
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


@dataclass
class Plan:
    full: pa.Table
    write: pa.Table
    remove: list
    counts: dict
    changes: list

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
            for file in self.remove:
                op.delete_data_file(file)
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
            raise ValueError(
                f"Source columns differ: missing {missing}, new {extra}"
            ) from exc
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


def plan(table, step, incoming):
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
    fresh = index(incoming, columns, "incoming")
    parts = []
    views = set()
    if table and table.current_snapshot():
        scan = ArrowScan(table.metadata, table.io, schema, AlwaysTrue())
        for task in table.scan().plan_files():
            memory.check(extra_bytes=task.file.file_size_in_bytes)
            part = scan.to_table([task])
            views.update(
                field.name
                for field in part.schema
                if pa.types.is_string_view(field.type)
            )
            parts.append((task.file, part.cast(dest)))
    old = pa.concat_tables([part for _, part in parts]) if parts else dest.empty_table()
    existing = index(old, columns, "existing")
    matches = {}
    if len(old) and len(incoming):
        ctx = memory.session()
        ctx.register_record_batches("src", [fresh.to_batches()])
        ctx.register_record_batches("dst", [existing.to_batches()])
        on = " AND ".join(f"src.k{i} = dst.k{i}" for i in range(len(columns)))
        hits = memory.collect(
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
    if group := step.get("replace_by"):
        # The key includes the group. Identify obsolete pieces separately
        # from updates, then replace every piece of each changed document.
        selected = pc.is_in(
            normalized(old[group]), value_set=normalized(incoming[group])
        )
        stale = set(pc.indices_nonzero(selected).to_pylist()).difference(
            matches.values()
        )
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
        remove_rows = pc.indices_nonzero(
            pc.is_in(normalized(old[group]), value_set=touched)
        ).to_pylist()
        changed = pc.indices_nonzero(
            pc.is_in(normalized(incoming[group]), value_set=touched)
        ).to_pylist()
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
    return Plan(full, write, remove, counts, examples)
