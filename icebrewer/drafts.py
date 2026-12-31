"""Private, project-local editor snapshots. Never parsed as a job definition."""

import fcntl
import json
import math
import os
import re
import secrets
import stat
import time
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import access, accounts
from .secret_forms import (
    COLUMN_MAPS,
    PRIVATE,
    SECRET,
    SQL_FIELDS,
    STATEMENTS,
    STEP_MAPS,
    blind_job,
    blind_sql,
)
from .state import Changed, content, digest, state_path

LIMIT = 4 * 1024 * 1024
# Version 1 omitted inactive fields. Restoring it could silently change a load.
VERSION = 2
ERROR_CODES = {"draft_changed", "draft_secret", "draft_unavailable"}
ID = re.compile("[0-9a-f]{64}")
# What a job file holds that the editor's cards do not.
LOSABLE = ("name", "after", "notify", "retry", "hold")
OUTPUT = {"results", "samples", "sample", "preview", "history", "runs"}


class Error(ValueError):
    def __init__(self, code="draft_unavailable", **fields):
        super().__init__(code)
        self.result = dict(error=code, **fields)


def require(ok):
    if not ok:
        raise Error(reason="Invalid draft data.")


def location(root, path):
    path = path.resolve()
    try:
        return path.relative_to(root.resolve()).as_posix()
    except ValueError:
        return "external/" + digest(os.fsencode(path)) + ".yaml"


def path_id(path):
    require(
        isinstance(path, str)
        and path
        and not Path(path).is_absolute()
        and ".." not in Path(path).parts
        and "\x00" not in path
        and Path(path).as_posix() == path
    )
    return digest(path.encode())


def plain_names(value):
    """A list of connection names, none of which can be an address or a key."""
    return isinstance(value, list) and all(
        isinstance(name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name)
        for name in value
    )


def inspect(value, field="state", step=None, depth=1, *, identifiers=False, sql=None):
    require(depth <= 64)
    if isinstance(value, dict):
        for key, item in value.items():
            # User names are not fields. Only exempt keys in the graph's
            # identifier maps, never keys in nested connection options.
            normalized = (
                "" if identifiers else key.lower().replace("_", "").replace("-", "")
            )
            # A collect step names the connections which its code is given.
            names = normalized == "connections" and plain_names(item)
            if (
                SECRET.search(key)
                or normalized in PRIVATE and not names
                or (
                    normalized == "connection"
                    and item
                    and (not isinstance(item, str) or re.search(r"[:/@=]", item))
                )
            ):
                raise Error(
                    "draft_secret",
                    step=step,
                    field="connection" if SECRET.search(key) else key,
                )
            if normalized in OUTPUT:
                raise Error(reason="Only editor inputs can be kept in a draft.")
            inspect(
                item,
                key,
                key if identifiers and depth == 2 else step,
                depth + 1,
                # A field of a step which holds SQL, and in its rows "sql".
                sql=sql
                or (step is not None and depth == 3 and key in SQL_FIELDS and key)
                or (step is not None and key == "sql" and "expression"),
                # Keys which a person gave: of steps, and in a step of columns.
                identifiers=(depth == 1 and key in STEP_MAPS)
                or (depth == 3 and step is not None and key in COLUMN_MAPS),
            )
    elif isinstance(value, list):
        for item in value:
            inspect(item, field, step, depth + 1, sql=sql)
    elif isinstance(value, str):
        # Names of columns in SQL, and in the job file which is kept beside the
        # steps, are no secrets. Metrics may be written as "name: expression".
        if sql:
            value = blind_sql(value, sql in STATEMENTS)
            if field == "metrics":
                value = re.sub(r"(?m)^[\w \t]*:", "", value)
        elif field == "base" and depth == 2:
            value = blind_job(value)
        if SECRET.search(value):
            raise Error("draft_secret", step=step, field=field)
    elif isinstance(value, float):
        require(math.isfinite(value))


