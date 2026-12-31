"""What the preview window shows before a run.

Small local inputs are read whole, and the tables compared with them. Of large
ones only the first rows are read until all of them are asked for, and nothing
remote is read unasked. A table is never judged by a part of its rows, and
nothing is published, recorded or written.
"""

import json
import re
import time
from contextlib import suppress
from pathlib import Path
from threading import Lock

import pyarrow as pa
import pyarrow.compute as pc

from . import (
    access,
    calculation,
    catalog_browse,
    combine,
    connections,
    database,
    engine,
    files,
    formats,
    head,
    incremental,
    integrity,
    memory,
    pipeline,
    preview,
    run_date,
    run_numbers,
    snapshots,
    source_schema,
    step_action,
    step_input,
    step_keys,
    storage,
)
from .comparison_view import display_types
from .i18n import written_out

ROWS = 1000  # of a source which is cut
SHOWN = 200  # of every step and view
KEPT = 32 * 1024 * 1024  # characters for one tab
IDLE = 600  # seconds until a tab is forgotten
TEXT = 200
SOURCES = ("file", "database", "iceberg")
# What a comparison says for the command line, or what a view shows instead.
UNSAID = ("partial", "step", "preview", "changes", "lineage", "mode", "table")


class Tab:
    def __init__(self):
        self.asked = self.stopped = -1
        self.running = None
        self.kept = {}
        self.used = time.monotonic()


_tabs = {}
_lock = Lock()
_turn = Lock()  # One calculation at a time in this process.


def tab_of(root, name, make=False):
    now = time.monotonic()
    with _lock:
        for key, tab in list(_tabs.items()):
            if now - tab.used > IDLE and not tab.running:
                del _tabs[key]
        # A tab is its person's: another's of the same name is another tab.
        person = access.person()
        key = (str(root), person and person.id, str(name))
        if make:
            _tabs.setdefault(key, Tab())
        if tab := _tabs.get(key):
            tab.used = now
        return tab


def size_of(root, base, step, cat):
    """(bytes, None) of what this computer can read, else (None, why not)."""
    if step["type"] == "database":
        return None, "database"
    if step["type"] == "file":
        pattern = files.pattern_for(base, step["path"])
        if not isinstance(pattern, Path):
            return None, "remote"
        paths = files.matches(pattern, base)
        if any(formats.extensions(p)[0] in formats.DOCUMENTS for p in paths):
            return None, "document"
        return sum(p.stat().st_size for p in paths), None
    if connections.catalog(root) != "local":
        return None, "remote"
    name = storage.name(step["table"])
    if not cat or not cat.table_exists(name):
        return 0, None  # The step itself says that the table is missing.
    table = cat.load_table(name)
    snap = (
        table.snapshot_by_id(int(step["snapshot"]))
        if step.get("snapshot")
        else table.current_snapshot()
    )
    return int(snap.summary.get("total-files-size") or 0) if snap else 0, None


def gate(steps, k):
    """The check in front of a table, if it has one."""
    above = steps[k].get("inputs", [None])[0]
    return above if steps.get(above, {}).get("type") == "check" else None


def table_of(steps, check):
    return next(
        (
            k
            for k, s in steps.items()
            if s["type"] == "load" and check in s.get("inputs", [])
        ),
        None,
    )


def compiles(steps):
    try:
        pipeline.compile_graph(pipeline.parse(pipeline.render("{}", steps)))
        return True
    except (KeyError, ValueError, TypeError, IndexError, AttributeError):
        return False


def alone(k, step, steps):
    """One step with files in place of its inputs."""

    def stub(d):
        # A collect step gives names which no file step may have.
        if d in steps and steps[d]["type"] == "collect":
            return steps[d]
        if step.get("mode") == "replace_from":
            # Which only a collect step may stand above.
            return dict(
                type="collect", collect=d, output=None, tables=[], code="rows.py",
                connections=[], settings={}, inputs=[],
            )
        return dict(type="file", path="rows.csv")

    found = {**{d: stub(d) for d in step.get("inputs", [])}, k: step}
    if step["type"] == "check":  # Which is only a part of a table.
        found["to"] = dict(type="load", inputs=[k], table="a.b", mode="overwrite")
    return found


