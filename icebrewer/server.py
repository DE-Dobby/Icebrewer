import atexit
import base64
import hashlib
import html
import importlib
import json
import logging
import math
import os
import pkgutil
import re
import secrets
import signal
import socket
import socketserver
import sqlite3
import sys
import threading
import time
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from decimal import Decimal
from contextlib import ExitStack, contextmanager, nullcontext, suppress
from contextvars import copy_context
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryFile
from threading import Event, Lock, Thread
from urllib.parse import parse_qs, parse_qsl, urlsplit

from .arrow_values import readable
from . import (
    access,
    ai_job,
    ai_line,
    job_ai,
    calculation,
    browse,
    budget,
    care_api,
    care_keep,
    chains,
    chosen as parts_chosen,
    connections,
    database,
    day_history,
    drafts,
    job_diff,
    files,
    history_api,
    hold as holding,
    hold_api,
    job_history,
    jobs,
    last_good,
    memory,
    night_server,
    notify,
    own_files,
    overview,
    preview,
    python_assist,
    db_tables,
    python_step,
    project_files,
    range_server,
    project_notify,
    schedule_api,
    signin,
    reasons,
    resume as recovery,
    run_date,
    snapshots,
    start,
    storage,
    turns,
    versions,
    worker,
)
from .comparison_view import blocks, display_types
from .i18n import (
    cannot_resume,
    SKIPPED,
    held_because,
    stopped_said,
    language,
    strings,
    translate_error,
)
from .integrity import Written, written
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
from .state import Changed, StoreError, content, digest, state_path, utf8_text

MAX_BODY = drafts.LIMIT
PATIENCE = 20  # Seconds which a run may keep the request that started it.
LOST = object()
FONTS = frozenset(
    [f"/fonts/Pretendard-{w}.subset.woff2" for w in ("Regular", "Medium", "SemiBold", "Bold")]
    + [f"/fonts/IBMPlexMono-{w}.woff2" for w in ("Regular", "Medium")]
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
FRAGMENTS = ("fonts.html", "stations.svg")
# The parts of a page which it fetches when first needed.
# The requests of the screens which run code of a project, or preview it.
ASKS_PYTHON = (
    "/run",
    "/start",
    "/flow",
    "/range_start",
    "/run_all",
    "/resume_all",
    "/resume_run",
)
PARTS = {
    f"/part/{name}.js": name
    for name in (
        "editor-ai",
        "editor-code",
        "editor-dialogs",
        "editor-files",
        "editor-history",
        "editor-preview",
        "editor-yaml",
        "jobs-more",
        "python-ask",
        "schedule",
    )
}


def build_mark():
    """Which build the pages and their parts are of."""
    built = Path(__file__).with_name("web")
    found = hashlib.sha256()
    for file in sorted([*built.glob("*.js"), *built.glob("*.css")]):
        found.update(file.read_bytes())
    return found.hexdigest()[:12]


def inline_bundle(page, name, sentences, nonce):
    """Put a page's built script and style into it, where the policy allows them."""
    sentences = job_ai.words(sentences)
    built = Path(__file__).with_name("web")
    css = (built / f"{name}.css").read_text(encoding="utf-8")
    js = (built / f"{name}.js").read_text(encoding="utf-8")
    # Only the sentences whose key stands in the script, in quotes of any kind.
    named = set(re.findall(r"""(?<=["'`])\w+(?=["'`])""", js))
    used = {key: text for key, text in sentences.items() if key in named}
    # A block of data, which the browser does not run. "<" must not end it early.
    data = json.dumps(used, ensure_ascii=False, separators=(",", ":"))
    data = data.replace("<", "\\u003c")
    return page.replace(f"<!-- {name}.css -->", f"<style>\n{css}</style>").replace(
        f"<!-- {name}.js -->",
        f'<meta name="icebrewer-build" content="{build_mark()}">\n'
        # What the scripts read to show the screens of the job AI.
        + ('<meta name="icebrewer-job-ai">\n' if job_ai.on() else "")
        +
        f'<script type="application/json" id="i18n">{data}</script>\n'
        f'<script nonce="{nonce}">\n{js}</script>',
    )


def page_part(name, sentences):
    """A part of a page which it fetches when first needed: the style, the
    sentences its script names, and the script.

    After an update of the program an open page may ask for a part which was
    built for another page. That part does nothing but say so."""
    sentences = job_ai.words(sentences)
    built = Path(__file__).with_name("web")
    style = built / f"{name}.css"  # A part without one has its styles in the page.
    css = style.read_text(encoding="utf-8") if style.exists() else ""
    js = (built / f"{name}.js").read_text(encoding="utf-8")
    named = set(re.findall(r"""(?<=["'`])\w+(?=["'`])""", js))
    used = {key: text for key, text in sentences.items() if key in named}
    return (
        "if (document.querySelector('meta[name=icebrewer-build]')?.content !== "
        f"'{build_mark()}') window.icebrewerUpdated = true;\nelse {{\n"
        "document.head.appendChild(document.createElement('style')).textContent="
        f"{json.dumps(css)};\n"
        f"icebrewerShared.i18n.addStrings({json.dumps(used, ensure_ascii=False)});\n"
        f"{js}\n}}"
    )


def range_reason(root, item, lang):
    """Why a range of dates stopped, in the words of the jobs list."""
    found = []
    with suppress(Exception):
        found = jobs.logs(root, item["failed_job"], latest=True)
    for step in (found[0].get("steps") or {}).values() if found else ():
        if step.get("status") == "failed" and step.get("error"):
            return list_failure(step["error"], lang)
    return translate_error(str(item["error"]), lang)


def translate_reasons(steps, lang):
    """Say in the editor's language why documents could not be read."""
    for item in (steps if isinstance(steps, dict) else {}).values():
        # A step definition has a setting of the same name, which is text.
        documents, left = item.get("documents"), item.get("unreadable")
        for entry in [
            *(documents or {}).get("list", ()),
            *(left if isinstance(left, list) else ()),
        ]:
            if "reason" in entry:
                entry["reason"] = translate_error(entry["reason"], lang)
        # What could not be kept of the types a Python step was given.
        if notes := (item.get("account") or {}).get("python_notes"):
            item["account"]["python_notes"] = [translate_error(n, lang) for n in notes]


def localize_drafts(result, lang):
    """Say in the editor's language why draft recovery could not be used."""
    say = lambda text: translate_error(text, lang) if isinstance(text, str) else text
    keys = ["ignored", "draft_ignored", "draft_warning"]
    if result.get("error") == "draft_unavailable":
        keys.append("reason")
    for key in keys:
        if value := result.get(key):
            result[key] = list(map(say, value)) if isinstance(value, list) else say(value)


def read_body(headers, stream, *, whole_characters=True):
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
    if whole_characters and re.search(rb"\\u[dD][89a-fA-F]", data):
        # Half a character fits in no file, database or answer.
        json.dumps(body, ensure_ascii=False).encode("utf-8")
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


# JSON has no such numbers, so they travel as YAML writes them.
NOT_FINITE = {".nan": math.nan, ".inf": math.inf, "-.inf": -math.inf}


NUMBER = r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?"


def number_token(value):
    if isinstance(value, float) and not math.isfinite(value):
        return ".nan" if math.isnan(value) else ".inf" if value > 0 else "-.inf"
    if not isinstance(value, Written):
        return str(value)
    if re.fullmatch(NUMBER, value.text):
        return value.text
    # A spelling which JSON does not have, such as +1.5 or .5.
    token = str(written(value))
    return token if re.search(r"[.eE]", token) else token + ".0"


def parse_number(value):
    if isinstance(value, dict) and set(value) == {"number"}:
        token = value["number"]
        if isinstance(token, str) and token in NOT_FINITE:
            return NOT_FINITE[token]
        if isinstance(token, str) and re.fullmatch(NUMBER, token):
            n = json.loads(token)
            if isinstance(n, int):
                return n
            if math.isfinite(n):
                return Written(n, token)
        raise ValueError("Invalid number")
    return value


def gained_columns(summary):
    """The columns a load added, which its snapshot names."""
    said = summary.get("icebrewer.new-columns")
    try:
        names = json.loads(said or "[]")
    except ValueError:
        return {}
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        return {}
    return {"new_columns": names} if names else {}


def snapshot_details(table, snap, number=None):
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
            and parent.summary.get(files.JOB) == summary.get(files.JOB)
            and parent.summary.get("total-records") == "0"
        ):
            mode = "overwrite"
    # Summary.get gives None, not the default, for a key which is not there, and
    # an append of no rows writes no added-records.
    return {
        "id": str(snap.snapshot_id),
        **({} if number is None else {"number": number}),
        "current": table.current_snapshot() == snap,
        "run_id": summary.get("run-id"),
        "job": summary.get(files.JOB),
        "time": snap.timestamp_ms,
        "mode": mode,
        "added": int(summary.get("added-records") or 0),
        "rows": storage.stored_rows(snap),  # None beside delete files.
        **storage.changes(summary),
        **gained_columns(summary),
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
        published = storage.published(table)
        numbers = care_keep.numbers(table, published)
        result[key] = [
            snapshot_details(table, snap, numbers[snap.snapshot_id])
            for snap in published
        ]
    return result


def editor_listing(root):
    items = overview.listing(root)
    numbers = job_history.versions(root)
    for item in items:
        if item["id"] in numbers:
            item["version"] = numbers[item["id"]]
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
                job["draft"] = {
                    k: draft[k] for k in ("id", "saved_at", "by") if k in draft
                }
    cut = None
    with suppress(sqlite3.Error, StoreError, ValueError):
        cut = chains.cut(root)
    return dict(
        jobs=items,
        draft_ignored=result["ignored"],
        draft_aside=result["aside"],
        cut=cut,
    )


def _python_failure(message, labels):
    """The reason of a failed Python step on a card. Its message is long, with the
    inputs or a command at the end, so no part of it is cut out."""
    # The message may have been put into Korean already.
    if found := re.search(
        r"Python error in .+?\.py(?: line (\d+))?: |\.py(?: (\d+)번째 줄)?에서 Python 오류: ",
        message,
    ):
        line = found[1] or found[2]
        return labels["pyLineBrief"].format(line=line) if line else labels["pyCodeBrief"]
    if found := re.search(
        r"Python code in .+?\.py needs the package ([\w.]+)\. "
        r"|\.py의 Python 코드에 ([\w.]+) 패키지가 필요해요",
        message,
    ):
        return labels["pyPackageBrief"].format(name=found[1] or found[2])
    for pattern, key in (
        (r"Python code in .+?\.py ran longer than |초를 넘겼어요", "pyTimeBrief"),
        (
            r"Python code in .+?\.py ended the process without|결과 없이 프로세스를 끝냈어요",
            "pyEndedBrief",
        ),
        (r"Python code is switched off for this project", "pyOffBrief"),
        (r"The code file .+?\.py changed outside", "pyChangedBrief"),
    ):
        if re.search(pattern, message):
            return labels[key]
    return None


def short_failure(message, lang):
    """Use the same small set of reasons as the privacy-safe history."""
    # Redact before anything is cut, so that no part of a secret is left.
    message = diagnostic(message)
    engine_errors = calculation.errors()
    labels = strings(lang)
    if said := _python_failure(message, labels):
        return said
    if message.startswith("No file for run date "):
        return labels["badFile"]
    if found := re.match(r"No files match (.+?)(?: · | \(Raw tables saved|$)", message):
        return labels["listNoFile"].format(file=re.split(r"[/\\]", found[1])[-1])
    # A part may be named "3. Cancel", so the sentence is not cut at its dot.
    if " in this file. Choose the parts" in message:
        return labels["partsBrief"]
    if "File changed while reading:" in message:
        return labels["readChanged"]
    if match := re.search(r"Expected at least ([0-9]+) rows, found ([0-9]+)", message):
        return labels["minRowsBrief"].format(
            n=f"{int(match[1]):,}", actual=f"{int(match[2]):,}"
        )
    if match := re.search(
        r"Stopped because the header has no column (.+?)\. Expected ", message, re.S
    ):
        return labels["headerMissingBrief"].format(columns=match[1])
    if re.search(r"Stopped because the first [0-9]+ lines have no header\.", message):
        return labels["headerNoneBrief"]
    if engine_errors.syntax in message:
        return labels["sqlBrief"]
    if localized := database.localized_failure(message, lang):
        return localized.split(". ", 1)[-1].split(". ")[0]
    if "CSV header only." in message:
        return translate_error(message[message.index("CSV header only.") :], lang)
    if match := re.search(r"CSV line ([0-9]+)\b", message):
        return labels["csvBrief"].format(line=f"{int(match[1]):,}")
    if match := re.search(
        rf"(?:{re.escape(engine_errors.schema + engine_errors.no_field)}|Unknown column )([^\W\d]\w{{0,62}})(?:\.|$)",
        diagnostic(message),
    ):
        return labels["badColumn"].format(column=match[1])
    if match := re.search(
        rf"{engine_errors.missing_table}|^SQL reads (.+?), which is no input",
        message,
    ):
        return labels["noInputBrief"].format(name=match[1] or match[2])
    reason = jobs.safe_error(message)
    key = "notifyReason" + reason.title().replace(" ", "")
    if key in labels:
        return labels[key]
    if any(part in message for part in ("No such file", "File not found")):
        return labels["badFile"]
    if message == "Step failed":
        return labels["stepIssue"]
    # What the step says of its code file: only the file is left out.
    if found := re.search(r"\.py: ", message):
        message = message[found.end() :]
    elif ": " in message and ("/" in message or "\\" in message):
        message = message.rsplit(": ", 1)[-1]
    text = translate_error(message, lang).split(" · ")[0].split(". ")[0].splitlines()[0]
    # A failed card shows two lines of it.
    return text if len(text) <= 70 else text[:69] + "…"


def list_failure(message, lang):
    """The reason under a job name, in plain words. Cards keep the short form."""
    message = diagnostic(message)
    engine_errors = calculation.errors()
    labels = strings(lang)

    def rows(text):
        count = int(text)
        return f"{count:,}" + labels["row" if count == 1 else "rows"]

    if match := re.search(r"Expected at least ([0-9]+) rows, found ([0-9]+)", message):
        return labels["listMinRows"].format(n=rows(match[1]), actual=rows(match[2]))
    if "CSV header only." in message:
        return translate_error(message[message.index("CSV header only.") :], lang)
    if match := re.search(r"CSV line ([0-9]+)\b", message):
        return labels["listCsv"].format(line=f"{int(match[1]):,}")
    if engine_errors.syntax in message:
        return labels["listSql"]
    if message.startswith("No file for run date ") or "has to succeed first" in message:
        return translate_error(message, lang)
    if found := re.match(r"No files match (.+?)(?: · | \(Raw tables saved|$)", message):
        return labels["listNoFile"].format(file=re.split(r"[/\\]", found[1])[-1])
    if message == "Interrupted":
        return labels["interruptedReason"]
    if match := re.search(
        rf"(?:{re.escape(engine_errors.schema + engine_errors.no_field)}|Unknown column )([^\W\d]\w{{0,62}})(?:\.|$)",
        diagnostic(message),
    ):
        return labels["listColumn"].format(column=match[1])
    # History keeps only a category. Anything longer keeps its short form.
    key = "listReason" + message.title().replace(" ", "")
    if key in labels:
        return labels[key]
    # A reason which history keeps in full is said in full.
    if message != "Step failed" and jobs.safe_error(message) != message:
        return translate_error(message, lang)
    return short_failure(message, lang)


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


def new_text(path):
    """What a new job starts from."""
    return "name: " + json.dumps(path.stem, ensure_ascii=False) + "\n"


def holds(path, sent):
    """Whether the file is what a Save of a new job with ``sent`` writes."""
    if not isinstance(sent, dict) or path.is_symlink() or not path.is_file():
        return False
    try:
        form = form_of(sent) if "run_date" in sent else pipeline.KEEP
        return content(path) == render(new_text(path), sent["steps"], form).encode()
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        return False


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
        # Those which ran come first where the list is cut, and before them those
        # which failed: nothing else would say so.
        newest = "SELECT max(rowid) FROM runs GROUP BY job"
        ran = dict(
            map(tuple, db.execute(f"SELECT job, status FROM runs WHERE rowid IN ({newest})"))
        )
        asked = query.strip().lower()

        def rank(filename):
            status = ran.get(project_files.job_id(root / filename))
            return filename.lower() != asked, status is None, status == "success"

        for filename in sorted(files, key=rank):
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
                flow=overview.shape(data.decode()),
                update=key if prior else None,
                applied=jobs.applied(prior),
                run_date=dated,
            )
        # A file run from the command line has history before registration.
        runs = overview.summaries(
            db, root, {v["job"]: v["tables"] for v in info.values()}
        )
    shared = Counter(item["job"] for item in info.values())
    numbers = job_history.versions(root)
    for item in info.values():
        item.update(runs[item["job"]])
        # Two files of one name, or another file beside a registered job, would
        # show one number twice.
        if not item["update"] and shared[item["job"]] == 1:
            if item["job"] in numbers:
                item["version"] = numbers[item["job"]]
        if item["update"]:
            # Those runs and rows belong to the registered job, not this file.
            item.update(history=[], targets=[{"table": t} for t in item["tables"]])
    return {"files": list(info), "fileInfo": info, "total": total}


