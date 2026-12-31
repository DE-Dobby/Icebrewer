"""The editor's "make and change a job with AI": the calls of a page, the one
request to the AI at a time, and what is kept of a draft until it is used.

A request to the AI is only ever made after a click: ``start``. Everything a
page asks later is answered here by code. Drafts are kept in memory and nothing
is written to the job file, a table or the history.
"""

import contextlib
import contextvars
import fcntl
import hashlib
import json
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc

from . import (
    access,
    ai_about,
    ai_calc,
    ai_choices,
    ai_client,
    ai_draft,
    ai_edit,
    ai_gone,
    ai_guess,
    ai_kinds,
    ai_late,
    ai_mend,
    ai_privacy,
    ai_prompt,
    ai_history,
    ai_merge,
    ai_reasons,
    ai_receipt,
    ai_removed,
    ai_repair,
    ai_sources,
    ai_sums,
    ai_tables,
    ai_why,
    answers,
    combine,
    connections,
    database,
    engine,
    flow,
    integrity,
    jobs,
    memory,
    pipeline,
    preview,
    privacy,
    run_date,
    source_schema,
    turns,
)
from .ai_privacy import Hidden
from .i18n import strings, translate_error

ROUTES = tuple(
    f"/ai_job_{name}"
    for name in ("sources", "preview", "start", "poll", "cancel", "pick", "choose",
                 "apply", "drop", "mend", "unproven", "history", "examples", "open")
) + ("/api/ai/talk", "/api/ai/about")
MODES = ("create", "suggest", "change_step", "change_job", "repair")
# Questions whose options change which steps there are, or what they read:
# each option is tried before it is offered.
TRIED = ("filter:", "dedupe:", "repeat:", "duplicates:", "source:", "which:", "year:",
         "column:", "keep:",
         "held:", "columns:", "left:")
CHANGES = ("change_step", "change_job")
FORMAT_UNIT = {"%Y-%m": "month", "%Y": "year", "%Y-%m-%d": "day"}
UNIT_WORDS = dict(day="aiByDay", week="aiByWeek", month="aiByMonth",
                  quarter="aiByQuarter", year="aiByYear")
# Where the person can be asked about the columns of a table which exists.
ASKS_COLUMNS = ("create", "change_step", "change_job")
REQUEST = 2000  # Characters of the request of a person.
SHOWN_ROWS = 50  # Of the table which answers a question.
# The first request, and one more where the error gives something to correct.
ATTEMPTS = 2
ABANDONED = 90  # Seconds without a poll.
KEPT, KEPT_SECONDS = 8, 30 * 60
KEPT_BYTES = 256_000_000  # Of the rows which drafts hold, beside the newest.
FILES_LISTED = 40
FEW = 5  # Rows or groups which prove nothing by agreeing.
BUSY_WAITS = (5, 15)  # Seconds, where the AI says it has too many requests.
CUT = ("aiJobCutLong", "aiJobCutThought")
SHORTER = (
    "\n\nThe last reply was cut at its length limit. Reply with the ```yaml block only,"
    " as short as it can be, and no explanation."
)
# A request for one step which these refuse is prepared for the whole job.
WHOLE = ("aiWhyOnly", "aiWhyName", "aiWhyAddRemove", "aiWhyOther", "aiWhyInput", "aiWhyKindStep")
# Words with which a person asks for a table beside the one there is.
ANOTHER = re.compile(r"(?i)추가|새로|테이블|저장|[가-힣]도 |\badd|\balso|\bnew|\btable|another")

_jobs = OrderedDict()
_lock = threading.Lock()


class State(Exception):
    """An end of a request which is no draft: its state, and a sentence."""

    def __init__(self, state, key, **words):
        super().__init__(key)
        self.state, self.key, self.words = state, key, words


def word(lang, key, **words):
    words = {k: f"{v:,}" if type(v) is int else v for k, v in words.items()}
    return strings(lang)[key].format(**words)


def rendered(value, lang):
    """A sentence held as (key, words), in the language of the page."""
    if isinstance(value, tuple):
        return word(lang, value[0], **value[1])
    return value


# One request at a time on this computer, whichever window or project asks.


def take_line():
    """The lock which says that a request to the AI is running, or None."""
    fd = os.open(turns.place() / "ai.lock", os.O_RDWR | os.O_CREAT, 0o666)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def leave_line(fd):
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)


# What a request is made of.


class Setup:
    """A body of a page, read: the job, the data and the text to send."""

    def __init__(self, root, body, lang, replay=None):
        self.root, self.lang = root, lang
        # An older answer of the talk which is worked out again, without a model.
        self.replay = replay
        # A sentence of the talk: the kind of work is not said by the page.
        self.talk = "text" in body
        self.as_ = None
        self.base_id = None
        self.base_number = None
        self.path, self.base, self.name = job_of(root, body)
        self.key = ai_choices.job_key(root, self.path)
        earlier = None
        if self.talk:
            body, earlier = self.of_talk(body)
        self.mode = body.get("mode")
        if self.mode not in MODES:
            raise ai_sources.Refused("aiJobBadRequest")
        request = body.get("request") or ""
        if not isinstance(request, str) or len(request) > REQUEST:
            raise ai_sources.Refused("aiJobRequestLong", limit=REQUEST)
        self.request = " ".join(request.split()) if "\n" not in request else request.strip()
        asked = self.mode in ("create", "change_step", "change_job")
        if asked and not self.request and replay is None:
            raise ai_sources.Refused("aiJobNoRequest")
        # Put back from the past requests, say: what it stood for is not kept.
        if found := ai_privacy.PLACEHOLDER.findall(self.request):
            raise ai_sources.Refused("aiJobHiddenLeft", names=", ".join(dict.fromkeys(found)))
        self.body = body
        # Why a run failed is read from what is recorded.
        self.ai = None
        if replay is None and self.as_ != "why":
            self.ai = the_ai(root, body.get("connection"))
        self.model = model_said(self.ai) if self.ai else dict(model="")
        self.owner = asking()  # Another may be the one who ends it.
        self.now, self.places = graph_of(body) if self.mode not in ("create", "suggest") else ({}, {})
        self.text = self.file_text = self.job_text()
        self.run_date = self.present_run_date = run_date_of(body)
        # ``present``: the job as the editor holds it. ``now``: what the model
        # goes on from, which is a chosen draft where there is one.
        self.present = self.now
        # Every sentence which led to the base, and this one; what the person
        # said to take away on the way.
        self.asked_before, self.accepted = [], set()
        self.still_open = set()
        # What the drafts gone on from chose, the steps of the last of them,
        # the job it was made from, and where both it and the person changed.
        self.carried, self.drawn_from, self.since = {}, {}, None
        # The editor's own steps: ``present`` differs from them only where a
        # draft of before is shown as it was made.
        self.editor = None
        if self.talk and body.get("steps") and self.mode in ("create", "suggest"):
            self.present = graph_of(body)[0]
        self.editor = self.present
        if replay is not None and replay.get("reply") and replay.get("made_from") is not None:
            # Shown as it was made: nothing of since is put into it.
            self.present = self.now = {
                k: {**v, **self.places.get(k, {})} for k, v in replay["made_from"].items()
            }
        if earlier:
            self.go_on(earlier)
        self.sort = (
            self.talk and self.as_ is None and replay is None and self.mode in CHANGES
        )
        self.date = body.get("date")
        self.step = body.get("step")
        if self.mode == "change_step" and self.step not in self.now:
            raise ai_sources.Refused("aiJobNoStep")
        if self.mode != "create" and self.mode != "suggest" and not self.now:
            raise ai_sources.Refused("aiJobNoStep")
        self.sources = self.offered = []
        self.before = None  # The calculation of the job as it is.
        self.present_before = None  # And of the editor's, where that differs.
        self.remembered, self.latest = {}, None
        self.hidden = Hidden()

    def of_talk(self, body):
        """The body of a sentence of the talk as the other calls have it, and
        the replay of the draft it goes on from."""
        body = dict(body)
        self.as_ = body.get("as")
        if self.as_ not in (None, "change", "why"):
            raise ai_sources.Refused("aiJobBadRequest")
        body["request"] = body.get("text") or ""
        if "steps" not in body and isinstance(body.get("yaml"), str):
            try:
                document = pipeline.parse(body["yaml"])
                body["steps"] = pipeline.compile_graph(document, editor=True)["steps"]
                body.setdefault("run_date", document.get("run_date"))
            except ValueError as exc:
                raise State("failed", "aiJobError", error=privacy.diagnostic(str(exc))[:300]) from None
        earlier = self.replay
        if earlier is None and body.get("from") and self.as_ != "why":
            turn = ai_history.find(self.root, self.key, str(body["from"]), access.person())
            earlier = turn and turn.get("replay")
            if not earlier or not earlier.get("steps"):
                raise State("gone", "aiJobGone")
            self.base_id, self.base_number = turn["id"], turn.get("number")
            earlier = dict(earlier, base_steps=earlier["steps"])
        if not body.get("mode"):
            if self.as_ == "why":
                body["mode"] = "repair"
            elif not (body.get("steps") or earlier and earlier.get("base_steps")):
                body["mode"] = "create"
            else:
                body["mode"] = "change_step" if body.get("step") else "change_job"
        return body, earlier

    def go_on(self, earlier):
        """From a chosen draft: its steps, not the sentences which made them."""
        steps = earlier.get("base_steps") or {}
        self.asked_before = list(earlier.get("requests") or [])
        if self.replay is not None:
            self.asked_before = self.asked_before[:-1]
        self.accepted = set(earlier.get("accepted") or ())
        again = self.replay is not None
        self.carried = dict(earlier.get("carried" if again else "choices") or {})
        self.drawn_from = earlier.get("steps") or {}
        self.still_open = set(earlier.get("asked_open" if again else "open") or ())
        anchor = earlier.get("anchor")
        if not steps or self.mode in ("create", "suggest"):
            return
        # A draft shown again is put together as it was. One which is gone on
        # from takes what the person changed by hand, and the reply is put
        # together with that once more, once it is read.
        if again:
            self.since = anchor
        else:
            self.since = self.known_state(earlier.get("made_from"))
            steps = ai_merge.merge(self.since, steps, self.present)[0]
        self.now = {k: {**v, **self.places.get(k, {})} for k, v in steps.items()}
        self.run_date = earlier.get("run_date")
        if self.text == "{}" and earlier.get("name"):
            self.text = f"name: {json.dumps(earlier['name'], ensure_ascii=False)}\n"

    def failing(self):
        """The tables of the job which a run of it would not write as it is."""
        found = self.present_before
        if self.mode != "repair" or found is None:
            return ()
        wrong = set(found.errors) | {k for k, d in found.columns.items() if d.get("missing")}
        return [
            k for k, s in self.present.items()
            if s["type"] == "load" and wrong & set(ai_about.chain(self.present, k))
        ]

    def known_state(self, made_from):
        """What the person's changes by hand are counted from: the nearest of
        what the talk knows the job to have had and what the draft in hand was
        made from, or the editor itself where neither is known. The saved file does not count by itself: a change by
        hand is the person's also once it is saved."""
        known = ai_history.states(self.root, self.key, access.person())
        return ai_merge.nearest(self.editor, known + ([made_from] if made_from else []))

    def applied_to_editor(self, graph):
        """A draft which is shown as it was made, put into the editor as that is
        now: what was changed by hand stays, and so does every table."""
        if ai_draft.fingerprint(self.editor) == ai_draft.fingerprint(self.present):
            return graph
        bare = {k: ai_draft.bare(s) for k, s in graph.items()}
        made_from = {k: ai_draft.bare(s) for k, s in self.present.items()}
        found = ai_merge.merge(self.known_state(made_from), bare, self.editor)[0]
        had = {s["table"] for s in self.present.values() if s["type"] == "load"}
        for key, step in self.editor.items():
            written = {s["table"] for s in found.values() if s["type"] == "load"}
            if step["type"] == "load" and step["table"] not in written | had:
                found = ai_removed.put_table(self.editor, key)(found)
        return found

    @property
    def requests(self):
        """What the person said, of this draft and of those it goes on from."""
        return "\n".join(r for r in (*self.asked_before, self.request) if r)

    def job_text(self):
        if self.path and self.path.is_file() and self.mode not in ("create", "suggest"):
            return self.path.read_text(encoding="utf-8")
        return "{}"

    def rule(self):
        """The run date the job has, as the editor holds it."""
        if self.run_date is not None:
            return self.run_date
        try:
            return pipeline.parse(self.text).get("run_date")
        except ValueError:
            return None

    def calculation(self, graph):
        rule = self.rule()
        return ai_calc.calculate(
            graph, self.root, self.base,
            pipeline.KEEP if rule is None else rule, self.date,
        )

    # Reading the data

    def read(self):
        """The sources of the job and those chosen, with what may be said of
        them; and what is also available."""
        taken = {}
        for key, step in self.now.items():
            if step["type"] in ai_draft.SOURCES:
                taken[key] = ai_sources.Source(key, ai_draft.bare(step), "job")
        chosen = self.body.get("sources") or []
        if not isinstance(chosen, list) or len(chosen) > ai_sources.CHOSEN:
            raise ai_sources.Refused("aiJobTooManySources", limit=ai_sources.CHOSEN)
        if self.mode in ("create", "suggest") and not chosen:
            raise ai_sources.Refused("aiJobNoSource")
        with connections.project(self.root):
            # Files the person did not choose, which are left out where they
            # cannot be read.
            self.left_out = []
            for item in chosen:
                auto = isinstance(item, dict) and item.get("auto") is True
                try:
                    step = ai_sources.chosen_step(self.root, self.base, item)
                except ai_sources.Refused:
                    if not auto:
                        raise
                    self.left_out.append(str(item.get("path") or item.get("table")))
                    continue
                if any(same_data(s.step, step) for s in taken.values()):
                    continue
                keys = {*taken, *self.now}
                key = ai_sources.source_key(ai_sources.stem(step), keys)
                origin = "auto" if auto else "chosen"
                taken[key] = ai_sources.Source(key, step, origin)
            self.sources = list(taken.values())
            self.profile()
            self.offered = []
            if self.offers():
                used = [s.step for s in self.sources]
                # What the job writes is no data for it to read.
                used += [
                    dict(type="iceberg", table=s["table"])
                    for s in self.now.values()
                    if s["type"] == "load"
                ]
                keys = {*taken, *self.now}
                found = ai_sources.offered(
                    self.root, self.base, used, self.left_out
                )
                for step, schema in found:
                    key = ai_sources.source_key(ai_sources.stem(step), keys)
                    keys.add(key)
                    source = ai_sources.Source(key, step, "offered")
                    ai_sources.describe(source, schema)
                    self.offered.append(source)

    def offers(self):
        if self.body.get("only_chosen") is True:
            return False
        if self.replay is not None:  # What a reply read was listed to it.
            return bool(self.replay.get("offers"))
        return (
            self.mode in ("create", "change_step", "change_job")
            and self.ai is not None
            and ai_sources.private_address(self.ai)
        )

    def profile(self):
        """Columns, and values of the person's own data."""
        readable = {
            s.key: s.step for s in self.sources if s.step["type"] in ("file", "iceberg")
        }
        if readable:
            rule = self.rule()
            calc = ai_calc.calculate(
                readable, self.root, self.base,
                pipeline.KEEP if rule is None else rule, self.date,
            )
            if calc.late:
                self.columns_only(readable)
            for source in self.sources:
                if source.key in calc.data:
                    table = calc.data[source.key]
                    ai_sources.describe(source, table.schema, table)
                elif source.key in calc.errors and source.origin == "chosen":
                    error = calc.errors[source.key]
                    # The sentence names the file; the error need not again.
                    for name in (source.shown(), Path(source.shown()).name, source.key):
                        error = error.removeprefix(f"{name}: ")
                    raise State(
                        "failed", "aiJobUnreadable",
                        source=source.shown(), error=error,
                    )
            unread = [
                s for s in self.sources
                if s.origin == "auto" and s.key in calc.errors
            ]
            self.left_out += [s.shown() for s in unread]
            self.sources = [s for s in self.sources if s not in unread]
        for source in self.sources:
            if source.step["type"] == "database":
                # Names and types only: no row of a database is read for this.
                schema = source_schema.remembered(self.root, source.step)
                if schema is None:
                    with memory.monitor(self.root):
                        schema = database.read(source.step, 1).schema
                ai_sources.describe(source, schema)
        if self.mode in ("change_step", "change_job", "repair") and self.now:
            self.before = self.calculation(self.now)
        if self.present is self.now:
            self.present_before = self.before
        elif self.present:
            self.present_before = self.calculation(self.present)

    def columns_only(self, readable):
        """Too large to read in the time of a preview: names and types, from
        the head of each source."""
        for source in self.sources:
            if source.key in readable:
                try:
                    with memory.monitor(self.root):
                        schema = source_schema.local_schema(self.root, source.step)
                except memory.LimitExceeded:
                    raise
                except Exception:
                    continue
                ai_sources.describe(source, schema)

    def about(self):
        """What an answer is about: the job, or a draft which differs from it."""
        differs = self.base_id and ai_draft.fingerprint(self.now) != ai_draft.fingerprint(self.present)
        return dict(about="draft", number=self.base_number) if differs else dict(about="job")

    def saved_job(self):
        """The steps of the job as its file holds it, {} before it is saved."""
        if not self.path or not self.path.is_file():
            return {}
        try:
            document = pipeline.parse(self.path.read_text(encoding="utf-8"))
            return pipeline.compile_graph(document, editor=True)["steps"]
        except (ValueError, KeyError, OSError):
            return {}

    def old_columns(self):
        """A source which cannot be read now is told with the columns it had."""
        self.latest, self.remembered = ai_repair.history(self.root, self.name)
        for source in self.sources:
            if source.columns is None and source.key in self.remembered:
                ai_sources.describe(source, self.remembered[source.key])

    # The text

    def real_names(self, graph):
        """Put back the names which were not sent, of files without a header."""
        for source in (*self.sources, *self.offered):
            for name, sent in source.neutral.items():
                if name.strip():
                    graph = ai_edit.rename_column(graph, sent, name)
        return graph

    def unnamed(self, graph):
        """The job with the sent names in place of those which are a first row
        of data: of today's files, and of those of the last run."""
        names = dict(self.sent_names())
        for source in self.sources:
            old = self.remembered.get(source.key)
            if old is not None and not source.named and (
                source.data_row or ai_sources.headerless(source.step, old.names)
            ):
                for i, name in enumerate(old.names, 1):
                    names.setdefault(name, f"{source.key}_old_column_{i}")
        for name, sent in names.items():
            if name.strip():
                graph = ai_edit.rename_column(graph, name, sent)
        return graph

    def context(self):
        return ai_draft.Context(
            self.now, self.text, self.sources, self.offered,
            run_date=self.run_date, request=self.request,
            repair=self.mode == "repair",
        )

    def entry(self):
        band, name = ai_draft.entry_of(self.now, self.step)
        return f"`{band}:` with the one entry {json.dumps(name, ensure_ascii=False)}"

    def messages(self):
        job = None
        if self.now:
            job = ai_draft.named(self.unnamed(self.now))
        more = {}
        if self.mode == "change_step":
            band, name = ai_draft.entry_of(self.now, self.step)
            more.update(entry=self.entry(), step=name)
        if self.mode == "repair":
            step, error = self.broken()
            error = ai_reasons.safe(error, self.names(), self.sent_names())
            more.update(step=step, error=error)
            more.update(columns=self.changed_columns())
        content = ai_prompt.user(
            self.sources, self.offered,
            mode=self.mode, lang=self.lang, request=self.request, job=job,
            run_date=self.rule() is not None,
            avoid=[str(t)[:80] for t in (self.body.get("avoid") or [])][:6],
            sort=self.sort,
            **more,
        )
        self.hidden = Hidden(self.places_of_files())
        self.hidden.typed(self.request)
        content = self.hidden.hide(content)
        if len(content) + len(ai_prompt.system(self.lang)) > ai_prompt.LIMIT:
            raise State("failed", "aiJobTooBig", limit=ai_prompt.LIMIT)
        return [
            dict(role="system", content=ai_prompt.system(self.lang)),
            dict(role="user", content=content),
        ]

    def keep_hidden_in_place(self, graph):
        """A text which was not sent goes back only where it stood: the same
        setting of the same step, or wherever the person wrote it."""
        sources = [s.step for s in (*self.sources, *self.offered)]
        for key, step in graph.items():
            # After the names of this request were put back.
            if any(map(ai_privacy.PLACEHOLDER.search, ai_privacy.strings([key, step]))):
                raise ai_draft.Rejected.why("aiWhyHiddenLeft", name=key)
            for field, value in step.items():
                stood = [self.request, *ai_privacy.strings(self.now.get(key, {}).get(field))]
                if step["type"] == "source":
                    for source in sources:
                        stood.extend(ai_privacy.strings(source.get(field)))
                if self.hidden.strayed(value, stood):
                    raise ai_draft.Rejected.why("aiWhyHidden", name=key)

    def places_of_files(self):
        """Where this computer keeps the project, and what lies outside it:
        none of that is for the AI."""
        root = self.root.resolve()
        found = {str(self.root), str(root), str(Path.home())}
        for source in self.sources:
            path = source.step.get("path")
            if not path or "://" in path:
                continue
            full = Path(os.path.normpath(self.base / os.path.expanduser(path)))
            if full.is_relative_to(root) or full.is_relative_to(self.root):
                continue
            folder = path.rpartition("/")[0]
            found |= {folder or path, str(full.parent), str(full.parent.resolve())}
        return [p for p in found if len(p) > 1 and p != "/"]

    def changes(self):
        """The columns which are gone and new in each source."""
        error = self.broken()[1]
        return ai_repair.narrowed(
            self.root, self.base, self.now, self.before,
            ai_repair.column_changes(self.now, self.before, self.remembered, error),
        )

    def sent_names(self):
        """Real name -> the name sent, of files without a header row."""
        return {
            real: sent for s in (*self.sources, *self.offered)
            for real, sent in s.neutral.items()
        }

    def changed_columns(self):
        """(source, gone, new, whether the gone ones are remembered), each
        column with its type where that is known."""
        found = []
        for key, change in self.changes().items():
            old, now = change["old"], self.before.data[key].schema
            sent = self.sent_names()
            # The names a file without a header row had are its old first row.
            step = self.now[key]
            first = any(s.key == key and s.data_row for s in self.sources)
            named = any(s.key == key and s.named for s in self.sources)
            if old is not None and not named and (
                first or ai_sources.headerless(step, old.names)
            ):
                sent = dict(sent, **{
                    n: f"{key}_old_column_{i}" for i, n in enumerate(old.names, 1)
                    if n not in now.names
                })
            gone = [
                (sent.get(n, n), str(old.field(n).type) if old is not None else None)
                for n in change["missing"]
            ]
            new = [(sent.get(n, n), str(now.field(n).type)) for n in change["new"]]
            found.append((key, gone, new, old is not None))
        return found

    def broken(self):
        """What fails now, or what the last run said."""
        step, error = ai_repair.failure(self.now, self.before)
        if error:
            return step, error
        if self.latest and self.latest["status"] in ("failed", "partial"):
            for key, record in self.latest["steps"].items():
                if record.get("error"):
                    return key, record["error"]
        if self.before.late:
            # What fails is not known, so there is nothing to repair.
            raise State("failed", "aiJobLate")
        raise State("refused", "aiJobNothingFails")

    def names(self):
        """Names which are no data: a reason may quote them to the AI."""
        found = {*self.now}
        for source in (*self.sources, *self.offered):
            found.update(source.neutral.get(n, n) for n, _ in source.columns or ())
            found.add(source.key)
        found.update(s.get("table") for s in self.now.values())
        if self.now:  # Whatever stands in the job which is sent.
            found.update(re.findall(r"\w+", ai_draft.named(self.unnamed(self.now))))
        return found

    def gone_columns(self):
        """For each source of the job: the columns which are gone and new."""
        if not self.present or self.present_before is None:
            return {}
        remembered = self.remembered or ai_repair.history(self.root, self.name)[1]
        error = ai_repair.failure(self.present, self.present_before)[1]
        return ai_repair.narrowed(
            self.root, self.base, self.present, self.present_before,
            ai_repair.column_changes(self.present, self.present_before, remembered, error),
        )

    def ready_data(self):
        self.read()
        if self.mode == "repair":
            self.old_columns()
        choice = ai_choices.load(self.root, ai_choices.job_key(self.root, self.path))
        for source in (*self.sources, *self.offered):
            ai_choices.apply(choice, source)

    def prepare(self):
        self.ready_data()
        return self.messages()