def unfinished(steps):
    """The steps whose own settings cannot be read as a job yet."""
    if compiles(steps):
        return set()
    return {
        k
        for k, s in steps.items()
        if any(d not in steps for d in s.get("inputs", []))
        or not compiles(alone(k, s, steps))
    }


def in_order(steps):
    """Inputs before what reads them, also in a graph which cannot run yet."""
    found = {}

    def visit(k):
        if k in steps and k not in found:
            found[k] = True
            for d in steps[k].get("inputs", []):
                visit(d)
            found[k] = found.pop(k)

    for k in steps:
        visit(k)
    return list(found)


def table_size(cat, name):
    """The bytes of a table's current rows, 0 where there is none yet."""
    with suppress(Exception):  # Reading it says what is wrong.
        name = storage.name(name)
        if cat and cat.table_exists(name):
            snap = cat.load_table(name).current_snapshot()
            return int(snap.summary.get("total-files-size") or 0) if snap else 0
    return 0


def waiting(root, cat, step, read):
    """Why a table is not compared unasked."""
    if read == "all":
        return None
    if connections.catalog(root) != "local":
        return "remote"
    if table_size(cat, step["table"]) > step_input.SMALL:
        return "large_table"


def plan(root, base, steps, read):
    """Which steps wait and why, which sources are cut, and their sizes."""
    states = {
        k: dict(state="deferred", why="no_table")
        for k, s in steps.items()
        if s["type"] == "check" and not table_of(steps, k)
    }
    asked = {k: s for k, s in steps.items() if k not in states}
    states.update({k: dict(state="unfinished") for k in unfinished(asked)})
    cat = (
        preview.readonly(root)
        if any(s["type"] in ("iceberg", "load") for s in steps.values())
        and connections.catalog(root) == "local"
        else None
    )
    sizes, cut = {}, set()
    for k, s in steps.items():
        if k in states or s["type"] not in SOURCES:
            continue
        try:
            size, why = size_of(root, base, s, cat)
        except Exception:
            continue  # Reading it says what is wrong.
        if why is None:
            sizes[k] = size
        elif read == "auto":
            states[k] = dict(state="deferred", why=why)
        elif read == "head":
            cut.add(k)
            if why == "remote" and s["type"] == "file":
                found = files.matches(files.pattern_for(base, s["path"]), base)
                sizes[k] = size = sum(o.size for o in found)
                if size > step_input.SMALL and any(
                    formats.extensions(o)[0] in (".orc", ".avro") for o in found
                ):
                    states[k] = dict(state="deferred", why="format")
    if read != "all":
        left = sum(size for k, size in sizes.items() if k not in cut)
        for k in sorted(sizes, key=sizes.get, reverse=True):
            if left <= step_input.SMALL:
                break
            if k not in cut:
                cut.add(k)
                left -= sizes[k]
    part = set(cut)
    for k in in_order(steps):
        if k in states:
            continue
        kind, inputs = steps[k]["type"], steps[k].get("inputs", [])
        if part.intersection(inputs):
            part.add(k)
        if kind == "embed" and read != "all":
            states[k] = dict(state="deferred", why="embed")
        elif kind == "python" and read == "auto":
            # The code of a project runs when a person asks, not by itself.
            states[k] = dict(state="deferred", why="python")
        elif kind in ("check", "load") and k in part:
            # What a part of the rows would change is not what a run changes.
            states[k] = dict(state="deferred", why="part")
        elif kind == "load" and (why := waiting(root, cat, steps[k], read)):
            states[k] = dict(state="deferred", why=why)
        for d in inputs:
            if (above := states.get(d)) is None:
                continue
            if above["state"] == "deferred":
                states[k] = dict(above)
            else:
                states[k] = dict(state="blocked", by=above.get("by", d))
            break
    for k, s in steps.items():
        # A check is a part of its table, which knows of both.
        if s["type"] == "check" and k not in states:
            if states.get(table_of(steps, k), {}).get("state") == "deferred":
                states[k] = dict(states[table_of(steps, k)])
    return states, cut - set(states), sizes


