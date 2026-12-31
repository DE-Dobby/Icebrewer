"""What a change of a whole job takes away without being asked: a filter, the
removal of duplicates, a rule of a table, or the key rows are updated by.

Each can be put back by code. The person is asked, and it is put back already
where that works.
"""

import re

from sqlglot import exp

from . import ai_about, ai_edit
from .ai_draft import Rejected
from .integrity import RULES

SPOKEN = dict(
    filter=r"필터|조건|거르지|제외하지|모든 행|전체 행|filter|condition|all (the )?rows|every row",
    dedupe=r"중복|겹치|dedup|duplicat",
    check=r"검사|검증|규칙|\bcheck|\brule|validat",
    key=r"키|갱신|업서트|추가|쌓|누적|덮어|교체|\bkey|upsert|update|append|overwrite|replace",
)


def plain(text):
    return " ".join(str(text).split()).lower()


def listed(value):
    return value if isinstance(value, list) else [value]


def spoken(kind, request, values=()):
    text = request.casefold()
    if re.search(SPOKEN[kind], text):
        return True
    return any(v.casefold() in text for v in values)


def queries(graph):
    return [plain(s["query"]) for s in graph.values() if s["type"] == "sql"]


def columns_of(condition):
    """The columns a condition speaks of, or None where it cannot be read."""
    parts = ai_about.parts_of(condition)
    if parts is None:
        return None
    return [{c.name.casefold() for c in p.find_all(exp.Column)} for p in parts]


def gone_parts(old, new):
    """The parts of the condition ``old`` of whose columns ``new`` says nothing
    at all. None where it cannot be told."""
    was, now = columns_of(old), columns_of(new)
    if was is None or now is None:
        return None
    said = set().union(*now)
    return [p for p, c in zip(ai_about.parts_of(old), was) if c and not c & said]


def instead_of(graph, now, key, columns):
    """The filter of the draft which stands where the filter ``key`` of the job
    stood, worded otherwise: one which speaks of all its columns."""
    was = columns_of(now[key]["condition"])
    if not was or not set().union(*was):
        return None
    for name, step in graph.items():
        if step["type"] == "filter" and name not in now and not gone_parts(
            now[key]["condition"], step["condition"]
        ) and columns_of(step["condition"]) is not None:
            return name
    return None


def lost_steps(now, graph, request, columns=lambda key: None):
    """(key) of filters and dedupes which are gone, parents first."""
    found = []
    conditions = [
        plain(s["condition"]) for s in graph.values() if s["type"] == "filter"
    ]
    kept = [
        plain(s.get("key")) for s in graph.values() if s["type"] == "dedupe"
    ]
    for key, step in now.items():
        kind = step["type"]
        if kind not in ("filter", "dedupe") or graph.get(key, {}).get("type") == kind:
            continue
        if kind == "filter":
            condition = plain(step["condition"])
            if any(condition in other for other in (*conditions, *queries(graph))) or any(
                renamed(condition, other, columns(key)) for other in conditions
            ):
                continue
            values = re.findall(r"'([^']+)'", step["condition"])
            # A query which names each of the values decides about them itself.
            if values and any(
                all(f"'{v.lower()}'" in query for v in values) for query in queries(graph)
            ):
                continue
        else:
            if plain(step.get("key")) in kept or any(
                "distinct" in q for q in queries(graph)
            ):
                continue
            values = ()
        if not spoken(kind, request, values):
            found.append(key)
    return found


def conjuncts(condition):
    """The parts of a condition which all have to hold, or None where one of
    them alone lets a row in."""
    parts, depth, last, text = [], 0, 0, plain(condition)
    for found in re.finditer(r"'(?:[^']|'')*'|[()]|\band\b|\bor\b|\bbetween\b", text):
        word = found[0]
        if word in "()":
            depth += 1 if word == "(" else -1
        elif depth == 0 and word in ("or", "between"):
            return None
        elif depth == 0 and word == "and":
            parts.append(text[last:found.start()].strip())
            last = found.end()
    return {*parts, text[last:].strip()}


def narrower(old, new):
    """Whether the new condition is plainly all of the old one, and more."""
    if plain(old) == plain(new):
        return True
    was, now = conjuncts(old), conjuncts(new)
    return now is not None and (plain(old) in now or bool(was) and was <= now)


TOKEN = re.compile(r"""'(?:[^']|'')*'|"[^"]+"|[^\W\d]\w*|\d+(?:\.\d+)?|\S""")


def renamed(old, new, columns):
    """Whether two conditions differ only in names of columns which the data no
    longer has, each written as one which it has."""
    if not columns:
        return False
    bare = lambda text: [t.strip('"') for t in TOKEN.findall(plain(text))]
    was, now = bare(old), bare(new)
    return len(was) == len(now) and all(
        a == b or a not in columns and b in columns for a, b in zip(was, now)
    )


