"""A collect step whose rows come from a function of the project.

``python:`` without ``from``: the function ``collect`` fetches rows with the
user's own code, yields them, then the position it reached. The position is kept
in the snapshot of every table the step fills, so that rows and position are one
commit, and a rollback brings the earlier position back with the earlier rows.

The graph holds one node for each table of a step, named ``step.table``, or
``step`` where it gives one. The function is called once for all of them, before
the steps below run.

Every refusal here stands for a way in which rows would be lost or doubled
without a word, or a secret would be written down.
"""

import ast
import contextlib
import hashlib
import json
import os
import re
import tempfile
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import pyarrow as pa

from . import (
    connections,
    memory,
    privacy,
    python_consent,
    replace_from,
    storage,
)
from .arrow_values import readable
from .files import ancestors
from .python_error import PythonError, _Output as _Printed


class _Later:
    """``python_step``, loaded when a collect step first needs it."""

    def __getattr__(self, name):
        from . import python_step

        return getattr(python_step, name)


python_step = _Later()

PREFIX = "icebrewer.collect."
NAMES = ("position", "label", "more", "source", "batch")
# How long, and for how many rounds, one run goes on where there is more.
CATCH_UP = 600
ROUNDS = 100
PREVIEW_ROWS = 1000
PREVIEW_SECONDS = 60
_RESERVED = ("position", "run_date")


class CollectError(PythonError):
    """``needs_person`` where running again cannot clear it."""

    needs_person = False

    def __init__(self, message, *, needs_person=False, transient=None, **details):
        super().__init__(message, **details)
        self.needs_person = needs_person
        if transient is not None:
            self.transient = transient


@dataclass(frozen=True)
class Function:
    connections: tuple  # parameter names which receive the value of a connection
    settings: tuple
    position: bool
    run_date: bool


def now():
    return datetime.now(timezone.utc).isoformat()


# Rounds, for the history: the screen lists them while the run goes on.


def begin_round(results, keys, number, progress=None):
    """Note on the nodes of a step that round ``number`` is being read."""
    entry = dict(round=number, state="running", started=now(), tables={})
    for k in keys:
        record = results.setdefault(k, {})
        before = [r for r in record.get("rounds", ()) if r["round"] != number]
        record["rounds"] = [*before, dict(entry)]
    if progress:
        for k in keys:
            progress(k)


def end_rounds(steps, results, records):
    """Say what became of the rounds which are still open. ``records`` hold what
    this round alone did to each load."""
    for keys in nodes(steps).values():
        loads = targets(steps, keys)
        tables = {
            steps[k]["table"]: {
                field: records[k].get(field) or 0
                for field in ("added", "updated", "deleted", "rows")
            }
            for k in loads
            if records.get(k, {}).get("committed") is not None
            and "unchanged"
            not in (records[k].get("status"), records[k].get("outcome"))
        }
        failed = any(
            records.get(k, {}).get("status") in ("failed", "blocked")
            for k in (*keys, *_below(steps, keys))
        )
        finished = now()
        for k in keys:
            found = results.get(k, {}).get("rounds")
            if not found or "finished" in found[-1]:
                continue
            found[-1].update(
                finished=finished,
                tables=tables,
                state="failed" if failed else "saved" if tables else "nothing_new",
            )


def nodes(steps):
    """The collect steps of a graph: ``name -> {node key -> step}``."""
    found = {}
    for key, step in steps.items():
        if step["type"] == "collect":
            found.setdefault(step["collect"], {})[key] = step
    return found


def targets(steps, keys):
    """The load steps which take rows of any of these nodes."""
    return [
        k
        for k, s in steps.items()
        if s["type"] == "load" and set(keys) & ancestors(steps, k)
    ]


def check_graph(steps):
    """What the job file alone says, before any code is read."""
    found = nodes(steps)
    for k, step in steps.items():
        if step["type"] != "load":
            continue
        above = ancestors(steps, k)
        collected = [a for a in above if steps[a]["type"] == "collect"]
        if step["mode"] == "replace_from" and not collected:
            raise ValueError(
                f"{k}: replace_from needs a Python collect step. Use upsert"
            )
        if step["mode"] == "replace_from" and (
            len({steps[a]["collect"] for a in collected}) > 1
            or any(
                steps[a]["type"] == "union"
                and not all(
                    any(steps[b]["type"] == "collect" for b in (i, *ancestors(steps, i)))
                    for i in steps[a]["inputs"]
                )
                for a in above
            )
        ):
            raise ValueError(
                f"{k}: replace_from replaces what one collect step read again, so no "
                "other rows can be united into it. Use upsert, or remove the union"
            )
        rules = [steps[a] for a in step["inputs"] if steps[a]["type"] == "check"]
        if (
            collected
            and step["mode"] in ("append", "upsert", "replace_from")
            and any("min_rows" in rule for rule in rules)
        ):
            raise ValueError(
                f"{k}: min_rows counts the rows of one run, and a run may rightly "
                "bring none. Remove min_rows"
            )
    return found


# The code


def _named(node):
    return python_step._named(node)


def read_function(source, file, listed):
    """What ``collect`` takes, read from the text of the file without running it.
    ``listed`` are the connections of the step."""
    try:
        tree = ast.parse(source, filename=file)
    except SyntaxError as exc:
        raise python_step.PythonError(
            f"Python error in {file} line {exc.lineno}: SyntaxError: {exc.msg}",
            error_file=file,
            line=exc.lineno,
        ) from exc
    except ValueError as exc:
        raise ValueError(f"{file}: the file is not Python text") from exc
    found = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "collect"
    ]
    if not found or isinstance(found[-1], ast.AsyncFunctionDef):
        raise ValueError(f"{file}: write a function def collect() in the file")
    args = found[-1].args
    positional = [*args.posonlyargs, *args.args]
    defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    taken, settings, position, takes_date = [], [], False, False
    for arg, default in [
        *zip(positional, defaults),
        *zip(args.kwonlyargs, args.kw_defaults),
    ]:
        if arg.arg == "position":
            position = True
        elif arg.arg == "run_date":
            takes_date = True
        elif arg.arg in listed:
            taken.append(arg.arg)
        elif default is None:
            raise ValueError(
                f"{file}: collect takes {arg.arg}, which is not in connections. "
                "Add it there or give it a default"
            )
        else:
            setting = python_step._setting(arg.arg, arg.annotation, default, file)
            if setting.kind == "column":
                raise ValueError(f"{file}: a collect step has no Column settings")
            settings.append(setting)
    if missing := [name for name in listed if name not in taken]:
        raise ValueError(
            f"{file}: collect has no parameter {missing[0]} for the connection"
        )
    return Function(tuple(taken), tuple(settings), position, takes_date)


def code_of(step, base, project):
    """The file of a step as it is now: path, name in the project, content and
    the digests of every file it can import."""
    path = python_step.code_file(base, project, step["code"])
    content = python_step.read_code(path, step["code"])
    files = python_step.code_files(path, project)
    name = path.relative_to(Path(project).resolve()).as_posix()
    files[name] = python_step.digest(content)
    return path, name, content, files


def _arguments(function, step, name, run_date):
    values = python_step.arguments(function, step.get("settings", {}), name, run_date)
    if function.run_date and "run_date" not in values:
        raise ValueError(f"{name}: collect takes run_date, and the job needs run_date")
    return values


def inspect(step, base, project):
    """``Function`` of a collect node, with the settings of the step checked."""
    _, name, content, _ = code_of(step, base, project)
    function = read_function(content, name, step.get("connections", ()))
    python_step.arguments(function, step.get("settings", {}), name)
    return function, name


def annotate(steps, base, project):
    """Say on every collect node whether its function takes ``position``, which
    only the code tells."""
    for keys in nodes(steps).values():
        step = next(iter(keys.values()))
        function, _ = inspect(step, base, project)
        for node in keys.values():
            node["position"] = function.position