def the_ai(root, name):
    """The connection of the project, or the saved one the page names."""
    with connections.project(root):
        if name:
            data = connections.config(root)
            item = data["items"].get(str(name).lower())
            if not item or item.get("kind") != "ai":
                raise State("no_model", "aiJobNoModel")
            return dict(
                connections.validate(item), key=connections.secret(root, item)
            )
        ai = answers.chosen(root)
    if ai is None or not ai.get("model"):
        raise State("no_model", "aiJobNoModel")
    return ai


def job_of(root, body):
    """(file, folder, job id) of the job a request is about."""
    choice = body.get("job")
    if isinstance(choice, str):
        name = jobs.identifier(choice)
        path = Path(jobs.lookup(root, name)["path"])
        return path, path.parent, name
    if isinstance(choice, dict):
        filename = choice.get("filename")
        if not isinstance(filename, str) or Path(filename).name != filename:
            raise ai_sources.Refused("aiJobBadRequest")
        path = root / filename
        from . import project_files

        name = None if choice.get("fresh") else project_files.job_id(path)
        return path, root, name
    return None, root, None


def graph_of(body):
    steps = body.get("steps")
    if not isinstance(steps, dict) or not all(
        isinstance(s, dict) and isinstance(s.get("type"), str) for s in steps.values()
    ):
        raise ai_sources.Refused("aiJobNoStep")
    graph = {
        k: {
            n: v
            for n, v in s.items()
            if n != "build" and not n.startswith("_") and not (n == "name" and v is None)
        }
        for k, s in steps.items()
    }
    places = {
        k: {n: s[n] for n in ("x", "y") if n in s} for k, s in graph.items()
    }
    return graph, places


def run_date_of(body):
    value = body.get("run_date")
    if isinstance(value, dict):
        value = {k: v for k, v in value.items() if k not in ("date", "previous")}
    if value is not None:
        run_date.parse(value)
    return value


def same_data(a, b):
    keys = ("type", "path", "table", "connection", "query")
    return all(a.get(k) == b.get(k) for k in keys)


def digest(messages):
    return hashlib.sha256(json.dumps(messages, sort_keys=True).encode()).hexdigest()


def model_said(ai):
    """``private``: whether the address is in a private network, by the judgement
    which also decides what is "also available"."""
    return dict(answers.described(ai), private=ai_sources.private_address(ai))


# The job which runs.


