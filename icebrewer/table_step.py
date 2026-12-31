"""The table step: column choices and the options of a table being created.

A load step keeps the optional YAML keys as ``columns``, ``skip`` and
``table_options``. A step without them is left exactly as it was.
"""

import math
import re
import struct
from datetime import date, datetime, time, timezone
from decimal import Decimal

import pyarrow as pa
import pyarrow.compute as pc

from . import combine, memory
from .i18n import strings

TYPES = (
    "boolean",
    "int",
    "long",
    "float",
    "double",
    "date",
    "timestamp",
    "timestamptz",
    "time",
    "string",
    "binary",
)
CODECS = ("zstd", "snappy", "gzip", "lz4", "none")
TRANSFORMS = ("year", "month", "day", "hour")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def decimal_type(text):
    """Return (precision, scale) for decimal(p,s), otherwise None."""
    match = isinstance(text, str) and re.fullmatch(
        r"decimal\(\s*([0-9]{1,2})\s*,\s*([0-9]{1,2})\s*\)", text
    )
    if not match:
        return None
    precision, scale = int(match[1]), int(match[2])
    require(
        1 <= precision <= 38 and scale <= precision,
        f"Invalid type {text}. Use decimal(p,s) with p from 1 to 38 and s at most p",
    )
    return precision, scale


def type_text(value):
    require(isinstance(value, str), "Expected a column type as text")
    if decimal := decimal_type(value):
        return "decimal({},{})".format(*decimal)
    require(
        value in TYPES,
        f"Unknown type {value}. Use one of {', '.join(TYPES)} or decimal(p,s)",
    )
    return value


def name_list(value, label):
    require(
        isinstance(value, list)
        and value
        and all(isinstance(v, str) and v.strip() for v in value),
        f"Expected a list of column names for {label}",
    )
    return [str(v) for v in value]


def partition_field(text):
    """Split day(column) into (day, column). A plain column is identity."""
    match = re.fullmatch(r"(\w+)\((.+)\)", text, re.S)
    if not match:
        return "identity", text
    require(
        match[1] in TRANSFORMS,
        f"Unknown partition {text}. Use a column, year(c), month(c), day(c) or hour(c)",
    )
    return match[1], match[2]


def sort_field(text):
    """Split 'column desc' into (column, True)."""
    if text.endswith(" desc") and text[:-5].strip():
        return text[:-5], True
    return text, False


def check_columns(value):
    require(isinstance(value, dict) and value, "Expected columns as a mapping")
    result = {}
    names, sources = {}, set()
    for name, spec in value.items():
        require(isinstance(name, str) and name.strip(), "Expected a column name")
        name = str(name)
        folded = name.casefold()
        require(folded not in names, f"Duplicate column {name}")
        names[folded] = name
        require(
            isinstance(spec, dict) and set(spec) <= {"from", "type", "required"},
            f"Column {name} accepts from, type and required",
        )
        out = {}
        if "from" in spec:
            require(
                isinstance(spec["from"], str) and spec["from"].strip(),
                f"Expected a column name for {name}.from",
            )
            out["from"] = str(spec["from"])
        if "type" in spec:
            out["type"] = type_text(spec["type"])
        if "required" in spec:
            require(
                type(spec["required"]) is bool,
                f"Expected true or false for {name}.required",
            )
            out["required"] = spec["required"]
        source = out.get("from", name)
        require(source not in sources, f"Duplicate column source {source}")
        sources.add(source)
        result[name] = out
    return result


def check_options(value):
    require(
        isinstance(value, dict)
        and value
        and set(value) <= {"partition", "sort", "compression"},
        "table accepts partition, sort and compression",
    )
    result = {}
    if "partition" in value:
        fields = name_list(value["partition"], "partition")
        columns = [partition_field(f)[1] for f in fields]
        require(
            len({c.casefold() for c in columns}) == len(columns),
            "Duplicate partition column. Use each column once",
        )
        result["partition"] = fields
    if "sort" in value:
        fields = name_list(value["sort"], "sort")
        columns = [sort_field(f)[0] for f in fields]
        require(
            len({c.casefold() for c in columns}) == len(columns),
            "Duplicate sort column",
        )
        result["sort"] = fields
    if "compression" in value:
        require(
            value["compression"] in CODECS,
            f"Unknown compression. Use one of {', '.join(CODECS)}",
        )
        result["compression"] = str(value["compression"])
    return result


def parse(target):
    """Read the optional keys of one serve target into load step fields."""
    step = {}
    if "columns" in target:
        step["columns"] = check_columns(target["columns"])
    if "skip" in target:
        skip = name_list(target["skip"], "skip")
        require(len(set(skip)) == len(skip), "Duplicate column in skip")
        taken = {
            spec.get("from", name) for name, spec in step.get("columns", {}).items()
        }
        both = sorted(taken.intersection(skip))
        require(not both, f"Duplicate column: {', '.join(both)} is used and skipped")
        step["skip"] = skip
    if "table" in target:
        step["table_options"] = check_options(target["table"])
    if "new_columns" in target:
        require(
            target["new_columns"] in ("stop", "add"), strings("en")["newChoice"]
        )
        step["new_columns"] = str(target["new_columns"])
    return step


