"""What the person did not say, asked as questions with choices.

Our code finds them in the draft and in the data. A choice changes the draft by
code, so that the AI is not asked again.

A question holds its words as keys of the languages, and ``change``: for each
option what it does to a graph. All changes start from the draft as it was
read, so that a choice can be taken back.
"""

import re
from datetime import date

import pyarrow as pa
import pyarrow.compute as pc

from sqlglot.tokens import Tokenizer, TokenType

from . import ai_edit, combine, integrity, storage
from .ai_calc import check_of, source_of

FILTER = re.compile(
    r"""^\s*("(?:[^"]|"")+"|[^\s"'()=<>!]+)\s*(=|!=|<>)\s*'((?:[^']|'')*)'\s*$"""
)
IN_LIST = re.compile(
    r"""^\s*("(?:[^"]|"")+"|[^\s"'()=<>!]+)\s+(not\s+)?in\s*\(\s*('(?:[^']|'')*'(?:\s*,\s*'(?:[^']|'')*')*)\s*\)\s*$""",
    re.I,
)
PAID = re.compile(r"(?i)^(paid|complete|completed|결제|결제 ?완료|완료)$")
REFUND = re.compile(r"(?i)refund|return|환불|취소|cancel")
# The words which say what happens on the next run, by the mode they mean.
MODE_WORDS = dict(
    append=re.compile(r"(?i)추가|쌓|누적|덧붙|아래에 ?더|append|accumulat|add (the )?(new )?rows"),
    overwrite=re.compile(r"(?i)덮어|새로 ?(써|쓰|만들어 ?줘 ?매번)|전체를 새로|overwrite|replace the (table|contents)"),
    upsert=re.compile(r"(?i)갱신|업서트|upsert|update (the )?(existing |same )?rows"),
)
DEDUPE_WORDS = re.compile(
    r"(?i)중복|겹치|하나만|한 ?(줄|행|건)만|최신|마지막|가장 ?(최근|처음)|유일|고유"
    r"|dedup|duplicat|unique|distinct|latest|newest|oldest|most recent|one (row )?(per|for each)"
)
NOT_WORDS = re.compile(
    r"(?i)제외|빼|아닌|말고|없는|않은|exclud|except|without|\bnot\b|\bno\b|other than"
)
REFUSE = re.compile(
    r"(?i)(겹치|중복)[^.!?\n]{0,30}(실패|멈|거부|거절|저장하지|저장 ?안|넣지|막아|알려)"
    r"|(refuse|reject|fail|stop)[^.!?\n]{0,40}duplicat|duplicat[^.!?\n]{0,40}(refuse|reject|fail|stop|error)"
)
KEEP_ALL = re.compile(
    r"(?i)(겹치는|중복)[^.!?\n]{0,20}(지우지|남겨|그대로|빼지)"
    r"|keep (the |all )?duplicate|(do not|don't) (remove|drop) (the )?duplicate"
)
# ASCII, so that a particle written onto a name is no part of it.
TABLE_NAME = re.compile(
    r"(?<![\w./-])([A-Za-z_]\w*\.[A-Za-z_]\w*)(?![\w/-]|\.\w)", re.A
)
DATA_ENDINGS = ("csv", "tsv", "json", "jsonl", "parquet", "orc", "avro", "yaml", "yml")
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
DAY = re.compile(
    r"(?i)(?:(\d{4})\s*년\s*)?(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일"
    r"|(?<![\d/.-])(\d{1,2})/(\d{1,2})(?![\d/.])"
    rf"|\b({'|'.join(MONTHS)})[a-z]*\.? (\d{{1,2}})(?:st|nd|rd|th)?(,? \d{{4}})?"
)


def question(key, text, options=(), *, selected=None, note=None, kind="choice", value=None):
    """``options``: (id, label, change) where a label is (key, words) or text."""
    return dict(
        id=key,
        kind=kind,
        text=text,
        note=note,
        selected=selected,
        value=value,
        options=[dict(id=i, label=label) for i, label, _ in options],
        change={i: change for i, _, change in options},
    )


def keep(graph):
    return graph


def shown_name(graph, key):
    step = graph[key]
    return step.get("name") or step.get("table") or key


def loads(graph):
    return [k for k, s in graph.items() if s["type"] == "load"]


def touched(graph, now):
    """Steps a draft adds or changes."""
    plain = lambda s: {k: v for k, v in s.items() if k not in ("x", "y", "name")}
    return {k for k, s in graph.items() if k not in now or plain(s) != plain(now[k])}


# What the person said, checked afterwards.


def table_names(request, sources):
    """The names of tables the request writes, apart from data and files."""
    known = {s.step.get("table") for s in sources if s.step["type"] == "iceberg"}
    return [
        name for name in dict.fromkeys(TABLE_NAME.findall(request))
        if name.rsplit(".", 1)[1].lower() not in DATA_ENDINGS and name not in known
    ]


