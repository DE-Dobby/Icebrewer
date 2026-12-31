"""From the reply of the AI to a draft of a job.

A reply is text of which nothing is trusted. It is read strictly, the sources
are written by us, only the kinds of step below are accepted, and the result has
to pass the checks which every job passes. Nothing here writes a job, a table
or the run history.
"""

import json
import re

from sqlglot.tokens import Tokenizer, TokenType

from . import ai_keep, job_diff, pipeline
from .ai_sources import said
from .i18n import strings

ANSWER = 20_000  # Characters of YAML.
BANDS = pipeline.BANDS
KEPT = ("version", "notify", "after", "run_date", "retry", "hold")  # Never the AI's.
SOURCES = ("file", "database", "iceberg")
# What a draft may make or change. The rest may only stay as it is.
MADE = (*SOURCES, "filter", "dedupe", "join", "union", "sql", "aggregate", "tidy",
        "check", "load")
MODES = ("append", "create", "overwrite", "upsert", "replace_date")
# Settings of a source which write a table or leave rows unread.
PERSONS_OWN = ("save_raw", "overwrite_raw", "only_new")


class Rejected(ValueError):
    """Why a reply is not taken: in English for the AI, and with a key, where
    the words are ours, for the person."""

    def __init__(self, message, key=None, /, **words):
        super().__init__(message)
        self.key, self.words = key, words

    @classmethod
    def why(cls, key, /, **words):
        return cls(strings("en")[key].format(**words), key, **words)

    def said(self, lang, translate):
        if self.key:
            return strings(lang)[self.key].format(**self.words)
        return translate(str(self), lang)


class Written(Rejected):
    """A fault in the text of a reply or a job: no row was read to find it."""


class Missing(Rejected):
    """The request needs data which the draft may not use."""

    wanted = ()

    @classmethod
    def data(cls, wanted, key, /, **words):
        found = cls.why(key, **words)
        found.wanted = list(wanted)
        return found


FENCE = re.compile(
    r"^[ \t]*```[ \t]*(?:ya?ml)?[ \t]*\r?\n(.*?)^[ \t]*```[ \t]*$", re.M | re.S | re.I
)


# The one spelling of a date as text which other databases have and ours lacks:
# strftime('%Y-%m', day) is to_char(day, '%Y-%m') for these parts of a date.
STRFTIME = re.compile(
    r"""\bstrftime\(\s*'((?:%[YmdHMS]|[-/:._ T])+)'\s*,\s*"""
    r"""("(?:[^"]|"")+"|[^\s(),'"]+)\s*\)""",
    re.I,
)
# A backslash before a quote is never SQL outside a text: YAML was taken to
# want it. A part of a date is never a column where date_trunc takes it.
ESCAPED = re.compile(r"""('(?:[^']|'')*')|\\\"""")
PART = re.compile(
    r"""('(?:[^']|'')*')|\b(date_trunc\(\s*)"(year|quarter|month|week|day|hour|minute|second)"(?=\s*,)""",
    re.I,
)
PLAIN = re.compile(r"""\s*(?:"(?:[^"]|"")+"|[^\s"'(),]+)\s*""")
# Words which ask for a name of a step.
NAMING = re.compile(r"(?i)이름|제목|라벨|부르|불러|title|\bname|\brenam|label|\bcall")
ABOUT = re.compile(r"(?m)^#[ \t]*about[ \t]*:")
# Said of a job beside its name. A sentence there changes nothing the job does.
DESCRIBED = ("title", "about", "description")


def apart(block):
    """Jobs written one after another, each from its "# about:" line."""
    starts = [found.start() for found in ABOUT.finditer(block)]
    if len(starts) < 2 or block[: starts[0]].strip():
        return [block]
    return [
        re.sub(r"(?m)^---[ \t]*$", "", block[a:b])
        for a, b in zip(starts, [*starts[1:], len(block)])
    ]


def blocks(text, several=False):
    """The YAML of a reply."""
    if found := re.fullmatch(r"\s*MISSING:\s*(.+?)\s*", text):
        wanted = found[1][:200]
        raise Missing.data([wanted], "aiWhyNeeds", what=wanted)
    found = FENCE.findall(text)
    fences = len(re.findall(r"(?m)^[ \t]*```", text))
    if fences != 2 * len(found):
        raise Rejected.why("aiWhyFence")
    if not found:
        if not re.match(r"\s*(#.*\n\s*)*(name|transform|serve|collect)\s*:", text):
            raise Rejected.why("aiWhyNoBlock")
        found = [text]
    if several:
        found = [part for block in found for part in apart(block)]
    if len(found) > 1 and not several:
        raise Rejected.why("aiWhyOneBlock")
    if any(len(block) > ANSWER for block in found):
        raise Rejected.why("aiWhyTooLong")
    return found


