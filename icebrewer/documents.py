"""UTF-8 documents and lossless, sentence-aligned character spans."""

import hashlib
import re
import threading
import unicodedata

import pyarrow as pa

from . import memory


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


# The character map of a PDF's font can name a control character for a space, as
# Chrome on a Mac prints one, and a Kangxi radical for the character like it.
PDF_CHARACTERS = {
    **{c: " " for c in (*range(32), *range(127, 160)) if c not in (10, 13)},
    0: None,
    **{c: unicodedata.normalize("NFKC", chr(c)) for c in range(0x2F00, 0x2FD6)},
}

# PDFium is not safe for two threads, not even on two documents.
PDFIUM = threading.Lock()


def joined(text):
    """The raw text of a page with the words which a line end divided made whole."""
    text = text.replace("\r\n", "\n")

    def hyphen(mark):
        # PDFium takes the hyphen away. Only between small letters is it sure
        # to be one which divides a word, not one of a name or a code.
        before = text[max(mark.start() - 1, 0) : mark.start()]
        after = text[mark.end() : mark.end() + 1]
        return "" if before.islower() and after.islower() else "-"

    return re.sub("[\x02\ufffe]\n?", hyphen, text)


def pdf_pages(source):
    """The text of each page of a PDF, of a path or of its bytes."""
    import pypdfium2

    with PDFIUM:
        document = pypdfium2.PdfDocument(source)
        count = len(document)
    pages = []
    try:
        for number in range(count):
            # One page at a time, so that others get their turn.
            with PDFIUM:
                page = document[number]
                try:
                    textpage = page.get_textpage()
                    try:
                        text = textpage.get_text_bounded(errors="surrogatepass")
                    finally:
                        textpage.close()
                finally:
                    page.close()
            pages.append(joined(text).translate(PDF_CHARACTERS))
            memory.check()
    finally:
        with PDFIUM:
            document.close()
    return pages


def read(path, root, payload=None):
    if path.suffix.lower() == ".pdf":
        try:
            import pypdfium2  # noqa: F401
        except ImportError:
            raise ValueError("Install icebrewer[pdf]") from None
        try:
            pages = pdf_pages(path if payload is None else payload)
        except memory.LimitExceeded:
            raise
        except Exception as e:
            if getattr(e, "err_code", None) == 4:  # FPDF_ERR_PASSWORD
                raise ValueError(
                    "The PDF needs a password. Save a copy without one"
                ) from None
            # Whatever else stops PDFium, the file is what to look at.
            raise ValueError(
                "Cannot read this PDF, which may be damaged. Open it and save a new copy"
            ) from None
        text = "\n\n".join(pages)
        del pages
        # A broken character map of a font gives halves of a surrogate pair,
        # which no table can hold.
        text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
        if not text.strip():
            raise ValueError("PDF has no extractable text")
    else:
        if payload is None:
            memory.check(extra_bytes=path.stat().st_size)
            payload = path.read_bytes()
        try:
            text = payload.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise ValueError(
                f"This document is not UTF-8 at byte {e.start}. "
                "Save it as UTF-8 and run again"
            ) from None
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
    r"""(?:(?<![.!?。！？])[.!?。！？]+["'’”)]*(?:\s+|$)|[。！？]+|\r?\n[ \t]*\r?\n\s*)"""
)


def spans(text, size, overlap):
    ends = [0]
    for end in [m.end() for m in BOUNDARY.finditer(text)] + [len(text)]:
        # Blank lines alone are no piece. They go with what follows or precedes.
        if text[ends[-1] : end].strip():
            ends.append(end)
        elif end == len(text):
            ends[-1] = end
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
    for name in ("piece_id", "position", "char_start", "char_end"):
        if name in data.column_names:
            raise ValueError(
                f"Split adds the column {name}, which is already there. "
                "Rename that column in a step before Split"
            )
    memory.check(extra_bytes=data["text"].nbytes)
    rows, texts, ids, positions, starts, stops = [], [], [], [], [], []
    for i, (doc, text) in enumerate(
        zip(data["document_id"].to_pylist(), data["text"].to_pylist())
    ):
        if isinstance(text, str) and not text.strip() and "path" in data.column_names:
            raise ValueError(
                f"Document {data['path'][i].as_py()} has no text. "
                "Add text to it or move it out of the folder"
            )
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
