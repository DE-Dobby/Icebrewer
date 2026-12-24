"""UTF-8 documents and lossless, sentence-aligned character spans."""

import hashlib
import re
import threading
import unicodedata
from bisect import bisect_left, bisect_right
from pathlib import Path

import pyarrow as pa

from . import formats, memory

# Where the pages of the PDFs read by this process begin, by name and text.
PAGES = {}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class UnreadableError(ValueError):
    """One document cannot be read, which says nothing about the others."""


def document_name(path, root):
    return str(path.relative_to(root)) if path.is_relative_to(root) else str(path)


def read_or_reason(path, root):
    """The row of one document, or why it cannot be read."""
    try:
        try:
            data = read(path, root, formats.payload(path))
        except PermissionError:
            raise UnreadableError("No permission to read this document") from None
        if not data["text"][0].as_py().strip():
            raise UnreadableError("This document has no text")
    except UnreadableError as exc:
        return None, str(exc)
    return data, None


def no_documents():
    return pa.table(
        {
            name: pa.array([], pa.string())
            for name in ("document_id", "path", "text", "content_hash")
        }
    )


# The character map of a PDF's font can name a control character for a space, as
# Chrome on a Mac prints one, and a Kangxi radical for the character like it.
PDF_CHARACTERS = {
    **{c: " " for c in (*range(32), *range(127, 160)) if c not in (10, 13)},
    0: None,
    **{c: unicodedata.normalize("NFKC", chr(c)) for c in range(0x2F00, 0x2FD6)},
}

# PDFium is not safe for two threads, not even on two documents.
PDFIUM = threading.Lock()


def whole_words(text):
    """The raw text of a page with the words which a line end divided made whole."""
    text = text.replace("\r\n", "\n")

    def hyphen(mark):
        # PDFium takes the hyphen away. Only between small letters is it sure
        # to be one which divides a word, not one of a name or a code.
        before = text[max(mark.start() - 1, 0) : mark.start()]
        after = text[mark.end() : mark.end() + 1]
        return "" if before.islower() and after.islower() else "-"

    return re.sub("[\x02\ufffe]\n?", hyphen, text)


def pdf_failure(e):
    """The sentence for what stopped PDFium."""
    if getattr(e, "err_code", None) == 4:  # FPDF_ERR_PASSWORD
        return UnreadableError("The PDF needs a password. Save a copy without one")
    # Whatever else stops it, the file is what to look at.
    return UnreadableError(
        "Cannot read this PDF, which may be damaged. Open it and save a new copy"
    )


def with_page(source, number, use):
    """Open a PDF, and give ``use`` the document and one of its pages."""
    try:
        import pypdfium2
    except ImportError:
        raise ValueError("Install icebrewer[pdf]") from None
    try:
        with PDFIUM:
            document = pypdfium2.PdfDocument(source)
            try:
                if not 0 < number <= len(document):
                    raise IndexError(number)
                page = document[number - 1]
                try:
                    return use(document, page)
                finally:
                    page.close()
            finally:
                document.close()
    except memory.LimitExceeded:
        raise
    except Exception as e:
        raise pdf_failure(e) from None


def pdf_size(source):
    """The number of pages and the size of the first, as it is shown."""
    return with_page(source, 1, lambda d, p: (len(d), list(p.get_size())))


def pdf_picture(source, number, width):
    """``(width, height, stride, channels, pixels)`` of a page as it is shown."""

    def draw(document, page):
        wide, high = page.get_size()
        scale = min(width / wide, 4000 / high)
        memory.check(extra_bytes=int(wide * scale * high * scale) * 8)
        bitmap = page.render(scale=scale, rev_byteorder=True)
        try:
            return (
                bitmap.width,
                bitmap.height,
                bitmap.stride,
                bitmap.n_channels,
                bytes(bitmap.buffer),
            )
        finally:
            bitmap.close()

    return with_page(source, number, draw)


