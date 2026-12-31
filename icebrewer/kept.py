"""Right answers kept from the search screen, in the list of questions.

The file belongs to its owner. A row is only added at its end, or that row taken
out again, so that every other byte stays as it was written.
"""

import codecs
import csv
import functools
import io
import os
import re
import tempfile
from pathlib import Path

from . import evaluation, files, own_files
from .state import nfc

FILE = "questions.csv"
NEEDED = ("question", "document")
NEWLINE = re.compile(rb"\r\n|\n|\r")


def listed(root, base, name):
    """The list which the job names from its folder, inside the project."""
    name = FILE if name is None or name == "" else name
    if not isinstance(name, str) or "\0" in name:
        raise ValueError("Name the CSV file of the search rule in questions")
    path = evaluation.listed(base, name).resolve()
    if not path.is_relative_to(Path(root).resolve()):
        raise ValueError(
            f"The questions file {name} is outside the project. "
            "Keep the list in the project folder"
        )
    if own_files.guarded(root) and own_files.own(path, Path(root).resolve()):
        raise ValueError(f"The questions file {name} is one of Icebrewer's own files")
    own_files.refuse(path, Path(root).resolve())
    if own_files.guarded(root) and path.suffix.lower() != ".csv":
        raise ValueError(f"The questions file {name} must be a .csv file")
    return path


def parsed(path, data):
    """The rows of a list which can be added to, the header first."""
    try:
        text = data.decode("utf-8-sig")
        if "\0" in text:
            raise UnicodeDecodeError("utf-8", data, data.index(b"\0"), 0, "")
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        return [row for row in reader if row]
    except UnicodeDecodeError as exc:
        row = data.count(b"\n", 0, exc.start) + 1
        raise ValueError(
            f"Cannot read the questions file {path} as UTF-8 at row {row}. "
            "In Excel, save the file as CSV UTF-8"
        ) from None
    except csv.Error:
        raise ValueError(
            f"Cannot read the rows of the questions file {path}. "
            "Open it and close the quotation mark which is left open"
        ) from None


def read(path):
    """The bytes, the file as it was found, the rows and the questions."""
    if not path.exists():
        return None, None, [], []
    try:
        before = files.stamp(path)
        data = path.read_bytes()
    except OSError:
        raise ValueError(
            f"Cannot read the questions file {path}. Check that the file exists"
        ) from None
    rows = parsed(path, data)
    if rows and any(rows[0].count(name) != 1 for name in NEEDED):
        raise ValueError(
            f"The first row of {path} must name the columns question and "
            f"document, with commas between them. It names "
            f"{', '.join(n for n in rows[0] if n)}"
        )
    filled = any(cell.strip() for row in rows[1:] for cell in row)
    return data, before, rows, evaluation.read_questions(path) if filled else []


def quiet(function):
    """Messages name the list from the job's folder."""

    @functools.wraps(function)
    def run(root, base, *args, **kwargs):
        with evaluation.within(base):
            return function(root, base, *args, **kwargs)

    return run


@quiet
def about(root, base, name=None, question=None):
    """Which list it is, how much it holds, and which documents it names as
    right answers of the question."""
    path = listed(root, base, name)
    found = read(path)[3]
    result = dict(file=shown(base, path), questions=len(found))
    if isinstance(question, str):
        asked = nfc(question.strip())
        result["kept"] = [
            document
            for item in found
            if nfc(item["question"]) == asked
            for document in item["documents"]
        ]
    return result


def shown(base, path):
    """The name by which the job would call the list."""
    return Path(os.path.relpath(path, Path(base).resolve())).as_posix()


def line(header, question, document, newline):
    values = [""] * len(header)
    values[header.index("question")] = question
    values[header.index("document")] = document
    out = io.StringIO()
    # With both characters, so that a cell which holds either one is quoted.
    csv.writer(out, lineterminator="\r\n").writerow(values)
    return out.getvalue()[:-2].encode() + newline


def cleaned(question, document):
    if not isinstance(question, str) or not question.strip():
        raise ValueError("Enter words to search for")
    if not isinstance(document, str) or not document.strip():
        raise ValueError("This piece names no document, so it cannot be kept")
    return tuple(
        value.encode("utf-8", "replace").decode().strip()
        for value in (question, document)
    )


@quiet
def keep(root, base, question, document, name=None):
    """Add the question with its document, unless the list has it already."""
    question, document = cleaned(question, document)
    path = listed(root, base, name)
    data, before, rows, found = read(path)
    kept = any(
        nfc(item["question"]) == nfc(question)
        and nfc(document) in map(nfc, item["documents"])
        for item in found
    )
    if not kept:
        if data is None:
            if path.suffix.lower() != ".csv":
                raise ValueError(
                    f"The questions file {path} is missing. Name a file "
                    "which ends in .csv"
                )
            # With the mark, so that Excel reads Korean as it is.
            new, newline = codecs.BOM_UTF8, b"\r\n"
        else:
            first = NEWLINE.search(data)
            new, newline = data, first[0] if first else b"\r\n"
        if not rows:
            rows = [list(NEEDED)]
            new += ",".join(NEEDED).encode() + newline
        # A file whose last row has no line end stays one.
        ended = new.endswith((b"\n", b"\r"))
        added = line(rows[0], question, document, b"")
        new += (b"" if ended else newline) + added + (newline if ended else b"")
        write(path, new, before)
    return dict(
        state="already" if kept else "saved",
        file=shown(base, path),
        questions=len(read(path)[3]),
    )


@quiet
def take_back(root, base, question, document, name=None):
    """Take out the row which ``keep`` added, and nothing else."""
    question, document = cleaned(question, document)
    path = listed(root, base, name)
    data, before, rows, _ = read(path)
    gone = ValueError(
        f"The row is no longer in {path} as it was saved. "
        "Delete it in the file if it should go"
    )
    if not rows:
        raise gone
    row = line(rows[0], question, document, b"")
    places = [
        m
        for m in re.finditer(re.escape(row) + rb"(\r\n|\n|\r|\Z)", data)
        if data[: m.start()].endswith((b"\n", b"\r", codecs.BOM_UTF8))
    ]
    if not places:
        raise gone
    start, end = places[-1].span()
    new = data[:start] + data[end:]
    if not places[-1][1]:
        new = re.sub(rb"(\r\n|\n|\r)\Z", b"", new)
    # The same bytes inside a cell of another row are not the row.
    wanted = parsed(path, row)[0]
    left = parsed(path, new)
    if len(left) != len(rows) - 1 or rows.count(wanted) != left.count(wanted) + 1:
        raise gone
    write(path, new, before)
    return dict(
        state="removed", file=shown(base, path), questions=len(read(path)[3])
    )


def write(path, data, before):
    """Replace the file as a whole, only if it is still the one which was read."""
    locked = ValueError(
        f"Cannot write the questions file {path}. Close it in Excel, "
        "make sure that it is not read-only and save again"
    )
    changed = ValueError(f"The questions file {path} was changed. Save again")
    # What Excel leaves beside a file which it has open.
    if (path.parent / f"~${path.name}").exists():
        raise locked
    temporary = None
    try:
        if before is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with open(path, "xb") as out:
                    out.write(data)
            except FileExistsError:
                raise changed from None
            return
        mode = path.stat().st_mode
        # Replacing would pass over this.
        if not mode & 0o222 or not os.access(path, os.W_OK):
            raise locked
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".", suffix=".tmp", delete=False
        ) as out:
            temporary = Path(out.name)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        temporary.chmod(mode & 0o777)
        if files.stamp(path) != before:
            raise changed
        os.replace(temporary, path)
    except OSError:
        raise locked from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