# A name stands for a table beyond doubt after or before these words, or quoted.
BEFORE_TABLE = re.compile(
    r"(?i)(?:\b(?:into|(?:append|add|save|write|load)[ds]?(?: \w+){0,2} (?:to|as|in)|"
    r"table(?: name)?(?: is)?(?: called| named)?)|"
    r"테이블(?:\s*(?:이름|명))?(?:은|는|을|를)?)\s*[:=]?\s*$"
)
AFTER_TABLE = re.compile(
    r"(?i)^\s*(?:table\b|테이블|(?:에|으로|로)\s*(?:저장|추가|적재|넣|쌓|덧붙))"
)
QUOTES = ("`", '"', "'", "“", "”", "‘", "’")


def of_data(name, sources):
    """Whether a dotted name is a column of the data, such as orders.amount."""
    owner, column = (part.casefold() for part in name.rsplit(".", 1))
    for source in sources:
        columns = {n.casefold() for n, _ in source.columns or ()}
        path = str(source.step.get("path") or source.step.get("table") or "")
        called = {source.key.casefold(), path.rsplit("/", 1)[-1].split(".")[0].casefold()}
        called.add(path.rsplit(".", 1)[-1].casefold())
        if name.casefold() in columns or (column in columns and owner in called):
            return True
    return False


def named_tables(request, sources, own=()):
    """The names the request gives a table beyond doubt. ``own``: the tables
    the job saves already."""
    found = []
    for name in table_names(request, sources):
        # "e.g" and "i.e" are words.
        if all(len(part) == 1 for part in name.split(".")) or of_data(name, sources):
            continue
        for match in re.finditer(rf"(?<![\w./-]){re.escape(name)}(?![\w/-]|\.\w)", request, re.A):
            before, after = request[: match.start()], request[match.end() :]
            quoted = before.endswith(QUOTES) and after.startswith(QUOTES)
            if (quoted or name in own or BEFORE_TABLE.search(before)
                    or AFTER_TABLE.search(after)):
                found.append(name)
                break
    return found


def days(request):
    """(month, day) which the request names without a year."""
    found = []
    for match in DAY.finditer(request):
        year, m1, d1, m2, d2, month, d3, year2 = match.groups()
        if year or year2:
            continue
        if m1:
            pair = int(m1), int(d1)
        elif m2:
            pair = int(m2), int(d2)
        else:
            pair = MONTHS.index(month.lower()) + 1, int(d3)
        if 1 <= pair[0] <= 12 and 1 <= pair[1] <= 31:
            found.append(pair)
    return found


def expected_year(month, day, today):
    """The year of the last such day which has come."""
    return today.year if (month, day) <= (today.month, today.day) else today.year - 1


def sql_fields(step):
    for field in ("condition", "query", "metrics", "group_by", "columns"):
        value = step.get(field)
        if isinstance(value, str):
            yield field, None, value
        elif isinstance(value, dict):
            for k, v in value.items():
                if isinstance(v, str):
                    yield field, k, v
                elif isinstance(v, dict) and isinstance(v.get("sql"), str):
                    yield field, (k, "sql"), v["sql"]


def with_field(step, field, key, value):
    step = dict(step)
    if key is None:
        step[field] = value
    elif isinstance(key, tuple):
        step[field] = {**step[field], key[0]: {**step[field][key[0]], key[1]: value}}
    else:
        step[field] = {**step[field], key: value}
    return step


def years_in(graph, month, day):
    pattern = re.compile(rf"'(\d{{4}})-{month:02d}-{day:02d}(?=[' T])")
    return {
        int(found)
        for step in graph.values()
        for _, _, text in sql_fields(step)
        for found in pattern.findall(text)
    }


def set_year(month, day, year):
    pattern = re.compile(rf"'\d{{4}}(?=-{month:02d}-{day:02d}[' T])")

    def change(graph):
        graph = ai_edit.copy(graph)
        for key, step in graph.items():
            for field, at, text in list(sql_fields(step)):
                step = with_field(step, field, at, pattern.sub(f"'{year}", text))
            graph[key] = step
        return graph

    return change


def may_drop_rows(sql):
    """Whether a query has a word by which rows are left out."""
    try:
        tokens = Tokenizer().tokenize(sql)
    except Exception:
        return False
    words = [
        "" if t.token_type == TokenType.STRING else " ".join(t.text.upper().split())
        for t in tokens
    ]
    for i, word in enumerate(words):
        before, after = words[i - 1] if i else "", words[i + 1 : i + 2]
        if word in ("WHERE", "HAVING", "LIMIT", "DISTINCT", "QUALIFY", "FETCH",
                    "INTERSECT", "EXCEPT"):
            return True
        # A join which is not said to be left or full drops rows without partner.
        if word == "JOIN" and before not in ("LEFT", "FULL", "OUTER", "CROSS"):
            return True
        if word == "UNION" and after != ["ALL"]:
            return True
    return False


