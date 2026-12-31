"""What a job does, in words, read from the job itself. No model is asked, so
it is there at once, also where none is set."""

import json
import re

from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError

from . import ai_edit, jobs, source_schema
from .ai_draft import SOURCES
from .i18n import strings

# Names of rows: no amount.
ID_NAME = re.compile(r"(?i)(^|_)(id|no|code|key|seq|idx|uuid)$|번호$|코드$|(?<=[a-z])Id$")
DATE_NAME = re.compile(r"(?i)date|_at$|day$|일자$|날짜|일시$")


def say(lang, key, **words):
    words = {k: f"{v:,}" if type(v) is int else v for k, v in words.items()}
    return strings(lang)[key].format(**words)


def latest_run(root, job):
    """(status of the newest run, rows of each step, columns of each source).
    The rows are those of the newest run, and only where it succeeded: counts of
    different runs are never put side by side."""
    status, rows, columns = None, {}, {}
    if not job or not (root / ".icebrewer" / "jobs.db").exists():
        return status, rows, columns
    with jobs.database(root) as db:
        found = db.execute(
            "SELECT status, steps FROM runs WHERE job=? ORDER BY rowid DESC LIMIT 20",
            (job,),
        ).fetchall()
    for newest, row in enumerate(found):
        steps = json.loads(row["steps"] or "{}")
        status = status or row["status"]
        if row["status"] != "success":
            continue
        for key, record in steps.items():
            count = record.get("rows")
            count = record.get("committed") if count is None else count
            if not newest and isinstance(count, int):
                rows[key] = count
            if key not in columns and record.get("source_schema"):
                columns[key] = source_schema.restore(record["source_schema"])
    return status, rows, columns


def data_name(step, key):
    if step["type"] == "file":
        return str(step.get("path", key)).rstrip("/").split("/")[-1]
    return step.get("table") or step.get("connection") or key