def check_modes(steps, base, project):
    """Refuse a load way which would lose or repeat what the code collects."""
    for keys in nodes(steps).values():
        step = next(iter(keys.values()))
        function, name = inspect(step, base, project)
        for k in targets(steps, keys):
            mode, table = steps[k]["mode"], steps[k]["table"]
            if function.position and mode in ("overwrite", "replace_date", "create"):
                raise ValueError(
                    f"{table}: {mode} would keep only what this run collected. Use "
                    "upsert, append or replace_from"
                )
            if (
                not function.position
                and mode == "append"
                and not _lookup_only(steps, list(keys), k)
            ):
                raise ValueError(
                    f"{table}: collect() takes no position, so append would add the "
                    "same rows on every run. Use upsert"
                )


def _lookup_only(steps, keys, load):
    """Whether the rows of these nodes only say more about the rows of another
    collect step which reads on: the side of a left join which is not kept."""
    above = ancestors(steps, load)

    def reads_on(key):
        return any(
            steps[a]["type"] == "collect" and steps[a].get("position")
            for a in (key, *ancestors(steps, key))
        )

    def looked_up(node):
        for k in (load, *above):
            step = steps[k]
            if node not in step.get("inputs", ()):
                continue
            if step["type"] == "join" and step.get("how") in ("left", "right"):
                kept = step["inputs"][0 if step["how"] == "left" else 1]
                if kept != node and reads_on(kept):
                    continue
            if k == load or not looked_up(k):
                return False
        return True

    return all(looked_up(k) for k in keys if k in above)


def part(steps, titles):
    """The steps of a further round: these collect steps, what comes of them and
    everything that needs."""
    found = {k for k, s in steps.items() if s["type"] == "collect" and s["collect"] in titles}
    found = _below(steps, found)
    for k in list(found):
        found |= ancestors(steps, k)
    return {k: s for k, s in steps.items() if k in found}


def _below(steps, found):
    found = set(found)
    while more := {
        k for k, s in steps.items() if k not in found and found & set(s.get("inputs", ()))
    }:
        found |= more
    return found


# Consent


def allow(steps, base, project):
    """Refuse a run before anything is loaded where code, or a connection which
    a code file asks for, has not been allowed."""
    files, asked = {}, {}
    for keys in nodes(steps).values():
        step = next(iter(keys.values()))
        _, name, _, found = code_of(step, base, project)
        files.update(found)
        asked.setdefault(name, set()).update(step.get("connections", ()))
    if not files:
        return
    python_step.allow(project, files)
    if new := python_consent.unasked(project, asked):
        name, wanted = next(iter(sorted(new.items())))
        raise python_step.NotAllowedError(
            f"The code file {name} asks for the connection {', '.join(wanted)}, "
            "which was not allowed. Read the code, then allow it again in the "
            f"editor or with: icebrewer python on{python_step._SERVER}",
            files=sorted(new),
        )


def fingerprint(base, step):
    return python_step.fingerprint(base, step["code"])


# Connections


def values_of(names, root):
    """The value of each connection the step asks for, and its secret parts."""
    values, hidden = {}, {}
    for name in names:
        value = connections.api_value(name, root)
        values[name] = value
        parts = privacy.connection_secrets(value)
        for part in parts:
            privacy.remember(part)
        hidden[name] = sorted(
            {spelling for part in parts for spelling in privacy.spellings(part)},
            key=len,
            reverse=True,
        )
    return values, hidden


def host(value):
    if "://" not in value:
        return ""
    with contextlib.suppress(ValueError):
        url = urlsplit(value)
        return f"{url.hostname or ''}:{url.port or ''}"
    return ""


def _short_digest(value):
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()[:16]


def source_of(job, name, values):
    """What the step collects from, so that a position of one service is not
    given to another. Table names are not part of it."""
    return ":".join(
        _short_digest(part)
        for part in (job, name, sorted((k, host(v)) for k, v in values.items()))
    )


def changed_source(before, now, step):
    """The refusal of a step which collects from somewhere else now."""
    old, new = (before or "").split(":"), now.split(":")
    # Each sentence is written whole, so that it can be said in other languages.
    if old[:1] != new[:1]:
        return ValueError(
            f"What {step} collects from changed since the last run (another job file). "
            "If the position still holds there, choose Same place, read on (in a "
            "terminal: run once with --same-source), or run once with --new-tables "
            "from-start"
        )
    if old[1:2] != new[1:2]:
        return ValueError(
            f"What {step} collects from changed since the last run (another step). "
            "If the position still holds there, choose Same place, read on (in a "
            "terminal: run once with --same-source), or run once with --new-tables "
            "from-start"
        )
    return ValueError(
        f"What {step} collects from changed since the last run "
        "(another connection or host). "
        "If the position still holds there, choose Same place, read on (in a "
        "terminal: run once with --same-source), or run once with --new-tables "
        "from-start"
    )


# Running the code


class _Output(_Printed):
    """Printed output with no secret in it, also none cut in two."""

    def __init__(self, hidden):
        super().__init__()
        self.hidden = sorted(hidden, key=len, reverse=True)

    def text(self):
        head, tail = bytes(self.head), bytes(self.tail)
        if not self.left_out:
            return self._hide((head + tail).decode(errors="replace"))
        longest = max((len(part.encode()) for part in self.hidden), default=0)
        head = self._hide(head.decode(errors="replace"))
        tail = self._hide(tail.decode(errors="replace"))
        # A secret cut at either edge is no longer found, so the edge goes too.
        head, tail = head[: max(0, len(head) - longest)], tail[longest:]
        return f"{head}\n… {self.left_out} bytes left out …\n{tail}"

    def _hide(self, text):
        for part in self.hidden:
            text = text.replace(part, privacy.HIDDEN)
        return privacy.diagnostic(text)


@dataclass
class Collected:
    """What one call of the function gave."""

    batches: dict  # table name, "" for the only one -> list of Arrow tables
    position: dict | None  # value (JSON text), label, more
    replace_from: object
    after: int  # rows yielded after the last Position
    stopped: bool  # a preview which read enough
    output: str

    @property
    def rows(self):
        return sum(len(t) for found in self.batches.values() for t in found)