def iceberg_name(field_type):
    """The YAML spelling of an Iceberg type."""
    return (
        str(field_type).replace(", ", ",")
        if str(field_type).startswith("decimal")
        else str(field_type)
    )


def arrow_name(dtype):
    """The Iceberg type an Arrow column becomes, as YAML spells it."""
    t = pa.types
    if t.is_dictionary(dtype):
        return arrow_name(dtype.value_type)
    if t.is_boolean(dtype):
        return "boolean"
    if t.is_int8(dtype) or t.is_int16(dtype) or t.is_int32(dtype):
        return "int"
    if t.is_uint8(dtype) or t.is_uint16(dtype):
        return "int"
    if t.is_integer(dtype):
        return "long"
    if t.is_float32(dtype) or t.is_float16(dtype):
        return "float"
    if t.is_float64(dtype):
        return "double"
    if t.is_decimal(dtype):
        return f"decimal({min(dtype.precision, 38)},{dtype.scale})"
    if t.is_date(dtype):
        return "date"
    if t.is_timestamp(dtype):
        return "timestamptz" if dtype.tz else "timestamp"
    if t.is_time(dtype):
        return "time"
    if t.is_string(dtype) or t.is_large_string(dtype) or t.is_string_view(dtype):
        return "string"
    if t.is_binary(dtype) or t.is_large_binary(dtype) or t.is_binary_view(dtype):
        return "binary"
    if t.is_null(dtype):
        return "unknown"
    return str(dtype)


def arrow_type(name):
    """The Arrow type of a converted column."""
    if decimal := decimal_type(name):
        return pa.decimal128(*decimal)
    return {
        "boolean": pa.bool_(),
        "int": pa.int32(),
        "long": pa.int64(),
        "float": pa.float32(),
        "double": pa.float64(),
        "date": pa.date32(),
        "timestamp": pa.timestamp("us"),
        "timestamptz": pa.timestamp("us", "UTC"),
        "time": pa.time64("us"),
        "string": pa.large_string(),
        "binary": pa.large_binary(),
    }[name]


INTEGER_TEXT = r"-?[0-9]+"
DECIMAL_TEXT = r"-?[0-9]+(\.[0-9]+)?"
FLOAT_TEXT = DECIMAL_TEXT + r"([eE][+-]?[0-9]+)?"
DATE_TEXT = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
CLOCK_TEXT = r"[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,6})?)?"
TIME_TEXT = DATE_TEXT + r"[T ]" + CLOCK_TEXT
ZONE_TEXT = r"(Z|[+-][0-9]{2}:[0-9]{2})"


def exact_decimal(value, precision, scale):
    """Fit a finite Decimal without any rounding, whatever its digit count."""
    if not value.is_finite():
        raise ValueError
    sign, digits, exponent = value.as_tuple()
    text = "".join(map(str, digits)).lstrip("0")
    kept = text.rstrip("0")
    exponent += len(text) - len(kept)
    if not kept:
        return Decimal(0)
    if exponent < -scale or len(kept) + exponent > precision - scale:
        raise ValueError
    return Decimal((sign, tuple(map(int, kept)), exponent))


def narrow(value):
    """A float32 holds this value exactly."""
    return math.isnan(value) or struct.unpack("f", struct.pack("f", value))[0] == value


def integer(value):
    if isinstance(value, str):
        if not re.fullmatch(INTEGER_TEXT, value):
            raise ValueError
        return int(value)
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError
        return int(value)
    if isinstance(value, Decimal):
        _, _, exponent = value.as_tuple()
        whole = int(value)
        if exponent < 0 and value != whole:
            raise ValueError
        return whole
    return value


