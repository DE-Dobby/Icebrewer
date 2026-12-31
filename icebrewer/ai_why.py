"""Why a request to the AI ended without a draft the person can use, in four
answers: what happened, whose limit it is, what was tried, and what to do now.

Every sentence is one of ours, with the names of this job put in. Nothing of an
engine's or a parser's sentence is copied: it may hold a value of a row and it
names things nobody has seen. A sentence is found by the key of the end or of
the refusal, and for the engine by the kind of its fault. A new way to end has
to be listed here (tests/test_ai_why.py).
"""

import difflib
import re

from .i18n import strings

# The limit of each way: request (it lacks something), data (it lacks it),
# limit (Icebrewer does not let the AI do it), model (the request was fine),
# server (slow, busy or away), setup (the connection of the AI), app (a fault of this program or of the moment).

# The key of a refusal of an answer -> (sentence, whose).
REFUSALS = {
    "aiWhyNeeds": ("needs", "data"),
    "aiWhyNewTable": ("newTable", "model"),
    "aiWhyFence": ("format", "model"),
    "aiWhyNoBlock": ("format", "model"),
    "aiWhyOneBlock": ("format", "model"),
    "aiWhyTooLong": ("tooLong", "model"),
    "aiWhyYaml": ("format", "model"),
    "aiWhySection": ("shape", "model"),
    "aiWhyMapping": ("shape", "model"),
    "aiWhyValue": ("shape", "model"),
    "aiWhyShape_rules": ("shape", "model"),
    "aiWhyShape_names": ("shape", "model"),
    "aiWhyShape_count": ("shape", "model"),
    "aiWhyShape_columns": ("shape", "model"),
    "aiWhyShape_values": ("shape", "model"),
    "aiWhyShape_range": ("shape", "model"),
    "aiWhyShape_reference": ("shape", "model"),
    "aiWhyCollect": ("collect", "limit"),
    "aiWhyCode": ("code", "limit"),
    "aiWhyNotListed": ("notListed", "data"),
    "aiWhyCalculation": ("calculation", "data"),
    "aiWhyPutBack": ("putBack", "model"),
    "aiWhyMode": ("mode", "limit"),
    "aiWhyEndless": ("endless", "limit"),
    "aiWhySearch": ("search", "limit"),
    "aiWhyKept": ("kept", "limit"),
    "aiWhyNoTable": ("noTable", "model"),
    "aiWhyId": ("ownNames", "model"),
    "aiWhyNoInput": ("noInput", "model"),
    "aiWhyOnly": ("oneStep", "limit"),
    "aiWhyName": ("oneStep", "limit"),
    "aiWhySourceOwn": ("sourceOwn", "limit"),
    "aiWhyHidden": ("hidden", "limit"),
    "aiWhyHiddenLeft": ("hiddenLeft", "limit"),
    "aiWhyTaken": ("taken", "request"),
    "aiWhyAddRemove": ("oneStep", "limit"),
    "aiWhyOther": ("oneStep", "limit"),
    "aiWhyInput": ("oneStep", "limit"),
    "aiWhyKindStep": ("oneStep", "limit"),
    "aiWhyUnused": ("unused", "model"),
    "aiWhyTableGone": ("tableGone", "limit"),
    "aiWhyRuleGone": ("ruleGone", "limit"),
    "aiWhyUnchanged": ("unchanged", "request"),
    "aiWhyJoinBy": ("joinKeys", "model"),
    "aiWhyNothing": ("nothing", "request"),
    "aiWhyIdColumn": ("calculation", "data"),
    "aiWhyOwnName": ("ownNames", "model"),
    "aiWhySame": ("same", "model"),
}

