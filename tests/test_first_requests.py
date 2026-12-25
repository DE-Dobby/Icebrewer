"""Many first requests at once, to a server which has only just started."""

import json
import subprocess
import sys
import threading
import urllib.request

import pytest

from icebrewer import server

JOB = """collect:
  orders: orders.csv
transform:
  paid:
    from: orders
    filter: amount > 0
serve:
  shop.paid: {from: paid, mode: overwrite}
"""
HALF_MADE = ("has no attribute", "partially initialized", "cannot import name")


def post(url, route, body):
    request = urllib.request.Request(
        url + route,
        data=json.dumps(body).encode(),
        headers={"Origin": url, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as reply:
            return reply.read().decode()
    except urllib.error.HTTPError as error:
        return f"{error.code} {error.read().decode()}"


@pytest.mark.parametrize("attempt", range(5))
def test_first_requests_at_once(tmp_path, attempt):
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n2,0\n")
    (tmp_path / "job.yaml").write_text(JOB)
    steps = server.request(tmp_path / "job.yaml", "open", {})["steps"]
    step = dict(steps=steps, key="paid")
    routes = [
        ("/open", {}),
        ("/step", dict(step, want="inputs")),
        ("/step", dict(step, want="effect")),
        ("/step_input", dict(step, mode="count", condition="amount > 0", load=True)),
        ("/conditions", dict(steps=steps, key="paid")),
        ("/tables", {}),
        ("/table", dict(table="shop.paid")),
        ("/browse", dict(path="")),
        ("/files", {}),
        ("/list", {}),
        ("/revision", {}),
        ("/draft_list", {}),
        ("/past", {}),
        ("/lineage", dict(steps=steps)),
        ("/flow", dict(tab="t", seq=1, read="all", steps=steps)),
        ("/append-risk", dict(steps=steps, unchanged=True)),
    ]
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from icebrewer.cli import main; main()",
            "ui",
            "job.yaml",
            "--port",
            "0",
        ],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        url = process.stdout.readline().strip().rstrip("/")
        assert url.startswith("http://"), process.stderr.read()
        answers = {}
        start = threading.Barrier(len(routes))

        def send(i, route, body):
            start.wait()
            answers[i] = post(url, route, body)

        threads = [
            threading.Thread(target=send, args=(i, *item))
            for i, item in enumerate(routes)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(90)
    finally:
        process.terminate()
        _, errors = process.communicate(timeout=30)
    assert len(answers) == len(routes)
    for i, answer in answers.items():
        assert not any(sign in answer for sign in HALF_MADE), (routes[i][0], answer)
    assert not any(sign in errors for sign in HALF_MADE), errors


def test_every_module_is_imported_before_the_server_listens(tmp_path):
    script = """
import pkgutil, sys
import icebrewer
from icebrewer import server

def listening(self):
    missing = [
        m.name for m in pkgutil.iter_modules(icebrewer.__path__)
        if m.name != "__main__" and "icebrewer." + m.name not in sys.modules
    ]
    print("missing", missing)

server.ThreadingHTTPServer.serve_forever = listening
server.serve(None, 0, __import__("pathlib").Path("."))
"""
    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "missing []" in done.stdout, done.stdout + done.stderr