def converter(source, target):
    """Return a strict value converter, or None for incompatible types."""
    kind = source.split("(")[0]
    name = target.split("(")[0]
    if name == "boolean":
        if kind == "string":

            def boolean(v):
                if v not in ("true", "false", "True", "False", "TRUE", "FALSE"):
                    raise ValueError
                return v.lower() == "true"

            return boolean
        if kind in ("int", "long"):

            def flag(v):
                if v not in (0, 1):
                    raise ValueError
                return bool(v)

            return flag
    if name in ("int", "long") and kind in (
        "int",
        "long",
        "float",
        "double",
        "decimal",
        "string",
    ):
        limit = 2 ** (31 if name == "int" else 63)

        def whole(v):
            v = integer(v)
            if not -limit <= v < limit:
                raise ValueError
            return v

        return whole
    if name in ("float", "double") and kind in (
        "int",
        "long",
        "float",
        "double",
        "decimal",
        "string",
    ):
        single = name == "float"

        def real(v):
            if isinstance(v, str):
                if not re.fullmatch(FLOAT_TEXT, v):
                    raise ValueError
                v = Decimal(v)
            result = float(v)
            if isinstance(v, Decimal):
                # The shortest text of the stored float must be the same number.
                text = (
                    pa.array([result], pa.float32()).cast(pa.string())[0].as_py()
                    if single
                    else repr(result)
                )
                if not math.isfinite(result) or Decimal(text) != v:
                    raise ValueError
            elif isinstance(v, int):
                if result != v or (single and not narrow(result)):
                    raise ValueError
            elif single and not narrow(result):
                raise ValueError
            return result

        return real
    if name == "decimal" and kind in (
        "int",
        "long",
        "float",
        "double",
        "decimal",
        "string",
    ):
        precision, scale = decimal_type(target)

        def fixed(v):
            if isinstance(v, str):
                # Text from a float32 column may use an exponent.
                pattern = FLOAT_TEXT if kind == "float" else DECIMAL_TEXT
                if not re.fullmatch(pattern, v):
                    raise ValueError
            elif isinstance(v, float):
                v = repr(v)
            return exact_decimal(Decimal(v), precision, scale)

        return fixed
    if name == "date":
        if kind == "string":

            def day(v):
                if not re.fullmatch(DATE_TEXT, v):
                    raise ValueError
                return date.fromisoformat(v)

            return day
        if kind == "timestamp":

            def midnight(v):
                if v.time() != time():
                    raise ValueError
                return v.date()

            return midnight
    if name == "timestamp":
        if kind == "string":

            def local(v):
                if not re.fullmatch(TIME_TEXT, v):
                    raise ValueError
                return datetime.fromisoformat(v)

            return local
        if kind == "date":
            return lambda v: datetime.combine(v, time())
    if name == "timestamptz" and kind == "string":

        def zoned(v):
            if not re.fullmatch(TIME_TEXT + ZONE_TEXT, v):
                raise ValueError
            return datetime.fromisoformat(v).astimezone(timezone.utc)

        return zoned
    if name == "time" and kind == "string":

        def clock(v):
            if not re.fullmatch(CLOCK_TEXT, v):
                raise ValueError
            return time.fromisoformat(v)

        return clock
    if name == "string":
        if kind == "binary":
            return lambda v: v.decode("utf-8")
        if kind == "boolean":
            return lambda v: "true" if v else "false"
        if kind in ("int", "long", "decimal"):
            return lambda v: format(v, "f") if isinstance(v, Decimal) else str(v)
        if kind in ("float", "double"):
            return lambda v: v if isinstance(v, str) else repr(v)
        if kind in ("date", "time"):
            return lambda v: v.isoformat()
        if kind in ("timestamp", "timestamptz"):
            return lambda v: (v.astimezone(timezone.utc) if v.tzinfo else v).isoformat()
    if name == "binary" and kind == "string":
        return lambda v: v.encode("utf-8")
    return None


def plain(value):
    """A value as a user writes it, not as Python prints it."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return repr(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (date, time)):
        return value.isoformat().replace("+00:00", "Z")
    if isinstance(value, bytes):
        return "0x" + value[:40].hex()
    if isinstance(value, str):
        text = "".join(
            c if c.isprintable() else c.encode("unicode_escape").decode()
            for c in value[:80]
        )
        return f"'{text}'"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {plain(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(plain(v) for v in value[:20]) + "]"
    return str(value)


def shown(value):
    try:
        # float32 has its own shortest spelling.
        if pa.types.is_float32(value.type) and math.isfinite(value.as_py()):
            text = value.cast(pa.string()).as_py()
        else:
            text = plain(value.as_py())
    except (ValueError, OverflowError):
        # Nanoseconds and years which Python cannot hold.
        text = value.cast(pa.string()).as_py().replace(" ", "T", 1)
    return text if len(text) <= 80 else text[:79] + "…"


def cannot(column, target, values):
    """Name one value of a failed conversion, for this run's output only."""
    example = next((v for v in values if v.is_valid), None)
    message = f"Cannot convert value in column {column} to {target}"
    if example is not None:
        message += f", for example {shown(example)}"
    error = ValueError(message)
    error.example = example
    return error


NUMBERS = ("int", "long", "float", "double", "decimal")


def same_value(source, target):
    """Whether a table column takes this kind when no value changes."""
    source, kind = source.split("(")[0], target.split("(")[0]
    if source == "date":
        return kind == "timestamp"
    return source in NUMBERS and kind in NUMBERS


def remedy(value, actual):
    """The type of a new table which holds a number an existing column cannot."""
    if actual == "float" and isinstance(value, float):
        return "double"
    number = Decimal(repr(value) if isinstance(value, float) else value)
    if not number.is_finite():
        return "double"
    scale = max(0, -number.as_tuple().exponent)
    digits = max(number.adjusted() + 1, 0)
    if scale == 0:
        if actual in ("float", "double") and digits <= 36:
            return '"decimal(38,2)"'
        if -(2**63) <= number < 2**63:
            return "long"
        return '"decimal(38,0)"' if digits <= 38 else "double"
    if digits + max(scale, 2) <= 18:
        return f'"decimal(18,{max(scale, 2)})"'
    return f'"decimal(38,{scale})"' if digits + scale <= 38 else "double"


def fitted(column, values, target):
    """``convert`` for a column of an existing table, which cannot change."""
    try:
        return convert(column, values, target)
    except ValueError as exc:
        example = getattr(exc, "example", None)
        if example is None or not same_value(arrow_name(example.type), target):
            raise
        if arrow_name(example.type) == "date":
            raise
        advice = remedy(example.as_py(), target)
        raise ValueError(
            f"Cannot convert value in column {column} to {target}, "
            f"for example {shown(example)}. An existing column keeps its type, "
            f"so change the value in a SQL step or load into a new table with columns: {{{column}: {{type: {advice}}}}}"
        ) from None