# The key of an end of the whole request -> (sentence, whose).
ENDS = {
    "aiJobRefused": ("refused", "model"),
    "aiJobWholeJob": ("oneStep", "limit"),
    "aiJobMissingData": ("needs", "data"),
    "aiJobColumnGone": ("gone", "data"),
    "aiJobNothingFails": ("nothingFails", "request"),
    "aiJobLate": ("late", "data"),
    "aiJobChanged": ("changed", "app"),
    "aiJobOutdated": ("outdated", "app"),
    "aiJobGone": ("forgotten", "app"),
    "aiJobNoDraft": ("forgotten", "app"),
    "aiJobNoQuestion": ("forgotten", "app"),
    "aiJobUnchanged": ("unchanged", "data"),
    "aiJobAlready": ("already", "request"),
    "aiJobOnlyTable": ("onlyTable", "model"),
    "aiJobBadValue": ("badValue", "request"),
    "aiJobCannotKeep": ("cannotKeep", "model"),
    "aiJobChooseFilter": ("chooseFilter", "request"),
    "aiJobChoiceFails": ("choiceFails", "data"),
    "aiJobCancelled": ("cancelled", "app"),
    "aiJobError": ("internal", "app"),
    "aiJobBusy": ("busyHere", "server"),
    "aiJobNoModel": ("noModel", "request"),
    "aiJobBadRequest": ("internal", "app"),
    "aiJobRequestLong": ("requestLong", "request"),
    "aiJobNoRequest": ("noRequest", "request"),
    "aiJobNoStep": ("noStep", "request"),
    "aiJobBadSource": ("badSource", "data"),
    "aiJobOutside": ("outside", "limit"),
    "aiJobNotData": ("notData", "data"),
    "aiJobNoTable": ("noSavedTable", "data"),
    "aiJobHiddenLeft": ("hiddenTyped", "request"),
    "aiJobNoConnection": ("noConnection", "data"),
    "aiJobTooManySources": ("tooMany", "request"),
    "aiJobNoSource": ("noSource", "request"),
    "aiJobMemory": ("memory", "data"),
    "aiJobUnreadable": ("unreadable", "data"),
    "aiJobTooBig": ("tooBig", "limit"),
    "aiJobText": ("address", "setup"),
    "aiJobSlow": ("slow", "server"),
    "aiJobCutLine": ("cutLine", "server"),
    "aiJobCutLong": ("cutLong", "model"),
    "aiJobCutThought": ("cutThought", "model"),
    "aiJobFiltered": ("filtered", "model"),
    "aiJobServerError": ("serverError", "server"),
    "aiJobStatus": ("status", "server"),
    "connAINothing": ("away", "server"),
    "connAITLS": ("tls", "setup"),
    "connAIKey": ("key", "setup"),
    "connAIKeyText": ("key", "setup"),
    "connAIModel": ("noSuchModel", "setup"),
    "connAIBusy": ("busy", "server"),
    "connAIRedirect": ("redirect", "setup"),
    "connAIForm": ("form", "setup"),
    "connAIEmpty": ("empty", "model"),
}

# The sentences of the engine by their kinds: (sentence, whose). The patterns
# are those of ai_reasons, in the same order, and two of the reading of a job.
ENGINE = (
    (r"Expected exactly one of", "twoThings", "model"),
    (r"^(?:transform|serve|collect)\.", "shape", "model"),
    (r"Source columns differ", "differ", "data"),
    (r"(?i)cannot (?:cast|convert|parse)|error parsing|unable to (?:cast|parse|convert)|cast error",
     "cast", "data"),
    (r"(?i)divide by zero|division by zero", "zero", "data"),
    (r"(?i)overflow|out of range|too large", "range", "data"),
    (r"(?i)no field named|unknown column|has no column|unknown key", "noColumn", "data"),
    (r"(?i)invalid function|no function|unknown function", "noFunction", "model"),
    (r"(?i)must appear in the group by|aggregate function calls|neither grouped",
     "grouping", "model"),
    (r"(?i)incompatible join key types", "joinTypes", "data"),
    (r"(?i)coerc|cannot infer common|no function matches|does not support|mismatch|incompatible",
     "types", "model"),
    (r"Duplicate key", "duplicateKey", "data"),
    (r"Null key", "nullKey", "data"),
    (r"Duplicate column|duplicate unqualified field|Projections require unique",
     "twoColumns", "model"),
    (r"Required column", "required", "data"),
    (r"Expected at least \d", "fewRows", "data"),
    (r"(?i)sql(?: parser)? error|parsererror|parser error", "sql", "model"),
    (r"(?i)table already exists", "tableThere", "data"),
)
GENERAL = ("engine", "model")

COLUMN = re.compile(
    r"(?:No field named|Unknown column(?: in \w+)?:?|has no column|Unknown keys?:?) "
    r"[\w\"`]*?\.?[\"`']?([^\s\"`'.,:;\[\]]+)"
)
FUNCTION = re.compile(r"(?:Invalid function|function) '(\w+)'")
NUMBER = re.compile(r"(?i)u?int|float|double|decimal|numeric")


