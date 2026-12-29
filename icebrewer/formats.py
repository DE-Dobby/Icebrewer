"""Arrow readers shared by execution and read-only previews."""

import bz2
import codecs
from contextvars import ContextVar
import csv
import gzip
import hashlib
import io
import json
import lzma
import re
from bisect import bisect_right
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from itertools import islice
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as arrow_csv
import pyarrow.orc as orc
import pyarrow.parquet as parquet

from . import memory

CSV_OPTIONS = ("delimiter", "encoding", "header", "types")
CSV_TYPES = {
    "text": pa.string(),
    "decimal": pa.string(),  # Read original tokens before choosing a scale.
    "integer": pa.int64(),
    "float": pa.float64(),
    "boolean": pa.bool_(),
    "date": pa.date32(),
}
# How many lines of a file may stand before the end of its named header.
HEADER_LINES = 100
COMPRESSED = {".gz", ".zst", ".bz2", ".xz"}
DOCUMENTS = (".md", ".markdown", ".txt", ".pdf", ".docx", ".pptx")
# "*.{md,pdf}" at the end of a path means a file with any of these endings.
ENDINGS = re.compile(r"\.\{([A-Za-z0-9]+(?:,[A-Za-z0-9]+)+)\}$")


def check_endings(path):
    """Refuse a list of endings which could not be read as one, when the job is
    read. A file of that very name is never looked for."""
    if not (listed := ENDINGS.search(path)):
        return
    if path.lstrip().lower().startswith("s3:"):
        raise ValueError(
            "Endings cannot be listed together for files on S3. "
            "Make a file step for each"
        )
    if any(f".{e.lower()}" not in DOCUMENTS for e in listed[1].split(",")):
        names = ", ".join(suffix[1:] for suffix in DOCUMENTS)
        raise ValueError(
            f"Only the endings of documents can be listed together: {names}. "
            "Make a file step for each other format"
        )


def extensions(name):
    path = Path(str(name).lower())
    if path.suffix in COMPRESSED:
        return path.with_suffix("").suffix, path.suffix
    return path.suffix, None


DATA = (".csv", ".tsv", ".json", ".jsonl", ".parquet", ".orc", ".avro")


def ignores_unreadable(step):
    """``unreadable: skip`` leaves out documents only. Job files of 0.2.0 may
    hold it on a data file, so it is said and not refused."""
    return (
        step.get("unreadable") == "skip" and extensions(step["path"])[0] in DATA
    )


def options(step):
    settings = {k: step[k] for k in CSV_OPTIONS if k in step}
    if settings and extensions(step["path"])[0] not in (".csv", ".tsv"):
        raise ValueError("CSV settings require a CSV path")
    delimiter = settings.get("delimiter", ",")
    if (
        not isinstance(delimiter, str)
        or len(delimiter) != 1
        or not delimiter.isascii()
        or delimiter in '\x00\r\n"'
    ):
        raise ValueError("Expected one ASCII delimiter")
    header = settings.get("header", True)
    if type(header) is not bool and not (
        isinstance(header, list)
        and header
        and all(isinstance(name, str) and name.strip() for name in header)
        and len(set(header)) == len(header)
    ):
        raise ValueError(
            "header must be true, false or a list of different column names"
        )
    try:
        codecs.lookup(settings.get("encoding", "utf-8"))
    except (LookupError, TypeError, ValueError):
        raise ValueError("Unknown text encoding") from None
    types = settings.get("types", {})
    if not isinstance(types, dict) or any(
        not isinstance(k, str) or not k or not isinstance(v, str) or v not in CSV_TYPES
        for k, v in types.items()
    ):
        raise ValueError(
            "Expected types mapping column names to text, integer, decimal, float, boolean or date"
        )
    return settings


def decompress(data, codec):
    if not codec:
        return data
    if not data:
        raise ValueError("Empty compressed file")
    if codec == ".gz":
        return gzip.decompress(data)
    if codec == ".zst":
        import zstandard

        decoder = zstandard.ZstdDecompressor().decompressobj
    elif codec == ".bz2":
        decoder = bz2.BZ2Decompressor
    else:
        decoder = lzma.LZMADecompressor
    chunks = []
    while data:
        frame = decoder()
        chunks.append(frame.decompress(data))
        memory.check()
        if not frame.eof:
            raise ValueError("Incomplete compressed frame")
        data = frame.unused_data
    if len(chunks) > 1:
        memory.check(extra_bytes=sum(map(len, chunks)))
    return b"".join(chunks)


def json_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate column in JSON object")
    return obj


class Number(str):
    """An unquoted JSON number whose spelling has not been rounded."""


def json_integer(token):
    return int(token) if len(token) < 19 else Number(token)


