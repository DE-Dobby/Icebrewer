"""Going back with every table which was saved together.

The tables of a collect step are saved in one commit and have to stand at the
same batch: a run refuses them otherwise, on every try. So a rollback of one of
them takes the others to the snapshot of the same batch, in one commit of all.
A table which was saved on its own goes back as before. A point which not
every table of the job holds is refused.
"""

import json
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from pyiceberg.exceptions import CommitStateUnknownException

from . import care_lock, files, schedule, storage, together
from .i18n import strings
from .state import Changed, state_path


def plan(root, cat, name, snapshot):
    """What going back to ``snapshot`` of ``name`` would do. Reads only.

    Who belongs together is said by the tables alone: the newest batch which
    saved ``name`` lists them, and no job file does. They go back together or
    not at all, as a run reads on from one position for all of them. ``tables``
    lists what goes back, the chosen one first. ``added`` and ``missing`` hold
    nothing of that point, which refuses it. ``gone`` were dropped, ``stays``
    are left as they are, ``others`` are loads of other jobs which leave too."""
    name = storage.name(name)
    table = cat.load_table(name)
    snapshot = int(snapshot)
    point = table.snapshot_by_id(snapshot)
    if snapshot not in {s.snapshot_id for s in storage.published(table) if s}:
        raise ValueError(
            f"Unknown published snapshot {snapshot}. Run history {name} to see the IDs"
        )
    then = together.state_at(table, snapshot)
    batch = then.get("batch")
    newest = newest_state(table)
    found = [_item(name, table, snapshot)]
    states, held = [storage.collect_state(table) or {}], {name: table}
    missing, added, gone, stays, left = [], [], [], [], []
    for other in together.listed(newest):
        if other == name:
            continue
        if not cat.table_exists(other):
            gone.append(other)
            continue
        partner = cat.load_table(other)
        if _left(partner, name, newest):
            left.append(other)
            continue
        at = batch and together.snapshot_of(partner, batch)
        if at:
            found.append(_item(other, partner, at))
            states.append(storage.collect_state(partner) or {})
            held[other] = partner
        elif not batch:
            stays.append(other)
        elif other in together.listed(then):
            missing.append(other)
            held[other] = partner
        else:
            added.append(dict(table=other, time=_joined(partner, name, point)))
            held[other] = partner
    # Tables of older batches: they are filled with this one no more.
    stays += left + [
        n
        for n in sorted(_ever(table) - {name, *together.listed(newest)})
        if cat.table_exists(n)
    ]
    works = _works(held) if missing or added else []
    # A table which the others have left is read on by no run.
    alone = bool(left) and len(found) == 1
    renamed = [] if alone or not batch else _renamed(then, newest)
    return dict(
        table=name,
        snapshot=str(snapshot),
        tables=found,
        missing=missing,
        added=added,
        gone=gone,
        stays=sorted(set(stays)),
        works=works,
        others=_others(root, cat, found),
        renamed=renamed,
        # Saved otherwise then than now: a run asks how to read on before it does.
        asks=bool(batch)
        and not alone
        and (bool(renamed) or set(together.listed(then)) != set(together.listed(newest))),
        # The newest commit among them says where the next run would read on.
        positions=[]
        if alone
        else _positions(
            max(states, key=lambda s: int(s.get("number") or 0)), then, renamed
        ),
    )


def _saves(table):
    """``(snapshot, state)`` of the commits which saved the table with a collect,
    the newest first: also of those which were gone back from since."""
    for snapshot in reversed(list(storage.published(table))):
        if snapshot is None or not storage.collected(snapshot.summary):
            continue
        state = storage.collect_state(table, snapshot) or {}
        if state.get("batch"):
            yield snapshot, state


def newest_state(table):
    """What the newest commit which saved the table recorded, ``{}`` for none."""
    for _, state in _saves(table):
        return state
    # Only a merge of files may be left of it, which carries the same.
    return storage.collect_state(table) or {}


def _left(partner, name, newest):
    """Whether ``partner`` was saved since without ``name``."""
    state = newest_state(partner)
    return (
        bool(state.get("batch"))
        and state["batch"] != newest.get("batch")
        and name not in together.listed(state)
    )


