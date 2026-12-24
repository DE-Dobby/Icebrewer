"""Replay a baseline transform graph on this target's exact source batches."""

import sqlite3
from contextlib import closing
from pathlib import Path

from .state import sqlite_store, state_path, utf8_text
from . import chosen, engine, files
from .schema import check_schema
from .pipeline import compile_graph, parse, require


def lookup(root, target):
    db = state_path(root.resolve(), "jobs.db")
    require(db.exists(), f"Unknown job {target}")
    with (
        sqlite_store(db),
        closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn,
    ):
        check_schema(conn)
        job = conn.execute(
            "SELECT version,path FROM jobs WHERE id=?", (target,)
        ).fetchone()
    require(job, f"Unknown job {target}")
    text, path = job
    return text, Path(path)


def definition(root, target):
    if isinstance(target, Path):
        text = utf8_text(target)
        base = target.resolve().parent
    else:
        text, path = lookup(root, target)
        base = path.parent
    return compile_graph(parse(text)), base


def signature(step, base):
    spec = {k: v for k, v in step.items() if k != "name"}
    if step["type"] == "file":
        pattern = files.pattern_for(base, step["path"])
        spec["path"] = str(pattern.resolve()) if isinstance(pattern, Path) else pattern
    return spec


def replay(baseline, original, steps, key, data, base, cat, sample=None):
    doc, folder = baseline
    previous = doc["steps"]
    order = engine.order(previous)
    name = steps[key]["table"]
    load = next(
        (k for k, s in previous.items() if s["type"] == "load" and s["table"] == name),
        None,
    )
    require(load, f"Missing baseline target {name}")
    sources, aliases = {}, {}
    # A run of the baseline may read a file column as text where this one does
    # not, when the steps decide it.
    changed = set()
    if any(s.get("columns") for s in [*previous.values(), *original.values()]):
        then = files.reading_hints(previous, cat)
        now = files.reading_hints(original, cat)
        changed = {k for k in then if k in now and then[k] != now[k]}

    # prepare() can clone only_new ancestors. Walk the original and bound
    # graphs together so a sibling target's pending files cannot leak in.
    pending = [(key, key)]
    seen = set()
    while pending:
        k, alias = pending.pop()
        if (k, alias) in seen:
            continue
        seen.add((k, alias))
        if original[k]["type"] in ("file", "database", "iceberg"):
            sources[k] = data[alias]
            aliases[k] = alias
        pending.extend(
            zip(
                original[k].get("inputs", []),
                steps[alias].get("inputs", []),
                strict=True,
            )
        )

    needed = files.ancestors(previous, load)
    values = {}
    for k in order:
        if k not in needed:
            continue
        s = previous[k]
        deps = s.get("inputs", [])
        match s["type"]:
            case "file" | "database" | "iceberg":
                require(
                    k in sources
                    and signature(s, folder) == signature(original[k], base),
                    f"Different baseline source {k}",
                )
                values[k] = sources[k]
                if k in changed and not s.get("save_raw"):
                    key = aliases[k]
                    step = files.with_hints({key: steps[key]}, {key: then[k]})[key]
                    values[k] = files.read(step, base, engine.read_file, sample, {})
            case "load" | "check":
                values[k] = values[deps[0]]
            case "split":
                from .documents import split

                values[k] = split(
                    values[deps[0]],
                    dict(s, _parts=chosen.of_step(previous, k)),
                    base,
                )
            case "embed":
                from .vectors import embed

                values[k] = embed(values[deps[0]], previous, k, cat, {}, True)
            case _:
                values[k] = engine.transform(s, {d: values[d] for d in deps}, {})
    return values[load]


def stamps(pattern, base):
    return {
        str(p): files.stamp(p) if isinstance(p, Path) else p.identity
        for p in files.matches(pattern, base)
    }