def precise(value):
    return value.is_finite() and (
        len(value.as_tuple().digits) > 15
        or value.copy_abs() >= 2**53
        or Decimal(str(float(value))) != value
    )


def rounded(value):
    """Whether the shortest text of the nearest double is another number."""
    return value.is_finite() and Decimal(repr(float(value))) != value


def finite(token):
    try:
        return Decimal(token.strip()).is_finite()
    except InvalidOperation:
        return False


# The words which a CSV column of numbers or dates reads as a missing value.
MISSING = pa.array(arrow_csv.ConvertOptions().null_values, pa.string())


def without_missing(column):
    """``column`` with those words as None."""
    return pc.if_else(
        pc.is_in(column, value_set=MISSING), pa.scalar(None, pa.string()), column
    )


def only_missing(column):
    """Whether a text column holds nothing but those words and empty fields."""
    # is_in says False for a null, which is missing already.
    found = pc.is_in(column.drop_null(), value_set=MISSING)
    return pc.all(found).as_py() is not False


def exact_numbers(tokens, name, *, required=False):
    """Use a common base-ten scale, falling back to the untouched tokens."""
    try:
        numbers = [Decimal(v.strip()) if v is not None else None for v in tokens]
        digits = scale = 0
        for value in numbers:
            if value is None:
                continue
            if not value.is_finite():
                raise InvalidOperation
            scale = max(scale, -value.as_tuple().exponent)
            digits = max(digits, value.adjusted() + 1)
        if digits + scale <= 38:
            return pa.array(numbers, type=pa.decimal128(38, scale))
    except (InvalidOperation, ValueError, OverflowError, pa.ArrowInvalid):
        pass
    if required:
        if not all(v is None or finite(v) for v in tokens):
            raise ValueError(
                f"Column {name} has a value which is not a number. "
                "Set types: text or correct the value"
            )
        raise ValueError(
            f"Column {name} exceeds decimal range. Use types: text or reduce the precision to 38 digits"
        )
    return pa.array(tokens, type=pa.string())


NONFINITE = ("nan", "inf", "-inf")


def json_kind(value):
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (Number, int, float)):
        return "number"
    return type(value).__name__ if not isinstance(value, str) else "text"


def mixed(name, kinds):
    if "number" in kinds:
        return ValueError(
            f"Column {name} mixes numbers and other JSON types. Use one type"
        )
    return ValueError(f"Column {name} mixes JSON types. Use one type in every row")


def json_values(values, name):
    # Treat each nested field as one column so Arrow cannot silently promote
    # a large integer to a double while inferring an array or a struct.
    present = [v for v in values if v is not None]
    if not present:
        return values
    kinds = {json_kind(v) for v in present}
    if kinds == {"number", "text"}:
        if any(type(v) is str and v not in NONFINITE for v in present):
            raise mixed(name, kinds)
    elif len(kinds) > 1:
        raise mixed(name, kinds)
    if all(isinstance(v, dict) for v in present):
        for key in dict.fromkeys(k for v in present for k in v):
            items = json_values([v.get(key) for v in present], name + "." + key)
            for row, item in zip(present, items):
                row[key] = item
    elif all(isinstance(v, list) for v in present):
        flat = iter(json_values([item for v in present for item in v], name))
        for row in present:
            row[:] = islice(flat, len(row))
    elif kinds == {"number", "text"}:
        # JSONL exports quote non-finite values. Keep all-string columns literal.
        if not all(
            (type(v) in (Number, int) and Decimal(str(float(v))) == Decimal(str(v)))
            or (type(v) is str and v in NONFINITE)
            for v in present
        ):
            raise ValueError(
                f"Column {name} mixes numbers and other JSON types. Use one type"
            )
        return [None if v is None else float(v) for v in values]
    elif any(isinstance(v, Number) for v in present):
        # A float here is NaN or Infinity written without quotes.
        if not all(type(v) in (Number, int, float) for v in present):
            raise ValueError(
                f"Column {name} mixes numbers and other JSON types. Use one type"
            )
        if all(
            type(v) is int
            or (
                type(v) is Number
                and len(v) <= 20
                and re.fullmatch(r"-?[0-9]+", v)
                and -(2**63) <= int(v) < 2**63
            )
            for v in present
        ):
            return [None if v is None else int(v) for v in values]
        tokens = [str(v) if v is not None else None for v in values]
        if any(precise(Decimal(str(v))) for v in present):
            return exact_numbers(tokens, name).to_pylist()
        return [None if v is None else float(v) for v in values]
    return values


# A list for the fields of a .json document which is one object holding a list.
wrapped = ContextVar("icebrewer_wrapped_json", default=None)


def list_field(document):
    """The first field of an object which holds a list of objects: such a
    document is an answer of an API, such as {"data": [...], "page": 1}."""
    if isinstance(document, dict):
        for name, value in document.items():
            if isinstance(value, list) and value and all(type(v) is dict for v in value):
                return name


