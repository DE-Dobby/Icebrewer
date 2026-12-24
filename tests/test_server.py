import json
import os
import signal
import socket
import subprocess
import sys
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from shutil import copy
from urllib.parse import urlsplit

import pytest

from icebrewer import engine, jobs, pipeline, storage
from icebrewer.server import Server, request


def test_editor(tmp_path):
    example = Path(__file__).parents[1] / "examples"
    copy(example / "orders.csv", tmp_path)
    file = tmp_path / "workflow.yaml"
    assert request(file, "open", {})["steps"] == {}
    copy(example / "orders.yaml", file)
    steps = request(file, "open", {})["steps"]
    steps["publish"]["mode"] = "append"
    del steps["publish"]["key"]
    steps["paid"]["name"] = "결제"
    request(file, "save", {"steps": steps, **request(file, "revision", {})})
    assert request(file, "open", {})["steps"] == steps
    first = request(file, "run", {"steps": steps, **request(file, "revision", {})})
    assert first["results"]["paid"]["preview"][0]["id"] == 1
    snapshot = first["history"]["publish"][0]["id"]
    assert isinstance(snapshot, str)
    failed = request(file, "run", {"steps": steps, **request(file, "revision", {})})
    assert "Duplicate" in failed["results"]["verify"]["error"]
    assert failed["history"] == first["history"]
    steps["publish"]["mode"] = "overwrite"
    second = request(file, "run", {"steps": steps, **request(file, "revision", {})})
    assert second["history"]["publish"][1]["current"]
    restored = request(
        file,
        "rollback",
        {
            **request(file, "revision", {}),
            "key": "publish",
            "table": "sales.orders",
            "snapshot": snapshot,
        },
    )
    assert restored["history"]["publish"][0]["current"]


def test_profile_for_cli_and_editor(tmp_path, monkeypatch, capsys):
    import sys

    from icebrewer import cli, storage

    example = Path(__file__).parents[1] / "examples"
    copy(example / "orders.csv", tmp_path)
    path = tmp_path / "orders.yaml"
    copy(example / "orders.yaml", path)
    # Route the named profile to an isolated SQLite catalog for this test.
    other = tmp_path / "other"
    other.mkdir()
    target = storage.catalog(other)
    monkeypatch.setenv("ICEBREWER_CATALOG", "demo")
    monkeypatch.setenv(
        "PYICEBERG_CATALOG__DEMO__URI", "http://127.0.0.1:8181/api/catalog"
    )

    def rest(profile, **properties):
        assert profile == "demo"
        return target

    monkeypatch.setattr(storage, "RestCatalog", rest)
    monkeypatch.setattr(
        sys, "argv", ["icebrewer", "--root", str(tmp_path), "run", str(path)]
    )
    cli.main()
    capsys.readouterr()
    result = request(path, "open", {})
    assert result["catalog"] == "demo"
    first = result["history"]["publish"][0]["id"]
    monkeypatch.setattr(sys, "argv", ["icebrewer", "history", "sales.orders"])
    cli.main()
    assert first in capsys.readouterr().out
    del result["steps"]["publish"]["key"]
    result["steps"]["publish"]["mode"] = "overwrite"
    second = request(path, "run", result)
    assert second["history"]["publish"][-1]["current"]
    monkeypatch.setattr(sys, "argv", ["icebrewer", "rollback", "sales.orders", first])
    cli.main()
    assert request(path, "open", {})["history"]["publish"][0]["current"]


def test_two_targets(tmp_path):
    example = Path(__file__).parents[1] / "examples"
    for name in ("daily.yaml", "daily_orders.csv", "customers.csv"):
        copy(example / name, tmp_path)
    path = tmp_path / "daily.yaml"
    doc = request(path, "open", {})
    first = request(path, "run", doc)
    assert first["results"]["publish"]["rows"] == 5
    assert {
        row["grade"]: row["total"] for row in first["results"]["publish_2"]["preview"]
    } == {"gold": 53000, "silver": 8500, "bronze": 9000}
    failed = request(path, "run", first)
    assert failed["failure"] == {"step": "verify", "unchanged": "sales.daily_orders"}
    (tmp_path / "daily_orders.csv").write_text(
        "order_id,customer_id,amount\n907,1002,12000\n"
    )
    second = request(path, "run", failed)
    detail = second["history"]["publish"][-1]
    assert (detail["mode"], detail["added"], detail["rows"]) == ("append", 1, 6)
    assert second["history"]["publish_2"][-1]["mode"] == "overwrite"
    assert second["results"]["publish_2"]["preview"] == [
        {"grade": "silver", "total": 12000}
    ]