def page_lines(page, textpage):
    """Each line of a page with where its middle is, as shares of the picture."""
    import ctypes

    from pypdfium2 import raw

    size = 1_000_000
    x, y = ctypes.c_int(), ctypes.c_int()

    def shown(px, py):
        raw.FPDF_PageToDevice(page, 0, 0, size, size, 0, px, py, x, y)
        return x.value / size, y.value / size

    line, extent, last = [], None, None
    lines, divided = [], False

    def end(separator):
        nonlocal line, extent, last
        if line:
            middle = None
            if extent:
                middle = ((extent[0] + extent[2]) / 2, (extent[1] + extent[3]) / 2)
            lines.append(("".join(line), middle, separator))
        line, extent, last = [], None, None

    for i in range(textpage.count_chars()):
        code = raw.FPDFText_GetUnicode(textpage, i)
        if code in (10, 13):
            end("\n")
            divided = False
            continue
        char = chr(code) if code < 0x110000 else "\ufffd"
        if divided and char.isspace():
            end(" ")
            divided = False
            continue
        if char in "\x02\ufffe":
            divided = True
        elif not divided and not char.isspace():
            left, bottom, right, top = textpage.get_charbox(i)
            if right > left or top > bottom:
                a, b = shown(left, bottom), shown(right, top)
                here = [
                    min(a[0], b[0]),
                    min(a[1], b[1]),
                    max(a[0], b[0]),
                    max(a[1], b[1]),
                ]
                # Cells and columns which PDFium gives on one line stay apart.
                height = max(right - left, top - bottom)
                if last is not None and left - last > 3 * height:
                    end(" ")
                last = right
                extent = (
                    here
                    if extent is None
                    else [*map(min, extent[:2], here[:2]), *map(max, extent[2:], here[2:])]
                )
        line.append(char)
    end("\n")
    return lines


def inside(middle, boxes):
    return middle is not None and any(
        left <= middle[0] <= right and top <= middle[1] <= bottom
        for left, top, right, bottom in boxes
    )


def pdf_pages(source, choice=None):
    """The text of each page of a PDF, of a path or of its bytes.

    With a ``choice`` only the lines whose middle stands in its boxes.
    """
    import pypdfium2

    choice = choice or {}
    with PDFIUM:
        document = pypdfium2.PdfDocument(source)
        count = len(document)
    pages = []
    try:
        for number in range(count):
            boxes = choice.get("pages", {}).get(
                str(number + 1), [choice["box"]] if "box" in choice else None
            )
            # One page at a time, so that others get their turn.
            with PDFIUM:
                page = document[number]
                try:
                    textpage = page.get_textpage()
                    try:
                        if boxes is None:
                            text = textpage.get_text_bounded(errors="surrogatepass")
                        else:
                            text = "".join(
                                line + separator
                                for line, middle, separator in page_lines(
                                    page, textpage
                                )
                                if inside(middle, boxes)
                            ).rstrip()
                    finally:
                        textpage.close()
                finally:
                    page.close()
            pages.append(whole_words(text).translate(PDF_CHARACTERS))
            memory.check()
    finally:
        with PDFIUM:
            document.close()
    return pages


def read(path, root, payload=None, parts=None):
    """One row of a document: whole, or what ``parts`` chooses for it."""
    from . import chosen

    name = document_name(path, root)
    choice = chosen.of(chosen.CHOICES.get() if parts is None else parts, name)
    text, starts, numbers, missing = read_document(path, payload, choice)
    if missing:
        raise chosen.Missing(
            f"Cannot find {', '.join(missing)} in this file. "
            "Choose the parts to read again",
            missing,
            name,
        )
    if choice and not text.strip():
        raise chosen.Missing("The chosen parts hold no text", file=name)
    memory.check(extra_bytes=len(text))
    content = digest(text)
    if starts is not None:
        PAGES[name, content] = starts, list(numbers)
    return pa.table(
        {
            "document_id": [digest(name)],
            "path": [name],
            "text": [text],
            "content_hash": [content],
        }
    )