def adopts(dtype, field):
    """Whether an existing table column converts values of this Arrow type."""
    source, target = arrow_name(dtype), iceberg_name(field.field_type)
    return source != target and same_value(source, target)


def empty(values):
    """A column without a single value takes whatever type the table has."""
    return values.null_count == len(values)


def nulls_typed(dtype, target):
    """``dtype`` with the table's type where a nested field has only nulls."""
    t = pa.types
    if t.is_null(dtype):
        return target
    if t.is_struct(dtype) and t.is_struct(target):
        return pa.struct(
            [
                f.with_type(nulls_typed(f.type, target.field(f.name).type))
                if target.get_field_index(f.name) >= 0
                else f
                for f in dtype
            ]
        )
    lists = (t.is_list, t.is_large_list, t.is_fixed_size_list)
    if any(f(dtype) for f in lists) and any(f(target) for f in lists):
        value = nulls_typed(dtype.value_type, target.value_type)
        return pa.large_list(value) if t.is_large_list(dtype) else pa.list_(value)
    return dtype


def stored(field):
    """The Arrow type of an existing table column."""
    from pyiceberg.io.pyarrow import schema_to_pyarrow

    return schema_to_pyarrow(field.field_type, include_field_ids=False)


def follows(values, field):
    """Whether a column changes on its way into an existing table column."""
    if empty(values) or adopts(values.type, field):
        return True
    return pa.types.is_nested(values.type) and (
        nulls_typed(values.type, stored(field)) != values.type
    )


def proven(values, source, dtype):
    """Cast natively between numbers or from dates, or None without the proof.

    A float or double stands for its shortest decimal text, so decimals are
    compared through that text and never by Arrow's own float arithmetic."""
    kind = source.split("(")[0]
    try:
        if pa.types.is_decimal(dtype) and kind in ("float", "double"):
            result = values.cast(pa.string()).cast(dtype, safe=True)
            back = result.cast(values.type)
        elif pa.types.is_floating(dtype) and kind == "decimal":
            result = values.cast(dtype, safe=False)
            back = result.cast(pa.string()).cast(values.type, safe=True)
        else:
            result = combine.cast(values, dtype)
            back = result.cast(values.type, safe=True)
    except pa.ArrowException:
        return None
    same = pc.equal(back, values)
    if pa.types.is_floating(values.type) and pa.types.is_floating(dtype):
        same = pc.or_kleene(same, pc.and_(pc.is_nan(back), pc.is_nan(values)))
    return result if pc.all(same).as_py() is not False else None


def convert(column, values, target):
    """Convert one Arrow column. Nothing becomes null, rounded or wrapped."""
    dtype = arrow_type(target)
    if pa.types.is_dictionary(values.type):
        values = values.cast(values.type.value_type)
    source = arrow_name(values.type)
    if pa.types.is_null(values.type):
        return pa.chunked_array([pa.nulls(len(values), dtype)], dtype)
    memory.check(extra_bytes=values.nbytes)
    # Casts which cannot lose anything run natively. Anything they refuse
    # falls through to find the value to report.
    native = (
        source == target
        or (source == "int" and target == "long")
        or (source == "timestamptz" and target == "timestamptz")
        or (
            source == "string"
            and target == "long"
            and pc.all(pc.match_substring_regex(values, f"^{INTEGER_TEXT}$")).as_py()
            is not False
        )
    )
    if native:
        try:
            if pa.types.is_string_view(values.type):
                values = values.cast(pa.large_string())
            return values.cast(dtype, safe=True)
        except pa.ArrowException:
            pass
    elif same_value(source, target):
        if (result := proven(values, source, dtype)) is not None:
            return result
    function = converter(source, target)
    if function is None:
        raise cannot(column, target, values)
    original = values
    if source == "float" and target.startswith(("decimal", "string")):
        values = values.cast(pa.string())
    elif source in ("timestamp", "timestamptz"):
        micros = pa.timestamp("us", values.type.tz)
        try:
            values = values.cast(micros, safe=True)
        except pa.ArrowException:
            back = values.cast(micros, safe=False).cast(values.type, safe=False)
            bad = values.filter(pc.not_equal(back, values))
            raise cannot(column, target, bad if len(bad) else values) from None
    chunks = []
    for start in range(0, len(values), 65536):
        memory.check()
        part = values.slice(start, 65536)
        converted = []
        for position, scalar in enumerate(part):
            try:
                value = scalar.as_py() if scalar.is_valid else None
                converted.append(None if value is None else function(value))
            except (ValueError, TypeError, ArithmeticError):
                bad = original.slice(start + position, 1)
                raise cannot(column, target, bad) from None
        chunks.append(pa.array(converted, type=dtype))
    return pa.chunked_array(chunks, type=dtype)