def dated_file(root, body):
    """Whether the file a dated path means is there, else other dates of it.

    With ``expand``, only the path as the run of that day writes it.
    """
    from . import files

    path = str(body["path"])
    rule = run_date.parse(body["run_date"])
    if body.get("expand"):
        with run_date.bound(rule, body["date"]):
            return {"path": run_date.fill_path(path)}
    if path.startswith("s3://"):
        return {"missing": False}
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
            text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        pass
    return rule_of(text, body)


def unlisted(root, filename, action, body):
    """A name from a link or a tab which the list of Jobs would not offer.

    Returns only where no file is, to say so or to write it anew. A file which
    is there is never written: opening it says why it cannot be opened.
    """
    anew = action == "save" and body.get("replace") is True
    if action not in ("open", "revision") and not anew:
        raise Changed()
    path = root / filename
    if (
        path.name != filename
        or "\\" in filename
        or path.suffix.lower() not in (".yaml", ".yml")
        or path.is_symlink()
        or (path.exists() and not path.is_file())
    ):
        if action != "open":
            raise Changed()
        raise ValueError(strings("en")["fileNotLinkable"].format(file=filename))
    if not path.exists():
        return
    if action != "open":
        raise Changed()
    if path.stat().st_size > 256 * 1024:
        said = strings("en")["fileTooLarge"]
        raise ValueError(said.format(file=filename, name=filename))
    own_files.refuse(path, root)
    text = utf8_text(path, path.read_bytes())
    with suppress(RecursionError):
        # What is wrong with the text is what "icebrewer ui" would say.
        compile_graph(parse(text))
    raise ValueError(strings("en")["fileNotJob"].format(file=filename))


def registered_elsewhere(root, path, name, prior):
    """Why opening this file cannot show the job which has its name."""
    file = Path(prior["path"])
    copied = any(
        jobs.another_project(folder, root)
        for folder in file.parents
        if not path.resolve().is_relative_to(folder)
    )
    if copied:
        said = strings("en")["jobOfCopy"]
    else:
        said = strings("en")["jobElsewhere"]
    return said.format(job=name, file=file, local=path.resolve())


def job_folder(root, path, body):
    """The folder from which the job of a request names its files."""
    choice = body.get("job")
    if isinstance(choice, str):
        item = jobs.lookup(root, jobs.identifier(choice))
        return Path(item["path"]).parent
    # A job which is new, and an editor started without one, are at the root.
    return path.parent if path else root


def describe_skipped(result, lang, root):
    """Say which jobs after this one did not run, and what else a run or a
    registration has to say beside its rows."""
    if result.get("skipped_downstream"):
        result["skip_notes"] = [
            strings(lang)[SKIPPED.get(reason, "skippedParents")].format(
                job=jobs.called(root, job)
            )
            for job, reason in result["skipped_downstream"].items()
        ]
    words = strings(lang)
    said = [
        words["waitingJob"].format(
            job=jobs.called(root, job),
            parents=", ".join(jobs.called(root, p) for p in parents),
        )
        for job, parents in result.get("waiting_downstream", {}).items()
    ]
    said += [
        words["strandedJob"].format(
            job=jobs.called(root, job),
            parents=", ".join(jobs.called(root, p) for p in parents),
        )
        for job, parents in result.get("stranded") or []
    ]
    if date := result.get("unused_date"):
        said.append(words["unusedDate"].format(date=date))
    if said:
        result["skip_notes"] = [*result.get("skip_notes", []), *said]
    if (missed := result.get("not_run")) and missed["jobs"]:
        words = strings(lang)
        notes = [words["notRun"].format(jobs=", ".join(missed["jobs"]))]
        if missed["by_hand"]:
            named = ", ".join(
                f"{x['job']} ({x['date']})" if x["date"] else x["job"]
                for x in missed["by_hand"]
            )
            notes.append(
                words["notRunOpen"].format(job=missed["failed"], jobs=named)
            )
        result["skip_notes"] = [*result.get("skip_notes", []), *notes]


def line_shown(root, lang):
    """The line of this computer as every page shows it, in the words which the
    terminal and the logs use, too."""
    t = strings(lang)
    try:
        found = turns.look()
    except (OSError, ValueError) as exc:
        return dict(running=[], waiting=[], room=None, error=str(exc))

    def shown(item):
        name = turns.called(item, root)
        result = dict(
            id=item["id"],
            job=item["job"] if turns.of(item, root) else None,
            name=name,
            scheduled=item["origin"] == "schedule",
            checks=item.get("checks", False),
            stopping=bool(item.get("halt")),
        )
        if item["state"] == "running":
            spent = max(0, time.time() - item["started"])
            left = item["left"]
            result.update(
                left=turns.left_text(left, t),
                done=None if left is None else min(0.97, spent / (spent + left)),
                stoppable=item["stoppable"],
                night=item.get("night", False),
            )
        else:
            result.update(
                place=item["place"],
                where=t["linePlace"].format(place=item["place"]),
                why=turns.reason(item, t, root),
            )
            # A run of all goes on while its job waits, and can be ended.
            if item.get("night"):
                result.update(night=True, stoppable=True)
        return result

    short = found["short"]
    return dict(
        running=[shown(e) for e in found["running"]],
        waiting=[shown(e) for e in found["waiting"]],
        room=t["lineRoom"].format(job=turns.called(short, root)) if short else None,
        jobs=found["jobs"],
    )