def note_wrapped(text):
    """On one line it is read as the one row it is, which is seldom meant."""
    found = wrapped.get()
    text = text.strip()
    if found is None or not text.startswith("{") or "\n" in text:
        return
    if name := list_field(json.loads(text)):
        found.append(name)


def refuse_wrapped(text):
    """Over several lines it is not read as JSON Lines: say what the file is."""
    try:
        name = list_field(json.loads(text.strip()))
    except ValueError:
        return
    if name:
        raise ValueError(
            f"The file is one object which holds a list in {name}, written over "
            "several lines, which is not read. Write it on one line, or save the "
            "list itself as the file"
        ) from None


def json_table(text, limit):
    settings = dict(
        object_pairs_hook=json_object, parse_float=Number, parse_int=json_integer
    )
    text = text.strip()
    if text.startswith("["):
        if limit is None:
            rows = json.loads(text, **settings)
        else:
            rows = []
            offset = 1
            decoder = json.JSONDecoder(**settings)
            while len(rows) < limit:
                while offset < len(text) and text[offset].isspace():
                    offset += 1
                if text[offset : offset + 1] == "]":
                    break
                row, offset = decoder.raw_decode(text, offset)
                rows.append(row)
                while offset < len(text) and text[offset].isspace():
                    offset += 1
                if text[offset : offset + 1] == "]":
                    break
                if text[offset : offset + 1] != ",":
                    raise ValueError("Expected a JSON array")
                offset += 1
    else:
        lines = (line for line in io.StringIO(text) if line.strip())
        records = (json.loads(line, **settings) for line in islice(lines, limit))
        rows = []
        while batch := list(islice(records, 8192)):
            rows.extend(batch)
            memory.check()
    memory.check()
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError("Expected JSON objects")
    names = dict.fromkeys(key for row in rows for key in row)
    if not names:
        raise ValueError(
            "JSON input has no columns. Add a named field to at least one object"
        )
    return pa.table({k: json_values([row.get(k) for row in rows], k) for k in names})


def read_csv(data, *, read_options, **options):
    """Arrow reads in blocks and a row has to fit in two of them."""
    while True:
        try:
            return arrow_csv.read_csv(
                pa.BufferReader(data), read_options=read_options, **options
            )
        except pa.ArrowInvalid as exc:
            size = read_options.block_size
            if "straddling" not in str(exc) or size >= min(len(data), 2**30):
                raise
            memory.check()
            # Kept for the later reads of the same bytes.
            read_options.block_size = min(size * 8, 2**30)


NEWLINE = re.compile(rb"\r\n|\n|\r")


@lru_cache
def field_pattern(delimiter):
    """One field and what ends it, quoted as ``validate_quotes`` accepts it."""
    ends = re.escape(delimiter.encode())
    return re.compile(
        rb'(?:"((?:[^"]|"")*+)"|([^"' + ends + rb"\r\n]*+))(" + ends + rb"|\r\n|\n|\r|\Z)"
    )


def row_at(data, at, delimiter):
    """The fields of the CSV row which begins here and where it ends, or None
    where its quotes cannot be read."""
    pattern, fields = field_pattern(delimiter), []
    while match := pattern.match(data, at):
        quoted, plain, end = match.groups()
        value = plain if quoted is None else quoted.replace(b'""', b'"')
        fields.append(value.decode(errors="replace"))
        at = match.end()
        if end != delimiter.encode():
            return fields, at
    return None


def top_rows(data, delimiter):
    """(line, start, end, fields) of the rows in the first lines of UTF-8 text.

    A line whose quotes cannot be read, as a title may have, has no fields."""
    ends = [m.end() for m in islice(NEWLINE.finditer(data), HEADER_LINES)]
    top = data[: ends[-1]] if len(ends) == HEADER_LINES else data
    if not ends or ends[-1] < len(top):
        ends.append(len(top))
    at = 0
    while at < len(top):
        line = bisect_right(ends, at)
        fields, end = row_at(top, at, delimiter) or (None, ends[line])
        yield line + 1, at, end, fields
        at = end


def seek_header(data, names, delimiter):
    """The first row which has all these names as (line, start, fields), and the
    names which the nearest row lacks where there is none."""
    nearest = None
    for line, start, _, fields in top_rows(data, delimiter):
        missing = [name for name in names if name not in (fields or ())]
        if not missing:
            return (line, start, fields), []
        # A title or a value can equal one name. The row with most of them counts.
        if len(missing) < len(names) and len(fields) > 1:
            if nearest is None or len(missing) < len(nearest):
                nearest = missing
    return None, nearest or names


