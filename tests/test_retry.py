"""A run which is tried again by itself: what is, what is not, and the rows."""

import signal
import sqlite3
import ssl
import subprocess
import sys
import threading
import time

import pyarrow as pa
import pytest

from icebrewer import database, jobs, notify, pipeline, retry, storage
from rest_fake import RestFake


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(retry, "MIN_WAIT", 1)
    monkeypatch.setattr(retry, "POLL", 0.05)


@pytest.fixture
def rest(tmp_path, monkeypatch):
    fake = RestFake(tmp_path / "warehouse")
    monkeypatch.setenv("ICEBREWER_CATALOG", "faked")
    monkeypatch.setenv("PYICEBERG_CATALOG__FAKED__URI", fake.url)
    monkeypatch.setenv("PYICEBERG_CATALOG__FAKED__TYPE", "rest")
    yield fake
    fake.close()


def job(folder, mode="overwrite", rule="retry: {times: 2, wait: 1s}", name="daily"):
    (folder / "a.csv").write_text("id\n1\n2\n")
    path = folder / f"{name}.yaml"
    path.write_text(
        f"{rule}\ncollect:\n  o: {{path: a.csv}}\n"
        f"serve:\n  shop.t: {{from: o, mode: {mode}}}\n"
    )
    return path


def rows(folder, table="shop.t"):
    catalog = storage.catalog(folder)
    if not catalog.table_exists(table):
        return []
    return sorted(catalog.load_table(table).scan().to_arrow()["id"].to_pylist())


def run(folder, path, **options):
    said = []
    result = jobs.run(
        folder, path, on_retry=lambda name, wait, error: said.append(wait["attempt"]),
        **options,
    )
    return result, said


S3 = "When reading information for key 'k' in bucket 'b': AWS Error "


@pytest.mark.parametrize(
    "error,expected",
    [
        (ConnectionRefusedError("refused"), True),
        (ConnectionResetError("reset"), True),
        (TimeoutError("slow"), True),
        (sqlite3.OperationalError("database is locked"), True),
        (sqlite3.OperationalError("no such table: runs"), False),
        (OSError(S3 + "NETWORK_CONNECTION during HeadObject operation: curlCode: 7"), True),
        (OSError(S3 + "NETWORK_CONNECTION during HeadObject operation: curlCode: 60"), False),
        (OSError(S3 + "SLOW_DOWN during PutObject operation"), True),
        (OSError(S3 + "SERVICE_UNAVAILABLE during PutObject operation"), True),
        (OSError(S3 + "UNKNOWN (HTTP status 502) during HeadObject operation"), True),
        (OSError(S3 + "UNKNOWN (HTTP status 400) during HeadObject operation: ExpiredToken"), False),
        (OSError(S3 + "ACCESS_DENIED during HeadObject operation"), False),
        (OSError(S3 + "INVALID_ACCESS_KEY_ID during PutObject operation"), False),
        (OSError(S3 + "SIGNATURE_DOES_NOT_MATCH during PutObject operation"), False),
        (OSError(S3 + "NO_SUCH_BUCKET during PutObject operation"), False),
        (FileNotFoundError("orders.csv"), False),
        (PermissionError("orders.csv"), False),
        (ssl.SSLCertVerificationError("bad certificate"), False),
        (ValueError("Database is locked"), False),
    ],
)
def test_which_failures_pass_by_themselves(error, expected):
    assert retry.transient(error) is expected
    # The same through what the engine wraps around it.
    try:
        try:
            raise error
        except Exception as cause:
            raise RuntimeError("load failed") from cause
    except RuntimeError as wrapped:
        assert retry.transient(wrapped) is expected


@pytest.mark.parametrize(
    "text",
    [
        "{times: 0}",
        "{times: 11}",
        "{times: 1.5}",
        "{wait: 5m}",
        "{times: 3, wait: 9s}",
        "{times: 3, wait: 2h}",
        "{times: 3, wait: 5}",
        "{times: 3, tries: 1}",
        "3",
    ],
)
def test_a_rule_out_of_bounds_is_refused(monkeypatch, text):
    monkeypatch.setattr(retry, "MIN_WAIT", 10)
    with pytest.raises(ValueError, match="retry"):
        pipeline.compile_graph(
            pipeline.parse(
                f"retry: {text}\ncollect:\n  o: {{path: a.csv}}\n"
                "serve:\n  s.t: {from: o, mode: overwrite}\n"
            )
        )


# Each load mode, with its table and without. Create makes a new table, so it
# has no case where the table is there already.
LOADS = [
    (mode, exists)
    for mode in ("append", "overwrite", "create", "upsert, key: id", "replace_date")
    for exists in (False, True)
    if not (mode == "create" and exists)
]


