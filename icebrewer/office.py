"""Word and PowerPoint files, read with the standard library: zip and XML."""

import io
import posixpath
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree
from xml.parsers import expat

from . import memory

PART_LIMIT = 64 * 1024**2  # One XML part, as it is unpacked.
TOTAL_LIMIT = 256 * 1024**2

DAMAGED = (
    "Cannot read this Word or PowerPoint file, which may be damaged or in the old "
    "format. Open it and save a new .docx or .pptx copy"
)
LOCKED = "The document needs a password. Save a copy without one"

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
DGM = "{http://schemas.openxmlformats.org/drawingml/2006/diagram}"


def no_doctype(*args):
    raise ValueError(DAMAGED)


class Package:
    """The parts of an Office file, with limits on what is unpacked."""

    def __init__(self, source):
        if isinstance(source, (str, Path)):
            memory.check(extra_bytes=Path(source).stat().st_size)
            source = Path(source).read_bytes()
        if source.startswith(b"\xd0\xcf\x11\xe0"):
            # A protected file and one of the old format look alike outside.
            locked = "EncryptedPackage".encode("utf-16-le") in source
            raise ValueError(LOCKED if locked else DAMAGED)
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(source))
        except (zipfile.BadZipFile, OSError):
            raise ValueError(DAMAGED) from None
        self.names = set(self.zip.namelist())
        self.total = 0

    def xml(self, name, needed=False):
        if name not in self.names:
            if needed:
                raise ValueError(DAMAGED)
            return None
        info = self.zip.getinfo(name)
        if info.flag_bits & 1:
            raise ValueError(LOCKED)
        self.total += info.file_size
        if info.file_size > PART_LIMIT or self.total > TOTAL_LIMIT:
            raise ValueError("This document is too large to read")
        # A tree takes several times the room of its XML.
        memory.check(extra_bytes=info.file_size * 8)
        try:
            data = self.zip.read(name)
            # A document type can name entities which grow without end.
            check = expat.ParserCreate()
            check.StartDoctypeDeclHandler = no_doctype

            def stop(*args):
                raise StopIteration

            check.StartElementHandler = stop
            try:
                check.Parse(data, True)
            except StopIteration:
                pass
            return ElementTree.fromstring(data)
        except (zipfile.BadZipFile, ElementTree.ParseError, expat.ExpatError, OSError):
            raise ValueError(DAMAGED) from None
        except (NotImplementedError, EOFError, RuntimeError):
            raise ValueError(DAMAGED) from None

    def relations(self, part):
        folder, name = posixpath.split(part)
        tree = self.xml(posixpath.join(folder, "_rels", name + ".rels"))
        found = {}
        for item in tree if tree is not None else ():
            if item.get("TargetMode") != "External":
                target = item.get("Target", "")
                target = (
                    target.lstrip("/")
                    if target.startswith("/")
                    else posixpath.normpath(posixpath.join(folder, target))
                )
                found[item.get("Id")] = (item.get("Type", "").rsplit("/", 1)[-1], target)
        return found