def read_document(path, payload, choice):
    """``(text, page starts, page numbers, missing parts)`` of a document."""
    from . import chosen

    suffix = path.suffix.lower()
    starts = numbers = None
    missing = []
    if suffix == ".pdf":
        try:
            import pypdfium2  # noqa: F401
        except ImportError:
            raise ValueError("Install icebrewer[pdf]") from None
        try:
            source = path if payload is None else payload
            pages = pdf_pages(source, choice) if choice else pdf_pages(source)
        except memory.LimitExceeded:
            raise
        except Exception as e:
            raise pdf_failure(e) from None
        # A broken character map of a font gives halves of a surrogate pair,
        # which no table can hold.
        pages = [
            p.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
            for p in pages
        ]
        if choice:
            missing = [
                f"page {n}" for n in choice.get("pages", {}) if int(n) > len(pages)
            ]
        text, starts, numbers = chosen.joined_pages(pages, range(1, len(pages) + 1))
        del pages
        if not text.strip() and not choice:
            raise UnreadableError("PDF has no extractable text")
    elif suffix in (".docx", ".pptx"):
        try:
            text, starts, numbers, missing = chosen.extract(
                suffix, path if payload is None else payload, choice
            )
        except (memory.LimitExceeded, chosen.Missing, OSError):
            raise
        except ValueError as e:
            raise UnreadableError(str(e)) from None
        except Exception:
            # XML which is nested without end, or not as the form says.
            from .office import DAMAGED

            raise UnreadableError(DAMAGED) from None
        if not text.strip() and not choice:
            raise UnreadableError("The document has no text")
    else:
        if payload is None:
            memory.check(extra_bytes=path.stat().st_size)
            payload = path.read_bytes()
        try:
            text = payload.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise UnreadableError(
                f"This document is not UTF-8 at byte {e.start}. "
                "Save it as UTF-8 and run again"
            ) from None
        if choice:
            text, missing = chosen.text_parts(text, choice["parts"])
    return text, starts, numbers, missing


def page_starts(name, text, root, looked, parts=None):
    """Where the pages of a PDF or a slide deck begin and their numbers, or None when the file cannot show it.

    The text may come from a saved table, so the PDF is looked up again and
    counts only while it still reads as this text.
    """
    content = digest(text)
    # A table with a row for each page must not read the file for each row.
    if (name, content) not in PAGES and name not in looked:
        looked.add(name)
        path = Path(root) / name
        try:
            if not path.is_file():
                return None
            read(path, Path(root), formats.payload(path), parts or {})
        except memory.LimitExceeded:
            raise
        except (OSError, ValueError):
            # The text is whole without the file, which may since be damaged,
            # locked or closed to us.
            return None
    return PAGES.get((name, content))


ATX = re.compile(r" {0,3}(#{1,6})(?![^ \t])(.*)")
FENCE = re.compile(r"\s*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?(`{3,}|~{3,})(.*)$")
UNDERLINE = re.compile(r" {0,3}(=+|-+)[ \t]*$")
# Lines which begin something else than a paragraph, so no underline heads them.
NO_PARAGRAPH = re.compile(r" {0,3}(?:(?:[-*+]|\d{1,9}[.)])(?:\s|$)|[>|<])")
# HTML in which a # is no heading, to its own closing mark.
HIDDEN = re.compile(r" {0,3}<(?:(!--)|(pre|script|style|textarea)(?![\w-]))", re.I)
BREAK = re.compile(r" {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")


WIKI = re.compile(r"!?\[\[(?:[^\[\]|]*\|)?([^\[\]|]+)\]\]")
WIKI_RUN = re.compile(
    rf"(?<![A-Za-z0-9_)\]])(?:{WIKI.pattern})+(?!\(|\[(?!\[))"
)


def shown(line):
    """Whether a line holds more than HTML comments."""
    return bool(re.sub(r"<!--.*?(?:-->|$)", "", line).strip())