class Job:
    def __init__(self, setup, expect):
        self.id = secrets.token_hex(16)
        self.owner = owner()
        self.setup, self.expect = setup, expect
        self.mode = setup.mode
        self.state, self.step = "waiting", "reading"
        self.attempts, self.received = 0, 0
        self.began = self.polled = time.monotonic()
        self.ended = None
        self.stopped = False
        self.line = None
        self.said = None  # (key, words) of an end which is no draft.
        self.connect = False
        self.reasons, self.sent, self.suggest = [], [], []
        self.tries = []  # What each try answered and why it was not taken.
        self.said_first = []  # What was done without being asked, said on the draft.
        self.mended = []  # What of the answer was read as something else.
        self.odd = None  # The key of why a ready draft is not what was asked.
        self.draft = None  # What the page sees of a ready draft,
        self.drawn = None  # and in which language.
        self.base = None  # (graph, calculation, questions) as read.
        self.chosen = {}
        self.current = None  # (graph, calculation, text) after the choices.
        self.cards, self.picked = [], None
        self.lost = []  # What was removed and cannot be kept.
        self.kept_back = {}  # Question -> what is put back when applied.
        self.added_beside = None  # (new table's step, the job's) nobody asked for.
        self.restored = False  # A table the reply left out was put back.
        self.joint = None  # The two files a suggestion is still to use.
        self.unkept = []  # Settings left out which cannot be kept either.
        self.unsaid = {}  # Question not preselected -> what the draft holds of it.
        # Questions of the joins of a source which was swapped, and the ids of
        # those they stand in for.
        self.extra, self.replaced = [], set()
        # What the questions say after the choices: {id: fields, or None where
        # there is nothing left to ask about}.
        self.counted = {}
        self.busy = threading.Lock()
        self.gone, self.mends = None, []  # A column which is gone.
        self.stored = ai_receipt.Stored(setup.root, setup.base)
        # Of the talk: the kind of the answer, what it says in each language,
        # and what it can be worked out again from.
        self.kind, self.said_answer = None, None
        self.reply = self.question = self.table = None
        self.number = None
        self.why_run = self.kept = False
        self.readings = None  # Of a reply which said two things.

    def rows_held(self):
        """Bytes of the calculated rows which keeping this draft keeps."""
        calcs = [self.setup.before]
        calcs += [c["calc"] for c in self.cards]
        calcs += [found[1] for found in (self.base, self.current) if found]
        tables = {id(t): t for c in calcs if c for t in c.data.values()}
        return sum(t.nbytes for t in tables.values())

    def cancel(self):
        self.stopped = True
        if line := self.line:
            line.cancel()

    def check(self):
        if self.stopped:
            raise memory.Stopped

    def end(self, state, key=None, **words):
        if state == "ready" and not key:
            try:
                self.odd = self.oddity()
            except Exception:  # Nothing is claimed where it cannot be told.
                self.odd = None
        self.said = (key, words) if key else None
        self.ended = time.monotonic()
        if state == "ready" and not self.kind:
            self.kind = "change"
        try:
            self.remember(state)
        except Exception:  # The request ends all the same.
            pass
        self.state = state  # Last: a poll which sees it sees the rest.

    # The work

    def work(self, fd):
        try:
            with memory.until(self.check), connections.project(self.setup.root):
                self.run()
        except memory.Stopped:
            self.end("cancelled", "aiJobCancelled")
        except ai_client.Trouble as trouble:
            if self.stopped or trouble.state == "cancelled":
                self.end("cancelled", "aiJobCancelled")
            else:
                self.connect = True  # What the AI's line can do about it.
                self.end(trouble.state, trouble.key, **trouble.words)
        except State as end:
            self.end(end.state, end.key, **end.words)
        except ai_sources.Refused as exc:
            self.end("failed", exc.key, **exc.words)
        except memory.LimitExceeded:
            self.end("failed", "aiJobMemory")
        except Exception as exc:  # The page must never wait for ever.
            self.end("failed", "aiJobError", error=privacy.diagnostic(str(exc))[:500])
        finally:
            if fd is not None:
                leave_line(fd)

    def why(self, lang):
        if self.readings:  # Nothing went wrong which has a step to take.
            return dict(
                code="unclear", what=word(lang, "aiAnswerUnclear"), whose=None,
                whose_text="", tries=[], actions=[], guide=[],
            )
        if self.said:
            key, words = self.said
        elif self.odd:
            key, words = self.odd
        else:
            return None
        if key not in ai_why.ENDS:
            return None
        return ai_why.explain(lang, key, words, setup=self.setup, tries=self.tries)

    def remember(self, state):
        try:
            reason = {lang: (self.why(lang) or {}).get("what", "") for lang in ("ko", "en")}
        except Exception:  # The request ends all the same.
            reason = {}
        setup = self.setup
        if setup.replay is not None:
            return
        kind, answer = None, None
        try:
            if state == "ready":
                kind = self.kind
                if self.current and self.number is None:
                    self.number = ai_history.numbered(setup.root, setup.key, access.person())
                answer = {lang: self.stored_answer(lang) for lang in ("ko", "en")}
                if self.said_answer:
                    reason = {
                        l: a.get("kept", a.get("text", ""))
                        for l, a in self.said_answer.items()
                    }
        except Exception:  # The talk keeps the sentence all the same.
            answer = None
        ai_history.add(
            setup.root, setup.key, request=setup.request, mode=self.mode,
            model=setup.model.get("model", ""), state=state, reason=reason,
            owner=setup.owner, answer_id=self.id, kind=kind, answer=answer,
            base=setup.base_id, number=self.number, replay=self.replayed(),
        )
        self.kept = True

    def stored_answer(self, lang):
        """What the talk keeps of an answer: no row of any data."""
        if self.kind in ("elsewhere", "same"):
            return self.said_answer[lang]
        if self.kind == "answer":
            found = dict(self.said_answer[lang])
            found["text"] = found.pop("kept", found["text"])
            if found.get("facts"):
                found["facts"] = dict(found["facts"], reason=None)
            if found.get("table"):
                found["table"] = {k: found["table"][k] for k in ("columns", "how")}
            return found
        if not self.current:
            return {}
        return dict(receipt=self.receipt(lang))

    def replayed(self):
        """What this answer can be worked out again from, without a model; and
        what a further sentence goes on from. None where it would keep what
        looks secret."""
        setup = self.setup
        if self.kind in ("elsewhere", "same") or not (self.current or self.question or self.why_run):
            return None
        bare = lambda g: {k: ai_draft.bare(s) for k, s in g.items()}
        chosen = {k: list(v) for k, v in self.chosen.items()}
        found = dict(
            # A picked suggestion is one draft of a new job.
            mode="create" if self.mode == "suggest" else self.mode, requests=[*setup.asked_before, setup.request],
            run_date=setup.run_date, sources=setup.body.get("sources"),
            only_chosen=setup.body.get("only_chosen") is True,
            offers=bool(setup.offered), step=setup.body.get("step"),
            base_steps=bare(setup.now), chosen=chosen,
            accepted=sorted({
                *setup.accepted,
                *(k for k, v in chosen.items() if k.startswith("keep:") and v[0] == "drop"),
            }),
            # What it was put together against: read again, it is the same.
            anchor=bare(setup.present if setup.since is None else setup.since),
            made_from=bare(setup.editor), carried=setup.carried,
            open=self.open_questions(), asked_open=sorted(setup.still_open),
            choices={
                **setup.carried,
                **{k: v[0] for k, v in self.chosen.items() if v[0] is not None},
            },
        )
        if self.question:
            found.update(question=self.question)
        if self.current:
            found.update(
                reply=self.reply, steps=bare(self.current[0]),
                name=self.draft and self.draft.get("name"),
            )
        if self.why_run:
            found.update(why=True, mend=self.gone and self.gone.get("chosen"))
        typed = "\n".join(found["requests"])
        found["requests"] = [ai_history.hide(r, r) for r in found["requests"]]
        if ai_history.without_typed(found, typed) != found:
            return None
        text = json.dumps(found, ensure_ascii=False, default=str)
        return None if ai_history.hide(text) != text else found

    def keep_replay(self):
        """After a choice, a pick or another way of a repair."""
        setup = self.setup
        if setup.replay is not None or not self.kept:
            return
        try:
            fields = dict(replay=self.replayed())
            if self.current and self.kind == "change":
                if self.number is None:
                    self.number = ai_history.numbered(setup.root, setup.key, access.person())
                fields.update(
                    number=self.number,
                    answer={l: self.stored_answer(l) for l in ("ko", "en")},
                )
            said = setup.requests
            if fields.get("answer"):
                fields["answer"] = ai_history.without_typed(fields["answer"], said)
            ai_history.update(setup.root, setup.key, self.id, access.person(), **fields)
        except Exception:
            pass

    def wait(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.check()
            time.sleep(0.05)

    def patient(self, messages, little):
        """One reply. A server which has too many requests is asked again
        after a while, which the page says and can cancel."""
        for seconds in (*BUSY_WAITS, None):
            try:
                return self.ask(messages, little)
            except ai_client.Trouble as trouble:
                if trouble.key != "connAIBusy" or seconds is None:
                    raise
                self.step = "busy"
                self.wait(seconds)
                self.step = "asking"

    def widen(self, rejected):
        """Whether a request for one step, refused because one step is not
        enough, goes on as a change of the whole job."""
        setup = self.setup
        if setup.mode != "change_step" or not rejected:
            return False
        if not any(getattr(r, "key", None) in WHOLE or isinstance(r, ai_draft.Missing) for r in rejected):
            return False
        setup.mode = self.mode = "change_job"
        self.said_first.append(("aiWidened", {}))
        return True

    def near_column(self, text, reasons):
        """A column which is not there and one with nearly its name: the answer
        is taken with that one, and the draft says so."""
        setup = self.setup
        if setup.mode == "suggest":
            return False
        names = ai_why.Names(setup, setup.lang)
        columns = [c for s in names.sources for c in names.columns(s)]
        if setup.sort and ai_kinds.read(text):
            return False
        swaps = {}
        for reason in reasons:
            code, _, facts = ai_why.classify(reason, names, text)
            column = facts.get("column")
            if code != "noColumn" or not column or column in columns:
                return False
            if not (close := ai_why.near(column, columns)) or not stands_for(setup, column, close):
                return False
            swaps[column] = close
        for column, close in swaps.items():
            text = re.sub(rf"(?<![\w.]){re.escape(column)}(?!\w)", close, text)
        try:
            self.take(setup.hidden.restore(text))
        except ai_draft.Rejected as exc:
            # With the right name it is what the job does already.
            if str(exc) == str(ai_draft.Rejected.why("aiWhyNothing")):
                old, new = next(iter(swaps.items()))
                raise State("refused", "aiJobAlready", column=old, name=new) from None
            return False
        self.said_first += [("aiNearUsed", dict(old=o, new=n)) for o, n in swaps.items()]
        self.draft = self.view()
        return True

    def run(self):
        setup = self.setup
        if setup.as_ == "why":
            setup.ready_data()
            return self.why_answer()
        messages = setup.prepare()
        if self.expect and self.expect != digest(messages):
            raise State("changed", "aiJobChanged")
        self.check()
        reasons, kept = [], None  # A draft which changes no result.
        self.good = []  # Suggestions taken before others were asked again.
        shorter = False
        for attempt in range(1, ATTEMPTS + 1):
            self.attempts, self.step = attempt, "asking" if attempt == 1 else "correcting"
            try:
                # After a refusal the model may think as much as it likes.
                text = self.patient(messages, little=attempt == 1 or shorter)
            except ai_client.Trouble as trouble:
                self.tries.append(dict(trouble=(trouble.key, trouble.words)))
                if (
                    trouble.key in CUT and not shorter and attempt < ATTEMPTS
                    and not (self.stopped or self.good or kept)
                ):
                    shorter = True
                    messages = [*messages[:-1], dict(messages[-1], content=messages[-1]["content"] + SHORTER)]
                    continue
                if self.good and trouble.state != "cancelled" and not self.stopped:
                    return self.end("ready")
                if kept and trouble.state != "cancelled" and not self.stopped:
                    return self.keep(kept)
                self.reasons = reasons[:5]
                raise
            self.step = "checking"
            again = None
            topped = False
            try:
                if setup.mode in CHANGES and not kept and ai_kinds.answers(text):
                    self.answer_data(setup.hidden.restore(text))
                    return self.end("ready")
                if setup.sort and not kept and (found := ai_kinds.read(text)):
                    if found[0] != ai_kinds.BOTH:
                        return self.other(*found)
                    if attempt == ATTEMPTS:
                        return self.unclear(*found[1:])
                    self.tries.append(dict(answer=text, reasons=[]))
                    correction = ai_kinds.ONE
                    self.sent.append(correction)
                    messages = messages + [
                        dict(role="assistant", content=text[:8000]),
                        dict(role="user", content=correction),
                    ]
                    continue
                if setup.sort and not kept and ai_kinds.only_new(text, setup.now):
                    self.answer_data(setup.hidden.restore(text))
                    return self.end("ready")
                try:
                    self.take(setup.hidden.restore(text))
                except ai_draft.Rejected as exc:
                    if kept or not self.left_as_it_is(exc):
                        raise
                    return self.end("ready")
                if self.good:
                    return self.end("ready")
                if (
                    setup.mode == "suggest" and self.joint is None and attempt < ATTEMPTS
                    and len(setup.sources) == 2 and self.cards
                    and not any(uses(c, setup.sources) for c in self.cards)
                ):
                    self.joint = [s.key for s in setup.sources]
                    self.good, again, topped = self.cards, [], False
                elif (
                    setup.mode == "suggest" and len(self.cards) < 3
                    and self.refused and attempt < ATTEMPTS
                ):  # Asked once more, for the refused ones only.
                    self.good, again, topped = self.cards, self.refused, True
                elif not kept and self.mode != "suggest" and self.added_beside and not self.restored:
                    # Told once that the job's own table is the one to change.
                    kept = self.snapshot()
                    again = [ai_draft.Rejected.why("aiWhyNewTable")]
                elif (
                    kept or self.held() or self.unsaid or not self.unchanged()
                    or attempt == ATTEMPTS
                ):
                    return self.end("ready")
                else:
                    kept = self.snapshot()
                    again = [ai_draft.Rejected.why("aiWhyUnchanged")]
            except ai_draft.Missing as missing:
                if self.good:
                    return self.end("ready")
                self.tries.append(dict(answer=text, reasons=[missing]))
                if attempt < ATTEMPTS and self.widen([missing]):
                    messages = setup.messages()
                    continue
                if setup.mode == "change_step":
                    raise State("refused", "aiJobWholeJob") from None
                reasons = [missing]
                # What was offered is all there is: asking again cannot help.
                if not setup.offered or re.match(r"\s*MISSING:", text):
                    self.suggest = suggestions_of_data(setup, missing.wanted)
                    self.reasons = reasons
                    self.column_gone()
                    raise State("refused", "aiJobMissingData") from None
                if kept:
                    return self.keep(kept)
            except (State, memory.Stopped, memory.LimitExceeded):
                raise
            except Exception as exc:
                # Whatever an answer holds, the model hears of it: never an
                # end as if the program had failed.
                if not isinstance(exc, ai_draft.Rejected):
                    exc = ai_draft.Rejected.why("aiWhyValue")
                rejected = exc
                if self.good:
                    return self.end("ready")
                if kept:
                    return self.keep(kept)
                reasons = getattr(rejected, "parts", None) or [rejected]
                # The model has its corrections first.
                if attempt == ATTEMPTS and self.near_column(text, reasons):
                    return self.end("ready")
                self.tries.append(dict(answer=text, reasons=reasons))
                # Once it is told, a model may keep to the one step.
                if 1 < attempt < ATTEMPTS and self.widen(reasons):
                    messages = setup.messages()
                    continue
            if again:
                self.tries.append(dict(answer=text, reasons=again))
            self.check()
            if attempt < ATTEMPTS:
                # What the AI wrote itself is no news to it.
                names = setup.names() | set(re.findall(r"[^\s'\"\[\],:{}()]+", text))
                said = "\n".join(
                    ai_reasons.safe(r, names, setup.sent_names())
                    for r in (again or reasons)[:5]
                )
                if self.joint and self.good:
                    correction = setup.hidden.hide(ai_prompt.both(self.joint))
                else:
                    ask = ai_prompt.others if topped else ai_prompt.correction
                    correction = ask(setup.hidden.hide(said))
                self.sent.append(correction)
                messages = messages + [
                    dict(role="assistant", content=text[:8000]),
                    dict(role="user", content=correction),
                ]
        self.reasons = reasons[:5]
        self.column_gone()
        raise State("refused", "aiJobRefused", count=ATTEMPTS)

    def column_gone(self):
        """A repair which the AI could not make, of a column which is gone: end
        with its name and with what can be done without the AI."""
        setup = self.setup
        if setup.mode != "repair":
            return
        if found := self.ways_without():
            key, name, source = found
            raise State("refused", "aiJobColumnGone", column=name, source=source)

    def ways_without(self):
        """(step, column, source) of the first column which is gone and read,
        with each way which can be calculated in ``self.gone``. Never a column
        of row numbers in place of an amount."""
        setup = self.setup
        changes = setup.changes()
        gone = [
            (key, name) for key, change in changes.items()
            for name in change["missing"] if ai_gone.mentions(setup.now, name)
        ]
        if not gone:
            return None
        key, name = gone[0]
        others = [
            other for other in changes[key]["new"]
            if stands_for(setup, name, other) and fits(setup, key, changes[key], name, other)
        ]
        try:  # Those which hold the same as the lost one first.
            pairs = ai_repair.row_pair(
                setup.root, setup.base, setup.now, setup.before, key, name, others
            )
            share = lambda o: pairs[o]["equal"] / pairs[o]["compared"] if o in pairs else 0
            others.sort(key=share, reverse=True)
        except (pa.ArrowException, KeyError, ValueError, OSError):
            pass
        tried = [
            (dict(how="use", column=other), ai_edit.rename_column(setup.now, name, other))
            for other in others[:4]
        ]
        tried.append((dict(how="drop", column=name), ai_gone.without(setup.now, name)))
        options = []
        self.mends = []
        for option, graph in tried:
            if graph is None:
                continue
            try:
                self.verify(graph, setup.context())
            except (ai_draft.Rejected, ValueError, KeyError):
                continue
            options.append(option)
            self.mends.append(graph)
        source = next((s for s in setup.sources if s.key == key), None)
        self.gone = dict(step=key, column=name, options=options)
        return key, name, source.shown() if source else key

    def use_way(self, number):
        """The draft of one of the ways without a column which is gone."""
        setup = self.setup
        context = setup.context()
        refuse_hidden(self.mends[number])
        graph, held = ai_tables.guard(self.mends[number], setup.present, setup.root)
        calc, graph = self.verify(graph, context)
        self.context = context
        self.extra, self.replaced, self.lost, self.unkept = [], set(), [], []
        asked = []
        if self.gone["options"][number]["how"] == "drop":
            graph, calc, asked = ai_gone.asked(
                setup.now, self.gone["column"], graph, setup.calculation
            )
        asked += held + ai_tables.emptied(graph, calc, setup.root)
        self.base, self.counted = (graph, calc, asked), {}
        self.chosen, self.current = {}, (graph, calc)
        self.gone = dict(self.gone, chosen=number)
        self.draft = self.view()

    # Answers without a change

    def both(self, make):
        """What ``make(lang)`` says, in each language of the pages."""
        return {lang: make(lang) for lang in ("ko", "en")}

    def rows_now(self):
        calc = self.setup.before
        # Where a run would stop, part of the counts would be of today and part
        # of what is stored: none is said.
        if calc is None or calc.errors or any(d.get("missing") for d in calc.columns.values()):
            return {}
        rows = {}
        for key, step in self.setup.now.items():
            look = key
            if step["type"] == "load":
                look = ai_calc.source_of(self.setup.now, key)
            if look in calc.data:
                rows[key] = len(calc.data[look])
        return rows

    def other(self, word, rest, after):
        """A sentence which the model says asks for no change."""
        setup = self.setup
        if word == "WHY":
            setup.mode = self.mode = "repair"
            setup.old_columns()
            return self.why_answer()
        if word == "DATA":
            self.answer_data(after)
        elif word == "WHAT":
            rows = self.rows_now()
            step = ai_kinds.said_step(rest, setup.now)
            say = lambda lang: (
                ai_about.whole(
                    setup.now, ai_about.how(setup.now, step, rows, lang, True), lang
                ) if step
                else ai_about.describe(setup.now, rows, lang)
            )
            self.kind = "answer"
            self.said_answer = self.both(
                lambda l: dict(text=say(l), facts=None, table=None, **setup.about())
            )
        else:
            self.kind = "elsewhere"
            saved = setup.saved_job()
            self.said_answer = self.both(lambda l: dict(
                ai_kinds.elsewhere(word, rest, saved, l), **setup.about()
            ))
        self.end("ready")

    def unclear(self, word_, rest):
        """A reply which says two things twice over: neither is done, and the
        person says which was meant."""
        setup = self.setup

        def readings(lang):
            found = [dict({"as": "change", "label": word(lang, "aiUnclearChange")})]
            if word_ == "WHY":
                found.append({"as": "why", "label": word(lang, "aiUnclearWhy")})
            elif word_ == "WHAT":
                said = ai_about.describe(setup.now, self.rows_now(), lang)
                found.append(dict(
                    label=word(lang, "aiUnclearWhat"),
                    answer=dict(text=said, facts=None, table=None, **setup.about()),
                ))
            else:
                other = dict(
                    ai_kinds.elsewhere(word_, rest, setup.saved_job(), lang), **setup.about()
                )
                found.append(dict(
                    label=word(lang, "aiUnclear" + other["go"].title()), elsewhere=other,
                ))
            return found

        self.readings = self.both(readings)
        self.end("refused", "aiAnswerUnclear")

    def answer_data(self, after):
        """A question about the data: worked out by the same guarded way as a
        draft, shown, and never saved."""
        setup = self.setup
        block = ai_kinds.question_block(after, setup.now)
        context = ai_draft.Context(
            {}, "{}", setup.sources, setup.offered,
            run_date=setup.run_date, request=setup.request,
        )
        graph, _ = ai_draft.whole(block, context)
        graph = setup.real_names(graph)
        setup.keep_hidden_in_place(graph)
        graph = self.plain_joins(graph)
        context.text = 'name: "answer"\n'
        self.step = "calculating"
        calc, graph = self.verify(graph, context)
        if calc.late:
            raise State("failed", "aiJobLate")
        load = next(k for k, s in graph.items() if s["type"] == "load")
        above = ai_calc.source_of(graph, load)
        table = calc.data[above]
        if not ai_calc.sorts(graph, above):
            table = ai_calc.ordered(table)
        cells = ai_calc.cells(table.slice(0, SHOWN_ROWS))
        rows = {
            k: len(calc.data[k]) for k in graph if k in calc.data
        }
        self.kind, self.question = "answer", block
        self.said_answer = self.both(lambda lang: dict(
            text=word(lang, "aiAnswerData", count=len(table)),
            facts=None, **setup.about(),
            table=dict(
                columns=table.column_names, rows=cells, more=len(table) > SHOWN_ROWS,
                how=ai_about.whole(
                    graph, ai_about.how(graph, load, rows, lang, True), lang, "aiAboutHow"
                ),
            ),
        ))

    def left_as_it_is(self, refused):
        """A reply which gives the job, or the draft gone on from, back as it
        is: no failure, and nothing more is asked of the model. What is there
        now is said, and nothing of whether it is what was wished."""
        setup = self.setup
        if (
            str(refused) != str(ai_draft.Rejected.why("aiWhyNothing"))
            or self.good or setup.mode not in ("change_job", "change_step")
            # Rows are asked to be deleted: the answer says where that is done.
            or ai_why.DELETES.search(setup.request)
            and not re.search(r"(?i)열|컬럼|column", setup.request)
        ):
            return False
        now, data = setup.now, setup.before.data if setup.before else {}
        step = setup.step if setup.mode == "change_step" else None

        def said(lang):
            about = setup.about()
            if step:
                head = "aiSameStep"
                found = [ai_about.phrase(now, step, {}, lang, True)]
                shown = [(now[step].get("name") or step, step)]
            else:
                head = "aiSameDraft" if about["about"] == "draft" else "aiSameJob"
                found = [ai_about.describe(now, {}, lang)]
                shown = [
                    (s["table"], ai_calc.source_of(now, k))
                    for k, s in now.items() if s["type"] == "load"
                ]
            found += [
                word(lang, "aiSameColumns", name=name,
                     columns=", ".join(data[key].column_names))
                for name, key in shown if key in data
            ]
            text = [word(lang, head), *filter(None, found), word(lang, "aiSameOther")]
            return dict(text="\n".join(text), facts=None, table=None, **about)

        self.kind, self.said_answer = "same", self.both(said)
        return True

    def why_answer(self):
        """Why the job fails: what is recorded, what is calculated now, and the
        repair which our code can work out. No model is asked."""
        setup = self.setup
        self.why_run = True
        latest = last_run(setup.root, setup.name)
        facts = since_success(setup.root, setup.name, latest)
        step, error = (None, None)
        if setup.before is not None:
            step, error = ai_repair.failure(setup.now, setup.before)
        broken_now = bool(error)
        status = latest and latest["status"]
        if not error and status in ("failed", "partial"):
            for key, record in latest["steps"].items():
                if record.get("error"):
                    step, error = key, record["error"]
                    break
        found = None
        if broken_now:
            found = self.ways_without()
        tables = [
            s["table"] for k, s in setup.now.items()
            if s["type"] == "load" and step and (step == k or step in upstream(setup.now, k))
        ]

        def said(lang, kept=False):
            table = ", ".join(tables)
            name = step_name(setup.now, step)
            if not status and error:  # Nothing stopped: there was no run.
                text = word(lang, "aiAnswerNoRun") + " "
                if found:
                    key, column, source = found
                    text += word(lang, "aiAnswerGone", source=source, column=column)
                    if name:
                        text += " " + word(lang, "aiAnswerWouldStop", step=name)
                    return text
                if kept:
                    return text + word(lang, "aiAnswerWouldFail", step=name or "-")
                reason = translate_error(privacy.diagnostic(str(error))[:300], lang)
                return text + word(lang, "aiAnswerWouldFailWhy", step=name or "-", reason=reason)
            if found:
                key, column, source = found
                text = word(lang, "aiAnswerGone", source=source, column=column)
                if name:
                    text += " " + word(lang, "aiAnswerStopsAt", step=name)
            elif error and status == "success":  # It ran; it would not now.
                if kept:
                    return word(lang, "aiAnswerWouldFail", step=name or "-")
                reason = translate_error(privacy.diagnostic(str(error))[:300], lang)
                return word(lang, "aiAnswerWouldFailWhy", step=name or "-", reason=reason)
            elif error:
                # An engine's sentence may hold a value of a row: it is
                # shown, and not kept.
                reason = translate_error(privacy.diagnostic(str(error))[:300], lang)
                if kept:
                    text = word(lang, "aiAnswerFailsAt", step=name or "-")
                else:
                    text = word(lang, "aiAnswerFails", step=name or "-", reason=reason)
                if not broken_now:
                    text += " " + word(lang, "aiAnswerNotNow")
            elif status == "held":
                text = word(lang, "aiAnswerHeld")
            elif status in ("failed", "partial", "stopped", "interrupted"):
                text = word(lang, "aiAnswerUnknown")
            elif status:
                return word(lang, "aiAnswerNothing")
            else:
                return word(lang, "aiAnswerNoRun")
            if table and (found or error):
                text += " " + word(lang, "aiAnswerKept", table=table)
            return text

        self.kind = "answer"
        self.said_answer = self.both(lambda l: dict(
            text=said(l), facts=facts, table=None, kept=said(l, kept=True), about="job",
        ))
        # A guess is never chosen for the person: the ways are offered, and
        # the one which is pressed makes the draft.
        self.end("ready")

    def receipt(self, lang):
        setup = self.setup
        graph, calc = self.current
        context = self.context
        text = ai_draft.text_of(graph, context)
        before = ai_draft.text_of(setup.present, context) if setup.present else ""
        return ai_receipt.receipt(
            graph, calc, setup.present, setup.present_before, text, before,
            guessed(self, setup, context, graph), lang, self.stored,
        )

    def snapshot(self):
        return (self.base, self.context, self.chosen, self.current, self.draft,
                self.lost, self.extra, self.replaced, self.unkept, self.kept_back)

    def keep(self, kept):
        (self.base, self.context, self.chosen, self.current, self.draft,
         self.lost, self.extra, self.replaced, self.unkept, self.kept_back) = kept
        self.end("ready")

    def held(self):
        return self.mode != "suggest" and any(
            q["id"].startswith("held:") for q in self.base[2]
        )

    def unchanged(self):
        return self.mode in CHANGES and same_result(self.setup, *self.current)

    def oddity(self):
        """Why a draft which came does something else than was asked."""
        setup = self.setup
        if self.mode not in CHANGES or not self.current:
            return None
        if any(q["id"].startswith(("beside:", "left:")) for q in self.base[2]):
            return None  # The question of the added table says it, with buttons.
        if self.unchanged() and not self.open_questions():
            return "aiJobUnchanged", {}
        graph, calc = self.current
        tables = lambda g: {s["table"] for s in g.values() if s["type"] == "load"}
        added = tables(graph) - tables(setup.now)
        if not added or ANOTHER.search(setup.request):
            return None
        kept = {k: v for k, v in graph.items() if not (v["type"] == "load" and v["table"] in added)}
        if tables(kept) == tables(setup.now) and same_result(setup, kept, calc):
            return "aiJobOnlyTable", dict(table=", ".join(sorted(added)))
        return None

    def ask(self, messages, little=True):
        self.line = answers.Cancel()
        self.check()
        self.received = 0

        def progress(count):
            self.received = count

        try:
            return ai_client.chat(
                self.setup.ai, messages, self.line, progress=progress, little=little
            )
        finally:
            self.line = None

    def take(self, text):
        """Read one reply. Raises Rejected where it cannot be used."""
        if self.setup.mode == "suggest":
            return self.take_suggestions(text)
        context = self.setup.context()
        try:
            self.unkept = []
            self.read_reply(text, context)
            return
        except ai_draft.Rejected as exc:
            refused, put = exc, context.restored
            if str(exc) == str(ai_draft.Rejected.why("aiWhyNothing")):
                put = []  # All it said was to leave those lines out.
        # A setting which was left out cannot always be kept: the answer may
        # have taken away what it names. Then it is said.
        for without in [*({item} for item in put), set(put)] if put else ():
            context = self.setup.context()
            context.without = without
            self.unkept = [f"{where}.{key}" for where, key in sorted(without)]
            try:
                self.read_reply(text, context)
            except ai_draft.Rejected:
                continue
            return
        self.unkept = []
        raise refused

    def read_reply(self, text, context):
        setup = self.setup
        self.reply = text
        text, mended = ai_mend.reply(text, setup.mode != "change_step")
        self.mended = mended
        block = ai_draft.blocks(text)[0]
        title = None
        if setup.mode == "change_step":
            graph = ai_draft.one(block, context, setup.step)
        else:
            graph, title = ai_draft.whole(block, context)
        graph = setup.real_names(graph)
        if any(s.get("table") == ai_kinds.ANSWER_TABLE for s in graph.values()):
            raise ai_draft.Rejected.why("aiWhyNoTable")  # Never a table of a job.
        setup.keep_hidden_in_place(graph)
        if title and (
            ai_privacy.PLACEHOLDER.search(title)
            or setup.hidden.strayed(title, [setup.request])
        ):
            title = None
        if setup.mode != "change_step":
            if setup.mode in ("change_job", "repair") and all(
                k in setup.now and ai_draft.same_step(s, setup.now[k])
                for k, s in graph.items()
            ) and len(graph) == len(setup.now):
                raise ai_draft.Rejected.why("aiWhyNothing")
        if setup.mode == "change_step" and all(
            ai_draft.same_step(s, setup.now[k]) for k, s in graph.items()
        ):
            raise ai_draft.Rejected.why("aiWhyNothing")
        graph = self.plain_joins(graph)
        clashes = []
        if setup.since is not None:
            graph, clashes = ai_merge.merge(setup.since, graph, setup.present, setup.now)
        left = []
        # A change of one step leaves no table out: its name is asked as ever.
        if setup.mode in ("change_job", "repair"):
            graph, left, _ = ai_tables.left_out(graph, setup.present, setup.failing())
        self.restored = bool(left)  # Then the model is not asked again.
        self.added_beside = not left and setup.mode in ("change_job", "repair") and ai_tables.beside(
            graph, setup.now, setup.request, setup.sources
        )
        drafted = graph
        # Whatever asked for the draft, what it writes is held here first.
        graph, held = ai_tables.guard(
            graph, setup.present, setup.root, setup.requests, setup.sources,
            (setup.carried, setup.drawn_from),
        )
        if not setup.now:
            context.text = f"name: {json.dumps(title or default_title(setup), ensure_ascii=False)}\n"
        setup.title = title
        self.step = "calculating"
        calc, graph = self.verify(graph, context)
        refuse_row_numbers(self, setup, context, graph)
        fixed, questions = ai_guess.fixes(
            graph, setup.now, setup.request, context.known.values(), calc
        )
        if calc.late:
            graph = fixed  # Calculating again would only be as late.
        elif ai_draft.fingerprint(fixed) != ai_draft.fingerprint(graph):
            try:
                calc, graph = self.verify(fixed, context)
            except ai_draft.Rejected:
                questions = []  # The draft as the AI wrote it can be used.
        # A change which only adds columns to the job's own table adds them
        # there too, and says so: kept as it is, a run would stop.
        added = {
            k: d for k, d in calc.columns.items()
            if setup.mode in ("change_job", "change_step") and not d["missing"]
            and setup.present.get(k, {}).get("table") == d["table"]
            and not graph[k].get("new_columns")
        }
        if added:
            wider = graph
            for load in added:
                wider = ai_guess.add_columns(load)(wider)
            try:
                calc, graph = self.verify(wider, context)
            except ai_draft.Rejected:
                added = {}
        removed = []
        if setup.now:
            asked_of = {
                q["text"][1]["table"] for q in held if q["text"][0] == "aiQHeldTable"
            }
            graph, calc, removed = self.keep_removed(graph, calc, context, asked_of)
        graph, calc, questions = self.asked(
            graph, calc, context, questions, added
        )
        self.context = context
        self.extra, self.replaced = [], set()
        questions = removed + held + self.clashed(clashes) + questions
        if not calc.late:
            self.offerable(graph, questions, context)
            self.weigh(graph, calc, questions, context)
        ruled, there = [], []
        if setup.mode in CHANGES and not calc.late:
            graph, calc, ruled, there = ai_tables.destinations(
                graph, drafted, setup.present, setup.root, calc, setup.requests,
                lambda g: self.verify(g, context),
            )
        if there:
            questions = ruled + [q for q in questions if not ai_tables.of_table(q["id"], there)]
        questions += [
            q for q in ai_tables.emptied(graph, calc, setup.root)
            if not ai_tables.of_table(q["id"], there)
        ]
        questions += [
            ai_tables.left_question(
                graph, old, new, setup.root, calc, lambda g: self.verify(g, context)
            )
            for old, new in left if old in graph and new in graph
        ]
        if self.added_beside and set(self.added_beside) <= set(graph):
            questions.append(ai_tables.which_one(*self.added_beside, graph))
        self.base, self.counted = (graph, calc, questions), {}
        self.chosen = {
            q["id"]: (q["selected"], None) for q in ruled if q["selected"] == "replace"
        }
        self.current = (graph, calc)
        self.carry(questions)
        self.leave_open()
        self.draft = self.view()

    def leave_open(self):
        """Where the careful defaults together leave the draft equal to what
        it went on from, they would undo the sentence unasked: none of those
        questions is preselected, and the draft shows what the AI wrote."""
        setup = self.setup
        self.unsaid = {}
        graph, calc = self.current
        if self.mode not in CHANGES or calc.late:
            return

        def as_before(found):
            now = setup.now
            return set(found) == set(now) and all(
                ai_draft.same_step(s, now[k]) for k, s in found.items()
            )

        if not as_before(graph):
            return
        base, _, questions = self.base
        unsaid = {}
        for item in questions:
            if item["kind"] != "choice" or not item["selected"] or item["id"] in self.chosen:
                continue
            for option, change in item["change"].items():
                if option != item["selected"] and not as_before(change(graph)):
                    unsaid[item["id"]] = option
                    break
        if not unsaid:
            return
        other = ai_guess.apply(
            base, questions, {**self.chosen, **{k: (o, None) for k, o in unsaid.items()}}
        )
        try:
            calc, other = self.verify(other, self.context)
        except (ai_draft.Rejected, ValueError):
            return  # What the AI wrote cannot be made: the default stays.
        for item in questions:
            if item["id"] in unsaid:
                item.update(selected=None, must=True)
        self.unsaid, self.current = unsaid, (other, calc)

    def open_questions(self):
        """The questions which the person has to answer before Apply."""
        return [
            q["id"] for q in (self.questions() if self.base else ())
            if (q.get("must") or q["id"].startswith("keep:"))
            and not q["selected"] and q["id"] not in self.chosen
        ]

    def clashed(self, clashes):
        """Both the person and the draft changed one thing: the person's is in
        the draft already, and the other is asked for, both said."""
        found, lang = [], self.setup.lang
        said = lambda value, key: (
            word(lang, "aiQClashNone") if value is None
            else value if isinstance(value, str)
            else ai_about.phrase({key: value}, key, {}, lang) or key
            if isinstance(value, dict) and "type" in value
            else json.dumps(value, ensure_ascii=False)
        )
        for identity, key, mine, theirs, change in clashes:
            step = self.setup.present.get(key) or theirs or {}
            name = step.get("name") or step.get("table") or key
            item = ai_guess.question(
                f"clash:{identity}", ("aiQClash", dict(step=name)),
                [("present", ("aiQClashPresent", dict(text=said(mine, key)[:120])), ai_guess.keep),
                 ("draft", ("aiQClashDraft", dict(text=said(theirs, key)[:120])), change)],
                selected="present",
            )
            found.append(dict(item, important=True))
        return found

    def carry(self, questions):
        """A choice made in the draft gone on from is made in this one too."""
        setup = self.setup
        again = {
            q["id"]: (setup.carried[q["id"]], None) for q in questions
            if not q["id"].startswith(("held:", "source:", "keep:", "clash:"))
            and setup.carried.get(q["id"]) in q["change"]
            and setup.carried[q["id"]] != q["selected"]
        }
        if not again or self.current[1].late:
            return
        graph = ai_guess.apply(self.base[0], questions, {**self.chosen, **again})
        try:
            calc, graph = self.verify(graph, self.context)
        except (ai_draft.Rejected, ValueError):
            return  # It cannot be made here: asked as it is.
        self.chosen = {**self.chosen, **again}
        self.current = (graph, calc)

    def keep_removed(self, graph, calc, context, asked_of=()):
        """Ask about what the change takes away or loosens unasked, whatever
        made the draft. It is kept: in the draft where that can be calculated,
        and otherwise when it is applied, so that a run stops and says why."""
        setup = self.setup
        self.kept_back, asked = {}, []
        self.unput = False  # Something left out unasked which cannot be kept.
        self.every = []  # Filters taken away as every value was asked for.

        def columns(key):
            """The columns the step is given now, to tell a renamed one."""
            above = (graph.get(key) or setup.now.get(key, {})).get("inputs", ())
            return {
                n.lower() for k in above if k in calc.data
                for n in calc.data[k].column_names
            }

        # What the job loses, by all that was said on the way to this draft;
        # and what the chosen draft loses by this sentence.
        gone_on = setup.now is not setup.present and bool(setup.present)
        items = ai_removed.removals(
            setup.present or setup.now, graph, setup.requests, columns, asked_of
        )
        if gone_on:
            # What the draft gone on from never had is not missed, tables aside.
            items = [
                i for i in items
                if i["id"].endswith(":table") or i["id"] in setup.still_open
            ]
            ids = {i["id"] for i in items}
            items += [
                i for i in ai_removed.removals(
                    setup.now, graph, setup.request, columns, asked_of
                )
                if i["id"] not in ids
            ]
        for item in [i for i in items if i["id"] not in setup.accepted]:
            narrow = item.get("narrow")
            if narrow and not calc.late:
                try:
                    both = self.verify(narrow(graph), context)
                    if saved(*both[::-1]) == saved(graph, calc):
                        continue  # It lets in no more than it did.
                except (ai_draft.Rejected, ValueError):
                    pass
            if item["id"] in setup.still_open and not item.get("changed"):
                # Not answered in the draft gone on from: asked again.
                note = None
                try:
                    if not calc.late:
                        after, wider = self.verify(item["keep"](graph), context)
                        with_it, without = saved(wider, after), saved(graph, calc)
                        note = ("aiQKeptNumbers", dict(
                            rows=with_it["rows"], totals=with_it["totals"],
                            other_rows=without["rows"], other_totals=without["totals"],
                        ))
                    question = ai_guess.question(
                        item["id"], item["text"],
                        [("keep", ("aiQKeepYes", {}), item["keep"]),
                         ("drop", ("aiQKeepNo", {}), ai_guess.keep)],
                        note=note,
                    )
                    asked.append(dict(question, important=True, must=True))
                    continue
                except (ai_draft.Rejected, ValueError):
                    pass  # Nothing to choose between: asked as any other.
            if item.get("changed"):
                old, new = item["changed"]
                question = ai_guess.question(
                    item["id"], item["text"],
                    [("drop", ("aiQFilterNew", dict(text=new[:120])), ai_guess.keep),
                     ("keep", ("aiQFilterOld", dict(text=old[:120])), item["keep"])],
                )
                asked.append(dict(question, important=True))
                continue
            kept, after, why, wider = None, calc, None, None
            every = item["text"][0] == "aiQKeepFilter" and ai_why.asks_all(
                setup.request, item["text"][1]["what"]
            )
            try:
                wider = item["keep"](graph)
            except ai_draft.Rejected:
                pass  # There is no place for it: keeping it is not offered.
            try:
                if wider is None:
                    pass
                elif calc.late:
                    kept = wider
                else:
                    after, wider = self.verify(wider, context)
                    if after.late or after.errors or not set(after.columns) <= set(calc.columns):
                        why = next(iter(after.errors.values()), None)
                    else:
                        kept = wider
            except (ai_draft.Rejected, ValueError) as exc:
                why = str(exc)
            note = None
            if every:
                self.every.append(item["text"][1]["what"])
                continue
            if wider is None:
                # Left out, and said: there is nothing to choose between.
                self.unput = True
                question = ai_guess.question(
                    item["id"], ("aiQKeepGone", item["text"][1]),
                    [("drop", ("aiQKeepNo", {}), ai_guess.keep)],
                    selected="drop", note=("aiQKeptNoPlace", {}),
                )
                asked.append(dict(question, important=True))
                continue
            if kept is not None and not calc.late:
                with_it, without = saved(kept, after), saved(graph, calc)
                note = ("aiQKeptNumbers", dict(
                    rows=with_it["rows"], totals=with_it["totals"],
                    other_rows=without["rows"], other_totals=without["totals"],
                ))
                options = dict(keep=ai_guess.keep, drop=item["drop"])
                graph, calc = kept, after
            elif kept is not None:
                options = dict(keep=ai_guess.keep, drop=item["drop"])
                graph = kept
            else:
                gone = [
                    n for c in setup.changes().values() for n in c["missing"]
                ] if setup.mode == "repair" else []
                said = ", ".join(gone) or translate_error(
                    privacy.diagnostic(why or "")[:200], setup.lang
                )
                without = None if calc.late else saved(graph, calc)
                note = ("aiQKeptStops" if gone else "aiQKeptCannot", dict(
                    why=said, rows=without["rows"] if without else "-",
                    totals=without["totals"] if without else "-",
                ))
                options = dict(keep=ai_guess.keep, drop=ai_guess.keep)
                self.kept_back[item["id"]] = (item["keep"], item["text"])
            question = ai_guess.question(
                item["id"], item["text"],
                [("keep", ("aiQKeepYes", {}), options["keep"]),
                 ("drop", ("aiQKeepNo", {}), options["drop"])],
                selected="keep", note=note,
            )
            asked.append(dict(question, important=True))
        return graph, calc, asked

    def offerable(self, graph, questions, context, turn=None):
        """Take away the options which cannot be calculated. `turn` where the
        caller has the turn already."""
        setup = self.setup
        tried, wrong = [], []
        for item in questions:
            if not item["id"].startswith(TRIED):
                continue
            for option, change in item["change"].items():
                if option == item["selected"]:
                    continue
                try:
                    other = change(graph)
                    if ai_draft.fingerprint(other) == ai_draft.fingerprint(graph):
                        continue
                    ai_draft.text_of(other, context)
                    tried.append((item, option, other))
                except Exception:
                    wrong.append((item, option))
        if tried:
            rule = setup.rule()
            with turn or flow_turn(self.check):
                found = ai_calc.probe(
                    [t[2] for t in tried], setup.root, setup.base,
                    pipeline.KEEP if rule is None else rule, setup.date,
                    setup.mode in ASKS_COLUMNS,
                )
            wrong += [(i, o) for (i, o, _), ok in zip(tried, found) if ok is False]
        for item, option in wrong:
            del item["change"][option]
            item["options"] = [o for o in item["options"] if o["id"] != option]

    def questions(self):
        found = [
            q for q in self.base[2] if q["id"] not in self.replaced
        ] + self.extra
        # Those where a total grows stand directly after those of the columns.
        grown = [q for q in found if q.get("important")]
        found = [q for q in found if not q.get("important")]
        at = max(
            (i + 1 for i, q in enumerate(found) if q["id"].startswith("columns:")),
            default=0,
        )
        return found[:at] + grown + found[at:]

    def weigh(self, graph, calc, questions, context, turn=None):
        """Mark a question of repeated keys where a total is larger than it
        would be with each row counted once, and say both."""
        for item in questions:
            join = item["id"].partition(":")[2]
            if not item["id"].startswith("repeat:") or calc.late:
                continue
            if item["selected"] != "all":
                continue
            left, right = graph[join]["inputs"]
            pairs = combine.pairs(graph[join]["key"])
            try:
                single, _ = ai_edit.insert_after(
                    graph, right,
                    dict(type="dedupe", key=list(pairs.values())),
                    f"once_{right}", [join],
                )
                with turn or flow_turn(self.check):
                    once = self.setup.calculation(single)
                if once.late or once.memory or once.errors:
                    continue
                said = grown_total(graph, calc, single, once)
            except (ai_draft.Rejected, ValueError, KeyError):
                continue
            if said:
                name, smaller, larger = said
                item["important"] = True
                key, words = item["note"]
                item["note"] = (
                    "aiQRepeatGrown",
                    dict(words, name=name, once=f"{smaller:,}", grown=f"{larger:,}"),
                )

    def rejoin(self, graph, calc, chosen):
        """After a source was swapped its joins are asked about again: the
        other file may repeat its keys."""
        swapped = {
            option.partition(":")[2]
            for key, (option, _) in chosen.items()
            if key.startswith("source:") and str(option).startswith("other:")
        }
        self.extra, self.replaced = [], set()
        for key, step in graph.items():
            if step["type"] != "join" or not swapped & set(step["inputs"]):
                continue
            found, _ = ai_guess.join_questions(graph, key, calc, self.setup.now)
            self.extra += found
            self.replaced |= {f"repeat:{key}", f"partner:{key}"}
        self.offerable(graph, self.extra, self.context, contextlib.nullcontext())
        self.weigh(graph, calc, self.extra, self.context, contextlib.nullcontext())

    def asked(self, graph, calc, context, fixed, added=()):
        setup = self.setup
        questions = fixed
        if setup.mode in ("create", "change_job"):
            columns = ai_guess.column_questions(graph, calc, added)
            questions = columns + ai_guess.questions(
                graph, setup.now, calc, setup.request, context, fixed
            )
        elif setup.mode == "change_step":
            graph, rename = ai_guess.rename_question(graph, setup.now, setup.step)
            questions = [
                *ai_guess.column_questions(graph, calc, added), *fixed,
                *ai_guess.source_questions(graph, setup.now, context),
                *ai_guess.which_questions(graph, setup.now, setup.request, context),
                *ai_guess.one_group(graph, setup.step, calc, setup.request),
                *rename,
            ]
        elif setup.mode == "repair":
            questions = fixed + column_question(setup, graph, context)
        return graph, calc, questions

    def plain_joins(self, graph):
        """by: {left: a, right: b}, where no side has columns of those two
        names and each has the column said for it, means by: {a: b}."""
        found = dict(graph)
        for key, step in graph.items():
            by, take = step.get("key"), step.get("take")
            sides = isinstance(by, dict) and set(by) == {"left", "right"}
            if step["type"] != "join" or not (sides or take):
                continue
            left, right = step["inputs"]
            needed = {left, right, *upstream(graph, left), *upstream(graph, right)}
            with flow_turn(self.check):
                calc = self.setup.calculation({k: graph[k] for k in needed})
            if left not in calc.data or right not in calc.data:
                continue
            lefts, rights = calc.data[left].column_names, calc.data[right].column_names
            # A column of the left which "take" names comes with the left.
            if take and (idle := [n for n in take if n in lefts and n not in rights]):
                found[key] = step = dict(step, take=[n for n in take if n not in idle])
            if not sides or {"left", "right"} & {*lefts, *rights}:
                continue
            if by["left"] in lefts and by["right"] in rights:
                found[key] = dict(step, key={by["left"]: by["right"]})
        return found

    def verify(self, graph, context):
        """Calculate a graph; a step which cannot be calculated refuses it."""
        setup = self.setup
        ai_draft.text_of(graph, context)
        with flow_turn(self.check):
            calc = setup.calculation(graph)
        self.check()
        if errors := ai_calc.failed(calc, setup.mode in ASKS_COLUMNS):
            found = [ai_draft.Rejected(e) for e in errors[:5]]
            raise several(found + join_advice(graph, calc, setup.sent_names()))
        return calc, graph

    def take_suggestions(self, text):
        setup = self.setup
        found = ai_draft.blocks(text, several=True)
        cards, reasons = list(self.good), []
        seen = [signature(c["graph"]) for c in cards]
        for number, block in enumerate(found[:3]):
            about = re.search(r"(?m)^#\s*about:\s*(.+)$", block)
            context = setup.context()
            try:
                graph, title = ai_draft.whole(block, context)
                graph = setup.real_names(graph)
                setup.keep_hidden_in_place(graph)
                graph = self.plain_joins(graph)
                graph, held = ai_tables.guard(graph, setup.now, setup.root)
                context.text = f"name: {json.dumps(title or default_title(setup), ensure_ascii=False)}\n"
                if not title or any(title == c["name"] for c in cards):
                    raise ai_draft.Rejected.why("aiWhyOwnName")
                calc, graph = self.verify(graph, context)
            except ai_draft.Rejected as exc:
                reasons.extend(
                    block_reason(number, r) for r in getattr(exc, "parts", [exc])
                )
                continue
            if (kind := signature(graph)) in seen:
                reasons.append(
                    block_reason(number, ai_draft.Rejected.why("aiWhySame"))
                )
                continue
            if len(cards) == 3 and not (self.joint and uses(dict(graph=graph), setup.sources)):
                break
            seen.append(kind)
            if len(cards) == 3:
                cards.pop()  # For the one which uses both files.
            said = ai_draft.clean_title(about[1], 160) if about else None
            shown, whole = title, ai_draft.clean_title(pipeline.parse(block).get("name"), 300)
            # A name in another script than the page's: the sentence says it.
            if said and foreign(title, setup.lang) and not foreign(said, setup.lang):
                shown, whole = ai_draft.clean_title(said, 60), said
            # What the draft would say of its numbers is found before the
            # card is shown.
            asked = held + ai_guess.questions(graph, {}, calc, "", context)
            self.weigh(graph, calc, asked, context)
            # The job is saved with the name its card shows.
            context.text = f"name: {json.dumps(shown, ensure_ascii=False)}\n"
            cards.append(dict(
                asked=asked, held=held, block=block,
                name=title, title=shown, full=whole if whole != shown else None,
                about=said,
                graph=graph, calc=calc, context=context,
            ))
        if not cards:
            raise several(reasons or [ai_draft.Rejected.why("aiWhyNoBlock")])
        self.cards, self.refused = cards, reasons

    # What the page sees

    def view(self, graph=None, calc=None, context=None, questions=True):
        setup = self.setup
        if graph is None:
            graph, calc = self.current
        context = context or self.context
        self.drawn = setup.lang
        asked = []
        for item in self.questions() if questions else ():
            now = self.counted.get(item["id"], {})
            if now is not None:
                asked.append({**item, **now})
        return draft_view(
            self, setup, context, graph, calc,
            asked, self.chosen if questions else {},
        )

    def recount(self, graph, calc, chosen):
        """The counts of the questions, of the draft as the choices leave it.
        Called with the turn held."""
        found = {}
        if calc.late:
            return found
        for item in self.questions():
            kind, _, key = item["id"].partition(":")
            picked = chosen.get(item["id"], (item["selected"], None))[0]
            if kind in ("filter", "dedupe"):
                note = None
                if key in graph:
                    above = graph[key]["inputs"][0]
                    if key in calc.data and above in calc.data:
                        left = len(calc.data[above]) - len(calc.data[key])
                        if left:
                            note = ("aiQFilterNote", dict(count=left))
                found[item["id"]] = dict(note=note)
            elif kind == "repeat" and key in graph:
                right = graph[key]["inputs"][1]
                lookup = right
                if graph[right]["type"] == "dedupe":
                    lookup = graph[right]["inputs"][0]
                if lookup not in calc.data:
                    continue
                columns = list(combine.pairs(graph[key]["key"]).values())
                count = ai_guess.repeated_keys(calc.data[lookup], columns)
                note = None
                if count:
                    words = dict(count=count, column=", ".join(columns))
                    again = dict(item, selected=picked, note=("aiQRepeatNote", words))
                    self.weigh(
                        graph, calc, [again], self.context, contextlib.nullcontext()
                    )
                    note = again["note"]
                found[item["id"]] = dict(note=note)
            elif kind == "partner" and key in graph:
                left, right = graph[key]["inputs"]
                if left not in calc.data or right not in calc.data:
                    continue
                mask, _ = integrity.unmatched(
                    calc.data[left], calc.data[right],
                    combine.pairs(graph[key]["key"]),
                )
                count = pc.sum(mask).as_py() or 0
                found[item["id"]] = self.still(
                    item, picked, count, ("aiQPartner", dict(count=count))
                )
            elif kind == "empty":
                load, _, name = key.partition(":")
                there, data = graph, calc
                if picked != "keep":  # The rows there were to drop.
                    others = {k: v for k, v in chosen.items() if k != item["id"]}
                    there = ai_guess.apply(self.base[0], self.questions(), others)
                    data = self.setup.calculation(there)
                if load not in there:
                    continue
                table = data.data.get(ai_guess.source_of(there, load))
                if table is None or name not in table.column_names:
                    continue
                count = table[name].null_count
                found[item["id"]] = self.still(
                    item, picked, count,
                    ("aiQEmpty", dict(count=count, column=name)),
                )
            elif kind == "table" and key in graph:
                table = graph[key]["table"]
                exists = calc.records.get(key, {}).get("new_table") is False
                found[item["id"]] = dict(
                    value=table,
                    note=("aiQTableExists", dict(table=table)) if exists else None,
                )
                if item["id"] in chosen:  # As it was typed.
                    del found[item["id"]]["value"]
            elif kind == "columns" and key in calc.columns:
                found[item["id"]] = dict(note=ai_guess.columns_note(calc.columns[key]))
        return found

    @staticmethod
    def still(item, picked, count, text):
        """A question of rows of which none are left is not asked, unless the
        person has answered it."""
        if not count and picked == item["selected"]:
            return None
        return dict(text=text)

    def shown(self):
        setup = self.setup
        lang = setup.lang
        found = dict(
            id=self.id, state=self.state, mode=self.mode, attempts=self.attempts,
            model=setup.model,
        )
        if self.state == "waiting":
            found.update(
                step=self.step,
                attempt=max(self.attempts, 1),
                received=self.received,
                elapsed=round(time.monotonic() - self.began, 1),
            )
        if self.said:
            key, words = self.said
            if "error" in words:
                words = dict(words, error=translate_error(str(words["error"]), lang))
            found["message"] = word(lang, key, **words)
        if self.connect:
            found["connect"] = True
        if self.gone and self.state in ("refused", "ready"):
            found["gone"] = self.gone
        if self.reasons:
            found["reasons"] = [r.said(lang, translate_error) for r in self.reasons]
        if self.sent:
            found["sent"] = list(self.sent)
        if self.suggest:
            found["suggest_sources"] = self.suggest
        if self.readings:
            found.update(kind="ask", readings=self.readings[lang])
        if self.state == "ready" and self.kind != "change":
            found["kind"] = self.kind
            found["answer" if self.kind == "same" else self.kind] = {
                k: v for k, v in self.said_answer[lang].items() if k != "kept"
            }
        if self.state == "ready" and self.kind in ("elsewhere", "same"):
            pass
        elif self.state == "ready":
            if self.kind == "change":
                found["kind"] = "change"
            if self.draft and self.current and (self.mode != "suggest" or self.picked is not None):
                found.update(
                    base=setup.base_id, number=self.number, receipt=self.receipt(lang),
                )
            if self.kind == "answer" and not self.current:
                pass
            elif self.mode == "suggest" and self.picked is None:
                views = [
                    draft_view(self, setup, c["context"], c["graph"], c["calc"], [], {})
                    for c in self.cards
                ]
                found["suggestions"] = [
                    dict(
                        n=i, title=c["title"], about=c["about"],
                        **({"full_title": c["full"]} if c["full"] else {}),
                        grouped=grouped(c["graph"], setup.lang),
                        keys=group_columns(c["graph"], view),
                        kinds=[c["graph"][k]["type"] for k in order_of(c["graph"])
                               if c["graph"][k]["type"] != "check"],
                        draft=view,
                        warnings=[*card_warnings(c["asked"], setup.lang), *view["notes"]],
                    )
                    for i, (c, view) in enumerate(zip(self.cards, views))
                ]
            else:
                if self.mode == "suggest":
                    found["mode"] = "create"
                found["draft"] = self.draft
                if self.odd:
                    found["why"] = self.why(lang)
        elif self.state != "waiting" and (why := self.why(lang)):
            found["why"] = why
            if any(b.get("kind") == "ask" for b in why.get("steps") or () if isinstance(b, dict)):
                found["kind"] = "ask"
        return found


def only_new_notes(graph, calc, lang, notes):
    """A step which reads new files only: the numbers are those of the new
    files, as a run says. Returns why there are none, where no file is new."""
    tables = [
        k for k, s in graph.items()
        if s["type"] == "load" and any(
            graph[a].get("only_new") and not graph[a].get("save_raw")
            for a in upstream(graph, k)
        )
    ]
    if not tables:
        return None
    if any(calc.records.get(k, {}).get("status") == "no_new_files" for k in tables):
        said = word(lang, "aiNoNewFiles")
        notes.append(said)
        return said
    if any(graph[a]["type"] == "aggregate" for k in tables for a in upstream(graph, k)):
        notes.append(word(lang, "tbNewAggregate"))
    return None


def card_warnings(asked, lang):
    """What a card has to say of its numbers, of the questions its draft asks."""
    found = []
    for item in asked:
        kind, chosen = item["id"].partition(":")[0], item["selected"]
        if kind == "held":
            found.append(rendered(item["text"], lang))
        elif kind == "repeat" and chosen == "all":
            found.append(rendered(item["note"], lang))
        elif kind == "partner" and chosen in ("inner", "right"):
            found.append(word(lang, "aiCardNoPartner", **item["text"][1]))
        elif item.get("important"):
            found.append(rendered(item["note"] or item["text"], lang))
    return found


def join_advice(graph, calc, sent):
    """How a join names its columns, where one could not be found."""
    found = []
    for key, error in calc.errors.items():
        step = graph.get(key, {})
        if step.get("type") != "join" or "Unknown key" not in error:
            continue
        left, right = step["inputs"]
        if left in calc.data and right in calc.data:
            found.append(ai_draft.Rejected.why(
                "aiWhyJoinBy", step=key,
                left=left, lefts=columns_said(calc.data[left], sent),
                right=right, rights=columns_said(calc.data[right], sent),
            ))
    return found


def columns_said(table, sent):
    return ", ".join(sent.get(n, n) for n in table.column_names[:30])


def same_result(setup, graph, calc, present=False):
    """Whether a draft leaves every table as the job leaves it today: the same
    tables, written the same way, with the same rules, columns and rows."""
    now, old = setup.now, setup.before
    if present:
        now, old = setup.present, setup.present_before
    if old is None or calc.skipped or old.skipped:
        return False
    bare = lambda g: {
        k: {n: v for n, v in s.items() if n not in ("x", "y", "name")}
        for k, s in g.items()
    }
    names = lambda g: {k: s.get("name") for k, s in g.items()}
    if bare(graph) == bare(now) and names(graph) != names(now):
        return False  # Names were all there was to change.

    def tables(g):
        found = {}
        for key, step in g.items():
            if step["type"] != "load":
                continue
            check = ai_calc.check_of(g, key)
            rules = bare(g)[check] if check else {}
            found[step["table"]] = (
                key,
                {k: v for k, v in step.items() if k not in ("inputs", "x", "y", "name")},
                {k: v for k, v in rules.items() if k != "inputs"},
            )
        return found

    new, was = tables(graph), tables(now)
    if set(new) != set(was):
        return False
    for table, (key, step, rules) in new.items():
        old_key, old_step, old_rules = was[table]
        if (step, rules) != (old_step, old_rules) or key in calc.errors:
            return False
        above, before = ai_calc.source_of(graph, key), ai_calc.source_of(now, old_key)
        if above not in calc.data or before not in old.data or old_key in old.errors:
            return False
        if not same_rows(old.data[before], calc.data[above]):
            return False
    return True


def same_rows(before, after):
    """In any order: a table keeps none."""
    if before.schema.names != after.schema.names or before.num_rows != after.num_rows:
        return False
    if [f.type for f in before.schema] != [f.type for f in after.schema]:
        return False
    order = [(name, "ascending") for name in before.schema.names]
    try:
        return before.sort_by(order).equals(after.sort_by(order))
    except Exception:  # A column which cannot be sorted: nothing is claimed.
        return False


def result_notes(setup, graph, calc, lang):
    """What can be seen in the result without knowing what was meant."""
    found = []
    for key, step in graph.items():
        if step["type"] != "load" or key in calc.errors:
            continue
        table = calc.data.get(ai_calc.source_of(graph, key))
        if table is None:
            continue
        if not table.num_rows:
            found.append(word(lang, "aiNoteEmpty", table=step["table"]))
            continue
        empty = [n for n in table.column_names if table[n].null_count == table.num_rows]
        if empty:
            found.append(word(
                lang, "aiNoteEmptyColumns",
                table=step["table"], columns=", ".join(empty[:6]),
            ))
    if setup.mode in ("create", "change_job"):
        for source in setup.sources:
            if source.origin == "chosen" and source.key not in graph:
                found.append(word(lang, "aiNoteUnused", name=source.shown()))
    if setup.mode == "change_job":
        for key, step in setup.present.items():
            if step["type"] != "load":
                continue
            if key not in graph:
                found.append(word(lang, "aiNoteTableGone", table=step["table"]))
            elif ai_draft.rules_of(setup.present, key) - ai_draft.rules_of(graph, key):
                found.append(word(lang, "aiNoteRuleGone", table=step["table"]))
    return found


# Columns whose sum says nothing.
NO_AMOUNT = re.compile(r"(?i)(^|_)id$|(^|_)(no|code)$|번호$|코드$|(?<=[a-z])Id$")


def grown_total(graph, calc, single, once):
    """(column, total counted once, total of the draft) of the first amount of a
    table which is larger in the draft."""
    for load, step in graph.items():
        if step["type"] != "load" or load not in single:
            continue
        drafted = ai_calc.table_target(graph, calc, load)["totals"]
        smaller = ai_calc.table_target(single, once, load)["totals"]
        for name, value in drafted.items():
            if NO_AMOUNT.search(name) or name not in smaller:
                continue
            a, b = Decimal(smaller[name]), Decimal(value)
            if abs(b) > abs(a):
                return name, a, b
    return None


def several(reasons):
    """One refusal for several reasons."""
    found = ai_draft.Rejected("\n".join(map(str, reasons)))
    found.parts = reasons
    return found


def foreign(text, lang):
    """Whether words are not in the script of the page."""
    return bool(re.search("[가-힣]", text)) != (lang == "ko")


def block_reason(number, reason):
    """The reason of one of the blocks of suggestions."""
    found = ai_draft.Rejected(f"Block {number + 1}: {reason}")
    found.block, found.inner = number, reason
    if reason.key:
        found.key, found.words = reason.key, reason.words
    return found


def default_title(setup):
    return setup.path.stem if setup.path else "job"


@contextmanager
def flow_turn(check):
    """One calculation of the editor at a time, as its previews."""
    while not flow._turn.acquire(timeout=0.05):
        check()
    try:
        yield
    finally:
        flow._turn.release()


def uses(card, sources):
    """Whether a suggestion reads all of the chosen files."""
    return all(s.key in card["graph"] for s in sources)


def signature(graph):
    """What a job does, apart from its names."""
    return sorted(
        json.dumps(
            {k: v for k, v in s.items()
             if k not in ("name", "inputs", "x", "y", "table", "mode")},
            sort_keys=True, default=str,
        )
        for s in graph.values()
    )


def aggregate_before(graph, load):
    """The aggregate whose groups the rows of a table still are, else None."""
    key = graph[load]["inputs"][0]
    while graph[key]["type"] in ("check", "filter", "dedupe", "join", "tidy"):
        key = graph[key]["inputs"][0]
    return graph[key] if graph[key]["type"] == "aggregate" else None


def groupings(step):
    """[(column of the result, what it groups by)] of an aggregate."""
    by = step.get("group_by") or []
    if isinstance(by, dict):
        return [(str(k), str(v)) for k, v in by.items()]
    found = []
    for part in ai_draft.parts_of(by) if isinstance(by, str) else map(str, by):
        if not part:
            continue
        name = part
        if ai_draft.PLAIN.fullmatch(part):
            name = part[1:-1] if part.startswith('"') else part.lower()
        found.append((name, part))
    return found


def said_group(expression, lang):
    """A column by day, week, month, quarter or year in words; any other
    expression as it is written."""
    if match := ai_draft.DATE_GROUP.fullmatch(expression.strip()):
        unit = (match[1] or FORMAT_UNIT.get(match[4], "")).lower()
        column = (match[2] or match[3]).strip()
        if unit in UNIT_WORDS and ai_draft.PLAIN.fullmatch(column):
            return word(lang, UNIT_WORDS[unit], column=column.strip('"'))
    return expression


def grouped(graph, lang):
    """By which columns each table of a draft is grouped, so that a person sees
    it beside what its name says. Nothing is said where a query or a union
    stands in the way."""
    found = []
    tables = [k for k, s in graph.items() if s["type"] == "load"]
    for load in tables:
        step = aggregate_before(graph, load)
        if step is None:
            continue
        by = ", ".join(said_group(e, lang) for _, e in groupings(step))
        said = word(lang, "aiGroupedBy", columns=by) if by else word(lang, "aiGroupedAll")
        found.append(f"{graph[load]['table']}: {said}" if len(tables) > 1 else said)
    return " · ".join(found) or None


def group_columns(graph, view):
    """The columns of the first table of a card which name its groups."""
    if not view["targets"]:
        return []
    target = view["targets"][0]
    load = next(
        (k for k, s in graph.items()
         if s["type"] == "load" and s["table"] == target["table"]), None,
    )
    step = load and aggregate_before(graph, load)
    have = {c["name"].lower(): c["name"] for c in target["columns"]}
    return [have[n.lower()] for n, _ in groupings(step or {}) if n.lower() in have]


def order_of(graph):
    try:
        return engine.order(graph)
    except ValueError:
        return list(graph)


def suggestions_of_data(setup, wanted):
    """Project files whose columns could fit what is missing: found by code."""
    if setup.offered:
        return []
    words = " ".join([setup.request, *wanted]).casefold()
    have = {n.casefold() for s in setup.sources for n, _ in s.columns or ()}
    found = []
    with connections.project(setup.root):
        used = [s.step for s in setup.sources]
        for step, schema in ai_sources.offered(setup.root, setup.base, used):
            name = ai_sources.stem(step).casefold()
            score = 3 * (name in words) + sum(
                len(c) > 2 and c.casefold() in words and c.casefold() not in have
                for c in schema.names
            )
            if score:
                source = ai_sources.Source("", step, "offered")
                found.append((score, source.label()))
    return [label for _, label in sorted(found, key=lambda f: -f[0])][:5]


def family(kind):
    if pa.types.is_integer(kind) or pa.types.is_floating(kind) or pa.types.is_decimal(kind):
        return "number"
    if pa.types.is_timestamp(kind) or pa.types.is_date(kind):
        return "time"
    return str(kind)


def keys_read(graph):
    """The columns which the steps read to tell rows or groups apart."""
    found = set()
    for step in graph.values():
        values = [step.get("key"), step.get("replace_by"), step.get("unique")]
        if step["type"] == "aggregate":
            grouped = step.get("group_by") or []
            values.append(
                list(grouped) if isinstance(grouped, dict)
                else [g.strip().strip('"') for g in str(grouped).split(",")]
                if isinstance(grouped, str) else grouped
            )
        for value in values:
            if isinstance(value, dict):
                found.update([*value, *value.values()])
            else:
                found.update(value if isinstance(value, list) else [value])
    return found


def could_be(setup, key, source, missing, new, other, graph):
    """Whether another new column can stand for the one which is gone."""
    now = setup.before.data[key].schema
    old = source["old"]
    was = old.field(missing).type if old is not None else now.field(new).type
    if not stands_for(setup, missing, other):
        return False
    if family(now.field(other).type) != family(was):
        return False
    if missing in keys_read(setup.now):
        return True
    # An amount or a text is no key or group, nor a number of a row.
    return other not in keys_read(graph) | keys_read(setup.now) and not (
        NO_AMOUNT.search(other) and not NO_AMOUNT.search(missing)
    )


def column_question(setup, graph, context):
    """Repair: is the new column the same one?"""
    text = ai_draft.text_of(graph, context)
    before = ai_draft.text_of(setup.now, context)
    changes = setup.changes()
    asked = []
    for missing, new in ai_repair.used_instead(changes, before, text).items():
        key, source = next(
            (k, c) for k, c in changes.items() if missing in c["missing"]
        )
        options = [("yes", ("aiQColumnYes", {}), ai_guess.keep)]
        # Any column of the new file which fits, so that "yes" is not the only answer.
        for other in setup.before.data[key].schema.names:
            if other != new and could_be(setup, key, source, missing, new, other, graph):
                options.append((
                    f"column:{other}", ("aiQColumnOther", dict(column=other)),
                    (lambda a, b: lambda g: ai_edit.rename_column(g, a, b))(new, other),
                ))
        if len(options) == 1:
            options.append(("no", ("aiQColumnNo", {}), ai_guess.keep))
        item = ai_guess.question(
            f"column:{missing}", ("aiQColumn", dict(old=missing, new=new)),
            # Several could be it: the person says, none is chosen for them.
            options[:9], selected=None if len(options) > 1 and options[1][0] != "no" else "yes",
        )
        for option in item["options"]:
            if option["id"] == "no":
                option["action"] = f"look:{key}"
        asked.append(item)
    return asked


def evidence(job, setup, context, graph, calc):
    lang = setup.lang
    step, error = setup.broken()
    load = None
    if step:
        load = next(
            (k for k, s in setup.now.items()
             if s["type"] == "load" and step in upstream(setup.now, k)), None,
        )
    changes = setup.changes()
    before = ai_draft.text_of(setup.now, context)
    after = ai_draft.text_of(graph, context)
    found = dict(
        kind="none",
        failed=dict(
            step=step,
            error=translate_error(error, lang),
            table=setup.now[load]["table"] if load else None,
        ),
        columns=dict(
            missing=[n for c in changes.values() for n in c["missing"]],
            new=[n for c in changes.values() for n in c["new"]],
        ),
        pairs=[],
        message=None,
    )
    # The person may have chosen a column which the file had before.
    mapping = ai_repair.used_instead(
        {k: dict(c, new=setup.before.data[k].schema.names) if k in setup.before.data else c
         for k, c in changes.items()}, before, after,
    )
    doubts = []
    for source, change in changes.items():
        for missing in change["missing"]:
            if missing not in mapping:
                continue
            pairs = ai_repair.row_pair(
                setup.root, setup.base, setup.now, setup.before, source, missing,
                change["new"],
            )
            if mapping[missing] in pairs:
                pair = pairs.pop(mapping[missing])
                doubts += doubts_of(pair, pairs.values())
                found["pairs"].append(pair)
                found["kind"] = "rows"
    if not found["pairs"] and changes:
        found["pairs"] = ai_repair.result_pairs(
            setup.root, graph, calc, list(mapping.values())
        )
        if found["pairs"]:
            found["kind"] = "result"
    if found["kind"] == "none":
        found["message"] = word(lang, "aiEvidenceNone")
    else:
        # Rows or groups, not values: several columns are of the same ones.
        total = max(p["compared"] for p in found["pairs"])
        differ = max(p["compared"] - p["equal"] for p in found["pairs"])
        key = "aiEvidenceRows" if found["kind"] == "rows" else "aiEvidenceResult"
        same = "aiEvidenceSome" if differ else "aiEvidenceAll"
        if total < FEW or any(p.get("filled", FEW) < FEW for p in found["pairs"]):
            doubts.append(("aiEvidenceFew", {}))
        found["message"] = " ".join((
            word(lang, key, count=total),
            word(lang, same, count=differ),
            *(word(lang, k, **words) for k, words in doubts),
        ))
    for pair in found["pairs"]:
        pair.pop("values", None)
        pair.pop("filled", None)
    return found


def doubts_of(pair, others):
    """What a comparison of rows does not prove."""
    doubts = []
    share = lambda p: p["equal"] / p["compared"]
    for other in sorted(others, key=share, reverse=True)[:1]:
        if other["equal"] and share(other) > share(pair):
            doubts.append((
                "aiEvidenceBetter",
                dict(column=other["new"], count=other["equal"], total=other["compared"]),
            ))
        elif pair["equal"] and share(other) == share(pair):
            doubts.append(("aiEvidenceAlike", dict(column=other["new"])))
    if pair["equal"] and pair["values"] == 1 and pair["compared"] > 1:
        doubts.append(("aiEvidenceOneValue", {}))
    return doubts


def upstream(graph, key):
    found, todo = set(), [key]
    while todo:
        for dep in graph[todo.pop()].get("inputs", ()):
            if dep in graph and dep not in found:
                found.add(dep)
                todo.append(dep)
    return found


def which_table(question, graph):
    """With more than one table a question of one of them says which."""
    kind, _, key = question["id"].partition(":")
    load = key.partition(":")[0]
    tables = [s["table"] for s in graph.values() if s["type"] == "load"]
    if kind in ("mode", "table", "empty", "columns", "keep") and len(tables) > 1:
        table = graph.get(load, {}).get("table")
        if table and table not in question["text"]:
            question["text"] = f"{table}: {question['text']}"
    return question


def shown_question(item, chosen, lang):
    picked = chosen.get(item["id"])
    said = item.get("said", {}).get(picked[0] if picked else item["selected"])
    options = []
    for option in item["options"]:
        options.append(dict(option, label=rendered(option["label"], lang)))
    return dict(
        id=item["id"],
        kind=item["kind"],
        text=rendered(said or item["text"], lang),
        note=rendered(item["note"], lang) if item["note"] else None,
        selected=picked[0] if picked and item["kind"] == "choice" else item["selected"],
        value=(picked[1] if picked and item["kind"] == "text" else item["value"]),
        options=options,
        # A wrong answer here makes the numbers or the table wrong.
        important=item.get("important", False) or item["id"].startswith("columns:"),
        **({"must": True} if item.get("must") else {}),
    )


def browser_steps(graph):
    from .server import browser_result

    return browser_result(dict(steps={k: dict(v) for k, v in graph.items()}))["steps"]


def saved(graph, calc):
    """The rows and totals which a run of ``graph`` would save, to be said."""
    load = next((k for k, s in graph.items() if s["type"] == "load"), None)
    return ai_gone.numbers(graph, calc, ai_calc.source_of(graph, load) if load else None)


def stays_back(job):
    """Whether something is put back at Apply which stops a run."""
    return any(job.chosen.get(n, ("keep",))[0] != "drop" for n in job.kept_back)


def comparison(job, setup, context, graph, calc):
    """For a repair: its evidence, and the question which stands between Apply
    and a run where stored values would change or cannot be compared."""
    if setup.mode != "repair":
        return None, None
    found = evidence(job, setup, context, graph, calc)
    differ = max((p["compared"] - p["equal"] for p in found["pairs"]), default=0)
    catalog = preview.readonly(setup.root)
    stored = any(
        ai_tables.rows(catalog, s["table"]) for s in graph.values() if s["type"] == "load"
    )
    if not stored or found["kind"] != "none" and not differ:
        return found, None
    text = ("aiQDiffers", dict(count=differ)) if differ else ("aiQNotCompared", {})
    asked = ai_guess.question(
        "differs", text,
        [("no", ("aiQDiffersNo", {}), ai_guess.keep),
         ("yes", ("aiQDiffersYes", {}), ai_guess.keep)],
        selected="no",
    )
    return found, dict(asked, important=True)


def unemptied(job, setup, graph, calc):
    """What ``ai_tables.lost`` says and the person has not said to empty."""
    return {
        load: what for load, what in ai_tables.lost(graph, calc, setup.root).items()
        if job.chosen.get(f"emptied:{load}", ("",))[0] != "empty"
        and job.chosen.get(f"where:{load}", ("",))[0] != "replace"
        and job.chosen.get(f"left:{load}", ("",))[0] != "replace"
    }


def draft_view(job, setup, context, graph, calc, questions, chosen):
    lang = setup.lang
    after = ai_draft.text_of(graph, context)
    now = setup.present
    before = ai_draft.text_of(now, context) if now else ""
    changes = ai_draft.differences(before or None, after, graph, now)
    old = setup.present_before
    nodes = ai_calc.node_states(graph, calc)
    for key, node in nodes.items():
        if old and key in now:
            found = ai_calc.node_states(now, old).get(key, {})
            node["before_rows"] = found.get("rows")
        if "error" in node:
            node["error"] = translate_error(node["error"], lang)
    targets, notes = [], []
    for key, step in graph.items():
        if step["type"] != "load":
            continue
        target = ai_calc.table_target(graph, calc, key)
        was = None
        if old and key in now:
            was = ai_calc.table_target(now, old, key)
        if was and was["rows"] is not None:
            target["before_totals"] = was["totals"]
            target["new_columns"] = [
                c["name"] for c in target["columns"]
                if c["name"] not in {o["name"] for o in was["columns"]}
            ]
        if target["error"]:
            target["error"] = translate_error(target["error"], lang)
        if target["error"] and key not in calc.columns:
            notes.append(word(lang, "aiNoteData", table=step["table"]))
        if target["new_table"] is False and (key not in now):
            notes.append(word(lang, "aiNoteExists", table=step["table"]))
        if any(not c["ok"] for c in target["checks"]):
            notes.append(word(lang, "aiNoteCheck", table=step["table"]))
        targets.append(target)
    for key in ai_guess.touched(graph, now):
        step = graph[key]
        if step["type"] == "sql" and ai_guess.may_drop_rows(step["query"]):
            name = ai_guess.shown_name(graph, key)
            notes.append(word(lang, "aiNoteSqlRows", step=name, condition=step["query"][:300]))
    read = lambda found: {k for s in found.values() for k in s.get("inputs", ())}
    # A step of the job which the draft leaves with no reader stays, and is said.
    if left := [ai_guess.shown_name(graph, k) for k in graph
                if k in now and k in read(now) - read(graph)]:
        notes.append(word(lang, "aiNoteNoReader", steps=", ".join(left[:5])))
    for what in getattr(job, "every", ()) if questions is not None else ():
        notes.append(word(lang, "aiNoteAllValues", what=what))
    for key, words in job.lost if questions is not None else ():
        said = word(lang, key, **words)
        notes.append(word(lang, "aiNoteRemoved", what=said))
    tables = None
    for key, step in graph.items():
        if step["type"] != "load" or not any(
            graph[k]["type"] == "python" or "code" in graph[k]
            for k in upstream(graph, key)
        ):
            continue
        tables = tables or preview.readonly(setup.root)
        if tables and tables.table_exists(step["table"]):
            notes.append(word(lang, "aiNotePython", table=step["table"]))
    nothing_new = only_new_notes(graph, calc, lang, notes)
    if setup.left_out:
        notes.append(word(lang, "aiNoteUnread", names=", ".join(list(dict.fromkeys(setup.left_out))[:6])))
    if job.unkept and questions is not None:
        notes.append(word(lang, "aiNoteNotKept", what=", ".join(job.unkept)))
    for key in graph:
        source = context.known.get(key)
        if source is not None and source.neutral:
            notes.append(word(lang, "aiNoteHeader", name=source.shown()))
    if calc.late:
        notes.append(word(lang, "aiNoteLate" if calc.late == "time" else "aiNoteLarge"))
    for key, rows in ai_late.endless(graph, {
        s.key: s.table for s in (*setup.sources, *setup.offered) if s.table is not None
    }):
        notes.append(word(lang, "aiNoteCross", name=key, rows=f"{rows:,}"))
    if calc.skipped:
        notes.append(word(lang, "aiNoteNotRun"))
    undecided = any(
        (q.get("must") or q["id"].startswith("keep:"))
        and not q["selected"] and q["id"] not in chosen
        for q in questions or ()
    ) if questions is not None else False
    unchanged = (
        not undecided and setup.mode in CHANGES
        and same_result(setup, graph, calc, present=True)
    )
    if unchanged:
        notes.insert(0, word(lang, "aiNoteUnchanged"))
    notes[:0] = [word(lang, key, **said) for key, said in [*job.said_first, *job.mended]]
    notes += result_notes(setup, graph, calc, lang)
    stays = unemptied(job, setup, graph, calc)
    proof, differs = comparison(job, setup, context, graph, calc)
    if stays or stays_back(job):
        differs = None  # The run stops: there is nothing to run again yet.
    questions = [*(questions or ()), *([differs] if differs else [])]
    # A column taken in place of a lost one is a guess: never run at once.
    guess = guessed(job, setup, context, graph)
    # The tables which change stand first.
    counted = ai_receipt.counted(graph, calc, now, old, job.stored)
    order = [t["name"] for t in counted]
    # A table which would hold less than it does is looked at first.
    fewer = any(ai_receipt.holds_less(t) for t in counted)
    targets.sort(key=lambda t: order.index(t["table"]) if t["table"] in order else len(order))
    # One press applies and runs only where nothing is left to look at.
    rerun = (
        setup.mode == "repair" and not calc.late and not stays and not stays_back(job)
        and not guess and not fewer
        and (not differs or chosen.get("differs", ("no",))[0] == "yes")
        and all(q["selected"] or q["id"] in chosen for q in questions if q["kind"] == "choice")
    )
    for key, what in stays.items():
        if not any(q["id"] == f"emptied:{key}" for q in questions or ()):
            notes.append(word(
                lang, "aiNoteEmptied", table=what["table"],
                columns=", ".join(what["columns"][:6]),
            ))
    difference = None
    if setup.mode == "change_step" and old and setup.step in now:
        key = setup.step
        node = graph.get(key, {})
        look = ai_calc.source_of(graph, key) if node.get("type") == "load" else key
        if node.get("type") != "check" and look in calc.data and look in old.data:
            difference = dict(
                key=key, **ai_calc.step_difference(old.data[look], calc.data[look])
            )
    return dict(
        name=name_of(after),
        steps=browser_steps(graph),
        order=order_of(graph),
        changes=changes,
        yaml_before=shown_yaml(before),
        yaml_after=shown_yaml(after),
        nodes=nodes,
        targets=targets,
        step_diff=difference,
        questions=[
            which_table(shown_question(q, chosen, lang), graph) for q in questions
        ],
        notes=notes,
        **({"no_result": nothing_new} if nothing_new else {}),
        # A write which is held, or one which was chosen: not by Enter.
        rerun=rerun,
        careful=bool(calc.late) or bool(stays) or stays_back(job) or bool(guess)
        or getattr(job, "unput", False) or fewer
        or any(q["id"].startswith(("held:", "left:")) for q in questions or ())
        or undecided
        or bool(ai_tables.guard(graph, now, setup.root)[1]),
        not_calculated=calc.late,
        unchanged=unchanged,
        evidence=proof,
    )


# Sums and averages in SQL of one column.
ADDS = r"(?i)\b(?:sum|avg|mean|median)\s*\([^()]*(?<!\w)\"?{}(?!\w)"


def stands_for(setup, missing, other, graph=None):
    """Whether the column ``other`` may be read where ``missing`` was. Judged
    from the data: numbers of rows and keys are never read in place of what may
    be an amount, whatever they are called."""
    keys = keys_read(setup.now)
    if ai_about.ID_NAME.search(missing) or missing in keys:
        return True
    if ai_about.ID_NAME.search(other) or other in keys | keys_read(graph or {}):
        return False
    if setup.before is None:
        return True
    holding = [
        table for key, table in setup.before.data.items()
        if key in setup.now and not setup.now[key].get("inputs") and other in table.column_names
    ]
    if any(ai_sums.counts(table, other) for table in holding):
        return False
    # A key elsewhere: it names the rows of another of the job's sources.
    return not (len(holding) > 1 and any(ai_repair.unique_in(t, other) for t in holding))


def fits(setup, key, change, missing, other):
    """Whether a new column is of the kind of the lost one, where known."""
    old = change.get("old")
    now = setup.before.data[key].schema
    if old is None or missing not in old.names:
        return True
    return family(old.field(missing).type) == family(now.field(other).type)


def guessed(job, setup, context, graph):
    """The columns which a draft reads in place of lost or misspelled ones."""
    found = [words["new"] for key, words in job.said_first if key == "aiNearUsed"]
    changes = setup.gone_columns()
    if changes:
        said = lambda name, text: re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)
        before = ai_draft.text_of(setup.present, context)
        after = ai_draft.text_of(graph, context)
        found += [
            n for c in changes.values() for n in c["new"]
            if said(n, after) and not said(n, before)
        ]
    return list(dict.fromkeys(found))


