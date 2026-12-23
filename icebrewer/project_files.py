"""Top-level YAML choices for the local editor."""

import glob
import re
import unicodedata

from . import jobs, pipeline
from .i18n import strings
from .state import digest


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


def job_id(path):
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", path.stem):
        return path.stem
    return "job_" + digest(unicodedata.normalize("NFC", path.name).encode())[:16]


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
    ):
        return None
    try:
        doc = pipeline.parse(path.read_text())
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


def readable(path):
    from .formats import extensions

    kind, codec = extensions(path)
    return kind in {".csv", ".tsv", ".json", ".jsonl"} or (
        not codec
        and kind in {".parquet", ".avro", ".orc", ".md", ".markdown", ".txt", ".pdf"}
    )


def suggestions(root, prefix="", *, limit=100, seconds=0.1):
    """Bound work even for broad prefixes on large trees. Skip links entirely."""
    import os
    import time
    from pathlib import Path

    deadline = time.monotonic() + seconds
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
                    written = literal(name)
                    if entry.is_dir(follow_symlinks=False):
                        if any(
                            prefix.startswith(n + "/") or n.startswith(prefix)
                            for n in (name, written)
                        ):
                            queue.append(path)
                    elif (
                        (name.startswith(prefix) or written.startswith(prefix))
                        and entry.is_file(follow_symlinks=False)
                        and readable(path)
                    ):
                        paths.append(written)
        except OSError:
            continue
    return dict(paths=sorted(paths), truncated=False)
