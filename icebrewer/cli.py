import _thread
import argparse
import codecs
import errno
import io
import json
import os
import shlex
import signal
import sys
import threading
import time

# The first process of a container ignores a signal it has no handler for, and
# the modules below take a while to load. Nothing has started until then.
# A program which imports this and has set its own handler keeps it.
if (
    os.getpid() == 1
    and threading.current_thread() is threading.main_thread()
    and signal.getsignal(signal.SIGTERM) is signal.SIG_DFL
):
    signal.signal(signal.SIGTERM, lambda *_: os._exit(128 + signal.SIGTERM))
# Ctrl+C while they load ends the command without a traceback, as SIGTERM does.
if (
    os.path.basename(sys.argv[0]) == "icebrewer"
    and threading.current_thread() is threading.main_thread()
    and signal.getsignal(signal.SIGINT) is signal.default_int_handler
):
    signal.signal(signal.SIGINT, signal.SIG_DFL)

from contextlib import contextmanager, nullcontext, redirect_stdout  # noqa: E402
from importlib.metadata import version  # noqa: E402
from pathlib import Path  # noqa: E402

from .i18n import (  # noqa: E402
    RESUME_REASONS,
    display,
    language,
    strings,
    step_names,
    translate_error,
)
from .state import StoreError, existing, state_path  # noqa: E402


def unusable_profile_file():
    """Why PyIceberg cannot read its file, as the key of a sentence and its
    values. Nothing of the file is in them: a parser quotes the line it stops
    at, which can hold a password."""
    import strictyaml

    # The folders PyIceberg looks in, in its order.
    for folder in (
        os.environ.get("PYICEBERG_HOME"),
        os.path.expanduser("~"),
        os.getcwd(),
    ):
        path = os.path.join(folder or "", ".pyiceberg.yaml")
        if not folder or not os.path.isfile(path):
            continue
        try:
            settings = strictyaml.load(Path(path).read_text(encoding="utf-8")).data
        except OSError:
            return "profileUnreadable", {"file": path}
        except UnicodeError:
            return "profileNotUtf8", {"file": path}
        except Exception as exc:
            mark = getattr(exc, "problem_mark", None)
            if mark is None:
                return "profileNoMapping", {"file": path}
            return "profileBadLine", {"file": path, "line": mark.line + 1}
        if not isinstance(settings, dict):
            return "profileNoMapping", {"file": path}
        if settings:
            return None


# PyIceberg reads its file while these load.
try:
    from . import (  # noqa: E402
        connections,
        database,
        jobs,
        memory,
        notify,
        preview,
        start,
        storage,
    )
except Exception:
    problem = unusable_profile_file()
    if problem is None:
        raise
    key, values = problem
    if "--json" in sys.argv:
        print(json.dumps({"error": strings("en")[key].format(**values)}))
    else:
        early = argparse.ArgumentParser(add_help=False)
        early.add_argument("--lang", choices=("en", "ko"))
        lang = language(early.parse_known_args()[0].lang)
        print(strings(lang)[key].format(**values), file=sys.stderr)
    raise SystemExit(1) from None


def target(value):
    return Path(value) if value.lower().endswith((".yaml", ".yml")) else value


