"""Whether search finds the right documents, measured with a list of questions."""

import csv
import glob
import hashlib
import io
import os
from contextlib import contextmanager
from pathlib import Path

from . import connections, files, formats, memory, own_files
from .state import nfc

TOP = 3
# Places which are held at once, a question times a row.
PLACES = 2_000_000
# Questions which the message of a failed check names, and which are kept.
NAMED = 3
KEPT = 100


@contextmanager
def within(base):
    """Say the files of the project by their names in it: the folders above may
    hold the name of a person or a company."""
    try:
        yield
    except memory.LimitExceeded:
        raise
    except ValueError as exc:
        message = str(exc)
        for folder in (Path(base).resolve(), Path(base)):
            if folder != Path("."):
                message = message.replace(str(folder) + os.sep, "")
        if message == str(exc):
            raise
        raise ValueError(message) from None


def settings(rule):
    """The questions file, top and min of a search rule."""
    if not isinstance(rule, dict) or not (
        {"questions", "min"} <= set(rule) <= {"questions", "top", "min"}
    ):
        raise ValueError(
            "The search rule needs questions, which is a CSV file, and min, "
            "and may have top"
        )
    path, top, least = rule["questions"], rule.get("top", TOP), rule["min"]
    if not isinstance(path, str) or not path.strip():
        raise ValueError("Name the CSV file of the search rule in questions")
    if type(top) is bool or not isinstance(top, int) or top < 1:
        raise ValueError("top of the search rule must be a positive whole number")
    if type(least) is bool or not isinstance(least, int) or least < 0:
        raise ValueError("min of the search rule must be a whole number, 0 or more")
    return path, int(top), int(least)


def listed(base, path):
    """The file of questions which a job names from its folder. A disk may hold
    its name in the other composed form, as with the files of collect."""
    full = Path(base) / path
    if not full.exists() and not glob.has_magic(str(path)):
        full = next(iter(files.matches(full, Path(base))), full)
    return full


def digest(path):
    """What decides whether a loaded table was checked with these questions."""
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def data_only(path):
    """Refuse what is no list of questions before an error could quote it, where
    others than the owner of the server work."""
    root = connections.bound_project()
    if not own_files.guarded(root):
        return
    own_files.refuse(path, root)
    if path.suffix.lower() != ".csv":
        raise ValueError(f"The questions file {path.name} must be a .csv file")


def read_questions(path):
    """``[{question, documents, row}]`` of a CSV, one for each question."""
    path = Path(path)
    data_only(path)
    try:
        before = files.stamp(path)
        data = path.read_bytes()
        if files.stamp(path) != before:
            raise formats.changed(path)
    except OSError:
        raise ValueError(
            f"Cannot read the questions file {path}. Check that the file exists"
        ) from None
    try:
        text = data.decode("utf-8-sig")
        if "\0" in text:  # UTF-16 without a mark decodes, to nothing useful.
            raise UnicodeDecodeError("utf-8", data, data.index(b"\0"), 0, "")
    except UnicodeDecodeError as exc:
        row = data.count(b"\n", 0, exc.start) + 1
        raise ValueError(
            f"Cannot read the questions file {path} as UTF-8 at row {row}. "
            "In Excel, save the file as CSV UTF-8"
        ) from None
    needed = ("question", "document")
    try:
        if not text.strip():
            table = None
        else:
            # All as text and the first row as data: other columns, also ones
            # without a name, are not looked at.
            first = next(filter(None, csv.reader(io.StringIO(text, newline=""))), [])
            table = formats.csv_table(
                text.encode(),
                False,
                ",",
                text_columns=[f"f{i}" for i in range(len(first))],
            )
    except memory.LimitExceeded:
        raise
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None
    names, values = [], []
    if table is not None:
        names, *values = zip(*(column.to_pylist() for column in table.columns))
        if any(names.count(name) != 1 for name in needed):
            raise ValueError(
                f"The first row of {path} must name the columns question and "
                f"document, with commas between them. It names "
                f"{', '.join(str(n) for n in names if n)}"
            )
    # Rows as Excel counts them. The reader passes over empty lines.
    rows = []
    try:
        records = csv.reader(io.StringIO(text, newline=""))
        rows = [n for n, record in enumerate(records, 1) if record][1:]
    except csv.Error:
        pass
    if len(rows) != len(values):
        rows = range(2, len(values) + 2)
    found = {}
    for row, record in zip(rows, values):
        # Cells which were cleared in Excel stay behind as a row of commas.
        if not any(str(v).strip() for v in record if v is not None):
            continue
        question, document = (
            str(record[names.index(k)] or "").strip() for k in needed
        )
        for name, value in zip(needed, (question, document)):
            if not value:
                raise ValueError(
                    f"The questions file {path} has no {name} in row {row}. "
                    "Fill in the cell or delete the row"
                )
        item = found.setdefault(
            question, dict(question=question, documents=[], row=row)
        )
        if document not in item["documents"]:
            item["documents"].append(document)
    if not found:
        raise ValueError(
            f"The questions file {path} has no questions. Add one row for "
            "each question under question,document"
        )
    return list(found.values())


def vectorized(questions, path, model):
    """The vector of each question, the very one which search makes of it."""
    from .retrieval import encoded

    result = []
    for item in questions:
        memory.check()
        try:
            result += encoded([item["question"]], model)
        except ValueError as exc:
            if f"{model.limit} tokens" not in str(exc):
                raise
            raise ValueError(
                f"The question in row {item['row']} of {path} is longer than "
                f"{model.limit} tokens. Use fewer words"
            ) from None
    return result


