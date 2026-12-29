"""``new_columns: add``: a table takes the columns its source has gained.

The new columns and the rows go into one commit. ``int`` also widens to ``long``
and ``float`` to ``double`` where a value needs it. Nothing else changes type,
and no column is dropped or renamed. Older rows are empty in a new column.
"""

import unicodedata

import pyarrow as pa
import pyarrow.compute as pc
from pyiceberg.catalog import Catalog
from pyiceberg.schema import Schema
from pyiceberg.table import Table
from pyiceberg.types import (
    DoubleType,
    FloatType,
    IntegerType,
    LongType,
    NestedField,
)

from . import table_step
from .i18n import strings

# What the sentence on text in another column calls a table type.
KINDS = {
    "int": "Whole",
    "long": "Whole",
    "float": "Decimal",
    "double": "Decimal",
    "decimal": "Decimal",
    "boolean": "Bool",
    "date": "Date",
    "time": "Time",
    "timestamp": "Stamp",
    "timestamptz": "Stamp",
}
WIDER = {IntegerType: LongType, FloatType: DoubleType}


def wanted(step):
    return step.get("new_columns") == "add"


def mark(written, steps):
    """``steps`` with ``_adds_columns`` on each file and database source all of
    whose tables add new columns. Its files may then differ by gained columns,
    and its raw table follows the same choice. ``written`` is the whole job."""
    above = {}
    for key, step in written.items():
        if step.get("type") != "load":
            continue
        seen, todo = set(), [key]
        while todo:
            current = todo.pop()
            if current in written and current not in seen:
                seen.add(current)
                todo.extend(written[current].get("inputs", ()))
        for current in seen:
            above.setdefault(current, []).append(wanted(step))
    chosen = {
        key
        for key, choices in above.items()
        if all(choices) and written[key].get("type") in ("file", "database")
    }
    return {
        key: dict(step, _adds_columns=True) if key in chosen else step
        for key, step in steps.items()
    }


def folded(name):
    """Two names which a person would take for one."""
    return unicodedata.normalize("NFC", name).strip().casefold()


def listed(names):
    return ", ".join(names)


def alike(names, others=()):
    """Refuse a name which differs from another only in case or outer spaces."""
    seen = {}
    for name in others:
        seen.setdefault(folded(name), name)
    for name in names:
        old = seen.setdefault(folded(name), name)
        if old != name:
            said = strings("en")["newAlike"]
            raise ValueError(said.format(new=repr(name), old=repr(old)))


def check(step, data, schema):
    """Apply the brakes to the columns a load delivers, before they are
    converted. Return the table's schema with the columns it has to widen, and
    those as (name, old type, new type)."""
    mapping = table_step.renames(step)
    skip = {*step.get("skip", ()), *step.get("_left_by_skip", ())}
    incoming = {
        mapping.get(name, name): name
        for name in data.column_names
        if name not in skip
    }
    held = {f.name: f for f in schema.fields}
    new = [name for name in incoming if name not in held]
    alike(new, held)
    gone = [name for name in held if name not in incoming and name not in skip]
    if new and gone:
        said = strings("en")["newRenamed"]
        raise ValueError(said.format(gone=listed(gone), new=listed(new)))
    spec = {**step.get("_declared", {}), **step.get("columns", {})}
    widened = {}
    for name, source in incoming.items():
        if name not in held:
            continue
        field = held[name]
        declared = spec.get(name, {}).get("type")
        values = data[source]
        if pa.types.is_dictionary(values.type):
            values = values.cast(values.type.value_type)
        kind = table_step.iceberg_name(field.field_type)
        if not declared:
            refuse_text(name, values, kind)
        wider = WIDER.get(type(field.field_type))
        if wider and needs(values, declared, str(wider())):
            widened[name] = (kind, wider())
    if not widened:
        return schema, []
    fields = [
        NestedField(
            f.field_id,
            f.name,
            widened[f.name][1] if f.name in widened else f.field_type,
            required=f.required,
            doc=f.doc,
        )
        for f in schema.fields
    ]
    result = Schema(
        *fields,
        schema_id=schema.schema_id,
        identifier_field_ids=schema.identifier_field_ids,
    )
    return result, [(n, old, str(new)) for n, (old, new) in widened.items()]


def needs(values, declared, wider):
    """Whether these values ask for the wider type of an int or float column."""
    if declared:
        return declared == wider
    if values.null_count == len(values):
        return False
    source = table_step.arrow_name(values.type)
    if source != wider:
        return False
    if wider == "long":
        found = pc.min_max(values).as_py()
        return found["min"] < -(2**31) or found["max"] >= 2**31
    return table_step.proven(values, source, pa.float32()) is None


