"""The talk with the AI about each job, kept on this computer: what was asked
and what came of it, so that it is there again after a reload and so that a
person can go on from an earlier draft. It is never part of a job's file, and
can be cleared.

With sign-in a turn is its writer's alone. A turn holds no rows: of a draft
only the steps and the reply they came from, of a result table only its column
names and how it was computed. The last requests of a job, as they were listed
before there was a talk, are read from the same place."""

import contextlib
import fcntl
import json
import os
import secrets
import threading
from datetime import datetime, timezone

from .ai_privacy import Hidden

FILE = ".icebrewer/ai_talk.json"
# What was kept before there was a talk: it is read, and cleared with the talk.
OLD = ".icebrewer/ai_history.json"
TURNS = 30  # Of one person and job.
KEPT = 10  # Of the list of past requests.
_lock = threading.Lock()


@contextlib.contextmanager
def locked(root):
    """One change of what is kept at a time, also between two processes. The
    folder itself is locked, so that no file is made for it."""
    folder = root / ".icebrewer"
    folder.mkdir(exist_ok=True)
    with _lock:
        handle = os.open(folder, os.O_RDONLY)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield
        finally:
            os.close(handle)


def put_aside(path):
    """A file which cannot be read keeps what it holds, under another name."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    os.replace(path, path.with_name(f"{path.name}.damaged-{stamp}-{secrets.token_hex(3)}"))


def read_kept(path):
    """What a file of ours holds: {} where there is none, None where there is
    one which cannot be read."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def _read(root, name=FILE):
    return read_kept(root / name) or {}


def _to_change(root, name=FILE):
    """As ``_read``, before it is written again: with the lock held."""
    found = read_kept(root / name)
    if found is None:
        put_aside(root / name)
    return found or {}