def clip(text, limit=80):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def listed(value):
    if isinstance(value, dict):
        return ", ".join(f"{k} = {v}" if k != v else str(k) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return ", ".join(map(str, value))
    return str(value)


# Comparisons which are said in words: {key of the words}.
COMPARED = {
    exp.EQ: "Is", exp.NEQ: "Not", exp.GT: "Over", exp.GTE: "From",
    exp.LT: "Under", exp.LTE: "UpTo",
}
TURNED = {exp.GT: exp.LT, exp.GTE: exp.LTE, exp.LT: exp.GT, exp.LTE: exp.GTE}


def parts_of(condition):
    """The parts of a condition which all have to hold, or None where it cannot
    be read."""
    try:
        tree = parse_one(str(condition), dialect="postgres")
    except (SqlglotError, ValueError, RecursionError):
        return None

    def split(node):
        if isinstance(node, exp.And):
            return split(node.left) + split(node.right)
        if isinstance(node, exp.Paren):
            return split(node.this)
        return [node]

    return split(tree)


def _value(node):
    if isinstance(node, exp.Neg) and isinstance(node.this, exp.Literal):
        return "-" + node.this.name
    if not isinstance(node, exp.Literal):
        return None
    if node.is_string:
        return node.name
    return f"{int(node.name):,}" if node.name.isdigit() else node.name


def _part(node):
    """(words, column, value) of one simple comparison, else None."""
    negated = isinstance(node, exp.Not)
    if negated:
        node = node.this
    if type(node) in COMPARED and not negated:
        left, right, kind = node.left, node.right, type(node)
        if isinstance(right, exp.Column):
            left, right, kind = right, left, TURNED.get(kind, kind)
        value = _value(right)
        if isinstance(left, exp.Column) and value is not None:
            return COMPARED[kind], left.name, value
    elif isinstance(node, exp.In) and isinstance(node.this, exp.Column):
        values = [_value(v) for v in node.expressions]
        if values and None not in values:
            return "NotIn" if negated else "In", node.this.name, ", ".join(values)
    elif (
        isinstance(node, exp.Is) and isinstance(node.this, exp.Column)
        and isinstance(node.expression, exp.Null)
    ):
        return "Filled" if negated else "Empty", node.this.name, ""
    return None


def condition_words(condition, lang, parts=None):
    """"status is paid and amount is 50,000 or more", or "" where a part of it
    is not simple."""
    parts = parts_of(condition) if parts is None else parts
    found = [_part(p) for p in parts or ()]
    if not found or None in found:
        return ""
    said = [
        say(lang, "aiCond" + word + ("" if i == len(found) - 1 else "And"),
            column=column, value=value)
        for i, (word, column, value) in enumerate(found)
    ]
    return " ".join(said)


def metric_words(metrics, lang):
    """(what is worked out, whether it is sums alone)."""
    found = []
    for name, expression in metrics.items():
        text = str(expression).strip()
        call = re.fullmatch(r'(?i)(sum|avg|min|max|count)\s*\(\s*(distinct\s+)?("?[\w가-힣]+"?|\*)\s*\)', text)
        if not call:
            found.append((None, f"{name} = {text}"))
            continue
        word, distinct, column = call[1].lower(), call[2], call[3].strip('"')
        if distinct and word != "count":
            found.append((None, f"{name} = {text}"))
        elif word == "count":
            key = "aiMetricRows" if column == "*" else "aiMetricDistinct" if distinct else "aiMetricCount"
            found.append(("count", say(lang, key, column=column)))
        else:
            found.append((word, say(lang, "aiMetric" + word.title(), column=column)))
    if found and all(word == "sum" for word, _ in found):
        columns = [str(e).partition("(")[2].rpartition(")")[0].strip().strip('"') for e in metrics.values()]
        return ", ".join(columns), True
    said = ", ".join(text for _, text in found)
    return (said + josa(said, lang)), False


def josa(said, lang):
    """The particle of an object in Korean, by the last letter."""
    if lang != "ko" or not said:
        return ""
    last = said[-1]
    closed = "가" <= last <= "힣" and (ord(last) - ord("가")) % 28
    return "을" if closed else "를"


def phrase(graph, key, rows, lang, end=False):
    """What one step does, or "" where there is nothing to say of it."""
    said = (_ending if end and lang == "ko" else _phrase)(graph, key, rows, lang)
    return " ".join(said.split())


def _ending(graph, key, rows, lang):
    """``_phrase`` as the last words of a Korean sentence: the verb with what
    came of it, where that is counted."""
    step = graph[key]
    if step["type"] in SOURCES:
        name = data_name(step, key)
        if key in rows:
            return say(lang, "aiAboutEndRead", name=name, count=f"{rows[key]:,}")
        return say(lang, "aiAboutEndReadAll", name=name)
    tail = (
        say(lang, "aiAboutEndRows", count=f"{rows[key]:,}") if key in rows
        else say(lang, "aiAboutEndPlain")
    )
    return _phrase(graph, key, {}, lang, tail)


def _phrase(graph, key, rows, lang, tail=None):
    step = graph[key]
    kind = step["type"]
    count = say(lang, "aiAboutRow" if rows.get(key) == 1 else "aiAboutRows", count=rows[key]) if key in rows else ""
    form = "" if tail is None else "End"
    count = count if tail is None else tail
    name = step.get("name") or step.get("title") or key
    n = f"{rows[key]:,}" if key in rows else None
    if kind in SOURCES:
        name = data_name(step, key)
        if n:
            return say(lang, "aiAboutReadRows", name=name, count=n)
        return say(lang, "aiAboutRead", name=name)
    if kind == "collect":
        return say(lang, f"aiAbout{form}Collect", name=step.get("collect") or name, rows=count)
    if kind == "filter":
        said = condition_words(step.get("condition", ""), lang)
        if not said:  # Only what is unusual stands as it is written.
            said = say(lang, "aiAboutCondition", condition=clip(step.get("condition", "")))
        if n:
            return say(lang, "aiAboutFilterRows", condition=said, count=n)
        if tail is not None:
            return say(lang, "aiAboutEndFilter", condition=said, rows=tail)
        return say(lang, "aiAboutFilter", condition=said)
    if kind == "dedupe":
        return say(lang, f"aiAbout{form}Dedupe", columns=listed(step.get("key", "")), rows=count)
    if kind == "aggregate":
        by = listed(step.get("group_by") or "")
        metrics = ai_edit.metric_lines(step.get("metrics") or {})
        said = metric_words(metrics, lang)
        words = dict(by=clip(by), metrics=clip(said[0], 120), rows=tail or "")
        ending = "Sum" if said[1] else ""
        return say(lang, f"aiAbout{form}" + ("Group" if by else "Total") + ending, **words)
    if kind == "join":
        names = [graph[k].get("name") or k for k in step.get("inputs", ())]
        return say(
            lang, f"aiAbout{form}Join", names=" + ".join(names),
            columns=listed(step.get("key", "")), rows=count,
        )
    if kind == "union":
        names = [graph[k].get("name") or k for k in step.get("inputs", ())]
        return say(lang, f"aiAbout{form}Union", names=" + ".join(names), rows=count)
    if kind == "sql":
        return say(lang, f"aiAbout{form}Sql", name=name, rows=count)
    if kind == "python":
        return say(lang, f"aiAbout{form}Python", name=name, rows=count)
    if kind == "tidy":
        return say(lang, f"aiAbout{form}Tidy", columns=clip(listed(list(step.get("columns") or {}) + list(step.get("skip") or []))), rows=count)
    return ""


def chain(graph, key):
    """The steps a table is made of, those which are read first."""
    found = []

    def walk(name):
        if name in found or name not in graph:
            return
        for above in graph[name].get("inputs", ()):
            walk(above)
        found.append(name)

    walk(key)
    return found


def how(graph, key, rows, lang, end=False):
    """What the steps down to ``key`` do, as one run of words. ``end``: they
    are a sentence of their own."""
    found, last = "", None
    names = [k for k in chain(graph, key) if phrase(graph, k, rows, lang)]
    for name in names:
        said = phrase(graph, name, rows, lang, end and name == names[-1])
        if said:
            # What is read runs on into what is done with it.
            # In Korean what is read runs on into what is done with it.
            between = "" if not found else " " if lang == "ko" and last in SOURCES else ", "
            found, last = found + between + said, graph[name]["type"]
    return found


def whole(graph, steps, lang, key="aiAboutSteps"):
    """``how`` the steps to ``steps`` do it, as a sentence of its own."""
    return say(lang, key, steps=steps)


def describe(graph, rows, lang):
    loads = [k for k, s in graph.items() if s["type"] == "load"]
    found = []
    for load in loads:
        step = graph[load]
        steps = how(graph, load, rows, lang)
        if all(graph[k]["type"] in (*SOURCES, "load", "check") for k in chain(graph, load)):
            steps = say(lang, "aiAboutAsIs", steps=steps)
        mode = step.get("mode", "overwrite")
        key = {"append": "aiAboutAppend", "upsert": "aiAboutUpsert", "create": "aiAboutCreate"}
        count = say(lang, "aiAboutWriteRows", count=rows[load]) if load in rows else ""
        written = say(lang, key.get(mode, "aiAboutOverwrite"), table=step["table"], rows=count)
        found.append(say(lang, "aiAboutJob", steps=steps, written=" ".join(written.split())))
    if found:
        return "\n".join(found)
    names = [k for k in graph if phrase(graph, k, rows, lang)]
    steps = ", ".join(phrase(graph, k, rows, lang, k == names[-1]) for k in names)
    return whole(graph, steps, lang) if steps else say(lang, "aiAboutEmpty")


def columns_of(root, graph, remembered):
    """(name, type) of the columns of the data, from what is known without
    reading rows."""
    found = []
    for key, step in graph.items():
        if step["type"] not in SOURCES:
            continue
        schema = remembered.get(key)
        if schema is None:
            try:
                if step["type"] == "file":
                    schema = source_schema.local_schema(root, step)
                elif step["type"] == "database":
                    schema = source_schema.remembered(root, step)
            except Exception:  # Then nothing is claimed of its columns.
                schema = None
        if schema is not None:
            found += [(f.name, str(f.type)) for f in schema]
    return found


def examples(graph, columns, status, lang):
    """Three changes and two questions which fit this job."""
    number = re.compile(r"(?i)int|float|double|decimal")
    measures = [
        n for n, t in columns
        if number.search(t) and not ID_NAME.search(n) and not DATE_NAME.search(n)
    ]
    dates = [n for n, t in columns if re.search(r"(?i)date|timestamp", t) or DATE_NAME.search(n)]
    texts = [n for n, t in columns if re.search(r"(?i)string", t) and not ID_NAME.search(n) and n not in dates]
    used = json.dumps(
        [s.get("group_by") for s in graph.values()], ensure_ascii=False, default=str
    )
    fresh = [n for n in texts if n not in used] or texts
    can = []
    if dates:
        can.append(say(lang, "aiAboutCanMonth", column=dates[0]))
    if measures:
        can.append(say(lang, "aiAboutCanAverage", column=measures[0]))
        can.append(say(lang, "aiAboutCanOver", column=measures[0]))
    if fresh:
        can.append(say(lang, "aiAboutCanCount", column=fresh[0]))
    can.append(say(lang, "aiAboutCanDedupe"))
    can.append(say(lang, "aiAboutCanEmpty"))
    ask = []
    if status in ("failed", "partial", "held", "stopped"):
        ask.append(say(lang, "aiAboutAskWhy"))
    filters = [k for k, s in graph.items() if s["type"] == "filter"]
    if filters:
        step = graph[filters[0]]
        ask.append(say(lang, "aiAboutAskDrops", step=step.get("name") or filters[0]))
    if measures:
        ask.append(say(lang, "aiAboutAskTop", column=measures[0]))
    ask.append(say(lang, "aiAboutAskDoes"))
    return can[:3], ask[:2]