def partners(cat, table, name):
    """The other tables which are saved together with ``name``."""
    newest = newest_state(table)
    return [
        other
        for other in together.listed(newest)
        if other != name
        and not (
            cat.table_exists(other) and _left(cat.load_table(other), name, newest)
        )
    ]


def _ever(table):
    return {n for _, state in _saves(table) for n in together.listed(state)}


def _joined(partner, name, point):
    """When ``partner`` was first saved with ``name`` after ``point``."""
    after = [
        s.timestamp_ms
        for s, state in _saves(partner)
        if s.timestamp_ms > point.timestamp_ms and name in together.listed(state)
    ]
    return min(after, default=point.timestamp_ms)


def _renamed(then, newest):
    """``[{step, was}]``: the collect steps which have another name now, by what
    the two commits recorded of them."""
    from .collect import saved

    before, after = saved(then), saved(newest)
    lost = [n for n in before if n not in after]
    new = [n for n in after if n not in before]
    same = lambda e: (e.get("code"), (e.get("source") or "").split(":")[-1])
    found = []
    for step in new:
        old = [n for n in lost if same(before[n]) == same(after[step])]
        if not old and len(new) == len(lost) == 1:
            old = lost
        if len(old) == 1:
            found.append(dict(step=step, was=old[0]))
    return found


def _item(name, table, target):
    current = table.current_snapshot()
    at = table.snapshot_by_id(target)
    return dict(
        table=name,
        current=None if current is None else str(current.snapshot_id),
        target=str(target),
        rows=None if current is None else storage.stored_rows(current),
        then=storage.stored_rows(at),
        time=at.timestamp_ms,
    )


def _works(tables):
    """The earlier snapshots of the first of ``{name: table}`` whose load all of
    them hold, the oldest first."""
    name, table = next(iter(tables.items()))
    batches = [
        {together.state_at(t, s.snapshot_id).get("batch") for s in storage.published(t) if s}
        for n, t in tables.items()
        if n != name
    ]
    current = table.metadata.current_snapshot_id
    found = []
    for snapshot in storage.published(table):
        if snapshot is None or snapshot.snapshot_id == current:
            continue
        batch = together.state_at(table, snapshot.snapshot_id).get("batch")
        if batch and all(batch in held for held in batches):
            found.append(dict(snapshot=str(snapshot.snapshot_id), time=snapshot.timestamp_ms))
    return found


def _line(table, snapshot_id):
    """A snapshot and those it was made from, the newest first."""
    while snapshot_id and (snapshot := table.snapshot_by_id(snapshot_id)):
        yield snapshot
        snapshot_id = snapshot.parent_snapshot_id