def validate(item):
    require(
        isinstance(item, dict)
        and item.keys() - {"by"}
        == {"version", "id", "path", "token", "saved_at", "revision", "name", "state"}
    )
    # Only a draft of a signed-in person says whose it is.
    if "by" in item:
        require(
            isinstance(item["by"], dict)
            and item["by"].keys() == {"id", "name"}
            and all(isinstance(value, str) for value in item["by"].values())
        )
    require(isinstance(item["id"], str) and ID.fullmatch(item["id"]))
    require(item["path"] is None or path_id(item["path"]) == item["id"])
    require(isinstance(item["name"], str) and isinstance(item["state"], dict))
    require(isinstance(item["token"], str) and ID.fullmatch(item["token"]))
    require(
        isinstance(item["saved_at"], str)
        and datetime.fromisoformat(item["saved_at"]).tzinfo is not None
    )
    require(item["revision"] is None or isinstance(item["revision"], str))
    for key in ("name", "path", "revision", "state"):
        inspect(item[key], key)


def file(root, key):
    require(isinstance(key, str) and ID.fullmatch(key))
    return state_path(root, "drafts", key + ".json")


def me():
    """Who a draft or a save is by. None without sign-in."""
    person = access.person()
    return person and {"id": person.id, "name": person.name}


def someone_else(by):
    person = me()
    return bool(by and person and by["id"] != person["id"])


def shown(by):
    """What a page is told of whose a draft is."""
    return {"name": by["name"], "other": someone_else(by)}


class Damaged(Error):
    """Only complete files with invalid content can be moved aside."""


def read(root, key):
    path = file(root, key)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT:
        raise OSError("Cannot read a complete draft.")
    with path.open("rb") as source:
        data = source.read(LIMIT + 1)
    if len(data) != info.st_size:
        raise OSError("Incomplete draft read.")
    try:
        item = json.loads(data.decode())
        require(isinstance(item, dict) and item.get("id") == key)
        validate(item)
        json.dumps(item, ensure_ascii=False).encode()
    except (ValueError, TypeError, RecursionError, OverflowError) as exc:
        raise Damaged(reason="A damaged draft was left in place.") from exc
    if type(item["version"]) is not int or item["version"] != VERSION:
        raise Damaged(reason="An unsupported draft version was left in place.")
    return item


@contextmanager
def locked(root):
    try:
        folder = state_path(root, "drafts")
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except (ValueError, OSError) as exc:
        raise Error(reason=reason(exc)) from exc
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError as exc:
            raise Error(reason=reason(exc)) from exc
        yield fd
    finally:
        # Closing alone leaves it taken while a process which another thread
        # has just started still has a copy of the file.
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def discover(root, key, aside):
    """Only user-visible reads may retire an incompatible draft."""
    try:
        return read(root, key)
    except Damaged:
        pass

    # A writer may have installed a valid draft since the first read.
    with locked(root) as fd:
        path = file(root, key)
        try:
            return read(root, key)
        except Damaged:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise

        # Publish without replacement. A crash before unlink leaves two
        # names for the same inode, so a retry can finish the same move.
        name = f"{key}-{info.st_ino:x}.aside"
        while True:
            dest = state_path(root, "drafts", name)
            try:
                os.link(path, dest, follow_symlinks=False)
                break
            except FileExistsError:
                if os.path.samestat(info, dest.lstat()):
                    break
                name = f"{key}-{secrets.token_hex(16)}.aside"
        os.fsync(fd)
        remove(root, key, fd)
        aside.append(dest.relative_to(root).as_posix())
        return None


def refused(old):
    """That a draft is not what the page takes it for, and whose it is where
    that is somebody else."""
    by = old and old.get("by")
    whose = {"by": by["name"]} if someone_else(by) else {}
    return Error("draft_changed", saved_at=old["saved_at"] if old else None, **whose)


def compare(root, key, token, *, missing_ok=False, over=False):
    """``over``: the person has said that another's draft may be changed. Having
    its token is not enough, since whoever opens the job is given that."""
    old = read(root, key)
    if old is None and missing_ok:
        return None
    if token != (old["token"] if old else None):
        raise refused(old)
    if old and over is not True and someone_else(old.get("by")):
        raise refused(old)
    return old