def find_header(data, names, delimiter):
    found, missing = seek_header(data, names, delimiter)
    if found:
        return found
    expected = ", ".join(names)
    if len(missing) < len(names):
        raise ValueError(
            f"Stopped because the header has no column {', '.join(missing)}. "
            f"Expected {expected}. Choose the header again in the file step"
        )
    raise ValueError(
        f"Stopped because the first {HEADER_LINES} lines have no header. "
        f"Expected {expected}. Choose the header again in the file step"
    )


def by_name(table, names):
    """The columns named by the header setting first, then the others."""
    return table.select([*names, *(c for c in table.column_names if c not in names)])


def csv_table(data, header, delimiter, types=None, text_columns=(), **kinds):
    if isinstance(header, list):
        line, start, fields = find_header(data, header, delimiter)
        # files.read compares the types with the columns of all files together.
        types = {k: v for k, v in (types or {}).items() if k in fields}
        if start:
            memory.check(extra_bytes=len(data) - start)
        table = csv_table(
            data[start:], True, delimiter, types, text_columns, above=line - 1, **kinds
        )
        return by_name(table, header)
    above = kinds.get("above", 0)
    try:
        return _csv_table(data, header, delimiter, types, text_columns, **kinds)
    except pa.ArrowInvalid as exc:
        if "CSV parse error" not in str(exc):
            raise
        # On error only, count physical lines including quoted newlines.
        # A field of any length is no quoting mistake.
        csv.field_size_limit(2**31 - 1)
        rows = csv.reader(
            io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig", newline=""),
            delimiter=delimiter,
            strict=True,
        )
        width = None
        try:
            while True:
                line = above + rows.line_num + 1
                row = next(rows, None)
                if row is None:
                    break
                if not row:
                    continue
                if width is None:
                    width = len(row)
                elif len(row) != width:
                    raise ValueError(
                        f"CSV line {line} has {len(row)} fields instead of {width}. Check the delimiter and quotes."
                    ) from None
        except csv.Error:
            raise ValueError(
                f"CSV line {line} has invalid quoting. Check the opening and closing quotes."
            ) from None
        raise


def matching(column, pattern):
    """Whether a whole value, apart from padding, is spelled like ``pattern``."""
    return pc.any(
        pc.match_substring_regex(column, rf"^[ \t]*(?:{pattern})[ \t]*$")
    ).as_py()


# Every spelling which identifier() cares about begins like this: a zero before
# a digit or x, a plus sign, digits before an exponent or 19 digits.
MAYBE_IDENTIFIER = r"^[ \t]*(?:[+-]?0[0-9xX]|\+[0-9]|[0-9]+[eE]|-?[0-9]{19})"


def identifier(column, *, overflow=True, spelled=True, fractions=False):
    """Whether a number would lose the characters of a code in this column.

    ``spelled`` covers what a declared number type accepts: hexadecimal,
    zeros before a fraction and a whole number with an exponent. ``fractions``
    says that the column holds numbers, so an exponent belongs to one.
    """
    # One cheap look first. Almost every column of numbers ends here.
    if not pc.any(pc.match_substring_regex(column, MAYBE_IDENTIFIER)).as_py():
        return False
    # Match tokens, not substrings of decimals, dates or quoted descriptions.
    if matching(column, r"[+-]?0[0-9]+|\+[0-9]+"):
        return True
    if spelled:
        if matching(column, r"-?0[xX][0-9a-fA-F]+|[+-]?0[0-9]+(\.[0-9]*|(\.[0-9]*)?[eE][+-]?[0-9]+)"):
            return True
        # 12E3 is a code. A column which also has fractions holds numbers.
        if (
            not fractions
            and matching(column, r"[0-9]+[eE][0-9]+")
            and not pc.any(pc.match_substring(column, ".")).as_py()
        ):
            return True
    if not overflow:
        return False
    long = pc.filter(
        column, pc.match_substring_regex(column, r"^[ \t]*-?[0-9]{19,}[ \t]*$")
    )
    # Compare as text so even extremely long numbers need no integer conversion.
    for value in long:
        token = value.as_py().strip()
        bound = (
            "-9223372036854775808" if token.startswith("-") else "9223372036854775807"
        )
        if (len(token), token) > (len(bound), bound):
            return True
    return False


def possible_identifiers(data, delimiter, schema):
    # A conservative byte filter avoids a second parse of ordinary integer
    # files. Overflow infers a float. Quotes and padding count as boundaries.
    if any(pa.types.is_floating(f.type) for f in schema) or b"+" in data:
        return True
    boundaries = delimiter.encode() + b'"\r\t -'
    normalized = data.translate(bytes.maketrans(boundaries, b"\n" * len(boundaries)))
    return (
        data.startswith(b"0")
        or data.removeprefix(codecs.BOM_UTF8)[:2] in (b"0x", b"0X")
        or re.search(rb"\n0[0-9xX]", normalized)
        # Such a delimiter is translated away from the start of a 0x value.
        or (delimiter in "0xX" and (b"0x" in data or b"0X" in data))
    )