def groups_rows(step, inputs):
    """Whether values of this step need all of the rows it receives."""
    if step["type"] == "aggregate":
        return True
    if step["type"] != "sql":
        return False
    with suppress(Exception):
        schemas = {
            old: inputs[name].schema
            for name, old in zip(step["inputs"], step.get("_original", step["inputs"]))
        }
        return calculation.part().summarizes(step["query"], schemas)
    return bool(
        re.search(
            r"\b(group\s+by|over\s*\(|distinct|(count|sum|avg|min|max)\s*\()",
            step["query"],
            re.I,
        )
    )


class Work:
    """One calculation: what is known of each step as it goes."""

    def __init__(self, steps, cut, sizes, scope, running):
        self.steps, self.cut, self.sizes, self.scope = steps, cut, sizes, scope
        self.running = running
        self.whole, self.values, self.partner = {}, {}, {}
        self.data, self.used = {}, {}
        self.views, self.room = {}, KEPT

    def starts(self, k, keys, step, data, records):
        """Before a step: what came before it is known, and joins are adapted."""
        self.data = data
        for x, record in records.items():
            if x != k and x in self.steps and "account" in record:
                self.finish(x, record)
        self.running.update(step=k, index=keys.index(k) + 1, total=len(keys))
        deps = step.get("inputs", [])
        for d in deps:
            self.settle(d)
        above = all(self.whole.get(d, True) for d in deps)
        self.whole[k] = above and k not in self.cut
        if step["type"] == "join":
            left, right = (self.whole.get(d, True) for d in deps)
            how = step.get("how", "inner").lower()
            drives = "right" if how == "right" else "left"
            self.partner[k] = (left if drives == "right" else right), left, right
            if not above:
                # A row whose match may stand further down is no unmatched row.
                keeps = (
                    how in ("left", "full") and right,
                    how in ("right", "full") and left,
                )
                step["how"] = {
                    (True, True): "full", (True, False): "left",
                    (False, True): "right", (False, False): "inner",
                }[keeps]
        self.values[k] = above and k not in self.cut or (
            all(self.values.get(d, True) for d in deps)
            and not groups_rows(step, data)
        )
        self.used[k] = dict(step)

    def finish(self, x, record):
        """Its figures and rows can be seen while the next steps go on."""
        done = self.running["done"]
        if x in done:
            return
        if self.steps[x]["type"] == "load" and "status" not in record:
            answer = table_answer(record)
        elif x in self.data:
            answer = self.step(x, record)
            self.keep(x)
        else:
            return
        done[x] = dict(answer, views=self.listed(x))

    def listed(self, k):
        """What there is to see of a step, and how many rows if that is known."""
        return {name: view["total"] for name, view in self.views.get(k, {}).items()}

    def settle(self, k):
        """A source with fewer rows than were asked for has been read whole."""
        if k in self.cut and k in self.data and len(self.data[k]) < ROWS:
            self.whole[k] = self.values[k] = True

    def step(self, k, record):
        """What the card shows of a finished step."""
        self.settle(k)
        table = self.data[k]
        whole = self.whole.get(k, True)
        raw = {n: record[n] for n in ("raw", "raw_status", "raw_rows") if n in record}
        result = dict(raw, state="ok", whole=whole)
        if whole:
            result.update(
                rows=len(table),
                columns=len(table.schema),
                account=record.get("account", {}),
            )
        else:
            result["taken"] = len(table)
            if not self.values.get(k, True):
                result["columns_only"] = True
        if "collect" in record:
            result.update(collect=record["collect"], account=record.get("account", {}))
            if output := record.get("output"):
                result["output"] = output
        if k in self.cut and k in self.sizes:
            result["bytes"] = self.sizes[k]
        if k in self.partner:
            known, left, right = self.partner[k]
            if not whole:
                result["partner"] = "whole" if known else "cut"
                if known and (account := record.get("account")):
                    side = "right" if left and not right else "left"
                    result["unmatched"] = account.get(f"unmatched_{side}", 0)
        return result

    def tables(self, k):
        """The tables behind the buttons of a step, by name."""
        table, step = self.data[k], self.used[k]
        yield "rows", table if self.values.get(k, True) else table.slice(0, 0)
        if not self.values.get(k, True):
            return
        inputs = [self.data[d] for d in step.get("inputs", [])]
        if step["type"] == "filter" and len(table) < len(inputs[0]):
            step = dict(step, condition=f"({step['condition']}\n) IS NOT TRUE")
            names = dict(zip(step["inputs"], inputs))
            yield "removed", engine.transform(step, names)
        if step["type"] == "dedupe" and len(table) < len(inputs[0]):
            yield "removed", repeated(step, inputs[0], table)
        if step["type"] == "join":
            _, left, right = self.partner[k]
            masks = integrity.unmatched(*inputs, combine.pairs(step["key"]))
            how = self.steps[k].get("how", "inner").lower()
            sides = dict(right=["right"], full=["left", "right"]).get(how, ["left"])
            for side, rows, mask, known in zip(
                ("left", "right"), inputs, masks, (right, left)
            ):
                # The unused rows of the other input are no loss of this join.
                if side in sides and known and pc.any(mask).as_py():
                    rows = rows.filter(mask)
                    if how != "inner":  # They stay, with nothing beside them.
                        names = dict(zip(step["inputs"], inputs))
                        names[step["inputs"][side == "right"]] = rows
                        rows = engine.transform(dict(step, how=side), names)
                    yield f"unmatched_{side}", rows


    def keep(self, k):
        """The first rows of every view, as text, until there are too many."""
        if k not in self.used:
            return
        tables = self.tables(k)
        while self.room > 0:
            try:
                name, table = next(tables)
            except StopIteration:
                break
            except Exception:
                break  # The step itself worked. Only this look at it is missing.
            whole = self.whole.get(k, True)
            self.show(k, name, table, len(table) if whole else None, whole=whole)

    def show(self, k, name, table, total, **more):
        rows = cells(table.slice(0, SHOWN))
        columns = columns_of(table)
        if name != "changes":
            for column, said in zip(columns, facts(table)):
                column["facts"] = said
        self.put(k, name, columns, rows, total, **more)

    def put(self, k, name, columns, rows, total, whole=True, **more):
        self.room -= sum(len(v) for row in rows for v in row if v is not None)
        view = dict(total=total, whole=whole, columns=columns, rows=rows, **more)
        self.views.setdefault(k, {})[name] = view

    def take(self, k, record, found, failed):
        """The rows behind the figures of a table, and those of its check."""
        if record.get("comparison"):
            self.changes(k, record["comparison"], found)
        if failed and (check := gate(self.steps, k)):
            with suppress(Exception):  # Rules on other columns stay in words.
                self.show(
                    check,
                    "failed",
                    pa.concat_tables([rows for _, rows in failed]),
                    sum(c["new"] + c["existing"] for c, _ in failed),
                    marks=[c["rule"] for c, rows in failed for _ in range(len(rows))],
                )

    def changes(self, k, counts, found):
        fresh = found.get("added", found.get("incoming"))
        stays = found.get("same")
        types = {f.name: f.type for f in (*(stays.schema if stays else ()), *fresh.schema)}
        names = [
            n
            for n in dict.fromkeys(
                [*fresh.column_names, *(stays.column_names if stays else ())]
            )
            if n != "vector" or not found["pending"]  # Only the run makes them.
        ]
        columns = columns_of(pa.schema([(n, types[n]) for n in names]))
        differ = display_types(dict(comparison=counts))["comparison"]["schema"]
        if any(pair["before"] for pair in counts["schema"].values()) or stays:
            for column in columns:
                if pair := differ.get(column["name"]):
                    column["was"] = pair["before"]
                    if pair["after"] is None:
                        column["gone"] = True

        def texts(table):
            have = [n for n in names if n in table.column_names]
            for row in cells(table.select(have)):
                row = dict(zip(have, row))
                yield [row.get(n) for n in names]

        rows, marks, was = [], [], []

        def add(mark, row, before=None):
            rows.append(row)
            marks.append(mark)
            was.append(before)

        for old, new, changed in found.get("changed", []):
            (before,), (after,) = texts(old), texts(new)
            gone = [n for n in names if n not in new.column_names]
            add("changed", after, {
                i: before[i]
                for i, n in enumerate(names)
                if n in changed or n in gone and before[i] is not None
            })
        for mark in ("added", "removed"):
            for row in texts(found[mark]) if found.get(mark) is not None else ():
                add(mark, row)
        moved = {n: counts.get(n, 0) for n in ("changed", "added", "removed")}
        if "incoming" in found:
            self.put(k, "incoming", columns, list(texts(fresh)), counts["incoming"])
        else:
            if "totals" in counts:
                moved["added"] = counts["incoming"]
            self.put(
                k, "changes", columns, rows, sum(moved.values()), marks=marks, was=was
            )
        if stays is not None and counts["before"]:
            left = counts["before"] - moved["changed"] - moved["removed"]
            self.put(k, "same", columns, list(texts(stays)), left)


