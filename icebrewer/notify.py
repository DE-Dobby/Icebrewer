"""Best-effort delivery. Never log transport exceptions or response bodies."""

import http.client
import json
import logging
import os
import re
import threading
import time
from contextlib import contextmanager, suppress
from contextvars import ContextVar, copy_context
from urllib.parse import urlsplit

from .i18n import language
from .i18n import strings as translations
from .i18n import translate_error

_selected = ContextVar("notify_language", default=None)
SLACK = ("hooks.slack.com", "hooks.slack-gov.com")
TIMEOUT = 10  # Seconds per delivery, including any retry.
QUIET = ("filledNull", "widenedColumns", "emptyColumns")  # Not worth a message.


def selected():
    """The language of the request being handled, if any."""
    return _selected.get()


@contextmanager
def localized(lang):
    token = _selected.set(lang)
    try:
        yield
    finally:
        _selected.reset(token)


def messages():
    return translations(language(_selected.get()))


def message(key):
    return messages()[key]


def variable(name, lang="en"):
    if not isinstance(name, str) or not re.fullmatch("[a-zA-Z_][a-zA-Z0-9_]*", name):
        raise ValueError(translations(lang)["notifyTarget"])
    return "ICEBREWER_WEBHOOK_" + name.upper()


def validate(config):
    if not isinstance(config, dict) or set(config) != {"on", "to"}:
        raise ValueError(translations("en")["notifyConfig"])
    variable(config["to"])
    events = config["on"]
    if (
        not isinstance(events, list)
        or not events
        or any(e not in ("success", "warning", "failure") for e in events)
    ):
        raise ValueError(translations("en")["notifyConfig"])


def gained_text(strings, gained):
    return strings["notifyNewColumns"].format(
        table=gained["table"], columns=", ".join(gained["columns"])
    )


def payload(host, summary):
    if host not in SLACK:
        return summary
    # Plain text blocks disable Slack parsing, including user and group mentions.
    strings = messages()
    if summary["result"] == "test":
        text = strings["notifyTest"]
    else:
        fields = summary.copy()
        fields["result"] = strings["notify" + summary["result"].title()]
        fields["step"] = summary["step"] or "–"
        fields["changed"] = strings[
            "notifyYes" if summary["tables_changed"] else "notifyNo"
        ]
        fields["reason"] = {
            "warning": strings["notifyIntegrity"],
            "failure": strings[
                "notifyCheck" if ".check" in fields["step"] else "notifyJobFailed"
            ],
        }.get(summary["result"], "–")
        # A min_rows reason carries its numbers, which are not part of the key.
        reason = summary["reason"]
        if reason.startswith("Expected at least "):
            reason = "Expected at least"
        reason_key = "notifyReason" + reason.title().replace(" ", "")
        if summary.get("only_new_columns"):
            fields["reason"] = strings["addedColumns"]
        elif said := strings.get(reason_key):
            fields["reason"] = said
        elif summary["result"] == "failure" and reason not in (
            "Step failed",
            "Job failed",
        ):
            fields["reason"] = translate_error(reason, language(_selected.get()))
        text = strings["notifySummary"].format(**fields)
        if "run_date" in fields:
            text += " · " + strings["notifyRunDate"].format(date=fields["run_date"])
        for key, said in (("failed", "notifyFailedJobs"), ("not_run", "notifyNotRun")):
            if summary.get(key):
                text += "\n" + strings[said].format(jobs=", ".join(summary[key]))
        for gone in summary.get("emptied", ()):
            text += "\n" + strings["emptied"].format(**gone)
        for gained in summary.get("added_columns", ()):
            text += "\n" + gained_text(strings, gained)
    return {
        "blocks": [
            {
                "type": "section",
                "text": {"type": "plain_text", "text": text, "emoji": False},
            }
        ]
    }


