"""What the screens and the terminal ask about Python steps.

The state of the switch, the code files of a project and the packages they
import; reading and saving a code file; trying code which is not saved yet; and
what to write next. Completion reads the text and the installed packages. It
never runs the code of the user.
"""

import ast
import contextlib
import importlib.util
import inspect as inspect_
import itertools
import json
import os
import re
import sys
import sysconfig
import tempfile
import threading
from importlib.machinery import PathFinder
from pathlib import Path
from tempfile import NamedTemporaryFile

from .arrow_values import readable
from . import (
    connections,
    memory,
    pipeline,
    project_files,
    python_consent,
    python_step,
    python_types,
)
from .pipeline import atomic
from . import run_date as dates
from .i18n import translate_error
from .state import keep_as, state_path, writable

_SHOWN = 100  # rows of a tried result
_OFFERED = 50
_DESCRIBED = 30
_stops = {}
_completing = threading.Lock()
_saving = threading.Lock()
_tickets = itertools.count()
_newest = [0]
_warmed = []


def jobs_code(root, documents):
    """``{(folder of the job, code): [job files]}`` for the Python steps of the
    job files of the project and of ``documents``."""
    found = {}
    for filename in project_files.discover(root) + _registered(root):
        path = Path(filename) if os.path.isabs(filename) else root / filename
        try:
            doc = pipeline.parse(path.read_text(encoding="utf-8"))
            steps = pipeline.compile_graph(doc)["steps"]
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            continue  # Opening the job says what is wrong.
        for step in steps.values():
            if step["type"] in ("python", "collect"):
                names = found.setdefault((path.parent, step["code"]), [])
                if path.name not in names:
                    names.append(path.name)
    for base, steps in documents:
        for step in steps.values():
            if step.get("type") in ("python", "collect") and step.get("code"):
                found.setdefault((base, step["code"]), [])
    return found


def _registered(root):
    from . import jobs

    with jobs.database(root) as db:
        return [v["path"] for v in jobs.definitions(db).values()]


def _asked(root, documents):
    """``{code file: connection names}`` which the collect steps ask for."""
    found = {}
    for filename in project_files.discover(root) + _registered(root):
        path = Path(filename) if os.path.isabs(filename) else root / filename
        try:
            doc = pipeline.parse(path.read_text(encoding="utf-8"))
            steps = pipeline.compile_graph(doc)["steps"]
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            continue
        _asked_in(found, root, path.parent, steps)
    for base, steps in documents:
        _asked_in(found, root, base, steps)
    return {name: sorted(wanted) for name, wanted in found.items() if wanted}


def _asked_in(found, root, base, steps):
    for step in steps.values():
        if step.get("type") == "collect" and step.get("code"):
            with contextlib.suppress(OSError, ValueError):
                path = python_step.code_file(base, root, step["code"])
                name = path.relative_to(root).as_posix()
                found.setdefault(name, set()).update(step.get("connections", ()))


def taken(root, base):
    """The code files which a new step of a job in ``base`` may not take, by
    their names from that folder: those which are there, and those which a job
    names although they are not written yet."""
    home, base = Path(root).resolve(), Path(base).resolve()
    found = {
        p.relative_to(base).as_posix()
        for p in base.glob("code/*.py")
        if p.is_file()
    }
    with contextlib.suppress(Exception):
        found |= {
            Path(code).as_posix() for folder, code in jobs_code(home, []) if folder == base
        }
    return sorted(found)


