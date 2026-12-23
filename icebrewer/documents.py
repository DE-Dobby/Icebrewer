"""UTF-8 documents and lossless, sentence-aligned character spans."""

import hashlib
import io
import re

import pyarrow as pa

from . import memory


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def read(path, root, payload=None):
    if path.suffix.lower() == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ValueError("Install icebrewer[pdf]") from None
        pages = []
        for page in PdfReader(path if payload is None else io.BytesIO(payload)).pages:
            pages.append(page.extract_text() or "")
            memory.check()
        text = "\n\n".join(pages)
        del pages
        if not text.strip():
            raise ValueError("PDF has no extractable text")
    else:
        if payload is None:
            memory.check(extra_bytes=path.stat().st_size)
            payload = path.read_bytes()
        text = payload.decode("utf-8-sig")
    memory.check(extra_bytes=len(text))
    name = str(path.relative_to(root)) if path.is_relative_to(root) else str(path)
    return pa.table(
        {
            "document_id": [digest(name)],
            "path": [name],
            "text": [text],
            "content_hash": [digest(text)],
        }
    )


BOUNDARY = re.compile(
    r"""(?:[.!?。！？]+["'’”)]*(?:\s+|$)|[。！？]+|\r?\n[ \t]*\r?\n\s*)"""
)


def spans(text, size, overlap):
    ends = [0] + [m.end() for m in BOUNDARY.finditer(text)]
    if ends[-1] != len(text):
        ends.append(len(text))
    if not text:
        yield 0, 0
    i = 0
    while i < len(ends) - 1:
        start = max(0, i - overlap)
        j = i + 1
        while j + 1 < len(ends) and ends[j + 1] - ends[start] <= size:
            j += 1
        yield ends[start], ends[j]
        i = j


def split(data, step):
    if not {"text", "document_id"} <= set(data.column_names):
        raise ValueError("Split requires document_id and text")
    memory.check(extra_bytes=data["text"].nbytes)
    rows, texts, ids, positions, starts, stops = [], [], [], [], [], []
    for i, (doc, text) in enumerate(
        zip(data["document_id"].to_pylist(), data["text"].to_pylist())
    ):
        if not isinstance(text, str) or not text.strip() or doc is None:
            raise ValueError(f"Invalid document at row {i + 1}")
        seen = {}
        for pos, (a, b) in enumerate(spans(text, step["split"], step["overlap"])):
            piece = text[a:b]
            count = seen.get(piece, 0)
            seen[piece] = count + 1
            rows.append(i)
            texts.append(piece)
            ids.append(digest(f"{doc}:{count}:{piece}"))
            positions.append(pos)
            starts.append(a)
            stops.append(b)
            if len(rows) % 8192 == 0:
                memory.check()
    memory.check()
    out = data.drop(["text"]).take(pa.array(rows, pa.int64()))
    for name, values, dtype in [
        ("piece_id", ids, pa.string()),
        ("position", positions, pa.int64()),
        ("char_start", starts, pa.int64()),
        ("char_end", stops, pa.int64()),
        ("text", texts, pa.string()),
    ]:
        out = out.append_column(name, pa.array(values, dtype))
    return out
