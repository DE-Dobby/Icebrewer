"""The part of a document which is read: how it is shown, chosen and found again."""

import os
import struct
import unicodedata
import zlib
from contextvars import ContextVar
from pathlib import Path

from . import connections, documents, formats, memory, office, own_files

KEYS = {
    ".pdf": ("box", "pages"),
    ".docx": ("blocks",),
    ".pptx": ("slides", "notes"),
    ".md": ("parts",),
    ".markdown": ("parts",),
    ".txt": ("parts",),
}
ID_LENGTH = 80
# The parts of the step whose files are being read, for documents.read.
CHOICES = ContextVar("parts", default=None)


def of_step(steps, key):
    """The parts which are chosen in the files a step reads from."""
    from . import files

    return {
        name: choice
        for k in files.ancestors(steps, key)
        for name, choice in steps.get(k, {}).get("parts", {}).items()
    }


class Missing(ValueError):
    """A chosen part is no longer in the file. The run must stop."""

    def __init__(self, message, parts=(), file=None):
        super().__init__(message)
        self.parts, self.file = list(parts), file


def missing_parts(error):
    """``{file, parts}`` of what stopped on a chosen part, for the screen."""
    while error is not None:
        if isinstance(error, Missing) and error.file:
            return dict(file=error.file, parts=error.parts)
        error = error.__cause__


def require(ok):
    if not ok:
        raise ValueError(
            "Cannot use this choice of parts. Choose the parts to read again"
        )


def box(value):
    require(
        isinstance(value, list)
        and len(value) == 4
        # A number read from a job file keeps its spelling in a float of its own.
        and all(
            isinstance(v, (int, float)) and type(v) is not bool and 0 <= v <= 1
            for v in value
        )
        and value[0] < value[2]
        and value[1] < value[3]
    )
    return [float(v) for v in value]


def check(name, choice):
    """The choice for the file ``name`` in one form, or why it cannot be used."""
    allowed = KEYS.get(Path(str(name)).suffix.lower())
    require(allowed and isinstance(choice, dict) and choice)
    require(set(choice) <= set(allowed))
    out = {}
    if "box" in choice:
        out["box"] = box(choice["box"])
    if "pages" in choice:
        require(isinstance(choice["pages"], dict))
        out["pages"] = {}
        for page, boxes in choice["pages"].items():
            require(str(page).isdecimal() and int(page) and isinstance(boxes, list))
            out["pages"][str(int(page))] = [box(b) for b in boxes]
    if "blocks" in choice:
        ids = choice["blocks"]
        require(isinstance(ids, list) and ids and all(isinstance(i, str) for i in ids))
        out["blocks"] = list(ids)
    if "slides" in choice:
        require(isinstance(choice["slides"], dict) and choice["slides"])
        out["slides"] = {}
        for slide, rest in choice["slides"].items():
            rest = rest or {}
            require(isinstance(rest, dict) and set(rest) <= {"without"})
            without = rest.get("without", [])
            require(isinstance(without, list))
            out["slides"][str(slide)] = {"without": [str(i) for i in without]}
    if "notes" in choice:
        require(type(choice["notes"]) is bool)
        out["notes"] = choice["notes"]
    if "parts" in choice:
        parts = choice["parts"]
        require(isinstance(parts, list) and parts)
        for part in parts:
            require(isinstance(part, dict) and part)
            require(all(isinstance(v, str) for v in part.values()))
            require(
                set(part) == {"heading"}
                or "text" in part
                and part["text"]
                and set(part) <= {"text", "before", "after"}
            )
        out["parts"] = [dict(p) for p in parts]
    return out


def checked(parts):
    """The ``parts`` of a step which reads files: a choice for each file."""
    require(isinstance(parts, dict))
    return {str(name): check(name, choice) for name, choice in parts.items()}


def same(name):
    return unicodedata.normalize("NFC", os.path.normpath(name))


def of(parts, name):
    """The choice for a file, or None, which reads it whole."""
    for key, choice in (parts or {}).items():
        if same(key) == same(name):
            return check(key, choice)


def known(parts, paths, root):
    """Stop where a choice names a file which the step does not read."""
    names = {
        same(str(p.relative_to(root)) if p.is_relative_to(root) else str(p))
        for p in paths
        if isinstance(p, Path)
    }
    for key in parts:
        if same(key) not in names:
            raise Missing(
                f"Parts are chosen for {key}, which is not among the files. "
                "Choose the parts to read again",
                file=key,
            )


