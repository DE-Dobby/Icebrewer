"""What the page "Table care" asks of the server.

An action runs in a thread of its own and is followed by asking again, so that
a lost answer, a reload or a second tab changes nothing about it. The preview
of a table writes nothing.
"""

import threading
from contextlib import suppress
from contextvars import copy_context

from . import care, care_lock, jobs, storage
from .care_guard import Refused
from .pipeline import compile_graph, parse

# By project and table, the one action which runs or ran last.
_actions = {}
_lock = threading.Lock()


def request(root, action, body):
    if action == "care_list":
        return tables(root)
    name = storage.name(body["table"])
    if action == "care_start":
        return start(root, name, body)
    if action == "care_stop":
        with _lock:
            if current := _actions.get((str(root), name)):
                current["stop"].set()
        return dict(job=state(root, name))
    if action == "care_table":
        return table(root, name)
    raise ValueError("Unknown action")


def writers(root):
    """By table, the applied jobs which load into it."""
    found = {}
    if not (root / ".icebrewer" / "jobs.db").exists():
        return found
    with jobs.database(root) as db:
        registered = jobs.definitions(db)
    for name, item in registered.items():
        try:
            steps = compile_graph(parse(item["version"]))["steps"]
        except ValueError:
            continue
        for step in steps.values():
            for written in (
                step.get("table") if step["type"] == "load" else None,
                step.get("save_raw"),
            ):
                if written and name not in found.setdefault(written, []):
                    found[written].append(name)
    return found


def state(root, name):
    with _lock:
        current = _actions.get((str(root), name))
        if current is None:
            return None
        return {
            k: (dict(v) if isinstance(v, dict) else list(v) if k == "done" else v)
            for k, v in current.items()
            if k != "stop"
        }


def start(root, name, body):
    parts = [p for p in care.PARTS if p in body["parts"]]
    if not parts:
        raise ValueError("Unknown action")
    request_id = str(body["request"])
    as_of = body.get("as_of")
    with _lock:
        current = _actions.get((str(root), name))
        # A second click, or the same one sent again, starts nothing.
        if current and (
            current["state"] == "running" or current["id"] == request_id
        ):
            started = False
        else:
            current = _actions[str(root), name] = dict(
                id=request_id,
                parts=parts,
                state="running",
                part=None,
                progress=None,
                done=[],
                stopping=False,
                result=None,
                refused=None,
                error=None,
                preview=None,
                stop=threading.Event(),
            )
            started = True
    if started:
        threading.Thread(
            target=copy_context().run,
            args=(_work, root, name, current, as_of if type(as_of) is int else None),
            daemon=True,
        ).start()
    return dict(job=state(root, name))


def _work(root, name, current, as_of):
    def progress(part, done, total):
        with _lock:
            current.update(part=part, progress=dict(done=done, total=total))

    def finished(item):
        with _lock:
            current["done"].append(item)

    def stop():
        jobs.check_stop()
        return current["stop"].is_set()

    outcome = dict(state="failed")
    try:
        # What a reload or a second tab shows while the files are changing.
        with suppress(Exception):
            found = care.preview(care.Table(root, care.open_catalog(root), name))
            with _lock:
                current["preview"] = found
        with jobs.active_run():
            result = care.run(
                root,
                name,
                current["parts"],
                as_of=as_of,
                progress=progress,
                stop=stop,
                finished=finished,
            )
        outcome = dict(
            state="stopped"
            if result["stopped"]
            else "failed"
            if result.get("failed")
            else "done",
            result=result,
            done=result["done"],
        )
    except Refused as refusal:
        outcome = dict(state="refused", refused=care.reason(refusal))
    except Exception as exc:
        outcome = dict(state="failed", error=str(exc))
    finally:
        with _lock:
            current.update(outcome, part=None, progress=None)


def _row(root, cat, name, last):
    try:
        found = care.preview(care.Table(root, cat, name))
    except Refused as refusal:
        return dict(table=name, status="skip", refused=care.reason(refusal))
    except Exception as exc:  # One damaged table must not hide the others.
        return dict(table=name, status="skip", error=str(exc))
    found["last"] = last.get(name)
    # The list counts snapshots as the page of the table does: the published ones.
    found["published"] = len(storage.published(cat.load_table(name)))
    return found


def tables(root):
    cat = care.open_catalog(root)
    if cat is None:
        return dict(tables=[])
    last = care.history(root)
    rows = []
    for name in care.table_names(cat):
        running = state(root, name)
        if running and running["state"] == "running":
            rows.append(dict(table=name, status="running", last=last.get(name)))
        else:
            rows.append(_row(root, cat, name, last))
    order = dict(need=0, running=0, ok=1, skip=2)
    rows.sort(key=lambda r: (order[r["status"]], -r.get("freeable", 0), r["table"]))
    return dict(tables=rows)


def table(root, name):
    cat = care.open_catalog(root)
    if cat is None or not cat.table_exists(name):
        return dict(missing=True)
    answer = dict(
        table=name,
        writers=writers(root).get(name, []),
        history=care.history(root, name),
        job=state(root, name),
    )
    # While files are going away a preview would read what is no longer there.
    if answer["job"] and answer["job"]["state"] == "running":
        return answer
    # An action of another process, such as the command of a timer.
    if care_lock.taken(root, name):
        return dict(answer, taken=True)
    answer["preview"] = care.preview(care.Table(root, care.open_catalog(root), name))
    return answer