def cells(table):
    """The values as text, and a nested one as the JSON it was read from."""
    for i, field in enumerate(table.schema):
        if pa.types.is_nested(field.type):
            texts = [
                None if v is None else json.dumps(
                    v, ensure_ascii=False, default=written_out, separators=(",", ":")
                )
                for v in table[i].to_pylist()
            ]
            table = table.set_column(i, field.name, pa.array(texts, pa.string()))
    return step_action.cells(table, TEXT)


def facts(table):
    """Of each column: how many values are empty, and the range of numbers and
    times or else the value which stands most often."""
    found = []
    for column, field in zip(table.columns, table.schema):
        said, kind = dict(empty=column.null_count), field.type
        found.append(said)
        if pa.types.is_dictionary(kind):
            kind, column = kind.value_type, column.cast(kind.value_type)
        try:
            if (
                pa.types.is_integer(kind)
                or pa.types.is_floating(kind)
                or pa.types.is_decimal(kind)
                or pa.types.is_temporal(kind)
            ):
                ends = pc.min_max(column)
                if ends["min"].is_valid:
                    pair = pa.concat_arrays(
                        [pa.array([ends[n].as_py()], kind) for n in ("min", "max")]
                    )
                    said["range"] = [r[0] for r in cells(pa.table({"v": pair}))]
            elif pa.types.is_string(kind) or pa.types.is_large_string(kind) or pa.types.is_boolean(kind):
                counts = pc.value_counts(column.drop_null())
                if len(counts):
                    times = counts.field("counts")
                    at = pc.index(times, pc.max(times)).as_py()
                    value = counts.field("values").slice(at, 1)
                    if times[at].as_py() > 1:
                        said["top"] = [cells(pa.table({"v": value}))[0][0], times[at].as_py()]
                    said["distinct"] = len(counts)
        except (pa.ArrowException, ValueError, OverflowError):
            pass  # A kind with no order or no count says only what is empty.
    return found