def changed_elsewhere(root, path, name, seen):
    """For a page which shows the version ``seen``: the one on the disk, where
    that is another."""
    if not seen:
        return {}
    try:
        registered = {}
        if state_path(root, "jobs.db").exists():
            with jobs.database(root) as db:
                registered = jobs.definitions(db)
        prior = registered.get(name)
        if prior and prior["path"] != str(path.resolve()):
            return {}
        data, token = snapshot(root, path, name, prior)
    except (ValueError, OSError):
        return {}
    if token == seen:
        return {}
    by = drafts.writer(root, path, token)
    return {"changed": dict(by, revision=token, missing=data is None)}


def writable_steps(text, steps, form):
    """The YAML of the steps which can be written, those steps, and the names of
    the ones which are not finished: a comparison shows all the others."""
    steps, left = dict(steps), []
    while True:
        try:
            return render(text, steps, form), steps, left
        except ValueError as exc:
            # "checked: ..." or "serve.checked: ..." names the step.
            key = str(exc).partition(":")[0].rpartition(".")[2]
            if key not in steps:
                raise
            gone = steps.pop(key)
            left.append(gone.get("name") or key)
            # What read it reads what it read.
            for other, step in steps.items():
                if key in step.get("inputs", ()):
                    inputs = [
                        x
                        for i in step["inputs"]
                        for x in (gone.get("inputs", [])[:1] if i == key else [i])
                    ]
                    steps[other] = dict(step, inputs=inputs)


def differs(path, text, body):
    """How what a page would save differs from the file, or from the draft of
    another tab. ``same`` where there is nothing to choose between. Where the
    steps and the job settings shown are alike, ``only`` names what is not."""
    form = form_of(body) if "run_date" in body else pipeline.KEEP
    try:
        mine, shown, left = writable_steps(text, body["steps"], form)
        wanted = mine
        if other := body.get("theirs"):
            before, cards, theirs_left = writable_steps(
                text,
                other["steps"],
                form_of(other) if "run_date" in other else pipeline.KEEP,
            )
            left = list(dict.fromkeys(left + theirs_left))
        else:
            before = text
            cards = compile_graph(parse(text), editor=True)["steps"]
            positions(path, cards)
            # What this page would have written over the file it was opened from:
            # that keeps the comments and hidden settings the page holds.
            if isinstance(base := body.get("base"), str):
                wanted = render(base, shown, form)
        found = job_diff.compare(before, mine, path=path.name)
        only, hidden, opened = [], [], None
        if not any(found[k] for k in ("added", "removed", "changed", "job")):
            if wanted != before and not other:
                if parse(wanted) != parse(before):
                    change = job_diff.compare(before, wanted, path=path.name)
                    hidden = [x["setting"] for x in change["job"]]
                    only.append("settings")
                else:
                    only.append("comments")
            remap = pipeline.saved_ids(
                shown, compile_graph(parse(mine), editor=True)["steps"]
            )
            if not other:
                # What a page shows which opens the file, under this page's names.
                back = {there: here for here, there in remap.items()}
                opened = {
                    back.get(key, key): dict(
                        step, inputs=[back.get(i, i) for i in step.get("inputs", [])]
                    )
                    for key, step in cards.items()
                }
            if any(
                (there := cards.get(remap.get(key, key), cards.get(key)))
                and "x" in there
                and "x" in step
                and (there["x"], there["y"]) != (step["x"], step["y"])
                for key, step in shown.items()
            ):
                only.append("layout")
    except (ValueError, KeyError) as exc:
        return {"error": str(exc)}
    alike = not any(found[k] for k in ("added", "removed", "changed", "job"))
    if left:
        # A step which is left out is not thereby gone from the other version.
        for kind in ("added", "removed", "changed"):
            found[kind] = [x for x in found[kind] if x.get("name") not in left]
    return dict(
        found,
        same=alike and not only and not left,
        only=only,
        hidden=hidden,
        unfinished=left,
        opened=opened,
    )


def listed_file(root, body):
    """A file of the jobs page as the job it would be, and the registered state
    which it was shown beside."""
    filename = body["filename"]
    if not project_files.candidate(root, filename):
        raise Changed()
    file = root / filename
    data = content(file)
    if data is None or digest(data) != body.get("revision"):
        raise Changed()
    key = project_files.job_id(file)
    item = dict(id=key, path=str(file.resolve()), version=data.decode())
    with jobs.database(root) as db:
        known = jobs.definitions(db)
    expected = body.get("applied", "missing")
    if jobs.applied(known.get(key)) != expected:
        raise Changed("stateChanged")
    return item, expected


def follow_registration(root, item):
    """An editor which has this file open may go on once the jobs page has
    registered it: the file is the same."""
    path = Path(item["path"])
    with jobs.database(root) as db:
        prior = jobs.definitions(db).get(item["id"])
    known = root, path, item["id"], item["version"].encode(), content(layout_file(path))
    drafts.follow(editor_token(*known, prior), editor_token(*known, item))


def words_of_run(item, lang):
    """Say in one line why a run of the history stopped. The record's own
    words stay on the server."""
    error = item.pop("error", None)
    if item.get("held"):
        item["reason"] = translate_error(holding.message(item["held"]), lang)
        if refused := item.get("held_refused"):
            item["held_refused"] = translate_error(refused, lang)
    elif item.get("stopped"):
        # As the list of jobs says it: somebody stopped it, nothing broke off.
        item["reason"] = stopped_said(item, lang)
    elif error:
        item["reason"] = list_failure(error, lang)
    elif held := item.get("blocked_by"):
        item["reason"] = held_because(held["name"], lang, held.get("held"))
    elif waits := item.get("retry"):
        item["reason"] = list_failure(waits["reason"], lang)