def our_sql(node):
    """Read the SQL of another database where it means one thing only."""
    if isinstance(node, str):
        return STRFTIME.sub(r"to_char(\2, '\1')", node) if STRFTIME.search(node) else node
    if isinstance(node, dict):
        for key in list(node):
            node[key] = our_sql(node[key])
    return node


def read_sql(text):
    if '\\"' in text:
        text = ESCAPED.sub(lambda m: m[1] or '"', text)
    return PART.sub(lambda m: m[1] or f"{m[2]}'{m[3].lower()}'", text)


def mend_sql(entry):
    """Read the SQL of a step where it was written as no SQL is."""
    if not isinstance(entry, dict):
        return
    grouped = entry.get("group_by")
    # A list of plain names says what the text "a, b" says.
    if isinstance(grouped, list) and grouped and all(
        isinstance(v, str) and PLAIN.fullmatch(v) for v in grouped
    ):
        entry["group_by"] = ", ".join(grouped)
    for key in ("filter", "sql", "group_by", "metrics", "columns"):
        value = entry.get(key)
        if isinstance(value, str):
            entry[key] = read_sql(value)
        elif isinstance(value, list):
            entry[key] = [read_sql(v) if isinstance(v, str) else v for v in value]
        elif isinstance(value, dict):
            for name, item in value.items():
                if isinstance(item, str):
                    value[name] = read_sql(item)
                elif isinstance(item, dict) and isinstance(item.get("sql"), str):
                    item["sql"] = read_sql(item["sql"])


def without_idle(transform, serve):
    """A step which only says what it reads does nothing: it is taken out and
    its two ends are joined."""
    for key in list(transform):
        entry = transform[key]
        if not (isinstance(entry, dict) and set(entry) <= {"from", "title"}):
            continue
        source = entry.get("from")
        # Several inputs and nothing else: only a union takes no more. Where
        # their columns differ it is refused, as before.
        if isinstance(source, list) and len(source) > 1:
            entry["union"] = entry.pop("from")
            continue
        if not isinstance(source, str) or source == key:
            continue
        readers = [e for e in (*transform.values(), *serve.values()) if key in refs(e)]
        # A query which names the step would have to change its words.
        if not readers or any(names_in(e["sql"], key) for e in readers if "sql" in e):
            continue
        for reader in readers:
            for name in ("from", "join", "union"):
                value = reader.get(name)
                if value == key:
                    reader[name] = source
                elif isinstance(value, list):
                    reader[name] = [source if v == key else v for v in value]
        del transform[key]
    return transform


def names_in(sql, key):
    """Whether a query has this name among its words."""
    try:
        tokens = Tokenizer().tokenize(sql)
    except Exception:
        return True
    return any(
        t.token_type != TokenType.STRING and t.text.lower() == key.lower()
        for t in tokens
    )


def parts_of(text):
    """``a, f(b, 'c')``: the two parts."""
    found, depth, quote, start = [], 0, "", 0
    for i, c in enumerate(text):
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c in "()":
            depth += 1 if c == "(" else -1
        elif c == "," and not depth:
            found.append(text[start:i])
            start = i + 1
    return [p.strip() for p in (*found, text[start:])]


DATE_GROUP = re.compile(
    r"""(?:date_trunc\(\s*'(\w+)'\s*,\s*(.+?)|to_char\(\s*(.+?)\s*,\s*'([^']*)')\s*\)""", re.I
)


def name_groups(entry):
    """A day or a month which a new step groups by gets that word as its name:
    without one the column is called by the whole expression."""
    text = entry.get("group_by") if isinstance(entry, dict) else None
    if not isinstance(text, str) or "(" not in text:
        return
    found = {}
    for part in parts_of(text):
        if PLAIN.fullmatch(part):
            name = part[1:-1] if part.startswith('"') else part.lower()
        elif match := DATE_GROUP.fullmatch(part):
            unit = match[1] or {"%Y-%m": "month", "%Y": "year", "%Y-%m-%d": "day"}.get(match[4])
            if not unit:
                return
            name = unit.lower()
        else:
            return  # Named already, or nothing is sure to say what it is.
        metrics = entry.get("metrics")
        if name in found or isinstance(metrics, dict) and name in metrics:
            return
        found[name] = part
    entry["group_by"] = found


