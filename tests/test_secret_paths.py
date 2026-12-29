"""No configured secret reaches a person, by any route and in any spelling.

The real command line and editor server run against a stub catalog that quotes
every secret back, and against closed ports.
"""

import base64
import html
import json
import os
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, quote_plus
from urllib.request import Request, urlopen

import pytest

from icebrewer import server

ROOT = Path(__file__).resolve().parents[1]

# Special characters in each, so that every spelling differs from the raw one.
CATALOG_PASSWORD = "uri/Pw@9:k#& +x%q"
CATALOG_TOKEN = "tok/En+7= &z"
QUERY_SECRET = "qry/Se+c=r&t "
S3_KEY_ID = "AKIALEAKTEST0001"
S3_SECRET = "s3/Sec+ret=key&1"
S3_SESSION = "sess/Tok+en==&2"
DATABASE_PASSWORD = "db p@ss/w?rd#%3"
DATABASE_QUERY = "dbq+Se&c=ret 4"
WEBHOOK_PATH = "hookPathSecret5"
PROFILE_PASSWORD = "file/Pw+6 &y"
SECRETS = [
    CATALOG_PASSWORD,
    CATALOG_TOKEN,
    QUERY_SECRET,
    S3_KEY_ID,
    S3_SECRET,
    S3_SESSION,
    DATABASE_PASSWORD,
    DATABASE_QUERY,
    WEBHOOK_PATH,
    PROFILE_PASSWORD,
]


def spellings(secret):
    encoded = {quote(secret), quote(secret, safe=""), quote_plus(secret)}
    for text in list(encoded):
        parts = text.split("%")
        encoded.add(parts[0] + "".join("%" + p[:2].lower() + p[2:] for p in parts[1:]))
    return {
        secret,
        *encoded,
        json.dumps(secret)[1:-1],
        repr(secret)[1:-1],
        html.escape(secret),
    }


# The catalog URI's user and password also travel as a Basic header.
BASIC = base64.b64encode(f"svc:{CATALOG_PASSWORD}".encode()).decode()


def found(text):
    hit = {s for s in SECRETS if any(v in text for v in spellings(s))}
    return sorted(hit | ({"basic header"} if BASIC in text else set()))


def closed_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


DELIVERED = []


class Echo(BaseHTTPRequestHandler):
    """A catalog, object store and webhook that quote everything they know."""

    def log_message(self, *args):
        pass

    def answer(self):
        port = self.server.server_address[1]
        if self.path == "/" + WEBHOOK_PATH:
            length = int(self.headers.get("Content-Length", 0))
            DELIVERED.append(self.rfile.read(length).decode())
        if self.path.startswith("/v1/config"):
            status, body = 200, {"defaults": {}, "overrides": {}}
        else:
            said = [f"Authorization: {self.headers.get('Authorization')}"]
            for secret in SECRETS:
                said += sorted(spellings(secret))
            said.append(
                f"http://svc:{quote(CATALOG_PASSWORD, safe='')}@127.0.0.1:{port}"
                f"/v1?token={quote_plus(QUERY_SECRET)}"
            )
            said.append(
                f"postgresql://admin:{DATABASE_PASSWORD}@127.0.0.1:1/shop"
                f"?password={DATABASE_QUERY}"
            )
            message = "cannot serve " + " | ".join(said)
            status = 500
            body = {"error": {"message": message, "type": "ServerError", "code": 500}}
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = answer


