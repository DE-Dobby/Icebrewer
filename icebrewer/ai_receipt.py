"""The numbers which come with a change: what is different, and of each table
its rows and the sums of its amounts, before and after. Counted on this
computer from the calculation of both; the model has no part in it."""

import glob
import os
from datetime import datetime
from decimal import Decimal

import pyarrow as pa
import pyarrow.compute as pc

from . import ai_about, ai_calc, ai_draft, ai_edit, ai_sums, ai_tables, jobs, memory, preview, snapshots, storage
from .ai_about import say

SHOWN = 8
# A stored table larger than this is not read for a receipt, which says nothing
# of what it holds: a receipt neither slows nor fails a request.
ROWS, BYTES = 2_000_000, 128 * 2**20


def said_changes(graph, now, differences, lang):
    """One short line for each thing which is different."""
    name = lambda steps, k: steps[k].get("name") or steps[k].get("table") or k
    found = [
        say(lang, "aiChangeAdded", what=ai_about.phrase(graph, k, {}, lang) or name(graph, k))
        for k in differences["added"] if graph[k]["type"] not in ("load", "check")
    ]
    found += [
        say(lang, "aiChangeTable", table=graph[k]["table"])
        for k in differences["added"] if graph[k]["type"] == "load"
    ]
    for key in differences["changed"]:
        if only := what_differs(graph, now, key, name(now, key), lang):
            found += only
            continue
        before = ai_about.phrase(now, key, {}, lang)
        after = ai_about.phrase(graph, key, {}, lang)
        if before and after and before != after:
            found.append(say(lang, "aiChangeStep", step=name(now, key), before=before, after=after))
        elif graph[key]["type"] == "load" and now[key].get("table") != graph[key]["table"]:
            found.append(say(
                lang, "aiChangeStep", step=say(lang, "aiChangeSavedAs"),
                before=now[key]["table"], after=graph[key]["table"],
            ))
        else:
            found.append(say(lang, "aiChangeSettings", step=name(graph, key)))
    for item in differences["removed"]:
        found.append(say(lang, "aiChangeRemoved", step=item["name"]))
    for item in differences["job"]:
        found.append(say(lang, "aiChangeSettings", step=item["setting"]))
    return found[:SHOWN]


def what_differs(graph, now, key, step, lang):
    """Of a condition or of what is worked out: only what was added or taken
    away. [] where it has to be said as a whole."""
    old, new = now[key], graph[key]
    if old.get("type") != new.get("type"):
        return []
    if new["type"] == "filter":
        was, is_ = (ai_about.parts_of(s.get("condition", "")) for s in (old, new))
        if was is None or is_ is None:
            return []
        sql = lambda parts: {p.sql(): p for p in parts}
        was, is_ = sql(was), sql(is_)
        added = [p for k, p in is_.items() if k not in was]
        gone = [p for k, p in was.items() if k not in is_]
        words = lambda parts: " AND ".join(p.sql(dialect="postgres") for p in parts)
        if added and not gone:
            return [say(lang, "aiChangeCondition", step=step, what=words(added))]
        if gone and not added:
            return [say(lang, "aiChangeConditionGone", step=step, what=words(gone))]
        if added:
            return [say(lang, "aiChangeStep", step=step, before=words(gone), after=words(added))]
    if new["type"] == "aggregate" and old.get("group_by") == new.get("group_by"):
        was, is_ = (ai_edit.metric_lines(s.get("metrics") or {}) for s in (old, new))
        found = [
            say(lang, "aiChangeMetric", step=step, what=f"{n} = {v}")
            for n, v in is_.items() if was.get(n) != v
        ]
        found += [
            say(lang, "aiChangeMetricGone", step=step, what=n) for n in was if n not in is_
        ]
        return found
    return []


