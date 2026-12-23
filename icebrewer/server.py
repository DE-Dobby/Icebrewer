import importlib
import json
import math
import pkgutil
import re
import secrets
import socketserver
import sys
from contextlib import ExitStack, contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryFile
from threading import Lock

from . import (
    browse,
    connections,
    database,
    drafts,
    files,
    jobs,
    memory,
    notify,
    overview,
    preview,
    project_files,
    run_date,
    storage,
    versions,
)
from .comparison_view import blocks, display_types
from .i18n import language, strings, translate_error
from . import pipeline
from .pipeline import (
    DuplicateKey,
    atomic,
    compile_graph,
    layout_file,
    parse,
    positions,
    render,
    same_value,
)
from .privacy import diagnostic
from .state import Changed, content, digest, state_path

MAX_BODY = drafts.LIMIT
FONTS = frozenset(
    f"/fonts/IBMPlexSansKR-{weight}.woff2"
    for weight in ("Regular", "Medium", "SemiBold", "Bold")
)


# Pieces of the pages, each placed at its <!-- name --> marker. One per line.
# Step kinds in the editor and the key of the name a new step gets.
DEFAULT_NAMES = dict(
    file="file",
    db="database",
    split="splitText",
    embed="embedText",
    cols="tidyStep",
    filt="filter",
    union="union",
    join="join",
    agg="aggregate",
    dd="dedupe",
    sql="custom",
)
FRAGMENTS = (
    "fonts.html",
    "activation.html",
    "studio.html",
    "assist.html",
    "browse.html",
    "stations.svg",
    "preferences.html",
    "connection-form.html",
    "step-fields.html",
    "conditions.html",
    "combine.html",
    "table-step.html",
    "summary.html",
    "panel-done.html",
    "run-date-dialog.html",
    "run-date.html",
    "tidy.html",
    "checks.html",
    "sql-step.html",
)


def read_body(headers, stream):
    lengths = headers.get_all("Content-Length", [])
    if (
        headers.get("Transfer-Encoding") is not None
        or len(lengths) != 1
        or not re.fullmatch(r"[0-9]{1,10}", lengths[0])
    ):
        raise ValueError("Expected one Content-Length")
    length = int(lengths[0])
    if length > MAX_BODY:
        raise OverflowError("Request too large")
    data = stream.read(length)
    if len(data) != length:
        raise ValueError("Incomplete request")
    body = json.loads(data.decode("utf-8"))
    if not isinstance(body, dict):
        raise ValueError("Expected JSON object")
    if isinstance(body.get("steps"), dict):
        for step in body["steps"].values():
            if isinstance(step, dict):
                map_rule_numbers(step, parse_number)
                for field in ("row_limit", "min_rows", "split", "overlap"):
                    if field in step:
                        step[field] = parse_number(step[field])
    return body


def map_rule_numbers(step, convert):
    if step.get("type") != "check":
        return
    for rule in ("range", "values"):
        if isinstance(step.get(rule), dict):
            for col, items in step[rule].items():
                if isinstance(items, list):
                    step[rule][col] = [convert(v) for v in items]


def parse_number(value):
    if isinstance(value, dict) and set(value) == {"number"}:
        token = value["number"]
        if isinstance(token, str) and re.fullmatch(
            r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", token
        ):
            n = json.loads(token)
            if isinstance(n, int) or math.isfinite(n):
                return n
        raise ValueError("Invalid number")
    return value


def snapshot_details(table, snap):
    summary = snap.summary
    mode = summary.get("load-mode") or summary.operation.value
    # A PyIceberg overwrite can end with an append after a delete in
    # the same run. Only count the pair when it cleared the whole table.
    if mode == "append" and snap.parent_snapshot_id and summary.get("run-id"):
        parent = table.snapshot_by_id(snap.parent_snapshot_id)
        if (
            parent
            and parent.summary
            and parent.summary.operation.value == "delete"
            and parent.summary.get("run-id") == summary.get("run-id")
            and parent.summary.get("total-records") == "0"
        ):
            mode = "overwrite"
    return {
        "id": str(snap.snapshot_id),
        "current": table.current_snapshot() == snap,
        "run_id": summary.get("run-id"),
        "time": snap.timestamp_ms,
        "mode": mode,
        "added": int(summary.get("added-records", "0")),
        "rows": int(summary.get("total-records", "0")),
        **storage.changes(summary),
    }


def history(root, steps):
    cat = None
    result = {}
    for key, s in steps.items():
        if s["type"] != "load" or not s.get("table"):
            continue
        try:
            target = storage.name(s["table"])
        except ValueError:
            continue
        if cat is None:
            cat = storage.catalog(root)
        if not cat.table_exists(target):
            continue
        table = cat.load_table(target)
        if not table.current_snapshot():
            continue
        result[key] = [
            snapshot_details(table, snap) for snap in storage.published(table)
        ]
    return result


def editor_listing(root):
    items = overview.listing(root)
    result = drafts.listing(root)
    if result["drafts"]:
        with jobs.database(root) as db:
            registered = jobs.definitions(db)
        # Resolving every path is slow. Only a matching file name can match.
        drafted = {Path(d["path"]).name for d in result["drafts"] if d["path"]}
        by_path = {
            drafts.location(root, Path(item["path"])): key
            for key, item in registered.items()
            if Path(item["path"]).name in drafted
            or Path(item["path"]).is_symlink()
        }
        by_name = {item["id"]: item for item in items}
        for draft in result["drafts"]:
            job = by_name.get(by_path.get(draft["path"]))
            if job is None:
                items.append(dict(draft_only=True, **draft))
            else:
                job["draft"] = dict(id=draft["id"], saved_at=draft["saved_at"])
    return dict(
        jobs=items, draft_ignored=result["ignored"], draft_aside=result["aside"]
    )