@pytest.fixture(scope="module")
def stub():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def environment(tmp_path, catalog, port, dead):
    uri = f"http://svc:{quote(CATALOG_PASSWORD, safe='')}@127.0.0.1:{port}"
    database = (
        f"postgresql://admin:{quote(DATABASE_PASSWORD, safe='')}@127.0.0.1:{dead}/shop"
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("PYICEBERG_", "AWS_", "ICEBREWER_"))
    }
    env.update(
        HOME=str(tmp_path),
        PYICEBERG_HOME=str(tmp_path),
        PYTHONPATH=str(ROOT),
        AWS_CONFIG_FILE=str(tmp_path / "aws-config"),
        AWS_SHARED_CREDENTIALS_FILE=str(tmp_path / "aws-credentials"),
        AWS_EC2_METADATA_DISABLED="true",
        ICEBREWER_CATALOG=catalog,
        ICEBREWER_SHARED=os.environ["ICEBREWER_SHARED"],
        PYICEBERG_CATALOG__SIDE__URI=(
            f"http://127.0.0.1:{dead}/api?token={quote_plus(QUERY_SECRET)}"
        ),
        AWS_ACCESS_KEY_ID=S3_KEY_ID,
        AWS_SECRET_ACCESS_KEY=S3_SECRET,
        AWS_SESSION_TOKEN=S3_SESSION,
        AWS_DEFAULT_REGION="us-east-1",
        AWS_ENDPOINT_URL_S3=f"http://127.0.0.1:{port}",
        ICEBREWER_WEBHOOK_TEAM=f"http://127.0.0.1:{port}/{WEBHOOK_PATH}",
        ICEBREWER_CONNECTION_SHOP=database,
        ICEBREWER_CONNECTION_QUERY=database.replace(
            f":{quote(DATABASE_PASSWORD, safe='')}@", "@"
        )
        + f"?password={quote_plus(DATABASE_QUERY)}",
    )
    # A second catalog kept in the profile file, not in the environment.
    (tmp_path / ".pyiceberg.yaml").write_text(
        "catalog:\n  other:\n    uri: "
        f"http://u:{quote(PROFILE_PASSWORD, safe='')}@127.0.0.1:{dead}\n"
    )
    if catalog == "remote":
        env.update(
            PYICEBERG_CATALOG__REMOTE__URI=uri,
            PYICEBERG_CATALOG__REMOTE__TOKEN=CATALOG_TOKEN,
        )
    return env


JOB = """name: Orders
notify: {to: team, on: [failure]}
collect:
  orders: orders.csv
serve:
  shop.orders: {from: orders, mode: overwrite}
"""
SOURCES = {
    "database": "{connection: shop, table: public.orders}",
    "query-string": "{connection: query, table: public.orders}",
    "s3": "s3://leak-bucket/orders.csv",
    "iceberg": "{table: shop.source}",
}
# Every command that reads a catalog, database, store or job history.
COMMANDS = [
    ["run", "job.yaml"],
    ["run", "job.yaml", "--resume"],
    ["verify", "job.yaml"],
    ["verify", "job.yaml", "--against", "other.yaml"],
    ["apply", "job.yaml"],
    ["list"],
    ["logs", "job"],
    ["lineage", "job.yaml"],
    ["lineage", "job.yaml", "shop.orders.id"],
    ["history", "shop.orders"],
    ["rollback", "shop.orders", "1"],
    ["export", "shop.orders", "out.csv"],
    ["search", "shop.orders", "text"],
    ["connections", "list"],
    ["connections", "test", "shop"],
    ["test-connection", "query"],
    ["notify", "test", "team"],
]


