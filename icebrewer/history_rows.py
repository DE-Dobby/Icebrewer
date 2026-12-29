"""The rows of one step in two versions of a job.

No rows of an old version are kept, so both are worked out again from the data
there is now, the way a preview does. Nothing is written or loaded."""

from pathlib import Path

from . import catalog_browse, connections, flow, memory, run_date, step_action
from . import step_input
from . import job_history as history
from .files import ancestors
from .pipeline import compile_graph, parse

NOW = "now"
MATCHED = 50_000  # Rows of each side which are matched by their key.
SHOWN = 50  # Matched rows which are sent.
PLAIN_ROWS = 20  # Rows of a side which cannot be matched.


def steps_of(text):
    """The steps of a version as the editor has them, and by the names which
    stay between versions."""
    steps = compile_graph(parse(text), editor=True)["steps"]
    ids = {k: "serve." + s["table"] for k, s in steps.items() if s["type"] == "load"}
    for key, step in steps.items():
        if step["type"] == "load":
            for dep in step.get("inputs", ()):
                if steps[dep]["type"] == "check":
                    ids[dep] = ids[key] + ".check"
    return steps, {ids.get(key, key): key for key in steps}


def version(repo, root, job, record):
    """(job file, text, {path: recorded code}) of a record, or of the disk."""
    if record == NOW:
        found = history.log(repo) if repo else []
        newest = next((i for i in found if job in i["jobs"]), None)
        file = history.known_jobs(root).get(job)
        if file is None and newest:
            file = root / newest["jobs"][job]
        # A file which leads out of the project is not read.
        data = file and history.relative(root, file) and history.content(file)
        if data is None:
            raise history.message("changesNotThen", job=job)
        return file, data.decode("utf-8", "replace"), None
    path, text, code = history.at_record(repo, job, history.record_of(repo, record))
    return root / path, text, code


def changed_code(root, file, recorded, steps):
    """A code file which these steps use and which is not what it was at the
    record: one which they name, or one which that file imports."""
    names = []
    history.code_names(steps, names)
    paths = [history.relative(root, file.parent / name) for name in names]
    imports = history.uses(recorded)
    for path in [p for p in paths if p in recorded]:
        paths += sorted(imports.get(path, ()))
    for path in paths:
        if path in recorded:
            data = history.content(history.actual(root, path))
            if data is None or data.decode("utf-8", "replace") != recorded[path]:
                return path
    return None


def side(repo, root, job, record, step, read):
    """What one version makes of the data: (answer, table, steps, target)."""
    if record is None or step is None:
        return dict(state="none"), None, {}, None
    try:
        file, text, code = version(repo, root, job, record)
        steps, keys = steps_of(text)
        target = keys.get(step)
        if target is None:
            return dict(state="none"), None, {}, None
        # A table and its check show the rows which go into them.
        while steps[target]["type"] in ("load", "check"):
            target = steps[target]["inputs"][0]
        cleaned = step_action.cleaned(steps)
        needed = step_input.with_loads(cleaned, ancestors(cleaned, target))
        chosen = {k: s for k, s in cleaned.items() if k in needed}
        if code is not None and (name := changed_code(root, file, code, chosen)):
            return dict(state="error", why="code", file=name), None, steps, target
        value = parse(text).get("run_date")
        rule = None if value is None else run_date.parse(value)
        with run_date.bound(rule, None):
            found, table, whole = calculate(root, file.parent, chosen, target, read)
    except ValueError as exc:
        return dict(state="error", error=str(exc)), None, {}, None
    answer = found
    if table is not None:
        answer = dict(
            state="ok",
            whole=whole,
            columns=flow.columns_of(table),
            total=len(table) if whole else None,
        )
    return answer, table, steps, target


def calculate(root, base, chosen, target, read):
    """(why there are no rows, the rows of the target, whether they are all)."""
    body = dict(steps=chosen, read=read)

    def work():
        return flow.calculate(root, base, body, dict(done={}), None)

    def guarded():
        with connections.project(root), memory.monitor(root, job=True):
            if read == "auto":
                return work()
            return catalog_browse.guarded(root, chosen, work)

    with flow._turn:
        try:
            with memory.yielding():
                answer, done = guarded()
        except memory.RunStarted:
            return dict(state="busy"), None, False
    if answer.get("memory"):
        return dict(state="memory"), None, False
    results = answer["results"]
    result = results.get(target, {})
    if result.get("state") == "ok" and target in done.data:
        return None, done.data[target], done.whole.get(target, True)
    if result.get("state") == "deferred":
        return dict(state="deferred", why=result["why"]), None, False
    at = result.get("by", target)
    said = results.get(at, {}).get("error") or next(iter(answer.get("errors", [])), "")
    name = chosen.get(at, {}).get("name") or at
    return dict(state="error", step=name, error=said), None, False