def _others(root, cat, items):
    """The loads of other jobs which going back takes out of these tables, one
    for each run and table. The group's own job is the one which wrote the
    batch gone back to, as the snapshots say: not the jobs which fill these
    tables now. A load whose writer cannot be known is named too."""
    from . import day_history, jobs
    from . import resume as recovery

    leaving, targets = [], []
    for item in items:
        table = cat.load_table(item["table"])
        targets.append(table.snapshot_by_id(int(item["target"])))
        kept = {s.snapshot_id for s in _line(table, int(item["target"]))}
        for snapshot in _line(table, table.metadata.current_snapshot_id):
            if snapshot.snapshot_id in kept:
                break
            leaving.append((item["table"], snapshot))
    if not leaving:
        return []
    # A snapshot says which job file wrote it. What that job is called is said
    # by the registry, else by the history of runs, which also knows of one
    # which was never registered or is deleted.
    ran, registered, titles = {}, {}, {}
    if state_path(root, "jobs.db").exists():
        ids = [_run(s) for s in [*targets, *(s for _, s in leaving)]]
        wanted = sorted({i for i in ids if i})
        with jobs.database(root) as db:
            rows = db.execute(
                "SELECT run_id, job FROM runs WHERE job<>''"
                f" AND run_id IN ({','.join('?' * len(wanted))})",
                wanted,
            )
            for run_id, job in rows:
                ran.setdefault(run_id, set()).add(job)
            definitions = jobs.definitions(db)
        titles = day_history.names(definitions)
        for job, definition in definitions.items():
            with suppress(OSError, ValueError):
                made = recovery.job_file(Path(root), Path(definition["path"]))
                registered[made] = job

    def file_of(snapshot):
        return snapshot.summary and snapshot.summary.get(files.JOB)

    def named(snapshot):
        if job := registered.get(file_of(snapshot)):
            return job
        # Jobs of one chain share a run ID: then it does not say which.
        found = ran.get(_run(snapshot), ())
        return next(iter(found)) if len(found) == 1 else None

    def writer(snapshot):
        return file_of(snapshot) or named(snapshot)

    own = {writer(s) for s in targets} - {None}
    runs = {}
    for name, snapshot in reversed(leaving):
        summary = snapshot.summary
        # Merged files hold the same rows: nothing was loaded.
        if summary and summary.get("load-mode") == "compact":
            continue
        if summary and summary.operation.value == "replace":
            continue
        wrote = writer(snapshot)
        if wrote is not None and wrote in own:
            continue
        job = named(snapshot)
        get = summary.get if summary else lambda key: None
        counts = tuple(
            int(n) if (n := get(key) or get(other)) and str(n).isdecimal() else 0
            for key, other in (
                ("icebrewer.added", "added-records"),
                ("icebrewer.updated", "icebrewer.updated"),
            )
        )
        run = _run(snapshot) or snapshot.snapshot_id
        # A replacing commit is two snapshots which say the same counts.
        commit = get("icebrewer.collect.batch") or get("run-id") or run
        line = runs.setdefault((name, wrote, run, job), {})
        line[commit, counts] = sum(counts), snapshot.timestamp_ms
    return [
        dict(
            table=name,
            job=titles.get(job, job) if job else None,
            time=max(time for _, time in commits.values()),
            rows=sum(rows for rows, _ in commits.values()),
        )
        for (name, wrote, _, job), commits in runs.items()
        # A run of ours which loaded nothing has nothing to leave.
        if wrote is None or any(rows for rows, _ in commits.values())
    ]


def _run(snapshot):
    value = snapshot.summary.get("run-id") if snapshot and snapshot.summary else None
    return value and value.split("~")[0]


def refused(found):
    return bool(found["missing"] or found["added"])


def moment(milliseconds):
    """A time as the command line says it."""
    return datetime.fromtimestamp(milliseconds / 1000).strftime("%Y-%m-%d %H:%M:%S")


def refusal(found, lang):
    """Why this point cannot be gone back to, and which one can."""
    t = strings(lang)
    said = [
        t["rollbackAdded"].format(table=a["table"], time=moment(a["time"]))
        for a in found["added"]
    ]
    if found["missing"]:
        said.append(t["rollbackMissing"].format(tables=", ".join(found["missing"])))
    if not found["works"]:
        return " ".join([*said, t["rollbackNoPoint"]])
    points = [f"{moment(p['time'])} (snapshot {p['snapshot']})" for p in found["works"]]
    said.append(t["rollbackEarliest"].format(time=points[0]))
    if found["missing"] and len(points) > 1:
        said.append(t["rollbackWorks"].format(points=", ".join(points[-5:])))
    return " ".join(said)


def described(found, paused, airflow, lang):
    """What the command line says before it changes anything, line by line."""
    if refused(found):
        return []  # Nothing is taken: the reason is all there is to say.
    t = strings(lang)
    rows = lambda n: "?" if n is None else f"{n:,}"
    lines = [
        t["rollbackTakes"].format(
            table=x["table"], now=rows(x["rows"]), then=rows(x["then"])
        )
        for x in found["tables"]
    ]
    lines += [
        t["tablesNextFrom"].format(then=p["then"])
        for p in found["positions"]
        if p["then"]
    ]
    if found["asks"]:
        lines.append(t["rollbackAsks"])
    lines += [t["rollbackWas"].format(**one) for one in found["renamed"]]
    for one in found["others"]:
        lines.append(
            t["rollbackOther" if one["job"] else "rollbackOtherNoJob"].format(
                table=one["table"],
                job=one["job"],
                time=moment(one["time"]),
                rows=f"{one['rows']:,}",
            )
        )
    if found["stays"]:
        lines.append(t["tablesStays"].format(tables=", ".join(found["stays"])))
    lines += [t["careNoTable"].format(table=n) for n in found["gone"]]
    if paused:
        key = "tablesAirflow" if airflow else "tablesPauses"
        lines.append(t[key].format(jobs=", ".join(paused)))
    return lines


