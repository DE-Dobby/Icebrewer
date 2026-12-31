"""The code a new step starts with, taken from the editor's own text and run by
the real step."""

# ruff: noqa: F811

import json
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urljoin

import pytest
from editor_core import browser, editor, idle  # noqa: F401

from icebrewer import storage

SOURCE = Path(__file__).parent.parent / "web" / "src" / "steps" / "collect" / "logic.ts"


def starter():
    text = re.search(r"export const STARTER = `(.*?)(?<!\\)`;", SOURCE.read_text(), re.S)
    return text[1].replace("\\`", "`")


def until(true, seconds=60):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.1)


def icebrewer(root, *args):
    done = subprocess.run(
        [sys.executable, "-c", "from icebrewer.entry import main; main()", *args,
         "--root", str(root), "--json"],
        cwd=root, capture_output=True, text=True, timeout=240,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout)


def test_the_starter_of_a_collect_step_runs_and_remembers(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    root = tmp_path / "project"
    (root / "code").mkdir(parents=True)
    (root / "code" / "new.py").write_text(starter())
    # A table added after a collect step appends, as the editor sets it.
    (root / "job.yaml").write_text(
        "collect:\n  new: {python: code/new.py}\n"
        "serve:\n  demo.new: {from: new, mode: append}\n"
    )
    assert "Position(None)" not in json.dumps(icebrewer(root, "verify", "job.yaml"))
    assert not storage.catalog(root).table_exists("demo.new")
    icebrewer(root, "run", "job.yaml")
    found = icebrewer(root, "run", "job.yaml")
    table = storage.catalog(root).load_table("demo.new")
    assert table.scan().to_arrow()["n"].to_pylist() == [0, 1, 2]
    assert [s["status"] for s in found["steps"].values()] != ["failed"]
    assert not [s for s in found["steps"].values() if s["status"] == "failed"]


def test_an_untouched_new_step_runs_in_the_editor(tmp_path, browser, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=new.yaml&new"))
        page.locator('#lbs [data-kind="collect"]').click()
        page.locator('[data-f="pyStep:size"]').click()
        page.locator('[data-f="pyStep:enable"]').click()
        page.locator('[data-f="pyStep:run"]').click()
        page.locator("#ins .pyResult table, #ins table").first.wait_for()
        page.screenshot(path="/tmp/ibai/starter.png")
        assert "Position(None)" not in page.content()
        page.locator(".codeBack").click()
        page.locator('#lbs [data-kind="load"]').click()
        page.locator('#tableStep [data-kind="existing"]').click()
        page.locator('#ins [data-c="0"]').first.fill("demo.new")
        page.locator("#go").click()
        until(lambda: storage.catalog(tmp_path).table_exists("demo.new"))
        page.screenshot(path="/tmp/ibai/starter2.png")


CONNECTED = """import pyarrow as pa
from icebrewer import Position


def collect(position=None, *, bitcoin_node, per_run: int = 3):
    start = position or 0
    if start < per_run:
        yield pa.table({"n": range(start, per_run)})
        yield Position(per_run)
"""


def test_a_chosen_connection_is_asked_about_and_runs_without_a_reload(tmp_path, browser, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_CONNECTION_BITCOIN_NODE", "http://127.0.0.1:1/btc/secret-key-1234567890")
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=new.yaml&new"))
        page.locator('#lbs [data-kind="collect"]').click()
        page.locator('[data-f="pyStep:size"]').click()
        page.locator('[data-f="pyStep:enable"]').click()
        page.locator('[data-f="pyStep:code"]').fill(CONNECTED)
        page.wait_for_timeout(1000)
        page.locator('[data-f="colStep:conn"]').select_option("bitcoin_node")
        page.wait_for_timeout(1500)
        page.screenshot(path="/tmp/ibai/consent1.png")
        print(page.locator("#ins").inner_text())
        run = page.locator('[data-f="pyStep:run"]')
        run.click()
        page.wait_for_timeout(2500)
        page.screenshot(path="/tmp/ibai/consent2.png")
        page.locator('[data-f="pyStep:allow"], [data-f="pyStep:allowFailed"]').first.click()
        page.wait_for_timeout(1000)
        run.click()
        page.wait_for_timeout(2500)
        page.screenshot(path="/tmp/ibai/consent3.png")
        page.locator(".codeBack").click()
        page.locator('#lbs [data-kind="load"]').click()
        page.locator('#tableStep [data-kind="existing"]').click()
        page.locator('#ins [data-c="0"]').first.fill("demo.new")
        page.locator("#go").click()
        until(lambda: storage.catalog(tmp_path).table_exists("demo.new"))
        idle(page)
        page.locator("#go").click()
        idle(page)
        assert storage.catalog(tmp_path).load_table("demo.new").scan().to_arrow()["n"].to_pylist() == [0, 1, 2]
        assert "secret-key" not in page.content()


def example(kind):
    """An example of a request as the editor writes it for the connection ``shop``."""
    source = SOURCE.read_text()
    text = re.search(rf"\n  {kind}: `(.*?)(?<!\\)`,", source, re.S)[1]
    return text.replace("ARGS", "shop").replace("FIRST", "shop")


@pytest.mark.parametrize(
    "kind, answers, rows",
    [
        ("get", [[{"id": 1}, {"id": 2}]], 2),
        ("pages", [{"rows": [{"id": 1}], "next_page": 2}, {"rows": [{"id": 2}]}], 2),
        ("post", [{"jsonrpc": "2.0", "id": 1, "result": "0x10"}], 1),
    ],
)
def test_each_example_of_a_request_runs(tmp_path, monkeypatch, kind, answers, rows):
    """The requests go to a stand-in on this computer, as the examples write them."""
    served = list(answers)

    class Service(BaseHTTPRequestHandler):
        def answer(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = json.dumps(served.pop(0)).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = answer

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
        monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", f"http://127.0.0.1:{server.server_port}/x")
        root = tmp_path / "project"
        (root / "code").mkdir(parents=True)
        (root / "code" / "new.py").write_text(example(kind))
        (root / "job.yaml").write_text(
            "collect:\n  new: {python: code/new.py, connections: [shop]}\n"
            # Code which remembers a page appends; the others give everything.
            f"serve:\n  demo.new: {{from: new, mode: {'append' if kind == 'pages' else 'overwrite'}}}\n"
        )
        icebrewer(root, "run", "job.yaml")
        assert storage.catalog(root).load_table("demo.new").scan().to_arrow().num_rows == rows
    finally:
        server.shutdown()