def columns_of(table):
    schema = getattr(table, "schema", table)
    return [dict(name=f.name, type=step_action.type_name(f.type)) for f in schema]


def table_answer(record):
    return dict(
        {n: v for n, v in record.items() if n not in UNSAID}, state="ok", whole=True
    )


def repeated(step, data, kept):
    """The rows which a dedupe left out."""
    if "keep" in step:
        chosen = step_keys.winners(data, step)[0]
        return data.filter(
            pc.invert(pc.is_in(step_keys.sequence(len(data)), value_set=chosen))
        )
    # Without an order any row of a key may stay: number them and look.
    name = "__icebrewer_row"
    while name in data.column_names:
        name += "_"
    numbered = data.append_column(name, step_keys.sequence(len(data)))
    source = step["inputs"][0]
    stays = engine.transform(step, {source: numbered})[name]
    return data.filter(pc.invert(pc.is_in(numbered[name], value_set=stays)))


def heads(work, root, base, cat, observed):
    """How each cut source is read."""

    def reader(k):
        def read(step, record):
            if step["type"] == "database":
                return database.read(step, ROWS)
            if step["type"] == "file":
                like = None
                with suppress(Exception):
                    like = source_schema.remembered(root, work.steps[k], observed)
                return head.read(step, base, ROWS, like, record, k in work.only_new)
            if not cat or not cat.table_exists(step["table"]):
                raise ValueError(f"Missing table {step['table']}")
            table = cat.load_table(step["table"])
            pin = int(step.get("snapshot") or table.metadata.current_snapshot_id or 0)
            if pin and not table.snapshot_by_id(pin):
                raise ValueError(f"Unknown snapshot: {pin}")
            with storage.reading(step["table"], table):
                return memory.scan(snapshots.scan(table, pin or None, limit=ROWS))

        return read

    return {k: reader(k) for k in work.cut}