def request(
    path,
    action,
    body,
    root=None,
    *,
    observed=None,
    runner=None,
    on_file=None,
    around=nullcontext,
):
    """Answer one request of a page. ``runner`` runs a job as ``jobs.run`` does.
    ``on_file`` is given what the page may go on with once a run has its file.
    A long calculation of Save is done inside of ``around``."""
    root = root or path.parent
    runner = runner or jobs.run
    name = None
    if action.startswith("draft_"):
        return drafts.request(root, action, body)
    if action == "example":
        start.create(root, language(body.get("lang")))
        return {"file": start.JOB}
    if action.startswith("care_"):
        return care_api.request(root, action, body)
    if action == "history_week":
        return day_history.week(
            root,
            body["edges"],
            body["day"],
            job=body.get("job"),
            only=body.get("only"),
            limit=body.get("limit", day_history.SHOWN),
        )
    if action == "table_lineage":
        from .lineage import editor

        # As the editor traces it, over the job as it is registered.
        job = jobs.lookup(root, jobs.identifier(body["job"]))
        file = Path(job["path"])
        text = file.read_text(encoding="utf-8")
        with dated(rule_of(text, {}), {}):
            steps = compile_graph(parse(text), editor=True)["steps"]
            return editor(root, file, steps, text=text)
    if action.startswith("table_") and action != "table_name":
        from . import table_view

        return table_view.request(root, action, body)
    if action.startswith("changes_"):
        return history_api.request(root, action, body)
    if action == "busy":
        return {"busy": memory.busy()}
    if action == "budget":
        if "choice" in body:
            budget.choose(body["choice"], body.get("memory"), body.get("jobs"))
        found = budget.describe(root)
        # "jobs" is the list of jobs in every other answer.
        return dict(found, at_once=found.pop("jobs"))
    if action == "line":
        if "op" in body and not (done := turns.act(body["op"], body["id"])):
            if done is None and body["op"] in ("stop", "cancel"):
                raise ValueError(strings("en")["lineFinished"])
            raise ValueError("The job is no longer in the line")
        return {}
    if action == "snapshot_rows":
        name = storage.name(body["table"])
        pin = int(body["snapshot"])
        with memory.monitor(root):
            memory.step(name)
            table = preview.readonly(root).load_table(name)
            if not any(s.snapshot_id == pin for s in storage.published(table)):
                raise ValueError("Unknown snapshot")
            with storage.reading(name, table):
                sample = memory.scan(snapshots.scan(table, pin, limit=10))
            memory.check(sample.nbytes * 4)
            rows = readable(sample).to_pylist()
            memory.check()
            return {"rows": rows, "types": {f.name: str(f.type) for f in sample.schema}}
    if action == "tables":
        from . import catalog_browse

        return catalog_browse.tables(root)
    if action == "table_name":
        storage.name(body["name"])
        return {}
    if action == "owners":
        from . import table_owners

        return table_owners.request(root, body, path)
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
                root, base, body["doc"]["steps"], body["target"], bool(body.get("load"))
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
    if action == "incremental":
        from .catalog_browse import guarded
        from .incremental_view import view

        with connections.project(root):
            return guarded(
                root, body["steps"], lambda: view(root, body["steps"], body["key"])
            )
    if action == "conditions":
        from . import conditions

        return {"rows": conditions.parse(str(body["sql"]), dict(body["types"]))}
    if action == "dated_file":
        return dated_file(root, body)
    if action == "paths":
        return project_files.suggestions(root, body.get("prefix", ""))
    if action == "folder":
        return project_files.folder_listing(
            job_folder(root, path, body),
            str(body.get("folder", "")),
            str(body.get("query", "")),
            body.get("offset", 0),
        )
    if action == "browse":
        return browse.listing(
            root, *(str(body.get(k, "")) for k in ("folder", "path", "query"))
        )
    if action in ("outline", "page-image", "read-parts", "part-files"):
        with memory.monitor(root):
            # A file is named as in the job, from its folder.
            base = job_folder(root, path, body)
            if action == "outline":
                return parts_chosen.outline(base, body["path"])
            if action == "read-parts":
                return parts_chosen.read_parts(base, body["path"], body.get("choice"))
            if action == "part-files":
                return parts_chosen.part_files(base, body["path"])
            picture = parts_chosen.page_image(
                base, body["path"], body["page"], body["width"]
            )
            return {"png": base64.b64encode(picture).decode()}
    if action == "header":
        from . import header

        with dated(registered_rule(root, path, body), body):
            return header.look(job_folder(root, path, body), body)
    if action == "files":
        return project_listing(root, str(body.get("query", "")))
    if action == "register":
        item, expected = listed_file(root, body)
        jobs.check(root, item)
        key = item["id"]
        stranded = jobs.register(
            root, key, candidate=item, expected=expected, source="app"
        )
        return {
            "ok": True,
            "job": key,
            "revision": jobs.applied(jobs.lookup(root, key)),
            "stranded": stranded,
        }
    run_id = body.get("run_id")
    if action == "run" and body.get("resume") is True and not run_id:
        raise ValueError("Resume requires the original run ID")
    if action in ("run", "start") and run_id is not None:
        # A resumed run may have any ID the command line took, and jobs.run
        # compares it with the stored one. A new run gets the editor's own form.
        resumes = action == "run" and body.get("resume") is True
        form = r"(?s).*\S.*" if resumes else "[0-9a-f]{32}"
        if not isinstance(run_id, str) or not re.fullmatch(form, run_id):
            raise ValueError(strings("en")["invalidRunId"])
    choice = body.get("job")
    fresh = saved = False
    if isinstance(choice, dict):
        filename = choice["filename"]
        fresh = choice.get("fresh")
        if fresh:
            suggestion = project_files.available(root, filename)
            if suggestion != filename:
                if action != "revision":
                    raise ValueError(strings("en")["jobTaken"])
                # A Save whose answer was lost: the file which is there may be
                # the one this page wrote.
                if not holds(root / filename, body.get("sent")):
                    return {"suggestion": suggestion}
                fresh, saved = False, True
        elif action == "progress":
            # A run goes on when its file is gone or cannot be read any more.
            if Path(filename).name != filename:
                raise Changed()
        elif not project_files.candidate(root, filename):
            unlisted(root, filename, action, body)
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
    if action == "vector_table":
        from .vectors import held

        with memory.monitor(root):
            return held(storage.catalog(root), body["table"])
    if action == "search":
        from .retrieval import search, terms

        with memory.monitor(root):
            cat = storage.catalog(root)
            hits = search(cat, body["table"], body["query"])
        # The page marks the words which the search counted.
        words = [[word, whole] for whole, word in terms(body["query"])]
        return {"hits": hits, "words": words}
    if action == "ai":
        from .answers import PRESETS, chosen, described

        ai = chosen(root)
        return {"ai": ai and described(ai), "presets": PRESETS}
    if action == "ai_models":
        from .answers import listed

        return listed(root, body)
    if action == "answer":
        from .answers import respond

        return respond(root, body)
    if action == "answer_stop":
        from .answers import stop

        return stop(body)
    if action == "eval":
        from . import evaluation

        with memory.monitor(root):
            # The file of questions is named as in the job, from its folder.
            return evaluation.trial(
                storage.catalog(root),
                body["table"],
                body["questions"],
                job_folder(root, path, body),
                body.get("top"),
            )
    if action in ("keep", "keep_undo", "kept_list"):
        from . import kept

        # The list is named as in the job, from the job's folder.
        folder = job_folder(root, path, body)
        if action == "kept_list":
            return kept.about(root, folder, body.get("file"), body.get("question"))
        change = kept.keep if action == "keep" else kept.take_back
        with memory.monitor(root):
            return change(
                root,
                folder,
                body.get("question"),
                body.get("document"),
                body.get("file"),
            )
    if action == "doc_folder":
        from . import searchstart

        return searchstart.folder(
            root,
            job_folder(root, path, body),
            str(body.get("folder", "")),
            str(body.get("table", "")),
        )
    if action == "ai_tools":
        from . import searchstart

        return searchstart.ai_tools(root, str(body["table"]))
    if action == "append-risk" and body.get("registered"):
        if "filename" in body:
            item, _ = listed_file(root, body)
        else:
            item = jobs.lookup(root, body["job"])
            if jobs.applied(item) != body.get("revision"):
                raise Changed("stateChanged")
        document = compile_graph(parse(item["version"]))
        with dated(document["run_date"], body):
            risk = files.append_risk(
                document["steps"],
                Path(item["path"]).parent,
                preview.readonly(root),
            )
        from . import run_numbers

        # What the editor would ask about before it runs this file. A list
        # which starts it opens the editor for that question.
        asked = dict(
            job=body.get("job") or item["id"], file=item["path"], text=item["version"]
        )
        with dated(document["run_date"], body), connections.project(root):
            found = run_numbers.check(
                root, Path(item["path"]).parent, asked, body.get("date")
            )
        return dict(risk, replaces=[one["table"] for one in found["tables"]])
    if action in ("flow_state", "flow_stop", "flow_rows"):
        from . import flow

        answer = {
            "flow_state": flow.state, "flow_stop": flow.stop, "flow_rows": flow.rows,
        }
        return answer[action](root, body)
    if action == "list":
        return editor_listing(root)
    if action in ("delete", "start") and not body.get("revision"):
        raise Changed("stateChanged")
    if action == "delete":
        jobs.delete(root, body["job"], expected=body["revision"])
        return editor_listing(root)
    if action == "start":
        run = runner(
            root,
            body["job"],
            run_id=run_id,
            expected=body["revision"],
            date=body.get("date"),
        )
        return {
            **editor_listing(root),
            **{k: run[k] for k in ("unused_date", "stranded") if k in run},
            "skipped_downstream": run.get("skipped_downstream", {}),
            "waiting_downstream": run.get("waiting_downstream", {}),
        }
    if not path:
        name = body["job"]
        path = (
            versions.lookup(root, name)[1]
            if action in ("flow", "lineage", "append-risk")
            else Path(jobs.lookup(root, name)["path"])
        )
    if action in (
        "open",
        "revision",
        "run",
        "save",
        "lineage",
        "rollback",
        "append-risk",
        "validate-insert",
        "yaml",
        "step_input",
        "step",
        "flow",
        "differs",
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
                if action == "open" and not fresh:
                    raise ValueError(
                        registered_elsewhere(root, path, name, registered[name])
                    )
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
                "own_run": drafts.registering.get(body.get("revision")) == token,
                **({"saved": True} if saved else {}),
                **({"by": drafts.writer(root, path, token)} if data is not None else {}),
            }
            try:
                rule = rule_of(data.decode() if data is not None else "{}", body)
            except ValueError:
                rule = None
            if rule:
                answer["run_date"] = jobs.date_info(root, name, rule, body.get("date"))
            return answer
        if action != "open" and body.get("revision") != token:
            refused = Changed()
            if access.person():
                # The refusal says who saved and when, not only that someone did.
                refused.by = drafts.writer(root, path, token)
            raise refused
        text = utf8_text(path, data) if data is not None else "{}"
        # "Keep my edits" after the file went: the job the editor had open is
        # the base, so that what the editor does not show is written back too.
        if (
            data is None
            and action == "save"
            and body.get("replace") is True
            and isinstance(body.get("base"), str)
        ):
            text = body["base"]
        # "Save as another job" goes on from the text of the job which was open.
        if fresh and not (
            action == "save"
            and body.get("replace") is True
            and isinstance(body.get("base"), str)
        ):
            text = new_text(path)
    if action == "differs":
        return differs(path, text, body)
    if action == "validate-insert":
        from .source_schema import describe

        steps = body["steps"]
        compile_graph(parse(render(text, steps)))
        with dated(rule_of(text, body), body):
            info = describe(root, steps, body["key"], observed)
        if info.get("error"):
            return {"error": info["error"]}
        return {"ok": True}
    if action == "yaml":
        from .yaml_view import shown

        # What Save would write now. Nothing is written.
        form = form_of(body) if "run_date" in body else pipeline.KEEP
        if not body.get("unchanged"):
            text = render(text, body["steps"], form)
        elif "run_date" in body and rule_of(text, {}) != rule_of(text, body):
            text = render(text, compile_graph(parse(text), editor=True)["steps"], form)
        text, lines, hidden = shown(text)
        return {"text": text, "lines": lines, "hidden": hidden}
    if action == "flow":
        from . import flow

        rule = rule_of(text, body)
        if body.get("check"):
            # The job as a run would save it, and whose it is: never the page's.
            saved = text
            if not body["check"].get("probe"):
                form = form_of(body) if "run_date" in body else pipeline.KEEP
                saved = render(text, body["steps"], form)
            body = dict(
                body,
                check=dict(body["check"], text=saved, job=name, file=str(path)),
            )
            if not body["check"].get("numbers"):
                # Whether to ask waits for no calculation, here or elsewhere.
                from . import run_numbers

                with dated(rule, body), connections.project(root):
                    return dict(
                        check=run_numbers.check(
                            root, path.parent, body["check"], body.get("date")
                        )
                    )
        with dated(rule, body):
            answer = flow.request(root, path.parent, body, observed)
        if rule and "results" in answer:
            answer["run_date"] = jobs.date_info(root, name, rule, body.get("date"))
        return answer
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
    if action == "append-risk":
        rule = rule_of(text, body)
        raw = parse(
            text
            if body.get("unchanged") and rule == rule_of(text, {})
            else render(text, body["steps"], rule)
        )
        with dated(rule, body):
            return files.append_risk(
                compile_graph(raw)["steps"], path.parent, preview.readonly(root)
            )
    name = name or jobs.file_id(root, path)
    if action == "progress":
        changed = changed_elsewhere(root, path, name, body.get("seen"))
        run = next(iter(jobs.logs(root, name, latest=True)), None)
        if not run:
            return {"run": None, "same_version": False, "run_date": None, **changed}
        ran_revision = run.pop("revision")
        try:
            text = path.read_text(encoding="utf-8")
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
            rule = rule_of(path.read_text(encoding="utf-8"), body)
        except (OSError, ValueError):
            rule = None
        chosen = run.get("run_date") or body.get("date")
        return {
            "run": run,
            "same_version": same,
            "run_date": jobs.date_info(root, name, rule, chosen) if rule else None,
            # The page which asked for the run says when only later jobs remain.
            "followed": bool(body.get("run_id"))
            and run["status"] == "success"
            and jobs.followed(root, name),
            **changed,
        }
    if action == "past":
        detail = jobs.logs(root, name, body["run_id"], editor_path=path)
        if detail.get("night"):
            detail["night_view"] = chains.view(root, body["run_id"])
        if detail.get("night") or detail.get("attempts"):
            detail["together"] = chains.together(root, name, body["run_id"])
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
        remap = pipeline.saved_ids(submitted, saved)
        if action == "run" and not body.get("resume") and data != text.encode():
            from . import run_check

            run_check.refuse(
                root,
                path,
                text,
                data,
                body.get("date"),
                body.get("transform_only") is True,
            )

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

            placed = content(layout_file(path))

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
                    out = path.open("x", encoding="utf-8")
                except FileExistsError:
                    raise ValueError(strings("en")["jobTaken"]) from None
                try:
                    with out:
                        out.write(text)
                except BaseException:
                    # Half a job file would take the name from the next save.
                    path.unlink(missing_ok=True)
                    raise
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
            if access.person() and (written, layout) != (data, placed):
                body["wrote"] = drafts.version(root, path, written, layout)
                body["rewrote"] = written != data  # The job file itself.
            # Both tokens describe exactly the file we saved, even if it is
            # edited again while the job runs. Only the registry may differ.
            token = editor_token(root, path, name, written, layout, applied)
            failure_token = editor_token(
                root, path, name, written, layout, prior if late else prior or applied
            )
            drafts.wrote(token, body.get("client"))
            drafts.wrote(failure_token, body.get("client"))

        failure_token = None
        applied = dict(id=name, path=str(path.resolve()), version=text)
        prior = registered.get(name)
        # A job after one which is registered only when it has succeeded, too.
        late = [
            k
            for k in (jobs.awaited(root, applied)[0] if action == "run" else ())
            if k not in registered
        ]
        candidate = applied if late or prior and prior != applied else None
        stranded = []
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
                    around=around,
                    late=late,
                    on_stranded=lambda *found: stranded.append(found),
                )
        except drafts.Error as exc:
            return exc.result
        if action == "save" or data != text.encode():
            # The change history. It neither fails nor delays what was saved.
            job_history.saved(
                root, name, path, before=data, wrote=body.get("wrote")
            )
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
        # Python steps which would not run here now: a note, never a refusal.
        "python_off": python_step.switched_off(steps, path.parent, root),
        "revision": token,
        "draft_path": drafts.location(root, path),
        **(cleanup if action == "save" else {}),
        "missing": action == "open" and data is None,
        # A job which was there and is not: not a new one still to be written.
        "gone": drafts.location(root, path)
        if action == "open"
        and data is None
        and not fresh
        and (name in registered or isinstance(choice, dict))
        else None,
        "registered": name in registered,
        # What the editor keeps in case the file goes.
        "source": None if action == "open" and data is None else text,
        "steps": steps,
        "file": doc["name"] or path.name,
        "remap": remap,
        "results": {},
        "connections": sorted(set(database.connections()) | set(connection_kinds)),
        "connection_kinds": connection_kinds,
        "code_taken": python_assist.taken(root, path.parent),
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
        drafts.follow(failure_token, token)
        if on_file:
            taken = {k: v for k, v in response.items() if k != "results"}
            if rule:
                taken["run_date"] = jobs.date_info(root, name, rule, body.get("date"))
            on_file(dict(taken, revision=failure_token))
        try:
            run = runner(
                root,
                name,
                run_id=run_id,
                results=response["results"],
                expected=jobs.applied(prior if late else prior or applied),
                candidate=candidate,
                resume=body.get("resume") is True,
                date=body.get("date"),
                transform_only=body.get("transform_only") is True,
                on_unkept=lambda: response.update(version_kept=False),
                from_start=body.get("from_start") is True,
                same_source=body.get("same_source") is True,
                new_tables=body.get("new_tables")
                if body.get("new_tables") in ("from-start", "from-now")
                else None,
                # {step: the name it had, or null to start it anew}
                was=body.get("was") if isinstance(body.get("was"), dict) else None,
                # The names which the page listed when it asked.
                shown=[str(name) for name in body["shown"]]
                if isinstance(body.get("shown"), list)
                else None,
            )
            response["memory"] = run.get("memory")
            response["skipped_downstream"] = run.get("skipped_downstream", {})
            response["waiting_downstream"] = run.get("waiting_downstream", {})
            response.update({k: run[k] for k in ("unused_date", "stranded") if k in run})
        except turns.NotStarted:
            # Taken out of the line. The file is saved, and no table changed.
            response["revision"] = failure_token
            response["cancelled"] = True
        except Exception as exc:
            response["revision"] = failure_token
            response["error"] = str(exc)
            if getattr(exc, "downstream", None):
                response["downstream_failed"] = exc.downstream
                # Also one stopped before it had begun, which has no history.
                if isinstance(exc, InterruptedError) or any(
                    r.get("stopped") for r in jobs.logs(root, exc.downstream)[:1]
                ):
                    response["downstream_stopped"] = True
            if also := getattr(exc, "also_failed", None):
                response["also_failed"] = also
            if waiting := getattr(exc, "waiting", None):
                response["waiting_downstream"] = waiting
            if missed := getattr(exc, "not_run", None):
                response["not_run"] = missed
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
            # A later job of the chain is resumed from its own screen.
            job = getattr(exc, "resume_target", None)
            if job and exc.resume["available"]:
                response["downstream_resumable"] = True
    elif action == "rollback":
        step = steps[body["key"]]
        if step["type"] != "load" or step["table"] != body["table"]:
            raise ValueError("Target changed")
        from . import group_rollback

        # With the tables which were saved with it, as the table page does.
        try:
            went = group_rollback.rollback(
                root,
                storage.catalog(root),
                step["table"],
                int(body["snapshot"]),
                expected=body.get("current"),
                lang=language(body.get("lang")),
            )
        except Changed as exc:
            # The tables changed, not the job's file: no conflict to resolve.
            raise ValueError(strings(language(body.get("lang")))[exc.key]) from exc
        moved = [t["table"] for t in went["tables"]]
        paused, airflow = went["paused"], went["airflow"]
        if paused:
            response["schedule_paused"] = paused
            # Airflow is not held back by a pause: its DAG has to be.
            response["schedule_airflow"] = airflow
        if len(moved) > 1:
            response["rolled_together"] = moved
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
    job = recovery.job_file(root, path)
    for key, published in response["history"].items():
        for snap in published:
            run_id, wrote = snap.pop("run_id", None), snap.pop("job", None)
            if (run_id, wrote) in days:
                snap["run_date"] = days[run_id, wrote]
            if (
                run_id
                and run
                and run_id == run["run_id"]
                and wrote in (None, job)
                and snap["current"]
            ):
                response["results"][key]["sample_snapshot"] = snap["id"]
    if action == "save":
        response["stranded"] = stranded
    if action == "run" and "error" in response and "downstream_failed" not in response:
        response["failure"] = failure_context(
            steps, response["results"], response["error"], before, response["history"]
        )
    response["runs"] = jobs.logs(root, name, editor_steps=steps, editor_path=path)
    # The job as the run history knows it, whatever the page was opened by.
    response["history_job"] = name
    if response["runs"]:
        latest = response["runs"][0]
        if (
            response.get("resume_refusal") == "source_changed"
            and latest["resume"]["reason"] == "different_file"
        ):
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
        or response.get("cancelled")
        or (
            response.get("resume_refusal")
            and response["runs"][0]["run_id"] == body.get("run_id")
        )
    ):
        # A refused resume started no steps. Keep the original run visible.
        # Read the revision and counts from the same run.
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
    if counts_revision != jobs.revision(text):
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
    try:
        excel = body["format"] == "excel"
        write(root, name, output, ext, body["snapshot"], excel=excel)
    except ValueError as exc:
        # The page offers no JSONL, which the command line does.
        wanted = r"CSV cannot represent columns (.+)\. Use Parquet or JSONL\."
        if not (found := re.fullmatch(wanted, str(exc))):
            raise
        raise ValueError(
            f"CSV cannot represent columns {found[1]}. Use Parquet."
        ) from exc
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
                        {"number": number_token(v)}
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
    if browser and isinstance(value, Decimal):
        return format(value, "f")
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
    # Anyone can send a request a byte at a time, and each holds a thread and a
    # file until it is whole. Only so many wait: the oldest makes room.
    UNFINISHED = 128

    def __init__(self, *args, **kwargs):
        self.arriving = {}
        self.arriving_lock = threading.Lock()
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        with self.arriving_lock:
            self.arriving[request] = None
            over = len(self.arriving) > self.UNFINISHED
            oldest = next(iter(self.arriving)) if over else None
            self.arriving.pop(oldest, None)
        if oldest is not None:
            with suppress(OSError):
                oldest.shutdown(socket.SHUT_RDWR)
        super().process_request(request, client_address)

    def arrived(self, request):
        with self.arriving_lock:
            self.arriving.pop(request, None)

    def shutdown_request(self, request):
        self.arrived(request)
        super().shutdown_request(request)

    def server_bind(self):
        # HTTPServer also looks up the name of this address, which nothing here
        # uses. On some Macs that takes so long that the editor seems not to start.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