def step_name(old, new, context, same):
    """The name of a step which stays. The AI is not to rename what was not
    asked about: a new title where nothing else differs counts for nothing."""
    if NAMING.search(context.request):
        return new.get("name") or old.get("name")
    if not same and not context.repair and old.get("name") and new.get("name"):
        return new["name"]
    return old.get("name")


def named_step(step, name):
    step = {k: v for k, v in step.items() if k != "name"}
    return dict(step, name=name) if name else step


def document(block):
    try:
        raw = pipeline.parse(block)
    except ValueError as exc:
        raise Written(str(exc)) from exc
    except Exception as exc:  # Whatever a reply can make the reader do.
        raise Rejected.why("aiWhyYaml") from exc
    for key in DESCRIBED:
        if isinstance(raw.get(key), str):
            del raw[key]
    if extra := [k for k in raw if k not in (*pipeline.SECTIONS,)]:
        raise Rejected.why("aiWhySection", name=str(extra[0])[:40])
    for band in BANDS:
        if not isinstance(raw.get(band) or {}, dict):
            raise Rejected.why("aiWhyMapping", band=band)
    for entry in (raw.get("transform") or {}).values():
        # A join or union names its inputs. "from" with some of them says it
        # again; with any other id it would say something else.
        if not isinstance(entry, dict):
            continue
        # {from: [a, b], how, by}: a join of the two, in that order.
        source = entry.get("from")
        if (
            isinstance(source, list) and len(source) == 2 and "by" in entry
            and set(entry) <= {"from", "by", "how", "take", "title"}
        ):
            entry["join"] = entry.pop("from")
        inputs = entry.get("join", entry.get("union"))
        if not isinstance(inputs, list):
            continue
        by = entry.get("by")
        # {left: x, right: x}: one name, which both sides call it.
        if isinstance(by, dict) and set(by) == {"left", "right"} and (
            isinstance(by["left"], str) and by["left"] == by["right"]
        ):
            entry["by"] = by["left"]
        source = entry.get("from")
        said = source if isinstance(source, list) else [source]
        # A list says the inputs again, all in their order, or some other thing.
        if "from" in entry and (
            said == inputs if isinstance(source, list) and "join" in entry
            else said and all(isinstance(s, str) and s in inputs for s in said)
        ):
            del entry["from"]
        keys = by.values() if isinstance(by := entry.get("by"), dict) else [by]
        take = entry.get("take")
        # A key is there once already.
        if "join" in entry and isinstance(take, list):
            entry["take"] = [n for n in take if n not in keys]
    for entry in (raw.get("transform") or {}).values():
        our_sql(entry)
        mend_sql(entry)
    shapes(raw)
    return raw


def one_as_list(entry, key):
    """A single name where a list is expected means a list of that one."""
    if isinstance(entry.get(key), str) and entry[key].strip():
        entry[key] = [entry[key]]


def shapes(raw):
    """What the rules of a table, and the lists of names, are written as. The
    reader of a job leaves some of these to the run."""
    for band in ("transform", "serve"):
        for name, entry in (raw.get(band) or {}).items():
            if not isinstance(entry, dict):
                continue
            place = f"{band}.{name}"
            one_as_list(entry, "skip")
            if "join" in entry:
                one_as_list(entry, "take")
            if band != "serve" or "check" not in entry:
                continue
            check = entry["check"]
            need = lambda ok, key, what: ok or wrong(f"{place}.check{key}", what)
            need(isinstance(check, dict) and check, "", "rules")
            one_as_list(check, "not_null")
            for rule, arg in check.items():
                if rule == "not_null" or rule == "unique" and not isinstance(arg, str):
                    need(
                        isinstance(arg, list) and arg
                        and all(isinstance(v, str) and v for v in arg),
                        f".{rule}", "names",
                    )
                elif rule == "min_rows":
                    need(type(arg) is int and arg >= 0, ".min_rows", "count")
                elif rule in ("values", "range", "exists_in"):
                    need(isinstance(arg, dict) and arg, f".{rule}", "columns")
                    for column, value in arg.items():
                        at = f".{rule}.{column}"
                        if rule == "values":
                            if value is not None and not isinstance(value, (list, dict)):
                                arg[column] = value = [value]
                            need(isinstance(value, list) and value, at, "values")
                        elif rule == "range":
                            need(
                                isinstance(value, list) and len(value) == 2
                                and not any(isinstance(v, (list, dict)) for v in value),
                                at, "range",
                            )
                        else:
                            need(isinstance(value, str), at, "reference")