def words(heading):
    """A heading without the marks of Markdown."""
    # No real heading is so long, and the patterns below would take long on it.
    if len(heading) > 1000:
        return " ".join(heading.split())
    code = []

    def keep(match):
        code.append(match[2].strip())
        return f"\0{len(code) - 1}\0"

    text = re.sub(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", keep, heading.replace("\0", ""))
    text = re.sub(r"<!--.*?-->", "", text).rstrip()
    text = re.sub(r"[ \t]*\{#[^{}]*\}$", "", text)
    # A wiki link says its alias where it has one. Behind a name it is code, and
    # before an address or a reference the brackets belong to a plain link.
    text = WIKI_RUN.sub(lambda run: WIKI.sub(r"\1", run[0]), text)
    text = re.sub(
        r"!?\[((?:[^\[\]]|\[[^\]]*\])*)\](?:\([^()]*(?:\([^()]*\))?[^()]*\)|\[[^\]]*\])",
        r"\1",
        text,
    )
    text = re.sub(r"<((?:https?|mailto):[^<>\s]+)>", r"\1", text)
    text = re.sub(
        r"</?(?:a|b|i|em|strong|code|span|sub|sup|br|img|u|s|kbd|mark)\b[^<>]*>",
        "",
        text,
    )
    for mark in (r"\*{1,3}", "~~", r"(?<!\w)_{1,3}"):
        after = r"(?!\w)" if "_" in mark else ""
        closing = mark.replace(r"(?<!\w)", "")
        text = re.sub(
            rf"(?<!\\)({mark})(?=[^\s])(.*?[^\s\\]){closing}{after}", r"\2", text
        )
    text = re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", text)
    text = re.sub("\0(\\d+)\0", lambda m: code[int(m[1])], text)
    return " ".join(text.split())


class Headings:
    """Which Markdown headings are in force at each line of a document."""

    def __init__(self, text):
        self.text = text
        self.starts, self.content, self.paths = [], [], []
        # (line, level, title) of each heading.
        self.found = []
        stack, paragraph, path = [], [], None
        fence = other = hidden = None
        lines = re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$", text)
        meta = front_matter(lines)
        offset = 0

        def head(level, title, line):
            nonlocal path
            self.found.append((line, level, words(title)))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, words(title)))
            path = " > ".join(title for _, title in stack if title) or None

        for number, raw in enumerate(lines):
            line = raw.rstrip("\r\n")
            if not number:
                line = line.removeprefix("\ufeff")
            self.starts.append(offset)
            offset += len(raw)
            content = bool(line.strip()) and number >= meta
            if number < meta:
                pass
            elif fence:
                closing = FENCE.match(line)
                if (
                    closing
                    and closing[1].startswith(fence)
                    and not closing[2].strip()
                    and line.lstrip().startswith(fence)
                ):
                    fence = None
            elif hidden:
                # Nobody sees a comment, so it begins no section of a piece.
                if hidden == "-->":
                    content = shown(line.partition("-->")[2])
                if hidden in line.lower():
                    hidden = None
            elif block := HIDDEN.match(line):
                end = "-->" if block[1] else f"</{block[2].lower()}>"
                if end not in line.lstrip()[2:].lower():
                    hidden = end
                if block[1]:
                    content = shown(line)
                paragraph, other = [], None
            elif (opening := FENCE.match(line)) and not (
                opening[1][0] == "`" and "`" in opening[2]
            ):
                fence, paragraph, other = opening[1], [], None
            elif not line.strip():
                paragraph, other = [], None
            elif heading := ATX.match(line):
                title = heading[2].strip(" \t")
                # Closing marks stand alone behind the words.
                bare = title.rstrip("#")
                if not bare or bare[-1] in " \t":
                    title = bare.rstrip(" \t")
                head(len(heading[1]), title, number)
                paragraph, other = [], None
                content = False
            elif paragraph and (underline := UNDERLINE.match(line)):
                title = " ".join(lines[i].strip() for i in paragraph)
                head(1 if underline[1][0] == "=" else 2, title, paragraph[0])
                for i in paragraph:
                    self.content[i], self.paths[i] = False, path
                paragraph, content = [], False
            elif BREAK.match(line):
                paragraph, other = [], None
                content = False
            elif NO_PARAGRAPH.match(line):
                paragraph, other = [], True
            elif not other and (paragraph or not line.startswith(("    ", "\t"))):
                paragraph.append(number)
            self.content.append(content)
            self.paths.append(path)

    def at(self, start, end):
        """The path at the first line of a piece which is not a heading."""
        first = max(bisect_right(self.starts, start) - 1, 0)
        for i in range(first, len(self.starts)):
            if self.starts[i] >= end:
                break
            stop = self.starts[i + 1] if i + 1 < len(self.starts) else len(self.text)
            if (
                self.content[i]
                and self.text[max(start, self.starts[i]) : min(end, stop)].strip()
            ):
                return self.paths[i]
            first = i
        return self.paths[first] if self.paths else None


def front_matter(lines):
    """How many lines at the top are front matter."""
    if len(lines) > 1 and lines[0].removeprefix("\ufeff").rstrip() == "---":
        if lines[1].strip():
            for i, line in enumerate(lines[1:], 2):
                if line.rstrip() in ("---", "..."):
                    return i
    return 0


BOUNDARY = re.compile(
    r"""(?:(?<![.!?。！？])[.!?。！？]+["'’”)]*(?:\s+|$)|[。！？]+|\r?\n[ \t]*\r?\n\s*)"""
)


# A sentence up to this many characters, or up to split where that is more, stays
# whole. The model reads about one token for a character at most, and 512 of them.
WHOLE = 500


# One or more Markdown heading lines and nothing else.
ONLY_HEADINGS = re.compile(r"(?:\s*#{1,6}[ \t][^\n]*)+\s*")