def refuse_row_numbers(job, setup, context, graph):
    """Refuse a draft which adds up row numbers where a lost amount stood."""
    changes = setup.gone_columns()
    gone = [n for c in changes.values() for n in c["missing"]]
    keys = keys_read(setup.now)
    gone = [n for n in gone if not (ai_about.ID_NAME.search(n) or n in keys)]
    if not gone:
        return
    for name in guessed(job, setup, context, graph):
        if stands_for(setup, gone[0], name):
            continue
        for step in graph.values():
            text = []
            if step["type"] == "aggregate":
                text = list(ai_edit.metric_lines(step.get("metrics") or {}).values())
            elif step["type"] == "sql":
                text = [step.get("query", "")]
            renamed = step["type"] == "tidy" and any(
                n in gone and spec.get("from") == name
                for n, spec in (step.get("columns") or {}).items()
            )
            if renamed or any(re.search(ADDS.format(re.escape(name)), str(t)) for t in text):
                raise ai_draft.Rejected.why("aiWhyIdColumn", name=name)


def step_name(graph, key):
    step = graph.get(key) if key else None
    return (step.get("name") or step.get("table") or key) if step else key


def last_run(root, job):
    """The newest run of a job: its id, status and steps."""
    if not job or not (root / ".icebrewer" / "jobs.db").exists():
        return None
    with jobs.database(root) as db:
        row = db.execute(
            "SELECT run_id AS id, status, steps FROM runs WHERE job=? ORDER BY rowid DESC LIMIT 1",
            (job,),
        ).fetchone()
    if not row:
        return None
    return dict(id=row["id"], status=row["status"], steps=json.loads(row["steps"] or "{}"))