# What a document holds


def unique(wanted, taken):
    name, i = wanted, 1
    while name in taken:
        i += 1
        name = f"{wanted} ({i})"
    taken.add(name)
    return name


def word_blocks(word):
    """The blocks of a Word file with ids which last through other edits."""
    taken, stack, blocks = set(), [], []
    for kind, level, text, rows, mark in word.blocks:
        if kind == "heading":
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, text))
            key = " > ".join(t for _, t in stack)
        else:
            start = " | ".join(rows[0]) if rows else text
            start = " ".join(start.split())[:ID_LENGTH]
            path = " > ".join(t for _, t in stack)
            if kind == "table":
                start = "table: " + start
            elif kind == "note":
                start = "note: " + start.partition(" ")[2]
            key = f"{path} | {start}" if path else start
        if kind == "heading":
            shown = f"{'#' * level} {mark + ' ' if mark not in ('', '-') else ''}{text}"
        elif mark:
            shown = f"{mark} {text}"
        else:
            shown = text
        plain = shown.lstrip("# ") if kind == "heading" else shown
        blocks.append(
            dict(
                id=unique(key, taken),
                type="table" if kind == "table" else "heading" if level else "text",
                level=level,
                text=plain,
                rows=rows or [],
                markdown=shown,
                listed=bool(mark) and kind == "text",
            )
        )
    return blocks


def word_text(blocks):
    text = []
    for i, block in enumerate(blocks):
        if i:
            text.append("\n" if block["listed"] and blocks[i - 1]["listed"] else "\n\n")
        text.append(block["markdown"])
    return "".join(text)


def chosen_blocks(blocks, ids):
    wanted, found, taken, under = set(ids), set(), [], 0
    for block in blocks:
        heading = block["type"] == "heading"
        if heading and under and block["level"] <= under:
            under = 0
        if block["id"] in wanted:
            found.add(block["id"])
            if heading and not under:
                under = block["level"]
            taken.append(block)
        elif under:
            taken.append(block)
    return taken, [i for i in ids if i not in found]


def sections(text):
    """``[{path, start, end}]`` of the Markdown headings of a text."""
    outline = documents.Headings(text)
    taken, stack, found = set(), [], []
    for line, level, title in outline.found:
        while stack and stack[-1][0] >= level:
            found[stack.pop()[1]]["end"] = outline.starts[line]
        path = " > ".join([found[i]["title"] for _, i in stack] + [title])
        stack.append((level, len(found)))
        found.append(
            dict(
                path=unique(path, taken),
                title=title,
                start=outline.starts[line],
                end=len(text),
            )
        )
    return [dict(path=f["path"], start=f["start"], end=f["end"]) for f in found]


def shared(a, b):
    return len(os.path.commonprefix([a, b]))


def place(text, part):
    """Where a passage which was dragged over stands now, or None."""
    wanted = part["text"].replace("\r\n", "\n")
    before, after = part.get("before", ""), part.get("after", "")
    scored = []
    at = text.find(wanted)
    while at >= 0 and len(scored) < 1000:
        end = at + len(wanted)
        score = shared(text[max(at - len(before), 0) : at][::-1], before[::-1])
        scored.append((score + shared(text[end : end + len(after)], after), at, end))
        at = text.find(wanted, at + 1)
    if not scored:
        return None
    best = max(s for s, _, _ in scored)
    found = [(a, b) for s, a, b in scored if s == best]
    # Two places which look the same all round cannot be told apart.
    return found[0] if len(found) == 1 else None


def text_parts(text, parts):
    text = text.replace("\r\n", "\n")
    headings = {h["path"]: h for h in sections(text)}
    spans, missing, dragged = [], [], 0
    for part in parts:
        if "heading" in part:
            found = headings.get(part["heading"])
            if found:
                spans.append((found["start"], found["end"]))
            else:
                missing.append(part["heading"])
        else:
            dragged += 1
            found = place(text, part)
            if found:
                spans.append(found)
            else:
                missing.append(f"text {dragged}")
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return "\n\n".join(text[a:b].strip() for a, b in merged), missing


def joined_pages(pages, numbers):
    """One text of the pages, and where each page which holds some begins."""
    text, starts, listed = [], [], []
    at = 0
    for page, number in zip(pages, numbers):
        starts.append(at)
        listed.append(number)
        text.append(page)
        at += len(page) + 2
    return "\n\n".join(text), starts, listed