def show_every_character():
    """A character the terminal cannot show is replaced, so that printing a
    name or a sentence never fails a run which went well."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(errors="replace")


class Output:
    """Standard output or error whose reader may leave, as in "| head -1"."""

    def __init__(self, stream):
        self.stream = stream

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def write(self, text):
        try:
            return self.stream.write(text)
        except BrokenPipeError:
            self.discard()
            return len(text)

    def flush(self):
        try:
            self.stream.flush()
        except BrokenPipeError:
            self.discard()

    def discard(self):
        """Send the rest nowhere. The command goes on and keeps its status."""
        nowhere = os.open(os.devnull, os.O_WRONLY)
        os.dup2(nowhere, self.stream.fileno())
        os.close(nowhere)


@contextmanager
def readers_may_leave():
    streams = sys.stdout, sys.stderr
    # One which was closed before the start, as by ">&-", is None and stays so.
    sys.stdout, sys.stderr = (s if s is None else Output(s) for s in streams)
    try:
        yield
    finally:
        try:
            # Here, not when Python ends, where nothing handles a closed pipe.
            for stream in (sys.stdout, sys.stderr):
                if stream is not None:
                    stream.flush()
        finally:
            sys.stdout, sys.stderr = streams


def print_json(value):
    """A report for another program. Where the output is not UTF-8, the
    characters are escaped, so that none is replaced and the report is exact."""
    from .server import clean

    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    ascii_only = codecs.lookup(encoding).name != "utf-8"
    print(json.dumps(clean(value), default=str, ensure_ascii=ascii_only))


def command(args):
    """The start of a command line for this project, to copy."""
    cmd = ["icebrewer"]
    if args.root.resolve() != Path.cwd():
        cmd.extend(["--root", str(args.root)])
    return cmd


def dispatch(args):
    root = args.root.resolve()
    cmd = args.command
    # These may start a project; the others read or change one which is there.
    if cmd not in ("init", "run", "apply", "ui") and not (
        cmd == "connections" and args.action == "add"
    ):
        existing(root)
    if cmd == "init":
        root = (root / args.directory).resolve()
        root.mkdir(parents=True, exist_ok=True)
        marker = state_path(root, "example")
        if marker.exists() or marker.is_symlink():
            raise FileExistsError("Example already initialized")
        names = start.create(
            root, language(getattr(args, "lang", None)), elt=args.elt
        )
        marker.parent.mkdir(exist_ok=True)
        marker.touch(exist_ok=False)
        return names
    if cmd == "lineage":
        from .lineage import run

        return run(root, target(args.target), args.column, present=not args.json)
    if cmd in ("search", "ask", "eval", "reembed"):
        from .connect import find_catalog

        find_catalog(root)
    if cmd == "reembed":
        from .vectors import reembed

        return reembed(root, args.table, args.model, args.yes)
    if cmd == "search":
        from .retrieval import search

        with memory.monitor(root):
            return search(
                storage.catalog(root),
                args.table,
                args.query,
                args.limit,
                args.snapshot,
            )
    if cmd == "ask":
        from .answers import ask

        with memory.monitor(root):
            return ask(
                storage.catalog(root),
                root,
                args.table,
                args.question,
                args.limit,
            )
    if cmd == "eval":
        from .evaluation import evaluate

        with memory.monitor(root):
            return evaluate(
                storage.catalog(root),
                args.table,
                args.questions,
                args.top,
                args.snapshot,
                args.against,
            )
    if cmd == "mcp":
        from .mcp import serve

        return serve(root, args.tables, args.lang)
    if cmd == "notify":
        return notify.test(args.name, "en")
    if cmd == "connections":
        return connections.command(root, args)
    if cmd == "test-connection":
        return database.test_connection(args.name)
    if cmd == "ui":
        from .server import serve

        path = args.file
        if (
            path is None
            and state_path(root, "example").is_file()
            and not jobs.listing(root)
            and (root / start.JOB).is_file()
            and (root / start.FOLDER / "orders.csv").is_file()
        ):
            path = root / start.JOB
        path = path.resolve() if path else None
        if args.publish_port is not None:
            return serve(
                path, args.port, root, args.lang, publish_port=args.publish_port
            )
        return serve(path, args.port, root, args.lang)
    if cmd == "apply":
        replaced = []
        result = jobs.apply(
            root,
            args.file,
            args.name,
            date=args.date,
            on_replace=lambda job, old: replaced.append((job, old)),
        )
        # On stderr, so that the answer on stdout is the same word every day.
        for job, old in replaced:
            said = strings(args.lang)
            words = said["jobReplaced"].format(job=job, path=old)
            print(f"{said['warning']}: {words}", file=sys.stderr)
        return result
    if cmd == "delete":
        jobs.delete(root, args.job)
        return args.job
    if cmd == "list":
        return jobs.listing(root)
    if cmd == "logs":
        rows = jobs.logs(root, args.job, args.run_id)
        if not rows:
            if args.run_id and jobs.logs(root, args.job, latest=True):
                raise ValueError(f"Unknown run {args.run_id} for {args.job}")
            # A job which was applied and never ran has an empty history.
            jobs.lookup(root, args.job)
            if args.run_id:
                raise ValueError(f"Unknown run {args.run_id} for {args.job}")
        return rows
    if cmd == "export":
        from .export import export_file

        return export_file(
            root,
            args.table,
            args.file,
            snapshot=args.snapshot,
            overwrite=args.overwrite,
            excel=args.excel,
        )
    if cmd == "history":
        table = storage.catalog(root).load_table(storage.name(args.table))
        return [
            {
                "snapshot": str(s.snapshot_id),
                "current": s == table.current_snapshot(),
                "timestamp_ms": s.timestamp_ms,
                # Text as before, or null where delete files hide the count.
                "rows": None if (n := storage.stored_rows(s)) is None else str(n),
                "run_id": s.summary.get("run-id"),
            }
            for s in storage.published(table)
        ]
    if cmd == "rollback":
        storage.rollback(storage.catalog(root), args.table, args.snapshot)
        return
    if cmd == "run":
        job = target(args.target)
        if isinstance(job, Path) and not job.is_absolute() and not job.exists():
            candidate = root / job
            if candidate.is_file():
                raise ValueError(
                    strings(args.lang)["targetUnderRoot"].format(
                        target=job, path=candidate
                    )
                )
        for warning in jobs.copy_warnings(root, args.lang, job):
            print(f"{strings(args.lang)['warning']}: {warning}", file=sys.stderr)
        return jobs.run(
            root,
            job,
            args.run_id,
            args.only,
            transform_only=args.transform_only,
            resume=args.resume,
            date=args.date,
            parallel=args.parallel,
            on_repeat=lambda table: print(
                strings(args.lang)["sameContent"].format(tables=table),
                file=sys.stderr,
                flush=True,
            ),
            on_unkept=lambda: print(
                strings(args.lang)["versionNotKept"], file=sys.stderr, flush=True
            ),
            on_wait=lambda name: print(
                strings(args.lang)["waitForRun"].format(job=name),
                file=sys.stderr,
                flush=True,
            ),
        )
    return preview.run(
        root,
        target(args.target),
        args.sample,
        key=[k.strip() for k in args.key.split(",")] if args.key else None,
        tolerance=args.tolerance,
        against=args.against,
        date=args.date,
    )


def build_parser(t, machine=False):
    class Parser(argparse.ArgumentParser):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs, add_help=False)
            self._optionals.title = t["helpOptions"]
            self._positionals.title = t["helpArgs"]
            self.add_argument("-h", "--help", action="help", help=t["helpHelp"])
            self.add_argument("--lang", choices=("en", "ko"), help=t["helpLang"])

        def format_help(self):
            return super().format_help().replace("usage:", t["usage"] + ":", 1)

        def error(self, message):
            if "connections" in sys.argv:
                message = t["helpConnections"]
            if message.startswith("argument --memory:"):
                message = strings("en")["memParse"] if machine else t["memParse"]
            if machine:
                print(json.dumps({"error": message}))
            else:
                self._print_message(t["badSyntax"] + " " + message + "\n", sys.stderr)
            self.exit(2)

    parser = Parser(description=t["helpMain"])
    parser.add_argument("--root", type=Path, default=Path.cwd(), help=t["helpRoot"])
    parser.add_argument(
        "--version",
        action="version",
        version=f"icebrewer {version('icebrewer')}",
        help=t["helpVersion"],
    )
    commands = parser.add_subparsers(
        dest="command", required=True, title=t["helpCommands"]
    )
    for op in (
        "init",
        "lineage",
        "notify",
        "run",
        "verify",
        "search",
        "ask",
        "eval",
        "reembed",
        "mcp",
        "connections",
        "test-connection",
        "ui",
        "apply",
        "list",
        "logs",
        "delete",
        "history",
        "export",
        "rollback",
    ):
        about = t["help" + op.title().replace("-", "")]
        cmd = commands.add_parser(op, description=about, help=about)
        cmd.add_argument(
            "--root", type=Path, default=argparse.SUPPRESS, help=t["helpRoot"]
        )
        if op == "mcp":  # It speaks JSON and nothing else.
            cmd.set_defaults(json=False)
        else:
            cmd.add_argument("--json", action="store_true", help=t["helpJson"])
        if op in ("ui", "run", "verify", "apply", "export", "reembed"):
            cmd.add_argument("--memory", help=t["helpMemory"])
        if op == "export":
            cmd.add_argument("table", help=t["table"])
            cmd.add_argument("file", type=Path, help=t["exportFormats"])
            cmd.add_argument("--snapshot", help=t["snapshot"])
            cmd.add_argument(
                "--overwrite", action="store_true", help=t["exportOverwrite"]
            )
            cmd.add_argument("--excel", action="store_true", help=t["exportExcel"])
        if op == "init":
            cmd.add_argument("--elt", action="store_true", help=t["helpElt"])
            cmd.add_argument(
                "directory", nargs="?", type=Path, default=Path("."), help=t["helpRoot"]
            )
        if op == "notify":
            cmd.add_argument("action", choices=["test"], help=t["helpNotify"])
            cmd.add_argument("name", help=t["hookName"])
        if op == "connections":
            cmd.add_argument(
                "action",
                choices=["list", "add", "test", "remove"],
                help=t["helpConnections"],
            )
            cmd.add_argument("name", nargs="?", help=t["connection"])
            cmd.add_argument("--stdin", action="store_true", help=t["connStdin"])
            cmd.add_argument("--yes", action="store_true", help=t["connYes"])
        if op == "test-connection":
            cmd.add_argument("name", help=t["connection"])
        if op == "apply":
            cmd.add_argument("file", type=Path, help=t["file"])
            cmd.add_argument("--name", help=t["helpName"])
        if op == "lineage":
            cmd.epilog = (
                t["helpExample"] + " icebrewer lineage orders.yaml sales.orders.amount"
            )
            cmd.add_argument("target", help=t["job"] + " / YAML")
            cmd.add_argument("column", nargs="?", help=t["lineColumn"])
        if op in ("run", "verify"):
            cmd.add_argument("target", help=t["job"] + " / YAML")
        if op in ("run", "verify", "apply"):
            cmd.add_argument("--date", metavar="YYYY-MM-DD", help=t["helpDate"])
        if op == "search":
            cmd.add_argument("table", help=t["table"])
            cmd.add_argument("query", help=t["searchQuery"])
            cmd.add_argument("--limit", type=int, default=5, help=t["searchLimit"])
            cmd.add_argument("--snapshot", help=t["snapshot"])
        if op == "ask":
            cmd.add_argument("table", help=t["table"])
            cmd.add_argument("question", help=t["searchQuery"])
            cmd.add_argument("--limit", type=int, default=5, help=t["searchLimit"])
        if op == "eval":
            cmd.add_argument("table", help=t["table"])
            cmd.add_argument("questions", type=Path, help=t["evalFile"])
            cmd.add_argument("--top", type=int, default=3, help=t["evalTop"])
            cmd.add_argument("--snapshot", help=t["snapshot"])
            cmd.add_argument("--against", help=t["evalAgainst"])
        if op == "reembed":
            cmd.epilog = (
                t["helpExample"] + " icebrewer reembed help.documents --model accurate"
            )
            cmd.add_argument("table", help=t["table"])
            cmd.add_argument(
                "--model", choices=["accurate", "fast"], help=t["helpModel"]
            )
            cmd.add_argument("--yes", action="store_true", help=t["helpReembedYes"])
        if op == "mcp":
            cmd.epilog = (
                t["helpExample"] + " icebrewer mcp help.documents --root /path/to/help"
            )
            cmd.add_argument("tables", nargs="+", help=t["mcpTables"])
        if op == "verify":
            cmd.add_argument("--against", type=target, help=t["helpAgainst"])
            cmd.add_argument("--key", help=t["mergeKeys"])
            cmd.add_argument(
                "--tolerance", type=float, default=0, help=t["helpTolerance"]
            )
            cmd.add_argument("--sample", type=int, help=t["helpSample"])
        if op == "run":
            cmd.add_argument(
                "--transform-only", action="store_true", help=t["helpTransformOnly"]
            )
            cmd.add_argument("--resume", action="store_true", help=t["helpResume"])
            cmd.add_argument("--parallel", help=t["helpParallel"])
            cmd.add_argument("--run-id", help=t["helpRunId"])
            cmd.add_argument("--only", action="store_true", help=t["helpOnly"])
        if op == "ui":
            cmd.add_argument("file", type=Path, nargs="?", help=t["file"])
            cmd.add_argument("--publish-port", type=int, help=t["helpPublish"])
            cmd.add_argument("--port", type=int, default=8765, help=t["helpPort"])
        if op in ("logs", "delete"):
            cmd.add_argument("job", help=t["job"])
        if op == "logs":
            cmd.add_argument("run_id", nargs="?", help=t["runId"])
        if op in ("history", "rollback"):
            cmd.add_argument("table", help=t["table"])
        if op == "rollback":
            cmd.add_argument("snapshot", type=int, help=t["snapshot"])
    return parser


def main():
    with readers_may_leave():
        return _interruptible()


def _interruptible():
    if threading.current_thread() is not threading.main_thread():
        return _main()
    stop = None
    closing = False
    quiet = threading.Lock()
    target = threading.get_ident()

    def insist(signum):
        # Python drops an exception raised inside a weakref callback or a
        # __del__, so send the signal again until the command starts to end.
        while True:
            time.sleep(0.1)
            with quiet:
                if closing:
                    return
                signal.pthread_kill(target, signum)

    def terminate(signum, frame):
        nonlocal stop
        if stop is None:
            stop = SystemExit(128 + signum)
            jobs.request_stop()
            # Not threading.Thread, whose locks the interrupted code may hold.
            _thread.start_new_thread(insist, (signum,))
            raise stop
        if closing:
            return
        error = sys.exception()
        while error is not None:
            if error is stop:  # Already unwinding. Leave the cleanup alone.
                return
            error = error.__context__
        raise stop

    prior = {
        sig: signal.signal(sig, terminate) for sig in (signal.SIGTERM, signal.SIGINT)
    }
    try:
        try:
            return _main()
        finally:
            closing = True
    finally:
        with quiet:
            closing = True
        if stop is not None:
            jobs.stop()
        for sig, handler in prior.items():
            signal.signal(sig, handler)
        if stop is not None:
            # Also when the command went on and ended some other way.
            raise stop


def _main():
    show_every_character()
    early = argparse.ArgumentParser(add_help=False)
    early.add_argument("--lang", choices=("en", "ko"))
    lang = language(early.parse_known_args()[0].lang)
    machine = "--json" in sys.argv
    t = strings(lang)

    parser = build_parser(t, machine)
    args = parser.parse_args()
    args.lang = lang

    try:
        # PyIceberg prints a Rich table to stdout before raising on schema mismatch.
        capture = (
            redirect_stdout(io.StringIO())
            if args.command in ("verify", "run", "apply")
            else nullcontext()
        )
        with (
            notify.localized(lang),
            connections.project(args.root.resolve()),
            capture,
            memory.override(getattr(args, "memory", None)),
        ):
            # A bad limit fails here, before a run that could offer to resume.
            given = getattr(args, "memory", None) is not None or (
                "ICEBREWER_MEMORY" in os.environ
            )
            # The saved limit too where the command is about to use it. The
            # editor starts anyway, since that is where it is changed.
            checked = ("run", "verify", "export", "search", "ask", "eval", "reembed")
            if args.command in checked or (
                given and args.command in ("ui", "apply")
            ):
                try:
                    memory.usable(args.root)
                except StoreError:
                    raise
                except ValueError:
                    if args.command == "run" and not given:
                        # Nobody may be watching, so the job still says it failed.
                        jobs.notify_not_started(
                            args.root.resolve(), target(args.target), args.date
                        )
                    raise
            kept = os.getenv("ICEBREWER_KEEP_BYTES")
            if args.command in ("run", "ui") and kept is not None:
                try:
                    int(kept)
                except ValueError:
                    # A warning, so that a job which runs today goes on running.
                    print(f"{t['warning']}: {t['keepBytes']}", file=sys.stderr)
            result = dispatch(args)
        if result is None:
            return
        if args.json:
            print_json(result)
        elif args.command == "connections":
            for item in result.get("items", []):
                print(
                    item["name"], item["kind"], t["origin" + item["origin"]], sep="\t"
                )
            if result.get("ok"):
                print(t["deleted" if args.action == "remove" else "connOK"])
        elif args.command == "init" and args.directory != Path("."):
            print(t["initDoneIn"].format(directory=args.directory))
        elif args.command == "export":
            print(t["exported"].format(rows=f"{result['rows']:,}", file=result["file"]))
        elif args.command == "lineage":
            from .lineage import display as show_lineage

            show_lineage(result, t, lang)
        else:
            display(result, args.command, lang)
        if args.command == "verify" and not result["ok"]:
            parser.exit(1)
    except Exception as exc:
        report = {"error": str(exc)}
        if hasattr(exc, "steps"):
            report.update(
                steps=exc.steps, run_id=exc.run_id, memory=getattr(exc, "memory", None)
            )
        if hasattr(exc, "run_date"):
            report["run_date"] = exc.run_date
        if job := getattr(exc, "downstream", None):
            # Without the name, what follows reads as about the job asked for.
            report["downstream_failed"] = job
            if not args.json:
                said = t["failedAfter"].format(job=job, target=args.target)
                print(said, file=sys.stderr)
        if hasattr(exc, "loaded"):
            report.update(
                status=exc.status,
                tables_loaded=len(exc.loaded),
                tables_total=exc.total,
                resume=exc.resume,
            )
            report.update(
                loaded_appends=exc.appended,
                needs_reconciliation=exc.needs_reconciliation,
            )
            if not args.json:
                korean = lang == "ko"
                if exc.needs_reconciliation:
                    print(
                        "게시 여부를 확인하세요"
                        if korean
                        else "Publication uncertain. Check before restarting",
                        ", ".join(exc.needs_reconciliation),
                        file=sys.stderr,
                    )
                print(
                    "적재한 테이블" if korean else "Loaded",
                    ", ".join(exc.loaded) or "—",
                    file=sys.stderr,
                )
                for status, label in (
                    ("failed", "실패" if korean else "Failed"),
                    ("blocked", "시작하지 못한 단계" if korean else "Blocked"),
                ):
                    called = step_names(exc.steps)
                    names = [
                        v.get("table") or called.get(k) or exc.locations.get(k, k)
                        for k, v in exc.steps.items()
                        if v.get("status") == status
                    ]
                    if names:
                        print(label, ", ".join(names), file=sys.stderr)
                if exc.appended:
                    print(
                        t["appendRestart"].format(tables=", ".join(exc.appended)),
                        file=sys.stderr,
                    )
                if exc.resume["available"]:
                    cmd = command(args)
                    cmd.extend(["run", exc.resume_target or args.target, "--resume"])
                    if args.only:
                        cmd.append("--only")
                    print(
                        "이어서 실행" if korean else "Resume with",
                        shlex.join(cmd),
                        file=sys.stderr,
                    )
                else:
                    key = RESUME_REASONS[exc.resume["reason"]]
                    print(t["cannotResume"], t[key], file=sys.stderr)
        missed = getattr(exc, "not_run", None)
        if missed and missed["jobs"]:
            report["not_run"] = missed["jobs"]
            commands = []
            for item in missed["by_hand"]:
                cmd = [*command(args), "run", item["job"]]
                if item["date"]:
                    cmd.extend(["--date", item["date"]])
                if missed["transform_only"]:
                    cmd.append("--transform-only")
                commands.append(shlex.join(cmd))
            report["not_run_commands"] = commands
        if args.json:
            print_json(report)
            parser.exit(1)
        if "not_run" in report:
            failed = missed["failed"]
            print(t["notRun"].format(jobs=", ".join(report["not_run"])), file=sys.stderr)
            if commands := report["not_run_commands"]:
                said = t["notRunByHand"].format(
                    job=failed, commands=" ; ".join(commands)
                )
            else:
                resume = getattr(exc, "resume", {}).get("available")
                key = "notRunResume" if resume else "notRunAgain"
                said = t[key].format(job=failed)
            print(said, file=sys.stderr)
        if "steps" in report and (report["steps"] or report["memory"]):
            # Keep generated load and check IDs out of human failure reports.
            report["locations"] = getattr(exc, "locations", {})
            display(report, "run", lang)
        if (
            args.command == "ui"
            and isinstance(exc, OSError)
            and exc.errno == errno.EADDRINUSE
        ):
            parser.exit(1, t["busyPort"].format(port=args.port) + "\n")
        parser.exit(1, translate_error(str(exc), lang) + "\n")