def renames_only(old, new, columns):
    """Whether a rule or key names as many columns, the lost ones by new names."""
    if not columns or old is None or new is None:
        return False
    if isinstance(old, dict) or isinstance(new, dict):
        return False
    was, now = [plain(v) for v in listed(old)], [plain(v) for v in listed(new)]
    return len(now) >= len(was) and all(v in now or v not in columns for v in was)


def literals(text):
    return set(re.findall(r"'([^']+)'|(?<![\w.])(\d+(?:\.\d+)?)(?![\w.])", str(text)))


def asked_value(old, new, request):
    """Whether the request names a value which only the new condition has."""
    return any(
        (quoted or number).casefold() in request.casefold()
        for quoted, number in literals(new) - literals(old)
    )


def set_fields(key, names, values):
    def change(graph):
        if key not in graph:
            return graph
        graph = ai_edit.copy(graph)
        step = {n: v for n, v in graph[key].items() if n not in names}
        graph[key] = dict(step, **{n: values[n] for n in names if n in values})
        return graph

    return change


def where(query):
    found = re.search(
        r"\bwhere\b(.*?)(?=\bgroup by\b|\border by\b|\bhaving\b|\blimit\b|\bunion\b|$)",
        plain(query),
    )
    return found[1].strip() if found else None


def changed(key, old, new, keep, drop, narrow):
    """A filter which is still there, and lets in other rows than it did: both
    are said and neither is chosen for the person."""
    return dict(
        id=f"keep:{key}", text=("aiQFilterChanged", dict(old=old, new=new)),
        keep=keep, drop=drop, narrow=narrow, changed=(old, new),
    )


def loosened(now, graph, request, columns):
    """Filters, conditions of SQL and joins which are still there and may let
    in more than they did. ``narrow``, where there is one, holds both the old
    condition and the new: a draft which calculates the same is no looser."""
    found = []
    for key, step in now.items():
        new = graph.get(key, {})
        kind = step["type"]
        if new.get("type") != kind:
            continue
        narrow = None
        if kind == "filter":
            old, drafted = step["condition"], new["condition"]
            if narrower(old, drafted) or renamed(old, drafted, columns(key)) or spoken(
                "filter", request, re.findall(r"'([^']+)'", old)
            ) or asked_value(old, drafted, request):
                continue
            names = ("condition",)
            gone = gone_parts(old, drafted)
            both = set_fields(key, names, dict(condition=f"({drafted}) AND ({old})"))
            if not gone:  # Worded otherwise, widened or narrowed: not missing.
                found.append(changed(
                    key, old, drafted, set_fields(key, names, step),
                    set_fields(key, names, new), both,
                ))
                continue
            words = " AND ".join(p.sql(dialect="postgres") for p in gone)
            partly = len(gone) < len(ai_about.parts_of(old))
            found.append(dict(
                id=f"keep:{key}", text=("aiQKeepFilter", dict(what=words if partly else old)),
                keep=set_fields(key, names, dict(condition=f"({drafted}) AND ({words})"))
                if partly else set_fields(key, names, step),
                drop=set_fields(key, names, new), narrow=both,
            ))
            continue
        elif kind == "sql":
            old = where(step["query"])
            if old is None or old in plain(new["query"]) or renamed(
                old, where(new["query"]) or "", columns(key)
            ) or spoken(
                "filter", request, re.findall(r"'([^']+)'", step["query"])
            ) or asked_value(step["query"], new["query"], request):
                continue
            names, what = ("query",), old
            drafted = where(new["query"])
            if drafted and gone_parts(old, drafted) == []:
                found.append(changed(
                    key, old, drafted, set_fields(key, names, step),
                    set_fields(key, names, new), None,
                ))
                continue
        elif kind == "join":
            # Another column in its place is no looser; one pair fewer is.
            pairs = lambda s: len(s["key"]) if isinstance(s.get("key"), dict) \
                else len(listed(s.get("key")))
            looser = step.get("how") == "inner" and new.get("how") != "inner"
            if not (looser or pairs(new) < pairs(step)) or spoken("filter", request):
                continue
            names, what = ("how", "key"), f"{step.get('how')} {step.get('key')}"
        else:
            continue
        found.append(dict(
            id=f"keep:{key}", text=("aiQKeepFilter", dict(what=what)),
            keep=set_fields(key, names, step), drop=set_fields(key, names, new),
            narrow=narrow,
        ))
    return found


def readers(now, graph, key):
    """The steps of the draft which read the rows ``key`` gave."""
    found = []
    for reader in ai_edit.consumers(now, key):
        if reader in graph:
            found.append(reader)
        else:
            found += readers(now, graph, reader)
    return found