def extract(suffix, source, choice):
    """``(text, page starts, page numbers, missing)`` of a PDF or Office file."""
    choice = choice or {}
    if suffix == ".docx":
        blocks = word_blocks(office.Word(source))
        missing = []
        if "blocks" in choice:
            blocks, missing = chosen_blocks(blocks, choice["blocks"])
        return word_text(blocks), None, None, missing
    deck = office.Deck(source)
    wanted = choice.get("slides")
    pages, numbers, missing = [], [], []
    ids = {slide["id"] for slide in deck.slides}
    missing += [f"slide {i}" for i in wanted or () if i not in ids]
    for slide in deck.slides:
        if wanted is not None and slide["id"] not in wanted:
            continue
        without = set((wanted or {}).get(slide["id"], {}).get("without", []))
        boxes = {b["id"] for b in slide["boxes"]}
        missing += [
            f"box {i} of slide {slide['number']}" for i in sorted(without - boxes)
        ]
        found = [b["text"] for b in slide["boxes"] if b["id"] not in without]
        if choice.get("notes") and slide["notes"]:
            found.append(slide["notes"])
        if found:
            pages.append("\n\n".join(found))
            numbers.append(slide["number"])
    return *joined_pages(pages, numbers), missing


# For the screen


def project_file(root, path):
    """A file of the project, named as from the folder of the job."""
    base = Path(root).resolve()
    full = base / str(path)
    if not full.exists():
        # A disk may hold the name in the other composed form.
        from . import files

        full = next(iter(files.matches(full, base)), full)
    if not full.resolve().is_relative_to(base) or not full.is_file():
        raise ValueError(f"Choose a file of the project: {path}")
    own_files.refuse(full, connections.bound_project() or base)
    if full.suffix.lower() not in KEYS:
        raise ValueError(f"Parts cannot be chosen in this kind of file: {path}")
    return full


def plain_text(full):
    try:
        return formats.payload(full).decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise ValueError(
            f"This document is not UTF-8 at byte {e.start}. "
            "Save it as UTF-8 and run again"
        ) from None


def outline(root, path):
    full = project_file(root, path)
    suffix = full.suffix.lower()
    if suffix == ".pdf":
        count, size = documents.pdf_size(formats.payload(full))
        return dict(kind="pdf", pages=count, size=size)
    if suffix == ".docx":
        keys = ("id", "type", "level", "text", "rows")
        blocks = word_blocks(office.Word(formats.payload(full)))
        return dict(kind="docx", blocks=[{k: b[k] for k in keys} for b in blocks])
    if suffix == ".pptx":
        deck = office.Deck(formats.payload(full))
        for slide in deck.slides:
            for item in slide["boxes"]:
                del item["title"]
        return dict(kind="pptx", size=deck.size, slides=deck.slides)
    text = plain_text(full).replace("\r\n", "\n")
    headings = sections(text) if suffix != ".txt" else []
    return dict(kind="text", text=text, headings=headings)


def read_parts(root, path, choice=None):
    full = project_file(root, path)
    if choice:
        choice = check(full.name, choice)
    text, _, _, missing = documents.read_document(full, formats.payload(full), choice)
    memory.check()
    return dict(text=text, missing=missing)


def png(width, height, stride, channels, pixels):
    """A PNG of rows of RGB or grey bytes."""
    colour = {1: 0, 3: 2, 4: 6}[channels]
    raw = b"".join(
        b"\0" + pixels[y * stride : y * stride + width * channels]
        for y in range(height)
    )

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, colour, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def part_files(root, pattern):
    """The files of a pattern of collect in which parts can be chosen."""
    from . import files

    base = Path(root).resolve()
    found = files.matches(files.pattern_for(base, str(pattern)), base)
    return dict(
        files=sorted(
            str(p.relative_to(base))
            for p in found
            if isinstance(p, Path)
            and p.suffix.lower() in KEYS
            and p.is_relative_to(base)
            and p.resolve().is_relative_to(base)
        )
    )


def page_image(root, path, page, width):
    full = project_file(root, path)
    if full.suffix.lower() != ".pdf" or type(page) is not int:
        raise ValueError(f"Choose a page of a PDF: {path}")
    width = max(100, min(int(width), 2000))
    return png(*documents.pdf_picture(formats.payload(full), page, width))
