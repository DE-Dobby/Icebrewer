"""Why a step failed, in words which history and notifications may keep.

Only sentences written here or by Icebrewer itself, holding names from the job
and the table: never a value of a row, SQL text, a password or what a server
answered. ``i18n`` translates them from the same sentences.
"""

import json
import re

from .calculation import errors
from .i18n import raised, strings
from .privacy import diagnostic

_DENIED = r"Permission denied|Read-only file system"
_FULL = r"No space left on device|Disk quota exceeded|Disc quota exceeded"


def say(key, **names):
    return strings("en")[key].format(**names)


def written(step, name):
    """Whether the job itself holds this name."""
    own = {k: v for k, v in step.items() if not k.startswith("_")}
    text = json.dumps(own, ensure_ascii=False, default=str)
    return name.casefold() in text.replace('\\"', '"').casefold()


def column_error(step, name):
    return f"Unknown column {name}" if written(step, name) else "Unknown column"


# How many columns are named, and how much of one name is kept.
_NAMED, _LONG = 5, 64
# A source whose keys are data brings them as names: the address of a person,
# or what looks like a key or a token.
_PRIVATE = (
    r"[^\s@]@[^\s@]+\.[^\s@]"
    r"|(?i:\b(?:sk|pk|ghp|gho|xox[abp])[-_][\w-]{8,})"
    r"|\bAKIA[0-9A-Z]{16}\b|\beyJ[\w-]{8,}\."
    r"|(?=[\w+/=-]*\d)(?=[\w+/=-]*[a-z])(?=[\w+/=-]*[A-Z])(?<![\w+/=-])[A-Za-z0-9+/=-]{24,}"
)


# Texts which Python itself raises, the same whatever the data holds.
_PYTHON_TEXTS = {
    "list index out of range",
    "tuple index out of range",
    "string index out of range",
    "list assignment index out of range",
    "pop from empty list",
    "division by zero",
    "float division by zero",
    "integer division or modulo by zero",
    "integer modulo by zero",
    "maximum recursion depth exceeded",
}


def _python_reason(error):
    """The place of an error in the user's code, its kind and what the step was
    given. Its own words may hold a value of a row, and are kept only where
    Python says the same for any data."""
    found = re.match(
        r"(?:[\w.-]+: )?Python error in (.+?\.py(?: line \d+)?): ", error
    )
    if not found:
        return None
    place, rest = found[1], error[found.end() :]
    given = re.search(
        r"\. Inputs: ((?:[\w.-]+ \(\d+ rows, \d+ columns\)(?:, )?)+)$", rest
    )
    # A collect step has no inputs: its kind, and where the rest is to be read.
    if not given and (code := re.fullmatch(r"(\w{1,64})(?:: .*)?\. Inputs: none", rest, re.S)):
        return strings("en")["codeKind"].format(place=place, kind=code[1])
    what = rest[: given.start()] if given else ""
    kind, _, text = what.partition(": ")
    if not given or not kind.isidentifier() or len(kind) > 64:
        return say("whyPython", place=place)
    if text in _PYTHON_TEXTS:
        kind = f"{kind}: {text}"
    return f"Python error in {place}: {kind}. Inputs: {given[1]}"


# A quoted text, or a literal as a plan prints it. A quote stays where it is a
# name which the job holds: everything else may be SQL text, or a value in it.
_QUOTED = (
    r"(?P<printed>\b(?:Utf8|LargeUtf8|Utf8View|U?Int(?:8|16|32|64)|Float(?:16|32|64)|"
    r"Decimal(?:128|256)|Boolean|Date32|Date64|Timestamp\w*)\()(?:\"(?:[^\"\\]|\\.)*\"|[^()]*)\)"
    r"|'(?P<single>[^']*)'|\"(?P<double>[^\"]*)\""
)
# Of an error of planning.
_REASON = 200


def _unquoted(step, text):
    def shown(found):
        if found["printed"]:
            return found["printed"] + "…)"
        name = found["single"] if found["single"] is not None else found["double"]
        plain = re.fullmatch(r"[\w.]{1,64}", name) and not re.search(_PRIVATE, name)
        return found[0] if plain and written(step, name) else "'…'"

    text = " ".join(re.sub(_QUOTED, shown, text).split())
    return text if len(text) <= _REASON else text[: _REASON - 1] + "…"