def test_changed_or_missing_main_never_claimed_unchanged():
    from icebrewer.server import failure_context

    steps = {
        "verify": {"type": "check"},
        "target": {"type": "load", "inputs": ["verify"], "table": "sales.orders"},
    }
    results = {"verify": {"error": "Duplicate"}, "target": {"error": "Check failed"}}
    for after in ({}, {"target": [{"id": "2", "current": True}]}):
        assert failure_context(steps, results, "", {"target": "1"}, after) == {
            "step": "verify"
        }


def test_no_new_files_keeps_last_loaded_counts(tmp_path):
    path = tmp_path / "updates.yaml"
    path.write_text("""collect:
  orders: {path: '*.csv', only_new: true}
serve:
  sales.orders: {from: orders, mode: upsert, key: id, check: {unique: id}}
""")
    steps = request(path, "open", {})["steps"]

    def run():
        return request(path, "run", {"steps": steps, **request(path, "revision", {})})

    assert run()["last_load"] is None
    for key in ["a", "b"]:
        (tmp_path / f"{key}.csv").write_text("id\n1\n")
        data = run()
        if key == "a":
            stamp = data["runs"][0]["started"]
    for response in (run(), request(path, "open", {})):
        assert response["results"]["publish"]["outcome"] == "no_new_files"
        assert response["last_load"]["started"] == stamp
        assert response["last_load"]["steps"]["publish"]["account"]["inserted"] == 1
        assert response["last_load"]["steps"]["orders"]["rows"] == 1


def test_counts_follow_run_revision(tmp_path):
    from icebrewer import jobs

    path = tmp_path / "orders.yaml"
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    text = """collect:
  a: {path: a.csv, only_new: true}
serve:
  sales.orders: {from: a, mode: append}
"""
    path.write_text(text)
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "orders")

    def opened():
        return request(None, "open", {"job": "orders"}, tmp_path)

    assert opened()["results"]["a"]["rows"] == 2
    assert "counts_version" not in opened()
    path.write_text(text + "# changed\n")
    assert opened()["counts_version"] == "earlier"
    assert opened()["results"]["a"]["rows"] == 2
    # No new files means the counts belong to the preceding publication.
    jobs.run(tmp_path, path)
    assert opened()["last_load"]["steps"]["a"]["rows"] == 2
    assert opened()["counts_version"] == "earlier"


def test_closed_browser(tmp_path, monkeypatch):
    from icebrewer import server

    def exercise(http):
        handler = object.__new__(http.RequestHandlerClass)

        def disconnected(self):
            raise reason()

        monkeypatch.setattr(server.BaseHTTPRequestHandler, "handle", disconnected)
        for reason in (BrokenPipeError, ConnectionResetError):
            handler.handle()
            assert handler.close_connection
            handler.close_connection = False

    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", exercise)
    server.serve(None, 0, tmp_path)


def test_the_editor_starts_without_looking_up_a_name(monkeypatch):
    def lookup(*args):
        raise AssertionError("the editor asked for a host name")

    monkeypatch.setattr(socket, "getfqdn", lookup)
    with Server(("127.0.0.1", 0), BaseHTTPRequestHandler) as editor:
        assert editor.server_name == "127.0.0.1"
        assert editor.server_port == editor.server_address[1] > 0