def since_success(root, job, run):
    """What changed since the last run which succeeded, where that is kept."""
    if not run or run["status"] == "success":
        return None
    try:
        from . import last_good
    except ImportError:
        return None
    try:
        return last_good.since_success(root, job, run["id"])
    except (OSError, ValueError, KeyError):
        return None


def shown_yaml(text):
    if not text:
        return ""
    from .yaml_view import shown

    return shown(text)[0]


def name_of(text):
    try:
        return pipeline.parse(text).get("name")
    except ValueError:
        return None


# The calls of a page.


def asking():
    """The account id of who asks, None without sign-in."""
    person = access.person()
    return person and person.id


def not_started(root, body, key, words):
    """A request which was refused before it ran is one of the last ones too."""
    try:
        path, _, _ = job_of(root, body)
        if key not in ai_why.ENDS or key == "aiJobBusy":
            return
        ai_history.add(
            root, ai_choices.job_key(root, path),
            request=str(body.get("request") or body.get("text") or "")[:REQUEST],
            mode=body.get("mode"), model="", state="failed",
            reason={l: ai_why.explain(l, key, words)["what"] for l in ("ko", "en")},
            owner=asking(),
        )
    except (ValueError, KeyError, State):
        pass


def refusal(state, key, words, lang):
    found = dict(state=state, message=word(lang, key, **words))
    if key in ai_why.ENDS:
        found["why"] = ai_why.explain(lang, key, words)
    return found