def short_failure(message, lang):
    """Use the same small set of reasons as the privacy-safe history."""
    # Redact before anything is cut, so that no part of a secret is left.
    message = diagnostic(message)
    labels = strings(lang)
    if message.startswith("No file for run date "):
        return labels["badFile"]
    if "File changed while reading:" in message:
        return labels["readChanged"]
    if match := re.search(r"Expected at least ([0-9]+) rows, found ([0-9]+)", message):
        return labels["minRowsBrief"].format(
            n=f"{int(match[1]):,}", actual=f"{int(match[2]):,}"
        )
    if "SQL error: ParserError" in message:
        return labels["sqlBrief"]
    if localized := database.localized_failure(message, lang):
        return localized.split(". ", 1)[-1].split(". ")[0]
    if match := re.search(r"CSV line ([0-9]+)\b", message):
        return labels["csvBrief"].format(line=f"{int(match[1]):,}")
    if match := re.search(
        r"(?:Schema error: No field named |Unknown column )([^\W\d]\w{0,62})(?:\.|$)",
        diagnostic(message),
    ):
        return labels["badColumn"].format(column=match[1])
    reason = jobs.safe_error(message)
    key = "notifyReason" + reason.title().replace(" ", "")
    if key in labels:
        return labels[key]
    if any(part in message for part in ("No such file", "File not found")):
        return labels["badFile"]
    if message == "Step failed":
        return labels["stepIssue"]
    if ": " in message and ("/" in message or "\\" in message):
        message = message.rsplit(": ", 1)[-1]
    text = translate_error(message, lang).split(" · ")[0].split(". ")[0].splitlines()[0]
    return text if len(text) <= 30 else text[:29] + "…"


def list_failure(message, lang):
    """The reason under a job name, in plain words. Cards keep the short form."""
    message = diagnostic(message)
    labels = strings(lang)

    def rows(text):
        count = int(text)
        return f"{count:,}" + labels["row" if count == 1 else "rows"]

    if match := re.search(r"Expected at least ([0-9]+) rows, found ([0-9]+)", message):
        return labels["listMinRows"].format(n=rows(match[1]), actual=rows(match[2]))
    if match := re.search(r"CSV line ([0-9]+)\b", message):
        return labels["listCsv"].format(line=f"{int(match[1]):,}")
    if "SQL error: ParserError" in message:
        return labels["listSql"]
    if message.startswith("No file for run date "):
        return translate_error(message, lang)
    if message == "Interrupted":
        return labels["interruptedReason"]
    if match := re.search(
        r"(?:Schema error: No field named |Unknown column )([^\W\d]\w{0,62})(?:\.|$)",
        diagnostic(message),
    ):
        return labels["listColumn"].format(column=match[1])
    # History keeps only a category. Anything longer keeps its short form.
    key = "listReason" + message.title().replace(" ", "")
    return labels.get(key) or short_failure(message, lang)


def failure_context(steps, results, message, before, after):
    # The engine may report both the failed check and its downstream load.
    failed = [k for k, result in results.items() if result.get("error")]
    key = next((k for k in failed if steps.get(k, {}).get("type") == "check"), None)
    if not key:
        prefix = message.partition(":")[0]
        return {"step": failed[0] if failed else prefix if prefix in steps else None}
    info = {"step": key}
    for target in results:
        if target not in failed and results[target].get("blocked_by") != key:
            continue
        load = steps[target]
        if load["type"] != "load" or load.get("inputs") != [key]:
            continue
        previous = before.get(target)
        current = next((s["id"] for s in after.get(target, []) if s["current"]), None)
        if previous and previous == current:
            info["unchanged"] = load["table"]
    return info


def snapshot(root, path, name, prior):
    data = content(path)
    return data, editor_token(root, path, name, data, content(layout_file(path)), prior)


def moved_draft(root, path, prior):
    # A moved project can still have an absolute registration in jobs.db.
    # Never redirect a live registration or claim a different file by name.
    old = Path(prior["path"])
    if (
        old.name != path.name
        or old.parent.exists()
        or path.parent.resolve() != root.resolve()
        or not project_files.candidate(root, path.name)
    ):
        return False
    try:
        record = drafts.read(root, drafts.path_id(path.name))
    except (ValueError, OSError):
        return False
    if not record:
        return False
    relocated = dict(prior, path=str(path.resolve()))
    return record["revision"] == snapshot(root, path, prior["id"], relocated)[1]


def editor_token(root, path, name, data, layout, prior):
    fields = [
        drafts.location(root, path),
        digest(data),
        digest(layout),
        name,
        jobs.applied(dict(prior, path=drafts.location(root, Path(prior["path"]))))
        if prior
        else "missing",
    ]
    return jobs.revision(json.dumps(fields))


def project_listing(root, query=""):
    files = project_files.discover(root, query)
    total = 0
    info = {}
    with jobs.database(root) as db:
        registered = jobs.definitions(db)
        for filename in files:
            file = root / filename
            key = project_files.job_id(file)
            prior = registered.get(key)
            if not prior and len(info) >= 30:
                total += 1
                continue
            data = content(file)
            if (
                prior
                and data is not None
                and data.decode().replace("\r\n", "\n")
                == prior["version"].replace("\r\n", "\n")
            ):
                continue
            total += 1
            if len(info) >= 30:
                continue
            try:
                name, _, tables, rule = overview.definition(data.decode())
            except (ValueError, AttributeError, TypeError, RecursionError):
                name, tables, rule = None, (), None
            dated = None
            if rule:
                with suppress(ValueError):
                    dated = jobs.date_info(root, key, run_date.parse(rule))
                    dated["modes"] = overview.load_modes(data.decode())
            info[filename] = dict(
                job=key,
                name=name,
                tables=list(tables),
                revision=digest(data),
                update=key if prior else None,
                applied=jobs.applied(prior),
                run_date=dated,
            )
        # A file run from the command line has history before registration.
        runs = overview.summaries(
            db, root, {v["job"]: v["tables"] for v in info.values()}
        )
    for item in info.values():
        item.update(runs[item["job"]])
        if item["update"]:
            # Those runs and rows belong to the registered job, not this file.
            item.update(history=[], targets=[{"table": t} for t in item["tables"]])
    return {"files": list(info), "fileInfo": info, "total": total}


