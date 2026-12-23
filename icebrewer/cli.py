import argparse
import errno
import io
import json
import os
import shlex
import signal
import sys
import threading
from contextlib import nullcontext, redirect_stdout
from importlib.metadata import version
from pathlib import Path

from . import connections, database, jobs, memory, notify, preview, storage
from .i18n import display, language, strings, translate_error
from .state import state_path


def target(value):
    return Path(value) if value.endswith((".yaml", ".yml")) else value


def dispatch(args):
    root = args.root.resolve()
    cmd = args.command
    if cmd == "init":
        root = (root / args.directory).resolve()
        root.mkdir(parents=True, exist_ok=True)
        names = ("orders.csv", "orders.yaml")
        marker = state_path(root, "example")
        if marker.exists() or marker.is_symlink():
            raise FileExistsError("Example already initialized")
        for name in names:
            if (root / name).exists() or (root / name).is_symlink():
                raise FileExistsError(f"Refusing to overwrite {name}")
        examples = Path(__file__).parent / "examples"
        if not examples.is_dir() and (examples.parents[1] / "pyproject.toml").is_file():
            examples = examples.parents[1] / "examples"
        for name in names:
            data = (examples / name).read_bytes()
            if args.elt and name == "orders.yaml":
                from .pipeline import dump, parse

                example = parse(data.decode())
                example["collect"]["orders"] = dict(
                    path="orders.csv", save_raw="raw.orders"
                )
                data = dump(example).encode()
            with (root / name).open("xb") as out:
                out.write(data)
        marker.parent.mkdir(exist_ok=True)
        marker.touch(exist_ok=False)
        return names
    if cmd == "lineage":
        from .lineage import run

        return run(root, target(args.target), args.column, present=not args.json)
    if cmd == "search":
        from .vectors import search

        return search(storage.catalog(root), args.table, args.query, args.limit)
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
            and (root / "orders.yaml").is_file()
            and (root / "orders.csv").is_file()
        ):
            path = root / "orders.yaml"
        path = path.resolve() if path else None
        if args.publish_port is not None:
            return serve(
                path, args.port, root, args.lang, publish_port=args.publish_port
            )
        return serve(path, args.port, root, args.lang)
    if cmd == "apply":
        return jobs.apply(root, args.file, args.name, date=args.date)
    if cmd == "delete":
        jobs.delete(root, args.job)
        return args.job
    if cmd == "list":
        return jobs.listing(root)
    if cmd == "logs":
        return jobs.logs(root, args.job, args.run_id)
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
                "rows": s.summary.get("total-records"),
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
                f"경고 · {table}에 같은 파일 내용이 이미 추가됐어요. 다시 추가하면 행이 중복될 수 있어요."
                if args.lang == "ko"
                else f"Warning: {table} already received the same file content. Appending again may duplicate rows.",
                file=sys.stderr,
                flush=True,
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
        cmd.add_argument("--json", action="store_true", help=t["helpJson"])
        if op in ("ui", "run", "verify", "apply", "export"):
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
    if threading.current_thread() is not threading.main_thread():
        return _main()
    stopped = False

    def terminate(signum, frame):
        nonlocal stopped
        if not stopped:
            stopped = True
            jobs.request_stop()
            raise SystemExit(128 + signum)

    prior = {
        sig: signal.signal(sig, terminate) for sig in (signal.SIGTERM, signal.SIGINT)
    }
    try:
        return _main()
    finally:
        if stopped:
            jobs.stop()
        for sig, handler in prior.items():
            signal.signal(sig, handler)


def _main():
    early = argparse.ArgumentParser(add_help=False)
    early.add_argument("--lang", choices=("en", "ko"))
    lang = language(early.parse_known_args()[0].lang)
    machine = "--json" in sys.argv
    t = strings(lang)

    parser = build_parser(t, machine)
    args = parser.parse_args()
    args.lang = lang
    from .server import clean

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
            if args.command in ("ui", "run", "verify", "apply", "export") and (
                args.memory is not None or "ICEBREWER_MEMORY" in os.environ
            ):
                memory.settings(args.root)
            result = dispatch(args)
        if result is None:
            return
        if args.json:
            print(json.dumps(clean(result), default=str, ensure_ascii=False))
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
                    names = [
                        v.get("table") or exc.locations.get(k, k)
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
                    cmd = ["icebrewer"]
                    if args.root.resolve() != Path.cwd():
                        cmd.extend(["--root", str(args.root)])
                    cmd.extend(["run", exc.resume_target or args.target, "--resume"])
                    if args.only:
                        cmd.append("--only")
                    print(
                        "이어서 실행" if korean else "Resume with",
                        shlex.join(cmd),
                        file=sys.stderr,
                    )
                else:
                    print(
                        "이어서 실행할 수 없음" if korean else "Resume unavailable",
                        exc.resume["reason"],
                        file=sys.stderr,
                    )
        if args.json:
            print(json.dumps(clean(report), default=str, ensure_ascii=False))
            parser.exit(1)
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
        if str(exc) == "source_changed":
            parser.exit(
                1,
                (
                    "원래 작업 파일과 입력을 사용하세요. 테이블을 다시 만들었다면 처음부터 실행하세요."
                    if lang == "ko"
                    else "The job file or input changed. Resume with the original job file and inputs. If a table was recreated, run from the start."
                )
                + "\n",
            )
        parser.exit(1, translate_error(str(exc), lang) + "\n")