# What a person calls a column, and how columns are called.
MEANT = {
    "금액": ("amount", "price", "total"), "매출": ("amount", "sales", "revenue"), "가격": ("price", "amount"),
    "수량": ("qty", "quantity", "count"), "날짜": ("date",), "주문일": ("order_date",), "도시": ("city",),
    "지역": ("region", "city"), "이름": ("name",), "고객": ("customer",), "상품": ("product", "sku", "item"),
    "상태": ("status",), "번호": ("_id", "no"),
}


def meant(request, columns):
    """The column which the words of a request most likely name."""
    for column in columns:
        if column.lower() in request.lower():
            return column
    for word, forms in MEANT.items():
        if word in request:
            for form in forms:
                if found := next((c for c in columns if form in c.lower()), None):
                    return found
    return None


def asks_all(request, condition):
    """Whether the request asks for every value of the column a filter cuts:
    taking that filter away is then the change which was asked for."""
    bare = re.sub(r"'[^']*'", " ", condition)
    columns = [
        w for w in re.findall(r"[^\W\d]\w*", bare)
        if w.lower() not in ("and", "or", "not", "in", "is", "null", "like", "between")
    ]
    if len(set(columns)) != 1:
        return False
    column = columns[0]
    words = [re.escape(column)] + [w for w, forms in MEANT.items() if any(f in column.lower() for f in forms)]
    name = f"(?:{'|'.join(words)})"
    return bool(re.search(
        rf"(?i)(?:모든|모두|전부|\ball(?: of)?(?: the)?|\bevery) ?{name}"
        rf"|{name}(?:[을를은는이가도의]| 값)? ?(?:모두|전부|다 )",
        request,
    ))


def already_keeps(names, request):
    """(step, value) of a filter which does what a request of "only these" asks."""
    if re.search(r"(?i)빼|제외|없이|말고|아닌|except|without|not |remove", request):
        return None
    for key, step in names.now.items():
        condition = step.get("condition") if step.get("type") == "filter" else None
        for value in re.findall(r"'([^'%]+)'", str(condition or "")):
            if value.lower() in request.lower():
                return key, value
    return None


def quoted(text):
    return f"‘{text}’"


class Names:
    """The names of this job as the person sees them."""

    def __init__(self, setup, lang):
        self.setup, self.lang = setup, lang
        self.now = setup.now if setup else {}
        self.sources = [*setup.sources, *setup.offered] if setup else []

    def t(self, key, **words):
        return strings(self.lang)[key].format(**words)

    def step(self, key):
        """The name of a step the person has, or None."""
        found = self.now.get(key)
        if found is None:
            return None
        # A save step is shown by its table, never by its id.
        return found.get("name") or found.get("title") or found.get("table") or key

    def place(self, key):
        if not key:
            return ""
        name = self.step(key)
        return self.t("aiYAt", step=quoted(name)) if name else self.t("aiYAtNew")

    def columns(self, source):
        return [name for name, _ in source.columns or ()]

    def above(self, key):
        """The chosen sources which the step ``key`` reads, else all of the job."""
        seen, todo, found = set(), [key], []
        keys = {s.key: s for s in self.sources if s.origin != "auto"}
        while todo:
            at = todo.pop()
            if at in seen:
                continue
            seen.add(at)
            if at in keys:
                found.append(keys[at])
            todo.extend(self.now.get(at, {}).get("inputs", ()))
        return found or list(keys.values())

    def holder(self, column, besides):
        """A source which has ``column`` and is not among ``besides``."""
        return next(
            (s for s in self.sources if s not in besides and column in self.columns(s)),
            None,
        )


def near(name, columns):
    """The one column whose name is close to ``name``."""
    low = {c.lower(): c for c in columns}
    if name.lower() in low:
        return low[name.lower()]
    holds = [c for c in columns if len(name) > 2 and (name.lower() in c.lower() or c.lower() in name.lower())]
    if len(holds) == 1:
        return holds[0]
    # A word of a longer name counts too: amout for total_amount.
    parts = {}
    for column in columns:
        for part in (column.lower(), *column.lower().split("_")):
            parts.setdefault(part, set()).add(column)
    found = difflib.get_close_matches(name.lower(), list(parts), n=1, cutoff=0.75)
    return next(iter(parts[found[0]])) if found and len(parts[found[0]]) == 1 else None