def unconvertible(values, target):
    """How many values of a column ``convert`` would refuse. For error reports."""
    if pa.types.is_dictionary(values.type):
        values = values.cast(values.type.value_type)
    if pa.types.is_null(values.type):
        return 0
    source = arrow_name(values.type)
    function = converter(source, target)
    if function is None:
        return len(values) - values.null_count
    if source == "float" and target.startswith(("decimal", "string")):
        values = values.cast(pa.string())
    elif source in ("timestamp", "timestamptz") and values.type.unit == "ns":
        finer = 0
        for start in range(0, len(values), 65536):
            memory.check()
            part = values.slice(start, 65536).cast(pa.int64())
            finer += sum(v.is_valid and v.as_py() % 1000 != 0 for v in part)
        if finer:
            return finer
        values = values.cast(pa.timestamp("us", values.type.tz))
    bad = 0
    for start in range(0, len(values), 65536):
        memory.check()
        for scalar in values.slice(start, 65536):
            if scalar.is_valid:
                try:
                    function(scalar.as_py())
                except (ValueError, TypeError, ArithmeticError):
                    bad += 1
    return bad


def renames(step):
    """Incoming column name to table column name, for the listed columns."""
    return {
        spec.get("from", name): name for name, spec in step.get("columns", {}).items()
    }


def kept(names, skip, added=0):
    """The names left after skip. A table or step with no column loses every row."""
    left = [n for n in names if n not in skip]
    if not left and not added:
        raise ValueError("Every column is skipped. Keep at least one column")
    return left


def takes(values, field):
    """Whether a load takes a column of this type into an existing table column.

    The first answer is for a column left as it is, the second for one which the
    step converts. Only types are judged: a value which does not convert still
    stops the run.
    """
    from pyiceberg.schema import Schema

    from . import formats, storage, upsert

    if empty(values):
        # It takes the table's type, which a required list element still refuses.
        values = pa.array([], stored(field))
    target = iceberg_name(field.field_type)
    source = arrow_name(values.type)
    convertible = (target in TYPES or decimal_type(target)) and source != target
    converted = bool(convertible and converter(source, target))
    if adopts(values.type, field):
        return True, True
    dtype = values.type
    if pa.types.is_nested(dtype):
        dtype = nulls_typed(dtype, stored(field))
    column = pa.schema([pa.field(field.name, dtype, not field.required)])
    try:
        data = column.empty_table()
        data = storage.fit_decimals(formats.microseconds(data))
        data = storage.signed(data, Schema(field))
        fits = upsert.compatible(Schema(field), data.schema)
    except (ValueError, TypeError, NotImplementedError):
        fits = False
    if not fits:
        return False, converted
    # What a step would convert is converted, also where the type would do.
    return True, converted or not convertible


def shape(step, data, schema=None, *, failed=None):
    """Apply columns, skip and required flags to what a step delivers.

    ``schema`` is the existing table's. Its types and required flags win. A step
    with columns, skip or table converts to those types even where type is omitted.
    Also usable on its own as ``shape({"columns": {name: {from, type}}}, data)``.
    Preview passes ``failed`` to collect what a load would refuse for numbers
    and dates which the step did not ask to convert, and to compare them still.
    A column which is new in a CSV with a named header does not go into a table
    without it, unless the step names it. notes() says so.
    """
    adds = step.get("new_columns") == "add"
    if schema and not adds and (new := step.get("_new_columns")):
        named = {*renames(step), *step.get("skip", ())}
        held = {*schema.column_names, *named}
        out = [c for c in data.column_names if c in new and c not in held]
        step["_not_loaded"] = out
        data = data.drop_columns(out)
    spec, skip = step.get("columns", {}), step.get("skip", [])
    fields = {f.name: f for f in schema.fields} if schema else {}
    mandatory = {name for name, field in fields.items() if field.required}
    mandatory.update(name for name, column in spec.items() if column.get("required"))
    convert_to_table = any(k in step for k in ("columns", "skip", "table_options"))
    if not spec and not skip and not mandatory and not (fields and convert_to_table):
        if not any(
            name in fields and follows(data[name], fields[name])
            for name in data.column_names
        ):
            return data
    mapping = renames(step)
    for source in [*mapping, *skip]:
        if source not in data.column_names:
            raise ValueError(
                f"Unknown column {source} in the table columns, "
                f"available {', '.join(data.column_names)}"
            )
    if skip:
        kept(data.column_names, skip)
    names, arrays, out = set(), [], []
    for incoming, field in zip(data.column_names, data.schema):
        if incoming in skip:
            continue
        name = mapping.get(incoming, incoming)
        if spec or skip:
            if name.casefold() in names:
                raise ValueError(f"Duplicate column name {name} in the table columns")
            names.add(name.casefold())
        column = spec.get(name, {})
        values = data[incoming]
        dtype = field.type
        if target := column.get("type"):
            if name in fields:
                actual = iceberg_name(fields[name].field_type)
                if actual != target:
                    raise ValueError(
                        f"Column {name} is {actual} in the table, not {target}"
                    )
            apply = fitted if name in fields else convert
            values = apply(name, values, target)
            dtype = values.type
        elif name in fields and empty(values):
            dtype = stored(fields[name])
            values = pa.chunked_array([pa.nulls(len(values), dtype)], dtype)
        elif name in fields and (
            convert_to_table or adopts(values.type, fields[name])
        ):
            target = iceberg_name(fields[name].field_type)
            # Other table types are left to the ordinary type check.
            convertible = target in TYPES or decimal_type(target)
            if convertible and arrow_name(values.type) != target:
                try:
                    # A raw copy has no step or columns: which the advice of
                    # fitted could use. storage.load says what it can do.
                    apply = convert if "_owner" in step else fitted
                    values = apply(name, values, target)
                except ValueError as exc:
                    if convert_to_table or failed is None:
                        raise
                    failed.append(exc)
                dtype = values.type
        if name in fields and pa.types.is_nested(dtype):
            typed = nulls_typed(dtype, stored(fields[name]))
            if typed != dtype:
                values, dtype = values.cast(typed), typed
        nullable = field.nullable
        if name in mandatory:
            if values.null_count:
                raise ValueError(f"Required column {name} has a NULL value")
            nullable = False
        arrays.append(values)
        out.append(pa.field(name, dtype, nullable))
    result = pa.Table.from_arrays(arrays, schema=pa.schema(out))
    return follow_embedding(result, mapping)


