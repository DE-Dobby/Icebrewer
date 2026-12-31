"""A transform step whose table is made by a function in a file of the project.

The file is read without running it to learn what the function takes. It runs
only where the owner of the computer switched Python on for the project, in a
process of its own with a time limit, which can be stopped and whose memory is
counted with the run. A process of its own is no sandbox: the code may do all
that the user may do.
"""

import ast
import contextlib
import hashlib
import json
import os
import selectors
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import memory, own_files, python_consent
from .python_error import PythonError, _Output

TIME_LIMIT = 600
_LONGEST = 86400
_FILES = 500
_CODE_SIZE = 1 << 20
_IMPORTABLE = (".py", ".pyc", ".so", ".pyd")
_CHILD = str(Path(__file__).with_name("python_child.py"))
_MARK = "ICEBREWER_PYTHON_RUN"
# Where the name of a package to install differs from the name imported.
_PACKAGES = {
    "sklearn": "scikit-learn",
    "PIL": "pillow",
    "cv2": "opencv-python",
    "yaml": "PyYAML",
    "bs4": "beautifulsoup4",
    "dateutil": "python-dateutil",
}


class NotAllowedError(PythonError):
    """The code was not run, as the owner has not allowed it."""

    needs_person = True


@dataclass(frozen=True)
class Setting:
    name: str
    kind: str  # number, float, text, choice, date or column
    default: object
    choices: tuple = ()


@dataclass(frozen=True)
class Function:
    inputs: tuple  # parameter names which take the input tables, in order
    frames: tuple  # for each of them, whether it asks for a pandas DataFrame
    settings: tuple
    any_inputs: bool = False  # *tables
    run_date: bool = False
    line: int = 0


def _named(node):
    """The last name of ``a.b.c`` or ``a``."""
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else None