def measure(data, questions, vectors, top):
    """For each question the place of the first piece of a right document."""
    from .retrieval import ranked

    paths = [None if p is None else str(p) for p in data["path"].to_pylist()]
    documents = [None if p is None else nfc(p) for p in paths]
    # The list names a document in either form. Show it as the table has it.
    spelled = {n: p for n, p in zip(documents, paths) if p is not None}
    # A place may be far down, so every row is ordered. Those of a few
    # questions at a time, where the table is large.
    step = max(1, PLACES // max(1, len(data)))
    results = []
    for start in range(0, len(questions), step):
        asked = questions[start : start + step]
        orders = ranked(
            data,
            vectors[start : start + step],
            [q["question"] for q in asked],
            len(data),
        )
        for item, order in zip(asked, orders):
            right = {nfc(d) for d in item["documents"]}
            named = (spelled.get(nfc(d), d) for d in item["documents"])
            place = next(
                (n for n, row in enumerate(order, 1) if documents[row] in right),
                None,
            )
            results.append(
                dict(
                    question=item["question"],
                    documents=list(dict.fromkeys(named)),
                    row=item["row"],
                    place=place,
                    found=list(dict.fromkeys(paths[row] for row in order[:top])),
                    missing=not right & spelled.keys(),
                )
            )
    return results


def counts(results, top):
    places = [r["place"] for r in results if r["place"] is not None]
    return dict(
        questions=len(results),
        first=sum(p == 1 for p in places),
        within=sum(p <= top for p in places),
    )


def level(result, top):
    """2 in first place, 1 within top, 0 not found: what the two numbers count."""
    place = result["place"]
    return 0 if place is None or place > top else 2 if place == 1 else 1


def summary(results, top):
    """What the editor and the history of runs keep of the results."""
    missed = [r for r in results if level(r, top) == 0]
    return dict(
        total=len(results),
        found=len(results) - len(missed),
        top=top,
        failed=[
            dict(
                question=r["question"],
                documents=r["documents"],
                instead=r["found"],
                place=r["place"],
                missing=r["missing"],
            )
            for r in missed[:KEPT]
        ],
    )


def trial(cat, table, questions, base, top=None):
    """The list tried on the table as it is, for the editor."""
    top = TOP if top is None else top
    path, top, _ = settings(dict(questions=questions, top=top, min=0))
    project = own_files.project_of(base) or base
    with within(base), connections.project(project):
        report = evaluate(cat, table, listed(base, path), top)
    return summary(report["results"], top)


def evaluate(cat, table, path, top=TOP, snapshot=None, against=None):
    """The report of ``icebrewer eval``."""
    from . import storage
    from .vectors import stored

    if type(top) is not int or top < 1:
        raise ValueError("Expected a positive --top")
    questions = read_questions(path)
    target = cat.load_table(storage.name(table))

    def load(wanted):
        pin = storage.snapshot_id(target, wanted)
        with storage.reading(table, target):
            data = stored(target, pin)
        return pin, data, check_table(data, table)

    pinned, data, model = load(snapshot)
    if against is not None:
        previous, old, former = load(against)
    vectors = vectorized(questions, path, model)
    results = measure(data, questions, vectors, top)
    report = dict(
        table=table,
        snapshot=None if pinned is None else str(pinned),
        top=top,
        **counts(results, top),
        results=results,
    )
    if against is not None:
        # An older snapshot may be of another model, with other vectors.
        asked = vectors if former == model else vectorized(questions, path, former)
        before = measure(old, questions, asked, top)
        changed = dict(better=[], worse=[])
        for now, then in zip(results, before):
            if (step := level(now, top) - level(then, top)) != 0:
                changed["better" if step > 0 else "worse"].append(
                    dict(
                        question=now["question"],
                        documents=now["documents"],
                        before=then["place"],
                        place=now["place"],
                    )
                )
        report["against"] = dict(
            snapshot=str(previous), **counts(before, top), **changed
        )
    return report


def check_table(data, table):
    from .vectors import validate

    if "vector" not in data.column_names:
        raise ValueError(
            f"Table {table} has no vectors. Search a table loaded after an Embed step"
        )
    model = validate(data)
    if "path" not in data.column_names:
        raise ValueError(
            f"Table {table} has no path column, which names the document of each "
            "piece. Load the documents with that column"
        )
    return model


def brief(results):
    """A few of the questions which were not found, on one line."""
    words = lambda text: " ".join(text.split()).replace(";", ",")
    return " / ".join(
        f'"{words(r["question"])}" ({words(" or ".join(r["documents"]))})'
        for r in results[:NAMED]
    )


def check(item, rule, data, base, planning):
    """Fill the check's result ``item``. Raise what stops the load."""
    with within(base):
        _check(item, rule, data, base, planning)


def _check(item, rule, data, base, planning):
    path, top, least = settings(rule)
    path = listed(base, path)
    questions = read_questions(path)
    item.update(top=top, min=least, total=len(questions))
    if least > len(questions):
        raise ValueError(
            f"The search check needs {least} found questions, but {path} has "
            f"only {len(questions)}. Lower min or add questions"
        )
    if "vector" not in data.column_names or "vector_column" not in data.column_names:
        raise ValueError(
            "The search check needs a table with vectors. Add an Embed step "
            "before this table"
        )
    if "path" not in data.column_names:
        raise ValueError(
            "The search check needs a path column, which names the document of "
            "each piece. Keep that column"
        )
    if planning:
        return
    from .vectors import validate

    model = validate(data)
    results = measure(data, questions, vectorized(questions, path, model), top)
    item.update(summary(results, top))
    if item["found"] < least:
        raise ValueError(
            f"Search check failed: {item['found']} of {item['total']} questions "
            f"found their document in the first {top}, at least {least} needed. "
            f"Not found: {brief(item['failed'])}"
        )