def _positions(now, then, renamed):
    """Where each collect step has read to, now and at the chosen snapshot."""
    from .collect import saved

    found = []
    before, after = saved(now), saved(then)
    since = {r["was"]: r["step"] for r in renamed}
    for step, entry in after.items():
        old = before.get(since.get(step, step), {})
        then_at, now_at = _said(entry), _said(old)
        if then_at is not None or now_at is not None:
            found.append(dict(step=step, now=now_at, then=then_at))
    return found


def _said(entry):
    """A position as a person reads it: its label, else the value, cut."""
    if label := entry.get("label"):
        return label
    value = entry.get("position")
    if value is None:
        return None
    with suppress(ValueError):
        value = json.loads(value)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 60 else text[:59] + "…"


def rollback(root, cat, name, snapshot, *, expected=None, lang="en"):
    """Go back with all partners, and return what was planned, with the jobs
    which were paused for it.

    ``expected`` gives by table the snapshot which the caller saw as current:
    a load which it has not seen is not undone."""
    names = [t["table"] for t in plan(root, cat, name, snapshot)["tables"]]
    with care_lock.writing(root, names, wait=False):
        found = plan(root, cat, name, snapshot)
        moved = [t["table"] for t in found["tables"]]
        if set(moved) != set(names) or any(
            expected is not None
            and t["table"] in expected
            and str(expected[t["table"]]) != str(t["current"])
            for t in found["tables"]
        ):
            raise Changed("tableChanged")
        if refused(found):
            raise ValueError(refusal(found, lang))
        # Paused first: a stop between the two must not leave the schedule to
        # load the rows again.
        before = {}
        found["paused"], found["airflow"] = pauses(root, moved, before=before)
        try:
            if len(found["tables"]) == 1:
                storage.rollback(cat, name, int(snapshot))
            else:
                _together(cat, found["tables"], lang)
        except CommitStateUnknownException:
            raise  # It may have gone back: the pause stays.
        except Exception:
            schedule.unpause(root, before)
            raise
    return found


def _together(cat, items, lang):
    """One commit of all tables. A catalog which saved only some of them is
    taken back to where they stood."""
    moving = [t for t in items if t["current"] != t["target"]]
    if not moving:
        return
    together.refuse(cat, len(moving))
    before, commits = [], []
    for item in moving:
        table = cat.load_table(item["table"])
        if str(table.metadata.current_snapshot_id) != item["current"]:
            raise Changed("tableChanged")
        before.append((item, len(table.history())))
        commits.append(
            lambda table=table, target=int(item["target"]): storage.commit_main(
                table, target
            )
        )
    failure = None
    try:
        if len(commits) == 1:
            commits[0]()
        else:
            together.commit(cat, commits)
    except CommitStateUnknownException:
        # Looked at below: a lost answer says nothing either way.
        failure = True
    except Exception as exc:
        failure = exc
    # The catalog is asked which of them went back, whatever it answered.
    try:
        done = [
            item
            for item, length in before
            if int(item["target"])
            in [
                h.snapshot_id
                for h in cat.load_table(item["table"]).history()[length:]
            ]
        ]
    except Exception:
        raise CommitStateUnknownException(strings(lang)["rollbackUnknown"]) from None
    if len(done) == len(moving):
        return
    for item in done:
        _restore(cat, item, lang)
    if isinstance(failure, Exception):
        raise failure
    raise ValueError(strings(lang)["rollbackNone"])


def _restore(cat, item, lang):
    try:
        table = cat.load_table(item["table"])
        if str(table.metadata.current_snapshot_id) == item["target"]:
            storage.commit_main(table, int(item["current"]))
    except Exception:
        raise CommitStateUnknownException(strings(lang)["rollbackUnknown"]) from None


def pauses(root, tables, *, dry=False, before=None):
    """Pause the scheduled jobs which write these tables, or with ``dry`` only
    name them. ``before`` takes what was paused already, for ``unpause``."""
    found = []
    for table in tables:
        found += [
            n
            for n in schedule.rolled_back(root, table, dry=dry, before=before)
            if n not in found
        ]
    return found, bool(found) and schedule.on_airflow(root)
