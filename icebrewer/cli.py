# isort: off
from . import early  # noqa: F401  Signals work before the rest is loaded.
# isort: on
import _thread
import argparse
import codecs
import errno
import io
import json
import logging
import os
import re
import shlex
import signal
import sys
import threading
import time
from contextlib import contextmanager, nullcontext, redirect_stdout, suppress
from importlib.metadata import version
from pathlib import Path

from . import budget, entry, turns
from .i18n import (
    cannot_resume,
    display,
    held_because,
    language,
    strings,
    step_names,
    translate_error,
    width,
)
from .state import StoreError, existing, started, state_path, utf8_text  # noqa: E402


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
        care_lock,
        chains,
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


def other_project(args):
    """The job file and its own project, where the command uses another folder
    only because --root was left out. A timer starts in the home folder."""
    if args.command in ("run", "verify") and args.target is not None:
        path = target(args.target)
    else:
        path = args.file if args.command in ("apply", "ui") else None
    if not isinstance(path, Path):
        return None
    try:
        path = path.resolve(strict=True)
        used = args.root.resolve()
        for folder in path.parents:
            if not (folder / ".icebrewer").is_dir():
                continue
            if (used / ".icebrewer").is_dir() and os.path.samefile(folder, used):
                return None
            return path, folder, used
    except OSError:
        return None  # The command says what is wrong with the file.
    return None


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


def warn(lang, key, **values):
    """A warning on stderr, so that --json on stdout stays clean."""
    said = strings(lang)
    print(f"{said['warning']}: {said[key].format(**values)}", file=sys.stderr)


def without_values(report):
    """A run's --json goes into logs: leave out the sample rows and the example
    values of warnings and checks. A preview shows them, which is its purpose."""
    for step in report.get("steps", {}).values():
        step.pop("preview", None)
        step.pop("preview_failed", None)
        for warning in step.get("account", {}).get("warnings", ()):
            warning.pop("keys", None)
        for check in step.get("checks", ()):
            check.pop("new_examples", None)
            check.pop("existing_examples", None)
    for later in report.get("downstream", {}).values():
        without_values(later)


def warn_new_files(lang, report):
    """What the run's tables miss by reading new files only, also with --json."""
    for step in report.get("steps", {}).values():
        for found in step.get("account", {}).get("warnings", ()):
            if found["kind"].startswith("newFiles"):
                warn(lang, found["kind"], **found)
    for later in report.get("downstream", {}).values():
        warn_new_files(lang, later)


def command(args):
    """The start of a command line for this project, to copy."""
    cmd = ["icebrewer"]
    if args.root.resolve() != Path.cwd():
        cmd.extend(["--root", str(args.root)])
    return cmd


def check_range(args):
    """--from and --to say which days, so what names one run cannot go along."""
    if not (args.first and args.last):
        raise ValueError("--from and --to are written together")
    for option, given in (
        ("--date", args.date),
        ("--run-id", args.run_id),
        ("--resume", args.resume),
        ("--transform-only", args.transform_only),
        ("--from-start", args.from_start),
    ):
        if given:
            raise ValueError(f"--from cannot be used with {option}")


def say_retry(lang, job, waiting, error):
    from . import retry

    print(
        strings(lang)["retryWaiting"].format(
            job=job,
            reason=translate_error(error, lang),
            wait=retry.words(waiting["wait"]),
            attempt=waiting["attempt"],
            times=waiting["times"],
        ),
        file=sys.stderr,
        flush=True,
    )


def run_range(root, job, args, heard):
    from . import day_range

    said = strings(args.lang)
    shown, last = {}, []

    def on_day(days):
        last[:] = days
        for day in days:
            status = day["status"]
            if status != "waiting" and shown.get(day["date"]) != status:
                shown[day["date"]] = status
                if not args.json:
                    words = said["day_" + status]
                    print(f"{day['date']} {words}", file=sys.stderr, flush=True)

    def say_loaded():
        # A range which did not reach its end says what is in the tables.
        if not args.json and last:
            for day in last:
                if day["status"] == "partial":
                    print(day_range.part_said(day, said), file=sys.stderr)
            days = day_range.loaded(last)
            line = said["rgLoadedDays"] if days else said["rgLoadedNone"]
            print(line.format(days=days), file=sys.stderr, flush=True)

    try:
        days = day_range.run(
            root,
            job,
            args.first,
            args.last,
            again=args.again,
            only=args.only,
            on_day=on_day,
            **heard,
        )
    except BaseException:
        say_loaded()
        raise
    status = "success"
    if any(day["status"] in ("notrun", "partial") for day in days):
        status = "stopped"
        say_loaded()
    if args.json:
        return {"from": args.first, "to": args.last, "status": status, "days": days}
    if any(day["status"] == "partial" for day in days):
        # Part of a day was asked for and is not there, so whoever called is told.
        raise SystemExit(1)


