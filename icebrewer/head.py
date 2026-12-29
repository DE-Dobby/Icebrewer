"""The first rows of a file, without reading the rest of it.

The editor shows them for a large file before anyone waits for all of its rows.
The rows go through the same parsers as a run. Only the types may differ, where
a value further down decides one, so `verify --sample` goes on reading it all.
"""

import bz2
import codecs
import gzip
import json
import lzma
import zlib

import pyarrow as pa

from . import files, formats, memory

BLOCK = 1024 * 1024
# How much text decides the types, and how much one row may take.
SAMPLE = 1024 * 1024
LONGEST = 16 * 1024 * 1024
TOO_LONG = "One row is too large to show the start of the file"


def opened(path):
    return path.open("rb")


def unpacked(file, codec, block):
    """The bytes of the file, block by block and decompressed."""
    if codec == ".zst":
        import zstandard

        frame, begun = None, False
        while data := file.read(min(block, 64 * 1024)):
            while data:
                frame = frame or zstandard.ZstdDecompressor().decompressobj()
                begun = True
                if text := frame.decompress(data):
                    yield text
                data = frame.unused_data if frame.eof else b""
                if frame.eof:
                    frame = None
        if frame or not begun:
            raise EOFError
        return
    if codec:
        kind = {".gz": gzip, ".bz2": bz2, ".xz": lzma}
        packed = kind[codec].open(file, mode="rb")
        if not packed.peek(1) and not file.tell():
            raise EOFError
        file = packed
    while data := file.read(block):
        yield data


def texts(file, codec, encoding, block):
    """The text of the file, block by block. A character cut in two waits."""
    decoder = codecs.getincrementaldecoder(encoding)()
    before = 0
    chunks = unpacked(file, codec, block)
    first = True
    while True:
        try:
            data = next(chunks, b"")
        except (OSError, EOFError, zlib.error, lzma.LZMAError) as exc:
            if not codec:
                raise
            raise ValueError("Invalid or truncated compressed file") from exc
        except Exception as exc:
            if codec != ".zst" or isinstance(exc, ValueError):
                raise
            raise ValueError("Invalid or truncated compressed file") from exc
        held = len(decoder.getstate()[0])
        try:
            text = decoder.decode(data, final=not data)
        except UnicodeDecodeError as exc:
            at = before - held + exc.start
            raise ValueError(f"Cannot decode {encoding} at byte {at}") from None
        before += len(data)
        memory.check()
        if first and text:
            text, first = text.removeprefix("\ufeff"), False
        if text:
            yield text
        if not data:
            return


def whole_rows(data, delimiter):
    """Where the last finished CSV row ends. A line break in quotes ends none."""
    end = start = 0
    boundaries = (ord(delimiter), 10, 13)
    while True:
        quote = data.find(b'"', start)
        stop = len(data) if quote < 0 else quote
        last = max(data.rfind(b"\n", start, stop), data.rfind(b"\r", start, stop))
        end = max(end, last + 1)
        if quote < 0:
            return end
        if quote > start and data[quote - 1] not in boundaries:
            # From here on no quote can be paired, and this says where it is.
            formats.validate_quotes(data, delimiter)
        closing = data.find(b'"', quote + 1)
        if closing < 0:
            return end
        start = closing + 1


def finished(data, header, delimiter):
    """The finished rows at the start of a CSV file. Quotes in the lines above a
    named header need not be paired. Nothing while that header is still to come."""
    start = 0
    if isinstance(header, list):
        found, _ = formats.seek_header(data, header, delimiter)
        if not found and len(formats.NEWLINE.findall(data)) < formats.HEADER_LINES:
            return b""
        _, start, _ = found or formats.find_header(data, header, delimiter)
    end = whole_rows(data[start:], delimiter)
    return data[: start + end] if end else b""


def like_before(table, like):
    """The types which a past run found in the whole file, where they fit."""
    for i, field in enumerate(table.schema):
        kind = like.field(field.name).type
        if field.type != kind:
            try:
                table = table.set_column(
                    i, field.with_type(kind), table.column(i).cast(kind)
                )
            except (pa.ArrowInvalid, pa.ArrowNotImplementedError):
                pass
    return table


def csv_rows(data, like, header=True, delimiter=",", types=None, text_columns=(), **kinds):
    table = formats.csv_table(data, header, delimiter, types, text_columns, **kinds)
    if like is None or like.names != table.column_names:
        return table
    text = {f.name for f in like if pa.types.is_string(f.type)} - set(types or {})
    decimals = {
        f.name: "decimal" for f in like if pa.types.is_decimal(f.type)
    } | (types or {})
    if text - set(text_columns) or decimals != (types or {}):
        try:
            table = formats.csv_table(
                data, header, delimiter, decimals, text | set(text_columns), **kinds
            )
        except memory.LimitExceeded:
            raise
        except ValueError:
            pass
    return like_before(table, like)