def validate_quotes(data, delimiter, above=0):
    # Arrow accepts EOF in a quoted field and junk after its closing quote.
    # Skip ordinary bytes in native code. Embedded newlines and "" are legal.
    pos = data.find(b'"')
    boundaries = (ord(delimiter), 10, 13)
    while pos >= 0:
        start = pos
        if not pos or data[pos - 1] in boundaries:
            pos = data.find(b'"', pos + 1)
            while pos >= 0 and data[pos + 1 : pos + 2] == b'"':
                pos = data.find(b'"', pos + 2)
            if pos >= 0 and (pos + 1 == len(data) or data[pos + 1] in boundaries):
                pos = data.find(b'"', pos + 1)
                continue
        line = (
            above
            + 1
            + data.count(b"\n", 0, start)
            + data.count(b"\r", 0, start)
            - data.count(b"\r\n", 0, start)
        )
        raise ValueError(
            f"Invalid CSV quote on line {line}. Close the field and double embedded quotes"
        )


def finer(name):
    return ValueError(
        f"Column {name} has timestamps finer than a microsecond. Set types: text or reduce the precision"
    )


# A date, a time of day or both, as Arrow reads them.
CLOCK = r"[0-9]{2}(:[0-9]{2}(:[0-9]{2}(\.[0-9]+)?)?)?"
ZONE = r"(Z|[+-][0-9]{2}(:?[0-9]{2})?)"
DAY_OR_TIMESTAMP = rf"^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}([ T]{CLOCK}{ZONE}?)?$"


def fraction_times(column, name):
    """Times with fractions which Arrow has left as text, or None.

    Arrow tries them in nanoseconds, which only reach 1677 to 2262."""

    def every(values, pattern):
        return pc.all(pc.match_substring_regex(values, pattern)).as_py()

    if not pc.any(pc.match_substring_regex(column, r":[0-9]{2}\.[0-9]")).as_py():
        return None
    values = without_missing(column)
    clock = every(values, rf"^{CLOCK}$")
    if not clock and not every(values, DAY_OR_TIMESTAMP):
        return None
    values = pc.replace_substring_regex(
        values, r"(\.[0-9]{6})0+($|Z|[+-])", r"\1\2"
    )
    if pc.any(pc.match_substring_regex(values, r"\.[0-9]{7}")).as_py():
        raise finer(name)
    try:
        if clock:
            days = pc.binary_join_element_wise("1970-01-01", values, " ")
            return days.cast(pa.timestamp("us")).cast(pa.time64("us"))
        zoned = pc.match_substring_regex(values, rf"[ T][0-9:.]+{ZONE}$")
        low, high = pc.min_max(zoned).values()
        if low != high:
            return None
        return values.cast(pa.timestamp("us", "UTC" if high.as_py() else None))
    except pa.ArrowInvalid:
        return None


def check_years(table):
    """Python and most tools know the years 1 to 9999 only."""
    for field in table.schema:
        if not (pa.types.is_date(field.type) or pa.types.is_timestamp(field.type)):
            continue
        kind = pa.int32() if pa.types.is_date32(field.type) else pa.int64()
        low, high = pc.min_max(table[field.name].cast(kind)).values()
        if not low.is_valid:
            continue
        # The first and last value which datetime holds, in the column's unit.
        day = 1
        if not pa.types.is_date(field.type):
            day = 86400 * 1000 ** ("s", "ms", "us", "ns").index(field.type.unit)
        if low.as_py() < -719162 * day or high.as_py() >= 2932897 * day:
            raise ValueError(
                f"Column {field.name} has a date before year 1 or after 9999. "
                "Set types: text or correct the value"
            )