def number(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def table_text(rows):
    """A table as Markdown, row by row."""
    lines = []
    for i, row in enumerate(rows):
        cells = [c.replace("|", "\\|") for c in row]
        lines.append("| " + " | ".join(cells) + " |")
        if not i:
            lines.append("|" + " --- |" * len(row))
    return "\n".join(lines)


# Word


def letters(n, alphabet):
    text = ""
    while n > 0:
        n, i = divmod(n - 1, len(alphabet))
        text = alphabet[i] + text
    return text


def roman(n):
    text = ""
    for value, mark in zip(
        (1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1),
        "M CM D CD C XC L XL X IX V IV I".split(),
    ):
        while n >= value:
            n, text = n - value, text + mark
    return text


FORMATS = {
    "lowerLetter": lambda n: letters(n, "abcdefghijklmnopqrstuvwxyz"),
    "upperLetter": lambda n: letters(n, "ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
    "lowerRoman": lambda n: roman(n).lower(),
    "upperRoman": roman,
    "ganada": lambda n: letters(n, "가나다라마바사아자차카타파하"),
    "chosung": lambda n: letters(n, "ㄱㄴㄷㄹㅁㅂㅅㅇㅈㅊㅋㅌㅍㅎ"),
}


class Numbering:
    """The numbers which Word draws before the paragraphs of a list."""

    def __init__(self, tree):
        self.levels, self.lists, self.counts = {}, {}, {}
        if tree is None:
            return
        for item in tree.iter(W + "abstractNum"):
            levels = self.levels[item.get(W + "abstractNumId")] = {}
            for level in item.findall(W + "lvl"):

                def of(tag, default):
                    found = level.find(W + tag)
                    return default if found is None else found.get(W + "val", default)

                levels[number(level.get(W + "ilvl"))] = (
                    of("numFmt", "decimal"),
                    of("lvlText", ""),
                    # A start out of all measure would take forever to write out.
                    min(max(number(of("start", "1"), 1), 0), 32767),
                )
        for item in tree.iter(W + "num"):
            abstract = item.find(W + "abstractNumId")
            if abstract is not None:
                self.lists[item.get(W + "numId")] = abstract.get(W + "val")

    def mark(self, num, level):
        key = self.lists.get(num)
        levels = self.levels.get(key)
        if not levels or level not in levels:
            return "-"
        kind, text, start = levels[level]
        counts = self.counts.setdefault(key, {})
        counts[level] = counts.get(level, start - 1) + 1
        for deeper in [k for k in counts if k > level]:
            del counts[deeper]
        if kind in ("bullet", "none"):
            return "-"

        def of(match):
            i = int(match[1]) - 1
            kind, _, start = levels.get(i, ("decimal", "", 1))
            value = counts.get(i, start)
            return FORMATS.get(kind, str)(value)

        return re.sub(r"%([1-9])", of, text) or "-"


def styles(tree):
    """The heading level and the list of each paragraph style."""
    raw = {}
    for style in tree.iter(W + "style") if tree is not None else ():
        name = style.find(W + "name")
        name = "" if name is None else name.get(W + "val", "").lower()
        based = style.find(W + "basedOn")
        props = style.find(W + "pPr")
        level = None
        heading = re.fullmatch(r"heading ([1-9])", name)
        if heading:
            level = int(heading[1])
        elif name == "title":
            level = 1
        elif props is not None and props.find(W + "outlineLvl") is not None:
            value = number(props.find(W + "outlineLvl").get(W + "val"), 9)
            level = value + 1 if value < 9 else 0
        raw[style.get(W + "styleId")] = (
            level,
            None if props is None else props.find(W + "numPr"),
            None if based is None else based.get(W + "val"),
        )
    result = {}
    for key in raw:
        level = numbered = None
        seen, at = set(), key
        while at in raw and at not in seen:
            seen.add(at)
            own, own_number, at = raw[at]
            level = own if level is None else level
            numbered = own_number if numbered is None else numbered
        result[key] = level or 0, numbered
    return result


class Word:
    def __init__(self, source):
        package = Package(source)
        root = package.relations("")
        main = next(
            (t for kind, t in root.values() if kind == "officeDocument"),
            "word/document.xml",
        )
        tree = package.xml(main, needed=True)
        body = tree.find(W + "body")
        if body is None:
            raise ValueError(DAMAGED)
        parts = {kind: t for kind, t in package.relations(main).values()}
        self.styles = styles(package.xml(parts.get("styles", "")))
        self.numbering = Numbering(package.xml(parts.get("numbering", "")))
        self.notes, self.marks = {}, []
        for kind in ("footnotes", "endnotes"):
            found = package.xml(parts.get(kind, ""))
            for note in found if found is not None else ():
                if note.get(W + "type") in (None, "normal"):
                    self.notes[kind[:-1], note.get(W + "id")] = note
        # (type, level, text, rows, mark of the list)
        self.blocks = []
        self.walk(body)
        for i, note in enumerate(self.marks, 1):
            content = self.notes.get(note)
            text = "" if content is None else self.plain(content)
            if text:
                self.blocks.append(("note", 0, f"[{i}] {text}", None, ""))

    def plain(self, element):
        return " ".join(
            text for text, _ in map(self.paragraph, element.iter(W + "p")) if text
        )

    def paragraph(self, element):
        """Its text as accepted, and the text boxes anchored in it."""
        found, boxes = [], []

        def walk(node):
            for child in node:
                tag = child.tag
                if tag == W + "t":
                    found.append(child.text or "")
                elif tag in (W + "tab", W + "ptab"):
                    found.append(" ")
                elif tag in (W + "br", W + "cr"):
                    found.append("\n")
                elif tag == W + "noBreakHyphen":
                    found.append("-")
                elif tag in (W + "footnoteReference", W + "endnoteReference"):
                    note = tag[len(W) : -len("Reference")], child.get(W + "id")
                    if note in self.notes:
                        self.marks.append(note)
                        found.append(f"[{len(self.marks)}]")
                elif tag == W + "txbxContent":
                    boxes.append(child)
                elif tag == MC + "AlternateContent":
                    # The same drawing twice: the new form and a fallback.
                    choice = child.find(MC + "Choice")
                    walk(
                        choice
                        if choice is not None
                        else child.findall(MC + "Fallback")
                    )
                elif tag not in (
                    W + "del",
                    W + "moveFrom",
                    W + "pPr",
                    W + "rPr",
                    W + "instrText",
                ):
                    walk(child)

        walk(element)
        return "".join(found).strip(), boxes

    def walk(self, element):
        for child in element:
            tag = child.tag
            if tag == W + "p":
                self.add_paragraph(child)
            elif tag == W + "tbl":
                rows = []
                for row in child.iter(W + "tr"):
                    cells = [
                        " ".join(self.plain(cell).split())
                        for cell in row.iter(W + "tc")
                    ]
                    if any(cells):
                        rows.append(cells)
                if rows:
                    self.blocks.append(("table", 0, table_text(rows), rows, ""))
            elif tag == MC + "AlternateContent":
                choice = child.find(MC + "Choice")
                if choice is not None:
                    self.walk(choice)
            elif tag not in (W + "del", W + "moveFrom", W + "sectPr"):
                self.walk(child)

    def add_paragraph(self, element):
        props = element.find(W + "pPr")
        style = level = None
        numbered = None
        if props is not None:
            found = props.find(W + "pStyle")
            style = None if found is None else found.get(W + "val")
            numbered = props.find(W + "numPr")
            found = props.find(W + "outlineLvl")
            if found is not None:
                value = number(found.get(W + "val"), 9)
                level = value + 1 if value < 9 else 0
        own_level, own_number = self.styles.get(style, (0, None))
        level = own_level if level is None else level
        numbered = own_number if numbered is None else numbered
        text, boxes = self.paragraph(element)
        mark = ""
        if numbered is not None and text:
            num = numbered.find(W + "numId")
            depth = numbered.find(W + "ilvl")
            if num is not None and num.get(W + "val") != "0":
                depth = 0 if depth is None else number(depth.get(W + "val"))
                mark = self.numbering.mark(num.get(W + "val"), depth)
                if not level and mark == "-":
                    mark = "  " * depth + "-"
        if text:
            kind = "heading" if level else "text"
            if level:
                text = " ".join(text.split())
            self.blocks.append((kind, min(level, 6), text, None, mark))
        for box in boxes:
            self.walk(box)


# PowerPoint


class Deck:
    def __init__(self, source):
        package = self.package = Package(source)
        root = package.relations("")
        main = next(
            (t for kind, t in root.values() if kind == "officeDocument"),
            "ppt/presentation.xml",
        )
        tree = package.xml(main, needed=True)
        size = tree.find(P + "sldSz")
        self.size = (
            [9144000, 6858000]
            if size is None
            else [number(size.get("cx")), number(size.get("cy"))]
        )
        relations = package.relations(main)
        self.inherited = {}
        self.slides = []
        listed = tree.find(P + "sldIdLst")
        for position, item in enumerate(listed if listed is not None else (), 1):
            target = relations.get(item.get(R + "id"))
            if not target:
                raise ValueError(DAMAGED)
            slide = package.xml(target[1], needed=True)
            if slide.get("show") in ("0", "false"):
                continue
            parts = package.relations(target[1])
            kinds = {kind: t for kind, t in parts.values()}
            boxes = self.shapes(
                slide, parts, self.places(kinds.get("slideLayout")), []
            )
            boxes.sort(key=lambda b: not b["title"])
            self.slides.append(
                dict(
                    id=item.get("id"),
                    number=position,
                    boxes=boxes,
                    notes=self.notes(kinds.get("notesSlide")),
                )
            )
            memory.check()

    def places(self, layout):
        """Where the placeholders of a layout and of its master stand."""
        if layout in self.inherited:
            return self.inherited[layout]
        found = {}
        if layout:
            master = next(
                (
                    t
                    for kind, t in self.package.relations(layout).values()
                    if kind == "slideMaster"
                ),
                None,
            )
            for part in (master, layout):
                tree = self.package.xml(part) if part else None
                for shape in tree.iter(P + "sp") if tree is not None else ():
                    holder = shape.find(f"{P}nvSpPr/{P}nvPr/{P}ph")
                    place = self.place(shape.find(f"{P}spPr/{A}xfrm"))
                    if holder is not None and place:
                        found["type", holder.get("type", "body")] = place
                        found["idx", holder.get("idx", "0")] = place
        self.inherited[layout] = found
        return found

    @staticmethod
    def place(form):
        if form is None:
            return None
        at, size = form.find(A + "off"), form.find(A + "ext")
        if at is None or size is None:
            return None
        return [
            number(at.get("x")),
            number(at.get("y")),
            number(size.get("cx")),
            number(size.get("cy")),
        ]

    def shapes(self, element, parts, places, moves):
        tree = element.find(f"{P}cSld/{P}spTree")
        return self.group(element if tree is None else tree, parts, places, moves)

    def group(self, element, parts, places, moves):
        boxes = []
        for child in element:
            tag = child.tag
            if tag == MC + "AlternateContent":
                choice = child.find(MC + "Choice")
                if choice is not None:
                    boxes += self.group(choice, parts, places, moves)
                continue
            if tag == P + "grpSp":
                form = child.find(f"{P}grpSpPr/{A}xfrm")
                move = []
                if form is not None:
                    own = self.place(form)
                    off, ext = form.find(A + "chOff"), form.find(A + "chExt")
                    if own and off is not None and ext is not None:
                        move = [
                            (
                                own,
                                [
                                    number(off.get("x")),
                                    number(off.get("y")),
                                    number(ext.get("cx")) or own[2] or 1,
                                    number(ext.get("cy")) or own[3] or 1,
                                ],
                            )
                        ]
                boxes += self.group(child, parts, places, move + moves)
                continue
            if tag not in (P + "sp", P + "graphicFrame"):
                continue
            holder = child.find(f"*/{P}nvPr/{P}ph")
            kind = None if holder is None else holder.get("type", "body")
            if kind in ("sldNum", "dt"):
                continue
            name = child.find(f"*/{P}cNvPr")
            text, title = "", kind in ("title", "ctrTitle")
            if tag == P + "sp":
                body = child.find(P + "txBody")
                if body is not None:
                    text = self.text(body)
                form = child.find(f"{P}spPr/{A}xfrm")
            else:
                form = child.find(P + "xfrm")
                table = child.find(f"{A}graphic/{A}graphicData/{A}tbl")
                if table is not None:
                    rows = [
                        [
                            " ".join(self.text(cell).split())
                            for cell in row.findall(A + "tc")
                        ]
                        for row in table.findall(A + "tr")
                    ]
                    rows = [r for r in rows if any(r)]
                    text = table_text(rows) if rows else ""
                diagram = child.find(f"{A}graphic/{A}graphicData/{DGM}relIds")
                if diagram is not None:
                    data = parts.get(diagram.get(R + "dm"))
                    data = self.package.xml(data[1]) if data else None
                    if data is not None:
                        text = "\n".join(
                            t for t in map(self.line, data.iter(A + "p")) if t
                        )
            if not text:
                continue
            place = self.place(form)
            if place is None and holder is not None:
                place = places.get(("idx", holder.get("idx", "0"))) or places.get(
                    ("type", "title" if title else kind)
                )
            x, y, w, h = place or [0, 0, 0, 0]
            for (ox, oy, ow, oh), (cx, cy, cw, ch) in moves:
                x, y = ox + (x - cx) * ow / cw, oy + (y - cy) * oh / ch
                w, h = w * ow / cw, h * oh / ch
            boxes.append(
                dict(
                    id="" if name is None else name.get("id", ""),
                    x=round(x),
                    y=round(y),
                    w=round(w),
                    h=round(h),
                    text=text,
                    title=title,
                )
            )
        return boxes

    @staticmethod
    def line(paragraph):
        found = []
        for child in paragraph:
            if child.tag == A + "br":
                found.append("\n")
            elif child.tag in (A + "r", A + "fld"):
                found += [t.text or "" for t in child.findall(A + "t")]
        return "".join(found).strip()

    def text(self, body):
        return "\n".join(t for t in map(self.line, body.iter(A + "p")) if t)

    def notes(self, part):
        tree = self.package.xml(part) if part else None
        if tree is None:
            return ""
        found = []
        for shape in tree.iter(P + "sp"):
            holder = shape.find(f"{P}nvSpPr/{P}nvPr/{P}ph")
            body = shape.find(P + "txBody")
            if holder is not None and holder.get("type") == "body" and body is not None:
                found.append(self.text(body))
        return "\n".join(t for t in found if t)
