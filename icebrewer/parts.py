"""Combine the files of one pattern the way their rows would read as one file.

Numbers widen and timestamps take the finest unit, but no value changes. A column
which has only missing values in one file takes the type of the others."""

import pyarrow as pa

from . import formats, memory
from .combine import cast, wider

# The files of one pattern read as the rows of one file would.
ROWS = dict(numbers=True, fields=True)


def differs(name, first, one, other, two):
    return ValueError(
        f"Column {name} is {one} in {first} and {two} in {other}. "
        "Use one type for it in every file"
    )


def missing_words(batches):
    """NA or NULL alone in a CSV part is text there. Beside the numbers or dates
    of another part it marks a missing value, as it would in one file."""
    for i, name in enumerate(batches[0].column_names):
        types = [batch.column(i).type for batch in batches]
        if all(pa.types.is_string(t) or pa.types.is_null(t) for t in types):
            continue
        for j, batch in enumerate(batches):
            column = batch.column(i)
            if pa.types.is_string(column.type) and formats.only_missing(column):
                batches[j] = batch.set_column(
                    i, pa.field(name, pa.null()), pa.nulls(len(batch))
                )


def schema(schemas, labels):
    """The schema of typed files read together, before any row is read."""
    names = schemas[0].names
    fields = []
    for name in names:
        dtype, first = schemas[0].field(name).type, labels[0]
        for found, label in zip(schemas[1:], labels[1:]):
            other = found.field(name).type
            merged = wider(dtype, other, **ROWS)
            if merged is None:
                raise differs(name, first, dtype, label, other)
            dtype = merged
        fields.append(pa.field(name, dtype))
    return pa.schema(fields)


def combine(batches, paths):
    """Cast the parts, which have the same columns, to common types."""
    if len(batches) == 1:
        return batches
    for i, name in enumerate(batches[0].column_names):
        columns = [batch.column(i) for batch in batches]
        given = [column.type for column in columns]
        present = [j for j, c in enumerate(columns) if c.null_count < len(c)]
        if not present:
            # Nothing to lose. Keep a type which one of the files declares.
            present = [
                j for j, c in enumerate(columns) if not pa.types.is_null(c.type)
            ][:1]
            if not present:
                continue
        types = {j: columns[j].type for j in present}
        if any(pa.types.is_decimal(t) for t in types.values()):
            # A float stands for its shortest text, as in a file with both.
            for j, dtype in types.items():
                if pa.types.is_floating(dtype):
                    tokens = columns[j].cast(pa.string()).to_pylist()
                    columns[j] = formats.exact_numbers(tokens, name, required=True)
                    types[j] = columns[j].type
        target = types[present[0]]
        for j in present[1:]:
            merged = wider(target, types[j], **ROWS)
            if merged is None:
                first = next(
                    k for k in present if wider(types[k], types[j], **ROWS) is None
                )
                raise differs(
                    name, paths[first], types[first], paths[j], types[j]
                )
            target = merged
        for j, column in enumerate(columns):
            if column.type != target:
                memory.check()
                if column.null_count == len(column):
                    column = pa.nulls(len(column), target)
                else:
                    try:
                        column = cast(column, target)
                    except (pa.ArrowInvalid, pa.ArrowNotImplementedError):
                        raise ValueError(
                            f"Column {name} in {paths[j]} has values which "
                            f"{target} cannot hold exactly. Use one type for it "
                            "in every file"
                        ) from None
            elif given[j] == target:
                continue
            batches[j] = batches[j].set_column(i, pa.field(name, target), column)
    return batches
