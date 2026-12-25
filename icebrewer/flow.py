"""What the cards and the panel under the graph show before a run.

Small local inputs are read whole. Of large ones only the first rows are read
until all of them are asked for, and nothing remote is read unasked. Tables are
never compared here, and nothing is published, recorded or written.
"""

import re
import time
from contextlib import suppress
from pathlib import Path
from threading import Lock

import pyarrow.compute as pc

from . import (
    catalog_browse,
    combine,
    connections,
    database,
    engine,
    files,
    formats,
    head,
    integrity,
    memory,
    pipeline,
    preview,
    run_date,
    snapshots,
    source_schema,
    step_action,
    step_input,
    step_keys,
    storage,
)

ROWS = 1000  # of a source which is cut
SHOWN = 200  # of every step and view
KEPT = 32 * 1024 * 1024  # characters for one tab
IDLE = 600  # seconds until a tab is forgotten
TEXT = 200
SOURCES = ("file", "database", "iceberg")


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
        key = (str(root), str(name))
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


def without_checks(steps):
    """The graph with each check left out: it passes on the rows it receives."""

    def behind(k):
        while steps.get(k, {}).get("type") == "check" and steps[k].get("inputs"):
            k = steps[k]["inputs"][0]
        return k

    return {
        k: dict(s, inputs=[behind(d) for d in s["inputs"]]) if s.get("inputs") else s
        for k, s in steps.items()
        if s["type"] != "check"
    }


def compiles(steps):
    try:
        pipeline.compile_graph(pipeline.parse(pipeline.render("{}", steps)))
        return True
    except (KeyError, ValueError, TypeError, IndexError, AttributeError):
        return False


def alone(k, step):
    """One step with files in place of its inputs."""
    stub = dict(type="file", path="rows.csv")
    return {**{d: stub for d in step.get("inputs", [])}, k: step}


