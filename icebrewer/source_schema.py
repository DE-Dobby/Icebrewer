"""Schema observations from already materialized sources. Never store row data."""

import base64
import hashlib
import json
import os
from pathlib import Path

import pyarrow as pa

from . import connections, database, files, memory, run_date, snapshots
from .state import nfc, sqlite_store, state_path


def identity(step, base):
    settings = {
        k: v
        for k, v in step.items()
        if k not in ("name", "inputs") and not k.startswith("_")
    }
    if step["type"] == "file":
        pattern = files.key_for(base, step["path"])
        if isinstance(pattern, Path):
            settings["path"] = str(pattern.resolve())
    elif step["type"] == "database":
        value = os.getenv(database.PREFIX + step["connection"].upper())
        if value:
            url, port = database.connection_url(value)
            settings["endpoint"] = [
                url.scheme,
                url.hostname,
                port,
                url.path,
                url.username,
            ]
        else:
            item = connections.config()["items"].get(step["connection"].lower())
            if item:
                settings["destination"] = connections.validate(item)
            settings["endpoint"] = ["", None, None, "", None]
    else:
        settings["catalog"] = connections.catalog()
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


def observe(observations, key, step, base, schema):
    if observations is None or step["type"] not in ("file", "database", "iceberg"):
        return
    # Exclude file and field metadata, including user-defined Parquet annotations.
    fields = pa.schema([(f.name, f.type) for f in schema])
    observations[key] = {
        "settings": identity(step, base),
        "columns": {f.name: str(f.type) for f in fields},
        "arrow": base64.b64encode(fields.serialize()).decode(),
    }


def restore(item):
    return pa.ipc.read_schema(pa.BufferReader(base64.b64decode(item["arrow"])))


def latest(db):
    found = {}
    for row in db.execute("SELECT started, steps FROM runs ORDER BY rowid DESC"):
        for step in json.loads(row["steps"]).values():
            if item := step.get("source_schema"):
                found.setdefault(item["settings"], (item, row["started"]))
    return found


def remembered(root, step, observed=None):
    """What a past run or this editor found in all of a source, or None."""
    import sqlite3
    from contextlib import closing

    settings = identity(step, root)
    for item in (observed or {}).values():
        if item["settings"] == settings:
            return restore(item)
    dbpath = state_path(root.resolve(), "jobs.db")
    if dbpath.exists():
        with (
            sqlite_store(dbpath),
            closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)) as db,
        ):
            db.row_factory = sqlite3.Row
            if saved := latest(db).get(settings):
                return restore(saved[0])


def local_schema(root, step):
    """Resolve only project-local files, without following directory links."""
    import fnmatch
    import glob
    from . import formats, lineage, parts, project_files

    pattern = Path(run_date.fill_path(step["path"]))
    if (
        pattern.is_absolute()
        or not pattern.parts
        or any(part.startswith(".") for part in pattern.parts)
    ):
        raise ValueError("Choose a visible project-relative path")

    names, endings = pattern.parts, None
    if listed := formats.ENDINGS.search(names[-1]):  # As a run reads it.
        endings = {f".{e.lower()}" for e in listed[1].split(",")}
        names = (*names[:-1], names[-1][: listed.start()] + ".*")

    def visit(folder, parts):
        first, *rest = parts
        if first == "**" and rest:
            yield from visit(folder, rest)
        # A written name is spelled as a run would spell it.
        listed = (
            folder.iterdir()
            if glob.has_magic(first)
            else map(Path, files.named(str(folder), first))
        )
        for path in listed:
            if (
                path.name.startswith(".")
                or path.is_symlink()
                or not fnmatch.fnmatchcase(
                    nfc(path.name), nfc(first)
                )
            ):
                continue
            if rest and path.is_dir():
                yield from visit(path, parts if first == "**" else rest)
            elif not rest and path.is_file() and project_files.readable(path):
                yield path

    paths = sorted(
        path
        for path in set(visit(root, names))
        if not endings
        or path.suffix.lower() in endings
        and not path.name.startswith("~$")
    )
    if not paths:
        raise ValueError("No matching project files")
    try:
        if all(
            formats.extensions(path)[0]
            in (".parquet", ".orc", ".avro", *formats.DOCUMENTS)
            for path in paths
        ):
            return parts.schema(
                [
                    lineage.file_schema(
                        root, dict(step, path=str(p.relative_to(root))), paths=[p]
                    )
                    for p in paths
                ],
                paths,
            )
        # Delimited and JSON files do not have typed headers. Infer with the
        # execution reader, then discard every value before returning.
        return files.read(
            dict(step, _paths=paths), root, formats.read_file, schema_only=True
        ).schema
    except memory.LimitExceeded:
        raise
    except Exception:
        # Arrow errors may contain cell contents or absolute paths.
        raise ValueError(
            "Cannot read the file schema. Check file settings in Preview."
        ) from None