def set_table(load, name):
    def change(graph):
        graph = ai_edit.copy(graph)
        if load in graph:
            table = storage.name(name)
            if any(s.get("table") == table for k, s in graph.items()
                   if k != load and s["type"] == "load"):
                raise ValueError("That table is saved by another step")
            graph[load] = dict(graph[load], table=table)
        return graph

    return change


def set_mode(load, mode, key=None, replace_by=None):
    def change(graph):
        graph = ai_edit.copy(graph)
        if load in graph:
            step = {
                k: v for k, v in graph[load].items()
                if k not in ("key", "replace_by", "remove_missing")
            }
            step["mode"] = mode
            if key:
                step["key"] = key
            if replace_by:
                step["replace_by"] = replace_by
            graph[load] = step
        return graph

    return change


def fixes(graph, now, request, sources, calc_data, today=None):
    """What the request says plainly and the draft does not do: changed by code
    and asked. Returns the graph and the questions."""
    today = today or date.today()
    questions = []
    new_loads = [k for k in loads(graph) if k not in now]
    own = {s["table"] for s in now.values() if s["type"] == "load"}
    names = named_tables(request, sources, own)
    if len(names) == 1 and len(new_loads) == 1 and len(loads(graph)) == 1:
        load = new_loads[0]
        drafted = graph[load]["table"]
        if drafted != names[0]:
            graph = set_table(load, names[0])(graph)
            questions.append(question(
                f"named:{load}",
                ("aiQNamedTable", {}),
                [("named", names[0], keep),
                 ("drafted", drafted, set_table(load, drafted))],
                selected="named",
            ))
    for month, day in dict.fromkeys(days(request)):
        wanted = expected_year(month, day, today)
        found = years_in(graph, month, day) - set().union(
            *[{y} for y in years_in(now, month, day)], set()
        )
        if not found or found == {wanted}:
            continue
        graph = set_year(month, day, wanted)(graph)
        other = sorted(found - {wanted})[0]
        label = lambda y: ("aiQDay", dict(day=f"{y}-{month:02d}-{day:02d}"))
        questions.append(question(
            f"year:{month:02d}-{day:02d}",
            ("aiQYear", dict(day=f"{month}/{day}")),
            [(str(wanted), label(wanted), keep),
             (str(other), label(other), set_year(month, day, other))],
            selected=str(wanted),
        ))
    graph, found = duplicates(graph, now, request)
    return graph, questions + found


def duplicates(graph, now, request):
    """"Refuse duplicates" is not "remove duplicates", nor is "keep them"."""
    refuse, keeps = REFUSE.search(request), KEEP_ALL.search(request)
    questions = []
    if not (refuse or keeps):
        return graph, questions
    for key in [k for k, s in graph.items() if s["type"] == "dedupe" and k not in now]:
        step = graph[key]
        columns = step.get("key")
        if step.get("keep") or not columns:
            continue
        removed = ai_edit.remove_node(graph, key)
        if refuse and not keeps:
            # The rule is put on each table which the step fed, where the
            # columns reach it under their names.
            fed = [k for k in loads(graph) if straight(graph, key, source_of(graph, k))]
            if not fed:
                continue
            changed = removed
            for load in fed:
                changed = ai_edit.add_check(changed, load, "unique", columns)
            restore = (lambda before: lambda _: before)(graph)
            graph = changed
            questions.append(question(
                f"duplicates:{key}",
                ("aiQDuplicates", {}),
                [("refuse", ("aiQDuplicatesRefuse", {}), keep),
                 ("remove", ("aiQDuplicatesRemove", {}), restore)],
                selected="refuse",
            ))
        else:
            restore = (lambda before: lambda _: before)(graph)
            graph = removed
            questions.append(question(
                f"duplicates:{key}",
                ("aiQDuplicates", {}),
                [("keep", ("aiQDuplicatesKeep", {}), keep),
                 ("remove", ("aiQDuplicatesRemove", {}), restore)],
                selected="keep",
            ))
    return graph, questions


def straight(graph, above, below):
    """Whether ``below`` is ``above``, or follows it by steps which keep rows
    and names."""
    while below != above:
        step = graph.get(below, {})
        if step.get("type") not in ("filter", "check"):
            return False
        below = step["inputs"][0]
    return True


# A measure which more than one column is called.

MEASURES = r"(?i)\b(sum|avg|mean|min|max|median)\s*\(\s*(?:distinct\s+)?(?:\w+\.)?\"?{}\"?\s*\)"


def words_of(name):
    return [w.casefold() for w in re.split(r"[_\s\-]+|(?<=[a-z])(?=[A-Z])", name) if w]


def related(a, b):
    """The shorter of two names, where the other only says more of it."""
    short, long = sorted((a, b), key=len)
    some, more = set(words_of(short)), set(words_of(long))
    if not some or short.casefold() == long.casefold():
        return None
    if some < more or (not short.isascii() and short in long):
        return short
    return None


def names(request, column):
    """Whether the request writes a column, its words together or apart."""
    words = words_of(column)
    if not column.isascii():
        return "".join(words) in "".join(request.split()).casefold()
    written = r"[ _\-]*".join(map(re.escape, words))
    return bool(re.search(rf"(?i)(?<![a-z_]){written}s?(?![a-z_])", request))