# "printing" is a signal which arrives before the editor has begun to serve.
@pytest.mark.parametrize("moment", ["serving", "printing"])
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_a_stopped_editor_leaves_without_taking_python_apart(tmp_path, sig, moment):
    # An object which lives as long as the interpreter says if it was torn down.
    script = """
import os, signal, sys
class Last:
    def __del__(self, write=os.write):
        write(2, b"torn down")
sys.last_object = Last()
from icebrewer import server
from icebrewer.cli import main
sig, moment = int(os.environ["STOP_WITH"]), os.environ["STOP_AT"]
def printing(*args, **kwargs):
    print(*args, **kwargs)
    if str(args[0]).startswith("http://"):
        signal.raise_signal(sig)
if moment == "printing":
    server.print = printing
main()
"""
    editor = subprocess.Popen(
        [sys.executable, "-u", "-c", script, "--root", str(tmp_path), "ui", "--port", "0"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(os.environ, STOP_WITH=str(int(sig)), STOP_AT=moment),
    )
    try:
        assert editor.stdout.readline().startswith(b"http://127.0.0.1:")
        if moment == "serving":
            editor.send_signal(sig)
        errors = editor.communicate(timeout=30)[1]
    finally:
        editor.kill()
    assert editor.returncode == 128 + sig
    assert b"torn down" not in errors


# A container's first process drops a signal it has no handler for.
def test_the_first_process_of_a_container_can_be_stopped_while_it_loads():
    script = """
import os, signal, sys
os.getpid = lambda: 1
class Stop:
    def find_spec(self, name, *args):
        if name == "icebrewer.jobs":
            signal.raise_signal(signal.SIGTERM)
sys.meta_path.insert(0, Stop())
import icebrewer.cli
"""
    # Without a handler this process would die by the signal, not exit.
    proc = subprocess.run(
        [sys.executable, "-c", script],
        preexec_fn=lambda: signal.signal(signal.SIGTERM, signal.SIG_DFL),
        timeout=60,
    )
    assert proc.returncode == 128 + signal.SIGTERM


def test_the_first_process_of_a_container_keeps_a_handler_it_has_set():
    script = """
import os, signal
os.getpid = lambda: 1
def mine(*args):
    pass
signal.signal(signal.SIGTERM, mine)
import icebrewer.cli
assert signal.getsignal(signal.SIGTERM) is mine
"""
    subprocess.run([sys.executable, "-c", script], check=True, timeout=60)


@contextmanager
def running(root):
    """The editor's server in its own process, and its address."""
    editor = subprocess.Popen(
        [sys.executable, "-c", "from icebrewer.cli import main; main()"]
        + ["--root", str(root), "ui", "--port", "0"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        yield urlsplit(editor.stdout.readline().decode().strip()).netloc
    finally:
        editor.kill()
        editor.communicate(timeout=30)


def asked(host, method, path, headers=None, body=None):
    connection = HTTPConnection(host, timeout=30)
    connection.request(method, path, body, headers or {})
    answer = connection.getresponse()
    return answer.status, answer.read().decode()


# Another program on 127.0.0.1 sets these, and the browser sends them here too.
@pytest.mark.parametrize(
    "cookies",
    ["user@host=1; lang=ko", 'prefs={"theme": "dark"}; lang=ko', "a b; lang=ko"],
)
def test_a_cookie_of_another_program_is_passed_over(tmp_path, cookies):
    with running(tmp_path) as host:
        status, page = asked(host, "GET", "/jobs", {"Cookie": cookies})
    assert status == 200
    assert '<html lang="ko"' in page


@pytest.mark.parametrize("steps", [[1], "x"])
def test_steps_which_are_no_mapping_are_answered(tmp_path, steps):
    with running(tmp_path) as host:
        headers = {"Origin": "http://" + host, "Content-Type": "application/json"}
        body = json.dumps({"steps": steps})
        status, answer = asked(host, "POST", "/list", headers, body)
    assert status == 200
    assert json.loads(answer)["jobs"] == []


def test_rows_of_a_saved_snapshot_are_shown(tmp_path):
    (tmp_path / "in.csv").write_text("id\n1\n")
    (tmp_path / "job.yaml").write_text(
        "collect:\n  rows: in.csv\nserve:\n"
        "  sales.out:\n    from: rows\n    mode: overwrite\n"
    )
    doc = pipeline.parse((tmp_path / "job.yaml").read_text())
    engine.execute(pipeline.compile_graph(doc), tmp_path)
    table = storage.catalog(tmp_path).load_table("sales.out")
    pin = table.metadata.current_snapshot_id
    body = {"table": "sales.out", "snapshot": str(pin)}
    found = request(tmp_path / "job.yaml", "snapshot_rows", body)
    assert found["rows"] == [{"id": 1}]


@pytest.mark.parametrize("registered", [False, True])
def test_a_job_file_in_another_encoding_is_said_so(tmp_path, registered):
    (tmp_path / "in.csv").write_text("id\n1\n")
    job = tmp_path / "job.yaml"
    text = "collect:\n  rows: in.csv\nserve:\n  d.out: {from: rows, mode: append}\n"
    job.write_text(text)
    if registered:
        jobs.apply(tmp_path, job)
    job.write_bytes((text + "# 매출\n").encode("cp949"))
    body = {"job": "job" if registered else {"filename": "job.yaml"}}
    with pytest.raises(ValueError, match="job.yaml is not UTF-8 text"):
        request(None, "open", body, tmp_path)