def wrong(place, what):
    raise Rejected.why("aiWhyShape_" + what, place=place[:120])


def clean_title(value, limit=80):
    if not isinstance(value, str):
        return None
    value = " ".join("".join(c for c in value if c.isprintable()).split())
    if len(value) > limit:  # At a word, and said to go on.
        head = value[: limit - 1]
        if value[limit - 1] != " " and " " in head[limit // 2 :]:
            head = head.rsplit(" ", 1)[0]
        value = head.rstrip(" ,.:;-") + "…"
    return value or None


def refs(entry):
    """The names a step or a table reads."""
    if not isinstance(entry, dict):
        return []
    found = []
    for key in ("from", "join", "union"):
        value = entry.get(key)
        found += value if isinstance(value, list) else [value]
    return [v for v in found if isinstance(v, str)]


def compiled(raw):
    try:
        text = pipeline.dump(raw)
        return pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]
    except RecursionError as exc:
        raise Rejected.why("aiWhyYaml") from exc
    except ValueError as exc:
        raise Written(re.sub(r" \(line \d+\)", "", str(exc))) from exc
    except Exception as exc:
        raise Rejected.why("aiWhyValue") from exc


def bare(step):
    """The step without its place on the canvas, and without the empty list of
    inputs which the editor gives to a source."""
    return {
        k: v for k, v in step.items()
        if k not in ("x", "y") and not (k == "inputs" and not v)
    }


def same_step(a, b):
    return pipeline.same_value(bare(a), bare(b))


def collect_part(sources):
    """The collect section of these sources, written by us."""
    steps = {s.key: bare(s.step) for s in sources}
    return pipeline.encode(steps, {})["collect"]


def check_collect(raw, known, code=None):
    """A reply may repeat a source, never add or change one."""
    for key, entry in (raw.get("collect") or {}).items():
        if code and key in code and pipeline.same_value(entry, code[key]):
            continue
        source = known.get(key)
        try:
            step = pipeline.source(entry)
        except Exception as exc:
            raise Rejected.why("aiWhyCollect", name=str(key)[:40]) from exc
        if source is None or not same_step(
            {k: v for k, v in step.items() if k != "name"},
            {k: v for k, v in source.step.items() if k != "name"},
        ):
            label = step.get("path") or step.get("table") or str(key)
            raise Missing.data(
                [str(label)[:200]], "aiWhyNotListed", name=str(label)[:60]
            )


def relabel(found, now):
    """Keys of the loads and checks of a compiled graph which the graph of the
    editor gives to the same tables."""
    names = {}
    old = {s["table"]: k for k, s in now.items() if s["type"] == "load"}
    new = {s["table"]: k for k, s in found.items() if s["type"] == "load"}
    pairs = {made: old[table] for table, made in new.items() if table in old}
    # One table which was renamed keeps its place.
    left = [k for t, k in new.items() if t not in old]
    gone = [k for t, k in old.items() if t not in new]
    if len(left) == 1 and len(gone) == 1:
        pairs[left[0]] = gone[0]
    for made, was in pairs.items():
        names[made] = was
        check = found[made]["inputs"][0]
        before = now[was].get("inputs") or [None]
        if found[check]["type"] == "check" and now.get(before[0], {}).get("type") == "check":
            names[check] = before[0]
    taken = set(now) | set(found)
    for key, step in found.items():
        if step["type"] in ("load", "check") and key not in names and key in now:
            name, i = key, 2
            while name in taken:
                name, i = f"{key}_{i}", i + 1
            names[key] = name
            taken.add(name)
    return {
        names.get(k, k): dict(s, inputs=[names.get(d, d) for d in s["inputs"]])
        if "inputs" in s
        else s
        for k, s in found.items()
    }


# SQL of the AI which can make far more than the data holds, in one piece of
# work which Cancel cannot reach: a person may write it, a draft may not.
ENDLESS = frozenset(
    "range generate_series generate_subscripts unnest array_repeat list_repeat "
    "array_resize list_resize space".split()
)
COUNTED = ("repeat", "lpad", "rpad")  # Taken with a small number written out.
LONGEST = 10_000


