"""Per-run process memory budget. Native calls can overshoot between checks."""

import ctypes
import fcntl
import gc
import os
import re
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from pathlib import Path

import psutil

from .state import Changed, StoreError, content, digest, state_path, unlocking

_override = ContextVar("memory_override", default=None)
_name = ContextVar("step_name", default=None)
_active = ContextVar("memory_meter", default=None)
# Runs come first. Editor counts in this process give way to them.
_gate = threading.Condition()
_running = _counting = 0
# Runs of this server, which are other processes. Previews go on beside them.
_apart = 0
_yields = ContextVar("yields_to_runs", default=False)
_stops = ContextVar("stops", default=None)
# A run does not wait longer than this for a count to reach its next check.
_GIVE_WAY = 60
# macOS keeps memory which was given back in the resident size of a process
# until the kernel needs the pages. A meter which starts alone takes what has
# piled up since the first one as idle, and meters beside it use the same.
_idle_lock = threading.Lock()
_meters = _idle = _first_in_use = 0
_first = None


class _Heap(ctypes.Structure):
    _fields_ = [
        ("blocks", ctypes.c_uint),
        ("in_use", ctypes.c_size_t),
        ("most", ctypes.c_size_t),
        ("reserved", ctypes.c_size_t),
    ]


def _in_use():
    """Bytes held now by macOS malloc and Arrow, on whatever pages they are."""
    import pyarrow as pa

    heap = _Heap()
    ctypes.CDLL(None).malloc_zone_statistics(None, ctypes.byref(heap))
    return heap.in_use + pa.total_allocated_bytes()


_UNITS = {"mb": 10**6, "gb": 10**9, "mib": 2**20, "gib": 2**30}


def limit_files(base=Path("/sys/fs/cgroup"), membership=Path("/proc/self/cgroup")):
    """The files which may hold a memory limit of this process."""
    # Container namespaces may expose only the root. On a host also inspect
    # the process's leaf and all ancestors, since a parent can be tighter.
    files = {
        base / "memory.max",
        base / "memory/memory.limit_in_bytes",
        base / "memory.limit_in_bytes",
    }
    try:
        lines = membership.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        fields = line.split(":", 2)
        if len(fields) != 3 or ".." in Path(fields[2]).parts:
            continue
        if fields[1] == "":
            root, name = base, "memory.max"
        elif "memory" in fields[1].split(","):
            root, name = base / "memory", "memory.limit_in_bytes"
        else:
            continue
        path = root
        for part in Path(fields[2].lstrip("/")).parts:
            path /= part
            files.add(path / name)
    return files


