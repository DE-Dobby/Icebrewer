"""The first lines of a CSV for the header box of a file step."""

import re
from collections import Counter
from pathlib import Path

from . import files, formats, head, i18n

# Lines which the box shows, unless the header stands further down.
SHOWN = 20
WIDEST = 200
# Files looked through for the one on which an earlier run stopped.
SEARCHED = 20


def usable(fields, width):
    """Whether a row can name the columns of rows this wide."""
    return (
        len(fields) == width
        and all(name.strip() for name in fields)
        and len(set(fields)) == width
    )


def misnamed(fields, width):
    """Whether this row looks like a header which has an empty name or one name
    twice, as an exported index column has. A title padded to the width has not."""
    empty = [i for i, name in enumerate(fields) if not name.strip()]
    return (
        len(fields) == width > 1
        and not usable(fields, width)
        and (len(empty) * 2 < width or empty == [0])
    )


def describe(data, delimiter, names=None):
    """The rows at the top, the likely header and where ``names`` stand."""
    rows = [
        (line, data[start:end].decode(errors="replace").strip("\r\n"), fields or [])
        for line, start, end, fields in formats.top_rows(data, delimiter)
    ]
    filled = [(line, fields) for line, text, fields in rows if text]
    if not filled:
        raise ValueError("Empty CSV file")
    counts = Counter(len(fields) for _, fields in filled)
    # Titles are often one cell, and there can be more of them than data.
    wide = {n: count for n, count in counts.items() if n > 1} or counts
    width = max(wide, key=lambda n: (wide[n], n))
    # A header with such names is not passed over: the next row would be data.
    guess = next(
        (
            line
            for line, fields in filled
            if usable(fields, width) or misnamed(fields, width)
        ),
        None,
    )
    # Titles can outnumber the rows of a short file and hide how wide it is.
    # A line fits as well where every row below it has as many fields.
    fits, below = set(), set()
    for line, fields in reversed(filled):
        if below == {len(fields)}:
            fits.add(line)
        if fields:
            below.add(len(fields))
    found, missing = None, []
    if names:
        row, missing = formats.seek_header(data, names, delimiter)
        found = row and row[0]
    last = max(SHOWN, (guess or 0) + 5, (found or 0) + 5)
    return dict(
        first=filled[0][0],
        width=width,
        guess=guess,
        found=found,
        missing=missing,
        lines=[
            dict(
                line=line,
                text=text[:WIDEST],
                fields=fields,
                usable=usable(fields, len(fields) if line in fits else width),
            )
            for line, text, fields in rows
            if line <= last
        ],
    )


def lacking(paths, step, names):
    """The last file without one of the names, for a history which names none."""
    for i in range(len(paths) - 1, max(-1, len(paths) - 1 - SEARCHED), -1):
        try:
            data, delimiter = head.top(paths[i], step)
            if not formats.seek_header(data, names, delimiter)[0]:
                return i
        except (ValueError, OSError):
            return i
    return -1


def stopped_by(said):
    """Whether a run stopped at a header, by what it said in any language."""
    return any(
        all(part in said for part in re.split(r"\{\w+\}", i18n.raised(lang)[key]))
        for lang in ("en", "ko")
        for key in ("headerMissing", "headerNone")
    )


def look(base, body):
    """Remote files are read only when the user asks for their lines."""
    step = body["steps"][body["key"]]
    pattern = files.pattern_for(base, step["path"])
    if not isinstance(pattern, Path) and not body.get("remote"):
        return dict(remote=True)
    with files.of_project(base):
        formats.options(step)
        listed = files.listed(step)
        paths = files.matches(pattern, base)
        if not paths:
            raise ValueError(f"No files match {files.shown(base, pattern)}")
        # The file on which the last run stopped, else the last by name.
        said = body.get("stopped") or ""
        names = [files.shown(base, path) for path in paths]
        stopped = stopped_by(said)
        # One name can end with another, as 11.csv does with 1.csv.
        found = [i for i, name in enumerate(names) if f"{name}: " in said]
        if found:
            i = max(found, key=lambda i: len(names[i]))
        else:
            i = lacking(paths, step, listed) if stopped and listed else -1
        data, delimiter = head.top(paths[i], step)
        return dict(
            describe(data, delimiter, listed),
            file=names[i],
            several=len(paths) > 1,
            stopped=stopped,
        )
