"""Schema operations for multi-input transforms."""

import pyarrow as pa

from . import formats


def wider(a, b, numbers=False, fields=False):
    """Choose a type by schema alone. Never infer safety from sampled values.

    Readers give one type in several forms: Iceberg reads text, binary and
    lists in their large forms and times in microseconds. Those are the same.

    ``numbers`` is for rows put below each other: a day with only whole
    numbers, or only dates, must combine with one which has fractions or times.
    The cast refuses a value the wider type cannot hold. ``fields`` is for the
    files of one pattern, whose nested objects need not have the same keys.

    Union, join keys, the files of a pattern and lineage all ask here.
    """
    if a == b or pa.types.is_null(b):
        return a
    if pa.types.is_null(a):
        return b
    if pa.types.is_dictionary(a) or pa.types.is_dictionary(b):
        return wider(plain(a), plain(b), numbers, fields)
    if pa.types.is_integer(a) and pa.types.is_integer(b):
        if pa.types.is_signed_integer(a) == pa.types.is_signed_integer(b):
            return max((a, b), key=lambda t: t.bit_width)
        signed, unsigned = (a, b) if pa.types.is_signed_integer(a) else (b, a)
        # A uint64 may not fit, which the cast finds out.
        bits = min(64, max(signed.bit_width, 2 * unsigned.bit_width))
        return {16: pa.int16(), 32: pa.int32(), 64: pa.int64()}[bits]
    if pa.types.is_floating(a) and pa.types.is_floating(b):
        return max((a, b), key=lambda t: t.bit_width)
    if pa.types.is_decimal(a) and pa.types.is_decimal(b) and a.scale == b.scale:
        return max((a, b), key=lambda t: t.precision)
    if numbers:
        for x, y in ((a, b), (b, a)):
            if pa.types.is_floating(x) and pa.types.is_integer(y):
                return pa.float64()
            if pa.types.is_date(x) and pa.types.is_timestamp(y) and not y.tz:
                return y
        if pa.types.is_decimal(a) or pa.types.is_decimal(b):
            sizes = [digits(t) for t in (a, b)]
            if not all(sizes):
                return None
            whole, scale = map(max, zip(*sizes))
            return pa.decimal128(min(38, whole + scale), scale)
    if a in STRINGS and b in STRINGS:
        return pa.large_string()
    if a in BINARIES and b in BINARIES:
        return pa.large_binary()
    if pa.types.is_date(a) and pa.types.is_date(b):
        return pa.date32()
    # With and without a time zone are different things.
    if pa.types.is_timestamp(a) and pa.types.is_timestamp(b):
        if (a.tz is None) != (b.tz is None):
            return None
        unit = max((a.unit, b.unit), key=UNITS.index)
        return pa.timestamp(unit, a.tz if a.tz == b.tz else "UTC")
    if pa.types.is_time(a) and pa.types.is_time(b):
        return pa.time64(max((a.unit, b.unit, "us"), key=UNITS.index))
    if is_list(a) and is_list(b):
        item = child(a.value_field, b.value_field, numbers, fields)
        return item and pa.large_list(item)
    if pa.types.is_struct(a) and pa.types.is_struct(b):
        if not fields:
            if [f.name for f in a] != [f.name for f in b]:
                return None
            found = [child(x, y, numbers, fields) for x, y in zip(a, b)]
            return pa.struct(found) if all(found) else None
        types = {f.name: f.type for f in a}
        for f in b:
            types[f.name] = wider(
                types.get(f.name, pa.null()), f.type, numbers, fields
            )
            if types[f.name] is None:
                return None
        return pa.struct(list(types.items()))
    if pa.types.is_map(a) and pa.types.is_map(b):
        key = wider(a.key_type, b.key_type, numbers and fields, fields)
        item = child(a.item_field, b.item_field, numbers, fields)
        return pa.map_(key, item) if key and item else None
    return None


UNITS = ("s", "ms", "us", "ns")
STRINGS = (pa.string(), pa.large_string(), pa.string_view())
BINARIES = (pa.binary(), pa.large_binary(), pa.binary_view())


def plain(t):
    return t.value_type if pa.types.is_dictionary(t) else t


def is_list(t):
    return (
        pa.types.is_list(t)
        or pa.types.is_large_list(t)
        or pa.types.is_fixed_size_list(t)
        or pa.types.is_list_view(t)
        or pa.types.is_large_list_view(t)
    )


def digits(t):
    """The digits before and after the point which hold every value, or None."""
    if pa.types.is_decimal(t):
        return t.precision - t.scale, t.scale
    if pa.types.is_integer(t):
        digits = {8: 3, 16: 5, 32: 10, 64: 19}[t.bit_width]
        return digits + (t == pa.uint64()), 0


def child(a, b, numbers, fields):
    """The field inside a list, struct or map, or None."""
    if dtype := wider(a.type, b.type, numbers, fields):
        return pa.field(a.name, dtype, a.nullable or b.nullable)


def comparable(a, b):
    """The type in which values of two columns are compared, or None."""
    a, b = plain(a), plain(b)
    for x, y in ((a, b), (b, a)):
        # Exact for every value of both.
        if x == pa.uint64() and pa.types.is_signed_integer(y):
            return pa.decimal128(20, 0)
    dtype = wider(a, b)
    if dtype == pa.string_view():
        return pa.large_string()
    if dtype == pa.binary_view():
        return pa.large_binary()
    return dtype