def numeric(kind):
    return kind.startswith(("int", "uint", "float", "double", "decimal"))


def measured(graph, keys, column):
    pattern = MEASURES.format(re.escape(column))
    for key in keys:
        for field, _, text in sql_fields(graph[key]):
            if field in ("metrics", "query") and re.search(pattern, text):
                return True
    return False


def which_questions(graph, now, request, context):
    """The request says "amount", and the data has amount and total_amount."""
    if not request:
        return []
    new = touched(graph, now)
    before = {k for k in now if now[k]["type"] not in ("file", "database", "iceberg")}
    found, asked = [], set()
    for key in graph:
        source = context.known.get(key)
        if source is None or source.columns is None:
            continue
        columns = [n for n, kind in source.columns if numeric(kind)]
        for column in columns:
            if column in asked or not measured(graph, new, column):
                continue
            if measured(now, before, column):
                continue  # The job added it up already.
            others = [
                o for o in columns
                if (base := related(column, o))
                and names(request, base)
                and not names(request, max((column, o), key=len))
                and not measured(graph, new, o)
            ]
            # A name which another source has too cannot be renamed safely.
            elsewhere = {
                n for k in graph if k != key and k in context.known
                for n, _ in context.known[k].columns or ()
            }
            if not others or column in elsewhere:
                continue
            asked.add(column)
            options = [(column, column, keep)] + [
                (o, o, (lambda a, b: lambda g: ai_edit.rename_column(g, a, b, True))(column, o))
                for o in others[:4] if o not in elsewhere
            ]
            if len(options) > 1:
                found.append(question(
                    f"which:{column}", ("aiQWhich", {}), options, selected=column
                ))
    return found


# A grouping by a column of which the rows above hold one value.

COLUMN = re.compile(r"""^\s*("(?:[^"]|"")+"|[^\s"'(),]+)\s*$""")


def held(condition):
    """The column a condition holds to one value, and the value."""
    if (found := FILTER.match(condition)) and found[2] == "=":
        return column_of(found[1]), found[3].replace("''", "'")
    if (found := IN_LIST.match(condition)) and not found[2]:
        values = re.findall(r"'((?:[^']|'')*)'", found[3])
        if len(values) == 1:
            return column_of(found[1]), values[0].replace("''", "'")
    return None


def one_group(graph, key, calc, request):
    """"By status" after "status = 'paid'" gives one group: asked, where the
    data has more."""
    written = graph[key].get("group_by")
    if isinstance(written, dict) and len(written) == 1:
        written = next(iter(written.values()))
    if calc.late or not (isinstance(written, str) and COLUMN.match(written)):
        return []
    column = column_of(written.strip())
    if key not in calc.data or len(calc.data[key]) != 1:
        return []
    child = key
    while True:
        above = graph[child]["inputs"][0]
        step = graph[above]
        if step["type"] not in ("filter", "dedupe", "join"):
            return []
        found = held(step.get("condition", "")) if step["type"] == "filter" else None
        if found and found[0] == column:
            break
        child = above
    data = calc.data.get(step["inputs"][0])
    if data is None or column not in data.column_names:
        return []
    if pc.count_distinct(data[column]).as_py() < 2:
        return []
    # Asked for: "only paid, by status".
    if found[1].casefold() in request.casefold() and not NOT_WORDS.search(request):
        return []
    condition = step["condition"]
    asked = question(
        f"onegroup:{above}",
        ("aiQOneGroup", dict(condition=condition)),
        [("drafted", ("aiQFilterOnly", dict(condition=condition)), keep),
         ("all", ("aiQFilterAll", {}), passed_by(above, child))],
        selected="drafted",
    )
    return [dict(asked, important=True)]


def passed_by(key, child):
    """The step ``child`` reads what the filter read; the filter goes where no
    other step reads it."""
    def change(graph):
        if key not in graph or child not in graph:
            return graph
        if not any(key in s.get("inputs", ()) for k, s in graph.items() if k != child):
            return ai_edit.remove_node(graph, key)
        graph = ai_edit.copy(graph)
        source = graph[key]["inputs"][0]
        inputs = [source if i == key else i for i in graph[child]["inputs"]]
        graph[child] = dict(graph[child], inputs=inputs)
        return graph

    return change


# What the person did not say at all.