def put_step(now, key):
    """Put a step with one input back where it stood."""

    def change(graph):
        if key in graph:
            return graph
        above = now[key]["inputs"][0]
        behind = [
            k for k in readers(now, graph, key) if above in graph[k].get("inputs", ())
        ]
        if not behind:  # Regrouped straight from the data: one reader of it.
            readers_of = [k for k, s in graph.items() if above in s.get("inputs", ())]
            behind = readers_of if len(readers_of) == 1 else []
        if above not in graph or not behind:
            raise Rejected.why("aiWhyPutBack")
        step = {n: v for n, v in now[key].items() if n != "inputs"}
        graph, made = ai_edit.insert_after(graph, above, step, key, behind)
        return graph

    return change


def take_step(key):
    return lambda g: ai_edit.remove_node(g, key) if key in g else g


def check_above(graph, load):
    above = (graph.get(load, {}).get("inputs") or [None])[0]
    return above if graph.get(above, {}).get("type") == "check" else None


def set_rule(load, rule, value):
    """``value`` None takes the rule away, and a check without rules with it."""

    def change(graph):
        if load not in graph:
            return graph
        graph = ai_edit.copy(graph)
        check = check_above(graph, load)
        if check is None:
            if value is None:
                return graph
            graph, check = ai_edit.insert_after(
                graph, graph[load]["inputs"][0], dict(type="check"), "verify", [load]
            )
        step = {k: v for k, v in graph[check].items() if k != rule}
        if value is not None:
            step[rule] = value
        graph[check] = step
        if not set(step) & set(RULES):
            graph = ai_edit.remove_node(graph, check)
        return graph

    return change


def less(old, new):
    """Whether a rule asks for less than it did."""
    if new is None:
        return True
    if isinstance(old, dict):
        return not set(old) <= set(new or {})
    if isinstance(old, (list, str)):
        return not set(listed(old)) <= set(listed(new))
    return False


def set_key(load, settings):
    def change(graph):
        if load not in graph:
            return graph
        graph = ai_edit.copy(graph)
        step = {
            k: v for k, v in graph[load].items()
            if k not in ("mode", "key", "replace_by", "remove_missing")
        }
        graph[load] = dict(step, **settings)
        return graph

    return change


def put_table(now, key):
    """Put a table back, with the steps it is made of which are gone."""

    def change(graph):
        graph = ai_edit.copy(graph)
        todo = [key]
        while todo:
            name = todo.pop()
            if name not in graph and name in now:
                graph[name] = dict(now[name])
                todo += now[name].get("inputs", ())
        return graph

    return change


def removals(now, graph, request, given=lambda key: None, asked_of=()):
    """Each as dict(id, text, keep, drop): ``keep`` puts it back into the
    draft, ``drop`` takes it out again."""
    found = loosened(now, graph, request, given)
    # A table is never taken away without the question, whatever was said.
    written = {s["table"] for s in graph.values() if s["type"] == "load"} | set(asked_of)
    for key, step in now.items():
        if step["type"] == "load" and step["table"] not in written:
            found.append(dict(
                id=f"keep:{key}:table", text=("aiQKeepTable", dict(table=step["table"])),
                keep=put_table(now, key), drop=take_step(key),
            ))
    for key in lost_steps(now, graph, request, given):
        step = now[key]
        if step["type"] == "filter" and (other := instead_of(graph, now, key, given(key))):
            drafted = graph[other]["condition"]
            found.append(changed(
                key, step["condition"], drafted,
                set_fields(other, ("condition",), step),
                set_fields(other, ("condition",), graph[other]), None,
            ))
            continue
        if step["type"] == "filter":
            text = ("aiQKeepFilter", dict(what=step["condition"]))
        else:
            columns = ", ".join(map(str, listed(step.get("key") or "*")))
            text = ("aiQKeepDedupe", dict(what=columns))
        found.append(dict(
            id=f"keep:{key}", text=text, keep=put_step(now, key), drop=take_step(key)
        ))
    for load, step in now.items():
        if step["type"] != "load" or graph.get(load, {}).get("type") != "load":
            continue
        table = graph[load]["table"]
        old = now.get(check_above(now, load), {})
        new = graph.get(check_above(graph, load), {})
        for rule in RULES:
            if rule in old and less(old[rule], new.get(rule)) and not renames_only(
                old[rule], new.get(rule), given(load)
            ):
                if not spoken("check", request):
                    found.append(dict(
                        id=f"keep:{load}:{rule}",
                        text=("aiQKeepCheck", dict(table=table, what=rule)),
                        keep=set_rule(load, rule, old[rule]),
                        drop=set_rule(load, rule, new.get(rule)),
                    ))
        if step.get("key") and not spoken("key", request):
            if less(step["key"], graph[load].get("key")) and not renames_only(
                step["key"], graph[load].get("key"), given(load)
            ):
                names = ("mode", "key", "replace_by", "remove_missing")
                said = ", ".join(map(str, listed(step["key"])))
                found.append(dict(
                    id=f"keep:{load}:key",
                    text=("aiQKeepKey", dict(table=table, what=said)),
                    keep=set_key(load, {n: step[n] for n in names if n in step}),
                    drop=set_key(
                        load, {n: graph[load][n] for n in names if n in graph[load]}
                    ),
                ))
    return found