def join_keys(left, right, mapping):
    """Give both sides of each key one type.

    DataFusion would make floats of some pairs and equate distinct ids.
    """
    for lk, rk in mapping.items():
        a, b = left[lk].type, right[rk].type
        for name, t in ((lk, a), (rk, b)):
            if pa.types.is_nested(t):
                raise ValueError(
                    f"Key column {name} holds {t} values, which cannot be matched. "
                    "Make a column of single values in a step before"
                )
        dtype = comparable(a, b)
        if dtype is None:
            raise ValueError(
                f"Incompatible join key types {a} and {b}, column {lk} and column {rk}. "
                "Cast explicitly in SQL."
            )
        if a != dtype:
            i = left.schema.get_field_index(lk)
            left = left.set_column(i, lk, left[lk].cast(dtype))
        if b != dtype:
            i = right.schema.get_field_index(rk)
            right = right.set_column(i, rk, right[rk].cast(dtype))
    return left, right


def cast(column, dtype):
    """``column`` as ``dtype``, refusing only what a value of it cannot hold.

    Arrow asks a decimal room for every int64 unless it goes through a wider one.
    It also raises the scale of a decimal in its own width, where a long number
    wraps into another one without an error. So go through 256 bits, which hold
    every step, and let the way down refuse.
    """
    if pa.types.is_decimal(dtype):
        if pa.types.is_integer(column.type):
            column = column.cast(pa.decimal128(38, 0))
        if pa.types.is_decimal(column.type) and column.type.bit_width < 256:
            column = column.cast(pa.decimal256(76, dtype.scale))
    return column.cast(dtype, safe=True)


def does_not_fit(name, column, dtype):
    return ValueError(
        f"Union input {name} column {column} has a value which does not fit "
        f"{dtype}. Cast it in a step before the union"
    )


def as_decimal(name, column, values):
    """A float column as the decimals its text shows, no wider than they need."""
    texts = values.cast(pa.string()).to_pylist()
    found = formats.exact_numbers(texts, column)
    if not pa.types.is_decimal(found.type):
        raise does_not_fit(name, column, "decimal")
    scale = found.type.scale
    whole = max((v.as_py().adjusted() + 1 for v in found if v.is_valid), default=0)
    return found.cast(pa.decimal128(min(38, max(1, whole + scale)), scale))


def union(step, inputs):
    # A collect step which gave no batch has no column to tell. It adds nothing.
    names = [n for n in step["inputs"] if inputs[n].num_columns]
    names = names or step["inputs"][:1]
    first = inputs[names[0]]
    types = dict.fromkeys(first.column_names, pa.null())
    inputs = {name: inputs[name] for name in names}
    decimals = {
        field.name
        for table in inputs.values()
        for field in table.schema
        if pa.types.is_decimal(field.type)
    }
    for name in names:
        table = inputs[name]
        # Beside a decimal, a float stands for its shortest text.
        for i, field in enumerate(table.schema):
            if field.name in decimals and pa.types.is_floating(field.type):
                column = as_decimal(name, field.name, table.column(i))
                table = table.set_column(i, field.name, column)
        inputs[name] = table
        if not step.get("fill_missing"):
            missing = types.keys() - set(table.column_names)
            extra = set(table.column_names) - types.keys()
            if missing or extra:
                raise ValueError(
                    f"Union input {name} differs from {names[0]} "
                    f"(missing: {', '.join(sorted(missing)) or '–'}, extra: {', '.join(sorted(extra)) or '–'})"
                )
        for field in table.schema:
            prior = types.get(field.name, pa.null())
            target = wider(prior, field.type, numbers=True)
            if target is None:
                raise ValueError(
                    f"Union input {name} column {field.name} has type {field.type}, expected {prior}"
                )
            types[field.name] = target

    def align(name):
        table = inputs[name]
        columns = {}
        for key, dtype in types.items():
            if key not in table.column_names:
                columns[key] = pa.nulls(len(table), type=dtype)
                continue
            try:
                columns[key] = cast(table[key], dtype)
            except pa.ArrowInvalid as exc:
                raise does_not_fit(name, key, dtype) from exc
        return pa.table(columns)

    return pa.concat_tables([align(name) for name in names])


def pairs(key):
    if isinstance(key, str) and key.strip():
        return {key: key}
    if (
        not isinstance(key, dict)
        or not key
        or not all(
            isinstance(k, str) and k.strip() for pair in key.items() for k in pair
        )
        or len(set(key.values())) != len(key)
    ):
        raise ValueError(
            "Expected by to be a column name or a mapping of distinct left and right column names"
        )
    return dict(key)


def right_aliases(left, right, key, prefix):
    excluded = set(pairs(key).values())
    reserved = set(left) | set(right)
    aliases = {}
    for col in right:
        if col in excluded or col not in left:
            continue
        base = f"{prefix}_{col}"
        alias = base
        suffix = 2
        while alias in reserved:
            alias = f"{base}_{suffix}"
            suffix += 1
        reserved.add(alias)
        aliases[col] = alias
    return aliases
