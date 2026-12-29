"""How much memory the jobs of this computer may use together, as its user chose.

There is one choice for each user, not for each project: the editor, a terminal,
cron and other projects share it. Nothing here loads the engine.
"""

import json
import math
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

import psutil

from . import memory
from .state import StoreError, content, digest, state_path

GIB = 1 << 30
SHARED = "ICEBREWER_SHARED"
PRESETS = ("light", "normal", "much")


def shared():
    """The folder which several accounts use as one, or None."""
    value = os.environ.get(SHARED, "").strip()
    return Path(value).expanduser() if value else None


def checked(folder):
    """Refuse a folder whose files another user could replace."""
    private = shared() is None
    try:
        info = os.lstat(folder)
    except OSError as exc:
        raise StoreError("sharedMissing", folder) from exc
    trusted = info.st_uid == os.getuid()
    if private:
        trusted = trusted and not info.st_mode & 0o077
    else:
        # Its owner and its group are chosen by whoever made it.
        trusted = not info.st_mode & 0o002
    if not (info.st_mode & 0o170000 == 0o040000 and trusted):
        raise StoreError("sharedUnsafe", folder)
    if not os.access(folder, os.R_OK | os.W_OK | os.X_OK):
        raise StoreError("sharedMissing", folder)
    return folder


def _file():
    if folder := shared():
        return checked(folder) / "memory.json"
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "icebrewer" / "memory.json"


def unwritable():
    """The folder of the choice where this account cannot write it, or None."""
    if shared() is not None:
        return None  # checked() says what is wrong with it.
    try:
        folder = wanted = _file().parent
        while not folder.exists():
            folder = folder.parent
        return None if os.access(folder, os.W_OK | os.X_OK) else str(wanted)
    except (OSError, RuntimeError):
        return None


def replace(path, text):
    """Write a file in one step, readable by those who share its folder."""
    with NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=".new-", delete=False
    ) as out:
        try:
            out.write(text)
            out.flush()
            share(out.fileno(), path.parent)
            os.replace(out.name, path)
        except BaseException:
            os.unlink(out.name)
            raise


def share(fd, folder):
    """In a shared folder the group may use a new file, whatever the umask."""
    if shared() is None:
        os.fchmod(fd, 0o600)
        return
    try:
        os.fchown(fd, -1, folder.stat().st_gid)
        os.fchmod(fd, 0o660)
    except PermissionError:
        pass  # Made by another account, which has set both.


