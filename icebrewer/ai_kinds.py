"""Which kind of sentence a person wrote. The model says it, in the same request
which asks for a change: a change is answered as ever, and anything else with
one line. No word of the sentence is looked for here."""

import re
from datetime import timezone

from . import ai_draft, pipeline, schedule_times
from .i18n import strings

# Said before the form of a change. It has to stay short: the models are small.
SORT = """# First decide what the request asks
- It asks to change the job (also when said as a question, such as "can you group by city?"):
  answer with the YAML, as described under "A change".
- Otherwise answer with one line which starts with one of these words, and no YAML:
  SCHEDULE: <timing>   run the job at certain times. timing is one of: daily 09:00 | weekdays 09:00 | every 2h | every 30m | cron 0 9 * * 1
  DELETE: <table>      delete or empty rows which a table already holds, or put it back to an earlier load
                       (not: leave rows out of the result)
  CODE                 write or change Python code
  CONNECT              make or change a connection, an address or a password
  WHAT: <step id>      explain what the job or one step does now (leave the id out for the whole job)
  WHY                  why a run failed or stopped
                       After WHAT or WHY write nothing else: no explanation, it is worked out here.
  DATA                 see numbers or a list from the data, without changing the job. After this line
                       write one ```yaml block with only the new steps which work it out, and
                       serve: {answer.result: {from: <last step id>, mode: overwrite}}

# A change"""

WORD = re.compile(
    r"^[\s*>`#-]*(SCHEDULE|DELETE|CODE|CONNECT|WHAT|WHY|DATA)\b[\s*`]*[:：]?[ \t]*(.*)$", re.M
)
ANSWER_TABLE = "answer.result"


# A reply which is a keyword and a job at once says neither.
BOTH = "BOTH"
ONE = (
    "Your reply holds a line with a keyword and also YAML. Answer again with"
    " exactly one of them: either that one line, or the YAML of the change."
)
# A line which is nothing but a keyword, or a keyword and what belongs to it.
ALONE = re.compile(
    r"^[\s*>`#-]*(SCHEDULE|DELETE|CODE|CONNECT|WHAT|WHY|DATA)[\s*`.]*(?:[:：][ \t]*(.*))?$"
)
FENCED = re.compile(r"```.*?(?:```|\Z)", re.S)
JOB_LINE = re.compile(r"^(?:collect|transform|serve)\s*:", re.M)


def read(text):
    """(word, the rest of its line, what follows) of a reply which is no
    change, else None. (BOTH, word, rest) where it is one and also a job.

    A keyword at the start says what the reply is. After other words it does
    only as the last line, alone."""
    fence = text.find("```")
    head = text if fence < 0 else text[:fence]
    found = WORD.search(head)
    if found and not head[: found.start()].strip():
        word, rest = found[1], found[2].strip().strip("*`").strip()
        if word != "DATA" and (fence >= 0 or JOB_LINE.search(text[found.end():])):
            return BOTH, word, rest
        return word, rest, text[found.end():]
    outside = [line for line in FENCED.sub("\n", text).splitlines() if line.strip()]
    clear = [m for line in outside if (m := ALONE.match(line))]
    if fence >= 0:
        # DATA brings its block; a sentence before it is no reply in this form.
        clear = [m for m in clear if m[1] != "DATA"]
        return (BOTH, clear[0][1], (clear[0][2] or "").strip("*` ")) if clear else None
    if outside and (last := ALONE.match(outside[-1])):
        if JOB_LINE.search(text):
            return BOTH, last[1], (last[2] or "").strip("*` ")
        return last[1], (last[2] or "").strip("*` "), ""
    return None


def timing(value):
    """The timing as the schedule writes it, or None: only one which the
    scheduler takes."""
    value = " ".join(value.lower().strip(" .\"'").split())
    value = re.sub(r"^every ?day (?:at )?", "daily ", value)
    if found := re.fullmatch(r"(daily|weekdays) (?:at )?(\d{1,2}):(\d\d)", value):
        hour, minute = int(found[2]), int(found[3])
        return f"{found[1]} {hour:02}:{minute:02}" if hour < 24 and minute < 60 else None
    if re.fullmatch(r"hourly|every hour", value):
        return "every 1h"
    try:
        if found := re.fullmatch(r"every (\d+) ?(h|m)[a-z]*", value):
            schedule_times.every(f"{int(found[1])}{found[2]}")
            return f"every {int(found[1])}{found[2]}"
        if re.fullmatch(r"cron( [\d*/,-]+){5}", value):
            schedule_times.cron(value[5:], timezone.utc)
            return value
    except ValueError:
        return None
    return None


def said_timing(value, lang):
    words = strings(lang)
    kind, _, rest = value.partition(" ")
    if kind == "daily":
        return words["aiTimeDaily"].format(time=rest)
    if kind == "weekdays":
        return words["aiTimeWeekdays"].format(time=rest)
    if kind == "every":
        key = "aiTimeHours" if rest.endswith("h") else "aiTimeMinutes"
        return words[key].format(count=rest[:-1])
    return value