def describe(root, submitted, key, observed=None):
    """Plan against schemas only. Never execute a transform or open a database source."""
    from . import combine, lineage, new_columns, pipeline, preview, storage

    steps = {
        k: {
            name: value
            for name, value in s.items()
            if not name.startswith("_") and name not in ("x", "y")
        }
        for k, s in submitted.items()
    }
    info = dict(columns=[], inputs={}, needs_preview=False)

    def columns(schema):
        return [
            dict(
                name=f.name, type="unknown" if pa.types.is_null(f.type) else str(f.type)
            )
            for f in schema
        ]

    cache = {}
    active = set()
    cat = preview.readonly(root)
    steps = new_columns.mark(steps, steps)

    def resolve(k):
        if k in cache:
            return cache[k]
        if k in active:
            raise ValueError("Cycle in step inputs")
        active.add(k)
        try:
            schema = infer(k)
            cache[k] = schema
            return schema
        finally:
            active.remove(k)

    def infer(k):
        step = steps[k]
        kind = step["type"]
        if kind == "file" and not step["path"].startswith("s3://"):
            memory.step(k)
            return local_schema(root, step)
        if kind in ("database", "file"):
            if (schema := remembered(root, step, observed)) is not None:
                return schema
            if kind == "database" and step.get("table") and not step.get("query"):
                # For a named relation the drivers can obtain column metadata
                # with FETCH 0 or LIMIT 0. Never submit arbitrary user SQL here.
                try:
                    return database.read(step, sample=0).schema
                except database.SourceError:
                    pass
            info["needs_preview"] = True
            return None
        if kind == "iceberg":
            if not cat:
                raise ValueError("Unknown Iceberg table")
            table = cat.load_table(storage.name(step["table"]))
            if step.get("snapshot"):
                snap = table.snapshot_by_id(int(step["snapshot"]))
                if snap is None:
                    raise ValueError("Unknown snapshot")
                return snapshots.schema(table, snap.snapshot_id).as_arrow()
            return table.schema().as_arrow()
        schemas = {}
        for dep in step.get("inputs", []):
            schema = resolve(dep)
            if k == key:
                info["inputs"][dep] = columns(schema) if schema is not None else []
            if schema is not None:
                schemas[dep] = schema
        if kind == "python":
            # Only running the code would tell its columns, and this runs none.
            info["needs_preview"] = True
            return None
        if not schemas or any(dep not in schemas for dep in step["inputs"]):
            return None
        if kind == "aggregate":
            raw = pipeline.encode({k: step}, {})["transform"][k]
            step = pipeline.transform(raw, False)
        if kind == "join":
            pairs = combine.pairs(step.get("key"))
            left, right = step["inputs"]
            for a, b in pairs.items():
                if a not in schemas[left].names or b not in schemas[right].names:
                    raise ValueError("Choose a key from each input")
        if kind == "union":
            return combine.union(
                step, {d: s.empty_table() for d, s in schemas.items()}
            ).schema
        return lineage.transform(step, schemas)[0]

    try:
        # Incomplete unrelated nodes must not prevent input discovery.
        if cat:
            relevant = {
                k: s
                for k, s in steps.items()
                if s.get("type") != "load" or s.get("table")
            }
            try:
                steps = files.text_hints(relevant, cat, tolerant=True)
            except (ValueError, KeyError, TypeError):
                pass
        # A file without typed headers is read whole, as Preview reads it.
        with memory.monitor(root):
            schema = resolve(key)
        if schema is not None:
            info["columns"] = columns(schema)
    except ValueError as exc:
        info["error"] = str(exc)
    except Exception:
        info["error"] = "Cannot determine columns. Check the step in Preview."
        info["needs_preview"] = True
    return info
