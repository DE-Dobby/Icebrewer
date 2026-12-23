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
from decimal import Decimal, InvalidOperation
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
COMPRESSED = {".gz", ".zst", ".bz2", ".xz"}


def extensions(name):
    path = Path(str(name).lower())
    if path.suffix in COMPRESSED:
        return path.with_suffix("").suffix, path.suffix
    return path.suffix, None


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
    if type(settings.get("header", True)) is not bool:
        raise ValueError("header must be true or false")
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
        raise ValueError(
            f"Column {name} exceeds decimal range. Use types: text or reduce the precision to 38 digits"
        )
    return pa.array(tokens, type=pa.string())


def json_values(values, name):
    # Treat each nested field as one column so Arrow cannot silently promote
    # a large integer to a double while inferring an array or a struct.
    present = [v for v in values if v is not None]
    if not present:
        return values
    if all(isinstance(v, dict) for v in present):
        for key in dict.fromkeys(k for v in present for k in v):
            items = json_values([v.get(key) for v in present], name + "." + key)
            for row, item in zip(present, items):
                row[key] = item
    elif all(isinstance(v, list) for v in present):
        flat = iter(json_values([item for v in present for item in v], name))
        for row in present:
            row[:] = islice(flat, len(row))
    elif any(type(v) in (Number, int, float) for v in present) and any(
        type(v) is str and v in ("nan", "inf", "-inf") for v in present
    ):
        # JSONL exports quote non-finite values. Keep all-string columns literal.
        if not all(
            (type(v) in (Number, int) and Decimal(str(float(v))) == Decimal(str(v)))
            or (type(v) is str and v in ("nan", "inf", "-inf"))
            for v in present
        ):
            raise ValueError(
                f"Column {name} mixes numbers and other JSON types. Use one type"
            )
        return [None if v is None else float(v) for v in values]
    elif any(isinstance(v, Number) for v in present):
        if not all(type(v) in (Number, int) for v in present):
            raise ValueError(
                f"Column {name} mixes numbers and other JSON types. Use one type"
            )
        if all(
            type(v) is int
            or (
                len(v) <= 20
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


def csv_table(data, header, delimiter, types=None, text_columns=()):
    try:
        return _csv_table(data, header, delimiter, types, text_columns)
    except pa.ArrowInvalid as exc:
        if "CSV parse error" not in str(exc):
            raise
        # On error only, count physical lines including quoted newlines.
        rows = csv.reader(
            io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig", newline=""),
            delimiter=delimiter,
            strict=True,
        )
        width = None
        try:
            while True:
                line = rows.line_num + 1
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


def identifier(column, *, overflow=True):
    # Match tokens, not substrings of decimals, dates or quoted descriptions.
    if pc.any(
        pc.match_substring_regex(column, r"^[ \t]*([+-]?0[0-9]+|\+[0-9]+)[ \t]*$")
    ).as_py():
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
    if b"+" in data or any(pa.types.is_floating(f.type) for f in schema):
        return True
    boundaries = delimiter.encode() + b'"\r\t -'
    normalized = data.translate(bytes.maketrans(boundaries, b"\n" * len(boundaries)))
    return data.startswith(b"0") or re.search(rb"\n0[0-9]", normalized)


def validate_quotes(data, delimiter):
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
            1
            + data.count(b"\n", 0, start)
            + data.count(b"\r", 0, start)
            - data.count(b"\r\n", 0, start)
        )
        raise ValueError(
            f"Invalid CSV quote on line {line}. Close the field and double embedded quotes"
        )


def _csv_table(data, header, delimiter, types=None, text_columns=()):
    validate_quotes(data, delimiter)
    # Ignore padding before a header. Without a header the first physical
    # line is data, even if it is the only line and has no characters.
    if header:
        data = data.lstrip(b"\r\n")
    only_blanks = (
        not header and data.startswith((b"\n", b"\r")) and not data.strip(b"\r\n")
    )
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
    table = arrow_csv.read_csv(
        pa.BufferReader(data), convert_options=convert, **options
    )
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
        table = arrow_csv.read_csv(
            pa.BufferReader(data), convert_options=convert, **options
        )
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
        tokens = arrow_csv.read_csv(
            pa.BufferReader(data),
            **options,
            convert_options=arrow_csv.ConvertOptions(
                include_columns=numeric,
                column_types={name: pa.string() for name in numeric},
            ),
        )
        for name in numeric:
            if identifier(tokens[name]):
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
                if any(precise(Decimal(v.as_py())) for v in suspect):
                    if name in (types or {}):
                        raise ValueError(
                            f"Column {name} loses precision as float. Set types: decimal or text"
                        )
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
                raise ValueError(
                    f"Column {field.name} has timestamps finer than a microsecond. Set types: text or reduce the precision"
                ) from None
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
        columns = arrow_csv.read_csv(
            pa.BufferReader(data),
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
    for name, kind in (types or {}).items():
        if kind == "decimal":
            if identifier(table[name], overflow=False):
                raise ValueError(
                    f"Column {name} contains identifiers. Set types: {{{name}: text}}"
                )
            table = table.set_column(
                table.schema.get_field_index(name),
                name,
                exact_numbers(table[name].to_pylist(), name, required=True),
            )
    return table


# A source may be parsed more than once to align CSV part types. All
# attempts must observe the same bytes, including through custom readers.
capture = ContextVar("file_capture", default=None)


def changed(path):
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


def read_file(
    path,
    limit=None,
    *,
    delimiter=None,
    encoding="utf-8",
    header=True,
    types=None,
    text_columns=(),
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
            return json_table(text, limit)
        if encoding != "utf-8" or raw.startswith(codecs.BOM_UTF8):
            raw = text.encode()
        del text
        memory.check()
        table = csv_table(raw, header, delimiter, types, text_columns)
        return table if limit is None else table.slice(0, limit)
    if compression or kind not in (".parquet", ".avro", ".orc"):
        raise ValueError("Expected CSV, JSON, JSONL, Parquet, Avro or ORC")
    if isinstance(path, Path):
        source = path
        if fingerprints is not None or capture.get() is not None:
            # Parse the immutable bytes used for the receipt. Reopening a
            # shared path here can return a different generation of the file.
            raw = payload(path, fingerprints)
            source = io.BytesIO(raw) if kind == ".avro" else pa.BufferReader(raw)
    elif kind == ".parquet" and limit:
        source = io.BytesIO(path.read_bytes(sampled_parquet=True))
    else:
        raw = path.read_bytes()
        if fingerprints is not None:
            fingerprints[str(path)] = hashlib.sha256(raw).hexdigest()
        source = io.BytesIO(raw)
    if kind == ".parquet":
        file = parquet.ParquetFile(source)
        memory.check()
        if not limit:
            # Fixed-width columns require at least this many bytes decoded.
            width = sum(
                field.type.byte_width
                for field in file.schema_arrow
                if pa.types.is_integer(field.type) or pa.types.is_floating(field.type)
            )
            fixed = file.metadata.num_rows * width
            headroom = memory.check(extra_bytes=fixed)
            # With little room for decoding, collect progressively so a
            # single read cannot expand every row group before a check.
            if headroom is not None and headroom < 4 * max(
                fixed, file.metadata.num_rows * 8
            ):
                batches = []
                for batch in file.iter_batches():
                    batches.append(batch)
                    memory.check()
                return pa.Table.from_batches(batches, schema=file.schema_arrow)
            return file.read()
        batch = next(file.iter_batches(batch_size=limit), None)
        return (
            pa.Table.from_batches([batch])
            if batch is not None
            else file.schema_arrow.empty_table()
        )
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
        # ORC reports ns even for microsecond data. Iceberg v2 uses us.
        # Arrow's safe cast rejects any nonzero sub-microsecond digits.
        for i, field in enumerate(table.schema):
            if pa.types.is_timestamp(field.type) and field.type.unit == "ns":
                unit = pa.timestamp("us", tz=field.type.tz)
                table = table.set_column(
                    i, field.with_type(unit), table.column(i).cast(unit, safe=True)
                )
        return table
    from .avro import read_avro

    with source.open("rb") if isinstance(source, Path) else source as stream:
        return read_avro(stream, limit)