def new_name(root, base, job, step, on_screen):
    """``code/<job>_<step>.py`` for a step which is added to ``job``, numbered
    where another has it: a file which is there, one which a job names, or one
    which was given to a job and is not written yet."""
    home, base = Path(root).resolve(), Path(base).resolve()
    stem = re.sub(r"[\W]+", "_", re.sub(r"(?i)\.ya?ml$", "", job)).strip("_")
    step = re.sub(r"[\W]+", "_", str(step)) or "step"
    stem = "code/" + (stem + "_" if stem else "") + step
    owner = str(base / job)
    record = state_path(home, "code-names.json")
    with _saving:
        try:
            given = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            given = {}
        used = {str(n).removeprefix("./").lower() for n in on_screen}
        used.update(n.lower() for n in taken(home, base))
        name, number = stem + ".py", 1
        while (
            name.lower() in used
            or (base / name).exists()
            or given.get(str(base / name).lower(), owner) != owner
        ):
            number += 1
            name = f"{stem}_{number}.py"
        given[str(base / name).lower()] = owner
        record.parent.mkdir(parents=True, exist_ok=True)
        atomic(record, json.dumps(given, ensure_ascii=False), private=True)
    return name


def shared(root, base, steps):
    """``{code: [job files]}`` for the code of these steps which jobs name, so
    that a file which several jobs use can name them."""
    home = Path(root).resolve()
    users = {}
    for (folder, code), jobs in jobs_code(home, []).items():
        with contextlib.suppress(OSError, ValueError):
            path = python_step.code_file(folder, home, code)
            users.setdefault(path, set()).update(jobs)
    found = {}
    for step in steps.values():
        if step.get("type") in ("python", "collect") and step.get("code"):
            with contextlib.suppress(OSError, ValueError):
                path = python_step.code_file(base, home, step["code"])
                found[step["code"]] = sorted(users.get(path, ()))
    return found


def files(root, documents=()):
    """Every file whose code a job of the project can run, as it is now."""
    home = Path(root).resolve()
    consent = python_consent.read(root)
    found, problems = {}, []
    asked = _asked(home, documents)
    for (base, code), jobs in sorted(jobs_code(home, documents).items(), key=str):
        try:
            path = python_step.code_file(base, home, code)
            listed = python_step.code_files(path, home)
        except (OSError, ValueError) as exc:
            problems.append(str(exc))
            continue
        used = python_step.imported(path, listed, home)
        for name, digest in listed.items():
            item = found.get(name)
            if item is None:
                try:
                    content = (home / name).read_bytes()
                except OSError:
                    continue
                item = found[name] = dict(
                    path=name,
                    lines=len(content.splitlines()),
                    sha256=digest,
                    approved=python_consent.allowed(consent, name, digest),
                    jobs=[],
                )
            # A file which only lies beside the code is not said to be used.
            if name in used:
                item["jobs"] = sorted({*item["jobs"], *jobs})
            if wanted := asked.get(name):
                item["connections"] = wanted
                item["approved"] = item["approved"] and set(wanted) <= set(
                    consent["connections"].get(name, ())
                )
    return [found[name] for name in sorted(found)], sorted(set(problems))


def _site(root, choice):
    """The folders which the chosen Python imports packages from."""
    if choice == "venv":
        lib = Path(root).resolve() / ".venv" / "lib"
        return [str(p) for p in sorted(lib.glob("python*/site-packages"))]
    return [p for p in sys.path if p and Path(p).name == "site-packages"]


