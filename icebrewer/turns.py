"""One line for every job of this computer, and the memory each has taken.

There is no program which stays running. A process which wants to run a job
writes itself into a small file, under a lock, and keeps a lock on a file of its
own for as long as it lives. When it ends, even by ``kill -9``, the kernel lets
that lock go, and whoever looks next takes the entry out. This module loads
neither the engine nor the YAML parser, so that waiting costs little memory.

Locks are always taken in one order: the lock of a job first, memory last.
Whoever holds memory never waits for anything.
"""

import errno
import fcntl
import json
import os
import re
import signal
import sqlite3
import sys
import threading
import time
from concurrent.futures import wait as wait_tasks
from contextlib import closing, contextmanager, suppress
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import psutil

from . import budget, memory
from .i18n import strings
from .state import StoreError, job_id, state_path, shown_name

PAUSE = 0.2  # Seconds between two looks at the line.
FLOOR = 512 << 20  # A job which starts alone gets at least this much.
MARGIN = 64 << 20
GRACE = 3  # Seconds in which the process of an ended job may still be there.
STALL = 10  # Seconds without a look at the line, after which others may pass.
LOOK = 2  # Seconds in which a process which is not suspended looks again.
# What every entry says. Anything else in the file is not one.
FIELDS = frozenset(
    "id root inode job name origin state blocked whole exact most peak short"
    " seconds held since started stoppable turn".split()
)

# The turn of the job which runs here, for its memory meter.
active = ContextVar("turn", default=None)
# A person asked what runs here to stop: the Stop button, stop all or Ctrl+C.
# Each leaves this before anything is ended. What ends a process without it,
# a timeout or a shutdown, is a failure and is told.
asked_by_hand = False
# A person ended what had started this run, which goes on another time.
left_by_hand = False


def by_hand(error=None):
    """Whether a person asked for the Stop."""
    return asked_by_hand or isinstance(error, KeyboardInterrupt)


# A turn taken before the engine was loaded, for the job which is run next.
given = None
# Set by the commands which end cleanly at SIGTERM. Others cannot be stopped
# from another window.
stoppable = False
# Set once SIGTERM is handled here. A Stop which comes before is kept in the line.
listening = False
# The jobs of the run which goes on here, after they have ended (a _Run).
_ended = ContextVar("ended", default=None)
# The turns here which write a table, or have written their last one. A Stop
# does not signal then: what is being written is finished, and the next table and
# the next job ask before they begin (``heed``, ``_looking``).
_busy = set()
_gate = threading.RLock()
_closed = False  # A Stop is being obeyed, and no further write begins.
_marks = {}  # The writes which are under way: mark -> (its thread, its turn).
# Calculations which a Stop has left behind. No thread can be ended, so the
# process ends without waiting for them (cli.interruptible).
left = []
# What a run in this process looks at while it waits (jobs.check_stop).
check_stop = lambda: None  # noqa: E731


class NotStarted(Exception):
    """The job did not start, and nothing was changed. Trying later may work."""

    status = 75  # EX_TEMPFAIL, which is not the status of a failed job.

    def __init__(self, name):
        super().__init__(name)
        self.name = name


class Cancelled(NotStarted):
    pass


class TimedOut(NotStarted):
    pass


class AlreadyWaiting(NotStarted):
    status = 0


def place():
    """The folder of the line. It is local, since a lock on a home folder which
    is on the network cannot be trusted, and a restart may empty it."""
    folder = budget.shared()
    if folder is None:
        name = f"icebrewer-{os.getuid()}"
        folder = Path("/tmp") / name
        try:
            _make(folder)
        except OSError as exc:
            # Such as a container whose root is read-only.
            shm = Path("/dev/shm")
            if exc.errno not in (errno.EROFS, errno.EACCES) or not shm.is_dir():
                raise
            folder = shm / name
            _make(folder)
    return budget.checked(folder)


def _make(folder):
    with suppress(FileExistsError):
        folder.mkdir(mode=0o700)


def _open(folder, name, flags=os.O_RDWR):
    fd = os.open(
        folder / name, flags | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600
    )
    if os.fstat(fd).st_uid == os.getuid():
        budget.share(fd, folder)
    return fd


def _free(fd):
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _read(folder):
    try:
        found = json.loads((folder / "line.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    # An entry which is left out here is written again by its own process.
    return [
        e
        for e in (found if isinstance(found, list) else [])
        if isinstance(e, dict)
        and FIELDS <= e.keys()
        and re.fullmatch("[0-9a-f]{16}", str(e["id"]))
    ]


@contextmanager
def _unsuspended():
    """Ctrl+Z comes into effect after the block. A process suspended with the lock
    of the line would keep every job of the computer waiting."""
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGTSTP])
    # The mask holds for this thread only, and another one which takes the signal
    # stops the whole process. So the main thread also catches it meanwhile.
    asked = []
    caught = (
        threading.current_thread() is threading.main_thread()
        and signal.getsignal(signal.SIGTSTP) == signal.SIG_DFL
    )
    if caught:
        signal.signal(signal.SIGTSTP, lambda *_: asked.append(True))
    try:
        yield
    finally:
        if caught:
            signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        if asked:
            os.kill(os.getpid(), signal.SIGTSTP)