def json_rows(text):
    """The finished rows at the start of a JSON array or of JSON lines."""
    begin = len(text) - len(text.lstrip())
    if text[begin : begin + 1] != "[":
        return text[: text.rfind("\n") + 1]
    decoder, at, end = json.JSONDecoder(), begin + 1, begin + 1
    while True:
        while text[at : at + 1].isspace() or (at > begin + 1 and text[at : at + 1] == ","):
            at += 1
        try:
            _, at = decoder.raw_decode(text, at)
        except ValueError:
            break
        # A bare number may go on in the next block. Rows are objects.
        if at == len(text):
            break
        end = at
    return text[begin:end] + "]" if end > begin + 1 else ""


def parse(path, rows, like=None, *, block=BLOCK, **options):
    """At least `rows` rows of the start, or all of a file with fewer."""
    kind, codec = formats.extensions(path)
    if kind not in (".csv", ".tsv", ".json", ".jsonl"):
        return formats.read_file(path, rows, **options)
    options.pop("fingerprints", None)
    encoding = options.pop("encoding", "utf-8")
    if kind == ".tsv":
        options["delimiter"] = options.get("delimiter") or "\t"
    delimited = kind in (".csv", ".tsv")
    delimiter = options.get("delimiter") or ","
    options["delimiter"] = delimiter
    parts, size, wanted = [], 0, SAMPLE
    with opened(path) as file:
        source = texts(file, codec, encoding, block)
        while True:
            for part in source:
                parts.append(part)
                size += len(part)
                if size >= wanted:
                    break
            else:
                wanted = None  # Everything has been read.
            text = "".join(parts)
            parts = [text]
            if delimited:
                data = text.encode()
                if wanted:
                    data = finished(data, options.get("header"), delimiter)
                table = csv_rows(data, like, **options) if data or not wanted else None
            else:
                found = json_rows(text) if wanted else text
                table = formats.json_table(found, None) if found.strip() or not wanted else None
                if table is not None and like is not None:
                    for field in like:
                        if field.name not in table.column_names:
                            table = table.append_column(
                                field, pa.nulls(len(table), field.type)
                            )
                    known = [f for f in table.schema if f.name in like.names]
                    fits = like_before(table.select([f.name for f in known]), like)
                    for f in fits.schema:
                        i = table.schema.get_field_index(f.name)
                        table = table.set_column(i, f, fits.column(f.name))
            if table is not None and (not wanted or len(table) >= rows):
                return formats.microseconds(table)
            if table is None and size >= LONGEST:
                raise ValueError(TOO_LONG)
            wanted = size * 2


def top(path, step):
    """The first lines of a CSV file as UTF-8, and its delimiter."""
    kind, codec = formats.extensions(path)
    delimiter = step.get("delimiter") or ("\t" if kind == ".tsv" else ",")
    parts, size, lines = [], 0, 0
    with opened(path) as file:
        for text in texts(file, codec, step.get("encoding", "utf-8"), 64 * 1024):
            data = text.encode()
            # Where two parts meet, the end of one line may be cut in two.
            if parts and parts[-1].endswith(b"\r") and data.startswith(b"\n"):
                lines -= 1
            parts.append(data)
            size += len(data)
            lines += len(formats.NEWLINE.findall(data))
            if lines > formats.HEADER_LINES:
                break
            if size >= LONGEST:
                raise ValueError(TOO_LONG)
    return b"".join(parts), delimiter


def read(step, root, rows, like=None, record=None, only_new=False):
    """The first rows of a file step: of its first files by name, until enough.

    Files which were loaded before are not left out, since telling them apart
    would take reading all of them. Only those from before the header changed are."""
    with files.of_project(root):
        settings = formats.options(step)
        pattern = files.pattern_for(root, step["path"])
        paths = files.matches(pattern, root)
        first, count, known = [], 0, {}
        for path in paths:
            if only_new and files.lacks_names(path, step):
                continue
            first.append(path)
            if formats.extensions(path)[0] in formats.DOCUMENTS:
                break
            try:
                known[path] = table = parse(path, rows, like, **settings)
            except (ValueError, OSError):
                break  # Read once more below, where the error names its file.
            count += len(table)
            if count >= rows:
                break

        first = first or paths[:1]

        def reader(path, limit=None, **options):
            if options == settings and path in known:
                table = known[path]
            else:
                table = parse(path, rows, like, **options)
            return table if limit is None else table.slice(0, limit)

        types = step.get("types")
        if types and files.listed(step) and len(first) < len(paths):
            # A column may be in one of the files which are not read here.
            found = {c for table in known.values() for c in table.column_names}
            types = {k: v for k, v in types.items() if k in found}
            step = dict(step, types=types)
        return files._read(
            step, root, reader, rows, record, False, pattern, first
        )