def packages(root, listed):
    """The packages which the code files import, and whether they are there."""
    home = Path(root).resolve()
    names, own = set(), {"icebrewer"}
    for item in listed:
        path = home / item["path"]
        own.add(path.stem)
        own.add(path.parent.name)
        try:
            tree = ast.parse(path.read_bytes())
        except (OSError, SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name.partition(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                names.add(node.module.partition(".")[0])
    choice = python_consent.read(root)["interpreter"]
    try:
        python = python_step.interpreter(root)
    except ValueError:
        return []
    site = _site(root, choice)
    found = []
    for name in sorted(names - own - sys.stdlib_module_names):
        if choice == "venv":
            installed = PathFinder.find_spec(name, site) is not None
        else:
            # Looking for a top level package imports nothing.
            installed = importlib.util.find_spec(name) is not None
        item = dict(name=name, installed=installed)
        if not installed:
            item["command"] = python_step.install_command(python, name)
        found.append(item)
    return found


def state(root, documents=()):
    chosen = python_consent.read(root)
    listed, problems = files(root, documents)
    venv = Path(root).resolve() / ".venv" / "bin" / "python"
    return dict(
        enabled=chosen["enabled"],
        interpreter=chosen["interpreter"],
        venv=os.access(venv, os.X_OK),
        version=f"{sys.version_info.major}.{sys.version_info.minor}",
        files=listed,
        problems=problems,
        packages=packages(root, listed),
    )


def question(root, runs):
    """What to ask a person before these jobs run, None where their code may run.
    ``runs`` is ``[(job file, folder of the job, steps)]``. Nothing is run or
    installed."""
    runs = [(job, Path(base), steps) for job, base, steps in runs]
    if not any(python_step.switched_off(s, base, root) for _, base, s in runs):
        return None
    home, wanted = Path(root).resolve(), {}
    for job, base, steps in runs:
        for step in steps.values():
            if step.get("type") not in ("python", "collect") or not step.get("code"):
                continue
            with contextlib.suppress(OSError, ValueError):
                path = python_step.code_file(base, home, step["code"])
                named = path.relative_to(home).as_posix()
                listed = python_step.code_files(path, home)
                used = python_step.imported(path, listed, home)
                # All of them are asked for: none may run until each is allowed.
                for name in {named, *listed}:
                    jobs = wanted.setdefault(name, set())
                    if name in used:
                        jobs.add(job)
    found = state(root, [(base, steps) for _, base, steps in runs])
    found["files"] = [f for f in found["files"] if f["path"] in wanted]
    for item in found["files"]:
        # Also a job whose file has moved names the code which it runs.
        item["jobs"] = sorted({*item["jobs"], *wanted[item["path"]]})
    found["packages"] = packages(root, found["files"])
    return found


def read_file(root, base, code):
    path = python_step.code_file(base, root, code)
    if not path.exists():
        return dict(code=code, text=None, sha256=None)
    content = python_step.read_code(path, code)
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"python: {code} is not UTF-8 text") from exc
    return dict(code=code, text=text, sha256=python_step.digest(content))


def save_file(root, base, code, text, before):
    """Write a code file for the editor. ``before`` is the digest of the text the
    editor read, None for a new file: another change is not written over."""
    if not isinstance(text, str):
        raise ValueError("python: expected the text of the code file")
    path = python_step.code_file(base, root, code)
    with _saving:  # nothing is saved between the comparison and the replacing
        return _replace(root, path, code, text, before)


def _replace(root, path, code, text, before):
    home = Path(root).resolve()
    current = None
    if path.exists():
        current = python_step.digest(python_step.read_code(path, code))
    if current != before:
        raise ValueError(
            f"python: {code} changed since it was opened. Open it again, then save"
        )
    content = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    target, held = writable(path)
    with NamedTemporaryFile(dir=target.parent, prefix=".new-", delete=False) as out:
        try:
            out.write(content)
            out.flush()
            os.chmod(out.name, 0o644)
            keep_as(out.name, held)
            os.replace(out.name, target)
        except BaseException:
            os.unlink(out.name)
            raise
    after = python_step.digest(content)
    python_consent.saved(
        root, path.relative_to(home).as_posix(), current, after
    )
    return dict(code=code, sha256=after)


def _fields(settings):
    return [
        dict(
            name=s.name,
            kind="number" if s.kind == "float" else s.kind,
            whole=s.kind == "number",
            default=s.default,
            **({"choices": list(s.choices)} if s.kind == "choice" else {}),
        )
        for s in settings
    ]


def inspect(text, code):
    """What the function in ``text`` takes, for the fields of the screen."""
    try:
        function = python_step.read_function(text.encode("utf-8"), code)
    except python_step.PythonError as exc:
        return dict(error=str(exc), line=exc.details.get("line"))
    except ValueError as exc:
        return dict(error=str(exc))
    settings = _fields(function.settings)
    return dict(
        inputs=list(function.inputs),
        any_inputs=function.any_inputs,
        settings=settings,
        run_date=function.run_date,
        line=function.line,
    )


def inspect_collect(text, code, connections):
    """As ``inspect``, for the function ``collect``."""
    from . import collect

    try:
        function = collect.read_function(text.encode("utf-8"), code, connections)
    except python_step.PythonError as exc:
        return dict(error=str(exc), line=exc.details.get("line"))
    except ValueError as exc:
        return dict(error=str(exc))
    return dict(
        settings=_fields(function.settings),
        connections=list(function.connections),
        position=function.position,
        run_date=function.run_date,
    )


def try_collect(root, base, body, lang):
    """Run the text of the editor once from the stored position, without saving."""
    from . import collect, preview

    steps, key = body["doc"]["steps"], body["step"]
    step = steps.get(key) or next(iter(collect.nodes(steps)[key].values()))
    title, text = step["collect"], body["text"]
    path = python_step.code_file(base, root, step["code"])
    home = Path(root).resolve()
    name = path.relative_to(home).as_posix()
    # What stands on disk must be allowed. The text was written here.
    found = {}
    if path.parent.is_dir():
        found = python_step.code_files(path, home)
    if path.exists():
        found[name] = python_step.digest(python_step.read_code(path, step["code"]))
    python_step.allow(root, found)
    if new := python_consent.unasked(root, {name: set(step.get("connections", ()))}):
        raise python_step.NotAllowedError(
            f"The code file {name} asks for the connection {', '.join(new[name])}, "
            "which was not allowed. Read the code, then allow it again in the "
            f"editor or with: icebrewer python on{python_step._SERVER}",
            files=sorted(new),
        )
    stop = threading.Event()
    token = str(body.get("id") or "")
    _stops[token] = stop

    def stopped():
        if stop.is_set():
            raise memory.Stopped

    try:
        with (
            connections.project(root),
            memory.monitor(root, job=True),
            memory.until(stopped),
            dates.ensure(body["doc"].get("run_date")) as day,
        ):
            result = collect.try_step(
                steps,
                preview.readonly(root),
                title,
                text,
                base=base,
                project=root,
                run_date=day and day.date.isoformat(),
                shown=_SHOWN,
            )
            return result
    except memory.Stopped:
        return dict(stopped=True)
    finally:
        _stops.pop(token, None)


def positions(root, base, body):
    """Where each collect step of the job has read to."""
    from . import collect, jobs, preview
    from . import resume as recovery

    with jobs.database(root) as db:
        known = jobs.definitions(db)
    job = body.get("job")
    found = known.get(job) if isinstance(job, str) else None
    # A run knows a job by its file, and so does what it stored.
    job = found and recovery.job_file(root, Path(found["path"]))
    steps = body["doc"]["steps"]
    with connections.project(root):
        cat = preview.readonly(root)
        return dict(
            steps=collect.overview(steps, cat, base=base, project=root, job=job),
            new_tables=collect.screen_questions(steps, cat),
            gaps=collect.gaps(steps, cat),
        )


def _inputs(root, base, steps, key, sample):
    """The tables a step is given, calculated as a preview does."""
    from . import engine, preview, step_input

    step = steps[key]
    needed = set()
    for name in step["inputs"]:
        needed |= engine.files.ancestors(steps, name)
    subset = {k: dict(s) for k, s in steps.items() if k in needed}
    doc = dates.inherit(
        pipeline.compile_graph(pipeline.parse(pipeline.render("{}", subset)))
    )
    data = {}
    hints = step_input.job_hints(root, steps)
    report = preview.verify(doc, base, root, sample, keep=data, hints=hints)
    if any(name not in data for name in step["inputs"]):
        raise ValueError(
            report["errors"][0] if report["errors"] else "Preview failed"
        )
    return [(name, data[name]) for name in step["inputs"]]


def try_code(root, base, body, lang):
    """Run the text of the editor on the inputs of its step, without saving."""
    steps, key = body["doc"]["steps"], body["step"]
    step = steps[key]
    code, text = step["code"], body["text"]
    path = python_step.code_file(base, root, code)
    home = Path(root).resolve()
    name = path.relative_to(home).as_posix()
    # What stands on disk must be allowed. The text was written here.
    found = {}
    if path.parent.is_dir():
        found = python_step.code_files(path, home)
    if path.exists():
        found[name] = python_step.digest(python_step.read_code(path, code))
    python_step.allow(root, found)
    stop = threading.Event()
    token = str(body.get("id") or "")
    _stops[token] = stop

    def stopped():
        if stop.is_set():
            raise memory.Stopped

    try:
        with (
            connections.project(root),
            memory.monitor(root, job=True),
            memory.until(stopped),
            dates.ensure(body["doc"].get("run_date")) as day,
        ):
            sample = body.get("sample", 1000)
            tables = _inputs(root, base, steps, key, sample)
            notes = []
            result, output = python_step.call(
                text.encode("utf-8"),
                path,
                name,
                tables,
                step.get("settings") or {},
                project=root,
                limit=step.get("time_limit", python_step.TIME_LIMIT),
                run_date=day and day.date.isoformat(),
                notes=notes,
            )
            from .step_action import tallies

            return dict(
                tallies=tallies([t for _, t in tables], result),
                columns=[dict(name=f.name, type=str(f.type)) for f in result.schema],
                rows=readable(result.slice(0, _SHOWN)).to_pylist(),
                row_count=result.num_rows,
                output=output,
                notes=[translate_error(n, lang) for n in notes],
                inputs=[
                    dict(
                        name=n,
                        rows=t.num_rows,
                        columns=[
                            dict(name=f.name, type=str(f.type)) for f in t.schema
                        ],
                    )
                    for n, t in tables
                ],
            )
    except memory.Stopped:
        return dict(stopped=True)
    finally:
        _stops.pop(token, None)


def stop(token):
    if event := _stops.get(str(token)):
        event.set()
    return {}


# Completion

def _in_string(before):
    """The text of the string literal which ``before`` ends inside, or None."""
    quote = None
    start = i = 0
    while i < len(before):
        c = before[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = None
        elif c in "\"'":
            quote, start = c, i + 1
        elif c == "#":
            return None
        i += 1
    return before[start:] if quote else None


def _column_names(before, typed, inputs):
    """The columns of the input tables, those of the named table first."""
    named = re.findall(r"\b([^\W\d]\w*)\s*(?=\[|\.)", before)
    order = sorted(inputs, key=lambda t: t["name"] not in named[-1:])
    found = {}
    for table in order:
        for column in table.get("columns", ()):
            name = column["name"]
            if name.startswith(typed) and name not in found:
                found[name] = dict(
                    name=name,
                    kind="column",
                    type=column.get("type", ""),
                    table=table["name"],
                )
    return list(found.values())[:_OFFERED]


def _arrow(kind, typed):
    """The attributes of a table, a column or a module of Arrow which start so.

    Arrow is compiled, so reading its files tells little of it. It is one of our
    own dependencies, which may be imported and asked.
    """
    import pyarrow as pa
    import pyarrow.compute as pc

    owner = {
        "table": pa.Table,
        "column": pa.ChunkedArray,
        "arrowgroup": pa.TableGroupBy,
        "schema": pa.Schema,
        "datatype": pa.DataType,
        "pyarrow": pa,
        "pyarrow.compute": pc,
    }[kind]
    names = sorted(
        n for n in dir(owner) if n.startswith(typed) and not n.startswith("_")
    )
    items = []
    for name in names[:_OFFERED]:
        value = getattr(owner, name)
        entry = dict(name=name, kind="function" if callable(value) else "property")
        entry["owner"] = (
            kind if kind.startswith("pyarrow") else f"pyarrow.{owner.__name__}"
        )
        with contextlib.suppress(TypeError, ValueError):
            said = str(inspect_.signature(value))
            entry["signature"] = name + said.replace("(self, ", "(").replace(
                "(self)", "()"
            )
        said = (inspect_.getdoc(value) or "").split("\n\n")
        # The first paragraph of a compiled method repeats its signature.
        if len(said) > 1 and f"{name}(" in said[0]:
            del said[0]
        entry["help"] = said[0][:600]
        items.append(entry)
    return items


# The pandas types, as jedi is told of them.
_PANDAS = {
    "frame": "pandas.DataFrame",
    "series": "pandas.Series",
    "framegroup": "pandas.core.groupby.DataFrameGroupBy",
    "seriesgroup": "pandas.core.groupby.SeriesGroupBy",
    "text": "pandas.core.strings.accessor.StringMethods",
    "time": "pandas.core.indexes.accessors.CombinedDatetimelikeProperties",
}


# Whose a member is, by the class jedi found it in.
_OWNERS = {
    "DataFrame": "pandas.DataFrame",
    "Series": "pandas.Series",
    "DataFrameGroupBy": "pandas.DataFrameGroupBy",
    "SeriesGroupBy": "pandas.SeriesGroupBy",
}


def _owner(full_name):
    """``pandas.DataFrame`` and the like, from the full name jedi gives."""
    within = (full_name or "").rpartition(".")[0]
    if within in ("builtins.str", "pyarrow.compute", "pyarrow"):
        return within.removeprefix("builtins.")
    package, _, name = within.rpartition(".")
    if package.startswith("pandas"):
        return _OWNERS.get(name)
    return "pyarrow.Table" if within == "pyarrow.lib.Table" else None


def _jedi(root, source, line, column, owner=None):
    """What jedi offers at a place of ``source``. No file of the user is
    imported, and nothing of it is run. ``owner`` is whose the members are,
    where the caller knows it."""
    import jedi

    chosen = python_consent.read(root)
    # A project's own environment is looked into only once it is allowed.
    choice = chosen["interpreter"] if chosen["enabled"] else "icebrewer"
    standard = sysconfig.get_paths()
    paths = [
        standard["stdlib"],
        os.path.join(standard["platstdlib"], "lib-dynload"),
        *_site(root, choice),
    ]
    items, prefix = [], 0
    with tempfile.TemporaryDirectory() as empty:
        project = jedi.Project(
            empty,
            sys_path=paths,
            smart_sys_path=False,
            load_unsafe_extensions=False,
        )
        script = jedi.Script(
            code=source,
            project=project,
            environment=jedi.InterpreterEnvironment(),
        )
        with contextlib.suppress(Exception):  # jedi fails on some code
            found = script.complete(line, column)
            found.sort(key=lambda c: (c.name.startswith("_"), c.name.lower()))
            for i, item in enumerate(found[:_OFFERED]):
                prefix = item.get_completion_prefix_length()
                entry = dict(name=item.name, kind=item.type)
                with contextlib.suppress(Exception):
                    if said := owner or _owner(item.full_name):
                        entry["owner"] = said
                if i < _DESCRIBED:
                    with contextlib.suppress(Exception):
                        if signatures := item.get_signatures():
                            entry["signature"] = signatures[0].to_string()
                        entry["help"] = item.docstring(raw=True)[:600]
                items.append(entry)
    return dict(items=items, prefix=prefix)


def _pandas(root, kind, typed):
    """The members of a pandas type, asked in a few lines of our own, so that
    the wait does not grow with the file of the user."""
    if kind == "pandas":
        source = f"import pandas\npandas.{typed}"
        return _jedi(root, source, 2, 7 + len(typed))
    module, _, name = _PANDAS[kind].rpartition(".")
    source = f"from {module} import {name}\ndef f(x: {name}):\n    x.{typed}"
    return _jedi(root, source, 3, 6 + len(typed), _OWNERS.get(name))


def complete(root, text, line, column, inputs=()):
    """What may stand at ``line`` (from 1) and ``column`` (from 0).

    A request which a newer one has overtaken while it waited gives nothing,
    with ``stale``, so that typing never waits for a queue of old answers.
    """
    lines = text.split("\n")
    if not 1 <= line <= len(lines):
        return dict(items=[])
    before = lines[line - 1][:column]
    if (typed := _in_string(before)) is not None:
        return dict(items=_column_names(before, typed, inputs), prefix=len(typed))
    if found := python_types.type_before_dot(text, line, column):
        kind, typed = found
        if kind in ("table", "column", "arrowgroup", "schema", "datatype") or (
            kind.startswith("pyarrow")
        ):
            return dict(items=_arrow(kind, typed), prefix=len(typed))
    else:
        kind = typed = None
    ticket = next(_tickets)
    _newest[0] = ticket
    with _completing:
        if _newest[0] != ticket:
            return dict(items=[], stale=True)
        if kind in _PANDAS or kind == "pandas":
            return _pandas(root, kind, typed)
        return _jedi(root, text, line, column)


def warm(root):
    """Read pandas and jedi once, ahead of the first letter typed."""

    def work():
        with contextlib.suppress(Exception), _completing:
            for kind in ("frame", "series"):
                _pandas(root, kind, "")

    if not _warmed:
        _warmed.append(True)
        threading.Thread(target=work, daemon=True).start()


# The requests of the screens


def request(root, base, body, lang="en"):
    """One request about Python steps: ``body["op"]`` says which. ``base`` is the
    folder of the job."""
    op = body.get("op")
    try:
        if op == "state":
            steps = (body.get("doc") or {}).get("steps") or {}
            return dict(state(root, [(base, steps)]), users=shared(root, base, steps))
        if op == "enable":
            allowed = body["files"]
            if not isinstance(allowed, dict) or not all(
                isinstance(v, str) for v in allowed.values()
            ):
                raise ValueError("python: expected the files and their digests")
            python_consent.enable(root, allowed, body.get("connections"))
            return {}
        if op == "disable":
            python_consent.disable(root)
            return {}
        if op == "interpreter":
            python_consent.choose(root, body["interpreter"])
            return {}
        if op == "name":
            return dict(
                code=new_name(
                    root, base, body["filename"], body["step"], body.get("taken") or []
                )
            )
        if op == "read":
            warm(root)  # a code file is opened: completion comes next
            return read_file(root, base, body["code"])
        if op == "save":
            return save_file(
                root, base, body["code"], body["text"], body.get("sha256")
            )
        if op == "positions":
            return positions(root, base, body)
        if op == "inspect" and body.get("collect"):
            return inspect_collect(
                body["text"],
                body.get("code") or "code.py",
                body.get("connections") or (),
            )
        if op == "inspect":
            return inspect(body["text"], body.get("code") or "code.py")
        if op == "try" and body.get("collect"):
            return try_collect(root, base, body, lang)
        if op == "try":
            return try_code(root, base, body, lang)
        if op == "stop":
            return stop(body.get("id"))
        if op == "complete":
            return complete(
                root,
                body["text"],
                int(body["line"]),
                int(body["column"]),
                body.get("inputs") or (),
            )
    except python_step.NotAllowedError as exc:
        return dict(
            error=translate_error(str(exc), lang), not_allowed=True, **exc.details
        )
    except python_step.PythonError as exc:
        return dict(error=translate_error(str(exc), lang), **exc.details)
    raise ValueError("Unknown request about Python")