def python_command(args, root):
    """Show or set whether the Python code of this project runs here."""
    from . import python_assist, python_consent

    if args.interpreter:
        python_consent.choose(root, args.interpreter)
    if args.action == "off":
        python_consent.disable(root)
    elif args.action == "on":
        listed, problems = python_assist.files(root)
        if problems:
            raise ValueError(problems[0])
        python_consent.enable(root, {f["path"]: f["sha256"] for f in listed})
    return python_assist.state(root)


def show_python(state, t):
    print(t["pythonOn" if state["enabled"] else "pythonOff"])
    for item in state["files"]:
        said = t["pythonAllowed" if item["approved"] else "pythonNotAllowed"]
        print(item["path"], item["lines"], said, ", ".join(item["jobs"]), sep="\t")
    for item in state["packages"]:
        if not item["installed"]:
            print(t["pythonInstall"].format(**item))
    for problem in state["problems"]:
        print(problem)


def record_saved(root, name, file):
    """Keep what "apply" saved in the change history. The command waits a
    moment only: what is left is recorded later."""
    from . import job_history

    if thread := job_history.saved(
        root, name or jobs.file_id(root, file), file, command=True
    ):
        thread.join(5)


def dispatch(args):
    root = args.root.resolve()
    cmd = args.command
    # These may start a project; the others read or change one which is there.
    if cmd not in ("init", "run", "apply", "ui", "memory") and not (
        cmd == "connections" and args.action == "add"
    ):
        existing(root)
    if cmd == "python":
        return python_command(args, root)
    if cmd == "memory":
        return choose_memory(root, args)
    # These only work on what is there, and make nothing where there is none. A
    # REST catalog needs no state folder here.
    if (
        cmd in ("list", "logs", "delete")
        or (cmd == "connections" and args.action in ("test", "remove") and args.name)
        or (
            cmd in ("history", "export", "rollback")
            and connections.catalog(root) == "local"
        )
    ):
        started(root)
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
        replaced, stranded = [], []
        args.teller = entry.Teller(args.lang, root)
        result = jobs.apply(
            root,
            args.file,
            args.name,
            date=args.date,
            on_replace=lambda job, old: replaced.append((job, old)),
            line=dict(tell=args.teller),
            on_stranded=lambda *found: stranded.append(found),
        )
        # On stderr, so that the answer on stdout is the same word every day.
        for job, old in replaced:
            said = strings(args.lang)
            words = said["jobReplaced"].format(job=job, path=old)
            print(f"{said['warning']}: {words}", file=sys.stderr)
        for job, parents in stranded:
            warn(args.lang, "strandedJob", job=job, parents=", ".join(parents))
        record_saved(root, args.name, args.file)
        from .pipeline import compile_graph, parse

        steps = compile_graph(parse(utf8_text(args.file.resolve())))["steps"]
        if any(step["type"] == "python" for step in steps.values()):
            from . import python_step

            if python_step.switched_off(steps, args.file.resolve().parent, root):
                warn(args.lang, "pythonOffNote")
        return result
    if cmd == "delete":
        jobs.delete(root, args.job)
        return args.job
    if cmd == "list":
        from .job_history import versions

        found, numbers = jobs.listing(root), versions(root)
        for item in found:
            if item["id"] in numbers:
                item["version"] = numbers[item["id"]]
        return found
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
    if cmd == "changes":
        from .history_api import command as changes

        return changes(root, args)
    if cmd == "maintain":
        from . import care_cli

        return care_cli.command(root, args)
    if cmd == "rollback":
        with care_lock.writing(root, [storage.name(args.table)], wait=False):
            storage.rollback(storage.catalog(root), args.table, args.snapshot)
        return
    if cmd == "run" and args.all:
        return run_all(args, root)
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
        if args.first or args.last or args.again:
            check_range(args)
        for warning in jobs.copy_warnings(root, args.lang, job):
            print(f"{strings(args.lang)['warning']}: {warning}", file=sys.stderr)
        if isinstance(job, str) and (old := jobs.behind(root, job)):
            if args.only:
                old = [k for k in old if k == job]
            if old:
                said = strings(args.lang)["runsApplied"].format(jobs=", ".join(old))
                print(f"{strings(args.lang)['warning']}: {said}", file=sys.stderr)
        given = args.memory is not None or "ICEBREWER_MEMORY" in os.environ
        if not given and turns.given is None:
            entry.notice(args.lang)
        when, begun = entry.began or (None, time.monotonic())
        longest = None
        if args.wait is not None:
            # The time which passed before this module was loaded counts.
            longest = max(0, turns.duration(args.wait) - time.monotonic() + begun)
        args.teller = entry.Teller(
            args.lang, root, jobs.file_id(root, job) if isinstance(job, Path) else job
        )
        if args.first and args.skip_if_waiting:
            raise ValueError(strings("en")["rangeSkip"])
        heard = dict(
            retry=args.retry,
            on_retry=lambda *found: say_retry(args.lang, *found),
            parallel=args.parallel,
            stop_on_failure=args.stop_on_failure,
            on_repeat=lambda table: print(
                strings(args.lang)["sameContent"].format(tables=table),
                file=sys.stderr,
                flush=True,
            ),
            on_unkept=lambda: print(
                strings(args.lang)["versionNotKept"], file=sys.stderr, flush=True
            ),
            on_wait=args.teller,
            wait=longest,
            skip=args.skip_if_waiting,
            now=when,
        )
        if args.first:
            return run_range(root, job, args, heard)
        result = jobs.run(
            root,
            job,
            args.run_id,
            args.only,
            transform_only=args.transform_only,
            from_start=args.from_start,
            resume=args.resume,
            date=args.date,
            on_unused_date=lambda date: warn(args.lang, "unusedDate", date=date),
            **heard,
        )
        for waiting, parents in result.get("waiting_downstream", {}).items():
            warn(args.lang, "waitingJob", job=waiting, parents=", ".join(parents))
        if isinstance(job, Path) and not args.only:
            if left := jobs.left_to_an_id(root, job):
                name, count, changed = left
                by_id = [*command(args), "run", name]
                if args.date:
                    by_id.extend(["--date", args.date])
                if args.transform_only:
                    by_id.append("--transform-only")
                key = "waitFileChanged" if changed else "waitFile"
                warn(args.lang, key, job=name, count=count, command=shlex.join(by_id))
        return result
    unused = jobs.date_unused(root, target(args.target), args.date, downstream=False)
    if unused:
        warn(args.lang, "unusedDate", date=args.date)
    result = preview.run(
        root,
        target(args.target),
        args.sample,
        key=[k.strip() for k in args.key.split(",")] if args.key else None,
        tolerance=args.tolerance,
        against=args.against,
        date=args.date,
    )
    if unused:
        result["unused_date"] = args.date
    return result