def said_step(rest, graph):
    """The step whose id or name stands first after WHAT, else None. Nothing
    else of what a model writes there is read."""
    named = sorted(
        ((str(n), k) for k, v in graph.items() for n in (k, v.get("name")) if n),
        key=lambda pair: -len(pair[0]),
    )
    for name, key in named:
        if re.match(rf"""[\s`*"']*{re.escape(name)}(?![A-Za-z0-9_])""", rest, re.I):
            return key
    return None


def only_new(text, graph):
    """Whether a reply holds nothing of the job: only new steps into one other
    table. That is an answer about the data with its keyword left out."""
    tables = {s["table"] for s in graph.values() if s["type"] == "load"}
    try:
        reply = ai_draft.document(ai_draft.blocks(text)[0])
        added, serve = reply.get("transform"), reply.get("serve")
        return bool(
            tables and isinstance(added, dict) and isinstance(serve, dict) and len(serve) == 1
            and added and not set(serve) & tables and not set(added) & set(graph)
        )
    except Exception:  # A reply which cannot be read is read as a change.
        return False


def answers(text):
    """Whether a reply writes the table of an answer, whatever stands before it
    or beside it: that is a question about the data, and nothing is changed."""
    try:
        serve = ai_draft.document(ai_draft.blocks(text)[0]).get("serve")
        return ANSWER_TABLE in serve
    except Exception:
        return False


def said_table(rest, tables):
    """The one table which is said by its whole name, with or without what
    stands before its last dot. None where that is not one of ``tables``."""
    def said(name):
        return re.search(
            rf"(?<![A-Za-z0-9_.]){re.escape(name)}(?![A-Za-z0-9_]|\.[A-Za-z0-9_])", rest, re.I
        )

    found = [t for t in tables if said(t)]
    found = found or [t for t in tables if said(t.rpartition(".")[2])]
    if len(found) == 1:
        return found[0]
    # Nothing is named where the job has one table: that one.
    named = rest.strip(" .:`*<>\"'")
    return tables[0] if len(tables) == 1 and not named else None


def elsewhere(word, rest, graph, lang):
    """What is not done by the AI: the place where it is done, filled in.
    ``graph``: the saved job, whose tables are the ones which can be opened."""
    words = strings(lang)
    if word == "SCHEDULE":
        value = timing(rest)
        if value:
            text = words["aiElseScheduleAt"].format(time=said_timing(value, lang))
            return dict(text=text, go="schedule", fill=dict(schedule=value))
        return dict(text=words["aiElseSchedule"], go="schedule", fill={})
    if word == "DELETE":
        tables = list(dict.fromkeys(s["table"] for s in graph.values() if s["type"] == "load"))
        if table := said_table(rest, tables):
            return dict(text=words["aiElseDelete"], go="table", fill=dict(table=table))
        text = words["aiElseDelete"]
        if len(tables) > 1:
            text = words["aiElseDeleteWhich"].format(tables=", ".join(tables))
        return dict(text=text, go="table", fill={})
    if word == "CODE":
        return dict(text=words["aiElseCode"], go="code", fill={})
    return dict(text=words["aiElseConnect"], go="connections", fill={})


def question_block(after, graph):
    """The job which works out a question about data: the steps of the reply,
    with those of the job which they read, saved nowhere but in the answer."""
    blocks = ai_draft.blocks(after)
    reply = ai_draft.document(blocks[0])
    added = reply.get("transform") or {}
    serve = reply.get("serve") or {}
    if isinstance(serve, dict) and ANSWER_TABLE in serve:
        serve = {ANSWER_TABLE: serve[ANSWER_TABLE]}  # The job's own come with it.
    if not isinstance(added, dict) or not isinstance(serve, dict) or len(serve) != 1:
        raise ai_draft.Rejected.why("aiWhyNoTable")
    ((_, entry),) = serve.items()
    start = entry.get("from") if isinstance(entry, dict) else None
    have = {}
    if graph:
        have = pipeline.parse(pipeline.dump(pipeline.encode(
            {k: ai_draft.bare(s) for k, s in graph.items()}, {}
        ))).get("transform") or {}
    # Only what the answer is worked out of.
    transform, todo = {}, [start]
    while todo:
        name = todo.pop()
        if not isinstance(name, str) or name in transform:
            continue
        step = added.get(name, have.get(name))
        if step is None:
            continue
        transform[name] = step
        if not isinstance(step, dict):
            continue
        above = step.get("from", step.get("join", step.get("union")))
        todo += above if isinstance(above, list) else [above]
    doc = dict(name="answer", serve={ANSWER_TABLE: dict(entry, mode="overwrite")})
    if transform:
        doc["transform"] = transform
    for key in ("check",):
        doc["serve"][ANSWER_TABLE].pop(key, None)
    return pipeline.dump(doc)