def sql_of(step):
    for name in ("condition", "query", "metrics", "group_by", "columns"):
        value = step.get(name)
        values = value.values() if isinstance(value, dict) else [value]
        for item in values:
            text = item.get("sql") if isinstance(item, dict) else item
            if isinstance(text, str):
                yield text


def endless(sql):
    """The word of a query which may not be there, or None."""
    try:
        tokens = Tokenizer().tokenize(sql)
    except Exception:
        return "?"
    words = [
        None if t.token_type == TokenType.STRING else t.text.lower() for t in tokens
    ]
    for i, word in enumerate(words[:-1]):
        if word == "with" and words[i + 1] == "recursive":
            return "WITH RECURSIVE"
        if words[i + 1] != "(":
            continue
        if word in ENDLESS:
            return word
        if word not in COUNTED:
            continue
        depth, commas, argument = 0, 0, []
        for inner in words[i + 1 :]:
            depth += (inner == "(") - (inner == ")")
            if not depth:
                break
            if inner in COUNTED and depth == 1:
                return word  # One inside another multiplies.
            if inner == "," and depth == 1:
                commas += 1
            elif commas == 1:
                argument.append(inner)
        size = argument[0] if len(argument) == 1 else ""
        if not (size and size.isdigit() and int(size) <= LONGEST):
            return word
    return None


def allowed(graph, now, tables):
    """Refuse what a draft may not do. ``now`` is the job as it is, ``tables``
    the tables the draft may read."""
    for key, step in graph.items():
        old = now.get(key)
        if old is not None and same_step(step, old):
            continue
        kind = step["type"]
        if kind not in MADE:
            raise Rejected.why("aiWhyCode", step=key)
        # replace_from is the person's to choose: kept as it is, never set.
        if kind == "load" and step["mode"] not in MODES and not (
            step["mode"] == "replace_from" and old and all(
                step.get(k) == old.get(k) for k in ("mode", "column", "max_back")
            )
        ):
            raise Rejected.why("aiWhyMode", step=key, mode=step["mode"])
        for sql in sql_of(step):
            if found := endless(sql):
                raise Rejected.why("aiWhyEndless", step=key, word=found)
        if kind == "check":
            if "search" in step and (old or {}).get("search") != step["search"]:
                raise Rejected.why("aiWhySearch", step=key)
            for ref in (step.get("exists_in") or {}).values():
                name = str(ref).rsplit(".", 1)[0]
                if name not in tables:
                    raise Missing.data([name], "aiWhyNotListed", name=name[:60])


class Context:
    """What a reply is read against."""

    def __init__(
        self, now, text, sources, offered, run_date=None, request="", repair=False
    ):
        self.repair = repair
        # What the answer left out and was put back, and what is not to be.
        self.restored, self.without = [], set()
        self.now = now  # The graph of the editor, {} for a new job.
        self.text = text  # The job text now, "{}" for a new one.
        self.run_date = run_date
        self.request = request
        self.known = {s.key: s for s in (*sources, *offered)}
        self.offered = {s.key for s in offered}

    def tables(self):
        return {
            s.step["table"] for s in self.known.values() if s.step["type"] == "iceberg"
        }

    def raw_now(self):
        """The job as Save would write it, as a document."""
        if not self.now:
            return pipeline.parse(self.text)
        steps = {k: bare(s) for k, s in self.now.items()}
        return pipeline.parse(pipeline.render(self.text, steps, self.run_date_rule()))

    def run_date_rule(self):
        return pipeline.KEEP if self.run_date is None else self.run_date