def refuse_text(name, values, kind):
    """Say in plain words that text arrived where the table holds something else.

    A column with a type under ``columns:`` is converted and refused there."""
    said = KINDS.get(kind.split("(")[0])
    text = (
        pa.types.is_string(values.type)
        or pa.types.is_large_string(values.type)
        or pa.types.is_string_view(values.type)
    )
    if not said or not text or values.null_count == len(values):
        return
    convert = table_step.converter("string", kind)
    example = None
    for scalar in values:
        if not scalar.is_valid:
            continue
        example = example or scalar
        try:
            convert(scalar.as_py())
        except (ValueError, TypeError, ArithmeticError, KeyError):
            example = scalar
            break
    raise ValueError(
        strings("en")["newText"].format(
            column=name,
            kind=strings("en")["newKind" + said],
            example=strings("en")["newExample"].format(
                value=table_step.shown(example)
            ),
        )
    )


def split(data, schema):
    """``data`` without the new columns which have no type yet, the new columns
    it keeps and the ones left out. ``data`` is converted already."""
    held = set(schema.column_names)
    new = [name for name in data.column_names if name not in held]
    empty = [n for n in new if pa.types.is_null(data.schema.field(n).type)]
    if empty:
        data = data.drop_columns(empty)
    return data, [n for n in new if n not in empty], empty


def evolve(table, tx, data, added, widened):
    """Stage the schema change in ``tx``. Return the table as it will be, to
    plan the rows against it. Nothing is published here."""
    fields = Catalog._convert_schema_if_needed(
        pa.schema([pa.field(n, data.schema.field(n).type) for n in added])
    ).fields
    partitions = {field.name for field in table.spec().fields}
    if clash := [name for name in added if name in partitions]:
        raise ValueError(strings("en")["newPartition"].format(name=listed(clash)))
    with tx.update_schema() as update:
        for name, _, new in widened:
            kind = LongType() if new == "long" else DoubleType()
            update.update_column((name,), field_type=kind)
        for field in fields:
            update.add_column((field.name,), field.field_type, required=False)
    return Table(
        table.name(),
        tx.table_metadata,
        table.metadata_location,
        table.io,
        table.catalog,
    )


def report(change, table, data, after, inserted):
    """What a preview says of the schema change. ``after`` is how many rows the
    table will have, ``inserted`` how many of them the load brings or rewrites."""
    added, widened, empty = change
    result = {}
    if added:
        fields = {f.name: f.field_type for f in table.schema().fields}
        result["new_columns"] = [
            dict(name=n, type=table_step.iceberg_name(fields[n])) for n in added
        ]
        result["empty_rows"] = max(after - inserted, 0)
    if widened:
        result["widened_columns"] = [
            dict(column=n, before=old, after=new) for n, old, new in widened
        ]
    if empty:
        result["empty_columns"] = empty
    return result


def align(batches, previous, labels, reader):
    """Give the files of one source the same columns, where they differ only by
    columns which some have gained. ``previous`` are the schemas of the files
    loaded before. Return the batches, and ``reader`` which reads them alike."""
    before = list(dict.fromkeys(n for schema in previous for n in schema.names))
    names = [batch.column_names for batch in batches]
    if not batches or all(n == (before or names[0]) for n in names):
        return batches, reader
    for found, label in zip(names, labels):
        lacking = [n for n in before if n not in found]
        if lacking:
            if extra := [n for n in found if n not in before]:
                raise ValueError(
                    f"{label}: "
                    + strings("en")["newRenamed"].format(
                        gone=listed(lacking), new=listed(extra)
                    )
                )
            raise ValueError(
                f"{label}: Columns differ from previously loaded files: {found}"
            )
    # Each file must hold every column of every file with fewer columns.
    ordered = sorted(zip(names, labels), key=lambda item: len(item[0]))
    for (small, _), (large, label) in zip(ordered, ordered[1:]):
        if lacking := [n for n in small if n not in large]:
            raise ValueError(
                f"{label}: "
                + strings("en")["newRenamed"].format(
                    gone=listed(lacking),
                    new=listed([n for n in large if n not in small]),
                )
            )
    order = list(dict.fromkeys([*before, *(n for found in names for n in found)]))
    alike(order)

    def pad(batch):
        for name in order:
            if name not in batch.column_names:
                batch = batch.append_column(name, pa.nulls(len(batch)))
        return batch.select(order)

    def read(*args, **kwargs):
        return pad(reader(*args, **kwargs))

    return [pad(batch) for batch in batches], read