def history(root, body, lang):
    path, _, _ = job_of(root, body)
    key = ai_choices.job_key(root, path)
    if body.get("clear") is True:
        ai_history.clear(root, key, access.person())
    return dict(items=ai_history.items(root, key, lang, access.person()))


def request(root, action, body, lang):
    try:
        with connections.project(root):
            name = action.removeprefix("ai_job_").removeprefix("api/ai/")
            return _CALLS[name](root, body, lang)
    except State as end:
        if action == "ai_job_start":
            not_started(root, body, end.key, end.words)
        return refusal(end.state, end.key, end.words, lang)
    except ai_sources.Refused as exc:
        if action == "ai_job_start":
            not_started(root, body, exc.key, exc.words)
        return dict(refusal("failed", exc.key, exc.words, lang), error=word(lang, exc.key, **exc.words))
    except memory.LimitExceeded:
        return dict(refusal("failed", "aiJobMemory", {}, lang), error=word(lang, "aiJobMemory"))


def sources(root, body, lang):
    _, base, _ = job_of(root, body)
    files, tables = [], []
    with memory.monitor(root):
        for path in ai_sources.project_data(root, base)[:FILES_LISTED]:
            relative = Path(os.path.relpath(path, base)).as_posix()
            item = dict(path=relative, rows=None, columns=[], more_columns=0)
            try:
                if path.stat().st_size <= ai_sources.SMALL:
                    table = ai_sources.read_file_rows(base, relative)
                    item.update(
                        rows=len(table),
                        columns=table.column_names[: ai_sources.COLUMNS],
                        more_columns=max(0, table.num_columns - ai_sources.COLUMNS),
                    )
            except memory.LimitExceeded:
                raise
            except Exception:
                item["unreadable"] = True  # Chosen, it says what is wrong with it.
            files.append(item)
        files.sort(key=lambda f: "unreadable" in f)  # A page takes the first.
        try:
            cat = preview.readonly(root)
            for name in ai_sources.table_names(cat, FILES_LISTED):
                table = cat.load_table(name)
                snap = table.current_snapshot()
                rows = int(snap.summary.get("total-records") or 0) if snap else 0
                names = table.schema().as_arrow().names
                tables.append(dict(
                    table=name, rows=rows, columns=names[: ai_sources.COLUMNS]
                ))
        except memory.LimitExceeded:
            raise
        except Exception:
            pass
    saved = connections.config(root)["items"]
    models = []
    for name, item in saved.items():
        if item.get("kind") == "ai":
            models.append(dict(name=name, **model_said(item)))
    databases = sorted(
        {*database.connections(),
         *(k for k, v in saved.items() if v.get("kind") in connections.DB)}
    )
    chosen = connections.config(root).get("ai")
    if os.environ.get("ICEBREWER_AI_URL"):
        try:
            chosen = "environment"
            models.insert(0, dict(name=chosen, **model_said(answers.chosen(root))))
        except ValueError:
            chosen = None
    return dict(
        folder=base.name,
        files=files,
        tables=tables,
        databases=databases,
        limit=ai_sources.CHOSEN,
        connections=models,
        connection=chosen,
    )