def classify(reason, names, answer=""):
    """(sentence, whose, facts) of one refusal. A fact is a name of the job or
    a word of the answer, never a word of a row."""
    block = getattr(reason, "block", None)
    if block is not None:
        reason = reason.inner
    key = getattr(reason, "key", None)
    known = {c for s in names.sources for c in names.columns(s)}
    if key in REFUSALS:
        code, whose = REFUSALS[key]
        words = dict(reason.words)
        facts = {k: str(v) for k, v in words.items() if k in ("name", "what", "mode", "word", "table", "steps")}
        step = words.get("step") or (words.get("name") if key in ("aiWhyHidden", "aiWhyHiddenLeft", "aiWhyCollect") else None)
        if step:
            facts["step"] = str(step)
        return code, whose, facts
    message = str(reason)
    at = re.match(r"(\w+): ", message)
    step = at[1] if at else None
    if found := re.search(r"(?:transform|serve)\.([\w.]+?):", message):
        step = found[1]
    code, whose = next(
        ((c, w) for pattern, c, w in ENGINE if re.search(pattern, message[len(at[0]):] if at else message)),
        GENERAL,
    )
    facts = dict(step=step) if step else {}
    # A name is said only where it stands in what the AI wrote or in the data.
    written = lambda word: word in known or re.search(rf"(?<!\w){re.escape(word)}(?!\w)", answer)
    if code == "noColumn" and (found := COLUMN.search(message)) and written(found[1]):
        facts["column"] = found[1]
    if code == "noFunction" and (found := FUNCTION.search(message)) and written(found[1]):
        facts["function"] = found[1]
    if code == "cast" and (found := re.search(r"(?i)cast field '(\w+)'", message)) and written(found[1]):
        facts["column"] = found[1]
    return code, whose, facts


def sentence(code, facts, names):
    """One refusal, with the names of this job."""
    step = facts.get("step")
    words = dict(place=names.place(step))
    column = facts.get("column")
    if code == "noColumn":
        if not column:
            return names.t("aiY_noColumnSome", **words)
        sources = names.above(step)
        where = ", ".join(s.shown() for s in sources[:2]) or names.t("aiYTheData")
        return names.t("aiY_noColumn", column=column, source=where, **words)
    if code == "noFunction":
        return names.t(
            "aiY_noFunction" if facts.get("function") else "aiY_noFunctionSome",
            function=facts.get("function", ""), **words,
        )
    if code == "cast":
        return names.t("aiY_cast" if column else "aiY_castSome", column=column or "", **words)
    if code == "needs":
        return names.t("aiY_needs", what=facts.get("what") or facts.get("name", ""))
    for key in ("name", "what", "mode", "word", "table"):
        words[key] = facts.get(key, "")
    if words["name"] in names.now:
        words["name"] = names.step(words["name"])
    text = names.t("aiY_" + code, **words)
    return text[:1].upper() + text[1:]


def marks(answer, facts):
    """The lines of an answer where the fault stands, counted from 0."""
    for word in (facts.get("column"), facts.get("function"), facts.get("name"), facts.get("step")):
        if not word:
            continue
        found = [
            i for i, line in enumerate(answer.splitlines())
            if re.search(rf"(?<!\w){re.escape(str(word))}(?!\w)", line)
        ]
        if found:
            return found[:12]
    return []


# A time as it is makes a group of every row.
STAMP = re.compile(r"(?i)(_at|_time|timestamp|datetime|시각|일시)$")


def columns_of(names, step=None):
    """(measures, groups) of each source of this job: what a sentence can be
    made of. A file which is offered and not used is no part of it."""
    if step:
        sources = names.above(step)
    else:
        own = names.setup.sources if names.setup else []
        sources = [s for s in own if s.origin != "auto"]
    found = []
    for source in sources:
        measures, groups = [], []
        for name, kind in source.columns or ():
            if name in source.private or re.search(r"(?i)(^|_)id$|번호|^no$", name):
                continue
            if NUMBER.search(str(kind)):
                measures.append(name)
            elif not (STAMP.search(name) or re.match(r"(?i)time", str(kind))):
                groups.append(name)
        found.append((measures, groups))
    return found