def why(error, lang):
    """A sentence for why a job of a night failed, also for a refused resume."""
    if error in jobs.REFUSALS:
        t = strings(lang)
        return cannot_resume(t, error)
    return translate_error(error, lang)


def run_all(args, root):
    """Every registered job, or what the last such run has not finished."""
    t = strings(args.lang)
    if args.target is not None:
        raise ValueError(strings("en")["allTarget"])
    if args.only:
        raise ValueError(strings("en")["allOnly"])
    if args.transform_only:
        raise ValueError(strings("en")["allTransform"])
    if args.first or args.last or args.again:
        raise ValueError(strings("en")["allRange"])
    if args.from_start:
        raise ValueError(strings("en")["allFromStart"])
    if args.wait is not None or args.skip_if_waiting:
        raise ValueError(strings("en")["allWait"])
    for warning in jobs.copy_warnings(root, args.lang, gone=False):
        print(f"{t['warning']}: {warning}", file=sys.stderr)
    if not args.resume:
        with jobs.database(root) as db:
            registered = jobs.definitions(db)
        old = [k for k, v in registered.items() if changed_file(v)]
        if old:
            said = t["runsApplied"].format(jobs=", ".join(old))
            print(f"{t['warning']}: {said}", file=sys.stderr)

    def failed(job, exc):
        # At once, so that a log holds it even if the night is killed later.
        said = why(str(exc), args.lang)
        print(f"{t['failed']}: {job} — {said}", file=sys.stderr, flush=True)

    return chains.run_all(
        root,
        run_id=args.run_id,
        resume=args.resume,
        date=args.date,
        parallel=args.parallel,
        stop_on_failure=args.stop_on_failure,
        on_failure=failed,
        retry=args.retry,
        on_retry=lambda *found: say_retry(args.lang, *found),
        on_unused_date=lambda date: warn(args.lang, "unusedDate", date=date),
        on_repeat=lambda table: print(
            t["sameContent"].format(tables=table), file=sys.stderr, flush=True
        ),
        on_wait=entry.Teller(args.lang, root),
    )