def endpoint(url):
    """Split a usable webhook address, or return None without saying what it was."""
    if not url.isprintable() or " " in url:
        return None
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not host or parts.username is not None or parts.fragment:
        return None
    if parts.scheme == "https":
        transport = http.client.HTTPSConnection
    elif parts.scheme == "http" and host in ("127.0.0.1", "::1"):
        transport = http.client.HTTPConnection
    else:
        return None
    path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    return (transport, host, port, path) if path.isascii() else None


def post(target, summary, deadline, state, lock):
    transport, host, port, path = target
    body = json.dumps(payload(host, summary)).encode()
    for attempt in range(2):
        if attempt:
            time.sleep(0.5)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        connection = transport(host, port, timeout=remaining)
        try:
            try:
                connection.connect()
            except (OSError, http.client.HTTPException, ValueError):
                state["reason"] = "notifyConnect", {}
                continue  # Nothing was sent, so trying again is safe.
            with lock:
                remaining = deadline - time.monotonic()
                if state["expired"] or remaining <= 0:
                    return
                # From here the message may arrive even if no answer does.
                state["reason"] = "notifyNoAnswer", {}
            connection.sock.settimeout(remaining)
            connection.request("POST", path, body, {"Content-Type": "application/json"})
            with connection.getresponse() as response:
                status = response.status
            if 200 <= status < 300:
                state["reason"] = None
                return
            slack = host in SLACK and status in (403, 404, 410)
            key = "notifyRemoved" if slack else "notifyStatus"
            state["reason"] = key, {"status": status}
            if status != 429 and status < 500:
                return
        except (OSError, http.client.HTTPException):
            return
        finally:
            connection.close()


def deliver(name, summary):
    """Return None once delivered, otherwise a message key and its fields."""
    key = variable(name)
    url = os.environ.get(key, "").strip()
    if not url:
        return "notifyUnset", {"variable": key}
    target = endpoint(url)
    if not target:
        return "notifyAddress", {"variable": key}
    deadline = time.monotonic() + TIMEOUT
    lock = threading.Lock()
    state = {"reason": ("notifyConnect", {}), "expired": False}

    def send():
        with suppress(Exception):  # Transport errors may contain the secret.
            post(target, summary, deadline, state, lock)

    # Socket timeouts alone don't bound DNS resolution or a trickling response.
    worker = threading.Thread(target=copy_context().run, args=(send,), daemon=True)
    worker.start()
    worker.join(TIMEOUT)
    with lock:
        state["expired"] = True
        return state["reason"]


def describe(reason, strings):
    key, fields = reason
    return strings[key].format(**fields)


def test(name, lang=None):
    lang = language(lang)
    variable(name, lang)
    if reason := deliver(name, {"job": "Icebrewer", "result": "test"}):
        raise ValueError(describe(reason, translations(lang)))
    return translations(lang)["notifySent"]


def label(value):
    # Also safe if a generic receiver renders the field as formatted text.
    return re.sub(r"[^\w .-]", " ", value)[:100].strip()