def showing(root, body, lang):
    """"보낼 내용 보기": the text which a start with this body would send."""
    if body.get("connection") == "environment":
        body = dict(body, connection=None)
    setup = Setup(root, body, lang)
    job = ai_choices.job_key(setup.root, setup.path)
    if isinstance(body.get("keep"), dict):
        # Chosen in the dialog: kept, and the text is the one with it.
        ai_choices.change(setup.root, job, body["keep"])
    with memory.monitor(root, job=True):
        messages = setup.prepare()
    return dict(
        names_only=ai_choices.load(setup.root, job)["names_only"],
        sources=[ai_choices.shown(s) for s in setup.sources],
        text=ai_prompt.shown(messages),
        messages=messages,
        digest=digest(messages),
        model=setup.model,
        hidden=sorted({n for s in (*setup.sources, *setup.offered) for n in s.private}),
        left_out=list(dict.fromkeys(setup.left_out)),
        note=word(lang, "aiPreviewGuess"),
        also=[s.label() for s in setup.offered],
    )


def start(root, body, lang):
    if body.get("connection") == "environment":
        body = dict(body, connection=None)
    setup = Setup(root, body, lang)
    if setup.as_ == "why":  # No model is asked, so no line is waited in.
        job = Job(setup, None)
        with _lock:
            forget_old()
            _jobs[job.id] = job
        with memory.monitor(root, job=True):
            job.work(None)
        return job.shown()
    fd = take_line()
    if fd is None:
        raise State("busy", "aiJobBusy")
    try:
        job = Job(setup, body.get("expect"))
        with _lock:
            forget_old()
            _jobs[job.id] = job
        context = contextvars.copy_context()
        threading.Thread(
            target=context.run, args=(job.work, fd), daemon=True
        ).start()
    except BaseException:
        leave_line(fd)
        raise
    threading.Thread(target=watch, args=(job,), daemon=True).start()
    return job.shown()