def joined(text, at):
    """Whether a cut here would part a letter from what completes it."""
    after = text[at]
    return (
        unicodedata.category(after).startswith("M")
        # The vowel and the final consonant of a decomposed Hangul syllable.
        or "\u1160" <= after <= "\u11ff"
        or "\ud7b0" <= after <= "\ud7ff"
        or "\u1100" <= text[at - 1] <= "\u115f"
        or "\ua960" <= text[at - 1] <= "\ua97f"
    )


def parts(text, start, end, limit):
    """Where to cut a sentence which is too long, the last end included."""
    last = start + len(text[start:end].rstrip()) - 1
    while end - start > limit:
        # A part holds more than white space, and so does what follows it.
        first = start
        while first < last and text[first].isspace():
            first += 1
        low, high = first + 1, min(start + limit, last)
        if low > high:
            # So much white space fits in no part with a word. It stays with
            # one, which the model reads as if the space were short.
            if first >= last:
                break
            high = min(first + limit, last)
        window = text[low - 1 : high]
        cut = max(window.rfind("\n"), window.rfind("\r")) + low
        if cut > low and text[cut - 1] == "\r" and text[cut : cut + 1] == "\n":
            cut -= 1
        if cut < low:
            cut = next((i for i in range(high, low - 1, -1) if text[i - 1].isspace()), 0)
        if not cut:
            cut = next(
                (i for i in range(high, low - 1, -1) if not joined(text, i)), high
            )
        yield cut
        start = cut
    yield end


def spans(text, size, overlap):
    limit = max(size, WHOLE)
    ends = [0]
    for end in [m.end() for m in BOUNDARY.finditer(text)] + [len(text)]:
        # Blank lines alone are no piece. They go with what follows or precedes.
        if text[ends[-1] : end].strip():
            # A heading which would be a piece of its own, without what it is
            # the heading of, stays with that.
            if (
                len(ends) > 1
                and end - ends[-2] > limit
                and ONLY_HEADINGS.fullmatch(text, ends[-2], ends[-1])
            ):
                del ends[-1]
            ends.extend(parts(text, ends[-1], end, limit))
        elif end == len(text):
            ends[-1] = end
    if not text:
        yield 0, 0
    i = 0
    while i < len(ends) - 1:
        # Repeat fewer sentences where all of them would make the piece too long.
        start = min(i, max(0, i - overlap, bisect_left(ends, ends[i + 1] - limit)))
        j = i + 1
        while j + 1 < len(ends) and ends[j + 1] - ends[start] <= size:
            j += 1
        yield ends[start], ends[j]
        i = j


def split(data, step, root=None):
    cite = step.get("cite", False)
    if not {"text", "document_id"} <= set(data.column_names):
        raise ValueError("Split requires document_id and text")
    added = ("piece_id", "position", "char_start", "char_end")
    for name in added + (("heading", "page") if cite else ()):
        if name in data.column_names:
            raise ValueError(
                f"Split adds the column {name}, which is already there. "
                "Rename that column in a step before Split"
            )
    memory.check(extra_bytes=data["text"].nbytes)
    rows, texts, ids, positions, starts, stops = [], [], [], [], [], []
    headings, pages = [], []
    paths = data["path"].to_pylist() if cite and "path" in data.column_names else []
    # A document may come in several rows, such as one row for each page.
    documents = {}
    looked = set()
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
        seen = documents.setdefault(str(doc), {})
        path = paths[i] if paths and isinstance(paths[i], str) else ""
        outline = paging = None
        if path.lower().endswith((".md", ".markdown", ".docx")):
            outline = Headings(text)
        elif path.lower().endswith((".pdf", ".pptx")):
            paging = page_starts(
                path, text, root or Path.cwd(), looked, step.get("_parts")
            )
        for a, b in spans(text, step["split"], step["overlap"]):
            piece = text[a:b]
            count = seen.get(piece, 0)
            seen[piece] = count + 1
            pos = seen[None] = seen.get(None, -1) + 1
            if cite:
                headings.append(outline.at(a, b) if outline else None)
                first = a + len(piece) - len(piece.lstrip())
                pages.append(
                    paging[1][bisect_right(paging[0], first) - 1] if paging else None
                )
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
        *(
            [("heading", headings, pa.string()), ("page", pages, pa.int64())]
            if cite
            else []
        ),
    ]:
        out = out.append_column(name, pa.array(values, dtype))
    return out