def presets():
    """Memory in bytes and jobs at a time for each of the three choices."""
    total = memory.total_memory()
    cores = max(1, (os.cpu_count() or 1) // 4)
    most = total * 7 // 10
    many = max(1, min(4, cores, most // (2 * GIB)))
    if contained():
        # The limit of a container was already chosen for what runs in it.
        return dict(
            light=(most, 1), normal=(most, min(2, many)), much=(most, many)
        )
    return dict(
        light=(min(max(total // 4, 2 * GIB), most), 1),
        normal=(max(total // 2, min(2 * GIB, most)), min(2, cores)),
        much=(most, many),
    )


def contained():
    return memory.total_memory() < psutil.virtual_memory().total


def current():
    """The choice in force: its name, whether it was made, bytes and jobs."""
    found = {}
    try:
        found = json.loads(_file().read_text(encoding="utf-8"))
        name = found["choice"]
        if name == "custom":
            size, jobs = int(found["memory"]), int(found["jobs"])
            if size < 1 or not 1 <= jobs <= 64:
                raise ValueError
            return dict(
                choice=name,
                chosen=True,
                # A container or another machine may have less than when chosen.
                memory=min(size, memory.total_memory()),
                jobs=jobs,
            )
        size, jobs = presets()[name]
        return dict(choice=name, chosen=True, memory=size, jobs=jobs)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RuntimeError):
        # A RuntimeError is an account without a home folder.
        size, jobs = presets()["light"]
        return dict(choice="light", chosen=False, memory=size, jobs=jobs)


def choose(name, size=None, jobs=None):
    if name in PRESETS:
        found = dict(choice=name)
    elif name == "custom":
        if type(jobs) is not int or not 1 <= jobs <= 64:
            raise ValueError("Choose from 1 to 64 jobs at a time")
        if isinstance(size, str):
            # Every size here is shown as computers are sold, in powers of two.
            unit = re.sub(r"(?i)(?<=[mg])b$", "iB", size.strip())
            size = memory.parse(unit, memory.total_memory())
        if type(size) is not int or not 0 < size <= memory.total_memory():
            raise ValueError("Use a positive memory size this computer has")
        found = dict(choice=name, memory=size, jobs=jobs)
    else:
        raise ValueError("Use light, normal, much or a memory size such as 6GB")
    path = _file()
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        replace(path, json.dumps(found) + "\n")
    except OSError as exc:
        if shared() is not None:
            raise
        raise StoreError("choiceUnwritable", path.parent) from exc
    return current()


def left():
    """Bytes nobody uses now. psutil reports the host's in a container, where
    the control group says what is left."""
    free = psutil.virtual_memory().available
    for path in memory.limit_files():
        v2 = path.name == "memory.max"
        usage = path.with_name("memory.current" if v2 else "memory.usage_in_bytes")
        try:
            limit = int(path.read_text(encoding="utf-8"))
            used = int(usage.read_text(encoding="utf-8"))
            stat = path.with_name("memory.stat").read_text(encoding="utf-8")
        except (OSError, ValueError):
            continue
        # The kernel gives back the pages of files when a process needs them.
        prefix = "" if v2 else "total_"
        for size in re.findall(rf"^{prefix}(?:in)?active_file (\d+)$", stat, re.M):
            used -= int(size)
        free = min(free, limit - used)
    return max(0, free)


def swap():
    """Bytes of swap space nobody uses, to which Linux moves memory before it ends
    a process."""
    free = psutil.swap_memory().free
    total = psutil.virtual_memory().total
    for path in memory.limit_files():
        try:
            if int(path.read_text(encoding="utf-8")) >= total:
                continue
        except (OSError, ValueError):
            continue  # No limit here.
        try:
            most = path.with_name("memory.swap.max").read_text(encoding="utf-8").strip()
            used = path.with_name("memory.swap.current").read_text(encoding="utf-8")
            if most != "max":
                free = min(free, int(most) - int(used))
        except (OSError, ValueError):
            return 0
    return max(0, free)


def past(root, job):
    """What earlier runs say about the next: the most memory a recent success
    used, the seconds the last one took, and the limit which stopped the last."""
    result = dict(peak=None, seconds=None, short=None)
    path = state_path(root, "jobs.db")
    if not path.is_file():
        return result
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            newest = db.execute(
                "SELECT status, memory FROM runs WHERE job=? AND status!='running'"
                " ORDER BY rowid DESC LIMIT 1",
                (job,),
            ).fetchone()
            rows = db.execute(
                "SELECT duration, memory FROM runs WHERE job=? AND status='success'"
                " ORDER BY rowid DESC LIMIT 10",
                (job,),
            ).fetchall()
    except sqlite3.Error:
        return result
    peaks = [peak for _, text in rows if (peak := _report(text).get("peak_bytes"))]
    if peaks:
        result["peak"] = max(peaks)
    if rows:
        result["seconds"] = rows[0][0]
    if newest and newest[0] != "success":
        report = _report(newest[1])
        if report.get("short"):
            result["short"] = report.get("limit_bytes")
    return result


def _report(text):
    try:
        return json.loads(text) or {} if text else {}
    except ValueError:
        return {}


def largest(root):
    """The job of this project which used the most memory so far, to compare."""
    path = state_path(root, "jobs.db")
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute(
                "SELECT job, json_extract(memory, '$.peak_bytes') AS peak FROM runs"
                " WHERE status='success' AND peak IS NOT NULL ORDER BY peak DESC LIMIT 1"
            ).fetchone()
    except sqlite3.Error:
        return None
    return dict(job=row[0], bytes=row[1]) if row else None


def size(value):
    """A size as computers are sold: 16 GiB of memory is 16GB."""
    value = value / GIB
    if value < 1:
        return f"{max(1, round(value * 1024))}MB"
    return f"{value:.1f}".removesuffix(".0") + "GB"


def enough(value):
    """A round size to choose which holds this many bytes."""
    return f"{math.ceil(value / GIB)}GB"


def describe(root=None):
    """What the page which asks for the choice shows."""
    total = memory.total_memory()
    now = current()
    result = dict(
        **now,
        total=total,
        contained=contained(),
        unwritable=unwritable(),
        presets={k: dict(memory=m, jobs=n) for k, (m, n) in presets().items()},
    )
    if root is not None:
        result["largest"] = largest(root)
        try:
            saved = memory.settings(root)
        except StoreError:
            raise
        except ValueError:
            if memory.current_override() is not None or "ICEBREWER_MEMORY" in os.environ:
                raise
            # The choice can still be made, and the limit taken away.
            result["job_limit_unusable"] = True
            result["job_limit_revision"] = digest(content(state_path(root, "memory.txt")))
            return result
        if saved["source"] != "auto":
            result["job_limit_revision"] = saved["revision"]
            result["job_limit"] = saved["limit_bytes"]
            result["job_limit_source"] = saved["source"]
    return result