def _columns_there(step, error):
    """A refusal of a column which says which columns there are. Their names
    stay, where each reads as a name and not as a value of a first row."""
    found = re.fullmatch(
        r"Unknown column (.+?)(?: in the (?:table|step) columns| in take| in keep)?"
        r", available (.+)",
        error,
    )
    if found and written(step, found[1]):
        names = found[2].split(", ")
        if all(re.fullmatch(r"[^\W\d]\w{0,62}", n) for n in names):
            return error[: found.start(2)] + listed(names)


def listed(names):
    """The first few of the names which may be kept, on one line, and how many
    others there are."""
    shown = []
    for name in map(str, names):
        if len(shown) == _NAMED:
            break
        if re.search(_PRIVATE, name) or diagnostic(name) != name:
            continue
        name = " ".join(name.split())
        shown.append(name if len(name) <= _LONG else name[: _LONG - 1] + "…")
    if more := len(names) - len(shown):
        shown.append(f"(+{more})")
    return ", ".join(shown)


def columns_differ(differ):
    missing, new = differ["missing"], differ["new"]
    if not missing:
        return say("whyNewColumns", new=listed(new))
    if not new:
        return say("whyMissingColumns", missing=listed(missing))
    # Where columns are missing too, the file may have lost its header, and
    # what looks like new names is then its first row: count them only.
    return say("whyColumns", missing=listed(missing), new=len(new))


def columns_refused(error, differ=None):
    """The sentence for a load refused over its columns, else None. The run says
    it as the record does, which is read after a reload. ``error`` is what the
    run raised, or that record's sentence, which stays as it is."""
    if differ:
        return columns_differ(differ)
    if error.startswith("PyArrow table contains more columns: "):
        return _new_columns_said(error)


def _new_columns_said(error):
    if found := re.match(r"(?:New columns|PyArrow table contains more columns:) \[?(.*?)\]?\. ", error):
        return say("whyNewColumns", new=listed(found[1].split(", ")))


def checks_failed(checks):
    """The rules which rows broke, with how many."""
    return "; ".join(
        say(
            "whyCheck",
            rule=c["rule"],
            column=", ".join(c["columns"]),
            rows=c.get("new", 0) + c.get("existing", 0),
        )
        for c in checks
        if not c.get("ok") and c.get("new", 0) + c.get("existing", 0)
    )


def _new_columns(error):
    """The refusals of new_columns: add, without the names a file brought or
    the value of a row."""
    for key, kept in (
        ("newRenamed", "newRenamedKept"),
        ("newAlike", "newAlikeKept"),
        ("newText", "newTextKept"),
        ("newPartition", "newPartitionKept"),
    ):
        pattern = re.escape(strings("en")[key])
        pattern = re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>.*?)", pattern)
        if found := re.search(pattern, error, re.S):
            return say(kept, **found.groupdict())


# What a run which reads only changed rows says. The names in them are those of
# the job and its table; the counts are of rows.
_CHANGED_ROWS = (
    "incNulls incFuture incBehind incBehindAppend incRewritten incRewrittenAppend "
    "incChanged incChangedAppend incUnmarked incNoColumn incType incCoarse "
    "incOverlapNumber incFromStartAppend incConflict"
).split()


def _changed_rows(error):
    for key in _CHANGED_ROWS:
        pattern = re.escape(raised("en")[key])
        pattern = pattern.replace(r"\{count\}", r"[0-9]+")
        pattern = re.sub(r"\\\{(?:column|table)\\\}", r"[^\\n]{1,128}?", pattern)
        if re.fullmatch(pattern, error):
            return error