# The version a page got when its run was accepted, and the one which that run
# makes of it by registering the same file.
registering = OrderedDict()


# Which page saved a version, so that another page can be told who changed the
# job. Kept while the server runs.
saved_by = OrderedDict()
STARTED = time.time()


def wrote(token, client):
    at = datetime.now(timezone.utc).isoformat()
    saved_by[token] = (at, str(client or "")[:80], me())
    while len(saved_by) > 200:
        saved_by.popitem(last=False)


def version(root, path, data, layout):
    """A job file and its layout as the record knows them."""
    return digest(
        json.dumps([location(root, path), digest(data), digest(layout)]).encode()
    )


def writer(root, path, token):
    """Who made the version of a job file, as far as it is known."""
    if found := saved_by.get(token):
        at, client, by = found
        name = {"name": by["name"]} if someone_else(by) else {}
        return dict(at=at, client=client, outside=False, **name)
    try:
        written = path.stat().st_mtime
    except OSError:
        return dict(at=None, client="", outside=False)
    if access.person():
        # A save before the server was started again is in the record. One
        # older than the file is not what made it.
        from .pipeline import layout_file

        layout = content(layout_file(path))
        made = version(root, path, content(path), layout)
        if saved := accounts.Store(root).saver(made, written):
            at = datetime.fromtimestamp(saved["time"], timezone.utc).isoformat()
            name = {"name": saved["name"]} if someone_else(saved) else {}
            return dict(at=at, client="", outside=False, **name)
    at = datetime.fromtimestamp(written, timezone.utc).isoformat()
    # Before this server began, an editor of an earlier one may have saved it.
    return dict(at=at, client="", outside=written > STARTED)


def follow(before, after):
    registering[before] = after
    while len(registering) > 200:
        registering.popitem(last=False)