def examples(names, step=None, about="", asked=""):
    """Sentences which can be asked, made from the columns of this job: not
    what a step does already, nor what was asked before. A total takes its
    group and its number from one source."""
    pairs = columns_of(names, step)
    measures = list(dict.fromkeys(m for found, _ in pairs for m in found))
    done = {str(s.get("keys") or s.get("group_by") or "") for s in names.now.values()}
    fresh = lambda g: any(g in d for d in done)
    groups = sorted(dict.fromkeys(g for _, found in pairs for g in found), key=fresh)
    found = []
    if step:
        if measures:
            found.append(names.t("aiAskFilterOver", column=measures[0]))
        if groups:
            found.append(names.t("aiAskGroupCount", column=groups[0]))
        if measures:
            found.append(names.t("aiAskSortBy", column=measures[0]))
    else:
        sums = sorted(
            ((g, m[0]) for m, gs in pairs if m for g in gs), key=lambda p: fresh(p[0])
        )
        for group, measure in sums[:3]:
            found.append(names.t("aiAskSumBy", group=group, measure=measure))
        if groups:
            found.append(names.t("aiAskGroupCount", column=groups[-1]))
        if measures:
            found.append(names.t("aiAskFilterOver", column=measures[0]))
            found.append(names.t("aiAskSortBy", column=measures[0]))
    found = [f for f in found if f not in asked]
    if about:
        found = [f"{about.rstrip(' .')} — {f}" for f in found]
    return list(dict.fromkeys(found))[:3]


def vaguely(request, names):
    """A request which names no column and no number, in a few words."""
    first = request.split(" — ")[0]
    if " — " in request or len(first.split()) > 2 or re.search(r"\d", first):
        return False
    columns = [c for s in names.sources for c in names.columns(s)]
    return meant(first, columns) is None


# A request to delete what a table holds. No draft does that: its filters choose
# the rows which a run saves.
DELETES = re.compile(
    r"(?i)(?:테이블|저장(?:된|한|돼 ?있는|되어 ?있는) ?(?:것|거|행|데이터|자료))"
    r"(?:(?!저장해|저장 ?해)[^.\n]){0,30}?(?:지워|지우|삭제|비워|비우|없애|날려)"
    r"|\b(?:delete|remove|erase|clear|empty|truncate|wipe|drop)\b(?:(?!\bcolumns?\b)[^.\n]){0,40}?"
    r"\b(?:(?:stored|saved) (?:rows?|data)|(?:from|in|of) (?:the )?(?:[\w.]+ )?table\b"
    r"|(?:the|this|that) (?:[\w.]+ )?table\b)"
)
# Ends which say only that no draft came of such a request.
NO_DRAFT = ("noTable", "format", "shape", "refused", "empty", "same", "nothing", "unchanged", "needs", "oneStep")


def button(kind, label, **more):
    return dict(kind=kind, label=label, **more)


def ask(names, label, text, scope="job", send=True):
    return button("ask", label, text=text[:2000], scope=scope, send=send)


# Ends at which what was wanted is not known: it is asked as a choice.
CHOICES = ("nothing", "needs", "noRequest", "vague")