def changed_file(item):
    try:
        return utf8_text(Path(item["path"])) != item["version"]
    except (OSError, ValueError):
        return False


def show_night(report, args):
    t = strings(args.lang)
    for job, item in report["jobs"].items():
        status = item["status"]
        said = t.get(status, status)
        if status == "partial":
            said = t["partialRun"]
        detail = ""
        if status == "not_run":
            blocker = report["jobs"].get(item["blocked_by"], {}).get("name")
            detail = held_because(blocker or item["blocked_by"], args.lang)
        elif "error" in item:
            detail = why(item["error"], args.lang)
        elif status == "success":
            detail = ", ".join(
                f"{s['table']} {s['committed']:,}{t['row' if s['committed'] == 1 else 'rows']}"
                for s in item["result"].get("steps", {}).values()
                if s.get("table") and s.get("committed") is not None
            )
        print(job, said, detail, sep="\t")
    total = len(report["jobs"])
    if report["status"] == "success":
        print(t["nightDone"].format(total=total))
        return
    print(
        t["nightSummary"].format(
            total=total, failed=len(report["failed"]), not_run=len(report["not_run"])
        )
    )
    cmd = [*command(args), "run", "--all", "--resume"]
    print(f"{t['nightResumeWith']}: {shlex.join(cmd)}", file=sys.stderr)


def choose_memory(root, args):
    """Show what all jobs share, or change it."""
    if args.choice is None:
        if args.jobs is not None:
            raise ValueError("Use --jobs with a memory size such as 6GB")
    elif args.choice.lower() in budget.PRESETS:
        if args.jobs is not None:
            raise ValueError("Use --jobs with a memory size such as 6GB")
        budget.choose(args.choice.lower())
    elif re.match("[0-9]", args.choice):
        budget.choose("custom", args.choice, 1 if args.jobs is None else args.jobs)
    else:
        raise ValueError("Use light, normal, much or a memory size such as 6GB")
    return budget.describe(root if root.is_dir() else None)


def show_memory(found, t):
    def amount(size, count):
        return t["memEach"].format(memory=budget.size(size), jobs=count)

    about = "memAskContainer" if found["contained"] else "memAskAbout"
    print(t[about].format(total=budget.size(found["total"])))
    names = {"light": "memLight", "normal": "memNormal", "much": "memMuch"}
    rows = []
    for name, key in names.items():
        item = found["presets"][name]
        note = t[key + "About"]
        if name == "light":
            note += " · " + t["memDefault"]
        rows.append((name, t[key], amount(item["memory"], item["jobs"]), note))
    if found["choice"] == "custom":
        amount_ = amount(found["memory"], found["jobs"])
        rows.append(("custom", t["memCustom"], amount_, ""))
    widths = [max(map(width, column)) for column in zip(*rows)]
    for row in rows:
        mark = "*" if row[0] == found["choice"] else " "
        cells = (cell + " " * (n - width(cell)) for cell, n in zip(row, widths))
        print(f"{mark} {'  '.join(cells)}".rstrip())
    if big := found.get("largest"):
        fits = big["bytes"] <= found["memory"]
        said = t["memFits" if fits else "memLacks"]
        print(t["memLargest"] + ":", said.format(size=budget.size(big["bytes"])))
    if found.get("job_limit_unusable"):
        print(t["memJobCapBad"])
    if limit := found.get("job_limit"):
        key = "memJobCap" if found["job_limit_source"] == "saved" else "memFixed"
        print(t[key].format(size=budget.size(limit)))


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
        "memory",
        "python",
        "apply",
        "list",
        "logs",
        "delete",
        "history",
        "export",
        "rollback",
        "maintain",
        "changes",
    ):
        about = t["help" + op.title().replace("-", "")]
        if op == "memory":  # The other name is taken by the option --memory.
            about = t["helpChooseMemory"]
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
        if op == "python":
            cmd.epilog = t["helpExample"] + " icebrewer python on"
            cmd.add_argument(
                "action",
                nargs="?",
                choices=["status", "on", "off"],
                default="status",
                help=t["helpPythonAction"],
            )
            cmd.add_argument(
                "--interpreter",
                choices=["icebrewer", "venv"],
                help=t["helpPythonInterpreter"],
            )
        if op == "memory":
            cmd.epilog = t["helpExample"] + " icebrewer memory 6GB --jobs 2"
            cmd.add_argument("choice", nargs="?", help=t["helpMemoryChoice"])
            cmd.add_argument("--jobs", type=int, help=t["helpMemoryJobs"])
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
        if op == "run":
            cmd.add_argument("target", nargs="?", help=t["job"] + " / YAML")
            cmd.add_argument("--all", action="store_true", help=t["helpAll"])
            cmd.add_argument(
                "--stop-on-failure", action="store_true", help=t["helpStop"]
            )
        if op == "verify":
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
            cmd.add_argument(
                "--from-start", action="store_true", help=t["helpFromStart"]
            )
            cmd.add_argument("--parallel", help=t["helpParallel"])
            cmd.add_argument("--run-id", help=t["helpRunId"])
            cmd.add_argument("--only", action="store_true", help=t["helpOnly"])
            cmd.add_argument("--retry", type=int, metavar="N", help=t["helpRetry"])
            cmd.add_argument(
                "--from", dest="first", metavar="YYYY-MM-DD", help=t["helpFrom"]
            )
            cmd.add_argument(
                "--to", dest="last", metavar="YYYY-MM-DD", help=t["helpTo"]
            )
            cmd.add_argument("--again", action="store_true", help=t["helpAgain"])
            cmd.add_argument("--wait", metavar="TIME", help=t["helpWait"])
            cmd.add_argument(
                "--skip-if-waiting", action="store_true", help=t["helpSkip"]
            )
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
        if op == "maintain":
            from .care_cli import arguments

            arguments(cmd, t)
        if op == "changes":
            from . import history_api

            history_api.arguments(cmd, t)
    return parser