def _csv_table(
    data,
    header,
    delimiter,
    types=None,
    text_columns=(),
    *,
    number_columns=(),
    typed_columns=(),
    above=0,
):
    validate_quotes(data, delimiter, above)
    # Ignore padding before a header. Without a header the first physical
    # line is data, even if it is the only line and has no characters.
    if header:
        data = data.lstrip(b"\r\n")
    only_blanks = (
        not header and data.startswith((b"\n", b"\r")) and not data.strip(b"\r\n")
    )
    # Arrow takes an empty last field of an unfinished line for a quoted one,
    # and reads no columns from a file which is a single unfinished line.
    if data and not data.endswith((b"\n", b"\r")):
        memory.check(extra_bytes=len(data))
        data += b"\n"
    options = dict(
        read_options=arrow_csv.ReadOptions(autogenerate_column_names=not header),
        parse_options=arrow_csv.ParseOptions(
            delimiter=delimiter,
            newlines_in_values=True,
            ignore_empty_lines=not only_blanks,
        ),
    )
    # Keep Arrow's original inference and its numeric, date and boolean null tokens.
    forced = {name: pa.string() for name in text_columns}
    forced.update({k: CSV_TYPES[v] for k, v in (types or {}).items()})
    convert = arrow_csv.ConvertOptions(column_types=forced)
    table = read_csv(data, convert_options=convert, **options)
    for i, name in enumerate(table.column_names, 1):
        if not name.strip():
            raise ValueError(f"Empty CSV header at column {i}. Give the column a name")
    if len(set(table.column_names)) != table.num_columns:
        raise ValueError("Duplicate column names, use distinct aliases")
    for name in types or {}:
        if name not in table.column_names:
            raise ValueError(f"Unknown CSV column in types: {name}")
    if (
        table.num_columns == 1
        and not only_blanks
        and (
            data.startswith((b"\n", b"\r"))
            or any(pair in data for pair in (b"\n\n", b"\n\r", b"\r\r"))
        )
    ):
        # A blank record in a single-column export is one missing field.
        options["parse_options"].ignore_empty_lines = False
        table = read_csv(data, convert_options=convert, **options)
    if not len(table):
        for name, kind in (types or {}).items():
            if kind == "decimal":
                table = table.set_column(
                    table.schema.get_field_index(name),
                    name,
                    pa.array([], type=pa.decimal128(38, 0)),
                )
        return table
    # Inference discards spelling. Recover from the original tokens, including
    # late rows beyond Arrow's first block, before exposing a numeric column.
    numeric = [
        f.name
        for f in table.schema
        if pa.types.is_integer(f.type) or pa.types.is_floating(f.type)
    ]
    if numeric and possible_identifiers(data, delimiter, table.schema):
        memory.check()
        tokens = read_csv(
            data,
            **options,
            convert_options=arrow_csv.ConvertOptions(
                include_columns=numeric,
                column_types={name: pa.string() for name in numeric},
            ),
        )
        for name in numeric:
            if identifier(
                tokens[name],
                spelled=name not in (types or {}),
                fractions=name in number_columns,
            ):
                if name in (types or {}):
                    raise ValueError(
                        f"Column {name} contains identifiers. Set types: {{{name}: text}}"
                    )
                table = table.set_column(
                    table.schema.get_field_index(name), name, tokens[name]
                )
            elif pa.types.is_floating(table[name].type):
                raw = pc.if_else(table[name].is_null(), None, tokens[name])
                # Short fractions round-trip normally. Only inspect long
                # or scientific spellings in Python.
                suspect = pc.filter(raw, pc.match_substring_regex(raw, r".{16}|[eE]"))
                if name in (types or {}):
                    if any(rounded(Decimal(v.as_py())) for v in suspect):
                        raise ValueError(
                            f"Column {name} loses precision as float. Set types: decimal or text"
                        )
                elif any(precise(Decimal(v.as_py())) for v in suspect):
                    table = table.set_column(
                        table.schema.get_field_index(name),
                        name,
                        exact_numbers(raw.to_pylist(), name),
                    )
        del tokens
    retry = []
    quoted = None
    for i, field in enumerate(table.schema):
        column = table.column(i)
        if pa.types.is_null(field.type):
            # Even a column of only quoted empty strings infers as null.
            retry.append(field.name)
        elif pa.types.is_timestamp(field.type):
            # Arrow infers ns even for millisecond fractions. Iceberg stores us.
            unit = pa.timestamp("us", tz=field.type.tz)
            try:
                converted = column.cast(unit, safe=True)
            except pa.ArrowInvalid:
                raise finer(field.name) from None
            table = table.set_column(i, field.with_type(unit), converted)
        elif pa.types.is_string(field.type):
            chunks = []
            for chunk in column.chunks:
                if pc.min(pc.binary_length(chunk)).as_py() != 0:
                    chunks.append(chunk)
                    continue
                if quoted is None:
                    quoted = b'"' in data
                if quoted:
                    retry.append(field.name)
                    break
                # CSV chunks start at offset zero. Share their offsets and text
                # and add just one validity bit per field.
                valid = pc.not_equal(chunk, "")
                chunks.append(
                    pa.Array.from_buffers(
                        chunk.type,
                        len(chunk),
                        [valid.buffers()[1], *chunk.buffers()[1:]],
                    )
                )
            else:
                table = table.set_column(i, field, pa.chunked_array(chunks))
    if retry:
        memory.check()
        # Only the CSV tokenizer can distinguish a missing field from "".
        columns = read_csv(
            data,
            convert_options=arrow_csv.ConvertOptions(
                include_columns=retry,
                column_types={k: pa.string() for k in retry},
                strings_can_be_null=True,
                quoted_strings_can_be_null=False,
                null_values=[""],
            ),
            **options,
        )
        for name in retry:
            column = columns[name]
            if column.null_count != len(column) or name in forced:
                table = table.set_column(
                    table.schema.get_field_index(name), name, column
                )
    # A time has a colon. Most files and columns have none.
    timed = b":" in data
    for i, field in enumerate(table.schema):
        if (
            timed
            and pa.types.is_string(field.type)
            and field.name not in forced
            and pc.any(pc.match_substring(table.column(i), ":")).as_py()
        ):
            times = fraction_times(table.column(i), field.name)
            if times is not None:
                table = table.set_column(i, field.with_type(times.type), times)
    # Beside a table column which holds no text, NA and its kin mark a missing
    # value, as they do among the numbers or dates of one file.
    for i, field in enumerate(table.schema):
        if (
            field.name in typed_columns
            and field.name not in forced
            and pa.types.is_string(field.type)
            and only_missing(table.column(i))
        ):
            table = table.set_column(
                i, field.with_type(pa.null()), pa.nulls(len(table))
            )
    check_years(table)
    for name, kind in (types or {}).items():
        if kind == "decimal":
            if identifier(table[name], overflow=False, spelled=False):
                raise ValueError(
                    f"Column {name} contains identifiers. Set types: {{{name}: text}}"
                )
            table = table.set_column(
                table.schema.get_field_index(name),
                name,
                exact_numbers(
                    without_missing(table[name]).to_pylist(), name, required=True
                ),
            )
    return table