@pytest.mark.parametrize("fault", ["cut", "cut-after", 500, 503, 429])
@pytest.mark.parametrize("mode,exists", LOADS)
def test_a_broken_commit_is_tried_again_without_doubling_rows(
    tmp_path, rest, mode, fault, exists
):
    if mode == "replace_date":
        (tmp_path / "a.csv").write_text("id,day\n1,2026-01-05\n2,2026-01-05\n")
        path = tmp_path / "daily.yaml"
        path.write_text(
            "run_date: {days_ago: 1}\nretry: {times: 2, wait: 1s}\n"
            "collect:\n  o: {path: a.csv}\n"
            "serve:\n  shop.t: {from: o, mode: replace_date, date_column: day}\n"
        )
        options = {"date": "2026-01-05"}
    else:
        path = job(tmp_path, mode)
        options = {}
    if exists:
        jobs.run(tmp_path, path, **options)
    rest.fail("POST", "t", fault)
    result, said = run(tmp_path, path, **options)
    assert said == [1]
    appended = mode == "append" and exists
    assert rows(tmp_path) == ([1, 1, 2, 2] if appended else [1, 2])
    found = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert found["status"] == "success" and found["run_id"] == result["run_id"]
    assert not found.get("retry")
    assert len(jobs.logs(tmp_path, "daily")) == 1 + exists


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_login_is_not_tried_again(tmp_path, rest, status):
    path = job(tmp_path)
    jobs.run(tmp_path, path)
    (tmp_path / "a.csv").write_text("id\n3\n")
    # The client itself asks a second time after a 401.
    rest.fail("POST", "t", status, times=2)
    said = []
    with pytest.raises(Exception):
        jobs.run(tmp_path, path, on_retry=lambda *a: said.append(a))
    assert not said
    assert rows(tmp_path) == [1, 2]


@pytest.mark.parametrize(
    "change",
    [
        ("path: a.csv", "path: missing.csv"),
        ("from: o,", "from: o, key: nothing,"),
        ("serve:", "transform:\n  s: {from: o, filter: 'nothing > 1'}\nserve:"),
        ("serve:", "checks:\n  o: {min_rows: 9}\nserve:"),
    ],
)
def test_a_mistake_in_the_job_is_not_tried_again(tmp_path, change):
    path = job(tmp_path, "upsert" if "key" in change[1] else "overwrite")
    text = path.read_text().replace(*change)
    if "filter" in change[1]:
        text = text.replace("{from: o, mode", "{from: s, mode")
    path.write_text(text)
    said = []
    with pytest.raises(Exception):
        jobs.run(tmp_path, path, on_retry=lambda *a: said.append(a))
    assert not said
    assert rows(tmp_path) == []


def test_the_last_attempt_stands_and_the_run_can_be_resumed(
    tmp_path, rest, monkeypatch
):
    path = job(tmp_path, "append", "retry: {times: 3, wait: 1s}")
    jobs.run(tmp_path, path)
    rest.fail("POST", "t", 503, times=10)
    delivered = []
    monkeypatch.setattr(notify, "deliver", lambda *a: delivered.append(a))
    said = []
    with pytest.raises(Exception):
        jobs.run(tmp_path, path, on_retry=lambda *a: said.append(a[1]["attempt"]))
    assert said == [1, 2, 3]
    found = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert found["status"] == "failed" and found["resume"]["available"]
    assert not found.get("retry")
    assert rows(tmp_path) == [1, 2]
    rest.faults.clear()
    jobs.run(tmp_path, path, resume=True)
    assert rows(tmp_path) == [1, 1, 2, 2]


@pytest.mark.parametrize("fails", [False, True])
def test_one_notification_after_the_last_attempt(tmp_path, rest, monkeypatch, fails):
    path = job(tmp_path, rule="retry: {times: 2, wait: 1s}\nnotify: {on: [success, failure], to: team}")
    delivered = []
    monkeypatch.setattr(notify, "deliver", lambda name, summary: delivered.append(summary))
    rest.fail("POST", "t", 503, times=10 if fails else 1)
    if fails:
        with pytest.raises(Exception):
            jobs.run(tmp_path, path)
    else:
        jobs.run(tmp_path, path)
    assert len(delivered) == 1, delivered