def call(
    step,
    name,
    path,
    content,
    function,
    *,
    project,
    position,
    values,
    hidden,
    run_date=None,
    limit=None,
    preview=0,
):
    """Run ``collect`` in a process of its own. The caller has asked ``allow``."""
    settings = _arguments(function, step, name, run_date)
    python = python_step.interpreter(project)
    mark = uuid.uuid4().hex
    title = step["collect"]
    secrets = sorted({s for parts in hidden.values() for s in parts})
    seconds = limit or step.get("time_limit", python_step.TIME_LIMIT)
    with tempfile.TemporaryDirectory(prefix="icebrewer-python-") as folder:
        folder = Path(folder)
        out = folder / "batches"
        out.mkdir()
        request = dict(
            kind="collect",
            step=title,
            tables=step["tables"],
            path=str(path),
            source=str(folder / "code"),
            settings=settings,
            takes_position=function.position,
            position=position,
            limit=preview,
            out=str(out),
            reply=str(folder / "reply.json"),
            parent=os.getpid(),
        )
        (folder / "code").write_bytes(content)
        (folder / "request.json").write_text(json.dumps(request), encoding="utf-8")
        output = _Output(secrets)
        late, status = python_step.spawn(
            python,
            folder,
            seconds,
            project,
            mark,
            output,
            json.dumps(dict(values=values, hidden=hidden)).encode(),
        )
        shown = dict(output=output.text(), file=name)
        if late:
            raise CollectError(
                f"Python code in {name} ran longer than {seconds} seconds. Nothing "
                "was saved. Collect less in one run",
                **shown,
            )
        try:
            reply = json.loads((folder / "reply.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise CollectError(
                f"Python code in {name} ended the process without a result "
                f"(exit status {status})",
                **shown,
            ) from None
        if "refused" in reply:
            raise CollectError(privacy.diagnostic(reply["refused"]), **shown)
        if error := reply.get("error"):
            raise _failure(error, name, python, project, shown)
        batches = {}
        for table, found in reply["batches"].items():
            batches[table] = []
            for file in found:
                with pa.OSFile(file, "rb") as source:
                    batches[table].append(pa.ipc.open_stream(source).read_all())
                memory.check()
    replace = reply["replace_from"]
    if replace:
        kind, value = replace["type"], replace["value"]
        replace = (
            date.fromisoformat(value)
            if kind == "date"
            else datetime.fromisoformat(value)
            if kind == "timestamp"
            else value
        )
    return Collected(
        batches,
        reply["position"],
        replace,
        reply["after"],
        reply["stopped"],
        output.text(),
    )


def _failure(error, name, python, project, shown):
    """The error of the user's code, redacted once more."""
    if module := error.get("module"):
        return CollectError(
            f"Python code in {name} needs the package {module}. Install it with: "
            f"{python_step.install_command(python, module)}",
            missing=module,
            line=error.get("line"),
            **shown,
        )
    where = name
    if error.get("file"):
        where = Path(
            os.path.relpath(error["file"], Path(project).resolve())
        ).as_posix()
    line = error.get("line")
    what = (
        "the code called exit()"
        if error["type"] == "SystemExit"
        else f"{error['type']}: {privacy.diagnostic(error['message'])}"
    )
    place = f"{where} line {line}" if line else where
    return CollectError(
        f"Python error in {place}: {what}. Inputs: none",
        transient=bool(error.get("passes")),
        error_file=where,
        line=line,
        locals={
            k: privacy.diagnostic(v) for k, v in error.get("locals", {}).items()
        },
        type=privacy.diagnostic(error["type"]),
        **shown,
    )


def joined(step, name, batches, known=None):
    """The batches of one table as one. ``known`` is the schema the target has,
    for a column which is all empty and for a table without a batch."""
    if not batches:
        if known is None:
            raise CollectError(
                f"{step}: no columns are known for {name}. Yield an empty pyarrow "
                "table with its columns"
            )
        return known.empty_table()
    names = batches[0].column_names
    types = {}
    for batch in batches:
        if set(batch.column_names) != set(names):
            odd = next(iter(set(batch.column_names) ^ set(names)))
            raise CollectError(
                f"{step}: the column {odd} of {name} is missing in one batch. "
                "Give a schema"
            )
        for column in batch.schema:
            if pa.types.is_null(column.type):
                continue
            before = types.setdefault(column.name, column.type)
            if before != column.type:
                raise CollectError(
                    f"{step}: the column {column.name} of {name} is {before} in one "
                    f"batch and {column.type} in another. Give a schema"
                )
    for column in names:
        if column not in types:
            found = (
                known.field(column).type
                if known is not None and column in known.names
                else pa.string()
            )
            types[column] = found
    schema = pa.schema([(column, types[column]) for column in names])
    return pa.concat_tables(
        [batch.select(names).cast(schema) for batch in batches]
    )


# What the tables hold


def _has_marks(table):
    return any(
        s.summary
        and (s.summary.get("load-mode") or "").startswith(("collect_", "replace_from"))
        for s in table.metadata.snapshots
    )


# How often tables which do not agree are read again while they are written.
READINGS = 5


def settled(cat, names):
    """``({name: (table, collect state)}, whether it stands)`` of the tables
    which exist. They are loaded one after another, and another computer saves
    a group in between, so tables which disagree are all read again. A
    disagreement is real where two full readings found the same snapshots: at
    a moment between them every table stood as it was read."""

    def read():
        found = {}
        for name in names:
            # A preview before the first run has no catalog yet.
            if cat is not None and cat.table_exists(name):
                table = cat.load_table(name)
                found[name] = table, storage.collect_state(table)
        return found

    def agrees(found):
        return len({s.get("batch") for _, s in found.values() if s}) <= 1

    def versions(found):
        return {
            name: getattr(table.current_snapshot(), "snapshot_id", None)
            for name, (table, _) in found.items()
        }

    found = read()
    for _ in range(READINGS - 1):
        if agrees(found):
            break
        again = read()
        if versions(again) == versions(found):
            return again, True
        found = again
    return found, agrees(found)


def saved(found):
    """``{step: entry}`` of the steps which filled a table when it was last
    saved."""
    if found.get("steps"):
        return found["steps"]
    return {found["step"]: found} if found.get("step") else {}


def _number(state):
    return int(state.get("number") or 0)


def held_entry(states, name):
    """What the newest commit which holds the step ``name`` says of it, by the
    number of the commit. None where there is none, or two which differ."""
    held = [(_number(s), saved(s)[name]) for s in states if name in saved(s)]
    newest = [e for n, e in held if n == max(held, key=lambda h: h[0])[0]]
    if not newest or len({e.get("position") for e in newest}) > 1:
        return None
    return newest[0]


@dataclass
class Change:
    """How a group differs from what its tables were last saved with."""

    new: list = field(default_factory=list)  # tables which lack what others hold
    lost: list = field(default_factory=list)  # removed or made again outside
    gone: list = field(default_factory=list)  # tables which are filled no longer
    steps: list = field(default_factory=list)  # step names which were not there
    old: list = field(default_factory=list)  # step names which are not there now
    swapped: list = field(default_factory=list)  # names with another one's code
    less: list = field(default_factory=list)  # tables a step fills no longer
    lacks: dict = field(default_factory=dict)  # new name -> rows, or None
    # What reading on from here leaves out, by table: see ``_lacking``.
    tables: dict = field(default_factory=dict)

    def names(self):
        parts = [*self.new, *self.lost, *self.gone, *self.steps, *self.old]
        parts += [*self.swapped, *self.less]
        return list(dict.fromkeys(parts))


def feeds(steps, group, load):
    """The collect steps whose rows a table takes."""
    above = ancestors(steps, load)
    return sorted(title for title, keys in group.items() if set(keys) & above)


def changes(steps, group, read, digests=None, was=None):
    """A ``Change``, or None where the group is what it was: the same steps in
    the same tables, filled by the same of them, which were all saved together. Only then is a position read
    on from without asking. Code or settings which were edited do not count,
    but those of another name do: ``digests`` says what each step has now.
    ``read`` is what ``settled`` found. With ``was``, {new name: old name}, what
    is left of the change once those renames are granted."""
    found, _ = read
    named = {old: new for new, old in (was or {}).items()}

    def known(state):
        return {named.get(n, n): e for n, e in saved(state).items()}
    modes = {
        steps[k]["table"]: (steps[k]["mode"], frozenset(ancestors(steps, k)) & {
            node for keys in group.values() for node in keys
        })
        for keys in group.values()
        for k in targets(steps, keys)
    }
    tables = set(modes)
    states = {n: found[n][1] for n in tables if n in found and found[n][1]}
    if not any(
        entry.get("position") is not None
        for state in states.values()
        for entry in saved(state).values()
    ):
        return None  # Nothing was read, so nothing can be passed over.
    together = {n: set(json.loads(s.get("tables") or "[]")) for n, s in states.items()}
    fed = {
        steps[k]["table"]: set(feeds(steps, group, k))
        for keys in group.values()
        for k in targets(steps, keys)
    }
    was_fed = {
        n: {named.get(t, t) for t in json.loads(s.get("feeds") or "[]")}
        for n, s in states.items()
    }
    entries = [pair for s in states.values() for pair in known(s).items()]
    swapped = [
        title
        for title in group
        if (now_ := (digests or {}).get(title))
        and any(n == title and e.get("code") != now_ for n, e in entries)
        and any(n != title and e.get("code") == now_ for n, e in entries)
    ]
    if not swapped and set(states) == tables and all(
        together[n] == tables
        and set(known(states[n])) == set(group)
        and was_fed[n] == fed[n]
        for n in tables
    ):
        return None
    top = max(map(_number, states.values()))
    current = [n for n, s in states.items() if _number(s) == top]
    last = {t for n in current for t in together[n]}
    names = {t for n in current for t in known(states[n])}
    change = Change(
        lost=sorted(t for t in tables & last if t not in states),
        gone=sorted(last - tables),
        steps=[t for t in group if t not in names],
        old=sorted(names - set(group)),
        swapped=swapped,
    )
    change.new = sorted(
        t
        for t in tables - set(change.lost)
        # Or a step fills it which did not.
        if t not in states or t not in last or fed[t] - was_fed[t]
    )
    change.less = sorted(t for t, held in was_fed.items() if held - fed[t])
    for name in (*change.new, *change.lost):
        # The rows which a table filled by the same nodes holds by appending.
        alike = [
            n for n in current if n in modes and modes[n] == ("append", modes[name][1])
        ]
        count = None
        if alike and name not in states:
            summary = found[alike[0]][0].current_snapshot().summary
            count = int(summary.get("total-records") or 0)
        change.lacks[name] = count
    change.lacks.update(dict.fromkeys([*change.steps, *change.swapped]))
    for name in sorted(tables):
        if entry := _lacking(states.get(name), fed[name], group, change):
            change.tables[name] = entry
    return change


def _place(entry):
    """How far a saved step had read, as a person is told it."""
    found = entry and (entry.get("label") or entry.get("position"))
    return found and (found if len(found) <= 80 else found[:77] + "...")


def _since(state, step, titles, taken=()):
    """How far the rows in a table go which ``step`` would not read on from:
    what the step of that name had read, or the one which left."""
    held = saved(state)
    if step in held:
        return _place(held[step])
    gone = [n for n, e in held.items() if n not in titles and n not in taken]
    return _place(held[gone[0]]) if len(gone) == 1 else None


def _lacking(state, fed, group, change):
    """What a table does not get by reading on from now, or None for nothing.
    ``steps`` are those feeding it which would begin at the present position;
    with none of them paired to an old name it lacks their earlier rows."""
    if not state:
        return dict(held=False, steps=[])
    steps = [t for t in group if t in fed and t in {*change.steps, *change.swapped}]
    if not steps:
        return None
    left = [n for n in saved(state) if n not in group]
    return dict(
        held=True,
        steps=steps,
        # Where no name left, a step was added and the rows before stay as read.
        added=not left and not set(steps) & set(change.swapped),
        since=_since(state, steps[0], group),
    )


def question(title, change):
    """What asks a person how a changed group is read on."""
    lacks = ", ".join(
        f"{name}: {(found.get('since') or '?') if found['held'] else '-'}"
        for name, found in change.tables.items()
    )
    return (
        f"Since the last run of {title} these changed: "
        f"{', '.join(change.names()) or title}. Run once with --new-tables "
        "from-start to build its tables anew from the source, or with --new-tables "
        "from-now to read on, which leaves rows out for good: each table gets none "
        "of those between the position it was read to and now (table: position, - "
        f"for a table without rows: {lacks or '0'}). For a renamed step also write "
        "--was NEW=OLD, and it reads on without a gap"
    )


def asked(title, change):
    """The same as data."""
    said = {k: getattr(change, k) for k in ("new", "lost", "lacks")}
    # The step names to pair by --was.
    said["steps"] = [*change.steps, *change.swapped]
    said["old"] = [*change.old, *change.swapped]
    # All which is listed, for the answer to send back.
    said["shown"] = change.names()
    said["tables"] = change.tables
    return dict(step=title, again=True, **said)


def merged(found):
    """The changes of ``[(group, Change)]`` as one, with the title of all."""
    both = Change()
    for _, change in found:
        for name, part in vars(change).items():
            getattr(both, name).update(part) if isinstance(part, dict) else getattr(
                both, name
            ).extend(part)
    return ", ".join(t for group, _ in found for t in group), both


def _pending(steps, cat, group, *, base, project, texts, new_tables, was):
    """``(change, basis, foreign)``: the change of a group which needs an answer,
    or None, also for a group which is refused on its own; what its tables held
    when it was found; and the tables which that own refusal names as written
    by something else."""
    loads = [k for keys in group.values() for k in targets(steps, keys)]
    try:
        read = settled(cat, [steps[k]["table"] for k in loads])
        states = {table: state for table, (_, state) in read[0].items()}
        basis = _short_digest(
            sorted((t, s.get("batch")) for t, s in states.items() if s)
        )
        digests = {}
        for title, keys in group.items():
            step = next(iter(keys.values()))
            if (text := texts.get(title)) is None:
                _, name, content, _ = code_of(step, base, project)
            else:
                name, content = step["code"], text.encode("utf-8")
            digests[title] = code_digest(content, step.get("settings"))
            if new_tables != "from-start":
                function = read_function(content, name, step.get("connections", ()))
                try:
                    written_outside(
                        read, targets(steps, keys), steps, function.position
                    )
                except CollectError:
                    return None, basis, [t for t, s in states.items() if s is None]
        if new_tables != "from-start" and torn(states):
            return None, basis, []
        change = changes(steps, group, read, digests)
        was = {new: old for new, old in (was or {}).items() if new in group}
        if change and was:
            change = changes(steps, group, read, digests, was)
    except Exception:  # The run of the group says what is wrong.
        return None, None, []
    if not change:
        return None, basis, []
    if not change.names():
        change.steps = list(group)
    return change, basis, []


def _asked_file(project, job):
    """What the last refusal of a job listed, for an answer which names nothing."""
    return Path(project) / ".icebrewer" / f"asked-{_short_digest([job])}.json"


def _consent(steps, cat, groups, *, project, job, new_tables, shown, **options):
    """Find the changes of all groups before anything is asked or done.

    Returns ``names``, all which an answer may act on, and ``ask``: the one
    question and its data where the answer given does not cover all of them.
    """
    found, foreign = [], {}
    for group in groups:
        change, basis, outside = _pending(
            steps, cat, group, project=project, new_tables=new_tables, **options
        )
        if change:
            found.append((group, change, basis))
        foreign.update(dict.fromkeys(outside, basis))
    names = {name for _, change, _ in found for name in change.names()}
    path = _asked_file(project, job)
    covered = True
    if found and shown is None:
        try:
            listed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            listed = {}
        covered = all(
            listed.get(name) == basis
            for _, change, basis in found
            for name in change.names()
        )
    elif found:
        covered = names <= set(shown)
    ask = bool(found) and not (new_tables and covered)
    if not (ask or foreign):
        return dict(names=names, ask=None)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(f".{os.getpid()}.part")
    part.write_text(
        json.dumps({**foreign, **{n: b for _, c, b in found for n in c.names()}}),
        encoding="utf-8",
    )
    os.replace(part, path)
    if not ask:
        return dict(names=names, ask=None)
    title, change = merged([(group, change) for group, change, _ in found])
    return dict(names=names, ask=(question(title, change), asked(title, change)))


def written_outside(read, loads, steps, takes_position):
    """Refuse a table which something else wrote since the last collect."""
    found_by_name, _ = read
    for k in loads:
        name = steps[k]["table"]
        table, found = found_by_name.get(name, (None, {}))
        if found is None:
            mode = steps[k]["mode"]
            if mode in ("append", "replace_from") or (
                takes_position and _has_marks(table)
            ):
                raise CollectError(
                    f"{name} was written by something else since the last collect. "
                    "Roll it back, collect into a new table, or run once with "
                    "--new-tables from-start",
                    needs_person=True,
                    transient=False,
                )


def state_of(read, loads, *, steps, source, takes_position, same_source, step, held):
    """Refuse what a step cannot read on from. ``held`` is its saved entry."""
    written_outside(read, loads, steps, takes_position)
    if held and held.get("source") != source and not same_source:
        said = changed_source(held.get("source"), source, step)
        raise CollectError(str(said), needs_person=True, transient=False)


def seen_of(cat, table):
    """Which rows and position a target held when the code was called. A merge
    of table care keeps it, anything else which changes rows does not."""
    if cat is None or not cat.table_exists(table):
        return []
    found = storage.collect_state(cat.load_table(table))
    return held_by(found)


def held_by(found):
    """A ``storage.collect_state``, as far as two of them are compared."""
    if found is None:
        return None
    return [found[n] for n in ("batch", "position") if n in found]


def rounds_of(cat, steps, loads, run_id, job):
    """The newest committed round of ``run_id``: its number and whether it said
    that there is more. ``(0, None)`` where none is."""
    wanted = re.compile(re.escape(run_id) + r"(?:~(\d+))?")
    best, more = 0, None
    for k in loads:
        name = steps[k]["table"]
        if not cat.table_exists(name):
            continue
        table = cat.load_table(name)
        for entry in table.history():
            snapshot = table.snapshot_by_id(entry.snapshot_id)
            summary = snapshot and snapshot.summary
            if not summary or (
                job and summary.get("icebrewer.job") not in (None, job)
            ):
                continue
            if match := wanted.fullmatch(summary.get("run-id") or ""):
                number = int(match[1] or 1)
                if number >= best:
                    best, more = number, summary.get(PREFIX + "more")
    return best, more


def schema_of(cat, table):
    """The columns of a target which exists, as Arrow."""
    if cat is None or not cat.table_exists(table):
        return None
    return cat.load_table(table).schema().as_arrow()


# The run


@dataclass
class Plan:
    """What one run of the job does with each collect step."""

    info: dict  # step -> dict(more, moved, rows, done)
    drop: list  # node keys and loads which have nothing to do
    seconds: dict = field(default_factory=dict)  # node key -> time collecting
    given: dict = field(default_factory=dict)  # step -> what it gave a held run
    calls: dict = field(default_factory=dict)  # step -> what it gives now


def gather(
    steps,
    cat,
    *,
    base,
    project,
    run_id,
    job,
    results,
    run_date=None,
    from_start=False,
    same_source=False,
    progress=None,
    preview=False,
    texts=None,
    new_tables=None,
    was=None,
    shown=None,
    given=None,
):
    """Call every collect step of the job and put the rows on its nodes and what
    is to be saved on its loads. A step which fails keeps its error for its
    nodes to raise, so that the other steps of the job go on."""
    plan = Plan({}, [], given=given or {})
    groups = components(steps)
    building = []
    if new_tables == "from-start":
        # An answer is for those which have something to answer. Where none
        # has, it is asked for on its own, and every group is built anew.
        building = [
            g for g in groups if _wants_building(steps, cat, g, base, project)
        ] or groups
    consent = None
    if not (preview or from_start):
        consent = _consent(
            steps,
            cat,
            groups,
            base=base,
            project=project,
            job=job,
            texts=texts or {},
            new_tables=new_tables,
            was=was,
            shown=shown,
        )
    for group in groups:
        began, since = time.monotonic(), now()
        nodes_ = [k for keys in group.values() for k in keys]
        for k in nodes_:
            results.setdefault(k, {}).update(status="running", started=since)
            if progress:
                progress(k)
        try:
            _gather_group(
                plan,
                steps,
                cat,
                group,
                base=base,
                project=project,
                run_id=run_id,
                job=job,
                results=results,
                run_date=run_date,
                from_start=from_start,
                same_source=same_source,
                preview=preview,
                progress=progress,
                texts=texts or {},
                new_tables=new_tables,
                was=was,
                rebuild=group in building,
                consent=consent,
            )
        except Exception as exc:  # raised again by the node which holds it
            loads = [
                k for keys in group.values() for k in targets(steps, keys)
            ]
            for k in loads:
                # Its tables are saved together, so none is saved without all.
                steps[k]["_group"] = ", ".join(group)
            for k in nodes_:
                steps[k]["_error"] = exc
        for k in nodes_:
            plan.seconds[k] = time.monotonic() - began
            if k in plan.drop:
                results[k].update(finished=now(), duration=plan.seconds[k])
    return plan


def components(steps):
    """The collect steps in groups which share no table with another group:
    what one table takes from several is saved in one commit."""
    groups = []
    for title, keys in nodes(steps).items():
        loads = set(targets(steps, keys))
        together = {title: keys}
        for other in [g for g in groups if g[1] & loads]:
            groups.remove(other)
            together = {**other[0], **together}
            loads |= other[1]
        groups.append((together, loads))
    return [g for g, _ in groups]


def torn(states):
    """The tables of ``{name: state}`` which were last saved with one another
    and do not hold the same run. Only a commit which failed halfway or a change
    from outside does that. Tables which a change of the job brought together,
    or apart, are not compared."""
    saved = {
        name: set(json.loads(state.get("tables") or "[]"))
        for name, state in states.items()
        if state
    }
    return sorted(
        {
            name
            for one in saved
            for other in saved
            if one in saved[other]
            and other in saved[one]
            and states[one].get("batch") != states[other].get("batch")
            for name in (one, other)
        }
    )


def whole(read, name):
    """Refuse a group whose tables do not hold the same run, of what ``settled``
    found."""
    if not (apart := torn({table: state for table, (_, state) in read[0].items()})):
        return
    if not read[1]:
        raise CollectError(
            f"Publication conflict: the tables of {name} were written while they "
            "were read. Run again",
            transient=True,
        )
    raise CollectError(
        f"The tables of {name} do not hold the same run: {', '.join(apart)}. Roll "
        "them back to the same run, give one of them a new table name, or run "
        "once with --new-tables from-start",
        needs_person=True,
        transient=False,
    )


def questions(steps, cat):
    """For a preview: what a run would stop at to ask, as one, with the
    sentence. Calls no code and writes nothing."""
    found = []
    for group in components(steps):
        loads = [k for keys in group.values() for k in targets(steps, keys)]
        read = settled(cat, [steps[k]["table"] for k in loads])
        if torn({table: state for table, (_, state) in read[0].items()}):
            continue  # A run says what is damaged.
        if change := changes(steps, group, read):
            found.append((group, change))
    if not found:
        return []
    title, change = merged(found)
    return [dict(asked(title, change), said=question(title, change))]


def screen_questions(steps, cat):
    """``questions`` for the screens, with what reading from the start replaces:
    each table of the group which exists, and how many rows it holds now (None
    where its snapshot cannot tell)."""
    found = questions(steps, cat)
    for item in found:
        titles = set(item["step"].split(", "))
        keys = [
            k
            for group in components(steps)
            if titles & set(group)
            for keys in group.values()
            for k in targets(steps, keys)
        ]
        item["replaces"] = []
        for name in dict.fromkeys(steps[k]["table"] for k in keys):
            if cat.table_exists(name):
                held = cat.load_table(name).current_snapshot()
                rows = storage.stored_rows(held) if held else 0
                item["replaces"].append(dict(table=name, rows=rows))
    return found


def code_digest(content, settings):
    return _short_digest([content.decode("utf-8"), settings])


def _wants_building(steps, cat, group, base, project):
    """Whether there is something about a group which from-start answers."""
    loads = [k for keys in group.values() for k in targets(steps, keys)]
    read = settled(cat, [steps[k]["table"] for k in loads])
    states = {table: state for table, (_, state) in read[0].items()}
    if torn(states) or None in states.values():
        return True
    if any(state.get("gap") for state in states.values()):
        return True
    digests = {}
    for title, keys in group.items():
        step = next(iter(keys.values()))
        try:
            content = code_of(step, base, project)[2]
        except (OSError, ValueError):
            return True  # Its own run says what is wrong with the code.
        digests[title] = code_digest(content, step.get("settings"))
    if changes(steps, group, read, digests):
        return True
    return any(
        saved(state).get(title, {}).get("code", digest) != digest
        for state in filter(None, states.values())
        for title, digest in digests.items()
    )


def _gather_group(
    plan,
    steps,
    cat,
    group,
    *,
    base,
    project,
    run_id,
    job,
    results,
    run_date,
    from_start,
    same_source,
    preview,
    progress,
    texts,
    new_tables,
    was,
    rebuild,
    consent,
):
    titles = list(group)
    name_ = ", ".join(titles)
    loads = list(
        dict.fromkeys(k for keys in group.values() for k in targets(steps, keys))
    )
    code = {}
    for title, keys in group.items():
        step = next(iter(keys.values()))
        if (text := texts.get(title)) is None:
            path, name, content, _ = code_of(step, base, project)
        else:
            # What stands in the editor and is not saved yet.
            path = python_step.code_file(base, project, step["code"])
            name = path.relative_to(Path(project).resolve()).as_posix()
            content = text.encode("utf-8")
        function = read_function(content, name, step.get("connections", ()))
        code[title] = step, path, name, content, function
    if from_start and any(steps[k]["mode"] == "append" for k in loads):
        refused = ValueError(
            f"{name_}: --from-start would add every row again with append. Load "
            "into a new table, or use upsert or replace_from. To read a part again, "
            "roll the tables back and run without it"
        )
        # A resume reads from the start again, so it would be refused again.
        refused.no_resume = True
        raise refused
    # A preview reads the local catalog through a view which cannot say what a
    # real commit can do, and the local catalog can do it.
    if len(loads) > 1 and not (preview and connections.catalog(project) == "local"):
        together = _together()
        together.refuse(cat, len(loads))
    for title in titles:
        plan.info[title] = dict(more=False, moved=False, rows=0, done=False)
    read = settled(cat, [steps[k]["table"] for k in loads])
    if not rebuild:
        whole(read, name_)
    digests = {
        title: code_digest(code[title][3], code[title][0].get("settings"))
        for title in titles
    }
    change = None if from_start else changes(steps, group, read, digests)
    # A name the person gives answers that rename, and nothing else.
    was = {new: old for new, old in (was or {}).items() if new in titles}
    left = changes(steps, group, read, digests, was) if change and was else change
    on = change and (new_tables == "from-now" or was)
    states = [s for _, s in read[0].values() if s]
    for title, old in was.items():
        if change and held_entry(states, old) is None:
            raise CollectError(
                f"{title}: no position of {old} is saved in its tables",
                needs_person=True,
                transient=False,
            )
    if change and not preview:
        if not rebuild:
            # Before the question: neither of its answers takes such a table.
            for title, keys in group.items():
                written_outside(
                    read, targets(steps, keys), steps, code[title][4].position
                )
        names = set(left.names() or titles) if left else set()
        ask = consent["ask"] if left else None
        if left and not ask and not (new_tables and names <= consent["names"]):
            ask = question(name_, left), asked(name_, left)
        if ask:
            for keys in group.values():
                for k in keys:
                    # For the screen, in the run and in its history.
                    results[k]["new_tables"] = ask[1]
            raise CollectError(ask[0], needs_person=True, transient=False)
    again = rebuild and not preview
    # Rows which an earlier answer left out stay left out until the table is
    # built anew or read from the start.
    gaps = {}
    if not (again or from_start):
        for k in loads:
            state = read[0].get(steps[k]["table"], (None, None))[1]
            if state and state.get("gap"):
                gaps[k] = json.loads(state["gap"])
    held, discard = {}, set()
    for title in titles:
        old = was.get(title, title) if change else title
        # A name which has another's code is not read on under itself.
        stands = change and title in change.swapped and title not in was
        held[title] = None if again or stands else held_entry(states, old)
        if (on or preview and stands) and not again and held[title] is None:
            discard.add(title)
    answered = bool(change) and not preview or again
    # A preview is no run: it shows what the next one would do.
    number, more = (0, None) if preview else rounds_of(cat, steps, loads, run_id, job)
    if number and more != "true" and not answered:
        # This run ID has all it asked for. The code is not called again.
        for title, keys in group.items():
            plan.info[title]["done"] = True
        _nothing(
            plan, steps, [k for keys in group.values() for k in keys], results,
            "already_loaded",
        )
        _say_gaps(results, gaps)
        return
    round_id = run_id if not number else f"{run_id}~{number + 1}"
    if not preview:
        for keys in group.values():
            begin_round(results, keys, number + 1, progress)
    called = {}
    skipped = {}  # A step which began at the present position -> rows passed.
    noted = False
    for title, keys in group.items():
        step, path, name, content, function = code[title]
        own = targets(steps, keys)
        values, hidden = values_of(step.get("connections", ()), project)
        source = source_of(job, title, values)
        entry = held[title]
        if not again:
            now_ = source
            if entry and title in was:
                # Another name was said to be meant.
                job_, _, hosts = source.split(":", 2)
                now_ = ":".join([job_, entry.get("source", "::").split(":")[1], hosts])
            if preview and entry:
                # A preview does not know which job it shows.
                first = (entry.get("source") or "").split(":")[0]
                now_ = ":".join([first, *source.split(":")[1:]])
            state_of(
                read,
                own,
                steps=steps,
                source=now_,
                takes_position=function.position,
                # Reading from the start takes no old position.
                same_source=same_source or from_start,
                step=title,
                held=entry,
            )
        stored = entry and entry.get("position")
        label = entry and entry.get("label")
        given = None if from_start or again or not function.position else stored
        edited = (
            function.position
            and not (from_start or again or change)
            and stored is not None
            and entry.get("code") != digests[title]
        )
        if edited:
            # Said once: the commit which follows keeps the code as it is now.
            note = dict(
                kind="collectEdited",
                step=title,
                position=stored if len(stored) <= 80 else stored[:77] + "...",
            )
            results[next(iter(keys))].setdefault("notes", []).append(note)
            noted = True
        # A held run which is loaded takes what it was given, and asks nobody.
        found = plan.given.get(title) or call(
            step,
            name,
            path,
            content,
            function,
            project=project,
            position=given,
            values=values,
            hidden=hidden,
            run_date=run_date,
            **(
                dict(
                    preview=PREVIEW_ROWS,
                    limit=min(
                        step.get("time_limit", PREVIEW_SECONDS), PREVIEW_SECONDS
                    ),
                )
                if preview
                else {}
            ),
        )
        if (
            title in discard
            and function.position
            and not preview
            and title not in plan.given
        ):
            found, passed_over = _passed_over(
                found,
                lambda at: call(
                    step, name, path, content, function, project=project,
                    position=at, values=values, hidden=hidden, run_date=run_date,
                ),
            )
            results[next(iter(keys))].setdefault("notes", []).append(
                dict(kind="collectLacks", step=title, count=passed_over)
            )
            skipped[title] = passed_over
        plan.calls[title] = found
        position = found.position
        rows = found.rows
        if (
            function.position
            and rows
            and (position is None or found.after)
            and not found.stopped
        ):
            raise CollectError(
                f"{title}: rows were given and no Position. Yield Position(value) "
                "after them"
            )
        if not function.position and position is not None:
            raise CollectError(
                f"{name}: collect gives a Position and does not take position"
            )
        value = position["value"] if position else stored
        moved = position is not None and value != stored
        if (
            rows
            and not moved
            and not found.stopped
            and not again
            and function.position
            and any(steps[k]["mode"] == "append" for k in own)
        ):
            raise CollectError(
                f"{title}: there are new rows and the position did not move, so the "
                "next run would add them again"
            )
        replacing = [k for k in own if steps[k]["mode"] == "replace_from"]
        # A preview shows what the code gave, and the screen says which mode it
        # needs.
        if found.replace_from is not None and not replacing and not preview:
            raise CollectError(
                f"ReplaceFrom was given, and no table of {title} uses replace_from"
            )
        for k in replacing:
            if found.replace_from is None and (rows or moved) and title not in discard:
                table = steps[k]["table"]
                raise CollectError(
                    f"{table}: yield ReplaceFrom(value) before the rows, as the table "
                    "uses replace_from"
                )
        plan.info[title].update(
            more=bool(position and position["more"]),
            moved=moved,
            rows=rows,
            label=(position or {}).get("label") or label,
            round=round_id,
            output=found.output,
            stopped=found.stopped,
            found=found,
            value=value,
        )
        called[title] = dict(
            found=found, value=value, moved=moved, source=source,
            position=function.position, label=(position or {}).get("label") or label,
        )
    for title, keys in group.items():
        info, value = plan.info[title], called[title]["value"]
        for k in keys:
            results[k].update(more=info["more"])
            if not preview:
                results[k]["collect"] = title
            if value:
                results[k]["position"] = json.loads(value)
            for entry in results[k].get("rounds", ())[-1:]:
                given_ = called[title]["found"].position
                entry.update(label=(given_ or {}).get("label"), more=info["more"])
    exists = {k: schema_of(cat, steps[k]["table"]) for k in loads}
    node_keys = {k: (title, node) for title, keys in group.items() for k, node in keys.items()}
    batches = {
        k: called[title]["found"].batches.get(node["output"] or "", [])
        for k, (title, node) in node_keys.items()
    }
    empty = _empty_steps(
        steps, {k: not sum(map(len, found)) for k, found in batches.items()}
    )
    replacing = any(
        called[t]["found"].replace_from is not None for t in titles
    )
    # An answer and a change of code are saved, or they would be said again.
    writes = answered or noted or any(c["moved"] for c in called.values()) or replacing
    skippable = all(
        steps[k]["mode"] in ("append", "upsert", "replace_from") and k in empty
        for k in loads
    )
    nothing_at_all = (
        not any(batches.values())
        and not any(exists.values())
        and all(k in empty for k in loads)
    )
    if not writes and skippable or nothing_at_all:
        # Nothing new, and no table has to lose a row or see another source.
        for info in (plan.info[t] for t in titles):
            info.update(moved=False, more=False)
        _nothing(plan, steps, list(node_keys), results, "nothing_new")
        _say_gaps(results, gaps)
        return
    replaced_all = [k for k in loads if again and steps[k]["table"] in read[0]]
    if replaced_all and not any(sum(map(len, found)) for found in batches.values()):
        raise CollectError(
            f"{name_}: nothing was read from the start, so no table was replaced",
            needs_person=True,
            transient=False,
        )
    tables = {}
    for k, (title, node) in node_keys.items():
        output = node["output"] or ""
        # The target tells the columns only where the rows go to it unchanged.
        direct = [
            exists[t] for t in loads if _direct(steps, t, k) and exists[t] is not None
        ]
        if not batches[k] and not direct and _only_united(steps, k):
            # No column is known and none is needed: the union goes without it.
            tables[k] = pa.table({})
            continue
        tables[k] = joined(
            title, output or title, batches[k], direct[0] if direct else None
        )
        memory.check(tables[k].nbytes)
    batch = uuid.uuid4().hex
    more_ = any(plan.info[t]["more"] for t in titles)
    properties = {
        PREFIX + "more": "true" if more_ else "false",
        PREFIX + "batch": batch,
        PREFIX + "tables": json.dumps(sorted({steps[k]["table"] for k in loads})),
        # Which of two tables holds the later position.
        PREFIX + "number": str(max(map(_number, states), default=0) + 1),
    }
    for title, c in called.items():
        prefix = PREFIX if len(titles) == 1 else f"{storage.STEP}{title}."
        if len(titles) == 1:
            properties[prefix + "step"] = title
        step, _, _, content, _ = code[title]
        properties[prefix + "code"] = code_digest(content, step.get("settings"))
        properties[prefix + "source"] = c["source"]
        if c["value"] is not None and c["position"]:
            properties[prefix + "position"] = c["value"]
        if c["label"]:
            properties[prefix + "label"] = c["label"]
    replace = next(
        (
            c["found"].replace_from
            for c in called.values()
            if c["found"].replace_from is not None
        ),
        None,
    )
    if on and not again:
        for k in loads:
            if k in gaps:
                continue  # The first gap is where the rows begin to lack.
            name = steps[k]["table"]
            state = read[0].get(name, (None, None))[1]
            fed = feeds(steps, group, k)
            passed = [t for t in fed if skipped.get(t)]
            if not state:
                # A step which reads all on every run leaves no row out.
                if any(code[t][4].position for t in fed):
                    gaps[k] = dict(since=None, held=False)
            elif passed:
                since = _since(state, passed[0], titles, set(was.values()))
                gaps[k] = dict(since=since, held=True, step=passed[0])
    _say_gaps(results, gaps)
    for k, table in tables.items():
        steps[k]["_rows"] = table
    for k in loads:
        steps[k]["_group"] = name_
        steps[k]["_run_id"] = round_id
        steps[k]["_collect"] = dict(
            properties={
                **properties,
                PREFIX + "feeds": json.dumps(feeds(steps, group, k)),
                **({PREFIX + "gap": json.dumps(gaps[k])} if k in gaps else {}),
            },
            replace_from=replace,
            # A table without the earlier rows is written also with none.
            moved=any(c["moved"] for c in called.values()) or answered or noted,
            from_start=from_start or again,
            replace_all=k in replaced_all,
            seen=held_by(read[0][steps[k]["table"]][1])
            if steps[k]["table"] in read[0]
            else [],
        )


def _say_gaps(results, gaps):
    """On the load of each table which lacks rows, for the run and its history."""
    for k, gap in gaps.items():
        results.setdefault(k, {})["gap"] = gap


def gaps(steps, cat):
    """The tables of collect steps which lack rows, as they are stored now."""
    found = []
    for group in components(steps):
        for k in (k for keys in group.values() for k in targets(steps, keys)):
            name = steps[k]["table"]
            read = settled(cat, [name])[0].get(name)
            if read and read[1] and read[1].get("gap"):
                table, state = read
                snapshot = table.current_snapshot()
                gap = dict(json.loads(state["gap"]), table=name, steps=list(group))
                gap["rows"] = storage.stored_rows(snapshot) if snapshot else 0
                if gap not in found:
                    found.append(gap)
    return found


def _passed_over(found, again):
    """Read on to where the source is now and keep the position only: a step
    which is new beside tables with rows begins there. ``(found, rows)``."""
    rows = found.rows
    for _ in range(ROUNDS):
        if not (found.position and found.position["more"]):
            break
        found = again(found.position["value"])
        rows += found.rows
    # No row is loaded, and the columns are still known.
    batches = {k: [v[0].slice(0, 0)] for k, v in found.batches.items() if v}
    return replace(found, batches=batches, replace_from=None), rows


def _empty_steps(steps, nodes_):
    """The steps which get no row: ``nodes_`` say which collect nodes gave none."""
    empty = {k for k, none in nodes_.items() if none}
    for k in _ordered(steps):
        step = steps[k]
        inputs = step.get("inputs", ())
        if k in nodes_ or not inputs:
            continue
        none = [i in empty for i in inputs]
        if step["type"] == "join":
            how = step.get("how", "inner")
            gone = (
                none[0]
                if how == "left"
                else none[1]
                if how == "right"
                else any(none)
                if how == "inner"
                else all(none)
            )
        else:
            gone = all(none)
        if gone:
            empty.add(k)
    return empty


def _ordered(steps):
    done = []

    def visit(k):
        if k not in done:
            for i in steps[k].get("inputs", ()):
                visit(i)
            done.append(k)

    for k in steps:
        visit(k)
    return done


def _only_united(steps, node):
    """Whether every step which takes these rows is a union with others."""
    takers = [s for s in steps.values() if node in s.get("inputs", ())]
    return bool(takers) and all(
        s["type"] == "union" and len(s["inputs"]) > 1 for s in takers
    )


def _together():
    from . import together

    return together


def _direct(steps, load, node):
    """Whether the rows of a node reach a load without a step which could change
    their columns."""
    above = [steps[load]["inputs"][0]]
    while above:
        k = above.pop()
        if k == node:
            return True
        if steps[k]["type"] in ("check", "union"):
            above.extend(steps[k]["inputs"])
    return False


def _nothing(plan, steps, keys, results, outcome):
    """Steps with nothing to save: their nodes and what comes of them are done."""
    dropped = _below(steps, keys)
    for k in dropped:
        results.setdefault(k, {}).update(
            status="skipped",
            outcome=outcome,
            rows=None,
            added=0,
            updated=0,
            deleted=0,
        )
        if steps[k]["type"] == "load":
            results[k]["table"] = steps[k]["table"]
    plan.drop.extend(dropped)


def refuse_range(steps, base, project):
    """A range of days makes no sense for a step which remembers a position."""
    for title, keys in nodes(steps).items():
        function, _ = inspect(next(iter(keys.values())), base, project)
        if function.position:
            raise ValueError(
                f"Several days cannot be run: {title} remembers a position, not the "
                "rows of a day"
            )


def told(info):
    """What a preview says of one call, None where the code was not called."""
    if "found" not in info:
        return None
    replace = info["found"].replace_from
    return dict(
        more=info["more"],
        stopped=info["stopped"],
        label=info["label"],
        position=None if info["value"] is None else json.loads(info["value"]),
        replace_from=None if replace is None else str(replace),
    )


def try_step(
    steps, cat, title, content, *, base, project, run_date=None, shown=10
):
    """Run unsaved ``content`` once, as a preview does, and say what each table
    would be given. Writes nothing."""
    keys = nodes(steps)[title]
    loads = targets(steps, keys)
    wanted = {k: dict(s) for k, s in steps.items() if k in (*keys, *loads)}
    for k in _below(steps, keys):
        wanted.setdefault(k, dict(steps[k]))
    for k in list(wanted):
        for a in ancestors(steps, k):
            wanted.setdefault(a, dict(steps[a]))
    wanted = {k: wanted[k] for k in steps if k in wanted}
    results, started = {}, time.monotonic()
    plan = gather(
        wanted,
        cat,
        base=base,
        project=project,
        run_id=None,
        job=None,
        results=results,
        run_date=run_date,
        preview=True,
        texts={title: content},
    )
    for k in keys:
        if error := wanted[k].get("_error"):
            raise error
    info = plan.info[title]
    found = info["found"]
    tables = []
    for k, node in keys.items():
        output = node["output"] or ""
        direct = [schema_of(cat, steps[t]["table"]) for t in loads if _direct(steps, t, k)]
        known = next((s for s in direct if s is not None), None)
        batches = found.batches.get(output, [])
        data = (
            joined(title, output or title, batches, known)
            if batches or known is not None
            else pa.table({})
        )
        targets_ = []
        for t in loads:
            load = steps[t]
            if k not in ancestors(steps, t):
                continue
            removes = None
            if load["mode"] == "replace_from" and found.replace_from is not None:
                removes = 0
                if cat is not None and cat.table_exists(load["table"]):
                    table = cat.load_table(load["table"])
                    removes = table.scan(
                        row_filter=replace_from._filter(
                            table, load["column"], found.replace_from
                        )
                    ).count()
            targets_.append(dict(table=load["table"], removes=removes))
        tables.append(
            dict(
                name=output or title,
                columns=[dict(name=f.name, type=str(f.type)) for f in data.schema],
                rows=readable(data.slice(0, shown)).to_pylist(),
                row_count=data.num_rows,
                targets=targets_,
            )
        )
    value = info["value"]
    position = found.position
    replace = found.replace_from
    return dict(
        tables=tables,
        position=None
        if position is None
        else dict(
            value=json.loads(value), label=position["label"], more=position["more"]
        ),
        replace_from=None if replace is None else str(replace),
        stopped=found.stopped,
        output=found.output,
        seconds=time.monotonic() - started,
    )


def overview(steps, cat, *, base, project, job=None):
    """``positions``, and for each step one state and the rows of its tables."""
    found = positions(steps, cat)
    for item in found:
        keys = nodes(steps)[item["step"]]
        step = next(iter(keys.values()))
        takes = None
        with contextlib.suppress(OSError, ValueError):
            takes = inspect(step, base, project)[0].position
        for table in item["tables"]:
            table["rows"] = None
            if cat is not None and cat.table_exists(table["table"]):
                current = cat.load_table(table["table"]).current_snapshot()
                table["rows"] = storage.stored_rows(current) if current else 0
        states = [t["state"] for t in item["tables"]]
        item["takes_position"] = takes
        if "other" in states:
            item["state"] = "other"
        elif not item["agree"]:
            item["state"] = "disagree"
        elif _source_changed(steps, cat, item, step, project, job):
            item["state"] = "source_changed"
        elif takes is False:
            item["state"] = "no_position"
        else:
            item["state"] = "kept" if "kept" in states else "not_run"
    return found


def _source_changed(steps, cat, item, step, project, job):
    """Whether the step would be refused for collecting from somewhere else."""
    try:
        values, _ = values_of(step.get("connections", ()), project)
    except (OSError, ValueError):
        return False  # A run says what is wrong with the connection.
    now_ = source_of(job, item["step"], values).split(":")
    first = 0 if job else 1
    for table in item["tables"]:
        if table["state"] != "kept":
            continue
        state = storage.collect_state(cat.load_table(table["table"]))
        if not state:
            continue
        stored = saved(state).get(item["step"], {}).get("source")
        if stored and stored.split(":")[first:] != now_[first:]:
            return True
    return False


def positions(steps, cat):
    """What ``icebrewer position`` shows: for each step and table the value, its
    label, when it was written and whether the tables agree. Reads only."""
    found = []
    for title, keys in nodes(steps).items():
        tables = []
        names = [steps[k]["table"] for k in targets(steps, keys)]
        read, stands = settled(cat, names)
        for name in names:
            state, when = {}, None
            if name in read:
                table, state = read[name]
                if state:
                    shared = {k: state[k] for k in ("batch", "more") if k in state}
                    entry = saved(state).get(title)
                    state = {**shared, **entry} if entry else {}
                current = table.current_snapshot()
                if current:
                    when = datetime.fromtimestamp(
                        current.timestamp_ms / 1000
                    ).astimezone()
            item = dict(
                table=name,
                position=None,
                label=None,
                more=False,
                written=when and when.isoformat(timespec="seconds"),
                state="not_run" if state == {} else "other" if state is None else "kept",
                batch=None,
            )
            if state:
                text = state.get("position")
                item.update(
                    position=None if text is None else json.loads(text),
                    label=state.get("label"),
                    more=state.get("more") == "true",
                    batch=state.get("batch"),
                )
            tables.append(item)
        # Tables which are being written are not said to disagree.
        states = {n: state for n, (_, state) in read.items()}
        agree = not stands or not torn(states)
        found.append(dict(step=title, agree=agree, tables=tables))
    return found