def questions(graph, now, calc, request, context, before_questions=(), extra=()):
    """The questions of a draft, over what was calculated for it."""
    found = list(before_questions)
    found += source_questions(graph, now, context)
    found += which_questions(graph, now, request, context)
    new = touched(graph, now)
    partner_columns = set()
    for key in graph:
        if key not in new:
            continue
        kind = graph[key]["type"]
        if kind == "filter":
            old = now.get(key, {}).get("condition", "")
            found += filter_question(graph, key, calc, request, old)
        elif kind == "dedupe":
            found += dedupe_question(graph, key, calc, request)
        elif kind == "join":
            asked, columns = join_questions(graph, key, calc, now)
            found += asked
            partner_columns |= columns
    for key in graph:
        if key in new and graph[key]["type"] == "aggregate":
            if asked := one_group(graph, key, calc, request):
                # It offers all rows too: one question of the filter is enough.
                same = "filter:" + asked[0]["id"].partition(":")[2]
                found = [q for q in found if q["id"] != same] + asked
    for load in loads(graph):
        if load in now:
            continue
        found += empty_questions(graph, load, calc, partner_columns)
        found += mode_question(graph, load, calc, request)
        found += table_question(graph, load, calc, request, context)
    return found + list(extra)


def source_questions(graph, now, context):
    found = []
    had = {k for k in now}
    for key in graph:
        source = context.known.get(key)
        if key not in context.offered or key in had or source is None:
            continue
        options = [("use", ("aiQSourceUse", {}), keep)]
        needed = used_columns(graph, key, source)
        # Of the same types: the steps must be able to read them as before.
        typed = {(n, t) for n, t in source.columns or () if n in needed}
        for other in context.offered:
            candidate = context.known[other]
            if other == key or other in graph or candidate.columns is None:
                continue
            if typed <= set(candidate.columns) and needed <= {n for n, _ in typed}:
                label = candidate.shown()
                options.append((
                    f"other:{other}",
                    ("aiQSourceOther", dict(name=label)),
                    swap_source(key, other, candidate),
                ))
        options.append(("pick", ("aiQSourcePick", {}), keep))
        asked = question(
            f"source:{key}", ("aiQSource", dict(name=source.shown())), options[:5],
            selected="use",
        )
        for option in asked["options"]:
            if option["id"] == "pick":
                option["action"] = "pick"
        found.append(asked)
    return found


def used_columns(graph, key, source):
    """The columns of a source which the steps name."""
    words = []
    for k, step in graph.items():
        if step["type"] in ("file", "database", "iceberg"):
            continue
        words.append(repr({n: v for n, v in step.items() if n not in ("name", "inputs", "x", "y")}))
    text = " ".join(words)
    return {
        n for n, _ in source.columns or ()
        if re.search(rf"(?<![\w]){re.escape(n)}(?![\w])", text)
    }


def swap_source(key, other, candidate):
    def change(graph):
        if key not in graph:
            return graph
        graph = ai_edit.copy(graph)
        step = dict(candidate.step, inputs=[]) if "inputs" in graph[key] else dict(candidate.step)
        kept = {n: graph[key][n] for n in ("x", "y") if n in graph[key]}
        graph[other] = {**step, **kept}
        ai_edit.rewire(graph, key, other)
        del graph[key]
        return graph

    return change


def column_of(written):
    if written.startswith('"'):
        return written[1:-1].replace('""', '"')
    return written.lower()


UNITS = {"천": 10**3, "만": 10**4, "십만": 10**5, "백만": 10**6, "천만": 10**7, "억": 10**8, "k": 10**3}
AMOUNT = re.compile(r"(\d+(?:\.\d+)?)(천만|백만|십만|억|만|천|k(?![a-z]))", re.I)


def with_numbers(request):
    """The request, followed by each amount it says in words written in digits:
    "5만 원" says 50000, "1만 5천" says 15000."""
    plain = re.sub(r"(?<=\d),(?=\d{3})", "", request)
    found, end, total = [], None, 0
    for match in AMOUNT.finditer(re.sub(r"(?<=[억만천]) (?=\d)", "", plain)):
        value = float(match[1]) * UNITS[match[2].lower()]
        total = total + value if match.start() == end else value
        if match.start() == end:
            found.pop()
        found.append(total)
        end = match.end()
    return " ".join([plain, *(f"{v:.0f}" for v in found)])


def filter_question(graph, key, calc, request, old=""):
    step = graph[key]
    condition = step.get("condition", "")
    above = step["inputs"][0]
    if found := FILTER.match(condition):
        column, values, sign = column_of(found[1]), [found[3].replace("''", "'")], found[2]
    elif found := IN_LIST.match(condition):
        column = column_of(found[1])
        values = [v.replace("''", "'") for v in re.findall(r"'((?:[^']|'')*)'", found[3])]
        sign = "not in" if found[2] else "in"
    else:
        return any_filter_question(graph, key, calc, request, old)
    data = calc.data.get(above)
    if calc.late:
        return any_filter_question(graph, key, calc, request, old)
    if data is None or column not in data.column_names:
        return []
    # Named, and meant the same way round: "exclude paid" is not "paid".
    named = all(v.casefold() in with_numbers(request).casefold() for v in values)
    if named and bool(NOT_WORDS.search(request)) == (sign not in ("=", "in")):
        return []
    options = [
        ("drafted", ("aiQFilterOnly", dict(condition=condition)), keep),
        ("all", ("aiQFilterAll", {}), without(key)),
    ]
    if net := net_option(graph, key, column, values, sign, data):
        options.append(("net", ("aiQFilterNet", {}), net))
    left = len(data) - len(calc.data[key]) if key in calc.data else None
    return [question(
        f"filter:{key}",
        ("aiQFilter", dict(step=shown_name(graph, key))),
        options,
        selected="drafted",
        note=("aiQFilterNote", dict(count=left)) if left else None,
    )]