def _lock(fd):
    """Wait for the lock without sleeping in the kernel for it. A Mac gives it to a
    waiter even while that one is stopped, and it then stays taken."""
    pause = 0.001
    while not _free(fd):
        time.sleep(pause)
        pause = min(pause * 2, 0.02)


@contextmanager
def book():
    """The entries, for one process at a time. What is changed in them is kept."""
    folder = place()
    fd = None
    with _unsuspended():
        try:
            while True:
                fd = _open(folder, "lock")
                _lock(fd)
                with suppress(FileNotFoundError):
                    # A cleaner of /tmp may have taken the file away meanwhile.
                    if os.path.samestat(os.fstat(fd), os.stat(folder / "lock")):
                        break
                os.close(fd)
                fd = None
            entries = _read(folder)
            before = json.dumps(entries)
            runs = {}
            entries[:] = [e for e in entries if _alive(folder, e, runs)]
            yield entries
            if json.dumps(entries) != before:
                budget.replace(folder / "line.json", json.dumps(entries))
        finally:
            if fd is not None:
                # A child which another thread has just forked has the file too.
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)


def _alive(folder, entry, runs):
    """Whether the process of an entry is still there. ``runs`` keeps the answer
    for the file which many ended jobs of one run share."""
    if entry["state"] == "after" and (name := entry.get("run")):
        if name not in runs:
            runs[name] = bool(re.fullmatch("[0-9a-f]{16}", name)) and _held(
                folder / (name + ".run")
            )
        return runs[name]
    path = folder / (entry["id"] + ".turn")
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        if not _free(fd):
            entry["used"] = _number(os.pread(fd, 32, 0))
            stamp, now = os.fstat(fd).st_mtime_ns, time.monotonic()
            if _looks.get(entry["id"], (None,))[0] != stamp:
                _looks[entry["id"]] = stamp, now
            return True
        _looks.pop(entry["id"], None)
        path.unlink(missing_ok=True)
        return False
    finally:
        os.close(fd)


def _held(path):
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        if not _free(fd):
            return True
        path.unlink(missing_ok=True)
        return False
    finally:
        os.close(fd)


# When each process was last seen to look at the line, by the clock of this one:
# that of the computer can be set, and stands still while it sleeps.
_looks = {}


def stalled(entry):
    """Whether the process of a waiting job is suspended, as by Ctrl+Z."""
    seen = _looks.get(entry["id"])
    return (
        entry["state"] == "waiting"
        and seen is not None
        and time.monotonic() - seen[1] > STALL
    )


def idle(entry):
    """Seconds since the process of an entry looked at the line, for a command
    which has not seen the line before. The clock may have been set meanwhile."""
    seen = _looks.get(entry["id"])
    return time.time() - seen[0] / 1e9 if seen else 0


def held_up(entry):
    """Whether those behind a waiting job may start before it."""
    return entry["blocked"] or stalled(entry)


def _number(data):
    try:
        return int(data)
    except ValueError:
        return 0


def waiting(entries):
    return sorted(
        (e for e in entries if e["state"] == "waiting"), key=lambda e: e["turn"]
    )


def running(entries):
    return sorted(
        (e for e in entries if e["state"] == "running"), key=lambda e: e["started"]
    )


def same(a, b):
    return all(a[k] == b[k] for k in ("root", "inode", "job"))


def follows(entry, other):
    """Whether a job waits for another one of its project to end."""
    return other["job"] in entry.get("follows", ()) and same(
        dict(entry, job=other["job"]), other
    )


def inode(root):
    """Containers which share a line may each have another project at one path."""
    try:
        return os.stat(root).st_ino
    except OSError:
        return None


def of(entry, root):
    """Whether an entry is of this project."""
    return entry["root"] == str(root) and entry["inode"] == inode(root)


