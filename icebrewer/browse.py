"""Names, sizes and times for the editor's file chooser. Never file contents.

Only the folder that was asked for is opened. Nothing below it is scanned.
"""

import os
import re
from pathlib import Path

from . import own_files
from .formats import extensions
from .project_files import composed, literal, readable
from .state import nfc

LIMIT = 1000  # Rows returned. A filter searches the whole folder.
SCAN = 100_000


def folded(name):
    return nfc(name).casefold()


def utf8(name):
    try:
        name.encode()
    except UnicodeEncodeError:
        return False
    return True


def start(project, path):
    """The folder of the current path, or its closest existing parent."""
    if not path or "://" in path:
        return project
    plain = re.sub(r"\[([*?\[])\]", r"\1", path)  # Undo glob.escape.
    target = Path(os.path.normpath(project / plain))
    # The last parent is "/", so one of them is a folder.
    return next(f for f in (target, *target.parents) if os.path.isdir(f))


def prefix(project, folder):
    """What goes before a name: relative inside the project, otherwise absolute."""
    for target in (folder, folder.resolve()):
        if target.is_relative_to(project):
            inside = target.relative_to(project).as_posix()
            return "" if inside == "." else inside + "/"
    return str(folder).rstrip("/") + "/"


def listing(root, folder="", path="", query=""):
    project = Path(root).resolve()
    target = (
        Path(os.path.normpath(project / folder)) if folder else start(project, path)
    )
    result = dict(
        folder=str(target),
        project=str(project),
        home=str(Path.home()),
        entries=[],
        patterns=[],
        total=0,
        truncated=False,
    )
    found, suffixes, unusable = [], {}, set()
    try:
        before = prefix(project, target)
        with os.scandir(target) as entries:
            for count, entry in enumerate(entries):
                if count >= SCAN:
                    result["truncated"] = True
                    break
                if entry.name.startswith("."):
                    continue
                try:
                    directory = entry.is_dir()
                    # Broken links, sockets and pipes are neither.
                    if not directory and not (
                        entry.is_file() and readable(entry.name)
                    ):
                        continue
                    if not directory and own_files.own(os.path.join(target, entry.name)):
                        continue
                except OSError:
                    continue
                found.append((not directory, folded(entry.name), entry.name, entry))
                if not directory:
                    suffix = entry.name[-len("".join(filter(None, extensions(entry.name)))) :]
                    suffixes[suffix] = suffixes.get(suffix, 0) + 1
                    if not utf8(entry.name):
                        unusable.add(suffix)
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return dict(result, problem="missing")
    except (OSError, RuntimeError):
        return dict(result, problem="denied")
    if query:
        needle = folded(query)
        found = [item for item in found if needle in item[1]]
    result["total"] = len(found)
    result["truncated"] = result["truncated"] or len(found) > LIMIT
    for is_file, _, name, entry in sorted(found, key=lambda item: item[:3])[:LIMIT]:
        try:
            status = entry.stat()
        except OSError:
            continue
        item = dict(
            name=name.encode(errors="replace").decode(),
            dir=not is_file,
            size=status.st_size if is_file else None,
            modified=int(status.st_mtime),
        )
        if utf8(name):
            item["value"] = (
                literal(composed(project, before + name))
                if is_file
                else str(target / name)
            )
        result["entries"].append(item)
    if utf8(before):
        folder = literal(composed(project, before))
        result["patterns"] = [
            dict(type=suffix, count=count, value=folder + "*" + suffix)
            for suffix, count in sorted(suffixes.items())
            if suffix not in unusable
        ]
    return result