def literals(condition):
    """The texts and numbers a condition compares with."""
    try:
        tokens = Tokenizer().tokenize(condition)
    except Exception:
        return []
    return [
        t.text for t in tokens
        if t.token_type in (TokenType.STRING, TokenType.NUMBER)
    ]


def any_filter_question(graph, key, calc, request, old=""):
    """A condition of another shape: asked unless the request names all it
    compares with."""
    condition = graph[key].get("condition", "")
    values = literals(condition)
    # Whole numbers: 10 is not said by 100.
    said = lambda v: re.search(
        rf"(?<![\d.]){re.escape(v)}(?![\d.])" if v[:1].isdigit() else re.escape(v),
        with_numbers(request), re.I,
    )
    # What the step compared with before needs no saying, where it still does.
    had = literals(old) if old else []
    new = [v for v in values if v not in had]
    if values and new != values and new and all(map(said, new)) and old in condition:
        return []
    if values and all(map(said, values)):
        return []
    return [left_out_question(graph, key, calc, "filter", [
        ("drafted", ("aiQFilterOnly", dict(condition=condition)), keep),
        ("all", ("aiQFilterAll", {}), without(key)),
    ])]


def without(key):
    return lambda g: ai_edit.remove_node(g, key) if key in g else g


def left_out_question(graph, key, calc, prefix, options):
    above = graph[key]["inputs"][0]
    left = None
    if key in calc.data and above in calc.data:
        left = len(calc.data[above]) - len(calc.data[key])
    return question(
        f"{prefix}:{key}",
        ("aiQFilter", dict(step=shown_name(graph, key))),
        options,
        selected="drafted",
        note=("aiQFilterNote", dict(count=left)) if left else None,
    )


def dedupe_question(graph, key, calc, request):
    """Rows removed as duplicates which the request did not speak of."""
    step = graph[key]
    # Where a join looks rows up, the question about its repeats asks.
    if DEDUPE_WORDS.search(request) or any(
        s["type"] == "join" and s["inputs"][1] == key for s in graph.values()
    ):
        return []
    columns = step.get("key") or []
    columns = [columns] if isinstance(columns, str) else list(columns)
    label = ", ".join(columns) or "*"
    return [left_out_question(graph, key, calc, "dedupe", [
        ("drafted", ("aiQDedupeOne", dict(columns=label)), keep),
        ("all", ("aiQFilterAll", {}), without(key)),
    ])]


def net_option(graph, key, column, values, sign, data):
    """Paid minus refunded, where there is one of each and amounts to add."""
    if sign != "=" or len(values) != 1 or not PAID.match(values[0]):
        return None
    texts = data[column]
    if pa.types.is_dictionary(texts.type):
        texts = texts.cast(texts.type.value_type)
    present = [v for v in pc.unique(texts).to_pylist() if isinstance(v, str)]
    refunds = [v for v in present if REFUND.search(v)]
    readers = ai_edit.consumers(graph, key)
    if len(refunds) != 1 or len(readers) != 1 or graph[readers[0]]["type"] != "aggregate":
        return None
    aggregate, refunded = readers[0], refunds[0]
    summed = re.findall(
        r'(?i)\bsum\s*\(\s*("(?:[^"]|"")+"|[A-Za-z_]\w*)\s*\)',
        " ".join(ai_edit.metric_lines(graph[aggregate]["metrics"]).values()),
    )
    lines = " ".join(ai_edit.metric_lines(graph[aggregate]["metrics"]).values())
    # An aggregate with rows of its own cannot be given others.
    if re.search(r"(?i)\b(filter|over)\s*\(", lines):
        return None
    # A sum of an expression would still add the refunds.
    if len(re.findall(r"(?i)\bsum\s*\(", lines)) != len(summed):
        return None
    for name in map(column_of, summed):
        if name not in data.column_names:
            return None
        amounts = data[name].filter(pc.equal(data[column], refunded))
        # Refunds already written below zero must not be turned around again.
        if len(amounts) and (pc.min(amounts).as_py() or 0) < 0:
            return None
    if not summed:
        return None

    def change(g):
        if key not in g:
            return g
        g = ai_edit.copy(g)
        g[key] = dict(g[key], condition=(
            f"{ai_edit.written(column)} IN ({ai_edit.literal(values[0])}, "
            f"{ai_edit.literal(refunded)})"
        ))
        return ai_edit.net_of(g, aggregate, column, refunded)

    return change


def repeated_keys(table, columns):
    """How many values of the key stand on more than one row."""
    if not all(c in table.column_names for c in columns):
        return 0
    counted = table.group_by(columns).aggregate([([], "count_all")])
    return pc.sum(pc.greater(counted["count_all"], 1)).as_py() or 0