# The other refusals about collecting and saving: the pattern of each, and the
# groups which hold a value of a row, which is left out.
_REFUSALS = (
    (
        r"The tables of (.+) do not hold the same run: (.+)\. Roll them back to the same "
        r"run, give one of them a new table name, or run once with --new-tables from-start",
        (),
    ),
    (r"Since the last run of (.+) these changed: (.+)\. Run once with --new-tables from-start to build its tables anew from the source, or with --new-tables from-now to read on, which leaves rows out for good: each table gets none of those between the position it was read to and now \(table: position, - for a table without rows: (.+)\)\. For a renamed step also write --was NEW=OLD, and it reads on without a gap", ()),
    (r"(.+) was written by something else since the last collect\. Roll it back, collect into a new table, or run once with --new-tables from-start", ()),
    (r"(.+): from-start cannot build it, because the source gives several rows for one key and which is the newest is not known here\. Run with --new-tables from-now, or give one row for each key in collect\(\)", ()),
    (r"(.+): nothing was read from the start, so no table was replaced", ()),
    (r"(.+): no position of (.+) is saved in its tables", ()),
    (r"Publication conflict: the tables of (.+) were written while they were read\. Run again", ()),
    (r"replace_from needs a Python collect step\. Use upsert", ()),
    (r"(.+): yield ReplaceFrom\(value\) before the rows, as the table uses replace_from", ()),
    (r"(\d+) rows of (.+) are below ReplaceFrom\((.+)\) or have no (.+)\. Nothing was saved", (3,)),
    (
        r"ReplaceFrom\((.+)\) lies further below the newest (.+) of (.+) \((.+)\) than "
        r"max_back allows\. Nothing was saved\. If this is right, raise max_back",
        (1, 4),
    ),
    (r"ReplaceFrom\((.+)\) does not fit column (.+), which is (.+)\. Nothing was saved", (1,)),
    (r"replace_from column (.+) does not reach the table", ()),
    (r"replace_from column (.+) is (.+), not a whole number, date or timestamp\. Nothing was saved", ()),
    (r"The table has no replace_from column (.+)\. Nothing was saved", ()),
    (r"A collect step gives a part of the data, so upsert cannot use replace_by or remove_missing here", ()),
    (r"The answer of the catalog was lost, and the tables do not show the run\. Nothing was seen to be saved\. Run again", ()),
    (r"The catalog saved only some of the tables which were to be saved together: (.+)\. Roll them back to the same run", ()),
    (r"The catalog refused to save (\d+) tables together \(403\)\. It asks for more rights than for one table: Polaris also needs TABLE_CREATE", ()),
    (
        r"This catalog cannot save (\d+) tables together, so a stop between them would lose or "
        r"double rows\. Use the local catalog or one which offers transactions/commit, or give "
        r"each table a collect step of its own",
        (),
    ),
    (r"This run is already saved in some tables of the collect step and not in (.+)\. Nothing was saved\. Run again with a new run ID", ()),
)
# The sentences of the translation file which are about collecting.
_SENTENCES = ("collect", "walk")
# The key of a step, and the line of the file it stands on.
_PREFIX = r"(?:(?:(?:transform|collect|serve)\.)?[\w.-]+(?: \(line \d+\))?: )*?"


def _refusal(error):
    """A refusal of Icebrewer's own about collecting: names of the job, the
    table and its columns stay, anything which reads as a value or a secret is
    left out."""
    sentences = raised("en")
    keys = [k for k in sentences if k.startswith(_SENTENCES)]
    patterns = [
        (re.sub(r"\\\{\w+\\\}", lambda _: r"([^\n]{1,200}?)", re.escape(sentences[k])), ())
        for k in (*keys, "collectedMeanwhile")
    ]
    for pattern, values in (*_REFUSALS, *patterns):
        found = re.fullmatch(f"({_PREFIX}){pattern}", error)
        if not found:
            continue
        said = error
        for number in range(found.re.groups, 1, -1):
            text = found[number]
            if number - 1 in values or re.search(_PRIVATE, text) or diagnostic(text) != text:
                start, end = found.span(number)
                said = said[:start] + "…" + said[end:]
        return said


def reason(step, error, checks=(), differ=None):
    """The sentence to keep for ``error``, or None where there is none."""
    # The error is on its way to a person. Whatever goes wrong here must not take
    # its place: the run then keeps only the category of what happened.
    try:
        found = columns_differ(differ) if differ else _reason(step, error, checks)
        return found and diagnostic(found)
    except Exception:
        return None