# A source may be parsed more than once to align CSV part types. All
# attempts must observe the same bytes, including through custom readers.
capture = ContextVar("file_capture", default=None)


def changed(path):
    from .files import in_project

    path = in_project(path)
    return ValueError(f"File changed while reading: {path}. Run again.")


def payload(path, fingerprints=None):
    local = isinstance(path, Path)
    if local:
        size = path.stat().st_size
        memory.check(extra_bytes=size)
    raw = path.read_bytes()
    if local and len(raw) != size:
        raise changed(path)
    hashes = capture.get()
    if hashes is not None or fingerprints is not None:
        value = hashlib.sha256(raw).hexdigest()
        if hashes is not None and hashes.setdefault(path, value) != value:
            raise changed(path)
        if fingerprints is not None:
            fingerprints[str(path)] = value
    return raw


def stored_type(dtype):
    """The type under which a table stores times of this Arrow type."""
    t = pa.types
    if t.is_time(dtype):
        return pa.time64("us")
    if t.is_timestamp(dtype) and dtype.unit == "ns":
        return pa.timestamp("us", dtype.tz)

    def child(field):
        return field.with_type(stored_type(field.type))

    if t.is_struct(dtype):
        return pa.struct([child(f) for f in dtype])
    if t.is_list(dtype):
        return pa.list_(child(dtype.value_field))
    if t.is_large_list(dtype):
        return pa.large_list(child(dtype.value_field))
    if t.is_fixed_size_list(dtype):
        return pa.list_(child(dtype.value_field), dtype.list_size)
    if t.is_map(dtype):
        return pa.map_(child(dtype.key_field), child(dtype.item_field))
    return dtype


def microseconds(data):
    """Tables hold times in microseconds. Narrow what loses nothing.

    A column which would lose digits stays as it is, for SQL to cut them."""
    for i, field in enumerate(data.schema):
        dtype = stored_type(field.type)
        if dtype == field.type:
            continue
        try:
            column = data.column(i).cast(dtype, safe=True)
        except pa.ArrowInvalid:
            continue
        data = data.set_column(i, field.with_type(dtype), column)
    return data


def parquet_table(file, limit, columns=None):
    schema = file.schema_arrow
    if columns is not None:
        schema = pa.schema([schema.field(name) for name in columns])
    if limit:
        batch = next(file.iter_batches(batch_size=limit, columns=columns), None)
        return (
            pa.Table.from_batches([batch]) if batch is not None else schema.empty_table()
        )
    # Fixed-width columns require at least this many bytes decoded.
    width = sum(
        field.type.byte_width
        for field in schema
        if pa.types.is_integer(field.type) or pa.types.is_floating(field.type)
    )
    fixed = file.metadata.num_rows * width
    headroom = memory.check(extra_bytes=fixed)
    # With little room for decoding, collect progressively so a single read
    # cannot expand every row group before a check.
    if headroom is not None and headroom < 4 * max(fixed, file.metadata.num_rows * 8):
        batches = []
        for batch in file.iter_batches(columns=columns):
            batches.append(batch)
            memory.check()
        return pa.Table.from_batches(batches, schema=schema)
    return file.read(columns=columns)