def run_rows(root, steps, key):
    """The rows which a run would now read for one source which takes only
    changed rows, the first ROWS of them. No other step is looked at, nothing
    is loaded and the mark stays where it is."""
    step = steps.get(key, {})
    if step.get("type") != "database" or "incremental" not in step:
        raise ValueError("Unknown step request")
    # The table holds the mark, and the steps on the way to it are part of what
    # the mark was made for.
    targets = incremental.loads(steps, key)
    needed = files.ancestors(steps, targets[0]) if targets else {key}
    chosen = {k: s for k, s in steps.items() if k in needed}
    doc = run_date.inherit(
        same_names(
            pipeline.compile_graph(pipeline.parse(pipeline.render("{}", chosen))),
            chosen,
        )
    )
    source = incremental.bind(preview.readonly(root), doc["steps"])[key]
    if plan := source.get("_incremental"):
        plan.ready()
    table = database.read(source, ROWS)
    return dict(
        column=step["incremental"],
        since=plan.since if plan else None,
        total=len(table),
        more=len(table) >= ROWS,  # There may be further rows.
        columns=columns_of(table),
        rows=cells(table.slice(0, SHOWN)),
    )


def calculate(root, base, body, running, observed):
    read, submitted = body["read"], body["steps"]
    steps = step_action.cleaned(submitted)
    if only := body.get("only"):
        return dict(changed=run_rows(root, steps, only)), None
    states, cut, sizes = plan(root, base, steps, read)
    only_new = {k for k, s in steps.items() if s.get("only_new")}
    for k, s in steps.items():
        # Telling new files from old ones takes reading all of them.
        if k in cut and s.get("only_new"):
            steps[k] = {n: v for n, v in s.items() if n != "only_new"}
    scope = "head" if cut else "all"
    # Before anything is read: a file which changes meanwhile is another one.
    read_from = run_numbers.stamp(steps, base)
    work = Work(steps, cut, sizes, scope, running)
    work.only_new = only_new
    running["work"] = work
    wanted = steps.keys() - states.keys()
    results = dict(states)
    if not wanted:
        return dict(scope=scope, results=results), work
    # A table decides which files are new, so it comes along for that.
    able = {k: s for k, s in steps.items() if k in wanted}
    for k, s in steps.items():
        if s["type"] != "load" or k in wanted:
            continue
        s = dict(s, inputs=steps[check]["inputs"] if (check := gate(steps, k)) else s.get("inputs", []))
        if wanted.issuperset(s["inputs"]) and compiles(alone(k, s, steps)):
            able[k] = s
    needed = step_input.with_loads(able, wanted)
    chosen = {k: s for k, s in able.items() if k in needed}
    doc = run_date.inherit(
        same_names(
            pipeline.compile_graph(pipeline.parse(pipeline.render("{}", chosen))),
            chosen,
        )
    )
    found = {}
    cat = (
        preview.readonly(root)
        if any(steps[k]["type"] == "iceberg" for k in cut)
        else None
    )
    keys = [k.strip() for k in str(body.get("key") or "").split(",") if k.strip()]
    loads = {k for k in wanted if steps[k]["type"] == "load"}
    report = preview.verify(
        doc,
        base,
        root,
        observations=found,
        hints=step_input.job_hints(root, submitted),
        heads=heads(work, root, base, cat, observed),
        progress=work.starts,
        loads=loads,
        rows=(SHOWN, work.take),
        key=keys or None,
        tolerance=float(body.get("tolerance") or 0),
        against=body.get("against") if loads else None,
    )
    if observed is not None:
        observed.update({k: v for k, v in found.items() if k not in cut})
    if any("Memory limit " in e for e in report["errors"]):
        return dict(memory=True), work
    said = set()
    for k in in_order(chosen):
        if k not in wanted:
            continue
        record, load = report["steps"].get(k, {}), steps[k]["type"] == "load"
        if error := record.get("error"):
            said.add(error)
            above = next(
                (d for d in steps[k]["inputs"] if d not in work.data), None
            ) if steps[k].get("inputs") else None
            if above:
                by = results.get(above, {}).get("by", above)
                results[k] = dict(state="blocked", by=by)
                continue
            place = doc["locations"].get(k, k)
            answer = table_answer(record) if load else {
                n: record[n] for n in ("failure_code", "bad", "missing") if n in record
            }
            results[k] = dict(
                answer,
                state="error",
                whole=work.whole.get(k, True),
                error=error.removeprefix(f"{place}: ").removeprefix(
                    f"{record.get('table')}: "
                ),
            )
        elif status := record.get("status"):
            results[k] = dict(table_answer(record), state="deferred", why=status)
        elif load and "account" in record:
            results[k] = table_answer(record)
        elif k in work.data:
            results[k] = work.step(k, record)
            work.keep(k)
        else:
            results[k] = dict(state="deferred", why="nothing_new")
        if load:
            judge(steps, k, results)
    for k in results:
        if found := work.listed(k):
            results[k]["views"] = found
    answer = dict(scope=scope, results=results, stamp=read_from)
    if left := [e for e in report["errors"] if e not in said]:
        answer["errors"] = left
    if any(results[k]["state"] != "ok" for k in loads):
        # The same look Run takes before it appends files again.
        with suppress(Exception):
            risk = files.append_risk(doc["steps"], base, preview.readonly(root))
            for k in loads:
                if steps[k]["table"] in risk["repeated_appends"]:
                    results[k]["repeated"] = True
    return answer, work