def total_memory(base=Path("/sys/fs/cgroup"), membership=Path("/proc/self/cgroup")):
    total = psutil.virtual_memory().total
    for path in limit_files(base, membership):
        try:
            value = int(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if value > 0:
            total = min(total, value)
    return total


def parse(value, total):
    if isinstance(value, str) and value.strip().lower() == "auto":
        from .budget import current

        return min(total, current()["memory"])
    match = isinstance(value, str) and re.fullmatch(
        r"([0-9]+(?:\.[0-9]+)?)\s*(Mi?B|Gi?B)", value.strip(), re.I
    )
    if not match or len(value) > 64:
        raise ValueError("Use auto or a positive memory limit in MB, GB, MiB or GiB")
    size = int(Decimal(match[1]) * _UNITS[match[2].lower()])
    if size < 1 or size > total:
        raise ValueError(f"Memory limit must be positive and at most {total} bytes")
    return size


@contextmanager
def override(value):
    token = _override.set(value)
    try:
        yield
    finally:
        _override.reset(token)


def current_override():
    return _override.get()


def settings(root, *, save=False, value=None, expected=None):
    path = state_path(root, "memory.txt")
    total = total_memory()
    if save:
        from .pipeline import atomic

        parse(value, total)
        path.parent.mkdir(parents=True, exist_ok=True)
        value = "auto" if value.strip().lower() == "auto" else value.strip()
        held = state_path(root, "memory.lock")
        with held.open("a", encoding="utf-8") as lock, unlocking(lock):
            fcntl.flock(lock, fcntl.LOCK_EX)
            if expected is not None and expected != digest(content(path)):
                raise Changed("stateChanged")
            atomic(path, value + "\n", private=True)
    data = content(path)
    saved = data.decode().strip() if data is not None else "auto"
    source, selected = ("auto" if saved.lower() == "auto" else "saved"), saved
    if _override.get() is not None:
        source, selected = "cli", _override.get()
    elif "ICEBREWER_MEMORY" in os.environ:
        source, selected = "env", os.environ["ICEBREWER_MEMORY"]
    return dict(
        revision=digest(data),
        total_bytes=total,
        saved=saved,
        source=source,
        # Whether the limit is what the user of this computer chose for all jobs.
        automatic=str(selected).strip().lower() == "auto",
        limit_bytes=parse(selected, total),
    )


def usable(root):
    """Say which file to change when it is the saved limit which cannot be used."""
    try:
        settings(root)
    except StoreError:
        raise
    except ValueError as exc:
        # A limit given for this command is wrong in its own words.
        if _override.get() is not None or "ICEBREWER_MEMORY" in os.environ:
            raise
        raise ValueError(
            "The memory limit saved in .icebrewer/memory.txt cannot be "
            "used. Delete the file, change the limit in the editor or "
            "pass --memory auto"
        ) from exc


class LimitExceeded(ValueError):
    pass


class RunStarted(BaseException):
    """A run needs the memory a count was using. No step error handler takes it."""


class Stopped(BaseException):
    """Nobody waits for this count any more. No step error handler takes it."""


def busy():
    return _running > 0 or _apart > 0


@contextmanager
def apart():
    """While a run in another process has its memory. Nothing waits here."""
    global _apart
    with _gate:
        _apart += 1
    try:
        yield
    finally:
        with _gate:
            _apart -= 1


@contextmanager
def until(stop):
    """Call ``stop`` at every memory check. It raises ``Stopped`` to end the work."""
    token = _stops.set(stop)
    try:
        yield
    except Stopped as exc:
        traceback.clear_frames(exc.__traceback__)
        raise
    finally:
        _stops.reset(token)


@contextmanager
def running():
    """Start once the counts already going have let their memory go."""
    global _running
    with _gate:
        _running += 1
    try:
        with _gate:
            _gate.wait_for(lambda: not _counting, timeout=_GIVE_WAY)
        yield
    finally:
        with _gate:
            _running -= 1


def release(exc=None):
    """Give back what the work which ended here, or failed, no longer needs."""
    import pyarrow as pa

    while exc:
        # The traceback still holds the tables which had been read.
        traceback.clear_frames(exc.__traceback__)
        exc = exc.__cause__ or exc.__context__
    gc.collect()
    pa.default_memory_pool().release_unused()
    if sys.platform == "linux":
        # Of the C libraries only musl lacks this.
        if trim := getattr(ctypes.CDLL(None), "malloc_trim", None):
            trim(0)


@contextmanager
def yielding(to_apart=False):
    """Stop with ``RunStarted`` at the next memory check once a run begins,
    ``to_apart`` also for one in another process."""
    global _counting
    with _gate:
        if _running or to_apart and _apart:
            raise RunStarted
        _counting += 1
    token = _yields.set("all" if to_apart else "here")
    try:
        yield
    except RunStarted as exc:
        release(exc)
        raise
    finally:
        _yields.reset(token)
        with _gate:
            _counting -= 1
            _gate.notify_all()


@contextmanager
def _sharing_idle():
    global _meters, _idle, _first, _first_in_use
    with _idle_lock:
        if not _meters:
            current = psutil.Process().memory_info().rss
            if _first is None:
                _first = current
                if sys.platform == "darwin":
                    _first_in_use = _in_use()
            # Linux gives freed large blocks back, and what stays there is not
            # the kernel's to take: counting less could end a container.
            _idle = max(0, current - _first) if sys.platform == "darwin" else 0
        _meters += 1
    try:
        yield
    finally:
        with _idle_lock:
            _meters -= 1


class Meter:
    def __init__(self, limit, job=False, turn=None):
        self.limit = limit
        self.job = job
        # A job may take more of the memory which the jobs share while it lasts.
        # Until that is refused, its steps are planned for the whole of its share.
        self.turn = turn
        self.reach = turn.share if turn else limit
        self.asked = 0
        self.process = psutil.Process()
        # Processes which run the code of a step. Their memory is the run's.
        self.children = set()
        self.peak = self.resident()
        self.latest = self.peak_step = None
        self.width = 1
        self.previous_peak = (0, None)
        self.short = False
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.commit_lock = threading.Lock()
        self.staged = {}
        self.published = []
        # What the job calls the steps whose keys nobody wrote.
        self.names = {}

    @property
    def step(self):
        return _name.get() or self.latest

    def of_children(self):
        total = 0
        for pid in list(self.children):
            try:
                child = psutil.Process(pid)
                for process in (child, *child.children(recursive=True)):
                    total += process.memory_info().rss
            except (psutil.Error, OSError):
                pass  # It has ended meanwhile.
        return total

    def resident(self):
        """The resident size which the limit is about: without what is idle, with
        the processes which run code of the job."""
        return self._own() + self.of_children()

    def _own(self):
        global _idle
        current = self.process.memory_info().rss
        with _idle_lock:
            if not _idle:
                return current
            # Pages the kernel has taken back are not idle any more.
            _idle = min(_idle, max(0, current - _first))
            idle = _idle
        # New data on idle pages does not make the process larger, so what is
        # in use counts too.
        return max(current - idle, _first + _in_use() - _first_in_use)

    def sample(self):
        with self.lock:
            current = self.resident()
            if current > self.peak:
                self.peak, self.peak_step = current, self.step
            return current

    def watch(self):
        while not self.stop.wait(0.025):
            current = self.sample()
            # A native call may be far over before the next check.
            if self.turn and current > self.limit:
                if time.monotonic() > self.asked + 0.25:
                    self.asked = time.monotonic()
                    self.borrow(current)

    def borrow(self, wanted):
        if self.turn:
            self.limit = max(self.limit, self.turn.borrow(wanted))
            self.reach = max(self.reach, self.limit)
        return self.limit

    def serial_retry(self):
        # Workers have drained. Preserve the high water mark for reporting,
        # while testing the serial retry against the same limit and live RSS.
        self.width = 1
        more = self.limit * 3 // 2
        if self.turn:
            # The steps were planned for its whole share, so ask for that first.
            wanted = min(max(self.reach, more), self.turn.whole())
            if self.borrow(wanted) < wanted:
                self.borrow(more)
        self.reach = self.limit
        self.short = False
        with self.lock:
            self.previous_peak = (self.peak, self.peak_step)
            self.peak = self.resident()

    def report(self):
        peak, step = max(
            self.previous_peak, (self.peak, self.peak_step), key=lambda v: v[0]
        )
        result = dict(peak_bytes=peak, limit_bytes=self.limit, peak_step=step)
        if self.short:
            # The next run starts with more, or says that it needs it.
            result["short"] = True
        return result

    def exceeded(self):
        step = self.names.get(self.step, self.step) or 'startup'
        self.short = True
        if self.job:
            message = f"Memory limit {self.limit} bytes reached at {step}"
        else:
            message = (
                f"Memory limit {self.limit} bytes reached outside a job at "
                f"{step}"
            )
        if self.published:
            message += ". Already published " + ", ".join(self.published)
        if self.turn and (advice := self.turn.advice(max(self.peak, self.limit))):
            message += ". " + advice
        raise LimitExceeded(message)


# What a preview may add to the process it runs in while jobs hold the rest.
_ASIDE = 1 << 29


def aside(root):
    """The limit of what is no run, such as a preview: it takes no turn, so it
    gets what the running jobs leave, and always a little."""
    from . import turns

    chosen = settings(root)
    if chosen.get("source") in ("cli", "env") and not chosen["automatic"]:
        return chosen["limit_bytes"]
    try:
        with turns.book() as entries:
            held = sum(e["held"] for e in entries)
    except (OSError, StoreError):
        held = 0
    if not held:
        return chosen["limit_bytes"]
    least = psutil.Process().memory_info().rss + _ASIDE
    return min(chosen["limit_bytes"], max(chosen["limit_bytes"] - held, least))


@contextmanager
def monitor(root, job=False):
    """``job`` where a job runs or is tried, so that a stop can say what of it
    was published."""
    if (meter := _active.get()) is not None:
        yield meter
        return
    from . import turns

    turn = turns.active.get()
    limit = turn.limit if turn else aside(root)
    with _sharing_idle():
        meter = Meter(limit, job, turn)
        token = _active.set(meter)
        label = _name.set(None)
        watcher = threading.Thread(target=meter.watch, daemon=True)
        watcher.start()
        try:
            yield meter
        finally:
            meter.stop.set()
            watcher.join()
            _active.reset(token)
            _name.reset(label)
            # Only transaction-private files whose commit has never started.
            for outputs in meter.staged.values():
                for io, location in outputs:
                    try:
                        io.delete(location)
                    except OSError:
                        pass


def call_steps(names):
    if meter := _active.get():
        meter.names = names


@contextmanager
def child(pid):
    """Count a process started for a step with the memory of the run."""
    if (meter := _active.get()) is None:
        yield
        return
    meter.children.add(pid)
    try:
        yield
    finally:
        meter.children.discard(pid)


def step(name):
    if meter := _active.get():
        if meter.peak_step is None:
            meter.peak_step = name
        _name.set(name)
        meter.latest = name
        check()


def check(extra_bytes=0):
    if (to := _yields.get()) and (_running or to == "all" and _apart):
        raise RunStarted
    if stop := _stops.get():
        stop()
    if meter := _active.get():
        current = meter.sample()
        wanted = max(meter.peak + 1, current + extra_bytes)
        if wanted > meter.limit and wanted > meter.borrow(wanted):
            meter.exceeded()
        return meter.reach - current


def allowance():
    """The bytes one session of a calculation may hold before it spills, or None
    where no limit holds."""
    available = check()
    if available is None:
        return None
    return max(1, available * 3 // (4 * _active.get().width))


def scan(reader):
    """Retain each batch while sampling RSS, even for shared Arrow buffers."""
    import pyarrow as pa

    if _active.get() is None:
        return reader.to_arrow()
    batches = []
    with reader.to_arrow_batch_reader() as stream:
        for batch in stream:
            batches.append(batch)
            check()
        return pa.Table.from_batches(batches, schema=stream.schema)


def without_column_ids(table):
    """The same data without the column IDs of where it was read.

    Iceberg tables and many Parquet and ORC files number their columns, and
    PyIceberg places a column by that number before its name. A number from a
    source would put values under another column of the target table.
    """
    import pyarrow as pa

    ids = {b"PARQUET:field_id", b"iceberg.id", b"iceberg.required"}

    def plain(field):
        kind = field.type
        if pa.types.is_struct(kind):
            kind = pa.struct([plain(child) for child in kind])
        elif pa.types.is_large_list(kind):
            kind = pa.large_list(plain(kind.value_field))
        elif pa.types.is_fixed_size_list(kind):
            kind = pa.list_(plain(kind.value_field), kind.list_size)
        elif pa.types.is_list(kind):
            kind = pa.list_(plain(kind.value_field))
        elif pa.types.is_map(kind):
            kind = pa.map_(
                plain(kind.key_field),
                plain(kind.item_field),
                keys_sorted=kind.keys_sorted,
            )
        kept = {k: v for k, v in (field.metadata or {}).items() if k not in ids}
        return pa.field(field.name, kind, field.nullable, kept or None)

    schema = pa.schema(
        [plain(field) for field in table.schema], metadata=table.schema.metadata
    )
    if schema.to_string(show_field_metadata=True) == table.schema.to_string(
        show_field_metadata=True
    ):
        return table
    return table.cast(schema)


def track_outputs(table, target):
    """Track the unique files made by this transaction, including writer threads."""
    from copy import copy

    if meter := _active.get():
        outputs = meter.staged[target] = []
        io = table.io

        def new_output(location):
            output = io.new_output(location)
            outputs.append((io, location))
            return output

        table.io = copy(io)
        table.io.new_output = new_output


def publish(target, commit):
    meter = _active.get()
    if meter is None:
        commit()
        return
    with meter.commit_lock:
        step(target)
        # A commit can succeed even if the caller never gets its response.
        meter.staged.pop(target, None)
        commit()
        meter.published.append(target)


def publish_many(targets, commit):
    """``publish`` for tables which one commit saves."""
    meter = _active.get()
    if meter is None:
        commit()
        return
    with meter.commit_lock:
        for target in targets:
            step(target)
            meter.staged.pop(target, None)
        commit()
        meter.published.extend(targets)


def parallel(root, *, save=False, value=None, expected=None):
    """Use one worker per GiB of budget, bounded by CPU count and four."""
    from .pipeline import atomic

    def parse_count(raw):
        if raw == "auto":
            return raw
        if not re.fullmatch("[1-9][0-9]{0,3}", str(raw)):
            raise ValueError("Use auto or a positive integer for parallel steps")
        return int(raw)

    path = state_path(root, "parallel.txt")
    if save:
        count = parse_count(value)
        path.parent.mkdir(parents=True, exist_ok=True)
        held = state_path(root, "parallel.lock")
        with held.open("a", encoding="utf-8") as lock, unlocking(lock):
            fcntl.flock(lock, fcntl.LOCK_EX)
            if expected is not None and expected != digest(content(path)):
                raise Changed("stateChanged")
            atomic(path, str(count) + "\n", private=True)
    data = content(path)
    saved = parse_count(data.decode().strip() if data else "auto")
    selected = parse_count(value) if value is not None else saved
    budget = settings(root)["limit_bytes"]
    default = max(1, min(os.cpu_count() or 1, budget // (1 << 30), 4))
    return dict(
        revision=digest(data),
        saved=saved,
        limit=default if selected == "auto" else selected,
        default=default,
    )


def admission(limit):
    """Keep headroom for materialization and the subsequent staged scan."""
    if meter := _active.get():
        available = meter.reach - meter.sample()
        return max(1, min(limit, available // (1 << 30)))
    return limit


def speculative():
    """Whether a step which met the limit is tried again, alone and within it."""
    meter = _active.get()
    return meter is not None and (meter.width > 1 or meter.reach > meter.limit)


def unstage(target):
    if meter := _active.get():
        for io, location in meter.staged.pop(target, ()):
            try:
                io.delete(location)
            except OSError:
                pass
