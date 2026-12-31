import csv
import io
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from http.client import HTTPConnection

import pytest

from icebrewer import storage

PASSWORD = "fake-first-password-0001"
ICEBREWER = [sys.executable, "-c", "from icebrewer.cli import main; main()"]


@contextmanager
def serving(root, signed_in=False):
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        port = found.getsockname()[1]
    env = os.environ | {"HOME": str(root), "XDG_CONFIG_HOME": str(root / "c")}
    args = ["--root", str(root), "ui", "--port", str(port)]
    if signed_in:
        env["ICEBREWER_ADMIN_PASSWORD"] = PASSWORD
        args += ["--url", f"http://127.0.0.1:{port}"]
    process = subprocess.Popen(
        ICEBREWER + args,
        env=env,
        cwd=root,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(200):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        yield port
    finally:
        process.terminate()
        process.wait(10)


@pytest.fixture
def editor(tmp_path):
    with serving(tmp_path) as port:
        yield port


@contextmanager
def flood(port, count=300, start=b"GET / HTTP/1.1\r\nX-Slow: "):
    """So many requests of which only the start is ever sent."""
    held = []
    try:
        for n in range(count):
            if n % 16 == 0:
                time.sleep(0.05)  # The listen queue of a Mac is short.
            one = socket.create_connection(("127.0.0.1", port), timeout=5)
            one.sendall(start)
            held.append(one)
        time.sleep(1)
        yield held
    finally:
        for one in held:
            one.close()


def headers(port, cookie=None):
    said = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
    return said | ({"Cookie": cookie} if cookie else {})


def post(port, path, body, cookie=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=60)
    connection.request("POST", path, json.dumps(body), headers(port, cookie))
    answer = connection.getresponse()
    cookies = answer.headers.get_all("Set-Cookie", [])
    return answer.status, answer.read(), cookies


def signed_in(port):
    def session(cookies):
        name = f"icebrewer_{port}="
        return next(c.split(";")[0] for c in cookies if c.startswith(name))

    first = post(port, "/login", {"name": "admin", "password": PASSWORD})[2]
    new = {"new": "fake-second-password-0002"}
    return session(post(port, "/password", new, session(first))[2])


def slow_upload(port, cookie=None):
    """The status of a long body whose second half comes during a flood."""
    body = json.dumps({"query": ""}).encode() + b" " * (2 << 20)
    connection = HTTPConnection("127.0.0.1", port, timeout=30)
    connection.putrequest("POST", "/files")
    for name, value in headers(port, cookie).items():
        connection.putheader(name, value)
    connection.putheader("Content-Length", str(len(body)))
    connection.endheaders()
    connection.send(body[: len(body) // 2])
    time.sleep(0.5)
    with flood(port):
        connection.send(body[len(body) // 2 :])
        return connection.getresponse().status


def open_ones(held):
    still = 0
    for one in held:
        one.setblocking(False)
        try:
            still += one.recv(1) != b""
        except BlockingIOError:
            still += 1
        except OSError:
            pass
    return still


def test_half_sent_requests_do_not_add_up(editor):
    """Anyone can send a request a byte at a time, and each one held a thread
    and a file until the server had none left for anything else."""
    with flood(editor) as held:
        assert open_ones(held) <= 128
        with urllib.request.urlopen(f"http://127.0.0.1:{editor}/", timeout=5):
            pass


def test_half_sent_sign_ins_do_not_add_up(tmp_path):
    with serving(tmp_path, signed_in=True) as port:
        start = (
            f"POST /login HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            "Content-Type: application/json\r\nContent-Length: 9000\r\n\r\n{"
        ).encode()
        with flood(port, start=start) as held:
            assert open_ones(held) <= 128


def test_a_long_upload_is_not_cut(editor):
    assert slow_upload(editor) == 200


def test_a_long_upload_of_a_signed_in_person_is_not_cut(tmp_path):
    with serving(tmp_path, signed_in=True) as port:
        assert slow_upload(port, signed_in(port)) == 200


def test_a_download_is_not_cut_and_the_page_is_still_told(tmp_path):
    with (tmp_path / "rows.csv").open("w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["id", "pad"])
        writer.writerows([n, "x" * 60] for n in range(200_000))
    (tmp_path / "rows.yaml").write_text(
        "collect: {rows: rows.csv}\nserve:\n  qa.rows: {from: rows, mode: overwrite}\n"
    )
    env = os.environ | {"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / "c")}
    subprocess.run(
        ICEBREWER + ["--root", str(tmp_path), "run", "rows.yaml"],
        env=env,
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    with serving(tmp_path) as port:
        snapshot = storage.catalog(tmp_path).load_table("qa.rows").current_snapshot()
        connection = HTTPConnection("127.0.0.1", port, timeout=30)
        wanted = {"table": "qa.rows", "snapshot": str(snapshot.snapshot_id), "format": "csv"}
        connection.request("POST", "/export", json.dumps(wanted), headers(port))
        answer = connection.getresponse()
        start = answer.read(1024)
        with flood(port):
            # A page asks how a run goes while others send nothing whole.
            assert post(port, "/list", {})[0] == 200
            rest = answer.read()
    assert len(start) + len(rest) == int(answer.headers["Content-Length"])
    assert len(list(csv.reader(io.StringIO((start + rest).decode())))) == 200_001