def same_names(doc, chosen):
    """A table and its check get other names by themselves than in the graph."""
    tables = {s["table"]: k for k, s in doc["steps"].items() if s["type"] == "load"}
    names = {}
    for k, s in chosen.items():
        if s["type"] == "load" and (made := tables.get(storage.name(s["table"]))):
            names[made] = k
            if check := gate(doc["steps"], made):
                names[check] = gate(chosen, k)
    doc["steps"] = {
        names.get(k, k): dict(s, inputs=[names.get(d, d) for d in s["inputs"]])
        if "inputs" in s
        else s
        for k, s in doc["steps"].items()
    }
    doc["locations"] = {names.get(k, k): v for k, v in doc["locations"].items()}
    return doc


def judge(steps, k, results):
    """As in a run, the check fails and its table waits for it."""
    check, table = gate(steps, k), results[k]
    if not check or not (checks := table.get("checks")):
        return
    above = results[check]
    above["checks"] = checks
    if all(c["ok"] for c in checks):
        return
    above.update(
        state="error", error=table.pop("error"), failure_code=table.pop("failure_code")
    )
    table.update(state="blocked", by=check)


def request(root, base, body, observed=None):
    """Calculate the steps, or say why this was not finished."""
    read, seq = body["read"], int(body["seq"])
    if read not in ("auto", "head", "all"):
        raise ValueError("Unknown step request")
    tab = tab_of(root, body["tab"], make=True)
    with _lock:
        if seq <= tab.asked:
            return dict(seq=seq, superseded=True)
        tab.asked = seq
    left = []

    def stop():
        if tab.stopped >= seq:
            left.append("stopped")
        elif tab.asked != seq:
            left.append("superseded")
        else:
            return
        raise memory.Stopped

    running = dict(
        seq=seq, read=read, began=time.monotonic(), waiting=True,
        step=None, index=0, total=0, done={}, work=None,
    )
    try:
        while not _turn.acquire(timeout=0.05):
            stop()
    except memory.Stopped:
        return {"seq": seq, left[0]: True}
    tab.running = running
    try:
        stop()
        running["waiting"] = False
        submitted = body["steps"]

        def work():
            answer, done = calculate(root, base, body, running, observed)
            if "results" in answer:
                tab.kept = dict(seen=seq, views=done.views)
            return dict(answer, seq=seq, seen=seq)

        def guarded():
            with (
                memory.until(stop),
                connections.project(root),
                memory.monitor(root, job=True),
            ):
                if read == "auto":
                    return work()
                return catalog_browse.guarded(root, submitted, work)

        if asked := body.get("check"):
            # While a run has the memory, no rows are counted.
            with (
                memory.until(stop),
                connections.project(root),
                memory.monitor(root, job=True),
            ):
                found = run_numbers.counts(root, base, asked, not memory.busy())
            return dict(seq=seq, numbers=found)
        if memory.busy() and read != "all" and light(root, base, submitted, read):
            return guarded()
        with memory.yielding():
            return guarded()
    except memory.RunStarted:
        return dict(seq=seq, busy=True)
    except memory.Stopped:
        return {"seq": seq, left[0]: True}
    finally:
        tab.running = None
        tab.used = time.monotonic()
        _turn.release()