def dated_file(root, body):
    """Whether the file a dated path means is there, else other dates of it."""
    from . import files

    path = str(body["path"])
    if path.startswith("s3://"):
        return {"missing": False}
    rule = run_date.parse(body["run_date"])
    with run_date.bound(rule, body["date"]):
        wanted = files.pattern_for(root, path)
    if files.matches(wanted, root):
        return {"missing": False}

    def any_day(found):
        widths = {"Y": 4, "y": 2, "m": 2, "d": 2, "j": 3}
        return re.sub(
            r"%(.)",
            lambda m: "[0-9]" * widths[m[1]] if m[1] in widths else "*",
            found[1] or "%Y-%m-%d",
        )

    others = files.matches(root / run_date.PATH.sub(any_day, path), root)
    names = sorted((p.name for p in others), reverse=True)
    return {"missing": True, "name": wanted.name, "others": names[:3]}


def form_of(body):
    """The rule in a request. A reply sent back holds more than the rule."""
    value = body["run_date"]
    if isinstance(value, dict):
        return {k: v for k, v in value.items() if k not in ("date", "previous")}
    return value


def rule_of(text, body):
    """The run_date of the editor's job: what its form holds, else the file's."""
    if "run_date" in body:
        value = form_of(body)
    else:
        try:
            value = parse(text).get("run_date")
        except ValueError:
            return None
    if value is None:
        return None
    return run_date.parse(value)


def dated(rule, body):
    """Bind the date the editor chose, or today's."""
    return run_date.bound(rule, body.get("date"))


def registered_rule(root, path, body):
    """The rule for an action which names its job by ID or by the open file."""
    job = body.get("job")
    text = "{}"
    try:
        if isinstance(job, str):
            text = jobs.lookup(root, jobs.identifier(job))["version"]
        elif path and job is None and path.is_file():
            text = path.read_text()
    except (OSError, ValueError):
        pass
    return rule_of(text, body)