def _reason(step, error, checks):
    path = step.get("path")
    path = path if isinstance(path, str) else None
    if failed := checks_failed(checks):
        return failed
    if found := _new_columns(error):
        return found
    if found := _changed_rows(error):
        return found
    if found := _refusal(error):
        return found
    if error.startswith("No files match "):
        return say("noMatchesError", path=path) if path else None
    if re.search(r"(^|: )Empty (CSV|compressed) file$", error) and path:
        said = "Empty CSV file" if "CSV" in error else "Empty compressed file"
        return f"{path}: {said}"
    if path and (found := re.search(r"Cannot decode ([\w-]+) at byte (\d+)", error)):
        return f"{path}: " + say("badDecode", codec=found[1], pos=found[2])
    if found := re.fullmatch(r"Missing connection variable (ICEBREWER_\w+)", error):
        return say("dbMissing", variable=found[1])
    if re.fullmatch(r"Memory limit \d+ bytes reached .+", error):
        return error
    if re.search(_FULL, error):
        return say("whyDiskFull")
    if re.search(_DENIED, error):
        return (f"{path}: " if path else "") + say("whyDenied")
    if found := re.match(r"Cannot use the database .*?([\w.-]+)\. Check ", error):
        return say("storeUnavailable", path=f".icebrewer/{found[1]}")
    # Of an error in the user's code only the place is kept, as its message may
    # hold a value of a row. The other sentences are ours.
    if found := _python_reason(error):
        return found
    if found := re.match(r"Python code in (.+?\.py) needs the package ([\w.]+)\. ", error):
        return say("whyPythonPackage", file=found[1], package=found[2].rstrip("."))
    if re.fullmatch(
        r"Python code in .+?\.py (ran longer than \d+ seconds|"
        r"ended the process without a result \(exit status -?\d+\))",
        error,
    ) or re.match(
        r"Python code is switched off for this project|The code file .+?\.py changed ",
        error,
    ):
        return error
    if found := re.fullmatch(r"Missing table ([\w.]+)", error):
        return say("missingTable", table=found[1])
    # A catalog's words: only a name which the job holds is taken from them.
    if found := re.search(r"Table does not exist: ([\w.]+)", error):
        if written(step, found[1].rstrip(".")):
            return say("missingTable", table=found[1].rstrip("."))
    # Arrow counts the columns of the file from 0 and quotes the value, which
    # is left out. A file without a header has no names to give.
    if found := re.search(
        r"In CSV column #(\d+): (?:Row #\d+: )?CSV conversion error to "
        r"([\w\[\](), =+:/-]+?): ",
        error,
    ):
        said = say("whyCsvType", column=int(found[1]) + 1, type=found[2])
        return f"{path}: {said}" if path else said

    engine = errors()
    if found := _columns_there(step, error):
        return found
    if found := re.match(
        rf'(?:{re.escape(engine.schema + engine.no_field)}|Unknown column |Unknown key )(?:"((?:[^"]|"")+)"|([^\s."\']+))',
        error,
    ):
        return column_error(step, (found[1] or found[2]).replace('""', '"'))
    if found := re.match(r"Column (.+?) mixes text and numbers", error):
        if written(step, found[1]):
            return say("whyMixed", column=found[1])
    if found := re.match(r"Duplicate key: incoming ", error):
        key = step.get("key") or []
        return say("whyDuplicate", column=", ".join([key] if isinstance(key, str) else key))
    if found := re.match(r"Cannot convert value in column (.+?) to ([\w(), ]+?), for ", error):
        if written(step, found[1]):
            return say("whyConvert", column=found[1], type=found[2])
    if found := re.match(r"(?:Type mismatch for (.+?)(?::| expected )|Column (.+?) is .+? in the table, not )", error):
        return say("whyType", column=found[1] or found[2])
    if found := _new_columns_said(error):
        return found

    if error.startswith(engine.syntax):
        if found := re.search(engine.position, error):
            return say("sqlParse", line=found[1], col=found[2])
        return say("whySqlSyntax")
    if found := re.search(engine.missing_table, error):
        inputs = ", ".join(step.get("inputs", []))
        return say("whyTable", name=found[1], inputs=inputs)
    if found := re.search(engine.cast, error):
        if written(step, found[1]):
            return say("whyConvert", column=found[1], type=found[2])
    if found := re.search(engine.planning, error):
        return say("whySqlReason", reason=_unquoted(step, found[1]))
    if error.startswith(say("sqlQuoteName", name="").split("\"")[0]):
        name = re.fullmatch(r'[^"]*"([^"]+)"', error)
        if name and written(step, name[1]):
            return error
    if re.match(engine.starts, error):
        return say("whySql")
    return None