def follow_embedding(result, mapping):
    """An embedding names its text column in a data column. Follow the rename."""
    embedded = {"vector", "vector_column", "vector_model"} <= set(result.column_names)
    if embedded and any(k != v for k, v in mapping.items()):
        i = result.column_names.index("vector_column")
        text = pa.array(
            [mapping.get(v, v) for v in result.column(i).to_pylist()], pa.string()
        )
        result = result.set_column(i, result.field(i), text)
    return result


def incoming_view(step, table):
    """The same rows under the incoming names, which a check keeps using."""
    back = {new: old for old, new in renames(step).items()}
    if all(k == v for k, v in back.items()):
        return table
    return table.rename_columns([back.get(n, n) for n in table.column_names])


def split_rule(step, rule):
    """Separate rules on skipped columns. Those only see the incoming rows."""
    skip = set(step.get("skip", []))
    if not skip:
        return rule, None
    kept, skipped = {}, {}
    for key, arg in rule.items():
        if key == "unique":
            cols = arg if isinstance(arg, list) else [arg]
            (skipped if skip.intersection(cols) else kept)[key] = arg
        elif key == "not_null" and isinstance(arg, list) and arg:
            cols = arg
            for part, inside in ((skipped, True), (kept, False)):
                if chosen := [c for c in cols if (c in skip) is inside]:
                    part[key] = chosen
        elif key in ("values", "range", "exists_in", "not_null") and isinstance(
            arg, dict
        ):
            for part, inside in ((skipped, True), (kept, False)):
                if chosen := {c: v for c, v in arg.items() if (c in skip) is inside}:
                    part[key] = chosen
        else:
            kept[key] = arg
    if not skipped:
        return rule, None
    for part in (kept, skipped):
        part.update(
            {k: rule[k] for k in ("type", "inputs", "name", "x", "y") if k in rule}
        )
    return kept, skipped


def evaluate(step, rule, full, new, original, refs, planning=False, stays=None):
    """Run a target's check. ``full`` and ``new`` use table column names."""
    from . import integrity

    if not (step.get("columns") or step.get("skip")):
        return integrity.evaluate(rule, full, new, refs, planning, stays)
    held = None
    if stays:
        names = renames(step)

        def held(columns):
            found = stays([names.get(c, c) for c in columns])
            return None if found is None else found.rename_columns(columns)
    kept, skipped = split_rule(step, rule)
    # Search reads the table as it is loaded, with the names which it has there.
    search = kept.get("search")
    kept = {k: v for k, v in kept.items() if k != "search"}
    results = []
    if set(kept).intersection(integrity.RULES):
        results = integrity.evaluate(
            kept,
            incoming_view(step, full),
            incoming_view(step, new),
            refs,
            planning,
            held,
        )
    if skipped:
        results += integrity.evaluate(skipped, original, original, refs, planning)
    if search is not None:
        rule = dict(type="check", search=search)
        results += integrity.evaluate(rule, full, new, refs, planning)
    return results


# Table creation