def whole(block, context):
    """The draft of a reply which gives all steps of a job."""
    raw = document(block)
    known = context.known
    before = context.raw_now() if context.now or context.text != "{}" else {}
    for key in KEPT:
        if key in raw and key != "version":
            if key not in before or not pipeline.same_value(raw[key], before[key]):
                raise Rejected.why("aiWhyKept", name=key)
    transform, serve = raw.get("transform") or {}, raw.get("serve") or {}
    if not serve:
        raise Rejected.why("aiWhyNoTable")
    # Steps of the job which collect by code: kept as they are, and their
    # tables are read by the names they have.
    code = {
        k: v for k, v in (before.get("collect") or {}).items()
        if isinstance(v, dict) and "python" in v
    }
    made = {k for k, s in context.now.items() if s["type"] == "collect"}
    # A step with several tables, named without one: reading the job refuses it
    # in words which say so.
    made |= {s["collect"] for s in context.now.values() if s["type"] == "collect"}
    check_collect(raw, known, code)
    transform = without_idle(transform, serve)
    transform, serve = apart_from_data(transform, serve, known)
    for key, entry in transform.items():
        if key not in context.now:
            name_groups(entry)
    if both := [k for k in transform if k in known]:
        raise Rejected.why("aiWhyId", name=str(both[0])[:40])
    used = []
    for entry in (*transform.values(), *serve.values()):
        for name in refs(entry):
            if name in transform or name in used or name in made:
                continue
            if name not in known:
                raise Missing.data([name[:200]], "aiWhyNoInput", name=name[:60])
            used.append(name)
    # What the job had and no step read is left where it is.
    fed = {d for s in context.now.values() for d in s.get("inputs", ())}
    used += [k for k, s in context.now.items()
             if s["type"] in SOURCES and k not in fed and k not in used]
    collected = [s for s in known.values() if s.key in used]
    transform, serve = keep_settings(context, before, transform, serve)
    new = pipeline.parse("{}")
    for key in KEPT:
        if key in before:
            new[key] = before[key]
    # The name a job has is not cut; one which the AI gives may be.
    title = before.get("name") if context.now else clean_title(raw.get("name"), 60)
    if title:
        new["name"] = title
    new["collect"] = collect_part(collected)
    new["collect"].update(code)
    if transform:
        new["transform"] = transform
    new["serve"] = serve
    for band in ("transform", "serve"):
        for key, entry in (new.get(band) or {}).items():
            if isinstance(entry, dict) and "title" in entry:
                if value := clean_title(entry["title"]):
                    entry["title"] = value
                else:
                    del entry["title"]
    found = relabel(compiled(new), context.now)
    old = relabel(compiled(before), context.now) if context.now else {}
    graph = {}
    for key, step in found.items():
        if key in context.now and key in old and step["type"] not in SOURCES:
            same = same_step(named_step(step, None), named_step(old[key], None))
            step = named_step(step, step_name(context.now[key], step, context, same))
        if key in context.now and key in old and same_step(step, old[key]):
            graph[key] = context.now[key]  # As the editor holds it.
            continue
        was = context.now.get(key, {})
        graph[key] = dict(step, **{n: was[n] for n in ("x", "y") if n in was})
    allowed(graph, context.now, context.tables())
    used_up(graph, context.now)
    if context.repair:
        kept_rules(graph, context.now)
    return graph, new.get("name")


def apart_from_data(transform, serve, known):
    """A step named like data is renamed: its own "from" means the data, every
    other one means the step."""
    taken = {*transform, *known}
    for name in [k for k in transform if k in known]:
        new, i = name, 2
        while new in taken:
            new, i = f"{name}_{i}", i + 1
        taken.add(new)

        def read(entry):
            if not isinstance(entry, dict):
                return entry
            found = dict(entry)
            for key in ("from", "join", "union"):
                value = found.get(key)
                if value == name:
                    found[key] = new
                elif isinstance(value, list):
                    found[key] = [new if v == name else v for v in value]
            return found

        def entries(band):
            for key, entry in band.items():
                if key != name:
                    yield key, read(entry)
                elif isinstance(entry, dict) and band is transform:
                    yield new, {"title": name, **entry}
                else:
                    yield key, entry

        transform, serve = dict(entries(transform)), dict(entries(serve))
    return transform, serve


def keep_settings(context, before, transform, serve):
    """The entries of a whole job with what the answer left out of them."""
    context.restored = []
    if not context.now:
        return transform, serve

    def kept(old, new, where, is_serve):
        found, put = ai_keep.keep(
            old, new, context.request, where, is_serve, context.without
        )
        context.restored += put
        return found

    had = before.get("transform") or {}
    transform = {
        k: kept(had.get(k), v, f"transform.{k}", False) for k, v in transform.items()
    }
    had = before.get("serve") or {}
    # One table which was renamed keeps its settings.
    gone = [t for t in had if t not in serve]
    new = [t for t in serve if t not in had]
    renamed = {new[0]: gone[0]} if len(new) == len(gone) == 1 else {}
    serve = {
        t: kept(had.get(renamed.get(t, t)), v, f"serve.{t}", True)
        for t, v in serve.items()
    }
    return transform, serve