def next_steps(code, whose, facts, names):
    """The buttons, the one which most likely gets it done first; and a guide
    where the person has to do it."""
    setup = names.setup
    request = setup.request if setup else ""
    mode = setup.mode if setup else None
    step = facts.get("step") or (setup.step if mode == "change_step" else None)
    if step not in names.now:
        step = setup.step if mode == "change_step" else None
    found, guide = [], []
    saved = next((k for k, s in names.now.items() if s.get("type") == "load"), None)
    again = button("again", names.t("aiAgain"))
    model = button("model", names.t("aiYOtherModel"))
    opened = button("open", names.t("aiYOpen", step=quoted(names.step(step))), step=step) if step else None

    if code == "noColumn" and (column := facts.get("column")):
        sources = names.above(facts.get("step"))
        columns = [c for s in sources for c in names.columns(s)]
        if close := near(column, columns):
            if column in request:
                text = request.replace(column, close)
            else:
                text = names.t("aiAskWith", request=request, column=close)
            found.append(ask(names, names.t("aiYUse", column=close), text, "step" if step else "job"))
        if other := names.holder(column, sources):
            found.append(button(
                "source", names.t("aiYAlsoUse", name=other.shown()),
                source=other.label(),
            ))
    if code == "needs" and setup:
        wanted = [w.strip() for w in re.split(r"[,、]", facts.get("what") or facts.get("name", "")) if w.strip()]
        for source in setup.offered:
            if any(near(w, names.columns(source)) or w in source.shown() for w in wanted):
                found.append(button(
                    "source", names.t("aiYAlsoUse", name=source.shown()), source=source.label(),
                ))
        columns = [c for s in names.above(step) for c in names.columns(s)]
        for w in wanted[:1]:
            if close := near(w, columns):
                found.append(ask(names, names.t("aiYUse", column=close), names.t("aiAskWith", request=request, column=close)))
    if code == "cannotDelete":
        if saved:
            found.append(button("open", names.t("aiYOpen", step=quoted(names.step(saved))), step=saved))
        else:
            found.append(button("focus", names.t("aiYEditRequest")))
        guide = [names.t("aiYGuide_delete"), names.t("aiYGuide_restore")]
    hand = code in ("code", "collect", "sourceOwn", "search", "mode")
    if hand:
        if code == "code":
            found.append(button("add", names.t("aiYAddPython"), step="py"))
        if opened:
            found.append(opened)
        elif saved:
            found.append(button("open", names.t("aiYOpen", step=quoted(names.step(saved))), step=saved))
        guide = [names.t("aiYGuide1", step=quoted(names.step(step))) if step else names.t("aiYGuide1Any"),
                 names.t("aiYGuide_" + code), names.t("aiYGuide3")]
        # What the AI can do instead, sent only when the person has read it.
        if code == "collect" and setup and mode != "create":
            found.append(ask(names, names.t("aiYAfterCollect"), names.t("aiAskAfter", request=request), "job", False))
    if code == "cast" and setup:
        columns = [c for s in names.above(facts.get("step")) for c in names.columns(s)]
        wanted = meant(request, columns)
        if wanted and wanted != facts.get("column"):
            found.append(ask(
                names, names.t("aiYCast", column=wanted), names.t("aiAskCast", column=wanted), "job",
            ))
    if code == "oneStep" and request:
        found.append(ask(names, names.t("aiAskWhole"), request))
    # What the request did not say is asked as a choice made from the columns.
    if code == "onlyTable" and request:
        found.append(ask(names, names.t("aiYNotNewTable"), names.t("aiAskSameTable", request=request)))
    if code in CHOICES and setup and not found:
        # Choices of equal weight: none is what was surely meant.
        first = request.split(" — ")[0]
        for text in examples(names, None, "", request):
            scope = "step" if mode == "change_step" else "job"
            found.append(dict(ask(names, text, f"{first} — {text}", scope), kind="choice"))
    if code in ("needs", "notListed") and setup and not any(b["kind"] == "source" for b in found):
        found.append(button("data", names.t("aiYAddData")))
    if code in ("noModel", "away", "tls", "key", "noSuchModel", "redirect", "form", "address"):
        found.append(button("connect", names.t("aiConnect")))
    if code == "noStep" and request:
        found.append(ask(names, names.t("aiAskWhole"), request))
    if code in ("requestLong",):
        found.append(button("focus", names.t("aiYShorten")))
    if code in ("hiddenTyped", "chooseFilter"):
        found.append(button("focus", names.t("aiYEditRequest")))
    if code in ("noSource", "noSavedTable", "noConnection", "notData", "badSource", "outside", "unreadable", "tooMany", "tooBig", "memory"):
        found.append(button("data", names.t("aiYPickData")))
    if code in ("nothingFails", "late") and request:
        found.append(ask(names, names.t("aiYAsChange"), request))
    # Again only where another try may end otherwise.
    if whose in ("model", "server") and code != "vague" \
            or code in ("changed", "outdated", "forgotten", "cancelled", "internal", "choiceFails"):
        found.append(again)
    if (whose == "model" and code not in CHOICES and code != "vague") or code in ("noSuchModel", "busy", "slow", "status", "serverError", "refused"):
        found.append(model)
    if code in ("already", "keeps", "number") and opened:
        found.append(opened)
    elif code in ("already", "keeps", "number") and saved:
        found.append(button("open", names.t("aiYOpen", step=quoted(names.step(saved))), step=saved))
    if not hand and whose == "data" and code not in (*CHOICES, "unchanged"):
        if opened:
            found.append(opened)
        elif saved:
            found.append(button("open", names.t("aiYOpen", step=quoted(names.step(saved))), step=saved))
    # A draft which changes nothing has Apply and Discard beside it already.
    if not found and code != "unchanged":
        found.append(button("focus", names.t("aiYRewrite")))
    kinds = []
    for item in found:
        if item not in kinds:
            kinds.append(item)
    return kinds[:5], guide


