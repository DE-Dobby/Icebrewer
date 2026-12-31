"""Whether a run is asked about before it replaces a table, and with which rows.

Whether: decided from what is kept, without calculating anything. A table which
is replaced is asked about unless the load which gave it its rows ran what is
about to run: the same steps, settings, code files and, where a person picked
another day than the job's own, the same date.

Which rows: only fills the question. Counted from files, saved raw copies and
local tables. No Python, collect code, service or database is run for it, so
behind such a step the run alone can tell.
"""

import json
import re
from contextlib import suppress
from pathlib import Path

from . import (
    connections,
    files,
    hold,
    job_versions,
    jobs,
    pipeline,
    preview,
    raw,
    resume,
    run_date,
    storage,
    table_owners,
)
from .collect import python_step  # Loaded when code is first read.

SHOWN_CHANGES = 6


def compiled(text):
    return pipeline.compile_graph(pipeline.parse(text))


# The settings of a step which are SQL text.
SQL = ("query", "condition", "metrics")
# Quoting which is not followed here: a backslash, a dollar sign, a # comment, a
# quote inside [brackets] and a comment inside a comment.
DOUBT = re.compile(r"""\\|\$|#|\[[^\]]*['"`]|/\*(?:(?!\*/).)*?/\*""", re.S)
# What a line end may stand inside of, in the order it is looked for.
PARTS = re.compile(
    r"""'[^']*'|"[^"]*"|`[^`]*`|--[^\r\n]*?(?=[ \t]*\r?\n|$)|/\*.*?\*/|[ \t]*\r?\n|['"`]|/\*""", re.S
)


def same_sql(text):
    """SQL without the layout which cannot change what it gives: blank space at
    its start and end, CRLF, and blanks at the end of a line. Quoted text stays
    as it is, and so does everything where quoting is not certain."""
    text = text.strip(" \t\r\n")
    if DOUBT.search(text):
        return text
    if any(x in ("'", '"', "`", "/*") for x in PARTS.findall(text)):
        return text
    return PARTS.sub(lambda m: "\n" if m[0].endswith("\n") else m[0], text)


def settings(step):
    return {
        k: same_sql(v) if k in SQL and isinstance(v, str) else v
        for k, v in step.items()
        if k not in ("name", "inputs") and not k.startswith("_")
    }


def recipe(steps, key):
    """What the rows of a step are made of, whatever its steps are called."""
    step = steps[key]
    return [
        json.dumps(settings(step), sort_keys=True, default=str),
        [recipe(steps, k) for k in step.get("inputs", [])],
    ]


def published(record, name):
    return record.get("table") == name and record.get("status") in ("done", "success")


def last_load(root, job, own, name, table):
    """What the run which gave the table its rows ran, as ``(job, code, date)``.
    None where that is not known: another job or a person loaded it, or the run
    or its text is not kept."""
    found, run_id = hold.loaded(table, table.current_snapshot())
    if found is None:
        return None
    snapshot = table.snapshot_by_id(int(found)) or table.current_snapshot()
    if (snapshot.summary or {}).get(files.JOB) != own:
        return None
    with jobs.database(root) as db:
        rows = db.execute(
            "SELECT run_id, steps, revision, sources FROM runs WHERE job=?"
            " ORDER BY rowid DESC",
            (job,),
        )
        latest = wrote = None
        for row in rows:
            if latest is None and any(
                published(x, name) for x in json.loads(row["steps"] or "{}").values()
            ):
                latest = row
            if row["run_id"] == run_id:
                wrote = row
                break
    # A later run which found nothing to change left no snapshot of its own.
    if latest is not None and files.noop(table, latest["run_id"], own) is not None:
        wrote = latest
    # Care of the table rewrote the files and says no run of its own.
    row = wrote if wrote is not None else latest if run_id is None else None
    if row is None or (text := job_versions.read(root, row["revision"])) is None:
        return None
    with suppress(ValueError):
        doc = compiled(text)
        ran = {
            step["code"]: record["code_sha"]
            for key, record in json.loads(row["steps"]).items()
            if "code_sha" in record and "code" in (step := doc["steps"].get(key, {}))
        }
        state = json.loads(row["sources"] or "{}").get(resume.KEY) or {}
        return doc, ran, state.get("run_date")
    return None


def stamp(steps, base):
    """What can be seen here of the code and the files which the steps read. A
    sample which was read with another stamp says nothing of them now."""
    found = []
    for step in steps.values():
        if code := step.get("code"):
            found.append([code, python_step.fingerprint(base, code)])
        if step.get("type") == "file":
            with suppress(Exception):
                pattern = files.pattern_for(base, step["path"])
                if isinstance(pattern, Path):
                    for path in files.matches(pattern, base):
                        stat = path.stat()
                        found.append([str(path), stat.st_size, stat.st_mtime_ns])
    return resume.digest(sorted(map(json.dumps, found)))


def code_changed(steps, keys, base, ran, typed):
    """The names of the steps whose code is not what ran."""
    return [
        k
        for k in keys
        if steps[k]["type"] in ("python", "collect")
        and (code := steps[k].get("code"))
        and (code in typed or python_step.fingerprint(base, code) != ran.get(code))
    ]


def named(steps, key):
    step = steps[key]
    return str(step.get("name") or step.get("table") or key)


