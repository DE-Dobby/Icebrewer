"""Runs of the editor and the jobs page, each in a process of its own.

A run beside others needs its own memory limit, its own signals and an end which
gives the memory back, none of which threads have. The server takes the turn, so
that a job is in the line as soon as Run is pressed, and hands it to the process.
"""

from . import early  # noqa: F401  Signals work before the rest is loaded.

import importlib  # isort: skip
from contextlib import ExitStack
import os
import pickle
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import access, entry, memory, turns

_START = (
    "import sys; sys.path.insert(0, sys.argv.pop(1)); "
    "from icebrewer.worker import main; main()"
)


class Lost(RuntimeError):
    """No process says how the run went. It may have loaded tables."""

    def __init__(self):
        super().__init__(
            "The result of the run was lost. Look at the run history before running it again"
        )


class Runs:
    """The processes of one server."""

    def __init__(self):
        self._lock = threading.Lock()
        self._going = set()
        self._closed = False

    def run(
        self,
        root,
        target,
        *,
        turn=None,
        results=None,
        on_unkept=None,
        only=False,
        night=False,
        alone=None,
        **options,
    ):
        """``jobs.run`` in another process, with the same result or exception.
        ``only`` registers the job, as ``jobs.register`` does. ``night`` is
        ``chains.run_all``, whose jobs take their turns one by one."""
        if not night:
            turn = turn or claim(root, target, checks=only, **options)
        if alone is not None:
            # ``only`` of ``jobs.run``: without the jobs which follow.
            options["only"] = alone
        task = dict(
            root=Path(root).resolve(),
            target=target,
            options=options,
            only=only,
            night=night,
            override=memory.current_override(),
            language=_language(),
            pressed_by=getattr(access.person(), "id", None),
            turn=turn and turn.id,
            fd=turn and turn.fd,
        )
        inlet, outlet = os.pipe()
        with os.fdopen(inlet, "rb") as answers:
            try:
                with self._lock:
                    if self._closed:
                        raise InterruptedError("Interrupted")
                    process = subprocess.Popen(
                        # -P: the project's folder must not lend its modules.
                        [sys.executable, "-P", "-c", _START, _package(), str(outlet)],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.DEVNULL,
                        pass_fds=(turn.fd, outlet) if turn else (outlet,),
                        # Ctrl+C reaches the server, which stops its runs in order.
                        start_new_session=True,
                    )
                    self._going.add(process)
            except BaseException:
                if turn:
                    turn.close()
                raise
            finally:
                os.close(outlet)
            if turn:
                turn.hand_on()
            try:
                try:
                    with process.stdin as stdin:
                        pickle.dump(task, stdin)
                except BrokenPipeError:
                    pass
                with ExitStack() as stack:
                    return _answer(answers, results, on_unkept, stack)
            finally:
                process.wait()
                with self._lock:
                    self._going.discard(process)

    def close(self, patience=5, by_hand=False):
        """Stop what still runs. Each finishes the note of its last commit.

        With ``by_hand`` a person ended this with Ctrl+C, which the runs, apart
        from the terminal, would not hear of otherwise."""
        with self._lock:
            self._closed = True
            going = list(self._going)
        for process in going:
            if by_hand:
                process.send_signal(signal.SIGINT)
            else:
                process.terminate()
        until = time.monotonic() + patience
        for process in going:
            try:
                process.wait(max(0, until - time.monotonic()))
            except subprocess.TimeoutExpired:
                pass


def claim(root, target, candidate=None, checks=False, **options):
    """A place in the line for a job of the page, which runs with these options."""
    follows = ()
    if candidate:
        from . import jobs

        follows = jobs.awaited(root, candidate)[0]
        text = candidate["version"]
        name = turns.title(text, target)
    else:
        _, name, text = turns.named(root, target) or (target, target, "")
    how = ("date", "now", "transform_only", "resume", "from_start", "same_source")
    how += ("new_tables", "was", "shown")
    asks = turns.asks(text, **{k: options[k] for k in how if k in options})
    return turns.Turn(
        Path(root).resolve(),
        target,
        name,
        source="app",
        checks=checks,
        asks=asks,
        follows=follows,
    )


def _language():
    from .notify import selected

    return selected()


def _package():
    return str(Path(__file__).resolve().parent.parent)


def _answer(answers, results, on_unkept, stack):
    """``stack`` holds what counts in the server give way to while a job runs."""
    while True:
        try:
            kind, value, steps = pickle.load(answers)
        except (EOFError, pickle.UnpicklingError):
            raise Lost from None
        if kind == "unkept":
            if on_unkept:
                on_unkept()
            continue
        if kind == "holds":
            stack.close()
            if value:
                stack.enter_context(memory.apart())
            continue
        if results is not None:
            results.clear()
            results.update(steps)
        if kind == "done":
            return value
        if kind == "stopped":
            exc = InterruptedError("Interrupted")
            vars(exc).update(value)
            raise exc
        module, name, args, fields = value
        cls = getattr(importlib.import_module(module), name)
        exc = cls.__new__(cls, *args)
        exc.args = args
        vars(exc).update(fields)
        if hasattr(exc, "steps") and results is not None:
            exc.steps = results
        raise exc


def _sendable(value):
    """The same with a text in place of what cannot leave the process."""
    try:
        pickle.dumps(value)
        return value
    except Exception:
        if isinstance(value, dict):
            return {k: _sendable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_sendable(v) for v in value]
        return str(value)


def main():
    out = os.fdopen(int(sys.argv[1]), "wb")
    task = pickle.load(sys.stdin.buffer)
    said = False  # Whether the server has heard how the run went.

    def send(kind, value=None, steps=None):
        nonlocal said
        said = said or kind in ("done", "failed", "stopped")
        try:
            pickle.dump(_sendable((kind, value, steps)), out)
            out.flush()
        except BrokenPipeError:
            pass  # The server is gone. The run goes on and keeps its history.

    def failed(exc, steps=None):
        cls = type(exc)
        send("failed", (cls.__module__, cls.__qualname__, exc.args, vars(exc)), steps)

    # From here on a Stop is taken, and kept until the run can obey it.
    turns.stoppable = True
    held = False

    def tell(item):
        nonlocal held
        if held != (item is None):
            held = not held
            send("holds", held)

    with memory.override(task["override"]):
        if not task["night"]:
            try:
                turn = turns.Turn.adopt(task["turn"], task["fd"])
                entry.wait(turn, None, tell)
            except Exception as exc:
                return failed(exc, {})
            turns.given = turn
        # The first import of the engine, now that there is memory for it.
        from . import cli, jobs, notify

        jobs.pressed_by = task["pressed_by"]
        results = {}

        def work():
            try:
                with notify.localized(task["language"]):
                    options = dict(task["options"], on_wait=tell, source="app")
                    if task["night"]:
                        from . import chains

                        value = chains.run_all(
                            task["root"], on_wait=tell, source="app", **task["options"]
                        )
                    elif task["only"]:
                        value = jobs.register(task["root"], task["target"], **options)
                    else:
                        value = jobs.run(
                            task["root"],
                            task["target"],
                            results=results,
                            on_unkept=lambda: send("unkept"),
                            **options,
                        )
            except Exception as exc:
                failed(exc, results)
            except BaseException as exc:
                send("stopped", vars(exc), results)
                raise
            else:
                send("done", value, results)

        def stopped():
            # A Stop can come where ``work`` does not catch it: before it has
            # begun, or while it reports another end.
            if not said:
                send("stopped", {}, results)

        cli.interruptible(work, stopped)