class Stored:
    """What the tables hold, read once: what a receipt says was there before.
    No row is kept, only counts, sums, first and last days and the keys."""

    def __init__(self, root, base=None):
        self.root, self.base, self.found = root, base or root, {}

    def table(self, name):
        """(rows, their totals, the first and last of each day column), or None
        where there is no such table, it is too large or it cannot be read."""
        if name not in self.found:
            rows = self._read(name)
            self.found[name] = None if rows is None else dict(
                rows=len(rows), totals=ai_calc.totals(rows), days=days_of(rows)
            )
        return self.found[name]

    def keys(self, name, columns):
        """The keys of the rows a table holds, or None."""
        if (name, columns) not in self.found:
            rows = self._read(name, columns=columns)
            self.found[name, columns] = None if rows is None else set(
                zip(*(rows[c].to_pylist() for c in columns))
            )
        return self.found[name, columns]

    def _read(self, name, snapshot=None, columns=None):
        try:
            catalog = preview.readonly(self.root)
            if catalog is None or not catalog.table_exists(name):
                return None
            table = catalog.load_table(name)
            held = table.current_snapshot()
            said = held.summary.additional_properties if held and held.summary else {}
            if (
                int(said.get("total-records") or 0) > ROWS
                or int(said.get("total-files-size") or 0) > BYTES
            ):
                return None
            with storage.reading(name, table):
                return memory.scan(snapshots.scan(
                    table, snapshot or table.metadata.current_snapshot_id,
                    **({"selected_fields": columns} if columns else {}),
                ))
        except Exception:  # Nothing is claimed of what cannot be read.
            return None

    def moved(self, now, load):
        """Whether the data the job reads differs from what the last load of
        ``load`` read: True, False, or None where that cannot be known."""
        try:
            catalog = preview.readonly(self.root)
            summary = catalog.load_table(now[load]["table"]).current_snapshot().summary
            run = summary.additional_properties.get("run-id", "").partition("~")[0]
            with jobs.database(self.root) as db:
                found = db.execute(
                    "SELECT started FROM runs WHERE run_id=?", (run,)
                ).fetchone()
            since = datetime.fromisoformat(found["started"]).timestamp()
            known = True
            for key in ai_about.chain(now, load):
                step = now[key]
                if step.get("inputs"):
                    continue
                changed = self._changed(catalog, step, since)
                if changed:
                    return True
                known = known and changed is False
            return False if known else None
        except Exception:
            return None

    def _changed(self, catalog, step, since):
        """One source, since a run which began at ``since``."""
        if step["type"] == "iceberg":
            if "snapshot" in step:
                return False
            last = catalog.load_table(step["table"]).current_snapshot()
            return last.timestamp_ms / 1000 > since
        path = str(step.get("path") or "")
        if step["type"] != "file" or not path or "://" in path:
            return None
        path = os.path.join(self.base, os.path.expanduser(path))
        one = os.path.isfile(path)
        found = [path] if one else glob.glob(path, recursive=True)
        if not one and len(found) == 1 and os.path.isdir(found[0]):
            found = glob.glob(os.path.join(found[0], "**", "*"), recursive=True)
        if any(os.path.getmtime(p) > since for p in found if os.path.isfile(p)):
            return True
        return False if one else None  # A file taken away leaves no trace.

    def added(self, name):
        """(rows, totals) which the last load added, where that is known: the
        totals only of a load which changed none of the rows before it."""
        try:
            catalog = preview.readonly(self.root)
            table = catalog.load_table(name)
            last = table.current_snapshot()
            summary = last.summary
            count = summary.additional_properties.get("icebrewer.added")
            appended = summary.operation.value == "append"
        except Exception:
            return None
        if appended:
            now = self.table(name)
            before = last.parent_snapshot_id
            was = dict(rows=0, totals={})
            if before:
                rows = self._read(name, before)
                was = None if rows is None else dict(rows=len(rows), totals=ai_calc.totals(rows))
            if now is None or was is None:
                return None
            totals = {
                c: str(Decimal(v) - Decimal(was["totals"].get(c, "0")))
                for c, v in now["totals"].items()
            }
            return dict(rows=now["rows"] - was["rows"], totals=totals)
        return dict(rows=int(count), totals={}) if count is not None else None


def adds(step):
    """Whether a load leaves the rows of a table and puts its own beside them."""
    return step.get("mode") == "append" or (
        step.get("mode") == "upsert" and not step.get("remove_missing")
    )


def its_own(graph, calc, load, stored):
    """(rows, totals) which this load would add, or None where that is not
    known. Of rows updated by a key, those whose key is not there yet."""
    step = graph[load]
    above = ai_calc.source_of(graph, load)
    if above not in calc.data:
        return None
    batch = calc.loaded.get(load, calc.data[above])
    keys = step.get("key") if step.get("mode") == "upsert" else None
    if keys and stored:
        keys = (keys,) if isinstance(keys, str) else tuple(keys)
        if stored.table(step["table"]):
            there = stored.keys(step["table"], keys)
            if there is None or not set(keys) <= set(batch.column_names):
                return None
            new = [row not in there for row in zip(*(batch[k].to_pylist() for k in keys))]
            batch = batch.filter(pa.array(new, pa.bool_()))
    totals = ai_sums.added_up(graph, load, ai_calc.totals(batch), calc.data)
    return dict(rows=len(batch), totals=totals)