def test_a_waiting_run_holds_its_job_and_stops_when_asked(tmp_path, rest):
    path = job(tmp_path, "append", "retry: {times: 2, wait: 60s}")
    jobs.run(tmp_path, path)
    rest.fail("POST", "t", 503)
    failed = []

    def work():
        try:
            jobs.run(tmp_path, path)
        except Exception as exc:
            failed.append(exc)

    thread = threading.Thread(target=work)
    thread.start()
    deadline = time.monotonic() + 30
    while not (found := jobs.logs(tmp_path, "daily", latest=True)[0]).get("retry"):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert found["status"] == "running" and found["retry"]["attempt"] == 1
    with pytest.raises(jobs.AlreadyRunning):
        jobs.run(tmp_path, path)
    # A request which names another run stops nothing.
    retry.request_stop(tmp_path, "daily", "other")
    time.sleep(0.3)
    assert thread.is_alive()
    retry.request_stop(tmp_path, "daily", found["run_id"])
    retry.request_stop(tmp_path, "daily", found["run_id"])
    thread.join(20)
    assert not thread.is_alive() and failed
    stopped = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert stopped["status"] == "failed" and stopped["resume"]["available"]
    assert not stopped.get("retry")
    assert rows(tmp_path) == [1, 2]
    jobs.run(tmp_path, path, resume=True)
    assert rows(tmp_path) == [1, 1, 2, 2]


WAITING = """
import sys, time, os, signal
from pathlib import Path
from icebrewer import jobs, retry
retry.MIN_WAIT = 1
root = Path(sys.argv[1])
jobs.run(root, root / "daily.yaml", on_retry=lambda *a: os.kill(os.getpid(), signal.SIGKILL))
"""


@pytest.mark.parametrize("fault", ["cut", "cut-after"])
@pytest.mark.parametrize("mode", ["append", "overwrite"])
def test_a_process_killed_while_it_waits_can_be_resumed(tmp_path, rest, mode, fault):
    path = job(tmp_path, mode)
    jobs.run(tmp_path, path)
    rest.fail("POST", "t", fault)
    proc = subprocess.run([sys.executable, "-c", WAITING, str(tmp_path)], timeout=60)
    assert proc.returncode == -signal.SIGKILL
    found = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert found["status"] != "running" and not found.get("retry")
    assert found["resume"]["available"]
    jobs.run(tmp_path, path, resume=True)
    assert rows(tmp_path) == ([1, 1, 2, 2] if mode == "append" else [1, 2])


def test_a_database_which_breaks_halfway_is_read_again_whole(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "postgresql://u:p@127.0.0.1/shop")
    reads = []

    def postgres(options, query, limit, sample, tls, **more):
        reads.append(query)
        batches = [[[1], [2]], [[3]], []]
        broken = query.endswith("second") and reads.count(query) == 1

        def fetch(n):
            if broken and len(batches) < 3:
                raise ConnectionResetError("the server went away")
            return batches.pop(0)

        return database.collect([("id", pa.int64())], fetch, limit, sample)

    monkeypatch.setattr(database, "postgres", postgres)
    path = tmp_path / "daily.yaml"
    path.write_text(
        "retry: {times: 1, wait: 1s}\ncollect:\n"
        "  a: {connection: shop, query: select id from first}\n"
        "  b: {connection: shop, query: select id from second}\n"
        "serve:\n  shop.a: {from: a, mode: append}\n"
        "  shop.b: {from: b, mode: append}\n"
    )
    result, said = run(tmp_path, path)
    assert said == [1]
    # The first was kept whole, so only the broken one is read again.
    assert sorted(q.split()[-1] for q in reads) == ["first", "second", "second"]
    assert rows(tmp_path, "shop.a") == [1, 2, 3]
    assert rows(tmp_path, "shop.b") == [1, 2, 3]


def test_a_database_which_cannot_be_reached_is_tried_and_a_refused_login_is_not(
    monkeypatch,
):
    step = {"connection": "shop", "query": "select 1"}
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "postgresql://u:p@127.0.0.1:1/shop")
    with pytest.raises(database.SourceError) as refused:
        database.read(step)
    assert retry.transient(refused.value)

    def login(*args, **kwargs):
        raise RuntimeError({"C": "28P01"})

    monkeypatch.setattr(database, "postgres", login)
    with pytest.raises(database.SourceError) as denied:
        database.read(step)
    assert not retry.transient(denied.value)


def test_the_command_line_number_stands_for_one_run(tmp_path, rest):
    path = job(tmp_path, rule="")
    rest.fail("POST", "t", 503)
    with pytest.raises(Exception):
        jobs.run(tmp_path, path)
    assert retry.policy(None, 3) == {"times": 3, "wait": retry.DEFAULT_WAIT}
    assert retry.policy({"times": 1, "wait": 30}, 3) == {"times": 3, "wait": 30}
    with pytest.raises(ValueError):
        retry.policy(None, 0)
