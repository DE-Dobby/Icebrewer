"""Why a job fails now, and what a proposed repair rests on.

Everything said as evidence is counted here, over data of this computer: old
values of a column which is gone, beside the values of a new one in the same
rows. The AI takes no part in it.
"""

import json
import re

import pyarrow as pa
import pyarrow.compute as pc

from . import (
    ai_edit,
    ai_sources,
    combine,
    files,
    formats,
    jobs,
    memory,
    preview,
    snapshots,
    step_action,
    storage,
)
from .ai_calc import cells, source_of

SHOWN = 5
TABLES, OTHER_FILES = 50, 10
ID_LIKE = re.compile(r"(?i)(^|_)(id|no|code|key)$|번호$|코드$")


def history(root, job):
    """The newest run of the job, and the columns each step's source had in the
    newest run which succeeded."""
    latest, columns = None, {}
    if not job or not (root / ".icebrewer" / "jobs.db").exists():
        return latest, columns
    from .source_schema import restore

    with jobs.database(root) as db:
        rows = db.execute(
            "SELECT status, steps FROM runs WHERE job=? ORDER BY rowid DESC LIMIT 50",
            (job,),
        ).fetchall()
    for row in rows:
        steps = json.loads(row["steps"] or "{}")
        if latest is None:
            latest = dict(status=row["status"], steps=steps)
        if row["status"] != "success":
            continue
        for key, record in steps.items():
            if key not in columns and (found := record.get("source_schema")):
                columns[key] = restore(found)
    return latest, columns


def failure(graph, calc):
    """The first step which cannot be calculated or breaks a rule, and why."""
    for key, error in calc.errors.items():
        return key, error
    for load, checks in calc.checks.items():
        for check in checks:
            if not check["ok"]:
                above = graph[load]["inputs"][0]
                return above, check.get("error", "A check failed")
    if calc.other:
        return None, calc.other[0]
    return None, None


def named_columns(error):
    found = step_action.problem(error or "").get("column")
    return [found] if found else []


def narrowed(root, base, graph, calc, changes):
    """Without a run to remember the columns by, every column which the job
    does not name looks new. Data which still has the lost one tells which of
    them were there before."""
    for source, change in changes.items():
        if change["old"] is not None:
            continue
        for _, rows in old_data(root, base, graph, source, change["missing"][0]):
            new = [n for n in change["new"] if n not in rows.column_names]
            change["new"] = new or change["new"]
            break
    return changes


def column_changes(graph, calc, remembered, error):
    """For each source which changed: the columns which are gone and new."""
    found = {}
    text = json.dumps(graph, ensure_ascii=False, default=str)
    lacking = named_columns(error)
    for key, step in graph.items():
        if step["type"] not in ("file", "database", "iceberg") or key not in calc.data:
            continue
        now = calc.data[key].schema
        old = remembered.get(key)
        if old is not None:
            gone = [n for n in old.names if n not in now.names]
            new = [n for n in now.names if n not in old.names]
        else:
            gone = [n for n in lacking if n not in now.names and n in text]
            new = [
                n for n in now.names
                if not re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text)
            ] if gone else []
        if gone:
            found[key] = dict(missing=gone, new=new, old=old)
    return found


def kind_of(dtype):
    if pa.types.is_dictionary(dtype):
        dtype = dtype.value_type
    if pa.types.is_integer(dtype) or pa.types.is_floating(dtype) or pa.types.is_decimal(dtype):
        return "number"
    if pa.types.is_temporal(dtype):
        return "time"
    if pa.types.is_boolean(dtype):
        return "boolean"
    return "text"


def unique_in(table, name):
    column = table[name]
    if not len(column) or column.null_count:
        return False
    try:
        return len(pc.unique(column)) == len(column)
    except pa.ArrowException:
        return False