def command_line(tmp_path, env, args):
    done = subprocess.run(
        [sys.executable, "-c", "from icebrewer.cli import main; main()", *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return done.stdout + done.stderr


class Editor:
    def __init__(self, tmp_path, env, lang):
        self.log = tmp_path / "server.log"
        with self.log.open("w") as errors:
            self.process = subprocess.Popen(
                [sys.executable, "-u", "-c", "from icebrewer.cli import main; main()"]
                + ["ui", "job.yaml", "--port", "0", "--lang", lang],
                cwd=tmp_path,
                env=env,
                stdout=subprocess.PIPE,
                stderr=errors,
                text=True,
            )
        self.url = self.process.stdout.readline().strip().rstrip("/")

    def post(self, action, body):
        origin = "http://" + self.url.split("/")[2]
        request = Request(
            f"{origin}/{action}",
            json.dumps(body).encode(),
            {"Content-Type": "application/json", "Origin": origin},
        )
        try:
            with urlopen(request, timeout=60) as response:
                return response.read().decode(errors="replace")
        except HTTPError as exc:
            return exc.read().decode(errors="replace")

    def close(self):
        self.process.terminate()
        rest = self.process.communicate(timeout=90)[0]
        return rest + self.log.read_text()


def editor_reads(editor):
    """Every editor request that can carry an error, by the screen that sends it."""
    seen = {}
    opened = json.loads(editor.post("open", {}) or "{}")
    seen["open and history"] = json.dumps(opened)
    steps = opened.get("steps", {})
    revision = opened.get("revision")
    load = next((k for k, s in steps.items() if s["type"] == "load"), None)
    source = next((k for k, s in steps.items() if s["type"] != "load"), None)
    body = {"steps": steps, "revision": revision, "job": None}
    asked = {**body, "tab": "t", "read": "all", "date": None}
    calls = {
        "preview": ("flow", {**asked, "seq": 1}),
        "preview rows": ("flow_rows", {"tab": "t", "seen": 1, "key": source}),
        "compare": ("flow", {**asked, "seq": 2, "against": "other.yaml"}),
        "run": ("run", body),
        "resume": ("run", {**body, "resume": True}),
        "save": ("save", body),
        "lineage": ("lineage", body),
        "append risk": ("append-risk", body),
        "progress": ("progress", body),
        "jobs list": ("list", {}),
        "restore": (
            "rollback",
            {**body, "key": load, "table": "shop.orders", "snapshot": "1"},
        ),
        "export": ("export", {"table": "shop.orders", "format": "csv"}),
        "search": ("search", {"table": "shop.orders", "query": "text"}),
        "snapshot rows": ("snapshot_rows", {"table": "shop.orders", "snapshot": "1"}),
        "table list": ("tables", {}),
        "table details": ("table", {"name": "shop.orders"}),
        "incoming": ("incoming", {"doc": {"steps": steps}, "target": load}),
        "columns": ("schema", {"steps": steps, "key": source}),
        "step input": (
            "step_input",
            {**body, "key": load, "mode": "columns", "load": True},
        ),
        "connections": ("connections", {}),
    }
    for name, (action, payload) in calls.items():
        seen[name] = editor.post(action, payload)
    listed = json.loads(seen["connections"])
    for item in ("shop", "query"):
        seen[f"connection test {item}"] = editor.post(
            "connections",
            {"action": "test", "name": item, "revision": listed.get("revision")},
        )
    jobs = json.loads(seen["jobs list"]).get("jobs", [])
    for job in jobs:
        run = (job.get("last") or {}).get("run_id")
        if run:
            seen["past run"] = editor.post("past", {"job": job["id"], "run_id": run})
    return seen


# The commands that read the job's sources. The catalog cases run them all.
SOURCE_COMMANDS = COMMANDS[:4] + COMMANDS[5:7]


@pytest.mark.parametrize(
    "catalog,source",
    [
        ("remote", "file"),
        ("closed", "file"),
        ("remote", "iceberg"),
        ("local", "database"),
        ("local", "query-string"),
        ("local", "s3"),
    ],
)
def test_no_secret_reaches_a_person(tmp_path, stub, catalog, source):
    dead = closed_port()
    env = environment(
        tmp_path,
        "local" if catalog == "local" else "remote",
        dead if catalog == "closed" else stub,
        dead,
    )
    (tmp_path / "orders.csv").write_text("id\n1\n")
    job = JOB
    if source != "file":
        job = job.replace("orders: orders.csv", "orders: " + SOURCES[source])
    (tmp_path / "job.yaml").write_text(job)
    (tmp_path / "other.yaml").write_text(job)
    leaks = {}

    def check(where, text):
        if hit := found(text):
            leaks[where] = hit

    for args in COMMANDS if source == "file" else SOURCE_COMMANDS:
        variants = [[], ["--json"]]
        if args[0] in ("run", "verify"):
            variants.append(["--lang", "ko"])
        for extra in variants:
            check(
                "cli " + " ".join(args + extra),
                command_line(tmp_path, env, args + extra),
            )
    editor = Editor(tmp_path, env, "en")
    try:
        for where, text in editor_reads(editor).items():
            check("editor " + where, text)
    finally:
        check("server log", editor.close())
    # Stored history, logs, drafts and anything else left in the project.
    for path in tmp_path.rglob("*"):
        if path.is_file() and path.name != ".pyiceberg.yaml":
            check(f"file {path.name}", path.read_bytes().decode(errors="replace"))
    if catalog == "remote":
        # What failed and where it failed are still there to act on.
        shown = command_line(tmp_path, env, ["run", "job.yaml"])
        for useful in (f"127.0.0.1:{stub}", "shop", "cannot serve", "[redacted]"):
            assert useful in shown, shown[-2000:]
    for body in DELIVERED:
        check("notification", body)
    DELIVERED.clear()
    assert not leaks, "\n".join(f"{k}: {v}" for k, v in leaks.items())


def test_a_cut_reason_keeps_no_part_of_a_secret(monkeypatch):
    """The short form is cut at 30 characters, so it redacts first."""
    secret = "s3cr3t-Token-4f9a1c77d2"
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", secret)
    for shorten in (server.short_failure, server.list_failure):
        text = shorten(f"Refused by the store: {secret} is not valid here", "en")
        assert secret[:6] not in text, shorten.__name__
