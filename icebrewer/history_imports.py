"""The files of the project which the code of a Python step imports.

The code is read and never run. A Python step looks for what it imports in the
folder of its own file first, so that is where the search starts, also for what
a helper file imports. What cannot be told this way is reported, not guessed:
each entry is {"file", "line", "name", "why"}, with ``why`` one of "missing",
"dynamic", "refused", "compiled", "unread" and "many".
"""

import ast
import importlib.metadata
import os
import sys
from functools import cache, lru_cache
from pathlib import Path

from .disk_names import actual, twins
from .state import nfc

MOST = 200  # Helper files of one step file.
COMPILED = (".so", ".pyd", ".pyc")
# Calls which load code by a name or a text which is only known while running.
LOADERS = {
    "__import__",
    "import_module",
    "spec_from_file_location",
    "run_path",
    "run_module",
    "addsitedir",
    "exec",
    "eval",
}


def joined(*parts):
    return "/".join(part for part in parts if part)


def parent(path):
    return path.rpartition("/")[0]


class Disk:
    """The files of a project. ``held`` is {path: bytes} which count instead of
    what is on the disk, such as the files of a record."""

    def __init__(self, root, largest, held=None):
        self.root = Path(root)
        self.largest = largest
        self.held = held or {}
        self.folders = {path.rsplit("/", n)[0] for path in self.held
                        for n in range(1, path.count("/") + 1)}
        self.seen = {}

    def entries(self, folder):
        """{name: entry} by the composed name, as an import names it."""
        if folder not in self.seen:
            place = actual(self.root, folder) if folder else self.root
            try:
                with os.scandir(place) as found:
                    entries = list(found)
            except OSError:
                entries = []
            self.seen[folder] = {}
            for entry in entries:
                if self.seen[folder].setdefault(nfc(entry.name), entry) != entry:
                    raise twins(folder, nfc(entry.name))
        return self.seen[folder]

    def kind(self, path):
        """"file", "dir", "refused" for a link or a large file, or None."""
        if path in self.held:
            return "file"
        entry = self.entries(parent(path)).get(path.rpartition("/")[2])
        if entry is None:
            return "dir" if path in self.folders else None
        try:
            if entry.is_symlink():
                return "refused"
            if entry.is_dir():
                return "dir"
            return "file" if entry.stat().st_size <= self.largest else "refused"
        except OSError:
            return "refused"

    def compiled(self, folder, name):
        return any(
            found.startswith(name + ".") and found.endswith(COMPILED)
            for found in self.entries(folder)
        )

    def read(self, path):
        if path in self.held:
            return self.held[path]
        try:
            return actual(self.root, path).read_bytes()
        except OSError:
            return None


class Held(Disk):
    """Only the given files, with nothing of the disk."""

    def __init__(self, files):
        super().__init__(".", 0, files)

    def entries(self, folder):
        return {}


@cache
def installed_names():
    return frozenset(importlib.metadata.packages_distributions())


def installed(files, name):
    """Whether this is a module of Python or of an installed package."""
    if name in sys.stdlib_module_names or name in installed_names():
        return True
    if isinstance(files, Held):
        return False
    return any(
        (site / name).is_dir() or (site / (name + ".py")).is_file()
        for site in files.root.glob(".venv/lib/python*/site-packages")
    )


@lru_cache(maxsize=512)
def statements(data):
    """((line, level, module, names)) and ((line, call)) of a source, or None
    where it is not Python."""
    try:
        tree = ast.parse(data)
        nodes = list(ast.walk(tree))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    imports, dynamic = [], []
    for node in nodes:
        if isinstance(node, ast.Import):
            imports += [(node.lineno, 0, item.name, ()) for item in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = tuple(item.name for item in node.names if item.name != "*")
            imports.append((node.lineno, node.level, node.module or "", names))
        elif isinstance(node, ast.Call):
            called = node.func
            name = getattr(called, "id", None) or getattr(called, "attr", None)
            # "eval" and "exec" of an object are methods of something else.
            if name in LOADERS and not (
                name in ("eval", "exec") and isinstance(called, ast.Attribute)
            ):
                dynamic.append((node.lineno, name))
        elif (
            isinstance(node, ast.Attribute)
            and node.attr == "path"
            and getattr(node.value, "id", None) == "sys"
        ):
            dynamic.append((node.lineno, "sys.path"))
    return tuple(sorted(imports)), tuple(sorted(dynamic))


class Search:
    def __init__(self, files, start):
        self.files = files
        self.start = start
        self.home = parent(start)  # What Python searches first.
        self.queue = [start]
        self.unfound = []

    def report(self, at, name, why):
        file, line = at
        item = dict(file=file, line=line, name=name, why=why)
        if item not in self.unfound:
            self.unfound.append(item)

    def add(self, path, at, name):
        if path in self.queue:
            return
        if len(self.queue) > MOST:
            self.report(at, name, "many")
        else:
            self.queue.append(path)

    def resolve(self, folder, parts, at, name, *, sure=True):
        """Take in the files of one module. Returns its folder where it is a
        package, True where it is found otherwise, and None where nothing of it
        is in ``folder``. ``sure`` False is a name which may also be no module."""
        for place, part in enumerate(parts):
            child = joined(folder, part)
            module = child + ".py"
            kind = self.files.kind(child)
            if kind == "dir":
                init = self.files.kind(child + "/__init__.py")
                if init == "file":
                    self.add(child + "/__init__.py", at, name)
                    folder = child
                    continue
                if init == "refused":
                    self.report(at, name, "refused")
                    return True
            if self.files.compiled(folder, part):
                self.report(at, name, "compiled")
                return True
            found = self.files.kind(module)
            if found == "file":
                self.add(module, at, name)
                return True  # What follows is inside of that module.
            if found == "refused" or kind == "refused":
                self.report(at, name, "refused")
                return True
            if kind != "dir":
                if place == 0:
                    return None
                if sure:
                    self.report(at, name, "missing")
                return True
            folder = child
        return folder

    def follow(self, path):
        data = self.files.read(path)
        found = None if data is None else statements(data)
        if found is None:
            self.report((path, 0), path, "unread")
            return
        imports, dynamic = found
        for line, call in dynamic:
            self.report((path, line), call, "dynamic")
        for line, level, module, names in imports:
            at = path, line
            parts = module.split(".") if module else []
            said = "." * level + module
            if level:
                # The step file itself belongs to no package.
                folder = parent(path)
                for _ in range(level - 1):
                    folder = parent(folder) if folder else None
                    if folder is None:
                        break
                if path == self.start or folder is None:
                    self.report(at, said, "missing")
                    continue
                package = self.resolve(folder, parts, at, said) if parts else folder
                if parts and package is None:
                    self.report(at, said, "missing")
            else:
                package = self.resolve(self.home, parts, at, said)
                if package is None:
                    if parts[0] != "icebrewer" and not installed(self.files, parts[0]):
                        self.report(at, said, "missing")
                    continue
            if isinstance(package, str):
                for name in names:
                    self.resolve(package, [name], at, name, sure=False)


def follow(files, start):
    """(paths of the files which ``start`` imports, also through them, and what
    could not be told)."""
    search = Search(files, start)
    for path in search.queue:  # It grows while it is read.
        search.follow(path)
    return search.queue[1:], search.unfound