def days_of(rows):
    """{column: [first, last]} of the columns of days and times."""
    found = {}
    for name, column in zip(rows.column_names, rows.columns):
        if pa.types.is_date(column.type) or pa.types.is_timestamp(column.type):
            ends = pc.min_max(column)
            if ends["min"].is_valid:
                found[name] = [str(ends["min"].as_py()), str(ends["max"].as_py())]
    return found


def day_column(graph, load, names):
    """The column of days which the steps to ``load`` group or filter by."""
    said = " ".join(
        [*ai_tables.grouping(graph, load)]
        + [str(graph[k].get("condition") or graph[k].get("query") or "")
           for k in ai_about.chain(graph, load)]
    ).casefold()
    return next((n for n in names if n.casefold() in said), None)


def holds_less(item):
    """Whether a table would hold fewer rows, or fewer days, than it does."""
    if item["compares"] != "table":
        return False
    before, after = item["rows"]
    if before is not None and after is not None and after < before:
        return True
    days = item.get("days") or {}
    old, new = days.get("before"), days.get("after")
    return bool(old and new and (new[0] > old[0] or new[1] < old[1]))


def tables(graph, calc, now, today, stored=None):
    """Rows and sums of each table of the draft, those which change first.

    Before is what the table holds, not what the job would write today. Of a
    load which adds rows, it is what the last load added, beside what this one
    would add. ``data_moved``: the data the job reads differs from what that
    load read; None where it cannot be known."""
    jobs_ = {s["table"]: k for k, s in now.items() if s["type"] == "load"}
    found = []
    for key, step in graph.items():
        if step["type"] != "load":
            continue
        target = ai_calc.table_target(graph, calc, key)
        name, source = step["table"], None
        new = name not in jobs_
        # A new table beside the one there was, or in its place, is compared
        # with it.
        if new and len(jobs_) == 1:
            (source,) = jobs_
        compared = source or name
        adding = adds(step)
        after = its_own(graph, calc, key, stored) if adding else target
        after = after or dict(rows=None, totals={})
        was = (stored.added if adding else stored.table)(compared) if stored else None
        columns = list(target["totals"])
        if after["rows"] == 0:  # Nothing is added: nothing to each sum.
            after = dict(after, totals=dict.fromkeys(columns, "0"))
        item = dict(
            name=name, new=new, **{"from": source},
            compares="added" if adding else "table",
            rows=[was["rows"] if was else None, after["rows"]],
            sums=[dict(
                column=c, before=was["totals"].get(c) if was else None,
                after=after["totals"].get(c),
            ) for c in columns if c in after["totals"]],
        )
        above = ai_calc.source_of(graph, key)
        if not adding and above in calc.data:
            ends = days_of(calc.data[above])
            held = (was or {}).get("days") or {}
            if column := day_column(graph, key, [*ends, *held]):
                item["days"] = dict(
                    column=column, before=held.get(column), after=ends.get(column)
                )
        differs = new or was is None or item["rows"][0] != item["rows"][1] or any(
            s["before"] is None or Decimal(s["before"]) != Decimal(s["after"])
            for s in item["sums"]
        )
        old_key = jobs_.get(compared)
        item["data_moved"] = stored.moved(now, old_key) if stored and was and old_key else None
        found.append((not differs, item))
    return [item for _, item in sorted(found, key=lambda pair: pair[0])]


def counted(graph, calc, now, today, stored):
    """``tables``, or nothing where they cannot be counted."""
    if calc.late:
        return []
    try:
        return tables(graph, calc, now, today, stored)
    except Exception:
        return []


def receipt(graph, calc, now, today, text, now_text, guessed, lang, stored=None):
    differences = ai_draft.differences(now_text or None, text, graph, now)
    changes = said_changes(graph, now, differences, lang) if now else []
    return dict(
        changes=changes,
        tables=counted(graph, calc, now, today, stored),
        guessed=list(guessed),
    )