def used_up(graph, now):
    """A step which is added and reaches no table does nothing, though whoever
    wrote it meant it to."""
    reached = set()
    todo = [k for k, s in graph.items() if s["type"] == "load"]
    while todo:
        key = todo.pop()
        if key not in reached and key in graph:
            reached.add(key)
            todo.extend(graph[key].get("inputs", ()))
    if left := [k for k in graph if k not in reached and k not in now]:
        raise Rejected.why("aiWhyUnused", steps=", ".join(left[:5]))


def rules_of(graph, load):
    """The kinds of rule a table is checked by."""
    check = (graph[load].get("inputs") or [None])[0]
    step = graph.get(check, {})
    if step.get("type") != "check":
        return set()
    return {k for k in step if k not in ("type", "inputs", "name", "x", "y")}


def kept_rules(graph, now):
    """A job which saves less, or checks less, has not been repaired."""
    for key, step in now.items():
        if step["type"] != "load":
            continue
        if key not in graph:
            raise Rejected.why("aiWhyTableGone", table=step["table"])
        if rules_of(now, key) - rules_of(graph, key):
            raise Rejected.why("aiWhyRuleGone", table=step["table"])


def entry_of(graph, step):
    """Where the file keeps a step: the band, the name, and what to show of it."""
    node = graph[step]
    if node["type"] == "load":
        return "serve", node["table"]
    if node["type"] == "check":
        table = next(
            s["table"] for s in graph.values()
            if s["type"] == "load" and s["inputs"] == [step]
        )
        return "serve", table
    return ("collect" if node["type"] in SOURCES else "transform"), step


def one(block, context, step):
    """The draft of a reply which changes one step and nothing else."""
    raw = document(block)
    band, name = entry_of(context.now, step)
    node = context.now[step]
    given = {k: v for k, v in raw.items() if k != "version"}
    if set(given) != {band} or len(given[band] or {}) != 1:
        raise Rejected.why("aiWhyOnly", band=band, name=said(name))
    ((key, entry),) = given[band].items()
    renamed = node["type"] == "load" and key != name
    if key != name and not renamed:
        raise Rejected.why("aiWhyName", name=said(name))
    before = context.raw_now()
    new = pipeline.parse(pipeline.dump(before))
    if renamed:
        if key in new[band]:
            raise Rejected.why("aiWhyTaken")
        new[band] = pipeline.parse(
            pipeline.dump({band: {key if k == name else k: v for k, v in new[band].items()}})
        )[band]
    context.restored = []
    if context.now:
        entry, context.restored = ai_keep.keep(
            (before.get(band) or {}).get(name), entry, context.request,
            f"{band}.{key}", band == "serve", context.without,
        )
    new[band][key] = entry
    old = relabel(compiled(before), context.now)
    found = relabel(compiled(new), context.now)
    if set(found) != set(old):
        raise Rejected.why("aiWhyAddRemove")
    others = [k for k in found if k != step and not same_step(found[k], old[k])]
    if others:
        raise Rejected.why("aiWhyOther")
    changed, was = found[step], old[step]
    if node["type"] not in SOURCES:
        same = same_step(named_step(changed, None), named_step(was, None))
        name = step_name(node, changed, context, same)
        changed = named_step(changed, name)
    if changed.get("inputs") != was.get("inputs"):
        raise Rejected.why("aiWhyInput")
    if changed["type"] != was["type"]:
        raise Rejected.why("aiWhyKindStep")
    if node["type"] in SOURCES:
        if any(changed.get(k) != was.get(k) for k in PERSONS_OWN):
            raise Rejected.why("aiWhySourceOwn", name=said(name))
        where = ("path", "table", "connection", "query")
        if any(changed.get(k) != was.get(k) for k in where):
            label = str(changed.get("path") or changed.get("table"))
            raise Missing.data([label], "aiWhyNotListed", name=label[:60])
    graph = dict(context.now)
    if not same_step(changed, was):
        kept = {n: node[n] for n in ("x", "y", "name") if n in node}
        graph[step] = {**kept, **changed}
        if "name" in graph[step]:
            title = clean_title(graph[step]["name"])
            graph[step]["name"] = title or node.get("name")
            if graph[step]["name"] is None:
                del graph[step]["name"]
    allowed(graph, context.now, context.tables())
    return graph