def request(path, action, body, root=None, name=None, *, observed=None):
    root = root or path.parent
    if action.startswith("draft_"):
        return drafts.request(root, action, body)
    if action == "busy":
        return {"busy": memory.busy()}
    if action == "snapshot_rows":
        name = storage.name(body["table"])
        pin = int(body["snapshot"])
        with memory.monitor(root):
            memory.step(name)
            table = preview.readonly(root).load_table(name)
            if not any(s.snapshot_id == pin for s in storage.published(table)):
                raise ValueError("Unknown snapshot")
            sample = memory.scan(table.scan(snapshot_id=pin, limit=10))
            memory.check(sample.nbytes * 4)
            rows = sample.to_pylist()
            memory.check()
            return {"rows": rows, "types": {f.name: str(f.type) for f in sample.schema}}
    if action == "tables":
        from . import catalog_browse

        return catalog_browse.tables(root)
    if action == "table_name":
        storage.name(body["name"])
        return {}
    if action == "table":
        from . import catalog_browse

        return catalog_browse.table(root, body["name"])
    if action == "incoming":
        from . import catalog_browse

        base = root
        job = body.get("job")
        if isinstance(job, str):
            base = Path(jobs.lookup(root, jobs.identifier(job))["path"]).parent
        elif isinstance(job, dict):
            filename = job["filename"]
            if Path(filename).name != filename:
                raise ValueError(strings("en")["jobTaken"])
        elif path:
            base = path.parent
        with dated(registered_rule(root, path, body), body):
            return catalog_browse.incoming(
                root, base, body["doc"]["steps"], body["target"]
            )
    if action == "suggest":
        return {"filename": project_files.available(root, body["name"])}
    if action == "schema":
        from .catalog_browse import guarded
        from .source_schema import describe

        rule = registered_rule(root, path, body)
        with connections.project(root), dated(rule, body):
            return guarded(
                root,
                body["steps"],
                lambda: describe(root, body["steps"], body["key"], observed),
            )
    if action == "conditions":
        from . import conditions

        return {"rows": conditions.parse(str(body["sql"]), dict(body["types"]))}
    if action == "dated_file":
        return dated_file(root, body)
    if action == "paths":
        return project_files.suggestions(root, body.get("prefix", ""))
    if action == "browse":
        return browse.listing(
            root, *(str(body.get(k, "")) for k in ("folder", "path", "query"))
        )
    if action == "files":
        return project_listing(root, str(body.get("query", "")))
    if action == "register":
        filename = body["filename"]
        if not project_files.candidate(root, filename):
            raise Changed()
        file = root / filename
        key = project_files.job_id(file)
        data = content(file)
        if data is None or digest(data) != body.get("revision"):
            raise Changed()

        def register_only(prior):
            if (
                jobs.applied(prior) != body.get("applied", "missing")
                or file.is_symlink()
                or content(file) != data
            ):
                raise Changed("stateChanged")

        jobs.apply(root, file, key, data.decode(), commit_editor=register_only)
        return {"ok": True, "job": key, "revision": jobs.applied(jobs.lookup(root, key))}
    run_id = body.get("run_id")
    if action == "run" and body.get("resume") is True and not run_id:
        raise ValueError("Resume requires the original run ID")
    if action in ("run", "start") and run_id is not None:
        if not isinstance(run_id, str) or not re.fullmatch("[0-9a-f]{32}", run_id):
            raise ValueError(strings("en")["invalidRunId"])
    choice = body.get("job")
    fresh = False
    if isinstance(choice, dict):
        filename = choice["filename"]
        fresh = choice.get("fresh")
        if fresh:
            suggestion = project_files.available(root, filename)
            if suggestion != filename:
                if action == "revision":
                    return {"suggestion": suggestion}
                raise ValueError(strings("en")["jobTaken"])
        elif not project_files.candidate(root, filename):
            raise Changed()
        path = root / filename
    elif choice is not None:
        jobs.identifier(choice)
        path = None
    if action == "connections":
        return connections.handle(root, body, editor=True)
    if action == "parallel":
        return memory.parallel(
            root,
            save="value" in body,
            value=body.get("value"),
            expected=body.get("revision", "") if "value" in body else None,
        )
    if action == "memory":
        settings = memory.settings(
            root,
            save="value" in body,
            value=body.get("value"),
            expected=body.get("revision", "") if "value" in body else None,
        )
        if settings["saved"] != "auto":
            size = memory.parse(settings["saved"], settings["total_bytes"])
            settings["saved_bytes"] = size
        return settings
    if action == "search":
        from .vectors import search

        return {"hits": search(storage.catalog(root), body["table"], body["query"])}
    if action == "append-risk" and body.get("registered"):
        item = jobs.lookup(root, body["job"])
        if jobs.applied(item) != body.get("revision"):
            raise Changed("stateChanged")
        document = compile_graph(parse(item["version"]))
        with dated(document["run_date"], body):
            return files.append_risk(
                document["steps"],
                Path(item["path"]).parent,
                preview.readonly(root),
            )
    if action == "list":
        return editor_listing(root)
    if action in ("delete", "start") and not body.get("revision"):
        raise Changed("stateChanged")
    if action == "delete":
        jobs.delete(root, body["job"], expected=body["revision"])
        return editor_listing(root)
    if action == "start":
        run = jobs.run(
            root,
            body["job"],
            run_id=run_id,
            expected=body["revision"],
            date=body.get("date"),
        )
        return {
            **editor_listing(root),
            "skipped_downstream": run.get("skipped_downstream", {}),
        }
    if not path:
        name = body["job"]
        path = (
            versions.lookup(root, name)[1]
            if action in ("verify", "lineage", "append-risk")
            else Path(jobs.lookup(root, name)["path"])
        )
    if action in (
        "open",
        "revision",
        "run",
        "save",
        "verify",
        "lineage",
        "rollback",
        "append-risk",
        "validate-insert",
        "step_input",
        "step",
    ):
        registered = {}
        if state_path(root, "jobs.db").exists():
            with jobs.database(root) as db:
                registered = jobs.definitions(db)
        name = name or next(
            (k for k, v in registered.items() if v["path"] == str(path.resolve())),
            project_files.job_id(path),
        )
        if name in registered and registered[name]["path"] != str(path.resolve()):
            if fresh or not moved_draft(root, path, registered[name]):
                raise ValueError(strings("en")["jobTaken"])
            registered[name] = dict(registered[name], path=str(path.resolve()))
        data, token = snapshot(root, path, name, registered.get(name))
        if fresh and data is not None:
            raise ValueError(strings("en")["jobTaken"])
        if action == "revision":
            answer = {
                "revision": token,
                "missing": data is None,
                "draft_path": drafts.location(root, path),
                "run_date": None,
            }
            try:
                rule = rule_of(data.decode() if data is not None else "{}", body)
            except ValueError:
                rule = None
            if rule:
                answer["run_date"] = jobs.date_info(root, name, rule, body.get("date"))
            return answer
        if action != "open" and body.get("revision") != token:
            raise Changed()
        text = data.decode() if data is not None else "{}"
        if fresh:
            text = "name: " + json.dumps(path.stem, ensure_ascii=False) + "\n"
    if action == "validate-insert":
        from .source_schema import describe

        steps = body["steps"]
        compile_graph(parse(render(text, steps)))
        with dated(rule_of(text, body), body):
            info = describe(root, steps, body["key"], observed)
        if info.get("error"):
            return {"error": info["error"]}
        return {"ok": True}
    if action in ("step_input", "step"):
        from . import step_action, step_input

        module = step_input if action == "step_input" else step_action
        rule = rule_of(text, body)
        with dated(rule, body):
            answer = module.request(root, path.parent, body, observed)
        if rule:
            answer["run_date"] = jobs.date_info(root, name, rule, body.get("date"))
        return answer
    if action == "lineage":
        from .lineage import editor

        with dated(rule_of(text, body), body):
            return editor(root, path, body["steps"], observed=observed, text=text)
    if action in ("verify", "append-risk"):
        rule = rule_of(text, body)
        raw = parse(
            text
            if body.get("unchanged") and rule == rule_of(text, {})
            else render(text, body["steps"], rule)
        )
        if action == "append-risk":
            with dated(rule, body):
                return files.append_risk(
                    compile_graph(raw)["steps"],
                    path.parent,
                    preview.readonly(root),
                )
        if observed is not None:
            observed.clear()
        report = preview.verify(
            compile_graph(raw),
            path.parent,
            root,
            date=body.get("date"),
            observations=observed,
            key=[k.strip() for k in body["key"].split(",")]
            if body.get("key")
            else None,
            tolerance=float(body.get("tolerance") or 0),
            against=body.get("against"),
        )
        report["run_date"] = (
            jobs.date_info(root, name, rule, report.get("run_date")) if rule else None
        )
        if not report["ok"]:
            # The same check Run makes before it appends files again.
            with suppress(Exception), dated(rule, body):
                report["repeated_appends"] = files.append_risk(
                    compile_graph(raw)["steps"], path.parent, preview.readonly(root)
                )["repeated_appends"]
        report["results"] = report.pop("steps")
        for key, step in body["steps"].items():
            if step["type"] == "load":
                report["results"][key] = report["targets"].get(step["table"], {})
        # A dependency failure already has a diagnosis on its own step.
        downstream = set()
        for value in report["results"].values():
            if re.search(r": Input .+ failed$", value.get("error") or ""):
                downstream.add(value.pop("error"))
                value["status"] = "blocked"
        if downstream:
            report["errors"] = [
                e for e in report["errors"] if e not in downstream
            ] or report["errors"]
        # As in Run, the check card fails and its table waits on it. A table
        # whose rules have no card of their own keeps the failure.
        for key, step in body["steps"].items():
            table = report["results"].get(key, {})
            gate = step["inputs"][0] if step["type"] == "load" else None
            if body["steps"].get(gate, {}).get("type") != "check" or all(
                check["ok"] for check in table.get("checks", [])
            ):
                continue
            report["results"][gate] = {
                **report["results"][gate],
                "status": "failed",
                "checks": table["checks"],
                "failure_code": table["failure_code"],
                # Without the table's place in the file, the card names the rule.
                "error": table["error"].partition(": ")[2],
            }
            report["results"][key] = {
                **{k: v for k, v in table.items() if k != "error"},
                "status": "blocked",
                "blocked_by": gate,
            }
        report["steps"] = body["steps"]
        return report
    name = name or jobs.file_id(root, path)
    if name == path.stem:
        name = project_files.job_id(path)
    if action == "progress":
        run = next(iter(jobs.logs(root, name, latest=True)), None)
        if not run:
            return {"run": None, "same_version": False, "run_date": None}
        ran_revision = run.pop("revision")
        try:
            text = path.read_text()
            same = ran_revision == jobs.revision(text)
            if same and "steps" in body:
                edited = render(text, body["steps"])
                same = same_value(
                    compile_graph(parse(edited))["steps"],
                    compile_graph(parse(text))["steps"],
                )
        except Exception:
            same = False  # A partially edited document cannot safely receive counts.
        try:
            rule = rule_of(path.read_text(), body)
        except (OSError, ValueError):
            rule = None
        chosen = run.get("run_date") or body.get("date")
        return {
            "run": run,
            "same_version": same,
            "run_date": jobs.date_info(root, name, rule, chosen) if rule else None,
        }
    if action == "past":
        detail = jobs.logs(root, name, body["run_id"], editor_path=path)
        return detail
    if action not in ("open", "run", "save", "rollback"):
        raise ValueError("Unknown action")
    try:
        raw = parse(text)
    except ValueError:
        if action != "save" or not body.get("replace"):
            raise
        text = "{}"
        raw = parse(text)
    remap = {}
    if action in ("run", "save"):
        submitted = body["steps"]
        form = form_of(body) if "run_date" in body else pipeline.KEEP
        if not body.get("unchanged"):
            text = render(text, submitted, form)
        elif "run_date" in body and rule_of(text, {}) != rule_of(text, body):
            text = render(text, compile_graph(parse(text), editor=True)["steps"], form)
        raw = parse(text)
        saved = compile_graph(raw, editor=True)["steps"]
        for k, s in submitted.items():
            if s["type"] == "load":
                dest = next(
                    key
                    for key, v in saved.items()
                    if v.get("table") == s["table"] and v["type"] == "load"
                )
                remap[k] = dest
                remap[s["inputs"][0]] = saved[dest]["inputs"][0]

        cleanup = {}

        def commit_editor(prior):
            nonlocal token, failure_token, cleanup
            # Validation can take time. Serialize draft writes only for the
            # actual save and through the successful registration commit.
            if action == "save" and body.get("draft") is not None:
                cleanup = stack.enter_context(
                    drafts.saving(
                        root,
                        body["draft"],
                        path,
                        token,
                        body.get("replace") is True,
                        fresh=fresh,
                    )
                )

            def check():
                current = prior
                if prior and prior["path"] != str(path.resolve()):
                    if not moved_draft(root, path, prior):
                        raise Changed()
                    current = dict(prior, path=str(path.resolve()))
                if snapshot(root, path, name, current)[1] != token:
                    raise Changed()

            if fresh:
                check()
                try:
                    with path.open("x") as out:
                        out.write(text)
                except FileExistsError:
                    raise ValueError(strings("en")["jobTaken"]) from None
            elif data != text.encode():
                atomic(path, text, before_replace=check)
            else:
                check()
            if not body.get("unchanged"):
                positions(
                    path, {remap.get(k, k): v for k, v in submitted.items()}, True
                )
            written = content(path)
            layout = content(layout_file(path))
            if written != text.encode():
                raise Changed()
            # Both tokens describe exactly the file we saved, even if it is
            # edited again while the job runs. Only the registry may differ.
            token = editor_token(root, path, name, written, layout, applied)
            failure_token = editor_token(
                root, path, name, written, layout, prior or applied
            )

        failure_token = None
        applied = dict(id=name, path=str(path.resolve()), version=text)
        prior = registered.get(name)
        candidate = applied if prior and prior != applied else None
        try:
            with ExitStack() as stack:
                jobs.apply(
                    root,
                    path,
                    name,
                    text,
                    validate=action != "run",
                    date=body.get("date") if action == "save" else None,
                    commit_editor=commit_editor,
                    defer_update=action == "run",
                )
        except drafts.Error as exc:
            return exc.result
    doc = compile_graph(raw)
    steps = compile_graph(raw, editor=True)["steps"]
    positions(path, steps)
    connection_kinds = {
        k: v["kind"]
        for k, v in connections.config(root)["items"].items()
        if v["kind"] in connections.DB
    }
    rule = doc["run_date"]
    response = {
        "run_date": None,
        "revision": token,
        "draft_path": drafts.location(root, path),
        **(cleanup if action == "save" else {}),
        "missing": action == "open" and data is None,
        "steps": steps,
        "file": doc["name"] or path.name,
        "remap": remap,
        "results": {},
        "connections": sorted(set(database.connections()) | set(connection_kinds)),
        "connection_kinds": connection_kinds,
        "catalog": connections.catalog(root),
    }
    run = None
    if action == "run":
        # A history read is optional. Without evidence of an unchanged main,
        # the UI reports just the step failure.
        try:
            before = {
                k: s["id"]
                for k, snapshots in history(root, steps).items()
                for s in snapshots
                if s["current"]
            }
        except Exception:
            before = {}
        try:
            run = jobs.run(
                root,
                name,
                run_id=run_id,
                results=response["results"],
                expected=jobs.applied(prior or applied),
                candidate=candidate,
                resume=body.get("resume") is True,
                date=body.get("date"),
                transform_only=body.get("transform_only") is True,
            )
            response["memory"] = run.get("memory")
            response["skipped_downstream"] = run.get("skipped_downstream", {})
        except Exception as exc:
            response["revision"] = failure_token
            response["error"] = str(exc)
            if body.get("resume") and str(exc).startswith(
                "Cannot verify the original job file"
            ):
                response["resume_refusal"] = "legacy_file"
            if body.get("resume") and str(exc) in {
                "source_changed",
                "newer_run",
                "upstream_changed",
                "kept_data_missing",
                "expired",
                "not_kept",
            }:
                # Preserve the rejection code before localizing the diagnostic.
                response["resume_refusal"] = str(exc)
            if body.get("resume") and str(exc).endswith(run_date.ZONE_CHANGED):
                response["resume_refusal"] = "timezone_changed"
            response["memory"] = getattr(exc, "memory", None)
    elif action == "rollback":
        step = steps[body["key"]]
        if step["type"] != "load" or step["table"] != body["table"]:
            raise ValueError("Target changed")
        storage.rollback(storage.catalog(root), step["table"], int(body["snapshot"]))
    elif action != "save" and action != "open":
        raise ValueError("Unknown action")
    for k, s in steps.items():
        if not re.fullmatch("[a-z_][a-z_0-9]*", k):
            raise ValueError("Invalid step id")
        if s.get("snapshot") is not None:
            s["snapshot"] = str(s["snapshot"])
    try:
        response["history"] = history(root, steps)
    except Exception as exc:
        # A failed history refresh must not hide a completed publication.
        response["history"] = {}
        response["history_error"] = diagnostic(str(exc))
    # Associate a staged sample only with the snapshot published by this run.
    # A concurrent writer may already have moved the current snapshot.
    days = jobs.run_days(
        root,
        {s.get("run_id") for found in response["history"].values() for s in found},
    )
    for key, snapshots in response["history"].items():
        for snap in snapshots:
            run_id = snap.pop("run_id", None)
            if run_id in days:
                snap["run_date"] = days[run_id]
            if run_id and run and run_id == run["run_id"] and snap["current"]:
                response["results"][key]["sample_snapshot"] = snap["id"]
    if action == "run" and "error" in response:
        response["failure"] = failure_context(
            steps, response["results"], response["error"], before, response["history"]
        )
    response["runs"] = jobs.logs(root, name, editor_steps=steps, editor_path=path)
    if response["runs"]:
        latest = response["runs"][0]
        if response.get("resume_refusal") == "source_changed" and latest["resume"][
            "reason"
        ] in ("legacy_file", "different_file"):
            response["resume_refusal"] = latest["resume"]["reason"]
    if response["runs"] and action in ("open", "run"):
        last_run = response["runs"][0]
        response.update(
            {
                field: last_run[field]
                for field in ("tables_loaded", "tables_total", "resume", "status")
            }
        )
    if rule:
        # A run reports its own date, which a resume took from the failed run.
        used = body.get("date")
        if action == "run" and response["runs"]:
            used = response["runs"][0].get("run_date", used)
        response["run_date"] = jobs.date_info(root, name, rule, used)
    counts_revision = jobs.revision(text)
    if response["runs"] and (
        action == "open"
        or (
            response.get("resume_refusal")
            and response["runs"][0]["run_id"] == body.get("run_id")
        )
    ):
        # A refused resume started no steps. Keep the original run visible.
        # Read the revision and counts from the same run, including pre-v3
        # records for which the YAML revision was never recorded.
        last = jobs.logs(root, name, response["runs"][0]["run_id"], latest=True)
        if last["status"] != "running":
            counts_revision = last["revision"]
            response["results"] = last["steps"]
    if action in ("open", "run") and not response.get("error"):
        targets = {
            k: s.get("name", s["table"])
            for k, s in steps.items()
            if s["type"] == "load"
        }
        if targets and all(
            response["results"]
            .get(k, {})
            .get("outcome", response["results"].get(k, {}).get("status"))
            == "no_new_files"
            for k in targets
        ):
            response["no_new_files"] = True
            response["last_load"] = jobs.last_load(root, name, targets)
            if response["last_load"]:
                counts_revision = response["last_load"].pop("revision")
    if counts_revision is None:
        applied_text = registered.get(name, {}).get("version")
        response["counts_version"] = (
            "earlier"
            if applied_text is not None and applied_text != text
            else "unknown"
        )
    elif counts_revision != jobs.revision(text):
        response["counts_version"] = "earlier"
    return response