def unfinished(steps):
    """The steps whose own settings cannot be read as a job yet."""
    chosen = {k: s for k, s in steps.items() if s["type"] != "load"}
    if compiles(chosen):
        return set()
    return {
        k
        for k, s in chosen.items()
        if any(d not in steps for d in s.get("inputs", []))
        or not compiles(alone(k, s))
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


def plan(root, base, steps, read):
    """Which steps wait and why, which sources are cut, and their sizes."""
    states = {k: dict(state="unfinished") for k in unfinished(steps)}
    cat = preview.readonly(root) if any(
        s["type"] == "iceberg" for s in steps.values()
    ) and connections.catalog(root) == "local" else None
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
    for k in in_order(steps):
        if k in states or steps[k]["type"] == "load":
            continue
        if steps[k]["type"] == "embed":
            states[k] = dict(state="deferred", why="embed")
        for d in steps[k].get("inputs", []):
            if (above := states.get(d)) is None:
                continue
            if above["state"] == "deferred":
                states[k] = dict(above)
            else:
                states[k] = dict(state="blocked", by=above.get("by", d))
            break
    return states, cut - set(states), sizes


def groups_rows(step, inputs):
    """Whether values of this step need all of the rows it receives."""
    if step["type"] == "aggregate":
        return True
    if step["type"] != "sql":
        return False
    with suppress(Exception):
        ctx = memory.session()
        for name, old in zip(step["inputs"], step.get("_original", step["inputs"])):
            ctx.from_arrow(inputs[name].slice(0, 0), name=old)
        shown = ctx.sql(step["query"]).logical_plan().display_indent()
        return bool(re.search(r"^\s*(Aggregate|WindowAggr|Distinct)\b", shown, re.M))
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

    def starts(self, k, keys, step, data, records):
        """Before a step: what came before it is known, and joins are adapted."""
        self.data = data
        done = self.running["done"]
        for x in data:
            if x in self.steps and x not in done:
                done[x] = self.step(x, records[x])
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

    def settle(self, k):
        """A source with fewer rows than were asked for has been read whole."""
        if k in self.cut and k in self.data and len(self.data[k]) < ROWS:
            self.whole[k] = self.values[k] = True

    def step(self, k, record):
        """What the card shows of a finished step."""
        self.settle(k)
        table = self.data[k]
        whole = self.whole.get(k, True)
        result = dict(state="ok", whole=whole)
        if whole:
            result.update(rows=len(table), account=record.get("account", {}))
        else:
            result["taken"] = len(table)
            if not self.values.get(k, True):
                result["columns_only"] = True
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

    def views(self, k):
        """The tables behind the tabs of a step, by name."""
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
                    yield f"unmatched_{side}", rows.filter(mask)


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


def keep(work, seen):
    """The first rows of every view, as text, until there are too many."""
    views, room = {}, KEPT
    for k in work.data:
        if k not in work.steps or k not in work.used:
            continue
        found = views[k] = {}
        tables = work.views(k)
        while room > 0:
            try:
                name, table = next(tables)
            except StopIteration:
                break
            except Exception:
                break  # The step itself worked. Only this look at it is missing.
            rows = step_action.cells(table.slice(0, SHOWN), TEXT)
            room -= sum(len(v) for row in rows for v in row if v is not None)
            found[name] = dict(
                total=len(table) if work.whole.get(k, True) else None,
                whole=work.whole.get(k, True),
                columns=[
                    dict(name=f.name, type=step_action.type_name(f.type))
                    for f in table.schema
                ],
                rows=rows,
            )
    return dict(seen=seen, views=views)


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
                return head.read(step, base, ROWS, like, record)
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


def calculate(root, base, submitted, read, running, observed):
    steps = without_checks(step_action.cleaned(submitted))
    states, cut, sizes = plan(root, base, steps, read)
    for k, s in steps.items():
        # Telling new files from old ones takes reading all of them.
        if k in cut and s.get("only_new"):
            steps[k] = {n: v for n, v in s.items() if n != "only_new"}
    scope = "head" if cut else "all"
    work = Work(steps, cut, sizes, scope, running)
    wanted = {
        k for k, s in steps.items() if s["type"] != "load" and k not in states
    }
    results = dict(states)
    if not wanted:
        return dict(scope=scope, results=results), work
    # A table decides which files are new, so its step comes along for that.
    able = {
        k: s
        for k, s in steps.items()
        if k in wanted
        or s["type"] == "load"
        and set(s.get("inputs", [])) <= wanted
        and compiles(alone(k, s))
    }
    needed = step_input.with_loads(able, wanted)
    chosen = {k: s for k, s in able.items() if k in needed}
    doc = run_date.inherit(
        pipeline.compile_graph(pipeline.parse(pipeline.render("{}", chosen)))
    )
    found = {}
    cat = (
        preview.readonly(root)
        if any(steps[k]["type"] == "iceberg" for k in cut)
        else None
    )
    report = preview.verify(
        doc,
        base,
        root,
        observations=found,
        hints=step_input.job_hints(root, submitted),
        heads=heads(work, root, base, cat, observed),
        progress=work.starts,
        loads=False,
    )
    if observed is not None:
        observed.update({k: v for k, v in found.items() if k not in cut})
    if any("Memory limit " in e for e in report["errors"]):
        return dict(memory=True), work
    for k in in_order(chosen):
        if k not in wanted:
            continue
        record = report["steps"].get(k, {})
        if k in work.data:
            results[k] = work.step(k, record)
        elif error := record.get("error"):
            above = next(
                (d for d in steps[k].get("inputs", []) if d not in work.data), None
            )
            if above:
                by = results.get(above, {}).get("by", above)
                results[k] = dict(state="blocked", by=by)
                continue
            place = doc["locations"].get(k, k)
            results[k] = dict(
                state="error",
                whole=work.whole.get(k, True),
                error=error.removeprefix(f"{place}: "),
                **{n: record[n] for n in ("failure_code", "bad", "missing") if n in record},
            )
        else:
            results[k] = dict(state="deferred", why="nothing_new")
    return dict(scope=scope, results=results), work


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
        step=None, index=0, total=0, done={},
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
            answer, done = calculate(root, base, submitted, read, running, observed)
            if "results" in answer:
                tab.kept = keep(done, seq)
                for k, views in tab.kept["views"].items():
                    if answer["results"].get(k, {}).get("state") == "ok":
                        answer["results"][k]["views"] = list(views)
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
            root, base, without_checks(step_action.cleaned(submitted)), read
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
    view = kept.get("views", {}).get(body["key"], {}).get(body.get("view", "rows"))
    if not view or kept["seen"] != body["seen"]:
        return dict(gone=True)
    offset = max(0, int(body.get("offset", 0)))
    limit = max(1, min(SHOWN, int(body.get("limit", 50))))
    return dict(
        view, kept=len(view["rows"]), rows=view["rows"][offset : offset + limit]
    )