def explain(lang, key, words=None, *, setup=None, tries=()):
    """The four answers for an end with the key ``key``. ``tries``: each
    {answer, reasons, trouble: (key, words) or None}."""
    words = dict(words or {})
    names = Names(setup, lang)
    code, whose = ENDS[key]
    facts, said = {}, []
    for number, item in enumerate(tries, 1):
        answer = item.get("answer") or ""
        if item.get("trouble"):
            kind, more = ENDS[item["trouble"][0]][0], item["trouble"][1]
            text, line = trouble_sentence(kind, more, names), {}
        else:
            found = [classify(r, names, answer) for r in item.get("reasons") or ()]
            if not found:
                continue
            kind, side, line = found[0]
            text = sentence(kind, line, names)
            facts_of = (kind, side, line)
            said.append(facts_of)
        entry = dict(n=number, reason=text)
        if answer:
            entry.update(answer=answer[:8000], mark=marks(answer[:8000], line))
        said_tries = facts.setdefault("tries", [])
        said_tries.append(entry)
    listed = facts.pop("tries", [])
    main = None
    # After tries which were refused, the last refusal says what happened.
    if code in ("refused", "needs", "oneStep") and said:
        main = said[-1]
    if main:
        code, whose, facts = main
        what = sentence(code, facts, names)
    else:
        what = trouble_sentence(code, words, names)
        if code == "gone":
            facts = dict(column=words.get("column", ""))
    # A short request of which nothing usable came: what is wanted is asked.
    request = setup.request if setup else ""
    vague = setup and vaguely(request, names) and code in ("format", "shape", "refused", "empty", "same", "nothing", "unchanged")
    if code == "nothing" and setup and (kept := already_keeps(names, request)):
        code, whose = "keeps", "request"
        what = names.t("aiY_keeps", value=kept[1], step=quoted(names.step(kept[0])))
        facts = dict(step=kept[0])
    # A search check is a person's to write, however the model failed at it.
    if code in ("shape", "format") and re.search(r"(?i)검색 ?검사|search check", request):
        code, whose = "search", "limit"
    if code == "cast" and setup:
        sources = names.above(facts.get("step"))
        types = {n: str(t) for s in sources for n, t in s.columns or ()}
        wanted = meant(request, list(types))
        if wanted and wanted != facts.get("column") and NUMBER.search(types[wanted]):
            code, whose = "number", "request"
            what = names.t("aiY_number", column=wanted)
            facts = dict(step=facts.get("step"))
    if setup and code in NO_DRAFT and DELETES.search(request) and not re.search(r"(?i)열|컬럼|column", request):
        code, whose, vague = "cannotDelete", "limit", False
        what = names.t("aiY_cannotDelete")
        facts = {}
    buttons, guide = next_steps("vague" if vague else code, whose, facts, names)
    if vague:
        buttons = [b for b in buttons if b["kind"] == "choice"] or buttons
    return dict(
        code=code,
        what=what if what.endswith((".", "요", "?", "!", ")")) else what + ".",
        whose=whose,
        whose_text=names.t("aiYUnchangedWhose" if code == "unchanged" else "aiYWhose_" + whose),
        tries=listed,
        actions=buttons,
        guide=guide or ([names.t("aiYChoose")] if any(b["kind"] == "choice" for b in buttons) else []),
    )


def trouble_sentence(code, words, names):
    words = {k: f"{v:,}" if type(v) is int else v for k, v in words.items()}
    for key in ("error", "text"):  # A sentence of an engine or a server.
        words.pop(key, None)
    for key in ("limit", "seconds", "status", "host", "model", "file", "table", "name", "source", "column"):
        words.setdefault(key, "")
    words["place"] = ""
    if code == "needs" and not words.get("what"):
        code = "needsSome"
    return names.t("aiY_" + code, **words)