def light(root, base, submitted, read):
    """Whether this takes too little memory to wait for a run to end."""
    with connections.project(root), suppress(Exception):
        _, cut, sizes = plan(
            root, base, step_action.cleaned(submitted), read
        )
        whole = sum(size for k, size in sizes.items() if k not in cut)
        return whole <= step_input.TINY
    return False


def state(root, body):
    tab = tab_of(root, body["tab"])
    if tab is None:
        return dict(unknown=True)
    running = tab.running
    if not running:
        return dict(seq=tab.asked, running=False)
    # Renamed, since "results" and errors of a step are put into words by it.
    return dict(
        seq=running["seq"],
        running=True,
        read=running["read"],
        waiting=running["waiting"],
        stopping=tab.stopped >= running["seq"],
        step=running["step"],
        index=running["index"],
        total=running["total"],
        elapsed=round(time.monotonic() - running["began"], 1),
        done=running["done"],
    )


def stop(root, body):
    if tab := tab_of(root, body["tab"]):
        tab.stopped = max(tab.stopped, int(body["seq"]))
    return dict(ok=True)


def rows(root, body):
    """Rows which a calculation kept. They are never calculated again here."""
    tab = tab_of(root, body["tab"])
    kept = tab.kept if tab else {}
    # What a calculation has finished can be seen while it goes on.
    if tab and (running := tab.running) and running["seq"] == body["seen"]:
        kept = dict(seen=body["seen"], views=running["work"].views) if running["work"] else {}
    view = kept.get("views", {}).get(body["key"], {}).get(body.get("view", "rows"))
    if not view or kept["seen"] != body["seen"]:
        return dict(gone=True)
    offset = max(0, int(body.get("offset", 0)))
    limit = max(1, min(3 * SHOWN, int(body.get("limit", 50))))
    return dict(
        view, kept=len(view["rows"]), rows=view["rows"][offset : offset + limit]
    )