def _annotation(node):
    """The annotation without ``| None`` and ``Optional[...]``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        with contextlib.suppress(SyntaxError):
            node = ast.parse(node.value, mode="eval").body
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        sides = [
            side
            for side in (node.left, node.right)
            if not (isinstance(side, ast.Constant) and side.value is None)
        ]
        if len(sides) == 1:
            return _annotation(sides[0])
    if isinstance(node, ast.Subscript) and _named(node.value) == "Optional":
        return _annotation(node.slice)
    return node


def _value(node):
    if isinstance(node, ast.Call) and _named(node.func) == "date" and not node.keywords:
        return date(*(ast.literal_eval(a) for a in node.args))
    return ast.literal_eval(node)


def _setting(name, annotation, default, file):
    problem = ValueError(
        f"{file}: the setting {name} needs a type and a default which the screen "
        "can show: int, float, str, bool, date, Column or Literal[...]"
    )
    try:
        value = _value(default)
    except (ValueError, TypeError, SyntaxError, OverflowError) as exc:
        raise problem from exc
    node = _annotation(annotation) if annotation is not None else None
    if isinstance(node, ast.Subscript) and _named(node.value) == "Literal":
        items = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        try:
            choices = tuple(ast.literal_eval(item) for item in items)
        except (ValueError, TypeError, SyntaxError) as exc:
            raise problem from exc
        return Setting(name, "choice", value, choices)
    kind = _named(node) if node is not None else None
    if kind is None and node is None:
        kind = type(value).__name__
    kinds = {"int": "number", "float": "float", "str": "text", "date": "date"}
    if kind == "bool":
        return Setting(name, "choice", value, (True, False))
    if kind == "Column":
        return Setting(name, "column", value)
    if kind in kinds:
        return Setting(name, kinds[kind], value)
    raise problem


def read_function(source, file):
    """What ``run`` takes, read from the text of the file without running it."""
    try:
        tree = ast.parse(source, filename=file)
    except SyntaxError as exc:
        raise PythonError(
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
        and node.name == "run"
    ]
    if not found or isinstance(found[-1], ast.AsyncFunctionDef):
        raise ValueError(f"{file}: write a function def run(table) in the file")
    node = found[-1]
    args = node.args
    positional = [*args.posonlyargs, *args.args]
    defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    inputs, frames, settings, takes_date = [], [], [], False
    keyword = zip(args.kwonlyargs, args.kw_defaults)
    for arg, default in [*zip(positional, defaults), *keyword]:
        if arg.arg == "run_date":
            takes_date = True
        elif default is None and arg in positional:
            inputs.append(arg.arg)
            annotation = arg.annotation and _annotation(arg.annotation)
            frames.append(annotation is not None and _is_frame(annotation))
        elif default is None:
            raise ValueError(f"{file}: give the setting {arg.arg} a default")
        else:
            settings.append(_setting(arg.arg, arg.annotation, default, file))
    any_inputs = args.vararg is not None
    if any_inputs:
        annotation = args.vararg.annotation
        frames.append(annotation is not None and _is_frame(annotation))
    if not inputs and not any_inputs:
        raise ValueError(f"{file}: run must take at least one input table")
    return Function(
        tuple(inputs),
        tuple(frames),
        tuple(settings),
        any_inputs,
        takes_date,
        node.lineno,
    )


def _is_frame(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.rpartition(".")[2] == "DataFrame"
    return _named(node) == "DataFrame"


def _given(setting, value, file):
    """A value from the job file, checked against the type in the code."""
    name, kind = setting.name, setting.kind
    wrong = ValueError(f"{file}: the setting {name} needs another kind of value")
    if value is None:
        if setting.default is None:
            return None
        raise wrong
    if kind == "number":
        if type(value) is not int:
            raise wrong
        return int(value)
    if kind == "float":
        if type(value) not in (int, float) and not isinstance(value, float):
            raise wrong
        return float(value)
    if kind == "choice":
        for choice in setting.choices:
            if value == choice and isinstance(value, bool) == isinstance(choice, bool):
                return choice
        raise ValueError(
            f"{file}: the setting {name} must be one of "
            + ", ".join(str(c) for c in setting.choices)
        )
    if kind == "date":
        if isinstance(value, date):
            return value.isoformat()
        try:
            return date.fromisoformat(str(value)).isoformat()
        except ValueError:
            raise wrong from None
    if not isinstance(value, str):
        raise wrong
    return str(value)


def arguments(function, values, file, run_date=None):
    """The settings to pass to ``run``: ``{name: [kind, value]}``."""
    known = {s.name: s for s in function.settings}
    if unknown := [n for n in values if n not in known]:
        raise ValueError(f"{file}: run has no setting {unknown[0]}")
    named = {}
    for name, setting in known.items():
        if name in values:
            value = _given(setting, values[name], file)
        else:
            value = setting.default
            if isinstance(value, date):
                value = value.isoformat()
        named[name] = [setting.kind, value]
    if function.run_date and run_date is not None:
        named["run_date"] = ["date", run_date]
    return named


# The files


def code_file(base, project, code):
    """The file a step names, relative to the folder of its job. It must be a
    Python file inside the project, reached without a symbolic link."""
    home = Path(project).resolve()
    if not isinstance(code, str) or not code or "\0" in code:
        raise ValueError("python: name a .py file inside the project")
    if os.path.isabs(code) or not code.endswith(".py"):
        raise ValueError(f"python: {code} must be a relative path to a .py file")
    path = Path(os.path.normpath(Path(base).resolve() / code))
    if not path.is_relative_to(home):
        raise ValueError(f"python: {code} is outside the project")
    part = home
    for name in path.relative_to(home).parts:
        part /= name
        if part.is_symlink():
            raise ValueError(f"python: {code} goes through a symbolic link")
    own_files.refuse(path, home)
    return path


def read_code(path, code):
    try:
        with open(path, "rb") as source:
            content = source.read(_CODE_SIZE + 1)
    except OSError as exc:
        raise ValueError(f"python: cannot read the code file {code}") from exc
    if len(content) > _CODE_SIZE:
        raise ValueError(f"python: {code} is larger than 1 MB")
    return content


def digest(content):
    return hashlib.sha256(content).hexdigest()


def code_files(path, project):
    """Every file which the code of ``path`` can import from its own folder, by
    its name inside the project, with a digest. These are what the owner allows."""
    home = Path(project).resolve()
    found = {}
    for folder, folders, names in os.walk(path.parent):
        folder = Path(folder)
        # No import can name a folder with a dot in its name, such as .venv or
        # lib/python3.13. Every other folder is looked into.
        folders[:] = sorted(n for n in folders if "." not in n)
        linked = [n for n in folders if (folder / n).is_symlink()]
        for name in sorted(names):
            # Nor a cache file of __pycache__, such as x.cpython-313.pyc.
            cached = folder.name == "__pycache__" and name.count(".") > 1
            if name.endswith(_IMPORTABLE) and not cached:
                if (folder / name).is_symlink():
                    linked.append(name)
                    continue
                if len(found) == (most := _FILES):
                    raise ValueError(
                        f"python: more than {most} code files beside {path.name}. "
                        "Put the code in a folder of its own, such as code/"
                    )
                with open(folder / name, "rb") as source:
                    found[(folder / name).relative_to(home).as_posix()] = (
                        hashlib.file_digest(source, "sha256").hexdigest()
                    )
        if linked:
            raise ValueError(
                "python: a symbolic link beside the code cannot be used: "
                + (folder / linked[0]).relative_to(home).as_posix()
            )
    return found


def imported(path, listed, project):
    """Which of the ``listed`` files of ``code_files`` the code of ``path`` is,
    or imports by a statement, directly or through another. Code is read as text."""
    home = Path(project).resolve()
    # Each file by the module which an import finds it as, from the code's folder.
    modules = {}
    for name in listed:
        *folders, last = (home / name).relative_to(path.parent).parts
        stem = last.partition(".")[0]
        if folders[-1:] == ["__pycache__"]:
            folders = folders[:-1]
        parts = folders if stem == "__init__" else [*folders, stem]
        modules.setdefault(tuple(parts), []).append(name)
    start = path.relative_to(home).as_posix()
    found, todo = {start}, [start]
    while todo:
        file = home / todo.pop()
        if file.suffix != ".py":
            continue
        try:
            tree = ast.parse(file.read_bytes())
        except (OSError, SyntaxError, ValueError):
            continue
        package = file.relative_to(path.parent).parts[:-1]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                wanted = [tuple(a.name.split(".")) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                above = package[: len(package) + 1 - node.level] if node.level else ()
                module = (*above, *(node.module.split(".") if node.module else ()))
                wanted = [module, *((*module, a.name) for a in node.names)]
            else:
                continue
            for parts in wanted:
                # A package runs before what lies in it.
                for end in range(len(parts) + 1):
                    for name in modules.get(parts[:end], []):
                        if name not in found:
                            found.add(name)
                            todo.append(name)
    return found


def fingerprint(base, code):
    """What decides whether a result of this code may be used again: the file and
    those it can import from its folder."""
    path = Path(os.path.normpath(Path(base or ".").resolve() / code))
    try:
        files = code_files(path, path.parent)
        files[path.name] = digest(read_code(path, code))
    except (OSError, ValueError):
        return None  # Running the step says what is wrong.
    return digest(json.dumps(files, sort_keys=True).encode())


def interpreter(project):
    """The Python which runs the code of this project."""
    if python_consent.read(project)["interpreter"] != "venv":
        return sys.executable
    found = Path(project).resolve() / ".venv" / "bin" / "python"
    if not os.access(found, os.X_OK):
        raise ValueError(
            "python: the project has no .venv to run with. Create one, or choose "
            "the Python of Icebrewer in the settings"
        )
    return str(found)


def install_command(python, module):
    name = module.partition(".")[0]
    return f"{python} -m pip install {_PACKAGES.get(name, name)}"


_SERVER = (
    ". On a server, run that as a step of the deployment, or set "
    "ICEBREWER_PYTHON=trust for the process which runs the job"
)


def allow(project, files):
    """Refuse to run files which the owner has not allowed as they are."""
    changed = python_consent.unapproved(project, files)
    if changed is None:
        raise NotAllowedError(
            "Python code is switched off for this project on this computer: "
            f"{', '.join(sorted(files))}. Read the code, then switch it on in the "
            f"editor or with: icebrewer python on{_SERVER}",
            files=sorted(files),
        )
    if changed:
        raise NotAllowedError(
            f"The code file {', '.join(changed)} changed outside the editor. Read "
            f"it, then allow it again in the editor or with: icebrewer python on"
            f"{_SERVER}",
            files=changed,
        )


def _takes(function, count, name):
    if count < len(function.inputs) or (
        count > len(function.inputs) and not function.any_inputs
    ):
        raise ValueError(
            f"{name}: run takes {len(function.inputs)} input table(s) and the step "
            f"gives {count}"
        )


def check(step, base, project):
    """What saving a job checks of a Python step: its code is read as text and
    never imported or run, so it needs no switch."""
    path = code_file(base, project, step["code"])
    content = read_code(path, step["code"])
    code_files(path, project)
    name = path.relative_to(Path(project).resolve()).as_posix()
    function = read_function(content, name)
    _takes(function, len(step["inputs"]), name)
    arguments(function, step.get("settings", {}), name)


def _files_of(step, base, project):
    """The code files a step can run, as they are now."""
    path = code_file(base, project, step["code"])
    files = code_files(path, project)
    name = path.relative_to(Path(project).resolve()).as_posix()
    files[name] = digest(read_code(path, step["code"]))
    return files


def allow_steps(steps, base, project):
    """Refuse a run before anything is loaded where one of its steps would not
    be allowed to run, naming every file."""
    files = {}
    for step in steps:
        files.update(_files_of(step, base, project))
    allow(project, files)


def switched_off(steps, base, project):
    """Whether these steps hold code which would not run here now."""
    for step in steps.values():
        if step.get("type") not in ("python", "collect"):
            continue
        try:
            allow(project, _files_of(step, base, project))
            if step["type"] == "collect":
                path = code_file(base, project, step["code"])
                name = path.relative_to(Path(project).resolve()).as_posix()
                if python_consent.unasked(project, {name: step["connections"]}):
                    return True
        except NotAllowedError:
            return True
        except (OSError, ValueError):
            pass
    return False


# Running


def _marked(mark):
    """Processes started by this run, also those which left its process group."""
    import psutil

    found = []
    for process in psutil.process_iter(["uids"]):
        if not process.info["uids"] or process.info["uids"].real != os.getuid():
            continue
        # Any process of the user is looked at, also one which ends just then:
        # psutil on macOS can say that with a SystemError.
        with contextlib.suppress(psutil.Error, OSError, SystemError):
            if process.environ().get(_MARK) == mark:
                found.append(process)
    return found


def _end(child, seen, mark):
    """Kill the process, its group and everything known to come from it."""
    import psutil

    # Once more while it lives: after that, one in a session of its own is no
    # longer known as its.
    with contextlib.suppress(psutil.Error):
        for process in psutil.Process(child.pid).children(recursive=True):
            seen[process.pid] = process
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(child.pid, signal.SIGKILL)
    for process in [*seen.values(), *_marked(mark)]:
        with contextlib.suppress(psutil.Error):
            process.kill()
    child.wait()


def _watch(child, limit, mark, output, reply):
    """Wait for the reply of the child, keeping what it prints, until it comes,
    the child ends or it must. Returns whether it ran too long."""
    import psutil

    from .jobs import check_stop

    seen = {}
    end = time.monotonic() + limit
    looked = 0
    parent = psutil.Process(child.pid)
    with selectors.DefaultSelector() as ready:
        os.set_blocking(child.stdout.fileno(), False)
        ready.register(child.stdout, selectors.EVENT_READ)

        def drain(wait):
            if not ready.get_map():
                time.sleep(wait)
                return False
            if not ready.select(wait):
                return False
            data = child.stdout.read(1 << 16)
            if data:
                output.add(data)
            elif data is not None:
                ready.unregister(child.stdout)
            return bool(data)

        def look():
            with contextlib.suppress(psutil.Error):
                for process in parent.children(recursive=True):
                    seen[process.pid] = process

        try:
            with memory.child(child.pid):
                while child.poll() is None and not reply.exists():
                    drain(0.05)
                    if time.monotonic() > looked + 0.2:
                        looked = time.monotonic()
                        look()
                    check_stop()
                    memory.check()
                    if time.monotonic() > end:
                        return True
            look()
            # What is still on its way. A process left behind may hold the pipe.
            for _ in range(1000):
                if not drain(0):
                    break
            return False
        finally:
            _end(child, seen, mark)


def run(step, tables, *, base, project, run_date=None, notes=None):
    """Call the function of a step on ``tables``, pairs of input step and Arrow
    table in the order of the step. Returns ``(table, output)``."""
    code = step["code"]
    path = code_file(base, project, code)
    content = read_code(path, code)
    files = code_files(path, project)
    name = path.relative_to(Path(project).resolve()).as_posix()
    files[name] = digest(content)
    allow(project, files)
    return call(
        content,
        path,
        name,
        tables,
        step.get("settings", {}),
        project=project,
        limit=step.get("time_limit", TIME_LIMIT),
        run_date=run_date,
        notes=notes,
    )


def spawn(python, folder, limit, project, mark, output, data=None):
    """Run the child on the request of ``folder`` until it has answered, it
    ends or ``limit`` seconds have passed. ``data`` is what it reads on its
    standard input, which holds secrets and so is in no file, no argument and
    no variable. Returns whether it ran too long and its exit status."""
    environment = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("ICEBREWER_")
        and k not in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP")
    }
    environment.update(
        {
            _MARK: mark,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPYCACHEPREFIX": str(folder / "pycache"),
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    # -P: nothing is imported from the folder of the runner itself.
    child = subprocess.Popen(
        [python, "-P", _CHILD, str(folder / "request.json")],
        stdin=subprocess.DEVNULL if data is None else subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=Path(project).resolve(),
        env=environment,
        start_new_session=True,
        bufsize=0,
    )
    try:
        if data is not None:
            # The child reads all of it before any code of the project runs.
            with contextlib.suppress(BrokenPipeError), child.stdin as pipe:
                view = memoryview(data)
                while view:
                    view = view[pipe.write(view) :]
        late = _watch(child, limit, mark, output, folder / "reply.json")
    except BaseException:
        if child.poll() is None:
            _end(child, {}, mark)
        raise
    finally:
        child.stdout.close()
    return late, child.returncode


def call(
    content, path, name, tables, settings, *, project, limit, run_date=None, notes=None
):
    """Run ``content`` as the file ``path``. The caller has asked ``allow``."""
    import pyarrow as pa

    function = read_function(content, name)
    count = len(tables)
    _takes(function, count, name)
    values = arguments(function, settings, name, run_date)
    if function.run_date and "run_date" not in values:
        raise ValueError(f"{name}: run takes run_date, and the job needs run_date")
    for setting_name, (kind, value) in values.items():
        if kind == "column" and value is not None:
            if not any(value in t.column_names for _, t in tables):
                raise ValueError(
                    f"{name}: the setting {setting_name} names the column {value}, "
                    "which no input has"
                )
    given = [
        dict(name=k, rows=t.num_rows, columns=t.column_names) for k, t in tables
    ]
    python = interpreter(project)
    frames = [*function.frames[: len(function.inputs)]]
    if function.any_inputs:
        frames += [function.frames[-1]] * (count - len(function.inputs))
    mark = uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="icebrewer-python-") as folder:
        folder = Path(folder)
        request = dict(
            path=str(path),
            source=str(folder / "code"),
            settings=values,
            frames=frames,
            inputs=[],
            result=str(folder / "result.arrow"),
            reply=str(folder / "reply.json"),
            parent=os.getpid(),
        )
        (folder / "code").write_bytes(content)
        for i, (_, table) in enumerate(tables):
            file = folder / f"input{i}.arrow"
            with pa.OSFile(str(file), "wb") as out:
                with pa.ipc.new_file(out, table.schema) as writer:
                    writer.write_table(table)
            request["inputs"].append(dict(file=str(file)))
            memory.check()
        (folder / "request.json").write_text(json.dumps(request), encoding="utf-8")
        output = _Output()
        late, status = spawn(python, folder, limit, project, mark, output)

        shown = dict(output=output.text(), inputs=given, file=name)
        seen = ", ".join(
            f"{g['name']} ({g['rows']} rows, {len(g['columns'])} columns)"
            for g in given
        )
        if late:
            raise PythonError(
                f"Python code in {name} ran longer than {limit} seconds", **shown
            )
        try:
            reply = json.loads((folder / "reply.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise PythonError(
                f"Python code in {name} ended the process without a result "
                f"(exit status {status})",
                **shown,
            ) from None
        if "refused" in reply:
            if returned := reply.get("returned"):
                shown["returned"] = returned
            raise PythonError(f"{name}: {reply['refused']}", **shown)
        if error := reply.get("error"):
            if module := error.get("module"):
                raise PythonError(
                    f"Python code in {name} needs the package {module}. Install it "
                    f"with: {install_command(python, module)}",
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
            if error["type"] == "SystemExit":
                what = "the code called exit()"
            else:
                what = f"{error['type']}: {error['message']}"
            place = f"{where} line {line}" if line else where
            if column := error.get("column"):
                shown["missing_column"] = column
            raise PythonError(
                f"Python error in {place}: {what}. Inputs: {seen}",
                error_file=where,
                line=line,
                locals=error.get("locals", {}),
                type=error["type"],
                **shown,
            )
        with pa.OSFile(str(folder / "result.arrow"), "rb") as source:
            result = pa.ipc.open_file(source).read_all()
        if notes is not None:
            notes.extend(_note(kind, column) for kind, column in reply["notes"])
        memory.check(result.nbytes)
        return result, output.text()


_NOTES = {
    "emptyText": "Column {column} holds no value, so it is kept as text",
    "keptWhole": "Column {column} holds whole numbers with empty values, which "
    "pandas turns into decimals. It is kept as whole numbers",
    "nowDecimal": "Column {column} was whole numbers and is now decimal",
    "lostDecimal": "Column {column} was an exact decimal and is now an "
    "approximate one",
    "nowTime": "Column {column} was a date and is now a date with a time",
    "lostZone": "Column {column} lost its time zone",
    "nanEmpty": "Column {column}: pandas cannot tell NaN from an empty value, "
    "so both are empty",
    "otherType": "Column {column} could not keep the type it had in the input",
}


def _note(kind, column):
    return _NOTES[kind].format(column=column)
