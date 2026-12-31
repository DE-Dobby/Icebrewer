"""What a model writes as another tool would, read here where only one thing can
be meant, so that the request does not fail on it: functions of other databases
for a date, a total without ``group_by``, and two things in one step. Each is
said in one line on the draft."""

import re

from . import pipeline

NAME = r"""((?:[\w]+\.)?(?:"[^"]+"|[^\W\d]\w*))"""
FORMAT = r"'((?:%[YmdHMS]|[-/:._ T])+)'"
AS_TIME = "CAST({} AS TIMESTAMP)"
DATED = r"(?i)date|_at$|_on$|day|month|일|날짜"


def _format(name, column, form):
    return name, f"to_char({AS_TIME.format(column)}, '{form}')"


def _part(name, column, part):
    return name, f"date_trunc('{part}', {AS_TIME.format(column)})"


CALLS = (
    (rf"(?i)\b(strftime|date_format)\(\s*{NAME}\s*,\s*{FORMAT}\s*\)", lambda m: _format(m[1], m[2], m[3])),
    (rf"(?i)\b(strftime|date_format)\(\s*{FORMAT}\s*,\s*{NAME}\s*\)", lambda m: _format(m[1], m[3], m[2])),
    (rf"(?i)(?<![\w.'])(monthof|month)\(\s*{NAME}\s*\)", lambda m: _part(m[1], m[2], "month")),
    (rf"(?i)(?<![\w.'])(yearof|year)\(\s*{NAME}\s*\)", lambda m: _part(m[1], m[2], "year")),
)
# The first seven letters of a date are its month.
CUT = rf"(?i)\b(left|substr|substring)\(\s*{NAME}\s*,\s*(?:1\s*,\s*)?7\s*\)"


def functions(text):
    """(text, [(name written, name read)])"""
    said = []

    def take(build):
        def replace(found):
            name, new = build(found)
            said.append((name, new.partition("(")[0]))
            return new
        return replace

    for pattern, build in CALLS:
        text = re.sub(pattern, take(build), text)
    text = re.sub(
        CUT,
        lambda m: take(lambda f: _format(f[1], f[2], "%Y-%m"))(m) if re.search(DATED, m[2]) else m[0],
        text,
    )
    return text, list(dict.fromkeys(said))


def rewritten(node, said):
    """The strings of a parsed reply with the functions read."""
    if isinstance(node, str):
        new, found = functions(node)
        said += found
        return new
    if isinstance(node, dict):
        for key in list(node):
            node[key] = rewritten(node[key], said)
    elif isinstance(node, list):
        for at, item in enumerate(node):
            node[at] = rewritten(item, said)
    return node


def reply(text, whole):
    """(text, [(key, words)]) of a reply, before it is read. It is written anew
    only where something was mended. ``whole``: the reply is a whole job, so
    that a step can be added."""
    found = re.search(r"(?s)(```(?:ya?ml)?[ \t]*\n)(.*?)(\n```)", text)
    if not found:
        return text, []
    try:
        data = pipeline.parse(found[2])
        transform = data.get("transform") or {}
        assert isinstance(transform, dict)
    except Exception:  # Not for this: the reader says what is wrong.
        return text, []
    renamed, mended = [], []
    rewritten(data, renamed)
    for key, entry in list(transform.items()):
        if not isinstance(entry, dict):
            continue
        if "metrics" in entry and "group_by" not in entry and not {"sql", "join", "union"} & set(entry):
            entry["group_by"] = ""
            mended.append("aiMendTotal")
        second = next((k for k in ("group_by", "dedupe") if k in entry), None)
        name = f"{key}_rows"
        if whole and "filter" in entry and second and "from" in entry and name not in transform:
            transform[name] = {"from": entry["from"], "filter": entry.pop("filter")}
            entry["from"] = name
            mended.append("aiMendSplit")
    if not (renamed or mended):
        return text, []
    body = pipeline.dump(data).rstrip()
    return text[: found.start(2)] + body + text[found.end(2):], [
        *(("aiMendFunction", dict(old=old, new=new)) for old, new in dict.fromkeys(renamed)),
        *((key, {}) for key in dict.fromkeys(mended)),
    ]