def _write(root, data, name=FILE):
    path = root / name
    path.parent.mkdir(exist_ok=True)
    draft = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}")
    mode = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    with os.fdopen(os.open(draft, mode, 0o600), "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, default=str)
    os.replace(draft, path)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hide(text, typed=""):
    """Without what looks secret, as it is kept from the AI. ``typed``: what a
    person wrote, whose secrets are taken out of every other text too."""
    hidden = Hidden()
    hidden.typed(typed or "")
    return hidden.hide(text)


def without_typed(value, typed):
    """``value`` without the secrets which were typed in ``typed``."""
    hidden = Hidden()
    hidden.typed(typed or "")
    if not hidden.names:
        return value

    def walk(item):
        if isinstance(item, str):
            for secret, name in hidden.names.items():
                item = item.replace(secret, name)
            return item
        if isinstance(item, dict):
            return {walk(k): walk(v) for k, v in item.items()}
        if isinstance(item, (list, tuple)):
            return [walk(v) for v in item]
        return item

    return walk(value)


def _old(root, job):
    """The requests of before, as turns, oldest first."""
    found = []
    items = _read(root, OLD).get(job, [])
    for number, item in enumerate(reversed(items)):
        if not isinstance(item, dict):
            continue
        common = dict(at=item.get("time"), base=None, applied=False)
        if item.get("owner") is not None:
            common["owner"] = item["owner"]
        failed = item.get("state") not in ("ready", "applied")
        meta = {k: item.get(k) for k in ("mode", "model", "state", "reason")}
        found.append(dict(
            common, id=f"old{number}q", who="me", text=item.get("request", ""),
            kind=None, answer=None, failed=failed,
        ))
        found.append(dict(
            common, id=f"old{number}", who="ai", said=item.get("reason") or {},
            kind=None, answer=None, failed=failed, meta=meta,
        ))
    return found


def _all(root, data, job):
    """The turns of a job; the requests of before are its first."""
    return data[job] if job in data else _old(root, job)


def add(
    root, job, *, request, mode, model, state, reason, owner=None,
    answer_id=None, kind=None, answer=None, base=None, replay=None, number=None,
):
    """One exchange: what was asked and what came of it. ``reason`` and
    ``answer``: {language: value}. Nothing of this stops a request."""
    request = request or ""
    failed = state not in ("ready",)
    at = now()
    answer_id = answer_id or secrets.token_hex(16)
    # A draft may hold what was typed: none of it is kept.
    reason = without_typed(reason or {}, request)
    answer = without_typed(answer, request)
    if replay is not None and without_typed(replay, request) != replay:
        replay = None
    mine = dict(
        id=f"{answer_id}q", at=at, who="me", text=hide(request, request),
        kind=None, answer=None, base=base, applied=False, failed=failed,
    )
    theirs = dict(
        id=answer_id, at=at, who="ai", said=reason, kind=kind,
        answer=answer, base=base, applied=False, failed=failed, number=number,
        meta=dict(mode=mode, model=model, state=state, reason=reason),
        replay=replay,
    )
    pair = [mine, theirs]
    if owner is not None:
        for turn in pair:
            turn["owner"] = owner
    try:
        with locked(root):
            data = _to_change(root)
            found = [*_all(root, data, job), *pair]
            own = [t for t in found if t.get("owner") == owner]
            dropped = {id(t) for t in own[:-TURNS]}
            data[job] = [t for t in found if id(t) not in dropped]
            _write(root, data)
    except OSError:
        pass
    return answer_id


def _seen(item, person):
    """Whether it is for this person. Nobody reads what another wrote; what has
    no writer, from before there were accounts, is for an administrator."""
    if person is None:
        return True
    owner = item.get("owner")
    return person.admin if owner is None else owner == person.id


def _mine(root, job, person):
    return [t for t in _all(root, _read(root), job) if _seen(t, person)]


def turns(root, job, lang, person=None):
    """The talk as a page shows it, oldest first."""
    found = []
    for turn in _mine(root, job, person)[-TURNS:]:
        said = turn.get("said")
        answer = turn.get("answer")
        found.append(dict(
            id=turn.get("id"), at=turn.get("at"), who=turn.get("who"),
            text=(said or {}).get(lang, "") if turn.get("who") == "ai"
            else turn.get("text", ""),
            kind=turn.get("kind"),
            answer=answer.get(lang) if isinstance(answer, dict) else None,
            base=turn.get("base"), applied=bool(turn.get("applied")),
            failed=bool(turn.get("failed")), number=turn.get("number"),
        ))
    return found


def find(root, job, turn_id, person=None):
    """An answer of the talk with what it can be worked out again from."""
    for turn in _mine(root, job, person):
        if turn.get("who") == "ai" and turn.get("id") == turn_id:
            return turn
    return None


def numbered(root, job, person=None):
    """The number of the next draft."""
    found = [t.get("number") or 0 for t in _mine(root, job, person)]
    return max(found, default=0) + 1


def update(root, job, turn_id, person=None, **fields):
    """Change what is kept of one answer: that it was applied, or its draft."""
    try:
        with locked(root):
            data = _to_change(root)
            found = _all(root, data, job)
            hit = False
            for turn in found:
                if turn.get("who") == "ai" and turn.get("id") == turn_id and _seen(turn, person):
                    turn.update(fields)
                    hit = True
            if hit:
                data[job] = found
                _write(root, data)
            return hit
    except OSError:
        return False


def applied(root, job, turn_id, person, state):
    """That a draft was applied, and the steps it left the editor with; those
    are not kept where they hold what looks secret."""
    text = json.dumps(state, ensure_ascii=False, default=str)
    order = max((t.get("applied_as") or 0 for t in _mine(root, job, person)), default=0)
    return update(
        root, job, turn_id, person, applied=True, applied_as=order + 1,
        left=state if hide(text) == text else None,
    )


def states(root, job, person=None):
    """The steps the talk knows the job to have had without a change by hand:
    what each applied draft left, the last first, and what the first draft was
    made from. What a later draft was made from may hold such changes, and does
    not count. Whether any of these was kept, only the editor says."""
    found = _mine(root, job, person)
    left = sorted(
        (t for t in found if t.get("left")), key=lambda t: t["applied_as"], reverse=True
    )
    first = next(
        (t["replay"]["made_from"] for t in found if (t.get("replay") or {}).get("made_from")),
        None,
    )
    return [t["left"] for t in left] + ([first] if first else [])


def items(root, job, lang, person=None):
    """The last requests, newest first."""
    found, asked = [], ""
    for turn in _mine(root, job, person):
        if turn.get("who") == "me":
            asked = turn.get("text", "")
            continue
        meta = turn.get("meta") or {}
        found.append(dict(
            time=turn.get("at"), request=asked, mode=meta.get("mode"),
            model=meta.get("model"), state=meta.get("state"),
            reason=(meta.get("reason") or {}).get(lang, ""),
        ))
    return found[::-1][:KEPT]


def clear(root, job, person=None):
    """Remove what ``person`` is shown."""
    if not (root / ".icebrewer").is_dir():
        return
    with locked(root):
        data, old = _to_change(root), _to_change(root, OLD)
        if job not in data and job not in old:
            return
        # What another wrote stays, and from here on in the talk alone.
        left = [t for t in _all(root, data, job) if not _seen(t, person)]
        if left:
            data[job] = left
        else:
            data.pop(job, None)
        _write(root, data)
        if old.pop(job, None) is not None:
            _write(root, old, OLD)


def forget(root, job):
    """The job is gone: a new one of the same file name starts empty."""
    clear(root, job)