class Chain:
    """Keep only counts and sanitized history fields across job boundaries."""

    def __init__(self):
        self.start = time.monotonic()
        self.config = None
        self.jobs = []
        self.current = None
        self.published = []
        self.emptied = []  # Tables which this chain left without rows.
        self.gained = []  # Columns which tables of this chain took from a source.
        self.troubled = False  # A warning other than that.
        self.dates = {}
        # What each job passes to those which wait for it, with a rule or not.
        self.handed = {}
        self.days = {}  # The dates which a run of all jobs decided at its start.
        self.night = False  # A run of all jobs.
        self.failed = []  # Jobs which failed, the first first.
        self.held = {}  # Jobs held back, with the failed job at the root.
        self.listeners = {}  # The hooks of a night, with what each wants.

    def listen(self, doc, name):
        """A night tells every hook which one of its jobs names."""
        if config := doc.get("notify"):
            self.listeners.setdefault(config["to"], set()).update(config["on"])
            self.config = self.config or config

    def record(self, name, doc, steps, date=None):
        if date:
            self.dates[name] = date
        self.config = self.config or doc.get("notify")
        failed = next(
            (k for k, step in steps.items() if step["status"] == "failed"), None
        )
        # A column filled with NULL is said in the report only, so that a job
        # which relies on it notifies as before. So are a widened column and
        # one which waits for its first value.
        warning = next(
            (
                k
                for k, value in steps.items()
                if any(
                    w["kind"] not in QUIET
                    for w in value["account"].get("warnings", ())
                )
            ),
            None,
        )
        self.emptied.extend(
            {f: w[f] for f in ("table", "rows", "snapshot")}
            for value in steps.values()
            for w in value["account"].get("warnings", ())
            if w["kind"] == "emptied"
        )
        for value in steps.values():
            for w in value["account"].get("warnings", ()):
                if w["kind"] == "addedColumns":
                    self.gained.append({f: w[f] for f in ("table", "columns")})
                elif w["kind"] not in QUIET:
                    self.troubled = True
        location = doc.get("locations", {}).get(failed, failed)
        if location:
            # The line in the file is no part of the step's name.
            location = re.sub(r" \(line \d+\)", "", location)
        # A table step has a key nobody wrote, so its place in the file names it.
        written = doc.get("locations", {}).get(warning, "")
        if written.startswith("serve."):
            warning = re.sub(r" \(line \d+\)", "", written)
        self.jobs.append((name, location, steps.get(failed, {}).get("error"), warning))

    def finish(self, success):
        if not self.config:
            return
        with suppress(Exception):  # Never replace a completed run result.
            warning = next((job for job in self.jobs if job[3]), None)
            event = "failure" if not success else "warning" if warning else "success"
            listeners = (
                self.listeners
                if self.night
                else {self.config["to"]: self.config["on"]}
            )
            listeners = [to for to, on in listeners.items() if event in on]
            if not listeners:
                return
            if not success and self.failed:
                first = self.failed[0]
                name, failed, reason, step = next(
                    (job for job in self.jobs if job[0] == first),
                    (first, None, None, None),
                )
            else:
                name, failed, reason, step = (
                    (self.jobs[-1] if not success else warning or self.jobs[0])
                    if self.jobs
                    else (self.current or "all", None, None, None)
                )
            if not success and not self.failed and self.current and self.current != name:
                # A downstream lock can fail before its history row exists.
                name, failed, reason = self.current, None, None
            summary = {
                "job": label(name),
                "result": event,
                "step": label((step if success else failed) or ""),
                "reason": ("Integrity warning" if warning else "")
                if success
                else reason or "Job failed",
                "rows_loaded": sum(self.published),
                "tables_changed": bool(self.published),
                "duration_seconds": round(time.monotonic() - self.start, 3),
            }
            if self.emptied:
                summary["emptied"] = self.emptied
                if success:
                    said = translations("en")["emptied"]
                    summary["reason"] = " ".join(
                        said.format(**w) for w in self.emptied
                    )
            if self.gained:
                summary["added_columns"] = self.gained
                if success and not self.troubled:
                    summary["only_new_columns"] = True
                    said = translations("en")
                    summary["reason"] = " ".join(
                        gained_text(said, gained) for gained in self.gained
                    )
            if date := self.dates.get(name):
                summary["run_date"] = date
            if not self.night and self.jobs:
                if len(self.jobs) > 1 or name != self.jobs[0][0]:
                    summary["root_job"] = label(self.jobs[0][0])
            # One message for all of it. A single failure which holds nothing
            # back is said as before.
            if not success and (self.night or self.held or len(self.failed) > 1):
                summary["failed"] = [label(k) for k in self.failed]
                summary["not_run"] = [label(k) for k in self.held]
            for to in listeners:
                reason = deliver(to, summary)
                if not reason:
                    continue
                with suppress(Exception):  # A broken log handler must not mask the run.
                    logging.getLogger(__name__).warning(
                        "%s %s",
                        message("notifyFailed"),
                        describe(reason, messages()),
                    )