def times(column):
    return [
        f.name for f in column.schema
        if pa.types.is_timestamp(f.type) or pa.types.is_date(f.type)
    ]


def join_questions(graph, key, calc, now):
    step = graph[key]
    left, right = step["inputs"]
    found, columns = [], set()
    if left not in calc.data or right not in calc.data:
        return found, columns
    try:
        pairs = combine.pairs(step["key"])
    except ValueError:
        return found, columns
    lefts, rights = calc.data[left], calc.data[right]
    lookup = right
    if graph[right]["type"] == "dedupe":
        lookup = graph[right]["inputs"][0]
    repeats = repeated_keys(calc.data.get(lookup, rights), list(pairs.values()))
    if repeats:
        found += repeat_question(graph, key, calc, pairs, lookup, repeats)
    how = step.get("how", "inner")
    if how in ("inner", "left", "right"):
        # Keeping the rows without partner, and dropping them: a right join
        # also keeps every row of the right side, which stays so.
        kept, dropped = ("full", "right") if how == "right" else ("left", "inner")
        try:
            mask, _ = integrity.unmatched(lefts, rights, pairs)
            alone = pc.sum(mask).as_py() or 0
        except (KeyError, pa.ArrowException, ValueError):
            alone = 0
        if alone:
            columns = set(rights.column_names) - set(pairs.values())
            found.append(question(
                f"partner:{key}",
                ("aiQPartner", dict(count=alone)),
                [(kept, ("aiQPartnerKeep", {}), join_how(key, kept)),
                 (dropped, ("aiQPartnerDrop", {}), join_how(key, dropped))],
                selected=how,
            ))
    return found, columns


def join_how(key, how):
    def change(graph):
        graph = ai_edit.copy(graph)
        if key in graph:
            graph[key] = dict(graph[key], how=how)
        return graph

    return change


def repeat_question(graph, key, calc, pairs, lookup, count):
    step = graph[key]
    right = step["inputs"][1]
    columns = list(pairs.values())
    key_value = columns if len(columns) > 1 else columns[0]
    stamped = [c for c in times(calc.data[lookup]) if c not in columns]
    deduped = graph[right]["type"] == "dedupe" and right != lookup
    options = []

    def latest(g):
        if deduped or key not in g:
            return g
        g, made = ai_edit.insert_after(
            g, right,
            dict(type="dedupe", key=key_value, keep=dict(latest=stamped[0])),
            f"latest_{right}", [key],
        )
        return g

    def every(g):
        if deduped and key in g and right in g:
            return ai_edit.remove_node(g, right)
        return g

    if deduped or stamped:
        options.append(("latest", ("aiQRepeatLatest", {}), latest))
    # A rule of a table can stop the load only where the key of each row of the
    # left side still tells rows apart when they are saved.
    stop = stop_change(graph, key, calc, every)
    if stop:
        options.append(("stop", ("aiQRepeatStop", {}), stop))
    options.append(("all", ("aiQRepeatAll", {}), every))
    if len(options) < 2:
        return []
    return [question(
        f"repeat:{key}",
        ("aiQRepeat", {}),
        options,
        selected="latest" if deduped else "all",
        note=("aiQRepeatNote", dict(count=count, column=", ".join(columns))),
    )]


def stop_change(graph, join, calc, every):
    """Fail when a row of the left side is met twice, where that can be said."""
    left = graph[join]["inputs"][0]
    table = calc.data[left]
    unique = [
        n for n in table.column_names
        if re.search(r"(?i)(^|_)id$|번호$", n) and repeated_keys(table, [n]) == 0
        and table[n].null_count == 0
    ]
    if not unique:
        return None
    column = unique[0]
    fed = [k for k in loads(graph) if straight(graph, join, source_of(graph, k))]
    if not fed:
        return None

    def change(g):
        g = every(g)
        for load in fed:
            if load in g:
                g = ai_edit.add_check(g, load, "unique", column)
        return g

    return change


def empty_questions(graph, load, calc, partner_columns):
    above = source_of(graph, load)
    if above not in calc.data:
        return []
    table = calc.data[above]
    found = []
    for name in table.column_names:
        count = table[name].null_count
        if not count or name in partner_columns or count == len(table):
            continue

        def drop(g, name=name):
            if load not in g:
                return g
            at = check_of(g, load) or load
            g, _ = ai_edit.insert_after(
                g, g[at]["inputs"][0],
                dict(type="filter", condition=f"{ai_edit.written(name)} IS NOT NULL"),
                "filled", [at],
            )
            return g

        found.append(question(
            f"empty:{load}:{name}",
            ("aiQEmpty", dict(count=count, column=name)),
            [("keep", ("aiQEmptyKeep", {}), keep),
             ("drop", ("aiQEmptyDrop", {}), drop)],
            selected="keep",
        ))
        if len(found) == 2:
            break
    return found