# The exit status of an editor which a signal is stopping.
_leaving = None


def leave_now():
    """End a stopped editor without taking Python apart.

    Request threads may still be inside Arrow or DataFusion, and shutting the
    interpreter down around them can abort or crash the process. This runs after
    jobs are stopped, pool threads are joined and later exit handlers have run.
    """
    if _leaving is not None:
        logging.shutdown()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(_leaving)


# Registered before anything which requests import, so that it runs after their handlers.
atexit.register(leave_now)


def import_modules():
    """Import what requests import lazily, before two of them can do it at once.

    Threads which meet inside an import cycle see a module which is half made,
    such as ``catalog_browse`` without ``guarded``.
    """
    for module in pkgutil.iter_modules([str(Path(__file__).parent)]):
        if module.name != "__main__":
            importlib.import_module(f"{__package__}.{module.name}")


def serve(path, port, root, lang=None, *, publish_port=None, **sign_in):
    # Only retain a validated column label for this UI session. Persistent
    # history contains categories, never the query or database exception.
    column_labels = {}
    import_modules()
    default_lang = language(lang)
    asked = signin.settings(publish_port=publish_port, **sign_in)
    auth = signin.SignIn(root, asked, default_lang) if asked else None
    bind = (asked and asked["host"]) or "127.0.0.1"
    if publish_port is not None:
        if not 1 <= publish_port <= 65535:
            raise ValueError(strings("en")["badPublish"])
        bind = "0.0.0.0"
        key = "publishSignInWarning" if auth else "publishWarning"
        said = strings(default_lang).get(key, key)
        print(said, file=sys.stderr, flush=True)
    override = memory.current_override()
    if path and path.suffix.lower() not in {".yaml", ".yml"}:
        raise ValueError("Expected a .yaml or .yml file")
    operation = Lock()
    observed = {}
    admission = Lock()
    pending = set()
    running = worker.Runs()
    # Which job's range each day's place in the line belongs to.
    range_days = OrderedDict()
    # How the runs ended which the jobs page has started, by their run ID.
    ended = OrderedDict()
    # Of the editor's runs, by their run ID: the file each has taken, and the
    # answers to those which took longer than a request stays open.
    accepted = OrderedDict()
    answers = OrderedDict()
    # Who started each of those, where people sign in.
    askers = OrderedDict()

    def note(notes, key, value):
        with admission:
            notes[key] = value
            while len(notes) > 32:
                notes.popitem(last=False)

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
        return jobs.file_id(root, file)

    def python_request(body, lang):
        """About Python steps, whose code is named from the job's folder."""
        base = path.parent if path else root
        job = body.get("job")
        if isinstance(job, str):
            base = Path(jobs.lookup(root, jobs.identifier(job))["path"]).parent
        elif isinstance(job, dict):
            if Path(job["filename"]).name != job["filename"]:
                raise ValueError(strings("en")["jobTaken"])
            base = root
        if body.get("op") == "name":
            # The job's own file name, also where the page has none of it.
            named = (
                jobs.lookup(root, job)["path"]
                if isinstance(job, str)
                else job["filename"]
                if isinstance(job, dict)
                else path or ""
            )
            body = dict(body, filename=Path(named).name)
        return python_assist.request(root, base, body, lang)

    def jobs_to_run(route, body):
        """What this press will run: ``[(job file, folder, steps)]`` of every job
        of it, the files which have moved and the jobs which cannot be read.
        A job which follows, and every job of a run of all, runs as it was
        registered, so that is what is read and not its file."""
        with jobs.database(root) as db:
            known = jobs.definitions(db)
        found, moved, unread = [], [], []

        def add(job, text, steps=None):
            item = known.get(job)
            file = Path(item["path"]) if item else root / f"{job}.yaml"
            try:
                if steps is None:
                    steps = pipeline.compile_graph(pipeline.parse(text))["steps"]
            except Exception:
                unread.append(file.name)
                return
            found.append((file.name, file.parent, steps))

        def registered(job):
            add(job, known[job]["version"])
            if not Path(known[job]["path"]).is_file():
                moved.append(Path(known[job]["path"]).name)

        if route in ("/run_all", "/resume_all"):
            for job in known:
                registered(job)
            return found, moved, unread

        choice, listed = body.get("job"), body.get("file")
        file = None  # read where the press runs what a file says now
        if isinstance(listed or choice, dict):
            name = (listed or choice)["filename"]
            jobs.require(Path(name).name == name, "Unknown job file")
            file = root / name
        elif choice is None:
            file = path
        if file is None:
            name = jobs.identifier(choice)
            text = known[name]["version"]
        else:
            name = jobs.file_id(root, file)
            try:
                text = file.read_text(encoding="utf-8")
            except (OSError, ValueError):
                text = known.get(name, {}).get("version")
                moved.append(file.name)
        steps = body.get("steps")
        steps = steps if isinstance(steps, dict) else None
        if file is not None and name not in known:
            # Not registered yet: the file is all there is of it.
            known[name] = dict(id=name, path=str(file), version=text)
        add(name, text, steps)
        # A preview calculates this job alone, and so does a range of a file
        # which was never registered.
        with jobs.database(root) as db:
            alone = route == "/range_start" and name not in jobs.definitions(db)
        if route == "/flow" or alone:
            return found, moved, unread
        after = {}
        for job, item in known.items():
            version = text if job == name else item["version"]
            try:
                after[job] = pipeline.parse(version).get("after", [])
            except Exception:
                after[job] = []
                if job != name:
                    unread.append(Path(item["path"]).name)
        for job in jobs.reached(after, name):
            registered(job)
        return found, moved, unread

    def python_question(route, body, lang):
        """What a screen asks before this run or preview, None where nothing is
        to ask. What is wrong otherwise is left for the run to say."""
        with suppress(Exception):
            found, moved, unread = jobs_to_run(route, body)
            if asked := python_assist.question(root, found):
                labels = strings(lang)
                asked["problems"] += [
                    labels["pyAskMoved"].format(file=name) for name in moved
                ] + [labels["pyAskUnread"].format(file=name) for name in unread]
                return asked

    @contextmanager
    def operation_for(route, body):
        if route in (
            "/draft_get",
            "/draft_put",
            "/draft_drop",
            "/draft_list",
            "/ran",
            "/budget",
            "/line",
            "/memory",
            "/progress",
            "/list",
            # The jobs table shows nothing until it has this, even mid-run.
            "/files",
            "/outline",
            "/page-image",
            "/read-parts",
            "/header",
            "/part-files",
            "/open",
            "/yaml",
            "/past",
            "/revision",
            "/differs",
            "/append-risk",
            "/conditions",
            "/dated_file",
            "/step",
            "/step_input",
            "/flow",
            "/flow_state",
            "/flow_stop",
            "/flow_rows",
            "/busy",
            "/tables",
            # Trying code may take long, and its stop must get through.
            "/python",
            # A database may be slow to answer, and its stop must get through.
            "/db_tables",
            # Table care keeps its own locks, and its stop must get through.
            "/care_list",
            "/care_table",
            "/care_start",
            "/care_stop",
            "/history_week",
            # A rollback takes the lock of its table, as the command does.
            "/table_tree",
            "/table_view",
            "/table_rollback",
            "/table_state",
            "/table_rows",
            "/table_rows_stop",
            "/table_back_plan",
            "/table_dropped",
            "/table_lineage",
            # The change history keeps its own lock, and Git can take long.
            *(f"/changes_{name}" for name in history_api.APART),
            "/table",
            "/table_name",
            "/vector_table",
            "/browse",
            # An answer takes up to two minutes, and its stop must get through.
            "/ai",
            "/ai_models",
            "/answer",
            "/answer_stop",
            "/doc_folder",
            "/ai_tools",
            *range_server.ROUTES,
            *night_server.ROUTES,
            # It reads a source again, and the other keeps the lock of its job.
            *hold_api.ROUTES,
            # They read and write the schedule only, under its own locks.
            *schedule_api.ROUTES,
            # The webhook of the project: its own file, and a test which waits.
            *project_notify.ROUTES,
            # A draft of the AI keeps its own locks, and its stop must get through.
            *(ai_job.ROUTES if job_ai.on() else ()),
        ):
            yield
            return
        if route in ("/start", "/register") and body.get("detach") is True:
            yield
            return
        if route not in ("/run", "/start"):
            with operation:
                yield
            return

        name = job_name(body)
        reserve(name)
        try:
            with operation:
                yield
        finally:
            with admission:
                pending.discard(name)
                if route == "/run" and isinstance(body.get("run_id"), str):
                    # A resumed run has the same ID, and takes the file anew.
                    accepted.pop(body["run_id"], None)

    def reserve(name):
        """Once for each job, until its run has been answered."""
        for _ in range(60):
            with admission:
                if name not in pending:
                    break
            found = turns.look()
            if any(
                e["job"] == name and turns.of(e, root)
                for e in found["running"] + found["waiting"]
            ):
                break
            # The last run is over, and its process needs a moment to end.
            time.sleep(0.05)
        with admission:
            if name in pending:
                raise jobs.AlreadyRunning(name)
            # Never hold the lock of a job which waits: the one which runs now
            # may need it for a job after it.
            with jobs.lock(root, name):
                pending.add(name)

    def run_apart(root, target, **options):
        """A run in its own process. Other requests go on meanwhile."""
        now = datetime.now(timezone.utc)
        turn = worker.claim(root, target, now=now, **options)
        with set_aside():
            return running.run(root, target, turn=turn, now=now, **options)

    @contextmanager
    def set_aside():
        """Other requests go on while one calculates for long."""
        operation.release()
        try:
            yield
        finally:
            operation.acquire()

    def run_failed(job, run_id):
        if auth:
            auth.record(
                access.person(),
                "run_failed",
                "fail",
                job=job,
                outcome="failed",
                run_id=run_id,
            )

    @contextmanager
    def failure_kept(job, run_id):
        try:
            yield
        except turns.NotStarted:
            raise
        except Exception as exc:
            if getattr(exc, "status", None) != "stopped" and not jobs.ran_nothing(exc):
                run_failed(getattr(exc, "downstream", None) or job, run_id)
            raise

    def day_apart(root, target, run_id=None, only=False, **options):
        """One day of a range, in a process and with a place in the line."""
        name = jobs.file_id(root, target) if isinstance(target, Path) else target
        now = datetime.now(timezone.utc)
        turn = worker.claim(root, name, now=now, **options)
        note(range_days, turn.id, (name, ranges.current_id(name)))
        ranges.claimed(name, turn.id)
        with failure_kept(name, run_id):
            return running.run(
                root,
                target,
                turn=turn,
                run_id=run_id,
                alone=only,
                now=now,
                **options,
            )

    def night_apart(run_id, resume=True):
        with notify.localized(None), memory.override(override):
            with failure_kept(None, run_id):
                report = running.run(
                    root, None, night=True, resume=resume, run_id=run_id
                )
        for job, item in report["jobs"].items():
            refused = "refused" in item or item.get("error") == "No failed run to resume"
            # One which was left alone says why, and is no new failure.
            left = item.get("status") in ("stopped", "skipped")
            if "error" in item and not left and not refused:
                run_failed(job, report["run_id"])
        return report

    def resume_apart(job, run_id, accept=False):
        how = dict(accept=True) if accept else dict(resume=True)
        with notify.localized(None), memory.override(override):
            with failure_kept(job, run_id):
                return running.run(root, job, run_id=run_id, **how)

    ranges = range_server.Ranges(root, range_reason, day_apart, opened=path)
    nights = night_server.Nights(root, night_apart, resume_apart)

    def start_apart(body, lang, only=False):
        """Start a job of the list and answer at once. A browser opens only six
        connections, so jobs which wait must not keep one each. A file which is
        not registered yet is once its run has succeeded, or with ``only`` once
        its steps can be calculated."""
        if "filename" in body:
            item, expected = listed_file(root, body)
            jobs.check(root, item)
            name = item["id"]
            follow_registration(root, item)
        else:
            item, expected = None, body.get("revision")
            name = jobs.identifier(body["job"])
            if expected != jobs.applied(jobs.lookup(root, name)):
                raise Changed("stateChanged")
        if (day := body.get("date")) is not None:
            run_date.parse_date(day)
        run_id = body["run_id"]
        if not isinstance(run_id, str) or not re.fullmatch("[0-9a-f]{32}", run_id):
            raise ValueError(strings("en")["invalidRunId"])
        now = datetime.now(timezone.utc)
        reserve(name)
        try:
            with memory.override(override):
                turn = worker.claim(root, name, item, only, date=day, now=now)
        except BaseException:
            with admission:
                pending.discard(name)
            raise

        options = dict(expected=expected, candidate=item)
        if not only:
            options.update(run_id=run_id, date=day, now=now)

        def work():
            result, steps = {}, {}
            if not only:
                options["results"] = steps
            try:
                with notify.localized(lang), memory.override(override):
                    run = running.run(root, name, turn=turn, only=only, **options)
                if only:
                    result["stranded"] = run
                else:
                    result["skipped_downstream"] = run.get("skipped_downstream", {})
                    said = ("waiting_downstream", "unused_date", "stranded")
                    result.update({k: run[k] for k in said if k in run})
            except turns.NotStarted:
                result["cancelled"] = True
            except Changed as exc:
                result["error"] = strings(lang)[exc.key]
            except Exception as exc:
                result["error"] = str(exc)
                # For the answer to a Stop: no table of this run was loaded.
                result["unloaded"] = not getattr(exc, "downstream", None) and not any(
                    step.get("committed") is not None
                    or step.get("raw_status") == "rawSaved"
                    for step in steps.values()
                )
                if missed := getattr(exc, "not_run", None):
                    result["not_run"] = missed
            with admission:
                pending.discard(name)
            note(ended, run_id, result)
            if result.get("error") and not only:
                run_failed(name, run_id)

        Thread(target=copy_context().run, args=(work,), daemon=True).start()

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
            return self.headers.get_all("Host") == [host]

        def elsewhere(self):
            """A page which was opened under another name or port than this one
            listens on: say how to open it, not only that it is refused."""
            said = strings(self.language())["openHere"].format(
                address=f"{origin}/"
            )
            page = f'<!doctype html><meta charset="utf-8"><title>Icebrewer</title><p>{html.escape(said)}</p>'
            self.reply(page.encode(), "text/html", status=403)

        def refuse(self, message, status):
            body = {"error": translate_error(message, self.language())}
            self.reply(json.dumps(body).encode(), "application/json", status=status)

        def reply(
            self, data, mime, nonce=None, status=200, cache="no-store", cookies=()
        ):
            self.send_response(status)
            for cookie in cookies:
                self.send_header("Set-Cookie", cookie)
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
            # Every port of 127.0.0.1 shares its cookies. http.cookies raises,
            # or stops reading, at one of another program which it cannot parse.
            # A page names its own: another tab may have changed the cookie.
            said = self.headers.get("X-Icebrewer-Lang")
            if said in ("en", "ko"):
                return said
            for cookie in self.headers.get("Cookie", "").split(";"):
                name, _, value = cookie.strip().partition("=")
                if name == "lang" and value in ("en", "ko"):
                    return value
            return default_lang

        def turn_away(self, status, said, cookies=()):
            """A refusal of sign-in, in words of the page's language."""
            said = dict(said)
            if key := said.pop("key", None):
                said["error"] = strings(self.language()).get(key, key)
            elif "error" not in said:
                key = {401: "signedOut", 403: "notAllowed"}.get(status)
                if said.get("mustChange"):
                    key = "mustChangeFirst"
                said["error"] = strings(self.language()).get(key, key)
            data = json.dumps(said).encode()
            self.reply(data, "application/json", status=status, cookies=cookies)

        def do_GET(self):
            self.server.arrived(self.connection)
            route = self.path.partition("?")[0]
            # Asked by what keeps the server running, which knows no host name.
            if auth and route == "/healthz":
                return self.reply(b"ok", "text/plain")
            if not self.valid_host():
                return self.elsewhere()
            if route == "/api/run-changes":
                return self.run_changes()
            if route in ("/api/ai/talk", "/api/ai/about") and job_ai.on():
                return self.of_ai(route[1:])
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
            if route in PARTS and (job_ai.on() or PARTS[route] != "editor-ai"):
                return self.reply(
                    page_part(PARTS[route], strings(self.language())).encode(),
                    "text/javascript",
                )
            pages = ("/", "/connections", "/jobs", "/care", "/history")
            if auth and route in signin.PAGE_ROUTES:
                pages += (route,)
            if route not in pages:
                return self.send_error(404)
            own, person, me, status = None, None, None, 200
            if auth:
                try:
                    found = auth.page(self, route)
                except StoreError as exc:
                    return self.refuse(str(exc), 500)
                if found is None:
                    return
                own, person, me, status = found
            bundle = own or (
                "care"
                if route == "/care"
                else "connections"
                if route == "/connections"
                else "history"
                if route == "/history"
                else "jobs"
                if route == "/jobs"
                or (
                    not path
                    and "?job=" not in self.path
                    and "?file=" not in self.path
                    and "?draft=" not in self.path
                )
                else "editor"
            )
            template = f"{bundle}.html"
            page = Path(__file__).with_name(template).read_text(encoding="utf-8")
            for asset in FRAGMENTS:
                marker = f"<!-- {asset} -->"
                if marker in page:
                    page = page.replace(
                        marker,
                        Path(__file__).with_name(asset).read_text(encoding="utf-8"),
                    )
            lang = self.language()
            labels = dict(
                strings(lang), lang=lang, nextLang="en" if lang == "ko" else "ko"
            )
            next_words = strings(labels["nextLang"])
            # Escaped, so that an English page holds no Korean text.
            labels["otherNames"] = json.dumps(
                {kind: next_words[key] for kind, key in DEFAULT_NAMES.items()}
            )
            if "<!-- header -->" in page:
                header = (
                    Path(__file__).with_name("header.html").read_text(encoding="utf-8")
                )
                if auth:
                    header = auth.header(header, person)
                current = (
                    route
                    if route in ("/connections", "/care", "/history", "/admin")
                    else "/jobs"
                )
                link = f'href="{current}"'
                header = header.replace(f"<a {link}", f'<a {link} aria-current="page"')
                page = page.replace("<!-- header -->", header)
            nonce = secrets.token_urlsafe(24)
            page = re.sub(r"@@(\w+)@@", lambda m: labels[m[1]], page)
            if "<!-- copy -->" in page:
                # After the labels, since a folder may hold "@@" in its name.
                # The editor page is about one job, so it names no other's file.
                found = jobs.copy_warnings(root, lang, gone=route == "/jobs")
                warnings = "".join(f"<p>{html.escape(w)}</p>" for w in found)
                page = page.replace(
                    "<!-- copy -->",
                    f'<div id="copyNotice" role="alert">{warnings}</div>'
                    if warnings
                    else "",
                )
            # A signed-in page with the rail has the account menu after its own.
            menu = me and not me["view"] and 'id="rail"' in page
            if menu:
                mark = f"<!-- {bundle}.js -->"
                page = page.replace(
                    mark, f"{mark}\n<!-- account.css -->\n<!-- account.js -->"
                )
            # Last, so that no replacement above rewrites a text of the bundle.
            page = inline_bundle(page, bundle, strings(lang), nonce)
            if menu:
                page = inline_bundle(page, "account", strings(lang), nonce)
            if me:
                # Before the sentences, the first of the page's own blocks.
                said = dict(me, rules=access.rules())
                block = json.dumps(said, ensure_ascii=False, separators=(",", ":"))
                block = block.replace("<", "\\u003c")
                mark = '<script type="application/json" id="i18n">'
                page = page.replace(
                    mark,
                    f'<script type="application/json" id="me">{block}</script>\n{mark}',
                    1,
                )
            self.reply(page.encode(), "text/html", nonce, status=status)

        def run_changes(self):
            """What differs in one run from the last success of its job."""
            if auth:
                try:
                    _, person = auth.who(self)
                except StoreError as exc:
                    return self.refuse(str(exc), 500)
                if person is None:
                    return self.turn_away(401, dict(signin=True))
                if person.must_change or not access.holds(
                    person, access.needed("api/run-changes", {})
                ):
                    return self.turn_away(403, dict(denied="jobs.view", permissions=[]))
            asked = parse_qs(urlsplit(self.path).query)
            job = asked.get("job", [""])[0]
            run_id = asked.get("run", [""])[0]
            try:
                found = last_good.since_success(root, job, run_id)
            except (ValueError, StoreError) as exc:
                return self.refuse(str(exc), 500)
            if found and found["reason"]:
                found["reason"] = translate_error(found["reason"], self.language())
            data = json.dumps(found, default=str).encode()
            self.reply(data, "application/json")

        def of_ai(self, operation):
            """The talk and the description of a job, asked for by GET; and
            the talk cleared, by DELETE."""
            person = None
            if auth:
                _, person = auth.who(self)
                if person is None:
                    return self.turn_away(401, dict(signin=True))
                needed = access.needed(operation, {})
                if person.must_change or not access.holds(person, needed):
                    return self.turn_away(403, auth.missing(person, needed))
            query = dict(parse_qsl(urlsplit(self.path).query))
            body = {}
            if "job" in query:
                body["job"] = query["job"]
            elif "file" in query:
                body["job"] = dict(filename=query["file"])
            clear = self.command == "DELETE"
            with access.acting(person):
                try:
                    result = ai_job.request(
                        root, "api/ai/clear" if clear else operation, body,
                        self.language(),
                    )
                except (ValueError, KeyError) as exc:
                    return self.refuse(str(exc), 400)
                if auth and clear:
                    auth.record(person, "ai_job_history", "ai", job=query.get("job"))
            data = json.dumps(result, default=str).encode()
            self.reply(data, "application/json")

        def do_DELETE(self):
            self.server.arrived(self.connection)
            if (
                self.path.partition("?")[0] != "/api/ai/talk"
                or not job_ai.on()
                or not self.valid_host()
                or self.headers.get_all("Origin") != [origin]
            ):
                return self.send_error(403)
            self.of_ai("api/ai/talk")

        def do_POST(self):
            if (
                not self.valid_host()
                or self.headers.get_all("Origin") != [origin]
                or self.headers.get_content_type() != "application/json"
            ):
                return self.send_error(403)
            person = None
            try:
                if auth:
                    person, body = auth.admit(self, read_body)
                else:
                    # Without sign-in whoever gets this far may do everything.
                    self.server.arrived(self.connection)
                    # As before there was sign-in: half a character is taken.
                    body = read_body(
                        self.headers, self.rfile, whole_characters=False
                    )
            except signin.Answer as exc:
                return self.turn_away(exc.status, exc.body)
            except OverflowError:
                return self.refuse("Request too large", 413)
            except (ValueError, RecursionError, TimeoutError) as exc:
                if isinstance(exc, StoreError):
                    return self.refuse(str(exc), 500)
                return self.refuse("Invalid JSON request", 400)
            self.server.arrived(self.connection)
            if auth and self.path[1:] in auth.ROUTES:
                try:
                    status, said, cookies = auth.answer(
                        self, self.path[1:], person, body
                    )
                except signin.Answer as exc:
                    return self.turn_away(exc.status, exc.body)
                except StoreError as exc:
                    return self.refuse(str(exc), 500)
                if status != 200:
                    return self.turn_away(status, said, cookies)
                data = json.dumps(said).encode()
                return self.reply(data, "application/json", cookies=cookies)
            with access.acting(person):
                self.act(body)

        def act(self, body):
            person = access.person()
            who = person and person.id
            if self.path == "/ran":
                with admission:
                    if askers.get(body.get("run_id"), who) != who:
                        data = None
                        refused = True
                    else:
                        refused = False
                        data = answers.get(body.get("run_id"), LOST)
                        if data is not None:
                            answers.pop(body.get("run_id"), None)
                if refused:
                    return self.turn_away(403, dict(denied=None, permissions=[]))
                if data is LOST:
                    text = translate_error(str(worker.Lost()), self.language())
                    data = json.dumps({"error": text}).encode()
                elif data is None:
                    data = json.dumps({"pending": body["run_id"]}).encode()
                return self.reply(data, "application/json")
            if self.path == "/run" and body.get("detach") is True:
                return self.reply(self.long_run(body), "application/json")
            # A file is sent while it is written, and has no answer besides.
            if (data := self.answer(body)) is not None:
                self.reply(data, "application/json")

        def long_run(self, body):
            """The answer to a run, or after a while a note that it goes on. A
            browser opens six connections, so waiting runs must not keep one each."""
            key = body.get("run_id")
            found, over = [], Event()

            def work():
                found.append(self.answer(body))
                with admission:
                    late = key in answers
                    if late:
                        answers[key] = found[0]
                over.set()

            Thread(target=copy_context().run, args=(work,), daemon=True).start()
            if not over.wait(PATIENCE) and isinstance(key, str):
                with admission:
                    if not found:
                        answers[key] = None
                        person = access.person()
                        askers[key] = person and person.id
                        while len(answers) > 32:
                            askers.pop(answers.popitem(last=False)[0], None)
                        return json.dumps({"pending": key}).encode()
            over.wait()
            return found[0]

        def answer(self, body):
            body.pop("wrote", None)  # Of the server only.
            body.pop("rewrote", None)

            def keep(result):
                if auth:
                    auth.keep(access.person(), self.path[1:], body, result)

            only = self.path == "/register"
            apart = (only or self.path == "/start") and body.get("detach") is True
            # Only a screen which can ask says so. It is asked before anything starts.
            if body.pop("ask_python", False) and self.path in ASKS_PYTHON:
                if asked := python_question(self.path, body, self.language()):
                    return json.dumps({"python_ask": asked}).encode()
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
                            # Before it is sent: a tab may close in between.
                            keep({})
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
                    if apart:
                        start_apart(body, self.language(), only)
                        result = editor_listing(root)
                    elif self.path in range_server.ROUTES:
                        result = ranges.request(self.path[1:], body, self.language())
                        for day in (result.get("range") or {}).get("days", []):
                            if waits := day.get("retry"):
                                said = list_failure(waits["reason"], self.language())
                                day["retry"] = dict(waits, said=said)
                    elif (
                        self.path == "/line"
                        and body.get("op") == "stop"
                        and body.get("id") in range_days
                        and turns.act("stop", body["id"]) is None
                    ):
                        # The day has ended, and the range goes on to the next.
                        ranges.stop_after(*range_days[body["id"]])
                        result = {}
                    elif self.path == "/db_tables":
                        result = db_tables.request(root, body, self.language())
                    elif self.path == "/python":
                        result = python_request(body, self.language())
                    elif self.path in night_server.ROUTES:
                        result = nights.request(self.path[1:], body)
                    elif self.path in hold_api.ROUTES:
                        result = hold_api.request(root, self.path[1:], body)
                    elif self.path in ai_job.ROUTES and job_ai.on():
                        tab = None
                        if self.path == "/ai_job_preview":
                            tab = self.headers.get(ai_line.HEADER)
                        try:
                            with ai_line.preview_of(tab):
                                result = ai_job.request(
                                    root, self.path[1:], body, self.language()
                                )
                        except memory.Stopped:
                            result = dict(state="cancelled")
                    elif self.path in project_notify.ROUTES:
                        result = project_notify.request(
                            root, self.path[1:], body, self.language()
                        )
                    elif self.path in schedule_api.ROUTES:
                        result = schedule_api.request(
                            root, self.path[1:], body, self.language()
                        )
                    else:
                        result = request(
                            path,
                            self.path[1:],
                            body,
                            root,
                            observed=observed,
                            runner=run_apart,
                            on_file=lambda taken: note(
                                accepted, body.get("run_id"), taken
                            ),
                            around=set_aside,
                        )
                    if self.path == "/list":
                        for item in result["jobs"]:
                            if not item.get("draft_only"):
                                if found := ranges.brief(item["id"]):
                                    item["range"] = found
                    if self.path == "/list":
                        result["all_going"] = chains.running(root)
                    if apart or self.path in ("/progress", "/list", "/line"):
                        lang = self.language()
                        result["line"] = line_shown(root, lang)
                        if self.path == "/progress":
                            result["job"] = job_name(body)
                            with admission:
                                taken = accepted.get(body.get("run_id"))
                                held = result["job"] in pending
                            # A page opened anew during a run of the editor:
                            # this job is loaded, and those after it go on.
                            entries = [
                                *result["line"]["running"],
                                *result["line"]["waiting"],
                            ]
                            result["after"] = (
                                held
                                and (result.get("run") or {}).get("status") == "success"
                                and all(e["job"] != result["job"] for e in entries)
                                and jobs.followed(root, result["job"])
                            )
                            if taken:
                                sent = json.dumps(browser_result(taken), default=str)
                                result["accepted"] = json.loads(sent)
                        asked = body.get("runs")
                        with admission:
                            done = {
                                k: dict(ended[k])
                                for k in (asked if isinstance(asked, list) else ())
                                if isinstance(k, str) and k in ended
                            }
                        for item in done.values():
                            describe_skipped(item, lang, root)
                            if item.get("error"):
                                item["error"] = translate_error(item["error"], lang)
                        if done:
                            result["ended"] = done
            except chains.NightRunning:
                result = {"error": strings(self.language())["allRunning"]}
            except jobs.AlreadyRunning:
                result = {
                    "already_running": self.path in ("/run", "/start"),
                    "error": strings("en")["jobRunning"],
                }
            except Changed as exc:
                result = {"error": strings(self.language())[exc.key], "conflict": True}
                if by := getattr(exc, "by", None):
                    result["by"] = by
            except DuplicateKey as exc:
                result = {"error": str(exc), "duplicate": exc.key, "line": exc.line}
            except Exception as exc:
                result = {
                    "error": connections.safe_error(exc)
                    if self.path == "/connections"
                    else str(exc)
                }
                if missing := parts_chosen.missing_parts(exc):
                    result["missing_parts"] = missing
            keep(result)
            localize_drafts(result, self.language())
            if result.get("error") in drafts.ERROR_CODES or self.path == "/draft_get":
                # Editor-localized codes and opaque typed input must round-trip.
                return json.dumps(result).encode()
            lang = self.language()
            describe_skipped(result, lang, root)
            if self.path == "/changes_rows":
                for found in (result.get("before"), result.get("after")):
                    if found and found.get("error"):
                        found["error"] = translate_error(found["error"], lang)
            for other in result.get("also_failed", []):
                said = strings(lang)["alsoFailed"].format(
                    job=other["job"], error=translate_error(other["error"], lang)
                )
                result["skip_notes"] = [*result.get("skip_notes", []), said]
            if self.path == "/history_week":
                for item in result.get("runs", []):
                    words_of_run(item, lang)
            past = self.path in ("/past", "/history_run", "/resume_run", "/accept_run")
            if past or self.path in night_server.ROUTES:
                key = "night_view" if past else "night"
                night = result.get(key) or {}
                for item in [*night.get("jobs", []), *result.get("attempts", [])]:
                    if item.get("stopped"):
                        item["status"] = "stopped"
                        item["error"] = strings(lang)["runStoppedStep"]
                    elif item.get("error"):
                        item["error"] = short_failure(item["error"], lang)
                    if waits := item.get("retry"):
                        waits["said"] = list_failure(waits["reason"], lang)
                if refused := result.get("refused"):
                    words = strings(lang)
                    result["refused"] = {
                        k: cannot_resume(words, v)
                        if v in jobs.REFUSALS
                        else translate_error(v, lang)
                        for k, v in refused.items()
                    }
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
                last = job.get("last") or {}
                if last.get("status") == "held" and last.get("held"):
                    # No step failed: what held it back, and why it stays so.
                    job["failure_reason"] = ". ".join(
                        translate_error(said, lang)
                        for said in (
                            holding.message(last["held"]),
                            last.get("held_refused"),
                        )
                        if said
                    )
                    continue
                for key, step in (job.get("last") or {}).get("steps", {}).items():
                    if (job.get("last") or {}).get("stopped"):
                        continue  # Said below, for the run as a whole.
                    if step.get("status") == "failed" and step.get("error"):
                        reason = step["error"]
                        if reason == "Unknown column":
                            last = job["last"]
                            reason = column_labels.get(
                                (last["run_id"], last["started"], key), reason
                            )
                        job["failure_reason"] = list_failure(reason, lang)
                        break
                else:
                    if (job.get("last") or {}).get("stopped"):
                        job["failure_reason"] = stopped_said(job["last"], lang)
                    elif (job.get("last") or {}).get("interrupted"):
                        job["failure_reason"] = list_failure("Interrupted", lang)
                    elif blocked := (job.get("last") or {}).get("blocked_by"):
                        job["failure_reason"] = held_because(blocked["name"], lang, blocked.get("held"))
                    elif waits := (job.get("last") or {}).get("retry"):
                        job["failure_reason"] = list_failure(waits["reason"], lang)
            if waits := (result.get("run") or {}).get("retry"):
                waits["said"] = list_failure(waits["reason"], lang)
            for item in (result.get("run") or {}).get("steps", {}).values():
                if item.get("error"):
                    item["short_error"] = short_failure(item["error"], lang)
                    item["error"] = translate_error(item["error"], lang)
            for item in result.get("results", {}).values():
                if item.get("stopped"):
                    item["error"] = strings(lang)["runStoppedStep"]
                elif item.get("error") and (
                    said := reasons.columns_refused(
                        item["error"], item.get("columns_differ")
                    )
                ):
                    # The whole run's error is this one step's where it stopped there.
                    if result.get("error") == item["error"]:
                        result["error"] = said
                    item["error"] = said
            for key, item in result.get("results", {}).items():
                if item.get("error") == "Unknown column" and result.get("runs"):
                    last = result["runs"][0]
                    item["error"] = column_labels.get(
                        (last["run_id"], last["started"], key), item["error"]
                    )
                if item.get("error"):
                    item["short_error"] = short_failure(item["error"], lang)
            sent = body.get("steps")
            names = {
                key: step["name"]
                for key, step in (sent if isinstance(sent, dict) else {}).items()
                if isinstance(step, dict) and step.get("name")
            }
            for item in [result, *result.get("results", {}).values()]:
                if item.get("error"):
                    item["error"] = translate_error(item["error"], lang, names)
            for steps in (
                result.get("results"),
                result.get("steps"),
                result.get("targets"),
                (result.get("last_load") or {}).get("steps"),
                (result.get("run") or {}).get("steps"),
            ):
                translate_reasons(steps, lang)
            if self.path in ("/connections", "/ai_models") and result.get("failure"):
                result["failure"] = translate_error(result["failure"], lang)
            if self.path in ("/flow", "/flow_state"):
                found = result.get("results") or result.get("done") or {}
                for item in found.values():
                    item.update(display_types(item))
                    item["summary"] = blocks(item, lang, samples=False)
                    compared = item.get("comparison") or {}
                    if "warning" in compared:
                        warning = translate_error(compared["warning"], lang)
                        item["comparison"] = {**compared, "warning": warning}
            if self.path == "/history_run" and result.get("status") == "running":
                # The entry of the line which Stop ends, where it can be ended.
                mine = next(
                    (
                        entry
                        for part in ("running", "waiting")
                        for entry in line_shown(root, self.language())[part]
                        if entry["job"] == body.get("job") and entry.get("stoppable")
                    ),
                    None,
                )
                if mine:
                    result["stop"] = dict(id=mine["id"], night=mine["night"])
            if self.path == "/history_run" and result.get("run_id"):
                began = jobs.began(root, str(body.get("job")), result["run_id"])
                if began and began["by"] != "page":
                    result["by"] = {began["by"]: True}
                elif began and auth:
                    if by := auth.started_by(access.person(), began.get("user")):
                        result["by"] = by
            if self.path in ("/history_run", "/accept_run") and result.get("held"):
                result["held_said"] = translate_error(
                    holding.message(result["held"]), lang
                )
                if refused := result.get("held_refused"):
                    result["held_refused"] = translate_error(refused, lang)
            if self.path == "/history_run":
                for item in result.get("steps", {}).values():
                    if item.get("error"):
                        item["reason"] = list_failure(item["error"], lang)
            if past:
                for item in result.get("steps", {}).values():
                    if item.get("stopped"):
                        item["status"] = "stopped"
                        item["reason"] = strings(lang)["runStoppedStep"]
                        item["error"] = item["reason"]
                        continue
                    if item.get("error") == "Interrupted":
                        item["status"] = "interrupted"
                    if item.get("error"):
                        item["error"] = translate_error(item["error"], lang)
            if "errors" in result:
                result["errors"] = [translate_error(e, lang) for e in result["errors"]]
            return json.dumps(browser_result(result), default=str).encode()

    with Server((bind, port), Handler) as server:
        browser_port = publish_port or server.server_port
        browser_host = (
            "127.0.0.1" if publish_port == 80 else f"127.0.0.1:{browser_port}"
        )
        origin, host = f"http://{browser_host}", browser_host
        if auth:
            auth.start(browser_host)
            origin, host = auth.origin, auth.host
        by_hand = False
        try:
            # Inside, since a signal can arrive as soon as the address is out.
            print(f"{origin}/", flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            by_hand = True
            return
        except SystemExit as stop:  # A signal, raised by the command line.
            global _leaving
            _leaving = stop.code
            by_hand = stop.code == 128 + signal.SIGINT
            raise
        finally:
            running.close(by_hand=by_hand)