def text_of(graph, context):
    """The job text which Save would write for a draft."""
    steps = {k: bare(s) for k, s in graph.items()}
    try:
        text = pipeline.render(context.text, steps, context.run_date_rule())
        pipeline.compile_graph(pipeline.parse(text))
    except ValueError as exc:
        raise Written(str(exc)) from exc
    return text


def named(graph):
    """For the model: a job text of steps and tables, without sources, comments
    or anything which is not a step."""
    data = pipeline.encode({k: bare(s) for k, s in graph.items()}, {})
    for key, entry in list(data["transform"].items()):
        if "settings" in entry:
            entry["settings"] = {k: "…" for k in entry["settings"]}
    out = {k: data[k] for k in ("transform", "serve") if data[k]}
    return pipeline.dump(out)


def differences(before, after, graph, now):
    """What a draft adds, changes and removes, by the keys of the graph."""
    found = job_diff.compare(before, after)
    keys = {}
    for side in (graph, now):
        for key, step in side.items():
            if step["type"] == "load":
                keys["serve." + step["table"]] = key
                check = (step.get("inputs") or [None])[0]
                if side.get(check, {}).get("type") == "check":
                    keys[f"serve.{step['table']}.check"] = check
    ids = lambda item: keys.get(item["id"], item["id"])
    added = [k for k in graph if k not in now]
    removed = [
        dict(key=k, name=now[k].get("name") or now[k].get("table") or k, type=now[k]["type"])
        for k in now if k not in graph
    ]
    changed = [k for k in graph if k in now and not same_step(graph[k], now[k])]
    settings = {}
    for item in found["changed"]:
        key = ids(item)
        if key in changed:
            settings[key] = [
                {k: s[k] for k in ("setting", "before", "after")}
                for s in item["settings"]
            ]
    job = all_of(before, after, keys, graph, added, changed, settings)
    return dict(
        added=added, changed=changed, removed=removed, settings=settings, job=job
    )


# The names under which the graph says what a key of the file says.
SAID_AS = dict(
    filter=("condition",), sql=("query",), by=("key",), dedupe=("key",),
    join=("inputs",), union=("inputs",), title=("name",), table=("table_options",),
    missing=("fill_missing",), python=("code",), **{"from": ("inputs",)},
)


def all_of(before, after, keys, graph, added, changed, settings):
    """Compare the two files as data: whatever differs is among the changes.
    Returns what differs of the job itself."""
    if before is None:
        return []
    old, new = pipeline.parse(before), pipeline.parse(after)
    value = lambda v: json.loads(json.dumps(v, default=str))
    said = lambda key, a, b: dict(setting=str(key), before=value(a), after=value(b))
    job = [
        said(k, old.get(k), new.get(k)) for k in dict.fromkeys([*old, *new])
        if k not in BANDS and not pipeline.same_value(old.get(k), new.get(k))
    ]
    for band in BANDS:
        had, has = old.get(band) or {}, new.get(band) or {}
        for name in had:
            if name not in has:
                continue
            a, b = had[name], has[name]
            a = a if isinstance(a, dict) else {"path": a}
            b = b if isinstance(b, dict) else {"path": b}
            node = keys.get(f"serve.{name}") if band == "serve" else str(name)
            for key in dict.fromkeys([*a, *b]):
                x, y = a.get(key), b.get(key)
                if pipeline.same_value(x, y):
                    continue
                at = keys.get(f"serve.{name}.check") if key == "check" else node
                if at not in graph or at in added:
                    # No step of the draft says it.
                    if at not in added:
                        job.append(said(f"{band}.{name}.{key}", x, y))
                    continue
                if at not in changed:
                    changed.append(at)
                there = settings.setdefault(at, [])
                names = {key, *SAID_AS.get(key, ())}
                if key != "check" and not any(s["setting"] in names for s in there):
                    there.append(said(key, x, y))
    return job


def fingerprint(graph, run_date=None):
    """What a draft was made from. Moving a card is no edit."""
    plain = {
        k: {n: v for n, v in s.items() if n not in ("x", "y") and v is not None}
        for k, s in graph.items()
    }
    for step in plain.values():
        if "inputs" in step and step["type"] not in ("join", "union", "sql", "python"):
            step["inputs"] = list(step["inputs"])
    return json.dumps([plain, run_date], sort_keys=True, default=repr)