def layout(options, schema):
    """Build the Iceberg schema, partition spec, sort order and properties."""
    from pyiceberg.catalog import Catalog
    from pyiceberg.partitioning import PartitionField, PartitionSpec
    from pyiceberg.schema import assign_fresh_schema_ids
    from pyiceberg.table.sorting import (
        UNSORTED_SORT_ORDER,
        SortDirection,
        SortField,
        SortOrder,
    )
    from pyiceberg.transforms import (
        DayTransform,
        HourTransform,
        IdentityTransform,
        MonthTransform,
        YearTransform,
    )

    schema = assign_fresh_schema_ids(Catalog._convert_schema_if_needed(schema))
    columns = {f.name: f for f in schema.fields}

    def column(name, label):
        if name not in columns:
            raise ValueError(f"Unknown column {name} in {label}")
        field = columns[name]
        if not field.field_type.is_primitive:
            raise ValueError(f"Cannot use nested column {name} in {label}")
        return field

    transforms = dict(
        identity=IdentityTransform,
        year=YearTransform,
        month=MonthTransform,
        day=DayTransform,
        hour=HourTransform,
    )
    parts, taken = [], {n.casefold() for n in columns}
    for i, text in enumerate(options.get("partition", [])):
        kind, name = partition_field(text)
        field = column(name, "partition")
        actual = iceberg_name(field.field_type)
        allowed = (
            actual in ("boolean", "int", "long", "date", "string")
            or actual.startswith(("timestamp", "decimal"))
            if kind == "identity"
            else actual in ("timestamp", "timestamptz")
            or (actual == "date" and kind != "hour")
        )
        if not allowed:
            raise ValueError(
                f"Cannot partition column {name} of type {actual} by {kind}"
            )
        label = name
        if kind != "identity":
            label = f"{name}_{kind}"
            while label.casefold() in taken:
                label += "_part"
            taken.add(label.casefold())
        parts.append(
            PartitionField(
                source_id=field.field_id,
                field_id=1000 + i,
                transform=transforms[kind](),
                name=label,
            )
        )
    order = []
    for text in options.get("sort", []):
        name, descending = sort_field(text)
        order.append(
            SortField(
                source_id=column(name, "sort").field_id,
                transform=IdentityTransform(),
                direction=SortDirection.DESC if descending else SortDirection.ASC,
            )
        )
    properties = {}
    if codec := options.get("compression"):
        properties["write.parquet.compression-codec"] = (
            "uncompressed" if codec == "none" else codec
        )
    return (
        schema,
        PartitionSpec(*parts),
        SortOrder(*order, order_id=1) if order else UNSORTED_SORT_ORDER,
        properties,
    )


def differs(options, table):
    """True when an existing table has other settings than the job asks for."""
    from .catalog_browse import describe

    if not options:
        return False
    current = describe(table)
    codec = table.properties.get("write.parquet.compression-codec", "zstd")
    current["compression"] = "none" if codec == "uncompressed" else codec.lower()
    return any(current[key] != value for key, value in options.items())


def sort_fields(metadata):
    """Sort fields Icebrewer can apply: plain top-level columns."""
    schema = metadata.schema()
    order = metadata.sort_order_by_id(metadata.default_sort_order_id)
    if order is None or order.is_unsorted:
        return []
    top = {f.field_id: f for f in schema.fields}
    result = []
    for field in order.fields:
        column = top.get(field.source_id)
        if (
            str(field.transform) != "identity"
            or column is None
            or not column.field_type.is_primitive
            or str(column.field_type) in ("uuid", "unknown")
        ):
            return []
        result.append(
            (
                column.name,
                field.direction.value == "desc",
                field.null_order.value == "nulls-first",
            )
        )
    return result


def time_partitioned(metadata):
    return any(str(f.transform) in TRANSFORMS for f in metadata.spec().fields)


def table_types(metadata, data):
    """Cast to the table's types, which partition transforms and sorting need."""
    from pyiceberg.io.pyarrow import schema_to_pyarrow

    target = schema_to_pyarrow(metadata.schema(), include_field_ids=False)
    for i, field in enumerate(data.schema):
        if field.name not in target.names:
            continue
        dtype = target.field(field.name).type
        if field.type == dtype or pa.types.is_nested(dtype):
            continue
        nanos = pa.types.is_timestamp(field.type) and field.type.unit == "ns"
        data = data.set_column(
            i, field.with_type(dtype), data.column(i).cast(dtype, safe=not nanos)
        )
    return data


def sort_keys(column, descending, nulls_first):
    """Arrays ordering one sort field. NaN is above every number, -0 below 0."""
    direction = "descending" if descending else "ascending"
    keys = [
        (
            pc.is_null(column).cast(pa.int8()),
            "descending" if nulls_first else "ascending",
        )
    ]
    if pa.types.is_floating(column.type):
        nan = pc.fill_null(pc.is_nan(column), False)
        keys.append((nan.cast(pa.int8()), direction))
        column = pc.if_else(
            pc.or_kleene(nan, pc.is_null(column)),
            pa.scalar(0, column.type),
            column,
        )
        bits = pa.int32() if column.type.bit_width == 32 else pa.int64()
        chunks = column.chunks if isinstance(column, pa.ChunkedArray) else [column]
        negative = pc.less(pa.chunked_array([c.view(bits) for c in chunks], bits), 0)
        zero = pc.and_(pc.equal(column, 0), negative)
        keys.append((column, direction))
        keys.append((zero.cast(pa.int8()), "ascending" if descending else "descending"))
    else:
        keys.append((column, direction))
    return keys


def arrange(metadata, data):
    """Order rows as the table asks, before PyIceberg splits them into files.

    Its partition split and file packing both keep the given row order.
    Every write passes here, so no column ID from elsewhere reaches PyIceberg,
    which then places each column by its name.
    """
    data = memory.without_column_ids(data)
    order = sort_fields(metadata)
    partitioned = not metadata.spec().is_unpartitioned()
    # Arrow can neither filter nor take view arrays, as SQL casts produce.
    views = [
        f
        for f in data.schema
        if pa.types.is_string_view(f.type) or pa.types.is_binary_view(f.type)
    ]
    if not order and not time_partitioned(metadata) and not (partitioned and views):
        return data
    for field in views:
        i = data.schema.get_field_index(field.name)
        wide = (
            pa.large_string()
            if pa.types.is_string_view(field.type)
            else pa.large_binary()
        )
        data = data.set_column(i, field.with_type(wide), data.column(i).cast(wide))
    data = table_types(metadata, data)
    if partitioned:
        # PyIceberg copies the rows of each partition while writing.
        memory.check(extra_bytes=data.nbytes)
    if order and len(data):
        data = sort(data, order)
    if not partitioned:
        # Rewritten files keep the representation of the ones which survive.
        for field in views:
            i = data.schema.get_field_index(field.name)
            data = data.set_column(i, field, data.column(i).cast(field.type))
    return data


