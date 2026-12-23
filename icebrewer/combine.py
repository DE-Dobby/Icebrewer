"""Schema operations for multi-input transforms."""

import pyarrow as pa


def wider(a, b):
    """Choose a type by schema alone. Never infer safety from sampled values."""
    if a == b or pa.types.is_null(b):
        return a
    if pa.types.is_null(a):
        return b
    for family in (
        pa.types.is_signed_integer,
        pa.types.is_unsigned_integer,
        pa.types.is_floating,
    ):
        if family(a) and family(b):
            return max((a, b), key=lambda t: t.bit_width)
    if pa.types.is_decimal(a) and pa.types.is_decimal(b) and a.scale == b.scale:
        return max((a, b), key=lambda t: t.precision)
    if a in STRINGS and b in STRINGS:
        return pa.large_string()
    return None


STRINGS = (pa.string(), pa.large_string(), pa.string_view())


def union(step, inputs):
    names = step["inputs"]
    first = inputs[names[0]]
    types = dict.fromkeys(first.column_names, pa.null())
    for name in names:
        table = inputs[name]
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
            target = wider(prior, field.type)
            if target is None:
                raise ValueError(
                    f"Union input {name} column {field.name} has type {field.type}, expected {prior}"
                )
            types[field.name] = target

    def align(table):
        return pa.table(
            {
                key: table[key].cast(dtype)
                if key in table.column_names
                else pa.nulls(len(table), type=dtype)
                for key, dtype in types.items()
            }
        )

    return pa.concat_tables([align(inputs[name]) for name in names])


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