def download(body, root, output):
    from .export import write

    if set(body) != {"table", "snapshot", "format"} or body["format"] not in (
        "csv",
        "parquet",
        "excel",
    ):
        raise ValueError("Invalid export options")
    name = storage.name(body["table"])
    ext = ".parquet" if body["format"] == "parquet" else ".csv"
    write(root, name, output, ext, body["snapshot"], excel=body["format"] == "excel")
    filename = re.sub(r"[^A-Za-z0-9_.]", "_", name)[:150] + ext
    return filename, output.tell()


def browser_result(result):
    # Rule literals are editable. Preserve both their type (1.0 vs 1) and
    # their exact digits across JSON, including drafts and undo snapshots.
    if isinstance(result, dict) and isinstance(result.get("steps"), dict):
        for step in result["steps"].values():
            if isinstance(step, dict):
                map_rule_numbers(
                    step,
                    lambda v: (
                        {"number": str(v)}
                        if isinstance(v, float) or unsafe_integer(v)
                        else v
                    ),
                )
    return clean(result, browser=True)


def unsafe_integer(value):
    return isinstance(value, int) and abs(value) >= 2**53


# Fields that carry an exception's own words.
ERROR_FIELDS = {
    "error",
    "errors",
    "failure",
    "failure_reason",
    "history_error",
    "short_error",
    "warning",
}