def read_parquet(source, limit):
    """Read INT96 times in microseconds. In nanoseconds, which Arrow takes
    for them, a year outside 1677 to 2262 turns into another time."""
    # Buffering ahead would fetch every row group for the first rows.
    ahead = dict(pre_buffer=False) if limit else {}
    file = parquet.ParquetFile(source, coerce_int96_timestamp_unit="us", **ahead)
    memory.check()
    table = parquet_table(file, limit)
    paths = [
        file.schema.column(i).path
        for i in range(len(file.schema))
        if file.schema.column(i).physical_type == "INT96"
    ]
    if not paths:
        return table
    names = [
        name
        for name in file.schema_arrow.names
        if any(path == name or path.startswith(name + ".") for path in paths)
    ]
    if hasattr(source, "seek"):
        source.seek(0)
    nanos = parquet_table(parquet.ParquetFile(source, **ahead), limit, names)
    for name in names:
        i = table.schema.get_field_index(name)
        exact = nanos.column(name)
        if table.column(i).cast(exact.type, safe=False).equals(exact):
            continue
        try:
            table.column(i).cast(exact.type, safe=True)
        except pa.ArrowInvalid:
            raise ValueError(
                f"Column {name} has times finer than a microsecond outside 1677 "
                "to 2262. Write the source with microseconds"
            ) from None
        table = table.set_column(i, nanos.schema.field(name), exact)
    return table


def read_file(path, limit=None, **options):
    from .step_keys import unviewed

    table = microseconds(parse_file(path, limit, **options))
    # A Parquet file can name view types, which Arrow cannot take rows from.
    for i, field in enumerate(table.schema):
        if (plain := unviewed(field.type)) != field.type:
            table = table.set_column(
                i, field.with_type(plain), table.column(i).cast(plain)
            )
    return table


def parse_file(
    path,
    limit=None,
    *,
    delimiter=None,
    encoding="utf-8",
    header=True,
    types=None,
    text_columns=(),
    number_columns=(),
    typed_columns=(),
    fingerprints=None,
):
    kind, compression = extensions(path)
    if kind == ".tsv":
        delimiter = delimiter or "\t"
        kind = ".csv"
    delimiter = "," if delimiter is None else delimiter
    if kind in (".csv", ".json", ".jsonl"):
        raw = payload(path, fingerprints)
        try:
            raw = decompress(raw, compression)
        except memory.LimitExceeded:
            raise
        except Exception as exc:
            raise ValueError("Invalid or truncated compressed file") from exc
        memory.check(extra_bytes=len(raw))
        try:
            text = raw.decode(encoding).removeprefix("\ufeff")
        except UnicodeDecodeError as e:
            raise ValueError(f"Cannot decode {encoding} at byte {e.start}") from None
        if kind != ".csv":
            try:
                table = json_table(text, limit)
            except json.JSONDecodeError:
                if kind == ".json":
                    refuse_wrapped(text)
                raise
            if kind == ".json":
                note_wrapped(text)
            return table
        if encoding != "utf-8" or raw.startswith(codecs.BOM_UTF8):
            raw = text.encode()
        del text
        memory.check()
        table = csv_table(
            raw,
            header,
            delimiter,
            types,
            text_columns,
            number_columns=number_columns,
            typed_columns=typed_columns,
        )
        return table if limit is None else table.slice(0, limit)
    if compression or kind not in (".parquet", ".avro", ".orc"):
        raise ValueError(
            "Expected CSV, JSON, JSONL, Parquet, Avro or ORC, or a document "
            "(Markdown, text, PDF, Word or PowerPoint)"
        )
    if isinstance(path, Path):
        source = path
        if fingerprints is not None or capture.get() is not None:
            # Parse the immutable bytes used for the receipt. Reopening a
            # shared path here can return a different generation of the file.
            raw = payload(path, fingerprints)
            source = io.BytesIO(raw) if kind == ".avro" else pa.BufferReader(raw)
    elif kind == ".parquet" and limit:
        source = path.open("rb")
    else:
        raw = path.read_bytes()
        if fingerprints is not None:
            fingerprints[str(path)] = hashlib.sha256(raw).hexdigest()
        source = io.BytesIO(raw)
    if kind == ".parquet":
        return read_parquet(source, limit)
    if kind == ".orc":
        file = orc.ORCFile(source)
        memory.check()
        if not limit:
            table = file.read()
        else:
            batches = []
            for i in range(file.nstripes):
                batch = file.read_stripe(i).slice(0, limit)
                memory.check()
                batches.append(batch)
                limit -= len(batch)
                if not limit:
                    break
            table = pa.Table.from_batches(batches, schema=file.schema)
        return table
    from .avro import read_avro

    with source.open("rb") if isinstance(source, Path) else source as stream:
        return read_avro(stream, limit)