def need(entry, choice):
    """The memory which a job takes when it starts."""
    if entry["exact"]:
        return entry["exact"]
    if entry["whole"]:
        size = choice["memory"]
    elif entry["peak"] or entry["short"]:
        # The largest of the recent runs and a fifth more.
        size = max((entry["peak"] or 0) * 6 // 5, (entry["short"] or 0) * 3 // 2)
    else:
        size = choice["memory"] // choice["jobs"]
    return min(size, entry["most"] or size, choice["memory"])


def obstacle(entry, others, choice, spare=None):
    """What keeps a job from starting beside these: "jobs", "memory" or None.
    A job alone always starts, whatever other programs use."""
    if not others:
        return None
    if len(others) >= choice["jobs"]:
        return "jobs"
    wanted = need(entry, choice)
    held = [e["held"] or need(e, choice) for e in others]
    if sum(held) + wanted > choice["memory"]:
        return "memory"
    # What the others were promised and have not used yet is not free either.
    promised = sum(max(0, h - e.get("used", 0)) for h, e in zip(held, others))
    return "memory" if spare is not None and wanted + promised > spare else None


def spare():
    return budget.left() - memory.total_memory() // 10


def plan(entries, choice, room=None, now=None):
    """Who runs, who waits and what each waits for, in the order of the line."""
    now = time.time() if now is None else now

    def remaining(e):
        if e["seconds"] is None:
            return None
        rest = e["seconds"] - max(0, now - e["started"])
        return rest if rest > 0 else None

    going, line = running(entries), waiting(entries)
    while line and not (
        held_up(line[0])
        or any(same(e, line[0]) for e in going)
        or obstacle(line[0], going, choice, room)
    ):
        # Nothing holds it, so its process is about to start.
        going.append(dict(line.pop(0), state="running", started=now))
    result = dict(
        jobs=choice["jobs"],
        running=[dict(e, left=remaining(e)) for e in going],
        waiting=[],
        short=None,
    )
    never = float("inf")
    ends = [(remaining(e) or never, i, e) for i, e in enumerate(going)]
    clock = 0
    first = next((e for e in line if not held_up(e)), None)
    for place_, entry in enumerate(line, 1):
        item = dict(entry, place=place_, need=need(entry, choice), after=None, how=None)
        result["waiting"].append(item)
        if entry["blocked"]:
            # The same job runs, or waits further ahead.
            before = [e for e in line[: place_ - 1] if same(e, entry)]
            before = before or [e for e in going if same(e, entry)]
            if entry.get("follows"):
                before = [e for e in line + going if follows(entry, e)]
            if before:
                item.update(after=before[-1], how="after")
            continue
        if stalled(entry):
            item["how"] = "stalled"
            continue
        by = None
        while obstacle(entry, [e for _, _, e in ends], choice):
            ends.sort(key=lambda x: x[:2])
            clock, _, by = ends.pop(0)
        if entry is first:
            lacking = obstacle(entry, going, choice, room)
            if lacking and by is None:
                by = min(ends, key=lambda x: x[:2])[2]
            if by:
                item.update(after=by, how="after")
            if lacking == "memory":
                item["memory"] = item["need"]
                result["short"] = entry
        else:
            ahead = [e for e in line[: place_ - 1] if not held_up(e)]
            item.update(after=ahead[-1], how="next")
        ends.append((clock + (entry["seconds"] or never), len(ends) + place_, entry))
    return result


def look():
    """The line as it is now."""
    choice = budget.current()
    with book() as entries:
        return plan(entries, choice, spare() if waiting(entries) else None)


def called(entry, root=None):
    """The name of a job, with its folder where that is another project."""
    if root is not None and not of(entry, root):
        return f"{entry['name']} ({Path(entry['root']).name})"
    return entry["name"]


def said(item, t, root=None):
    """Where a job is in the line, in the words every screen uses."""
    if item["state"] == "running":
        rest = left_text(item.get("left"), t)
        return " · ".join(filter(None, (t["running"], rest)))
    return t["linePlace"].format(place=item["place"]) + " · " + reason(item, t, root)


def reason(item, t, root=None):
    """What has to end before a waiting job starts."""
    if item.get("retry") and not item.get("due"):
        text = t["rtState"]
    elif item["blocked"] and not item.get("follows"):
        text = t["lineSame"]
    elif item["how"] == "stalled":
        text = t["lineStalled"]
    elif item["after"]:
        key = "lineAfter" if item["how"] == "after" else "lineNext"
        text = t[key].format(job=called(item["after"], root))
    else:
        text = t["lineSoon"]
    if item.get("memory"):
        text += " · " + t["lineNeeds"].format(size=budget.size(item["memory"]))
    return text


def left_text(seconds, t):
    if seconds is None:
        return None
    if seconds < 60:
        return t["lineSeconds"].format(count=max(10, -(-int(seconds) // 10) * 10))
    return t["lineMinutes"].format(count=-(-int(seconds) // 60))


class _Run:
    """The jobs of one run which have ended. Their entries stay in the line, so
    that a Stop for one of them is obeyed. One file, whose lock is held, and one
    thread stand for all of them, however many there are."""

    def __init__(self):
        self.ended = {}  # ID to entry.
        self.name = uuid4().hex[:16]
        self.fd = None
        self._closing = threading.Event()
        self._watcher = None
        self._asked = False

    def keep(self, entries, entry):
        """Take over an entry, inside ``book``."""
        if self.fd is None:
            self.fd = self._lock_file()
        entry.update(state="after", held=0, blocked=False, run=self.name)
        self.ended[entry["id"]] = entry

    def _lock_file(self):
        fd = _open(place(), self.name + ".run", os.O_RDWR | os.O_EXCL)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd

    def watch(self):
        if self._watcher is None:
            self._watcher = threading.Thread(target=self._watch, daemon=True)
            self._watcher.start()

    def _watch(self):
        global asked_by_hand
        while not self._closing.wait(0.5):
            with suppress(OSError, ValueError):
                ended = dict(self.ended)
                found = {e["id"]: e for e in _read(place())}
                if ended.keys() - found.keys():
                    self._write_again()
                elif listening and not self._asked:
                    if any(found[key].get("halt") for key in ended):
                        with _gate:
                            if not _writing_now():
                                self._asked = asked_by_hand = True
                                os.kill(os.getpid(), signal.SIGTERM)

    def _write_again(self):
        """A cleaner of /tmp took the files away. The run still goes on."""
        with book() as entries:
            if self._closing.is_set():
                return
            with suppress(FileExistsError):
                fd = self._lock_file()
                os.close(self.fd)
                self.fd = fd
            there = {e["id"] for e in entries}
            entries.extend(e for k, e in list(self.ended.items()) if k not in there)

    def halted(self):
        """Whether Stop was pressed for a job of this run, also one which was
        then writing its last table and so went on to its end."""
        with suppress(OSError, ValueError):
            return any(e.get("halt") for e in _read(place()) if e["id"] in self.ended)
        return False

    def end(self):
        if self.fd is None:
            return
        self._closing.set()
        if self._watcher:
            self._watcher.join(2)
        try:
            with suppress(OSError, StoreError):
                with book() as entries:
                    entries[:] = [e for e in entries if e["id"] not in self.ended]
                (place() / (self.name + ".run")).unlink(missing_ok=True)
        finally:
            os.close(self.fd)
            self.fd = None


@contextmanager
def span():
    """One press of Run, from its first job to its last. The jobs in it stay
    findable until the end, so that a Stop for one which has just ended is
    kept for those which follow. Gives the run to the outermost block, which
    may end it early with ``end``, and None to those inside."""
    if _ended.get() is not None:
        yield
        return
    run = _Run()
    token = _ended.set(run)
    try:
        yield run
    finally:
        _ended.reset(token)
        run.end()


def writes():
    """How many writes of this process are under way, asked by a thread which is
    in none of its own. A Stop may have left a mark of one of those: see
    ``writing``."""
    me = threading.get_ident()
    for mark, (by, _) in list(_marks.items()):
        if by == me:
            _marks.pop(mark, None)
    return len(_marks)


def _writing_now():
    return bool(_marks) or any(t._complete for t in list(_busy))


def marked():
    """Whether what runs here is inside the mark of a write."""
    me = threading.get_ident()
    return any(by == me for by, _ in list(_marks.values()))


@contextmanager
def writing(note=False):
    """Around whatever writes a table: each commit of a catalog is inside, put
    there by ``storage``, and so is a commit with the note of it, so that a Stop
    does not come between them. After a Stop none begins, other than the ``note``
    of how a run ended."""
    turn = active.get()
    # One step each to note and to take back. A Stop can still come where nothing
    # here runs after it, as Python enters or leaves a ``with``: ``writes`` drops
    # the mark then.
    mark = object()
    try:
        with _gate:
            if _closed and not (note or marked()):
                raise InterruptedError("Interrupted")
            _marks[mark] = threading.get_ident(), turn
        yield
    finally:
        _marks.pop(mark, None)
        if turn and turn._said:
            if not any(t is turn for _, t in list(_marks.values())):
                turn.say_writing(False)


def abandon(tasks):
    """Stop is obeyed while ``tasks`` calculate. No further write begins, one
    which is under way is finished, and those which do not end soon are left."""
    global _closed
    with _gate:
        _closed = True
    while writes():
        time.sleep(0.05)
    # A Python step ends its own process when it sees the Stop.
    left.extend(wait_tasks(tasks, timeout=1).not_done)


def wrote():
    """The write which ``writing`` is around has begun, and will be finished."""
    if turn := active.get():
        turn.say_writing(True)


def complete():
    """Every table of the job which runs here is written."""
    if turn := active.get():
        with _gate:
            turn._complete = True
            _busy.add(turn)


def more():
    """A further round of the job which runs here follows, so that its tables are
    to be written again, and a Stop counts for it again."""
    if turn := active.get():
        with _gate:
            turn._complete = False
            _busy.discard(turn)


def heed():
    """Act on a Stop now rather than at the next look of the watcher, such as
    before a table is replaced."""
    if turn := active.get():
        turn.heed()


def act(op, key):
    """Move an entry to the front, take it out of the line or stop its job. None
    where there is no such entry: the run has ended."""
    choice, room = budget.current(), spare()
    with book() as entries:
        entry = next((e for e in entries if e["id"] == key), None)
        if entry is None:
            return None
        if op == "first" and entry["state"] == "waiting":
            line = waiting(entries)
            places = [e["turn"] for e in line]
            # What is about to start is shown as running, and is not held up.
            going = {e["id"] for e in plan(entries, choice, room)["running"]}
            line.sort(key=lambda e: (e["id"] not in going, e is not entry))
            for e, place_ in zip(line, places):
                e["turn"] = place_
        elif op in ("cancel", "stop") and entry["state"] == "waiting":
            entry["cancel"] = True
            if op == "stop":
                entry["halt"] = True
        # "Cancel" was offered while it waited, and it has started since.
        elif op in ("cancel", "stop") and entry["stoppable"]:
            entry["cancel"] = entry["halt"] = True
        else:
            return False
        return True


def title(text, fallback):
    """The name of a job without its YAML being read as a whole."""
    match = re.search(r"^name:[ \t]+(\S.*?)[ \t]*$", text, re.M)
    if not match:
        return fallback
    value = match[1]
    if quoted := re.match(r"\"(?:[^\"\\]|\\.)*\"", value):
        with suppress(ValueError):
            return json.loads(quoted[0])
    if quoted := re.match(r"'((?:[^']|'')*)'", value):
        return quoted[1].replace("''", "'")
    return re.sub(r"\s+#.*$", "", value) or fallback


def _today(text, now=None):
    """The run date of a job which starts now, or None where it has no such rule.
    The parser is loaded only for a job which may have one."""
    if "run_date" not in text:
        return None
    from ruamel.yaml import YAML, YAMLError

    try:
        rule = YAML(typ="safe", pure=True).load(text)["run_date"]
        now = (now or datetime.now(timezone.utc)).astimezone(
            ZoneInfo(rule.get("timezone", "UTC"))
        )
        return (now.date() - timedelta(rule["days_ago"])).isoformat()
    except (
        YAMLError,
        LookupError,
        AttributeError,
        TypeError,
        ValueError,
        OSError,
        OverflowError,
        RecursionError,
    ):
        return None  # The run says what is wrong.


def asks(
    text,
    date=None,
    now=None,
    *,
    file=False,
    only=False,
    transform_only=False,
    resume=False,
    repeats=None,
    from_start=False,
    same_source=False,
    new_tables=None,
    was=None,
    shown=None,
):
    """What a run is asked to do. One which waits stands for another only where
    this is the same. ``repeats`` is the ID of a run which is only made whole."""
    today = _today(text, now)
    return dict(
        date=today and (date or today),
        file=file,
        only=only,
        transform_only=transform_only,
        resume=resume,
        repeats=repeats,
        # A run which reads from the start does more than one which does not.
        **({"from_start": True} if from_start else {}),
        **({"same_source": True} if same_source else {}),
        **({"new_tables": new_tables} if new_tables else {}),
        **({"was": was} if was else {}),
        **({"shown": sorted(shown)} if shown is not None else {}),
    )


def repeated(root, job, run_id):
    """The run ID if the job has run with it. Such a run keeps its date and leaves
    out what it has loaded, so it does not do the work of a new one."""
    path = state_path(root, "jobs.db")
    if run_id is None or not path.is_file():
        return None
    with (
        suppress(sqlite3.Error),
        closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db,
    ):
        query = "SELECT 1 FROM runs WHERE job=? AND run_id=? LIMIT 1"
        if db.execute(query, (job, run_id)).fetchone():
            return run_id
    return None


def stands_for(waiting_, entry):
    """Whether a waiting job will do what this one was started for. One which is
    only being registered loads nothing, one which tries again has read its files
    already, and one which was cancelled is about to leave."""
    how = waiting_.get("asks")
    return (
        same(waiting_, entry)
        and not waiting_.get("cancel")
        and not waiting_.get("checks")
        and not waiting_["whole"]
        and not waiting_.get("retry")
        and (how is None or how == entry["asks"])
    )


def named(root, target):
    """The ID, the name and the text of a job, or None where there is no such job."""
    registered = {}
    path = state_path(root, "jobs.db")
    if path.is_file():
        with (
            suppress(sqlite3.Error),
            closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db,
        ):
            registered = {
                k: (p, v)
                for k, p, v in db.execute("SELECT id, path, version FROM jobs")
            }
    if isinstance(target, Path):
        file = target.resolve()
        key = next((k for k, (p, _) in registered.items() if p == str(file)), None)
        try:
            text = file.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return None
        if not re.fullmatch("[A-Za-z_][A-Za-z0-9_-]*", key or job_id(file)):
            return None
        key = key or job_id(file)
        return key, title(text, shown_name(key, file)), text
    if target in registered:
        text = registered[target][1]
        return target, title(text, target), text
    return None


def origin():
    """Where a command was started. One without a terminal is of a scheduler."""
    streams = (sys.stdin, sys.stderr, sys.stdout)
    try:
        terminal = any(s is not None and s.isatty() for s in streams)
    except ValueError:
        terminal = False
    return "terminal" if terminal else "schedule"


class Turn:
    """The place of one job in the line, and then its memory."""

    _beside = float("-inf")  # When another job was last seen running.

    def __init__(
        self,
        root,
        job,
        name=None,
        *,
        source=None,
        skip=False,
        checks=False,
        asks=None,
        follows=(),
        night=False,
    ):
        self.root, self.job = str(root), job
        self.limit = 0
        self.crowded = self.tight = False
        self._closing = threading.Event()
        self._keeper = None
        self._asked = self._ready = self._ran = False
        self._complete = False
        self._said = False
        saved = memory.settings(Path(root))
        past = budget.past(Path(root), job)
        entry = dict(
            id=uuid4().hex[:16],
            root=self.root,
            inode=inode(root),
            job=job,
            name=str(name or job),
            origin=source or origin(),
            checks=checks,  # It loads nothing: the job is only being registered.
            night=night,  # One of a run of all jobs, which a Stop ends as a whole.
            asks=asks,
            follows=[*follows],  # The jobs of this project which it needs first.
            state="waiting",
            blocked=bool(follows),
            whole=False,
            exact=saved["limit_bytes"] if saved["source"] in ("cli", "env") else None,
            most=saved["limit_bytes"] if saved["source"] == "saved" else None,
            peak=past["peak"],
            short=past["short"],
            seconds=past["seconds"],
            held=0,
            since=time.time(),
            started=None,
            stoppable=stoppable,
        )
        if entry["exact"] and saved["automatic"]:
            entry["exact"] = None
        self.id = entry["id"]
        until = time.monotonic() + LOOK
        while not self._enter(entry, skip, time.monotonic() >= until):
            time.sleep(PAUSE)
        self._entry = entry

    def _enter(self, entry, skip, last):
        """Go to the end of the line. With ``skip`` not behind one which does the
        same, unless that is suspended: returns False until that is certain."""
        with book() as entries:
            found = [e for e in waiting(entries) if skip and stands_for(e, entry)]
            if any(idle(e) < STALL for e in found):
                raise AlreadyWaiting(entry["name"])
            if found and not last:
                return False  # The computer may just have slept.
            entry["turn"] = max((e["turn"] for e in entries), default=0) + 1
            self.fd = _open(place(), self.id + ".turn", os.O_RDWR | os.O_EXCL)
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            entries.append(entry)
        return True

    @classmethod
    def adopt(cls, key, fd):
        """Take over a turn whose open file another process has handed on."""
        self = cls.__new__(cls)
        self.id, self.fd = key, fd
        self.limit = 0
        self.crowded = self.tight = False
        self._closing = threading.Event()
        self._keeper = None
        self._asked = self._ready = self._ran = False
        self._complete = False
        self._said = False
        with book() as entries:
            entry = next((e for e in entries if e["id"] == key), None)
            if entry is None:
                raise Cancelled(key)
            # A Stop pressed while this process starts is kept until it can end.
            entry["stoppable"] = entry["stoppable"] or stoppable
            self._entry = dict(entry)
        self.root, self.job = entry["root"], entry["job"]
        return self

    def hand_on(self):
        """Another process has the open file now, and keeps the turn alive."""
        self._closing.set()
        os.close(self.fd)
        self.fd = None

    def _mine(self, entries):
        for entry in entries:
            if entry["id"] == self.id:
                self._entry = entry
                return entry
        # A cleaner of /tmp took the files away. The turn is still held here.
        folder = place()
        with suppress(FileExistsError):
            fd = _open(folder, self.id + ".turn", os.O_RDWR | os.O_EXCL)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.close(self.fd)
            self.fd = fd
        entries.append(self._entry)
        return self._entry

    def _stop_all(self, entries, me):
        """Raise where a Stop was pressed which ends the whole run, also one for
        a job of it which has ended meanwhile. "Cancel" leaves out one job."""
        global asked_by_hand
        run = _ended.get()
        ended = run.ended if run else ()
        if any(e["id"] in ended and e.get("halt") for e in entries) or (
            me.get("halt") and (ended or me.get("night"))
        ):
            asked_by_hand = True
            raise InterruptedError("Interrupted")

    @contextmanager
    def _looking(self, tell):
        """The line, to change it. Afterwards says where the job still waits, and
        ends the wait where somebody asked for it."""
        check_stop()
        os.utime(self.fd)  # Others see that this process goes on.
        choice = budget.current()
        # A job of a chain, or one which tries again, holds some memory already.
        room = spare() + psutil.Process().memory_info().rss
        item = None
        with book() as entries:
            me = self._mine(entries)
            self._stop_all(entries, me)
            if me.get("cancel"):
                raise Cancelled(me["name"])
            yield entries, me, choice, room
            if tell and me["state"] == "waiting" and not self._ready:
                found = plan(entries, choice, room)["waiting"]
                item = next((e for e in found if e["id"] == self.id), None)
        if item:
            tell(item)

    def wait_until(self, free, deadline=None, tell=None):
        """Wait for the lock of the job, with no memory held meanwhile. Others
        may start before, since they cannot be waiting for this one."""
        self.give_back(blocked=True)
        done = self._ready = False
        while True:
            with self._looking(tell) as (entries, me, _, _):
                ahead = [
                    e
                    for e in waiting(entries)
                    if e["turn"] < me["turn"] and not stalled(e)
                ]
                if not any(same(e, me) for e in ahead + running(entries)):
                    done = free()
                    me["blocked"] = not done
                    self._ready = done
            if done:
                self._ready = False
                return
            self._pause(deadline)

    def follow(self, names, deadline=None, tell=None):
        """Wait while ``names`` says that jobs which this one needs are still to
        end, with no memory held meanwhile. Others may start before."""
        self.give_back(blocked=True)
        while found := names():
            with self._looking(tell) as (_, me, _, _):
                me.update(follows=found, blocked=True)
            self._pause(deadline)
        with book() as entries:
            self._mine(entries).update(follows=[], blocked=False)

    def _just(self):
        """Whether another job ended so shortly ago that its process may still
        hold its memory."""
        return time.monotonic() - self._beside < GRACE

    def _pause(self, deadline):
        if deadline is not None and time.monotonic() >= deadline:
            raise TimedOut(self._entry["name"])
        time.sleep(PAUSE)

    def start(self, deadline=None, tell=None):
        """Wait for a place and for memory. Returns the bytes this job may use."""
        global _closed
        _closed = False
        while True:
            with self._looking(tell) as (entries, me, choice, room):
                if me["state"] == "waiting":
                    others = running(entries)
                    if others:
                        self._beside = time.monotonic()
                    # An earlier run of this job goes on, or one which it needs
                    # has not ended. Others may pass.
                    me["blocked"] = any(same(e, me) for e in others) or any(
                        follows(me, e) for e in entries if e["state"] != "after"
                    )
                    line = [e for e in waiting(entries) if e is me or not held_up(e)]
                    if (
                        line[0] is me
                        and not me["blocked"]
                        and not obstacle(me, others, choice, room)
                        and (room >= (size := need(me, choice)) or not self._just())
                    ):
                        if not others and not me["exact"]:
                            # Other programs may hold the rest for hours.
                            size = min(size, max(room, FLOOR))
                        me.update(state="running", held=size, started=time.time())
                        if waited := me.pop("retry", None):
                            me["again"] = waited  # A "give up" may still come.
                        me.pop("due", None)
                if me["state"] == "running":
                    self.limit = self.share = me["held"]
                    self._ran = True
                    me["stoppable"] = me["stoppable"] or stoppable
                    if not me["exact"]:
                        slot = choice["memory"] // choice["jobs"]
                        self.share = max(self.limit, min(slot, me["most"] or slot))
            if self.limit:
                self._keep()
                if tell:
                    tell(None)
                return self.limit
            self._pause(deadline)

    def give_back(self, *, blocked=False, whole=False):
        """Let the memory go and wait again, keeping the place in the line."""
        self.limit = 0
        self.crowded = self.tight = False
        with book() as entries:
            me = self._mine(entries)
            me.update(state="waiting", held=0, started=None, blocked=blocked)
            me["whole"] = me["whole"] or whole

    def rest(self, run_id):
        """The run waits to be tried again: its memory goes back to the line, and
        its place is kept, which others pass meanwhile."""
        self.give_back(blocked=True)
        with book() as entries:
            self._mine(entries)["retry"] = run_id

    def tend(self):
        """Look at the line while resting. Raises where somebody cancelled, and
        is True where somebody asked to try again at once."""
        os.utime(self.fd)
        with book() as entries:
            me = self._mine(entries)
            self._stop_all(entries, me)
            if me.get("cancel"):
                raise Cancelled(me["name"])
            return me.pop("now", False)

    def rise(self, deadline=None, tell=None):
        """Wait for a place and for memory again, after ``rest``. Until it runs,
        the entry can still be found by the run which waits to be tried again."""
        with book() as entries:
            self._mine(entries)["due"] = True
        return self.start(deadline, tell)

    def borrow(self, wanted):
        """Take more of what nobody holds, at once or not at all."""
        try:
            return self._borrow(wanted)
        except (OSError, StoreError):
            return self.limit  # Without the line nothing more can be had.

    def _borrow(self, wanted):
        choice = budget.current()
        with book() as entries:
            me = self._mine(entries)
            if me["exact"] or wanted <= me["held"]:
                return self.limit
            others = sum(e["held"] for e in running(entries) if e is not me)
            own = min(me["most"] or choice["memory"], choice["memory"])
            top = min(own, choice["memory"] - others)
            room = sys.maxsize
            size = min(top, wanted + max(wanted // 10, MARGIN))
            if sys.platform != "darwin":
                # A Mac gets slower, but the Linux kernel ends a process.
                used = psutil.Process().memory_info().rss
                room = used + budget.left() - memory.total_memory() // 20
                if not others:
                    # Slower, but nobody else would let it have more later.
                    room += budget.swap()
                size = min(size, room)
            if others:
                self._beside = time.monotonic()
            if size < wanted:
                # What another thread gets later does not change why this failed.
                possible = wanted <= own
                self.crowded = possible and self._just()
                self.tight = possible and not self.crowded
                return self.limit
            me["held"] = self.limit = size
            return size

    def could_have_more(self):
        """Whether the limit which this job met is less than it gets alone."""
        if self.crowded:
            return True
        return not self.tight and self.limit < self.whole()

    def whole(self):
        """The most which this job gets when it runs alone."""
        if self._entry["exact"]:
            return self.limit
        size = budget.current()["memory"]
        return min(self._entry["most"] or size, size)

    def advice(self, peak):
        """What lets this job run after it met its limit, in English."""
        t = strings("en")
        if self.tight:
            return t["memBusy"]
        size = budget.enough(peak * 3 // 2)
        if int(size[:-2]) * budget.GIB > memory.total_memory():
            return None  # Then it has to read or keep less.
        if self._entry["exact"]:
            return t["memRaiseRun"].format(size=size)
        if (self._entry["most"] or sys.maxsize) < budget.current()["memory"]:
            return t["memRaiseJob"].format(size=size)
        return t["memRaiseShared"].format(size=size)

    def _keep(self):
        if self._keeper is None:
            self._keeper = threading.Thread(target=self._watch, daemon=True)
            self._keeper.start()

    def _watch(self):
        """Say what the job uses, and stop it when another window asks."""
        process = psutil.Process()
        while not self._closing.wait(0.5):
            with suppress(OSError, ValueError):
                os.pwrite(self.fd, b"%-20d" % process.memory_info().rss, 0)
                me = next((e for e in _read(place()) if e["id"] == self.id), None)
                if me is None:
                    with book() as entries:
                        if not self._closing.is_set():
                            self._mine(entries)
                else:
                    self._obey(me)

    def say_writing(self, now):
        """Tell the line whether a table is being written, for the screens."""
        self._said = now
        with suppress(OSError, StoreError):
            with book() as entries:
                self._mine(entries)["writing"] = now

    def _obey(self, me):
        global asked_by_hand
        wanted = me["state"] == "running" and me.get("cancel")
        with _gate:
            if wanted and listening and not self._asked and not _writing_now():
                self._asked = asked_by_hand = True
                os.kill(os.getpid(), signal.SIGTERM)

    def heed(self):
        """Raise where this job is to stop, in whichever thread it is asked from."""
        wanted = False
        run = _ended.get()
        ended = dict(run.ended) if run else {}
        with suppress(OSError, ValueError):
            for entry in _read(place()):
                # Also a Stop which was pressed for an earlier job of the run.
                if entry["id"] == self.id and entry.get("cancel"):
                    wanted = True
                elif entry["id"] in ended and entry.get("halt"):
                    wanted = True
        # Outside the block above: InterruptedError is an OSError.
        if wanted and listening:
            global asked_by_hand
            asked_by_hand = True
            with _gate:
                # Not while another step writes: that one is finished.
                me = threading.get_ident()
                others = any(by != me for by, _ in list(_marks.values())) or any(
                    t._complete for t in list(_busy)
                )
                if not self._asked and not others:
                    self._asked = True
                    os.kill(os.getpid(), signal.SIGTERM)
            raise InterruptedError("Interrupted")

    def stopped(self):
        """Whether somebody pressed Stop, rather than ended the process."""
        return self._asked

    def close(self):
        """The job has ended. Within a run its entry stays until the run ends,
        while its file and its thread go."""
        run = _ended.get()
        if run is None or not self._ran:
            return self.release()
        if self.fd is None:
            return
        self.limit = 0
        self._unwatch()
        _busy.discard(self)
        try:
            with book() as entries:
                run.keep(entries, self._mine(entries))
            run.watch()
        except (OSError, StoreError):
            run.ended.pop(self.id, None)
            return self.release()
        fd, self.fd = self.fd, None
        try:
            with suppress(OSError):
                (place() / (self.id + ".turn")).unlink(missing_ok=True)
        finally:
            os.close(fd)

    def _unwatch(self):
        self._closing.set()
        if self._keeper and self._keeper is not threading.current_thread():
            self._keeper.join(2)

    def release(self):
        if self.fd is None:
            return
        self._unwatch()
        _busy.discard(self)
        fd, self.fd = self.fd, None
        try:
            # Where the folder cannot be written, whoever looks next takes the
            # entry out. That must not turn a finished run into a failed one.
            with suppress(OSError, StoreError):
                with book() as entries:
                    entries[:] = [e for e in entries if e["id"] != self.id]
                (place() / (self.id + ".turn")).unlink(missing_ok=True)
        finally:
            os.close(fd)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def take(root, job, name=None, **options):
    """The turn which was taken before the engine was loaded, or a new one."""
    global given
    turn, given = given, None
    if turn is not None:
        if (turn.root, turn.job) == (str(root), job):
            return turn
        turn.close()
    return Turn(root, job, name, **options)


def duration(text):
    """Seconds of "30m", "90s", "2h", "0" or a plain number of seconds."""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([smhd]?)", text.strip().lower())
    if not match:
        raise ValueError("Use a time such as 90s, 30m or 2h")
    return float(match[1]) * dict(s=1, m=60, h=3600, d=86400).get(match[2], 1)
