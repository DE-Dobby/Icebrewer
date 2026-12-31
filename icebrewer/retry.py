"""Try a failed run again by itself: which failures, how often, and the wait.

Only what may pass by itself is tried again: a server which cannot be reached or
is busy, a commit nobody confirmed, a locked local database. A mistake in the
job, a failed check, a refused login or a missing file is not.
"""

import errno
import re
import sqlite3
import ssl
import time
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone

from . import turns

MAX_TIMES = 10
DEFAULT_WAIT = 300
MIN_WAIT, MAX_WAIT = 10, 3600
_UNITS = {"s": 1, "m": 60, "h": 3600}
# How often a wait looks for a request to stop.
POLL = 0.5
# The statuses of a server which is busy or broken for a moment.
STATUSES = (429, 500, 502, 503)
# What PyArrow calls the failures of S3 which pass. A refused key is
# ACCESS_DENIED, INVALID_ACCESS_KEY_ID or SIGNATURE_DOES_NOT_MATCH.
_S3 = re.compile(
    r"AWS Error (?:NETWORK_CONNECTION|SERVICE_UNAVAILABLE|SLOW_DOWN|THROTTLING"
    r"|REQUEST_TIMEOUT|INTERNAL_FAILURE|UNKNOWN \(HTTP status (?:429|500|502|503)\))"
)
# curl could connect and refused the certificate, which waiting does not mend.
_CURL_TLS = re.compile(r"curlCode: (?:35|51|53|54|58|59|60|64|66|77|80|82|83|90|91)\b")

# Whether what this run is part of, such as a range of days, was asked to stop.
halted = ContextVar("icebrewer_retry_halted", default=lambda: False)


def seconds(value):
    """A wait written as 30s, 5m or 1h."""
    found = re.fullmatch(r"(\d{1,6})([smh])", value) if isinstance(value, str) else None
    result = int(found[1]) * _UNITS[found[2]] if found else 0
    if not MIN_WAIT <= result <= MAX_WAIT:
        raise ValueError("retry: wait must be from 10s to 1h, such as 30s or 5m")
    return result


def times(value):
    if type(value) is not int or not 1 <= value <= MAX_TIMES:
        raise ValueError(f"retry: times must be a whole number from 1 to {MAX_TIMES}")
    return value


def parse(value):
    """The retry rule of a job: how often, and the seconds between."""
    if not isinstance(value, dict) or not set(value) <= {"times", "wait"} or "times" not in value:
        raise ValueError("retry accepts times and wait, such as {times: 3, wait: 5m}")
    return {
        "times": times(value["times"]),
        "wait": seconds(value["wait"]) if "wait" in value else DEFAULT_WAIT,
    }


def policy(rule, chosen=None):
    """The rule of one job's run. ``chosen`` is --retry, for this run only."""
    if chosen is None:
        return rule
    return {"times": times(chosen), "wait": rule["wait"] if rule else DEFAULT_WAIT}


def _verdict(exc):
    """True or False where this exception itself says, else None."""
    from .memory import LimitExceeded

    said = getattr(exc, "transient", None)
    if isinstance(said, bool):
        return said
    if isinstance(exc, (LimitExceeded, KeyboardInterrupt, SystemExit, InterruptedError)):
        return False
    words = str(exc)
    # Also what SQLAlchemy wraps around SQLite's own error.
    if isinstance(exc, sqlite3.OperationalError) or "(sqlite3.OperationalError)" in words:
        return "database is locked" in words
    kind = type(exc)
    family = {base.__name__ for base in kind.__mro__}
    root = (kind.__module__ or "").partition(".")[0]
    if isinstance(exc, ssl.SSLError) or "SSLError" in family:
        return False
    if root == "pyiceberg":
        if family & {"CommitStateUnknownException", "ServiceUnavailableError", "TooManyRequestsError"}:
            return True
        # ServerError stands for every other 5xx. Its cause holds the status.
        return None if "ServerError" in family else False
    response = getattr(exc, "response", None)
    if root in ("requests", "urllib3"):
        if response is not None and "HTTPError" in family:
            return response.status_code in STATUSES
        return bool(family & {"ConnectionError", "Timeout", "ChunkedEncodingError"}) or None
    if root in ("botocore", "boto3", "s3transfer"):
        if "ClientError" in family:
            status = (response or {}).get("ResponseMetadata", {}).get("HTTPStatusCode")
            code = (response or {}).get("Error", {}).get("Code")
            return status in STATUSES or code in ("SlowDown", "RequestTimeout")
        return bool(
            family
            & {"ConnectionError", "ConnectTimeoutError", "ReadTimeoutError", "ConnectionClosedError"}
        )
    if isinstance(exc, (FileNotFoundError, PermissionError)):
        return False
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    if isinstance(exc, OSError):
        if _S3.search(words):
            return not _CURL_TLS.search(words)
        if exc.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN):
            return True
        return False
    return None