def main():
    with readers_may_leave():
        return interruptible(_main)


def end_now(status):
    """End the process without waiting for the threads which a Stop has left."""
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        with suppress(OSError, ValueError):
            stream.flush()
    os._exit(status)


def interruptible(work, stopped=None):
    """Do the work of a process so that SIGTERM and Ctrl+C end it in order.

    A process which was stopped ends here, after ``stopped``, and Python is not
    taken apart. The signal may have come inside ``Thread.start``, after a thread
    of a pool began and before the pool noted it: nothing wakes that thread, and
    Python would wait for it for ever."""
    if threading.current_thread() is not threading.main_thread():
        return work()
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
    # Another window can stop what this process runs by the same signal.
    turns.stoppable = turns.listening = True
    try:
        try:
            return work()
        finally:
            closing = True
    finally:
        turns.listening = False
        with quiet:
            closing = True
        # A signal which comes now is let pass: the handlers are still ours.
        leaving = stop is not None
        if leaving:
            jobs.stop()
            # The editor ends itself, after its pool threads (server.leave_now).
            server = sys.modules.get(__package__ + ".server")
            leaving = getattr(server, "_leaving", None) is None
        if leaving or turns.left:
            end_stopped(stop, stopped)
        for sig, handler in prior.items():
            signal.signal(sig, handler)
        if stop is not None:
            # Also when the command went on and ended some other way.
            raise stop