def old_data(root, base, graph, source, missing):
    """(name, rows) of data on this computer which still has the column."""
    cat = preview.readonly(root)
    if cat is not None:
        first = [s["table"] for s in graph.values() if s["type"] == "load"]
        first += [s["save_raw"] for s in graph.values() if s.get("save_raw")]
        names = list(dict.fromkeys([*first, *ai_sources.table_names(cat, TABLES)]))
        for name in names[:TABLES]:
            try:
                if not cat.table_exists(name):
                    continue
                table = cat.load_table(name)
                if missing not in table.schema().as_arrow().names:
                    continue
                with storage.reading(name, table):
                    rows = memory.scan(
                        snapshots.scan(table, table.metadata.current_snapshot_id)
                    )
            except memory.LimitExceeded:
                raise
            except Exception:
                continue
            yield name, rows
    step = graph[source]
    if step["type"] != "file" or "://" in step["path"]:
        return
    # Another file beside it, such as the one of an earlier day.
    current = base / step["path"]
    folder = current.parent
    while not folder.is_dir() and folder != folder.parent:
        folder = folder.parent
    ending = formats.extensions(step["path"])[0]
    others = sorted(
        (p for p in folder.glob("*") if p.is_file() and not p.is_symlink()
         and formats.extensions(p)[0] == ending and p != current
         and not p.name.startswith((".", "~$"))),
        key=lambda p: -p.stat().st_mtime,
    )
    for path in others[:OTHER_FILES]:
        try:
            options = {k: step[k] for k in formats.CSV_OPTIONS if k in step}
            rows = files.read(
                dict(options, type="file", path=path.name, _paths=[path]),
                base,
                formats.read_file,
            )
        except memory.LimitExceeded:
            raise
        except Exception:
            continue
        if missing in rows.column_names:
            yield path.name, rows


def compared(old, new, key, missing, other):
    """Rows which both have, and whether the two columns agree in them."""
    left = old.select([key, missing]).rename_columns(["k", "a"])
    right = new.select([key, other]).rename_columns(["k", "b"])
    kinds = [left["k"].type, right["k"].type]
    if kinds[0] != kinds[1]:
        common = combine.comparable(*kinds)
        if common is None:
            return None
        left = left.set_column(0, "k", left["k"].cast(common))
        right = right.set_column(0, "k", right["k"].cast(common))
    joined = left.join(right, "k", join_type="inner")
    if not len(joined):
        return None
    a, b = joined["a"], joined["b"]
    if a.type != b.type:
        common = combine.comparable(a.type, b.type)
        a, b = (a.cast(common), b.cast(common)) if common else (
            a.cast(pa.string()), b.cast(pa.string()))
    equal = pc.or_(
        pc.fill_null(pc.equal(a, b), False), pc.and_(pc.is_null(a), pc.is_null(b))
    )
    joined = joined.append_column("e", equal).sort_by("k")
    sample = cells(joined.slice(0, SHOWN))
    for row in sample:
        row[3] = row[3] in ("true", "True", True)
    return dict(
        compared=len(joined),
        equal=pc.sum(equal).as_py() or 0,
        sample=sample,
        values=len(pc.unique(joined["a"])),
        filled=len(joined) - joined["a"].null_count,
    )


def row_pair(root, base, graph, calc, source, missing, candidates):
    """The best found comparison of the old column with each new one."""
    new = calc.data[source]
    found = {}
    for name, old in old_data(root, base, graph, source, missing):
        # A column the old data already had is no new name for the lost one.
        others = [c for c in candidates if c not in old.column_names]
        keys = [
            k for k in old.column_names
            if k in new.column_names and k != missing and k not in others
        ]
        keys.sort(key=lambda k: (not ID_LIKE.search(k), k))
        key = next(
            (k for k in keys if unique_in(old, k) and unique_in(new, k)), None
        )
        if key is None:
            continue
        for other in others:
            if kind_of(old.schema.field(missing).type) != kind_of(new.schema.field(other).type):
                continue
            try:
                result = compared(old, new, key, missing, other)
            except (pa.ArrowException, KeyError, ValueError):
                continue
            if result is None:
                continue
            item = dict(old=missing, new=other, key=key, source=name, **result)
            best = found.get(other)
            score = lambda i: (i["equal"] / i["compared"], i["compared"])
            if best is None or score(item) > score(best):
                found[other] = item
    return found