def mode_question(graph, load, calc, request):
    step = graph[load]
    said = MODE_WORDS.get(step["mode"])
    if said and said.search(request) or step["mode"] == "replace_date":
        return []
    above = source_of(graph, load)
    table = calc.data.get(above)
    options = [("overwrite", ("aiQModeOverwrite", {}), set_mode(load, "overwrite"))]
    if table is not None:
        parent = graph.get(above, {})
        if parent.get("type") == "aggregate":
            groups = parent.get("group_by")
            if isinstance(groups, dict):
                names = list(groups)
            else:
                names = [g.strip().strip('"') for g in str(groups).split(",") if g.strip()]
            dated = [n for n in names if n in table.column_names
                     and (pa.types.is_date(table.schema.field(n).type))]
            if dated and all(n in table.column_names for n in names):
                options.append((
                    "replace_group",
                    ("aiQModeGroup", dict(column=dated[0])),
                    set_mode(load, "upsert", names if len(names) > 1 else names[0], dated[0]),
                ))
        else:
            unique = [
                n for n in table.column_names
                if re.search(r"(?i)(^|_)id$|번호$", n) and len(table)
                and table[n].null_count == 0 and repeated_keys(table, [n]) == 0
            ]
            if unique:
                options.append((
                    "upsert", ("aiQModeUpsert", dict(column=unique[0])),
                    set_mode(load, "upsert", unique[0]),
                ))
    options.append(("append", ("aiQModeAppend", {}), set_mode(load, "append")))
    drafted = step["mode"]
    if drafted == "upsert":
        chosen = "replace_group" if step.get("replace_by") else "upsert"
    else:
        chosen = drafted
    if chosen not in [o[0] for o in options]:
        options.insert(0, ("drafted", ("aiQModeDrafted", dict(mode=drafted)), keep))
        chosen = "drafted"
    else:
        options = [(i, label, keep if i == chosen else change) for i, label, change in options]
    return [question(f"mode:{load}", ("aiQMode", {}), options, selected=chosen)]


def table_question(graph, load, calc, request, context):
    name = graph[load]["table"]
    record = calc.records.get(load, {})
    exists = record.get("new_table") is False
    if name in table_names(request, context.known.values()) and not exists:
        return []
    return [question(
        f"table:{load}",
        ("aiQTable", {}),
        kind="text",
        value=name,
        note=("aiQTableExists", dict(table=name)) if exists else None,
    )]


def column_questions(graph, calc, added=()):
    """A table which was filled before takes no other columns by itself.
    ``added``: {load: difference} of those which the draft already adds."""
    found = []
    for load, differ in {**calc.columns, **dict(added)}.items():
        if load not in graph:
            continue
        note = columns_note(differ)
        adds = load in dict(added)
        options = [(
            "drafted",
            ("aiQColumnsStop", {}),
            add_columns(load, False) if adds else keep,
        )]
        if not differ["missing"]:
            options.append((
                "add", ("aiQColumnsAdd", {}), keep if adds else add_columns(load)
            ))
        options.append((
            "new",
            ("aiQColumnsNew", dict(table=differ["free"])),
            new_table(load, differ["free"]),
        ))
        found.append(question(
            f"columns:{load}",
            ("aiQColumnsAsk", dict(table=differ["table"])),
            options,
            selected="add" if adds else "drafted",
            note=note,
        ))
    return found


def columns_note(differ):
    missing, new = (", ".join(differ[n][:6]) for n in ("missing", "new"))
    if missing and new:
        return ("aiQColumnsBoth", dict(missing=missing, new=new))
    if missing:
        return ("aiQColumnsGone", dict(missing=missing))
    return ("aiQColumnsMore", dict(new=new))


def add_columns(load, add=True):
    def change(graph):
        graph = ai_edit.copy(graph)
        if load in graph:
            graph[load] = {k: v for k, v in graph[load].items() if k != "new_columns"}
            if add:
                graph[load]["new_columns"] = "add"
        return graph

    return change


def new_table(load, name):
    return lambda graph: set_table(load, name)(add_columns(load, False)(graph))


def rename_question(graph, now, step):
    """A new title for the changed step, where the draft gives one."""
    if step not in graph or step not in now:
        return graph, []
    title, old = graph[step].get("name"), now[step].get("name")
    if not title or title == old:
        return graph, []

    def back(g):
        g = ai_edit.copy(g)
        if step in g:
            if old:
                g[step]["name"] = old
            else:
                g[step].pop("name", None)
        return g

    return graph, [question(
        f"rename:{step}",
        ("aiQRename", {}),
        [("new", title, keep), ("old", ("aiQRenameKeep", {}), back)],
        selected="new",
    )]


def apply(base, asked, chosen):
    """The draft after the choices. ``chosen`` is {question id: (option, text)}."""
    graph = base
    for item in asked:
        choice = chosen.get(item["id"])
        if choice is None:
            continue
        option, value = choice
        if item["kind"] == "text":
            graph = set_table(item["id"].split(":", 1)[1], value)(graph)
        else:
            graph = item["change"][option](graph)
    return graph