def end_stopped(stop, stopped):
    """``end_now`` for a stopped run, with the status which ``stop`` gives it.
    What the run wrote is finished first, by whichever thread, however long that
    takes: a write which is cut off may lose what it was writing."""
    say = time.monotonic() + 5
    while turns.writes():
        if say and time.monotonic() >= say:
            say = 0
            with suppress(OSError, ValueError):
                print(strings(language())["stopWaitsWrite"], file=sys.stderr, flush=True)
        time.sleep(0.05)
    if stopped:
        stopped()
    end_now(stop.code if stop is not None else 1)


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
    if args.command == "maintain":
        from .care_cli import usable

        if not usable(args):
            parser.error(t["careUsage"])
    if args.command == "changes":
        from .history_api import usable as fits

        if not fits(args):
            parser.error(t["changesUsage"])
    if args.command == "run" and not args.all and args.target is None:
        # As argparse said it while the job was required.
        parser.error("the following arguments are required: target")

    if args.command != "ui":  # The editor never takes the environment's word.
        from . import python_consent

        python_consent.trust(args.root.resolve())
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
                        if args.all:
                            chains.notify_not_started(args.root.resolve())
                        else:
                            jobs.notify_not_started(
                                args.root.resolve(), target(args.target), args.date
                            )
                    raise
            # The very object of the default, so nothing was typed.
            if args.root is parser.get_default("root") and (
                found := other_project(args)
            ):
                file, project, used = found
                said = t["otherRoot"].format(
                    file=file,
                    project=project,
                    used=used,
                    option="--root " + shlex.quote(str(project)),
                )
                print(f"{t['warning']}: {said}", file=sys.stderr)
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
        if args.command == "run":
            warn_new_files(lang, result)
        night = args.command == "run" and args.all
        if args.command == "maintain":
            from .care_cli import show

            report, status = result
            print_json(report) if args.json else show(report, lang)
            if status:
                parser.exit(status)
        elif args.command == "changes":
            from .history_api import show as show_changes

            report, status = result
            if args.json:
                print_json(report)
            else:
                show_changes(report, args, lang)
            if status:
                parser.exit(status)
        elif night:
            if args.json:
                for item in result["jobs"].values():
                    without_values(item.get("result", {}))
                    item.pop("locations", None)
                if result["status"] != "success":
                    result["error"] = strings("en")["nightSummary"].format(
                        total=len(result["jobs"]),
                        failed=len(result["failed"]),
                        not_run=len(result["not_run"]),
                    )
                print_json(result)
            else:
                show_night(result, args)
            if result["status"] != "success":
                parser.exit(1)
        elif args.json:
            if args.command == "run":
                without_values(result)
            print_json(result)
            if args.command == "run" and any(
                day["status"] == "partial" for day in result.get("days", ())
            ):
                parser.exit(1)
        elif args.command == "connections":
            for item in result.get("items", []):
                print(
                    item["name"], item["kind"], t["origin" + item["origin"]], sep="\t"
                )
            if result.get("ok"):
                print(t["deleted" if args.action == "remove" else "connOK"])
        elif args.command == "memory":
            show_memory(result, t)
        elif args.command == "python":
            show_python(result, t)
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
    except turns.NotStarted as exc:
        parser.exit(entry.not_started(exc, exc.name, lang, args.json))
    except SystemExit as exc:
        if teller := getattr(args, "teller", None):
            teller.left()
        if (job := getattr(exc, "downstream", None)) and not machine:
            said = t["stoppedAfter"].format(job=job, target=args.target)
            print(said, file=sys.stderr)
        raise
    except Exception as exc:
        # A range reports the day's own failure, and how to go on.
        ranged = None
        if args.command == "run" and hasattr(exc, "days"):
            ranged, exc = exc, exc.error
        missing = str(getattr(exc, "filename", None) or "")
        if isinstance(exc, FileNotFoundError) and missing.endswith((".yaml", ".yml")):
            exc = ValueError(strings("en")["noYaml"].format(path=missing))
        report = {"error": str(exc)}
        if ranged:
            report.update(days=ranged.days, failed_day=ranged.day)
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
                key = "stoppedAfter" if isinstance(exc, InterruptedError) else "failedAfter"
                said = t[key].format(job=job, target=args.target)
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
                if ranged:
                    print(
                        t["rangeAgain"].format(day=ranged.day),
                        file=sys.stderr,
                    )
                elif exc.appended:
                    print(
                        t["appendRestart"].format(tables=", ".join(exc.appended)),
                        file=sys.stderr,
                    )
                if ranged:
                    pass
                elif exc.resume["available"]:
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
                    print(cannot_resume(t, exc.resume["reason"]), file=sys.stderr)
        also = getattr(exc, "also_failed", [])
        if also:
            report["also_failed"] = also
        waiting = getattr(exc, "waiting", {})
        if waiting:
            report["waiting_downstream"] = waiting
        # Running the range again covers the jobs which follow.
        missed = None if ranged else getattr(exc, "not_run", None)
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
            if args.command == "run":
                without_values(report)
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
        for other in also:
            said = translate_error(other["error"], lang)
            print(t["alsoFailed"].format(job=other["job"], error=said), file=sys.stderr)
            if other["not_run"]:
                said = t["notRun"].format(jobs=", ".join(other["not_run"]))
                print(said, file=sys.stderr)
        for job, parents in waiting.items():
            warn(lang, "waitingJob", job=job, parents=", ".join(parents))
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
        said = translate_error(str(exc), lang)
        # What stops a file from being read has no step list which shows where.
        line = re.findall(r"\(line (\d+)\)", str(exc))
        if len(line) == 1 and not getattr(exc, "steps", None) and "(line " not in said:
            said += f" ({t['atLine'].format(line=line[0])})"
        parser.exit(1, said + "\n")