def sort(data, order):
    memory.check(extra_bytes=data.nbytes + 16 * len(data) * len(order))
    keys = []
    for name, descending, nulls_first in order:
        if name in data.column_names:
            keys.extend(sort_keys(data[name], descending, nulls_first))
    if not keys:
        return data
    names = [f"k{i}" for i in range(len(keys))]
    indices = pc.sort_indices(
        pa.table([array for array, _ in keys], names=names),
        sort_keys=[(n, direction) for n, (_, direction) in zip(names, keys)],
    )
    memory.check()
    # 32-bit offsets overflow when take joins chunks of more than 2 GiB.
    for i, field in enumerate(data.schema):
        wide = {pa.string(): pa.large_string(), pa.binary(): pa.large_binary()}.get(
            field.type
        )
        if wide is not None and data.column(i).nbytes > 1 << 30:
            data = data.set_column(i, field.with_type(wide), data.column(i).cast(wide))
    return data.take(indices)


def partition_count(schema, spec, data):
    """How many partitions these rows touch."""
    supported = ("identity", *TRANSFORMS)
    fields = spec.fields
    if (
        not fields
        or not len(data)
        or any(str(f.transform) not in supported for f in fields)
    ):
        return 0
    arrays = []
    for field in fields:
        source = schema.find_field(field.source_id)
        name = schema.find_column_name(field.source_id)
        if name not in data.column_names:
            return 0
        column = data[name]
        if pa.types.is_string_view(column.type):
            column = column.cast(pa.large_string())
        arrays.append(field.transform.pyarrow_transform(source.field_type)(column))
    names = [f"p{i}" for i in range(len(arrays))]
    return len(pa.table(arrays, names=names).group_by(names).aggregate([]))


PARTITION_NOTE = 500


def notes(step, data, metadata, table=None):
    """Warnings shown once by verify, preview and run.

    ``table`` is an existing table, ``metadata`` the table being written.
    """
    found = []
    options = step.get("table_options")
    if out := step.get("_not_loaded"):
        found.append(dict(kind="newColumnsLeftOut", columns=out))
    if table is not None and differs(options, table):
        found.append(dict(kind="tableOptionsIgnored"))
    # An upsert refuses a missing column.
    if table is not None and step.get("mode") != "upsert":
        found.extend(missing_columns(step, data, table))
    if table is not None and step.get("mode") == "overwrite" and not len(data):
        found.extend(emptied(step, table))
    spec = metadata.spec()
    if spec.fields and len(data) > PARTITION_NOTE:
        count = partition_count(metadata.schema(), spec, table_types(metadata, data))
        if count > PARTITION_NOTE:
            found.append(dict(kind="manyPartitions", count=count))
    return found


def missing_columns(step, data, table):
    """A note on the table columns which this load fills with NULL.

    Not those which the job itself leaves out, there the user knows it.
    """
    known = {*data.column_names, *step.get("skip", ()), *step.get("_left_out", ())}
    columns = [f.name for f in table.schema().fields if f.name not in known]
    return [dict(kind="filledNull", columns=columns)] if columns else []


def with_new_columns(table, data):
    """The columns of a raw table and those of ``data`` which it lacks, with the
    data as it goes in. An empty column has no type yet and is kept as text."""
    held = table.schema().column_names
    for i, field in enumerate(data.schema):
        if field.name not in held and pa.types.is_null(field.type):
            text = data.column(i).cast(pa.string())
            data = data.set_column(i, field.with_type(pa.string()), text)
    more = pa.schema([f for f in data.schema if f.name not in held])
    if not len(more):
        return None, data
    update = table.transaction().update_schema()
    return update.union_by_name(more)._apply(), data


def emptied(step, table):
    """A note on a table with rows which this load leaves without any."""
    from .storage import stored_rows

    snapshot = table.current_snapshot()
    if not snapshot:
        return []
    held = stored_rows(snapshot)
    if held is None:
        try:
            held = table.scan().count()
        except ValueError:  # Delete files which cannot be read.
            held = "?"
    if not held:
        return []
    return [
        dict(
            kind="emptied",
            table=step["table"],
            rows=held,
            snapshot=str(snapshot.snapshot_id),
        )
    ]


def planned_metadata(options, schema):
    """Metadata of a table not created yet, for Preview's checks and notes."""
    from pyiceberg.table.metadata import new_table_metadata

    schema, spec, order, properties = layout(options, schema)
    return new_table_metadata(
        schema=schema,
        partition_spec=spec,
        sort_order=order,
        location="memory://preview",
        properties=dict(properties),
    )