def redacted(value):
    if isinstance(value, str):
        return diagnostic(value)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return [diagnostic(v) for v in value]
    return None


def clean(value, *, browser=False):
    if browser and unsafe_integer(value):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {
            k: redacted(v)
            if k in ERROR_FIELDS and redacted(v) is not None
            else str(v)
            if k == "snapshot" and type(v) is int and "raw_status" in value
            else clean(v, browser=browser)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [clean(v, browser=browser) for v in value]
    return value


class Server(ThreadingHTTPServer):
    # Five waiting connections, the default, reset the others of a burst.
    request_queue_size = 64

    def server_bind(self):
        # HTTPServer also looks up the name of this address, which nothing here
        # uses. On some Macs that takes so long that the editor seems not to start.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def import_modules():
    """Import what requests import lazily, before two of them can do it at once.

    Threads which meet inside an import cycle see a module which is half made,
    such as ``catalog_browse`` without ``guarded``.
    """
    for module in pkgutil.iter_modules([str(Path(__file__).parent)]):
        if module.name != "__main__":
            importlib.import_module(f"{__package__}.{module.name}")


def serve(path, port, root, lang=None, *, publish_port=None):
    # Only retain a validated column label for this UI session. Persistent
    # history contains categories, never the query or database exception.
    column_labels = {}
    import_modules()
    default_lang = language(lang)
    bind = "127.0.0.1"
    if publish_port is not None:
        if not 1 <= publish_port <= 65535:
            raise ValueError(strings("en")["badPublish"])
        bind = "0.0.0.0"
        print(strings(default_lang)["publishWarning"], file=sys.stderr, flush=True)
    override = memory.current_override()
    if path and path.suffix.lower() not in {".yaml", ".yml"}:
        raise ValueError("Expected a .yaml or .yml file")
    operation = Lock()
    observed = {}
    admission = Lock()
    pending = set()
    waiting = set()

    def job_name(body):
        choice = body.get("job")
        if isinstance(choice, str):
            return jobs.identifier(choice)
        file = path
        if isinstance(choice, dict):
            filename = choice["filename"]
            if Path(filename).name != filename:
                raise ValueError(strings("en")["jobTaken"])
            file = root / filename
        if file is None:
            raise ValueError(strings("en")["jobTaken"])
        name = jobs.file_id(root, file)
        return project_files.job_id(file) if name == file.stem else name

    @contextmanager
    def operation_for(route, body):
        if route in (
            "/draft_get",
            "/draft_put",
            "/draft_drop",
            "/draft_list",
            "/progress",
            "/list",
            # The jobs table shows nothing until it has this, even mid-run.
            "/files",
            "/open",
            "/past",
            "/revision",
            "/append-risk",
            "/conditions",
            "/dated_file",
            "/step",
            "/step_input",
            "/busy",
            "/tables",
            "/table",
            "/table_name",
            "/browse",
        ):
            yield
            return
        if route not in ("/run", "/start"):
            with operation:
                yield
            return

        # Reserve before joining the operation queue, including the interval
        # between editor apply and execution. Never hold a queued job's file
        # lock here: the active run may need it for a downstream step.
        name = job_name(body)
        with admission:
            if name in pending:
                raise jobs.AlreadyRunning(name)
            with jobs.lock(root, name):
                pending.add(name)
            acquired = operation.acquire(blocking=False)
            if not acquired:
                waiting.add(name)
        try:
            if not acquired:
                acquired = operation.acquire()
                with admission:
                    waiting.discard(name)
            yield
        finally:
            with admission:
                pending.discard(name)
                waiting.discard(name)
                if acquired:
                    operation.release()

    class Handler(BaseHTTPRequestHandler):
        timeout = 15

        def handle(self):
            try:
                super().handle()
            except (BrokenPipeError, ConnectionResetError):
                # A tab can leave while headers or a body are still being sent.
                self.close_connection = True

        def log_message(self, format, *args):
            # Request URLs may contain private job names and query strings.
            pass

        def valid_host(self):
            return self.headers.get_all("Host") == [browser_host]

        def reply(self, data, mime, nonce=None, status=200, cache="no-store"):
            self.send_response(status)
            if nonce:
                self.send_header(
                    "Content-Security-Policy",
                    f"default-src 'none'; script-src 'nonce-{nonce}'; "
                    "style-src 'unsafe-inline'; connect-src 'self'; img-src 'self'; "
                    "font-src 'self'; base-uri 'none'; "
                    "form-action 'none'; frame-ancestors 'none'",
                )
            charset = "" if mime.startswith("font/") else "; charset=utf-8"
            self.send_header("Content-Type", mime + charset)
            self.send_header("Cache-Control", cache)
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def language(self):
            from http.cookies import SimpleCookie

            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            if "lang" in cookie and cookie["lang"].value in ("en", "ko"):
                return cookie["lang"].value
            return default_lang

        def do_GET(self):
            if not self.valid_host():
                return self.send_error(403)
            route = self.path.partition("?")[0]
            if route == "/icebrewer.svg":
                return self.reply(
                    Path(__file__).with_name("icebrewer.svg").read_bytes(),
                    "image/svg+xml",
                )
            # Exact names only, so a request cannot choose a path on disk.
            if route in FONTS:
                return self.reply(
                    Path(__file__).parent.joinpath(route[1:]).read_bytes(),
                    "font/woff2",
                    # The pages name the font release in the URL (?v=).
                    cache="public, max-age=31536000, immutable",
                )
            if route not in ("/", "/connections", "/jobs"):
                return self.send_error(404)
            page = (
                Path(__file__)
                .with_name(
                    "connections.html"
                    if route == "/connections"
                    else "jobs.html"
                    if route == "/jobs"
                    or (
                        not path
                        and "?job=" not in self.path
                        and "?file=" not in self.path
                        and "?draft=" not in self.path
                    )
                    else "index.html"
                )
                .read_text()
            )
            for asset in FRAGMENTS:
                marker = f"<!-- {asset} -->"
                if marker in page:
                    page = page.replace(
                        marker, Path(__file__).with_name(asset).read_text()
                    )
            if "<!-- lineage -->" in page:
                page = page.replace(
                    "<!-- lineage -->",
                    Path(__file__).with_name("lineage.html").read_text(),
                )
            lang = self.language()
            labels = dict(
                strings(lang), lang=lang, nextLang="en" if lang == "ko" else "ko"
            )
            other = strings(labels["nextLang"])
            # Escaped, so that an English page holds no Korean text.
            labels["otherNames"] = json.dumps(
                {kind: other[key] for kind, key in DEFAULT_NAMES.items()}
            )
            if "<!-- header -->" in page:
                header = Path(__file__).with_name("header.html").read_text()
                current = "/connections" if route == "/connections" else "/jobs"
                link = f'href="{current}"'
                header = header.replace(f"<a {link}", f'<a {link} aria-current="page"')
                page = page.replace("<!-- header -->", header)
            nonce = secrets.token_urlsafe(24)
            page = page.replace("<script>", f'<script nonce="{nonce}">')
            self.reply(
                re.sub(r"@@(\w+)@@", lambda m: labels[m[1]], page).encode(),
                "text/html",
                nonce,
            )

        def do_POST(self):
            if (
                not self.valid_host()
                or self.headers.get_all("Origin") != ["http://" + browser_host]
                or self.headers.get_content_type() != "application/json"
            ):
                return self.send_error(403)
            try:
                body = read_body(self.headers, self.rfile)
            except OverflowError:
                return self.reply(
                    b'{"error":"Request too large"}', "application/json", status=413
                )
            except (ValueError, RecursionError, TimeoutError):
                return self.reply(
                    b'{"error":"Invalid JSON request"}', "application/json", status=400
                )
            try:
                with (
                    operation_for(self.path, body),
                    notify.localized(self.language()),
                    memory.override(override),
                ):
                    if self.path == "/export":
                        with TemporaryFile() as output:
                            filename, length = download(body, root, output)
                            output.seek(0)
                            try:
                                self.send_response(200)
                                self.send_header(
                                    "Content-Type", "application/octet-stream"
                                )
                                self.send_header(
                                    "Content-Disposition",
                                    f'attachment; filename="{filename}"',
                                )
                                self.send_header("X-Content-Type-Options", "nosniff")
                                self.send_header("Cache-Control", "no-store")
                                self.send_header("Content-Length", str(length))
                                self.end_headers()
                                while chunk := output.read(65536):
                                    self.wfile.write(chunk)
                            except OSError:
                                # The browser may close the tab after requesting the file.
                                self.close_connection = True
                        return
                    if self.path in ("/run", "/open"):
                        observed.clear()
                    result = request(path, self.path[1:], body, root, observed=observed)
                    if self.path in ("/progress", "/list"):
                        with admission:
                            queued = waiting.copy()
                        if self.path == "/list":
                            for item in result["jobs"]:
                                if not item.get("draft_only"):
                                    item["waiting"] = item["id"] in queued
                        elif queued and job_name(body) in queued:
                            result["waiting"] = True
            except jobs.AlreadyRunning:
                result = {
                    "already_running": self.path in ("/run", "/start"),
                    "error": strings("en")["jobRunning"],
                }
            except Changed as exc:
                result = {"error": strings(self.language())[exc.key], "conflict": True}
            except DuplicateKey as exc:
                result = {"error": str(exc), "duplicate": exc.key, "line": exc.line}
            except Exception as exc:
                result = {
                    "error": connections.safe_error(exc)
                    if self.path == "/connections"
                    else str(exc)
                }
            if result.get("error") in drafts.ERROR_CODES or self.path == "/draft_get":
                # Editor-localized codes and opaque typed input must round-trip.
                return self.reply(json.dumps(result).encode(), "application/json")
            lang = self.language()
            if result.get("skipped_downstream"):
                result["skip_notes"] = [
                    strings(lang)[
                        "skippedRemoved" if reason == "removed" else "skippedParents"
                    ].format(job=job)
                    for job, reason in result["skipped_downstream"].items()
                ]
            if self.path == "/run" and result.get("runs"):
                last = result["runs"][0]
                for key, step in result.get("results", {}).items():
                    error = step.get("error") or ""
                    if jobs.safe_error(error) == "Unknown column":
                        label = short_failure(error, "en")
                        with admission:
                            if len(column_labels) >= 128:
                                column_labels.pop(next(iter(column_labels)))
                            column_labels[(last["run_id"], last["started"], key)] = (
                                label
                            )
            for job in [*result.get("jobs", []), *result.get("fileInfo", {}).values()]:
                for key, step in (job.get("last") or {}).get("steps", {}).items():
                    if step.get("status") == "failed" and step.get("error"):
                        reason = step["error"]
                        if reason == "Unknown column":
                            last = job["last"]
                            reason = column_labels.get(
                                (last["run_id"], last["started"], key), reason
                            )
                        job["failure_reason"] = list_failure(reason, lang)
                        break
            for item in (result.get("run") or {}).get("steps", {}).values():
                if item.get("error"):
                    item["short_error"] = short_failure(item["error"], lang)
                    item["error"] = translate_error(item["error"], lang)
            for key, item in result.get("results", {}).items():
                if item.get("error") == "Unknown column" and result.get("runs"):
                    last = result["runs"][0]
                    item["error"] = column_labels.get(
                        (last["run_id"], last["started"], key), item["error"]
                    )
                if item.get("error"):
                    item["short_error"] = short_failure(item["error"], lang)
            sent = body.get("steps") if isinstance(body, dict) else None
            names = {
                key: step["name"]
                for key, step in (sent or {}).items()
                if isinstance(step, dict) and step.get("name")
            }
            for item in [result, *result.get("results", {}).values()]:
                if item.get("error"):
                    item["error"] = translate_error(item["error"], lang, names)
            if self.path == "/connections" and result.get("failure"):
                result["failure"] = translate_error(result["failure"], lang)
            if self.path == "/verify":
                for item in result.get("targets", {}).values():
                    item.update(display_types(item))
                    item["summary"] = blocks(item, lang)
            if self.path == "/past":
                for item in result.get("steps", {}).values():
                    if item.get("error"):
                        item["error"] = translate_error(item["error"], lang)
            if "errors" in result:
                result["errors"] = [translate_error(e, lang) for e in result["errors"]]
            self.reply(
                json.dumps(browser_result(result), default=str).encode(),
                "application/json",
            )

    with Server((bind, port), Handler) as server:
        browser_port = publish_port or server.server_port
        browser_host = (
            "127.0.0.1" if publish_port == 80 else f"127.0.0.1:{browser_port}"
        )
        print(f"http://{browser_host}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return
