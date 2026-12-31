"""Top-level YAML choices for the local editor."""

import glob
import os
import re
from contextlib import suppress

from . import jobs, own_files, pipeline
from .i18n import strings
from .state import job_id, nfc


def available(root, value):
    stem = re.sub(r"\.ya?ml$", "", value.strip(), flags=re.IGNORECASE)
    if not re.fullmatch(r"[^\W_][\w -]{0,59}", stem):
        raise ValueError(strings("en")["badJobName"])
    with jobs.database(root) as db:
        registered = jobs.definitions(db)
    reserved = {v["path"] for v in registered.values()}
    for n in range(1, 1001):
        suffix = f"-{n}" if n > 1 else ""
        path = root / (stem[: 60 - len(suffix)] + suffix + ".yaml")
        if (
            not path.exists()
            and not path.is_symlink()
            and str(path) not in reserved
            and job_id(path) not in registered
        ):
            return path.name
    raise ValueError(strings("en")["badJobName"])


def candidate(root, filename):
    return read_definition(root, filename) is not None


def read_definition(root, filename):
    """The parsed YAML of a top-level job file, or None for anything else."""
    path = root / filename
    if (
        path.name != filename
        or "\\" in filename
        or path.suffix.lower() not in (".yaml", ".yml")
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > 256 * 1024
        or own_files.refused(path, root)
    ):
        return None
    try:
        doc = pipeline.parse(path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError):
        return None
    if isinstance(doc, dict) and any(
        isinstance(doc.get(key), dict) for key in ("collect", "transform", "serve")
    ):
        return doc
    return None


def searchable(filename, doc):
    """File, job and table names."""
    words = [filename, str(doc.get("name", ""))]
    if isinstance(doc.get("serve"), dict):
        words += map(str, doc["serve"])
    if isinstance(doc.get("collect"), dict):
        words += [
            str(source["save_raw"])
            for source in doc["collect"].values()
            if isinstance(source, dict) and source.get("save_raw")
        ]
    return "\n".join(words).lower()


def discover(root, query=""):
    with jobs.database(root) as db:
        known = {v["path"] for v in jobs.definitions(db).values()}
    files = []
    query = query.strip().lower()
    for path in root.iterdir():
        if path.suffix.lower() not in (".yaml", ".yml") or str(path) in known:
            continue
        try:
            doc = read_definition(root, path.name)
            if doc is not None and query in searchable(path.name, doc):
                files.append(path.name)
        except OSError:
            continue
    # Keep an exact filename ahead of longer matches when the list is capped.
    return sorted(files, key=lambda name: (name.lower() != query, name))


def literal(value):
    """Write a real name so that the file step does not read it as a pattern."""
    return glob.escape(value) if glob.has_magic(value) else value


def composed(folder, path):
    """``path`` as a person would type it, where the disk opens it so too.

    A Mac keeps the Korean names which Finder writes decomposed. A name which
    must be a pattern is matched letter by letter, so it stays as it is.
    """
    short = nfc(path)
    if short != path and not glob.has_magic(short):
        with suppress(OSError):
            if os.path.samefile(os.path.join(folder, short), os.path.join(folder, path)):
                return short
    return path


def readable(path):
    from .formats import DOCUMENTS, extensions

    kind, codec = extensions(path)
    return kind in {".csv", ".tsv", ".json", ".jsonl"} or (
        not codec
        and kind in (".parquet", ".avro", ".orc", *DOCUMENTS)
    )


def suggestions(root, prefix="", *, limit=100, seconds=0.1):
    """Bound work even for broad prefixes on large trees. Skip links entirely."""
    import time
    from pathlib import Path

    deadline = time.monotonic() + seconds
    prefix = nfc(prefix)
    paths = []
    queue = [root]
    inspected = 0
    while queue:
        folder = queue.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    inspected += 1
                    if (
                        inspected > 5000
                        or time.monotonic() >= deadline
                        or len(paths) >= limit
                    ):
                        return dict(paths=sorted(paths), truncated=True)
                    if entry.name.startswith(".") or entry.is_symlink():
                        continue
                    path = Path(entry.path)
                    name = path.relative_to(root).as_posix()
                    # A real name with [, * or ? must not be read as a pattern.
                    typed = (nfc(name), nfc(literal(name)))
                    if entry.is_dir(follow_symlinks=False):
                        if any(
                            prefix.startswith(n + "/") or n.startswith(prefix)
                            for n in typed
                        ):
                            queue.append(path)
                    elif (
                        any(n.startswith(prefix) for n in typed)
                        and entry.is_file(follow_symlinks=False)
                        and readable(path)
                        and not own_files.own(path)
                    ):
                        paths.append(literal(composed(root, name)))
        except OSError:
            continue
    return dict(paths=sorted(paths), truncated=False)


# A folder of the drawer comes in parts, and a search looks no further than this.
PART, SCAN, SEARCH = 100, 20000, 1.0


def folder_listing(base, folder="", query="", offset=0):
    """One folder under ``base``, or what under it holds ``query``.

    Hidden names, which the state folder has too, and links are left out, so
    nothing outside ``base`` can be reached.
    """
    import time

    result = dict(folder="", entries=[], total=0, truncated=False, problem="")
    parts = [p for p in folder.split("/") if p]
    target = base
    for part in parts:
        target = target / part
        if part.startswith(".") or "\\" in part or target.is_symlink():
            return dict(result, problem="missing")
    asked = nfc(query.strip()).casefold()
    deadline = time.monotonic() + SEARCH
    found, queue, inspected = [], [target], 0
    while queue and not result["truncated"]:
        current = queue.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    inspected += 1
                    if inspected > SCAN or (asked and time.monotonic() >= deadline):
                        result["truncated"] = True
                        break
                    if entry.name.startswith(".") or entry.is_symlink():
                        continue
                    name = os.path.relpath(entry.path, base).replace(os.sep, "/")
                    directory = entry.is_dir(follow_symlinks=False)
                    if directory and asked:
                        queue.append(entry.path)
                        continue
                    if not directory and not (
                        entry.is_file(follow_symlinks=False) and readable(entry.name)
                        and not own_files.own(entry.path)
                    ):
                        continue
                    shown = nfc(name if asked else entry.name)
                    if asked and asked not in shown.casefold():
                        continue
                    found.append((not directory, shown.casefold(), shown, name))
        except OSError:
            # A folder which cannot be read says so only when it was asked for.
            if current == target:
                missing = not os.path.isdir(current)
                return dict(result, problem="missing" if missing else "denied")
    found.sort()
    offset = max(0, int(offset))
    result["total"] = len(found)
    result["folder"] = "/".join(parts)
    result["entries"] = [
        dict(name=shown, dir=not file, path=literal(composed(base, name)) if file else name)
        for file, _, shown, name in found[offset : offset + PART]
    ]
    return result