def result_pairs(root, graph, calc, taken=()):
    """The draft's result beside what the table holds, where both have rows of
    the same group."""
    cat = preview.readonly(root)
    pairs = []
    if cat is None:
        return pairs
    for load, step in graph.items():
        if step["type"] != "load":
            continue
        above = source_of(graph, load)
        if above not in calc.data or not cat.table_exists(step["table"]):
            continue
        parent = graph.get(above, {})
        keys = step.get("key")
        if parent.get("type") == "aggregate":
            groups = parent.get("group_by")
            keys = list(groups) if isinstance(groups, dict) else [
                g.strip().strip('"') for g in str(groups).split(",") if g.strip()
            ]
        keys = [keys] if isinstance(keys, str) else keys
        if not keys:
            continue
        table = cat.load_table(step["table"])
        with storage.reading(step["table"], table):
            old = memory.scan(snapshots.scan(table, table.metadata.current_snapshot_id))
        new = calc.loaded.get(load, calc.data[above])
        if not all(k in old.column_names and k in new.column_names for k in keys):
            continue
        only = measures_of(graph, above, taken)
        for column in new.column_names:
            if only and column not in only:
                continue  # A value which never reads the new column says nothing.
            if column in keys or column not in old.column_names:
                continue
            if kind_of(new.schema.field(column).type) != "number":
                continue
            try:
                left = old.select([*keys, column]).rename_columns([*keys, "a"])
                right = new.select([*keys, column]).rename_columns([*keys, "b"])
                for i, key in enumerate(keys):
                    common = left[key].type
                    if right[key].type != common:
                        right = right.set_column(i, key, right[key].cast(common))
                joined = left.join(right, keys, join_type="inner")
                if not len(joined):
                    continue
                a, b = joined["a"], joined["b"].cast(joined["a"].type, safe=False)
                equal = pc.fill_null(pc.equal(a, b), False)
                if pa.types.is_floating(a.type):
                    near = pc.less(pc.abs(pc.subtract(a, b)), 1e-9)
                    equal = pc.fill_null(near, False)
                joined = joined.append_column("e", equal).sort_by(
                    [(keys[0], "descending")]
                )
                sample = cells(joined.slice(0, SHOWN))
            except (pa.ArrowException, KeyError, ValueError):
                continue
            n = len(keys)
            pairs.append(dict(
                old=column,
                new=column,
                key=", ".join(keys),
                source=step["table"],
                compared=len(joined),
                equal=pc.sum(equal).as_py() or 0,
                sample=[
                    [", ".join(map(str, row[:n])), row[n], row[n + 1], row[n + 2] == "true"]
                    for row in sample
                ],
            ))
    return pairs


def measures_of(graph, above, taken):
    """The measures of a group step which read the new columns, where nothing
    else does; else none, as every value then rests on them."""
    step = graph.get(above, {})
    if step.get("type") != "aggregate":
        return set()
    said = lambda name, text: re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)
    rest = [
        {n: v for n, v in s.items() if n not in ("name", "inputs", "metrics", "x", "y")}
        for s in graph.values()
        if s["type"] not in ("file", "database", "iceberg")
    ]
    if any(said(name, str(rest)) for name in taken):
        return set()
    metrics = ai_edit.metric_lines(step["metrics"])
    return {k for k, v in metrics.items() if any(said(n, v) for n in taken)}


def used_instead(changes, before_text, after_text):
    """{missing: the new column which the draft reads in its place}."""
    said = lambda name, text: re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)
    found = {}
    for source in changes.values():
        taken = [n for n in source["new"] if said(n, after_text) and not said(n, before_text)]
        gone = [n for n in source["missing"] if said(n, before_text) and not said(n, after_text)]
        if len(taken) == 1 and len(gone) == 1:
            found[gone[0]] = taken[0]
    return found