def differences(old, doc, new_keys, old_keys, code):
    """What was changed, by step: values which are one word or number are said."""
    before, after, found = old["steps"], doc["steps"], []
    for k in dict.fromkeys([*new_keys, *old_keys]):
        was, now = before.get(k) if k in old_keys else None, None
        now = after.get(k) if k in new_keys else None
        if now is None or was is None:
            steps, kind = (after, "added") if was is None else (before, "removed")
            found.append(dict(name=named(steps, k), kind=kind))
            continue
        a, b = settings(was), settings(now)
        fields = [x for x in dict.fromkeys([*a, *b]) if a.get(x) != b.get(x)]
        plain = [
            x
            for x in fields
            if all(isinstance(v, (str, int, float)) for v in (a.get(x), b.get(x)))
        ]
        for x in plain:
            found.append(
                dict(
                    name=named(after, k),
                    kind="value",
                    field=x,
                    before=str(a[x]),
                    after=str(b[x]),
                )
            )
        if k in code:
            found.append(dict(name=named(after, k), kind="code"))
        elif not plain and (fields or was.get("inputs") != now.get("inputs")):
            found.append(dict(name=named(after, k), kind="changed"))
    if old.get("run_date") != doc.get("run_date"):
        found.append(
            dict(
                kind="rule",
                before=(old.get("run_date") or {}).get("days_ago"),
                after=(doc.get("run_date") or {}).get("days_ago"),
            )
        )
    return found[:SHOWN_CHANGES]


def at_hand(root, base, steps, keys, transform_only, typed):
    """Whether these steps can be calculated from rows which are here, running
    nothing of the person's."""
    local = connections.catalog(root) == "local"
    for k in keys:
        step = steps[k]
        kind = step["type"]
        if kind in ("collect", "python", "embed") or step.get("code") in typed:
            return False
        if kind == "iceberg" and not local:
            return False
        if kind in ("file", "database"):
            if transform_only and step.get("save_raw"):
                if not local:
                    return False
            elif kind == "database" or step.get("only_new"):
                return False
            else:
                with suppress(Exception):
                    if isinstance(files.pattern_for(base, step["path"]), Path):
                        continue
                return False
    return True


def saved_rows(cat, steps, keys, root):
    """Sources which a transform-only run reads from their raw tables."""
    return {
        k: lambda step, record, k=k: raw.saved_copy(cat, step, record, k, root)
        for k in keys
        if steps[k]["type"] in ("file", "database") and steps[k].get("save_raw")
    }


def replaced(steps):
    return {
        step["table"]: key
        for key, step in steps.items()
        if step["type"] == "load" and step.get("mode") == "overwrite"
    }


def above(steps, key):
    wanted = files.ancestors(steps, key)
    return [k for k in steps if k in wanted]


def counts(root, base, asked, going=True):
    """``{table: {before, after}}`` for those whose rows can be counted."""
    doc = compiled(asked["text"])
    steps = doc["steps"]
    transform_only = bool(asked.get("transform_only"))
    typed = set(asked.get("typed") or ())
    found = {}
    for name, key in replaced(steps).items():
        keys = above(steps, key)
        if not going or name not in asked.get("tables", ()):
            continue
        if not at_hand(root, base, steps, keys, transform_only, typed):
            continue
        cat = preview.readonly(root)
        report = preview.verify(
            dict(doc, steps={k: steps[k] for k in keys}),
            base,
            root,
            heads=saved_rows(cat, steps, keys, root) if transform_only else None,
            loads={key},
        )
        said = report["steps"].get(key, {})
        if not report["errors"] and "after" in said:
            found[name] = dict(before=said["current"], after=said["after"])
    return found


def check(root, base, asked, date=None):
    """The tables which are asked about before this run, and why."""
    if asked.get("probe"):
        return {}
    job, path = asked["job"], Path(asked["file"])
    doc = compiled(asked["text"])
    steps = doc["steps"]
    typed = set(asked.get("typed") or ())
    own = resume.job_file(root, path)
    rule = doc.get("run_date")
    today = rule and run_date.today(rule).isoformat()
    chosen = rule and (date or today)
    cat = preview.readonly(root)
    tables, changes, known = [], {}, False
    for name, key in replaced(steps).items():
        item = dict(table=name, current=None, reason="unknown")
        ran = None
        try:
            if not cat or not cat.table_exists(storage.name(name)):
                continue  # A new table has no rows to lose.
            table = cat.load_table(name)
            snapshot = table.current_snapshot()
            if snapshot is None:
                continue
            total = snapshot.summary.get("total-records")
            item["current"] = int(total) if total is not None else None
            ran = last_load(root, job, own, name, table)
        except Exception:
            pass  # What cannot be read is not known, and is asked.
        lines = []
        if ran:
            known = True
            old, code_ran, date_ran = ran
            keys = above(steps, key)
            was = replaced(old["steps"]).get(name)
            before = above(old["steps"], was) if was else []
            code = code_changed(steps, keys, base, code_ran, typed)
            if (
                code
                or was is None
                or old.get("run_date") != rule
                or recipe(old["steps"], was) != recipe(steps, key)
            ):
                item["reason"] = "changed"
                lines = differences(old, doc, keys, before, code)
            elif rule and chosen != today and chosen != date_ran:
                item["reason"] = "date"
            elif asked.get("range"):
                item["reason"] = "range"
            else:
                continue
            if rule and chosen != today and chosen != date_ran:
                lines.append(dict(kind="date", before=date_ran, after=chosen))
        item["others"] = table_owners.request(root, {"table": name}, path)["writers"]
        tables.append(item)
        for line in lines:
            changes[json.dumps(line, sort_keys=True)] = line
    return dict(
        tables=tables,
        first=bool(tables) and not known,
        changes=list(changes.values())[:SHOWN_CHANGES],
        stamp=stamp(steps, base),
    )