def put(root, body):
    state = body.get("state")
    # The job file as it was opened is kept for "Keep my edits", but not where
    # its text, a comment for one, looks like it holds a secret.
    base = str(state.get("base", "")) if isinstance(state, dict) else ""
    if SECRET.search(blind_job(base)):
        state = {k: v for k, v in state.items() if k != "base"}
        # Only the names, so that the editor can say what would be missing.
        state["without"] = [k for k in LOSABLE if re.search(rf"(?m)^{k}\s*:", base)]
        if re.search(r"(?m)(^|\s)#", base):
            state["without"].append("comments")
        body = {**body, "state": state}
    path = body.get("path")
    # The page names the first draft of a new job, so that where the answer is
    # lost it can find it again, and a second try does not leave two.
    mint = body.get("mint")
    require(mint is None or (isinstance(mint, str) and ID.fullmatch(mint)))
    key = (
        path_id(path)
        if path is not None
        else body.get("id") or mint or secrets.token_hex(32)
    )
    require(body.get("id") in (None, key))
    with locked(root) as fd:
        old = compare(root, key, body.get("token"), over=body.get("over"))
        if old is None and body.get("id") is not None:
            raise Error("draft_changed", saved_at=None)
        if old:
            require(old["path"] == path)
        revision = old["revision"] if old else body.get("revision")
        after = registering.get(revision)
        if old and after and after == body.get("revision"):
            revision = after
        saved = dict(
            id=key,
            token=secrets.token_hex(32),
            saved_at=datetime.now(timezone.utc).isoformat(),
        )
        item = dict(
            **saved,
            version=VERSION,
            path=path,
            revision=revision,
            name=body.get("name"),
            state=body.get("state"),
        )
        if person := me():
            item["by"] = person
        validate(item)
        data = json.dumps(
            item, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode()
        if len(data) > LIMIT:
            raise Error(reason="The draft exceeds 4 MiB.")
        dest = file(root, key)
        with NamedTemporaryFile(dir=dest.parent, prefix=".write-", delete=False) as out:
            tmp = Path(out.name)
            try:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
                out.close()
                if old is None:
                    # Even a transient missing-file result cannot authorize
                    # replacement of a draft whose token was never checked.
                    os.link(tmp, dest)
                else:
                    os.replace(tmp, dest)
                os.fsync(fd)
            finally:
                tmp.unlink(missing_ok=True)
        return saved


def remove(root, key, fd):
    file(root, key).unlink()
    os.fsync(fd)


@contextmanager
def saving(root, reference, path, revision, replace, *, fresh=False):
    require(isinstance(reference, dict) and reference.get("token"))
    key = reference.get("id")
    result = {}
    with locked(root) as fd:
        try:
            item = compare(root, key, reference["token"], over=reference.get("over"))
        except OSError as exc:
            raise Error(reason=reason(exc)) from exc
        if item["path"] != location(root, path) and path.exists():
            # A detached draft may be recovered under a new filename.
            # It cannot remove another existing job's draft during Save.
            raise Changed()
        if not fresh and not replace and item["revision"] not in (None, revision):
            raise Changed()
        yield result
        try:
            # Retire the draft only after the saved file and directory entry
            # are durable. A failed sync leaves a recoverable draft.
            with path.open("rb") as saved:
                os.fsync(saved.fileno())
            parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
            remove(root, key, fd)
        except (OSError, ValueError):
            result["draft_warning"] = "Saved the job but could not remove the draft."


def reason(exc):
    if isinstance(exc, Error) and "reason" in exc.result:
        return exc.result["reason"]
    if isinstance(exc, OSError) and exc.strerror:
        return "Cannot access drafts. " + exc.strerror
    return "Cannot access drafts. Check the project folder and permissions."


def tables(state):
    """Target tables typed into a draft so far."""
    steps = state.get("steps")
    if not isinstance(steps, dict):
        return []
    return list(
        dict.fromkeys(
            step["table"]
            for step in steps.values()
            if isinstance(step, dict)
            and step.get("type") == "load"
            and isinstance(step.get("table"), str)
            and step["table"]
        )
    )


def listing(root):
    items = []
    ignored = []
    aside = []
    try:
        folder = state_path(root, "drafts")
        for path in folder.iterdir():
            if path.suffix != ".json":
                continue
            try:
                item = discover(root, path.stem, aside)
                if item:
                    found = dict(
                        {k: item[k] for k in ("id", "path", "name", "saved_at")},
                        tables=tables(item["state"]),
                    )
                    if by := item.get("by"):
                        found["by"] = shown(by)
                    items.append(found)
            except (ValueError, OSError) as exc:
                ignored.append(reason(exc))
    except FileNotFoundError:
        pass
    except (ValueError, OSError) as exc:
        ignored.append(reason(exc))
    items.sort(key=lambda item: item["saved_at"], reverse=True)
    return dict(drafts=items, ignored=ignored, aside=aside)


def request(root, action, body):
    try:
        key = body.get("id")
        if action == "draft_list":
            return listing(root)
        if action == "draft_put":
            return put(root, body)
        if action == "draft_get":
            try:
                if body.get("path") is not None:
                    target = path_id(body["path"])
                    require(key is None or target == key)
                    key = target
                aside = []
                item = discover(root, key, aside) if key is not None else None
                if item:
                    item.pop("version")
                    if by := item.get("by"):
                        item["by"] = shown(by)
                return dict(draft=item, ignored=None, aside=aside[0] if aside else None)
            except (ValueError, OSError) as exc:
                return dict(
                    draft=None, ignored=reason(exc), unreadable=isinstance(exc, OSError)
                )
        if action == "draft_drop":
            with locked(root) as fd:
                if compare(
                    root,
                    key,
                    body.get("token"),
                    missing_ok=True,
                    over=body.get("over"),
                ):
                    remove(root, key, fd)
            return {"ok": True}
        raise Error(reason="Unknown draft action.")
    except Error as exc:
        return exc.result
    except (ValueError, OSError, RecursionError, TypeError) as exc:
        return dict(error="draft_unavailable", reason=reason(exc))
