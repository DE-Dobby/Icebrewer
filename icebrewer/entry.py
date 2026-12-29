"""The start of the ``icebrewer`` command.

A run which has to wait does it here, before the engine is loaded: a waiting
process then holds about 30 MB instead of 150 MB. Whatever is out of the
ordinary is left to ``cli``, which does everything this module does, too.
"""

from . import early  # noqa: F401  Signals work before the rest is loaded.

import argparse  # isort: skip
import fcntl
import json
import os
import re
import signal
import sys
import time
from contextlib import suppress
from datetime import date, datetime, timezone
from pathlib import Path

from . import budget, memory, turns
from .i18n import language, strings
from .state import state_path, unlocking

AGAIN = 600  # Seconds after which a log says once more that the job waits.

# When the command was given. A run which waits past midnight keeps its date.
began = None
_noticed = False


class Teller:
    """Says on standard error where a job is in the line, when that changes."""

    def __init__(self, lang, root, job=None):
        self.t, self.root, self.job = strings(lang), root, job
        self.said = self.at = self.item = None
        self.begun = False  # Whether a job of this command has started.

    def left(self):
        """Say that the command ends while a job waits."""
        if self.said is None:
            return
        if not self.begun:
            self.write(self.t["lineCancelled"])
        elif self.item["job"] != self.job:
            # The jobs before it have loaded their tables.
            self.write(self.t["skippedCancelled"].format(job=self.item["name"]))

    def __call__(self, item):
        self.item = item
        if item is None:
            self.begun = True
            if self.said:
                self.said = None
                self.write(self.t["lineStarted"])
            return
        text = turns.said(item, self.t, self.root)
        if self.job not in (None, item["job"]):
            text = f"{item['name']} · {text}"
        first = self.said is None
        if text != self.said or time.monotonic() > self.at + AGAIN:
            self.said, self.at = text, time.monotonic()
            self.write(text)
        if first and sys.stderr is not None and sys.stderr.isatty():
            self.write(self.t["lineKeys"])

    def write(self, text):
        try:
            print(text, file=sys.stderr, flush=True)
        except RuntimeError:
            # A signal came while a line was being written, and this is what
            # its handler says. The buffer cannot be entered again.
            line = f"{text}\n".encode(sys.stderr.encoding or "utf-8", "replace")
            os.write(sys.stderr.fileno(), line)


def notice(lang):
    """One line for whoever has not chosen how much memory jobs may use."""
    global _noticed
    now = budget.current()
    if _noticed or now["chosen"] or budget.contained():
        return
    _noticed = True
    words = strings(lang)["memUnchosen"]
    print(
        words.format(memory=budget.size(now["memory"]), jobs=now["jobs"]),
        file=sys.stderr,
        flush=True,
    )


def words(exc, name, lang):
    """Why a job did not start."""
    key = {
        turns.TimedOut: "lineTimedOut",
        turns.AlreadyWaiting: "lineSkipped",
    }.get(type(exc), "lineCancelled")
    return strings(lang)[key].format(job=name)


def not_started(exc, name, lang, machine):
    """Report a run which did not begin. Returns the status of the command."""
    if machine:
        report = {"started": False}
        if exc.status:
            report["error"] = words(exc, name, "en")
        else:
            report["skipped"] = True
        print(json.dumps(report))
    else:
        print(words(exc, name, lang), file=sys.stderr)
    return exc.status


class _Odd(Exception):
    """Something the light start leaves to the command itself."""


def _arguments(argv):
    class Parser(argparse.ArgumentParser):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs, add_help=False, allow_abbrev=True)
            self.add_argument("--lang", default=argparse.SUPPRESS)

        def error(self, message):
            raise _Odd

    parser = Parser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    run = parser.add_subparsers(dest="command", required=True).add_parser("run")
    run.add_argument("--root", type=Path, default=argparse.SUPPRESS)
    for name in ("json", "transform-only", "resume", "only", "skip-if-waiting"):
        run.add_argument("--" + name, action="store_true")
    for name in ("memory", "date", "parallel", "run-id", "wait"):
        run.add_argument("--" + name)
    run.add_argument("target")
    return parser.parse_args(argv)


def lock_probe(root, job):
    """Whether no process runs this job now. ``jobs.lock`` takes the lock."""
    path = state_path(root, "locks", job + ".lock")

    def free():
        with suppress(OSError), path.open("ab") as handle, unlocking(handle):
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
        return True

    return free


def wait(turn, deadline, tell):
    """Until the job may run: first for its lock, last for memory."""
    free = lock_probe(Path(turn.root), turn.job)
    if not free():
        turn.wait_until(free, deadline, tell)
    turn.start(deadline, tell)


def _light(argv):
    """Wait for the turn of a run. Returns a status where the command ends here."""
    args = _arguments(argv)
    lang = language(getattr(args, "lang", None))
    root = args.root.resolve()
    target = args.target
    if target.lower().endswith((".yaml", ".yml")):
        target = Path(target)
    found = turns.named(root, target)
    if found is None:
        raise _Odd
    job, name, text = found
    # Nobody should wait to hear that an option is wrong.
    if args.date is not None:
        date.fromisoformat(args.date)
    if not re.fullmatch("auto|[1-9][0-9]{0,3}", args.parallel or "auto"):
        raise _Odd
    longest = None if args.wait is None else turns.duration(args.wait)
    deadline = None if longest is None else time.monotonic() + longest
    tell = Teller(lang, root, job)
    for stream in (sys.stdout, sys.stderr):
        if reconfigure := getattr(stream, "reconfigure", None):
            reconfigure(errors="replace")

    def leave(signum, frame):
        tell.left()
        os._exit(128 + signum)  # Its lock goes with it, and so its place.

    prior = {s: signal.signal(s, leave) for s in (signal.SIGTERM, signal.SIGINT)}
    turns.stoppable = True  # A Stop while the engine loads is kept in the line.
    try:
        with memory.override(args.memory):
            memory.usable(root)
            if args.memory is None and "ICEBREWER_MEMORY" not in os.environ:
                notice(lang)
            try:
                asks = turns.asks(
                    text,
                    args.date,
                    began and began[0],
                    file=isinstance(target, Path),
                    only=args.only,
                    transform_only=args.transform_only,
                    resume=args.resume,
                    repeats=turns.repeated(root, job, args.run_id),
                    from_start=getattr(args, "from_start", False),
                )
                turn = turns.Turn(root, job, name, skip=args.skip_if_waiting, asks=asks)
                try:
                    wait(turn, deadline, tell)
                except BaseException:
                    turn.close()
                    raise
            except turns.NotStarted as exc:
                return not_started(exc, exc.name, lang, args.json)
        turns.given = turn
    finally:
        for sig, handler in prior.items():
            signal.signal(sig, handler)


def main():
    global began
    began = datetime.now(timezone.utc), time.monotonic()
    if "run" in sys.argv[1:4]:
        # A wrong option, a missing job or an unusable setting is reported by
        # the command, which looks at all of it again.
        try:
            status = _light(sys.argv[1:])
        except (_Odd, ValueError, OSError):
            status = None
        if status is not None:
            return status
    from .cli import main as command

    return command()