def transient(exc):
    """Whether a run which failed with this may succeed if it is run again."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if (found := _verdict(exc)) is not None:
            return found
        exc = exc.__cause__ or exc.__context__
    return False


# Another writer was first, or a file changed under the read. The next run
# reads what is there then.
_LOST = (
    "Publication conflict",
    "File changed while reading",
    "S3 object changed while reading",
    "raw table changed during file selection",
)


def passes(exc):
    """Whether the next scheduled run may well succeed, though ``transient``
    does not say so. Only a schedule asks: what is tried again within a run, or
    offered to resume, does not change by this."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if any(said in str(exc) for said in _LOST):
            return True
        # A gateway which gave up waiting, as PyIceberg and PyArrow say it.
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status == 504 or "AWS Error UNKNOWN (HTTP status 504)" in str(exc):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def words(wait):
    """A wait as the job file writes it."""
    for unit, size in (("h", 3600), ("m", 60)):
        if wait % size == 0:
            return f"{wait // size}{unit}"
    return f"{wait}s"


def request_stop(root, job, run_id, going=False):
    """Ask a waiting run not to try again, which is what Cancel in the line does.
    Asking twice is the same. With ``going`` also an attempt which has begun
    since the page showed the wait is ended."""
    with turns.book() as entries:
        for entry in entries:
            waits = entry.get("retry") == run_id
            waits = waits or (going and entry.get("again") == run_id)
            if waits and entry["job"] == job and turns.of(entry, root):
                entry["cancel"] = True


def request_now(root, job, run_id):
    """Ask a waiting run to try again at once. One which no longer waits is left
    as it is, so asking twice starts one attempt."""
    with turns.book() as entries:
        for entry in entries:
            waits = entry.get("retry") == run_id and not entry.get("due")
            if waits and entry["job"] == job and turns.of(entry, root):
                entry["now"] = True


def wait(turn, run_id, delay, error, tell=None, check=lambda: None):
    """Rest until the next attempt, without memory. False where someone asked to
    stop, and then the run ends with ``error``.

    ``check`` raises where the process itself is being stopped.
    """
    from . import memory

    end = time.monotonic() + delay
    memory.release(error)
    turn.rest(run_id)
    try:
        while True:
            check()
            now = turn.tend()
            if halted.get()():
                return False
            left = end - time.monotonic()
            if left <= 0 or now:
                break
            time.sleep(min(POLL, left))
        turn.rise(None, tell)
    except turns.Cancelled:
        return False
    return True


def attempts(rule, run, pause):
    """``run(previous)`` until it succeeds or may not be tried again.

    ``previous`` is None the first time, else the error of the last attempt.
    ``pause(error, waiting)`` records the wait and sleeps. It is False where
    there is to be no further attempt, and then the last error stands.
    """
    previous = None
    done = 0
    while True:
        try:
            return run(previous)
        except Exception as exc:
            if not rule or done >= rule["times"] or not transient(exc):
                raise
            done += 1
            at = datetime.now(timezone.utc) + timedelta(seconds=rule["wait"])
            waiting = dict(attempt=done, times=rule["times"], wait=rule["wait"], at=at.isoformat())
            if not pause(exc, waiting):
                exc.stopped_waiting = True  # Said by who stopped it.
                raise
            previous = exc