def watch(job):
    """A page which was closed does not keep a shared server busy."""
    while job.state == "waiting":
        time.sleep(1)
        if time.monotonic() - job.polled > ABANDONED:
            job.cancel()


def forget_old():
    now = time.monotonic()
    for key, job in list(_jobs.items()):
        if job.ended and now - job.ended > KEPT_SECONDS:
            del _jobs[key]
    finished = [k for k, j in _jobs.items() if j.ended]
    while len(_jobs) >= KEPT and finished:
        del _jobs[finished.pop(0)]
    held = sum(_jobs[k].rows_held() for k in finished)
    while held > KEPT_BYTES and len(finished) > 1:
        held -= _jobs.pop(finished.pop(0)).rows_held()


def owner():
    person = access.person()
    return person and person.id


def found(body):
    with _lock:
        job = _jobs.get(str(body.get("id")))
    # To another person it is not there, even with its ID.
    if job is None or job.owner != owner():
        raise State("gone", "aiJobGone")
    job.polled = time.monotonic()
    return job


def poll(root, body, lang):
    job = found(body)
    job.setup.lang = lang
    if job.state == "ready" and job.draft and job.drawn != lang:
        with job.busy, memory.monitor(root, job=True):
            job.draft = job.view()
    return job.shown()


def cancel(root, body, lang):
    job = found(body)
    if job.state == "waiting":
        job.cancel()
        # The line is left when the thread ends, at once for a closed socket.
        for _ in range(100):
            if job.state != "waiting":
                break
            time.sleep(0.02)
        return dict(state="cancelled", message=word(lang, "aiJobCancelled"))
    return job.shown()


def drop(root, body, lang):
    with _lock:
        job = _jobs.get(str(body.get("id")))
        if job and job.owner == owner():
            del _jobs[job.id]
        else:
            job = None
    if job:
        job.cancel()
    return {}


def ready(body):
    job = found(body)
    if job.state != "ready":
        raise State("gone", "aiJobNoDraft")
    return job


def pick(root, body, lang):
    job = ready(body)
    job.setup.lang = lang
    with job.busy:
        if job.mode != "suggest":
            raise State("gone", "aiJobNoDraft")
        number = body.get("n")
        if number is None:
            job.picked = None
            return job.shown()
        if type(number) is not int or not 0 <= number < len(job.cards):
            raise State("gone", "aiJobNoDraft")
        card = job.cards[number]
        context = card["context"]
        with memory.monitor(root, job=True):
            asked = ai_guess.questions(
                card["graph"], {}, card["calc"], "", context
            )
            job.context = context
            job.extra, job.replaced = [], set()
            asked = [
                dict(q, options=list(q["options"]), change=dict(q["change"]))
                for q in card["held"]
            ] + asked
            if not card["calc"].late:
                job.offerable(card["graph"], asked, context)
                job.weigh(card["graph"], card["calc"], asked, context)
            asked += ai_tables.emptied(card["graph"], card["calc"], job.setup.root)
            job.base, job.counted = (card["graph"], card["calc"], asked), {}
            job.chosen = {}
            job.current = (card["graph"], card["calc"])
            job.draft = job.view()
        job.picked = number
        job.reply = card.get("block")
        job.keep_replay()
    return job.shown()


def choose(root, body, lang):
    job = ready(body)
    setup = job.setup
    setup.lang = lang
    with job.busy:
        if job.draft is None or (job.mode == "suggest" and job.picked is None):
            raise State("gone", "aiJobNoDraft")
        if body.get("question") == "differs" and body.get("choice") in ("no", "yes"):
            job.chosen = dict(job.chosen, differs=(body["choice"], None))
            with memory.monitor(root, job=True):
                job.draft = job.view()
            return job.shown()
        base, base_calc, _ = job.base
        asked = job.questions()
        item = next((q for q in asked if q["id"] == body.get("question")), None)
        if item is None:
            return dict(error=word(lang, "aiJobNoQuestion"))
        if item["kind"] == "text":
            value = body.get("value")
            if not isinstance(value, str) or not value.strip() or len(value) > 200:
                return dict(error=word(lang, "aiJobBadValue"))
            choice = (None, value.strip())
        else:
            option = body.get("choice")
            if option not in item["change"]:
                return dict(error=word(lang, "aiJobBadValue"))
            choice = (option, None)
        # An answer about the difference was for the draft as it was.
        chosen = {k: v for k, v in job.chosen.items() if k != "differs"}
        chosen[item["id"]] = choice
        source = item["id"].startswith("source:")
        if source:
            # What was answered of the joins of the other source goes.
            chosen = {
                k: v for k, v in chosen.items()
                if not k.startswith(("repeat:", "partner:"))
            }
        previous = (job.chosen, job.current, job.draft, job.extra, job.replaced,
                    job.counted)
        try:
            if source:
                asked = job.base[2]
            graph = ai_guess.apply(base, asked, {
                **{k: (o, None) for k, o in job.unsaid.items()}, **chosen,
            })
            with memory.monitor(root, job=True), flow_turn(lambda: None):
                if ai_draft.fingerprint(graph) == ai_draft.fingerprint(base):
                    calc = base_calc
                else:
                    ai_draft.text_of(graph, job.context)
                    calc = setup.calculation(graph)
                    if errors := ai_calc.failed(calc, job.mode in ASKS_COLUMNS):
                        raise ai_draft.Rejected(errors[0])
                job.chosen, job.current = chosen, (graph, calc)
                if source:
                    job.rejoin(graph, calc, chosen)
                job.counted = job.recount(graph, calc, chosen)
                job.draft = job.view()
        except memory.LimitExceeded:
            (job.chosen, job.current, job.draft, job.extra, job.replaced,
             job.counted) = previous
            raise
        except Exception as exc:
            (job.chosen, job.current, job.draft, job.extra, job.replaced,
             job.counted) = previous
            said = translate_error(privacy.diagnostic(str(exc))[:300], lang)
            return dict(error=word(lang, "aiJobChoiceFails", error=said))
        with memory.monitor(root, job=True):
            job.odd = job.oddity()  # A choice may be what was missing.
        job.keep_replay()
    return job.shown()


def mend(root, body, lang):
    """The draft of one thing which can be done about a column which is gone."""
    job = found(body)
    job.setup.lang = lang
    with job.busy, memory.monitor(root, job=True):
        number = body.get("n")
        repaired = job.state == "ready" and job.why_run
        if not (job.state == "refused" or repaired) or (
            type(number) is not int or not 0 <= number < len(job.mends)
        ):
            raise State("gone", "aiJobNoDraft")
        job.use_way(number)
        refused = job.state == "refused"
        job.reasons, job.said, job.state = [], None, "ready"
        job.kind = job.kind or "change"
        if refused:  # The talk has the refusal; this is a draft of it.
            job.kind = "change"
        job.keep_replay()
    return job.shown()


def apply(root, body, lang):
    job = ready(body)
    setup = job.setup
    with job.busy:
        if job.draft is None or (job.mode == "suggest" and job.picked is None):
            raise State("gone", "aiJobNoDraft")
        now, places = (
            graph_of(body) if body.get("steps") else ({}, {})
        )
        rule = run_date_of(body)
        outdated = ai_draft.fingerprint(now, rule) != ai_draft.fingerprint(
            setup.editor, setup.present_run_date
        ) or setup.job_text() != setup.file_text
        if outdated:
            raise State("outdated", "aiJobOutdated")
        graph = {
            k: {**v, **places.get(k, {})} for k, v in job.current[0].items()
        }
        # Until it is said to be emptied, a run stops rather than empty it.
        for load, what in unemptied(job, setup, *job.current).items():
            graph[load] = ai_tables.stopped(graph[load], what["columns"])
        for name, (keep, text) in job.kept_back.items():
            if job.chosen.get(name, ("keep",))[0] != "drop":
                try:
                    graph = keep(graph)
                except ai_draft.Rejected:
                    raise State("refused", "aiJobCannotKeep") from None
        if job.kind == "answer" and not job.why_run:
            raise State("gone", "aiJobNoDraft")
        # A filter which was changed has no default: it is not applied by one.
        if job.open_questions():
            raise State("refused", "aiJobChooseFilter")
        graph = {
            k: {**v, **places.get(k, {})}
            for k, v in setup.applied_to_editor(graph).items()
        }
        refuse_hidden(graph)
        with _lock:  # A draft is used once.
            if _jobs.pop(job.id, None) is None:
                raise State("gone", "aiJobGone")
        if job.current[1].late:
            ai_late.mark(setup.root, setup.key)
        ai_history.applied(setup.root, setup.key, job.id, access.person(), {
            k: ai_draft.bare(s) for k, s in graph.items()
        })
    return dict(state="applied", steps=graph, name=job.draft["name"])


def refuse_hidden(graph):
    """A draft with a name which stands for nothing is never used."""
    found = [
        name for text in ai_privacy.strings(graph)
        for name in ai_privacy.PLACEHOLDER.findall(text)
    ]
    if found:
        raise State("refused", "aiJobHiddenLeft", names=", ".join(dict.fromkeys(found)))


def unproven(root, body, lang):
    path, _, name = job_of(root, body)
    key = ai_choices.job_key(root, path)
    return dict(unproven=bool(key) and ai_late.unproven(root, key, name))


def examples(root, body, lang):
    """Sentences which can be asked of this job, from the columns of its data."""
    try:
        setup = Setup(root, dict(body, request="x", connection=None), lang)
        with memory.monitor(root, job=True):
            setup.read()
            setup.profile()
        step = setup.step if setup.mode == "change_step" else None
        return dict(examples=ai_why.examples(ai_why.Names(setup, lang), step))
    except (State, ValueError, KeyError, OSError, memory.LimitExceeded):
        return dict(examples=[])


def graph_sent(root, body, path):
    """The job a page asks about: as the editor holds it, else its file."""
    if body.get("steps"):
        return graph_of(body)[0]
    text = body.get("yaml")
    if not isinstance(text, str):
        if not path or not path.is_file():
            return {}
        text = path.read_text(encoding="utf-8")
    return pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]


def about(root, body, lang):
    """What the job does and what can be asked of it, without any model."""
    path, base, name = job_of(root, body)
    try:
        graph = graph_sent(root, body, path)
    except (ValueError, KeyError, OSError):
        graph = {}
    status, rows, remembered = ai_about.latest_run(root, name)
    with memory.monitor(root):
        columns = ai_about.columns_of(base, graph, remembered)
    can, ask = ai_about.examples(graph, columns, status, lang)
    try:
        model = model_said(the_ai(root, None))
    except (State, ValueError, KeyError, OSError):
        model = None
    return dict(
        text=ai_about.describe(graph, rows, lang), can=can, ask=ask, model=model,
    )


def talk(root, body, lang):
    """The talk of a job: read, cleared, or marked as undone."""
    path, _, _ = job_of(root, body)
    key = ai_choices.job_key(root, path)
    person = access.person()
    if isinstance(body.get("id"), str) and isinstance(body.get("applied"), bool):
        ai_history.update(root, key, body["id"], person, applied=body["applied"])
    return dict(
        turns=ai_history.turns(root, key, lang, person),
        shared=person is None, keeps=ai_history.TURNS,
    )


def cleared(root, body, lang):
    path, _, _ = job_of(root, body)
    ai_history.clear(root, ai_choices.job_key(root, path), access.person())
    return talk(root, body, lang)


def reopen(root, body, lang):
    """An older answer of the talk, worked out again without a model."""
    path, _, _ = job_of(root, body)
    key = ai_choices.job_key(root, path)
    turn = ai_history.find(root, key, str(body.get("id")), access.person())
    replay = turn and turn.get("replay")
    if not replay:
        raise State("gone", "aiJobGone")
    sent = {k: body[k] for k in ("job", "steps", "run_date", "date") if k in body}
    sent.update(
        text=(replay.get("requests") or [""])[-1], mode=replay["mode"],
        sources=replay.get("sources"), only_chosen=replay.get("only_chosen"),
        step=replay.get("step"),
    )
    sent["as"] = "why" if replay.get("why") else "change"
    setup = Setup(root, sent, lang, replay=replay)
    setup.base_id = turn.get("base")
    job = Job(setup, None)
    job.id, job.number = turn["id"], turn.get("number")
    with memory.monitor(root, job=True), connections.project(root):
        try:
            setup.ready_data()
            if replay.get("why"):
                job.why_answer()
                number = replay.get("mend")
                if number is not None and number < len(job.mends):
                    job.use_way(number)
            elif replay.get("question"):
                job.answer_data("\n```yaml\n" + replay["question"].rstrip("\n") + "\n```\n")
                job.end("ready")
            elif replay.get("reply"):
                setup.mode = job.mode = replay["mode"]
                job.take(replay["reply"])
                job.end("ready")
            else:
                raise State("gone", "aiJobGone")
        except ai_draft.Rejected as exc:
            job.reasons = getattr(exc, "parts", None) or [exc]
            raise State("refused", "aiJobChoiceFails", error=privacy.diagnostic(str(exc))[:300]) from None
    with _lock:
        forget_old()
        _jobs[job.id] = job
    for question, (option, value) in (replay.get("chosen") or {}).items():
        sent = dict(id=job.id, question=question)
        sent.update(choice=option) if option is not None else sent.update(value=value)
        try:
            choose(root, sent, lang)
        except State:
            pass
    return job.shown()


_CALLS = dict(
    open=reopen,
    talk=talk,
    clear=cleared,
    about=about,
    examples=examples,
    history=history,
    unproven=unproven,
    mend=mend,
    sources=sources,
    preview=showing,
    start=start,
    poll=poll,
    cancel=cancel,
    pick=pick,
    choose=choose,
    apply=apply,
    drop=drop,
)