def listed(value):
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if str(v).strip()]


def keys_of(steps, target, asked):
    """The columns which can tell the rows of a step apart, the surest first:
    what the step itself has, then what the tables and checks after it say."""
    own = {"dedupe": "key", "load": "key", "check": "unique", "aggregate": "group_by"}
    found = []
    for name in (asked, target):
        step = steps.get(name)
        if step and step["type"] in own:
            found.append(listed(step.get(own[step["type"]])))
    reached, todo = {target}, [target]
    while todo:
        above = todo.pop(0)
        for key, step in steps.items():
            if key not in reached and above in step.get("inputs", ()):
                reached.add(key)
                todo.append(key)
                # A grouping further down says nothing about the rows here.
                if step["type"] in ("load", "check", "dedupe"):
                    found.append(listed(step.get(own[step["type"]])))
    return [key for key in found if key]


def by_key(table, key):
    """{values of the key: place of the row}, or None where one is not alone."""
    columns = [table.column(name).to_pylist() for name in key]
    found = {}
    for place, values in enumerate(zip(*columns)):
        found[repr(values)] = place
    return found if len(found) == len(table) else None


def same(a, b):
    return a == b or (a != a and b != b)  # Two NaN are the same value.


def match(old, new, candidates):
    """The rows of two tables by the first key which fits both."""
    if len(old) > MATCHED or len(new) > MATCHED:
        return None
    for key in candidates:
        if not all(k in old.column_names and k in new.column_names for k in key):
            continue
        before, after = by_key(old, key), by_key(new, key)
        if before is None or after is None:
            continue
        shared = [n for n in new.column_names if n in old.column_names]
        a = [old.column(n).to_pylist() for n in shared]
        b = [new.column(n).to_pylist() for n in shared]
        pairs = dict(changed=[], removed=[], added=[], same=[])
        for value, place in before.items():
            if value not in after:
                pairs["removed"].append((place, None))
                continue
            other = after[value]
            differ = any(not same(x[place], y[other]) for x, y in zip(a, b))
            pairs["changed" if differ else "same"].append((place, other))
        pairs["added"] = [(None, p) for v, p in after.items() if v not in before]
        chosen = [(mark, *pair) for mark, found in pairs.items() for pair in found]
        chosen = chosen[:SHOWN]
        olds = take(old, [i for _, i, _ in chosen if i is not None])
        news = take(new, [j for _, _, j in chosen if j is not None])
        rows = [
            dict(
                mark=mark,
                before=None if i is None else next(olds),
                after=None if j is None else next(news),
            )
            for mark, i, j in chosen
        ]
        counts = {m: len(pairs[m]) for m in ("added", "removed", "changed")}
        return dict(key=key, counts=counts, rows=rows)
    return None


def take(table, places):
    return iter(flow.cells(table.take(places)) if places else [])


def rows(root, body):
    """One step before and after. ``before`` and ``after`` are records, "now"
    or nothing; the steps are named as job_diff names them."""
    root = Path(root).resolve()
    job, read = body.get("job"), body.get("read", "auto")
    wanted = [body.get(k) for k in ("before", "after", "before_step", "step")]
    if read not in ("auto", "head") or not all(
        v is None or isinstance(v, str) for v in (job, *wanted)
    ):
        raise history.message("changesRequest")
    before, after, old_step, new_step = wanted
    repo = history.opened(root)
    old, a, old_steps, old_target = side(repo, root, job, before, old_step, read)
    new, b, new_steps, new_target = side(repo, root, job, after, new_step, read)
    answer = dict(before=old, after=new, match=None)
    if a is not None and b is not None and old["whole"] and new["whole"]:
        candidates = keys_of(new_steps, new_target, new_step) or keys_of(
            old_steps, old_target, old_step
        )
        answer["match"] = match(a, b, candidates)
    if answer["match"] is None:
        for found, table in ((old, a), (new, b)):
            if table is not None:
                found["rows"] = flow.cells(table.slice(0, PLAIN_ROWS))
    return answer
