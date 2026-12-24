"""Only synthetic profiles, loopback servers and a fake password store."""

import io
import json
import subprocess
import sys
from http.client import HTTPConnection
from threading import Thread

import pytest

from icebrewer import cli, connections as c, database, i18n, jobs, secret_store, server
from icebrewer.i18n import translate_error

ACCESS = secret_store.access  # The real one, before a test fakes it.
MARKER = "private-marker-7498"
ENTRY = dict(
    action="add",
    name="shop_db",
    kind="postgres",
    host="localhost",
    user="reader",
    database="shop",
    secret=MARKER,
    tls=False,
)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(tmp_path)
    for k in ("HOME", "PYICEBERG_HOME"):
        monkeypatch.setenv(k, str(home))
    for k in ("AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE"):
        monkeypatch.setenv(k, str(home / k))
    for k in (
        "ICEBREWER_CATALOG",
        "ICEBREWER_CONNECTION_SHOP_DB",
        "AWS_PROFILE",
        "AWS_DEFAULT_PROFILE",
        "AWS_ACCESS_KEY_ID",
        "AWS_ENDPOINT_URL",
        "AWS_ENDPOINT_URL_S3",
    ):
        monkeypatch.delenv(k, raising=False)
    store = {}

    def fake(root, item, op, value):
        key = (str(root), json.dumps(item, sort_keys=True))
        if op == "set":
            store[key] = value
        elif key not in store:
            raise secret_store.Unavailable()
        elif op == "delete":
            del store[key]
        else:
            return store[key]

    monkeypatch.setattr(secret_store, "access", fake)
    monkeypatch.setattr(database, "postgres", lambda *args: None)
    monkeypatch.setattr(database, "mysql", lambda *args: None)
    return store


def test_leaks_and_jobs(tmp_path, isolated, capsys, caplog):
    responses = []

    def action(**values):
        values["revision"] = server.request(None, "connections", {}, tmp_path)[
            "revision"
        ]
        result = server.request(None, "connections", values, tmp_path)
        responses.append(result)
        return result

    action(**ENTRY)
    action(action="test", name="shop_db")
    path = tmp_path / "orders.yaml"
    path.write_text("collect:\n  orders: {connection: shop_db, table: shop.orders}\n")
    jobs.apply(tmp_path, path, validate=False)
    assert action(action="remove", name="shop_db") == {"confirm": ["orders"]}
    assert isolated
    assert not action(action="remove", name="shop_db", confirm=["orders"])["items"]
    assert not isolated
    assert MARKER not in json.dumps(responses) + caplog.text + str(capsys.readouterr())
    for f in tmp_path.rglob("*"):
        if f.is_file():
            assert MARKER.encode() not in f.read_bytes()


@pytest.mark.parametrize(
    "change",
    [
        {"host": "new.example"},
        {"port": 4000},
        {"user": "other"},
        {"kind": "mysql"},
        {"tls": True},
        {"database": "other"},
    ],
)
def test_reenter(tmp_path, change, isolated):
    c.handle(tmp_path, ENTRY)
    with pytest.raises(ValueError, match="secret again"):
        c.handle(tmp_path, dict(ENTRY, **change, action="edit", secret=""))
    assert len(isolated) == 1


@pytest.mark.parametrize(
    "item",
    [
        dict(name="data", kind="catalog", endpoint="https://catalog.example"),
        dict(
            name="data",
            kind="s3",
            endpoint="https://objects.example",
            bucket="orders",
            user="reader",
        ),
    ],
)
def test_endpoint(tmp_path, item):
    c.handle(tmp_path, dict(item, action="add", anyway=True, secret=MARKER))
    with pytest.raises(ValueError, match="secret again"):
        c.handle(
            tmp_path, dict(item, action="edit", endpoint="https://elsewhere.example")
        )
    if item["kind"] == "catalog":
        c.handle(tmp_path, dict(action="use", name="data"))
        assert c.catalog(tmp_path) == "data"
        assert c.rest(tmp_path, "data")["token"] == MARKER


def test_profiles_and_precedence(tmp_path, monkeypatch):
    c.handle(tmp_path, ENTRY)
    home = tmp_path / "home"
    (home / "AWS_CONFIG_FILE").write_text(
        "[profile team]\naws_secret_access_key = " + MARKER + "\n"
    )
    monkeypatch.setenv("PYICEBERG_CATALOG__WAREHOUSE__TOKEN", MARKER)
    monkeypatch.setenv(
        "ICEBREWER_CONNECTION_SHOP_DB", "mysql://reader:" + MARKER + "@localhost/shop"
    )
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    d = c.listing(tmp_path)
    assert {"team", "warehouse", "shop_db"} <= {r["name"] for r in d["items"]}
    assert MARKER not in json.dumps(d)
    assert all(r["origin"] != "saved" for r in d["items"] if r["name"] == "shop_db")
    c.handle(tmp_path, dict(action="use", name="warehouse", origin="profile"))
    assert c.catalog(tmp_path) == "local"
    monkeypatch.setattr(database, "mysql", lambda options, *args: options["host"])
    with c.project(tmp_path):
        assert database.read(dict(connection="shop_db", table="orders")) == "localhost"


def test_store_unavailable(tmp_path, monkeypatch):
    def locked(*args):
        raise secret_store.Unavailable()

    monkeypatch.setattr(secret_store, "access", locked)
    with pytest.raises(ValueError, match="ICEBREWER_CONNECTION_SHOP_DB") as err:
        c.handle(tmp_path, ENTRY)
    assert "저장소" in translate_error(str(err.value), "ko")
    assert not c.listing(tmp_path)["items"]


@pytest.mark.parametrize(
    "backend", ["keyring.backends.null.Keyring", "keyrings.alt.file.PlaintextKeyring"]
)
def test_backend_refused(monkeypatch, backend):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", backend)
    with pytest.raises(secret_store.Unavailable):
        secret_store.backend()


def test_tamper_and_duplicate(tmp_path):
    c.handle(tmp_path, ENTRY)
    with pytest.raises(ValueError, match="in use"):
        c.handle(tmp_path, ENTRY)
    with pytest.raises(ValueError, match="letter"):
        c.handle(tmp_path, dict(ENTRY, name="<invalid>"))
    path = tmp_path / ".icebrewer/connections.json"
    path.write_text(path.read_text().replace("localhost", "other.example"))
    with c.project(tmp_path), pytest.raises(ValueError, match="locked"):
        c.db_item("shop_db")


@pytest.mark.parametrize(
    "error,match",
    [
        (ImportError(), "uv pip install 'icebrewer\\[postgres\\]'"),
        (PermissionError("permission " + MARKER), "permissions"),
        (ConnectionRefusedError(MARKER), "port"),
    ],
)
def test_failure(tmp_path, error, match, monkeypatch):
    def fail(*args):
        raise error

    monkeypatch.setattr(database, "postgres", fail)
    response = c.handle(tmp_path, ENTRY)
    assert MARKER not in str(response)
    assert __import__("re").search(match, response["failure"])
    assert c.handle(tmp_path, dict(ENTRY, anyway=True))["items"]


def test_cli(tmp_path, monkeypatch, capsys):
    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["icebrewer", "connections", *args, "--json"])
        cli.main()
        output = capsys.readouterr()
        assert MARKER not in str(output)
        return json.loads(output.out)

    clean = {k: v for k, v in ENTRY.items() if k not in {"secret", "name", "action"}}
    monkeypatch.setattr(
        sys, "stdin", io.StringIO(json.dumps(clean) + "\n" + MARKER + "\n")
    )
    assert invoke("add", "shop_db", "--stdin")["ok"]
    assert invoke("list")["items"][0]["name"] == "shop_db"
    assert invoke("test", "shop_db")["ok"]
    assert invoke("remove", "shop_db", "--yes")["ok"]


@pytest.mark.parametrize("lang,expected", [("en", "Deleted"), ("ko", "삭제")])
def test_cli_remove_message(tmp_path, monkeypatch, capsys, lang, expected):
    c.handle(tmp_path, ENTRY)
    monkeypatch.setattr(
        sys,
        "argv",
        ["icebrewer", "--lang", lang, "connections", "remove", "shop_db", "--yes"],
    )
    cli.main()
    assert capsys.readouterr().out.strip() == expected


def test_origin_and_host(tmp_path, monkeypatch):
    def once(http):
        host = "127.0.0.1:" + str(http.server_port)
        for h, o, code in (
            (host, "http://elsewhere.invalid", 403),
            ("elsewhere.invalid", "http://" + host, 403),
            (host, "http://" + host, 200),
        ):
            t = Thread(target=http.handle_request)
            t.start()
            client = HTTPConnection(*http.server_address, timeout=60)
            try:
                client.request(
                    "POST",
                    "/connections",
                    json.dumps(ENTRY),
                    {"Origin": o, "Host": h, "Content-Type": "application/json"},
                )
                r = client.getresponse()
                assert r.status == code
                assert MARKER not in r.read().decode()
                if code == 403:
                    assert not c.listing(tmp_path)["items"]
            finally:
                client.close()
                t.join()

    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", once)
    server.serve(None, 0, tmp_path)


def test_saved_db_run(tmp_path, monkeypatch, caplog):
    import pyarrow as pa

    c.handle(tmp_path, ENTRY)

    def read(options, *args):
        if options["password"] != MARKER:
            raise AssertionError("wrong credential")
        return pa.table({"id": [1]})

    monkeypatch.setattr(database, "postgres", read)
    path = tmp_path / "job.yaml"
    path.write_text("collect:\n  orders: {connection: shop_db, table: orders}\n")
    jobs.apply(tmp_path, path)
    report = jobs.run(tmp_path, "job")
    assert report["steps"]["orders"]["rows"] == 1
    assert MARKER not in str(report) + caplog.text
    assert all(
        MARKER.encode() not in f.read_bytes()
        for f in tmp_path.rglob("*")
        if f.is_file()
    )


def test_s3_and_catalog_loopback(tmp_path, monkeypatch, caplog):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    pytest.importorskip("botocore")
    calls = []

    class Service(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            calls.append("bucket")
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            if self.headers.get("Authorization") != "Bearer " + MARKER:
                self.send_error(401)
                return
            calls.append(self.path)
            data = json.dumps(
                {"defaults": {}, "overrides": {}}
                if self.path.startswith("/v1/config")
                else {"namespaces": []}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Service) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            endpoint = f"http://127.0.0.1:{server.server_port}"
            for kind, extras in [
                ("s3", dict(user="reader", bucket="samples")),
                ("catalog", {}),
            ]:
                result = c.handle(
                    tmp_path,
                    dict(
                        action="add",
                        name=kind,
                        kind=kind,
                        endpoint=endpoint,
                        tls=False,
                        secret=MARKER,
                        **extras,
                    ),
                )
                assert "failure" not in result
                assert MARKER not in str(result) + caplog.text
            with c.project(tmp_path):
                assert c.aws("samples").meta.endpoint_url == endpoint
                monkeypatch.setenv("AWS_PROFILE", "other")
                assert c.aws("samples") is None
            assert "bucket" in calls and "/v1/namespaces" in calls
        finally:
            server.shutdown()
            worker.join()


def test_listing_and_open_never_contact_secret_store(tmp_path, monkeypatch, capsys):
    c.handle(tmp_path, ENTRY)

    def forbidden(*args):
        pytest.fail("Reading connection metadata contacted the OS secret store")

    monkeypatch.setattr(secret_store, "access", forbidden)
    assert c.listing(tmp_path)["items"][0]["protected"]
    assert server.request(None, "connections", {}, tmp_path)["items"]
    c.handle(tmp_path, dict(ENTRY, action="edit", anyway=True, secret=""))
    assert c.handle(tmp_path, dict(action="remove", name="shop_db")) == {"confirm": []}
    monkeypatch.setattr(sys, "argv", ["icebrewer", "connections", "list"])
    cli.main()
    assert "shop_db" in capsys.readouterr().out

    def page(http):
        t = Thread(target=http.handle_request)
        t.start()
        client = HTTPConnection(*http.server_address, timeout=60)
        try:
            client.request("GET", "/connections")
            response = client.getresponse()
            assert response.status == 200
            assert MARKER not in response.read().decode()
        finally:
            client.close()
            t.join()

    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", page)
    server.serve(None, 0, tmp_path)


def test_transform_only_uses_saved_database_snapshot(tmp_path, monkeypatch):
    import pyarrow as pa
    from icebrewer import engine

    c.handle(tmp_path, ENTRY)
    monkeypatch.setattr(database, "postgres", lambda *args: pa.table({"id": [1, 2]}))
    path = tmp_path / "saved.yaml"
    path.write_text("""collect:
  orders: {connection: shop_db, table: orders, save_raw: raw.orders}
transform:
  valid: {from: orders, filter: id > 1}
serve:
  shop.result: {from: valid, mode: overwrite}
""")
    jobs.apply(tmp_path, path)
    first = jobs.run(tmp_path, "saved")["steps"]["orders"]
    assert first["raw_status"] == "rawSaved"

    def forbidden(*args, **kwargs):
        pytest.fail("Transform-only run accessed the original database or secret store")

    monkeypatch.setattr(secret_store, "access", forbidden)
    monkeypatch.setattr(database, "read", forbidden)
    transform = engine.transform

    def inspect(*args, **kwargs):
        run = jobs.logs(tmp_path, "saved", "retry")
        assert run["steps"]["orders"]["raw_status"] == "rawUsed"
        assert run["steps"]["orders"]["rows"] == 2
        return transform(*args, **kwargs)

    monkeypatch.setattr(engine, "transform", inspect)
    jobs.run(tmp_path, "saved", "retry", transform_only=True)
    history = jobs.logs(tmp_path, "saved", "retry")["steps"]
    assert history["orders"]["snapshot"] == first["snapshot"]
    assert history["orders"]["raw_status"] == "rawUsed"
    assert history["publish"]["rows"] == 1


def test_export_uses_project_catalog(tmp_path, monkeypatch):
    import pyarrow as pa
    from icebrewer import export, storage

    cat = storage.catalog(tmp_path)
    cat.create_namespace("shop")
    data = pa.table({"id": [1]})
    cat.create_table("shop.orders", data.schema).append(data)
    c.handle(
        tmp_path,
        dict(
            action="add",
            name="warehouse",
            kind="catalog",
            endpoint="https://catalog.example",
            secret=MARKER,
            anyway=True,
        ),
    )
    c.handle(tmp_path, dict(action="use", name="warehouse"))
    used = []

    def saved(name, properties):
        used.append(name)
        assert properties["token"] == MARKER
        return cat

    monkeypatch.setattr(c, "saved_catalog", saved)
    output = io.BytesIO()
    result = export.write(tmp_path, "shop.orders", output, ".csv")
    assert result["rows"] == 1 and MARKER not in str(result)
    assert used == ["warehouse"]
    assert b"1" in output.getvalue()


@pytest.mark.parametrize("scheme", ["postgresql", "mysql"])
@pytest.mark.parametrize("separator", ["/", "#", "?"])
def test_invalid_url_diagnostics(tmp_path, monkeypatch, scheme, separator):
    monkeypatch.setenv(
        "ICEBREWER_CONNECTION_SHOP_DB",
        f"{scheme}://reader:{MARKER}{separator}tail@localhost/shop",
    )
    step = dict(type="database", connection="shop_db", query="SELECT 1")
    result = server.request(None, "schema", dict(steps={"a": step}, key="a"), tmp_path)
    expected = "Expected a PostgreSQL or MySQL connection URL"
    assert result["error"] == expected
    with pytest.raises(database.SourceError) as err:
        database.read(step)
    assert str(err.value) == expected


def test_history_error_redacts_catalog_token(tmp_path, monkeypatch):
    monkeypatch.setenv("PYICEBERG_CATALOG__TEST__TOKEN", MARKER)

    def fail(*args):
        raise ValueError("Bearer " + MARKER)

    monkeypatch.setattr(server, "history", fail)
    path = tmp_path / "a.yaml"
    path.write_text("collect: {a: a.csv}")
    assert server.request(path, "open", {})["history_error"] == "Bearer [redacted]"


def test_credential_redaction(monkeypatch):
    from urllib.parse import quote_plus
    from icebrewer.privacy import diagnostic

    password = MARKER + " /:end"
    credential = "test:" + password
    monkeypatch.setenv("PYICEBERG_CATALOG__TEST__CREDENTIAL", credential)
    for token in (credential, password, quote_plus(credential), quote_plus(password)):
        assert diagnostic("echo " + token) == "echo [redacted]"


def test_saved_catalog_error(tmp_path, monkeypatch):
    from requests import Response

    c.handle(
        tmp_path,
        dict(
            action="add",
            name="warehouse",
            kind="catalog",
            endpoint="https://catalog.example",
            secret=MARKER,
            anyway=True,
        ),
    )
    c.handle(tmp_path, dict(action="use", name="warehouse"))

    def respond(session, request, **kwargs):
        response = Response()
        response.request = request
        if "/v1/config" in request.url:
            response.status_code = 200
            data = {"defaults": {}, "overrides": {}}
        else:
            response.status_code = 403
            data = {
                "error": {
                    "type": "denied",
                    "code": 403,
                    "message": request.headers["Authorization"],
                }
            }
        response._content = json.dumps(data).encode()
        return response

    monkeypatch.setattr("requests.Session.send", respond)
    path = tmp_path / "a.yaml"
    path.write_text("collect: {a: a.csv}\nserve: {qa.out: {from: a, mode: append}}")
    result = server.request(path, "open", {})
    assert "Bearer [redacted]" in result["history_error"]
    assert MARKER not in str(result)


def test_capitals_name_the_same_connection(tmp_path, isolated):
    added = c.handle(tmp_path, dict(ENTRY, name="Shop_DB"))
    assert [v["name"] for v in added["items"]] == ["shop_db"]
    with pytest.raises(ValueError, match="in use"):
        c.handle(tmp_path, dict(ENTRY, name="SHOP_db"))
    c.handle(tmp_path, dict(ENTRY, name="SHOP_DB", action="edit", database="other"))
    c.handle(tmp_path, dict(action="test", name="Shop_DB"))
    c.handle(tmp_path, dict(action="remove", name="SHOP_DB", confirm=[]))
    assert c.listing(tmp_path)["items"] == [] and not isolated


def test_capitals_choose_a_saved_catalog(tmp_path, monkeypatch):
    entry = dict(
        action="add",
        name="Lake",
        kind="catalog",
        endpoint="http://localhost:1/catalog",
        tls=False,
        anyway=True,
    )
    c.handle(tmp_path, entry)
    assert c.handle(tmp_path, dict(action="use", name="LAKE"))["catalog"] == "lake"
    monkeypatch.setenv("ICEBREWER_CATALOG", "Lake")
    assert c.rest(tmp_path, c.catalog(tmp_path))["uri"].endswith("/catalog")
    assert c.handle(tmp_path, dict(action="use", name="Local"))["catalog"] == "local"


@pytest.mark.parametrize("key", ["connHost", "connLogin", "connPermission"])
def test_every_failure_of_a_connection_test_is_korean(key):
    said = translate_error(i18n.strings("en")[key], "ko")
    assert said == i18n.strings("ko")[key]


# What requests says when nothing answers: the address is part of the words.
REFUSED = (
    "HTTPConnectionPool(host='{host}', port={port}): Max retries exceeded with url: "
    "{path}/v1/config (Caused by NewConnectionError(\"HTTPConnection(host='{host}', "
    "port={port}): Failed to establish a new connection: [Errno 61] Connection "
    'refused"))'
)


@pytest.mark.parametrize(
    "words, key",
    [
        (REFUSED.format(host="127.0.0.1", port=40100, path=""), "connPort"),
        (REFUSED.format(host="127.0.0.1", port=54030, path=""), "connPort"),
        (REFUSED.format(host="castles.local", port=9, path=""), "connPort"),
        (REFUSED.format(host="a.local", port=9, path="/permissions"), "connPort"),
        ("401 Client Error: Unauthorized for url: http://a.local:9/v1/config", "connLogin"),
        ("UnauthorizedError: (401) token expired", "connLogin"),
        ("403 Client Error: Forbidden for url: http://a.local:9/v1/config", "connPermission"),
        ("SSL validation failed for https://a.local/ wrong version", "connTLS"),
        ("ForbiddenError: ACCESS_DENIED: no grant on the warehouse", "connPermission"),
        ("RESTError 400: AccessDeniedException: not allowed", "connPermission"),
        ("BadRequestError: access_denied", "connPermission"),
    ],
)
def test_the_address_does_not_decide_why_a_test_failed(
    tmp_path, monkeypatch, words, key
):
    def refused(*args):
        raise OSError(words)

    monkeypatch.setattr(c, "saved_catalog", refused)
    item = dict(name="lake", kind="catalog", endpoint="http://localhost:9", warehouse="")
    with pytest.raises(ValueError) as failed:
        c.probe(tmp_path, item)
    assert str(failed.value) == i18n.strings("en")[key]


@pytest.mark.parametrize(
    "text", ["{", "[]", '{"items": []}', '{"items": {"a": 1}, "catalog": "local"}']
)
def test_a_damaged_connections_file_is_named(tmp_path, text):
    (tmp_path / ".icebrewer").mkdir()
    (tmp_path / ".icebrewer/connections.json").write_text(text)
    with pytest.raises(ValueError, match="connections.json"):
        c.listing(tmp_path)


def test_a_test_without_a_name_asks_for_one(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "postgresql://u@localhost:1/x")
    argv = ["icebrewer", "--root", str(tmp_path), "connections", "test"]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        cli.main()
    assert i18n.strings("en")["connName"] in capsys.readouterr().err


@pytest.mark.parametrize("closed", [".icebrewer", ".icebrewer/connections.lock"])
def test_a_project_which_cannot_be_written_names_the_file(tmp_path, closed):
    c.handle(tmp_path, ENTRY)
    mode = (tmp_path / closed).stat().st_mode
    (tmp_path / closed).chmod(mode & 0o555)
    try:
        with pytest.raises(ValueError) as failed:
            c.handle(tmp_path, dict(action="use", name="local"))
        assert c.safe_error(failed.value) == i18n.strings("en")["connState"]
    finally:
        (tmp_path / closed).chmod(mode)


def test_remove_outside_a_terminal_says_to_add_yes(tmp_path, monkeypatch, capsys):
    c.handle(tmp_path, ENTRY)
    argv = ["icebrewer", "--root", str(tmp_path), "connections", "remove", "shop_db"]
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    with pytest.raises(SystemExit):
        cli.main()
    assert "--yes" in capsys.readouterr().err
    assert c.listing(tmp_path)["items"][0]["name"] == "shop_db"


class Keyring:
    def __init__(self):
        self.saved = {}

    def get_password(self, service, account):
        return self.saved.get(account)

    def set_password(self, service, account, value):
        self.saved[account] = value

    def delete_password(self, service, account):
        del self.saved[account]  # A real store raises for a missing item too.


def test_a_secret_which_is_gone_does_not_keep_the_connection(tmp_path, monkeypatch):
    store = Keyring()

    def child(args, input, **kwargs):
        reply = secret_store.perform(store, *json.loads(input))
        return subprocess.CompletedProcess(args, 0, json.dumps(reply), "")

    monkeypatch.setattr(secret_store, "access", ACCESS)
    monkeypatch.setattr(secret_store.subprocess, "run", child)
    c.handle(tmp_path, ENTRY)
    assert store.saved
    store.saved.clear()  # As after the project folder moved.
    with pytest.raises(ValueError, match="Enter the secret again"):
        c.handle(tmp_path, dict(action="test", name="shop_db"))
    uses = c.handle(tmp_path, dict(action="remove", name="shop_db"))["confirm"]
    c.handle(tmp_path, dict(action="remove", name="shop_db", confirm=uses))
    assert not c.listing(tmp_path)["items"]


def test_new_s3_without_a_secret_names_it(tmp_path):
    item = dict(action="add", name="samples", kind="s3", bucket="samples", secret="")
    with pytest.raises(ValueError, match="Enter the secret access key for samples"):
        c.handle(tmp_path, dict(item, endpoint="https://s3.example", user="reader"))


def test_testing_a_profile_which_is_not_rest_says_its_type(tmp_path, monkeypatch):
    monkeypatch.setenv("PYICEBERG_CATALOG__LAKE__TYPE", "glue")
    item = dict(kind="catalog", origin="profile", name="lake")
    with pytest.raises(ValueError) as err:
        c.probe(tmp_path, item)
    said = str(err.value)
    assert said.startswith("The profile is of type glue")
    assert "REST" in said
    assert c.safe_error(err.value) == said
    korean = translate_error(said, "ko")
    assert "glue" in korean and "REST 방식" in korean


@pytest.mark.parametrize(
    "answer,tls", [("n", False), ("No ", False), ("", True), ("y", True)]
)
def test_asked_for_tls(tmp_path, monkeypatch, answer, tls):
    import getpass
    from types import SimpleNamespace

    typed = iter(["postgres", "localhost", "", "reader", "shop", answer])
    monkeypatch.setattr("builtins.input", lambda prompt: next(typed))
    monkeypatch.setattr(getpass, "getpass", lambda prompt: MARKER)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    asked = []
    monkeypatch.setattr(
        c, "handle", lambda root, body: asked.append(body) or {"ok": True}
    )
    c.command(
        tmp_path, SimpleNamespace(action="add", name="db", stdin=False, lang="en")
    )
    assert asked[0]["tls"] is tls


@pytest.mark.parametrize(
    "answer,removed",
    [("y", True), ("Yes ", True), ("", False), ("n", False), ("yep", False)],
)
def test_asked_before_removing(tmp_path, monkeypatch, answer, removed):
    from types import SimpleNamespace

    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    asked = []

    def handle(root, body):
        asked.append(body)
        return {"ok": True} if "confirm" in body else {"confirm": []}

    monkeypatch.setattr(c, "handle", handle)
    args = SimpleNamespace(action="remove", name="db", yes=False, lang="en")
    if removed:
        c.command(tmp_path, args)
    else:
        with pytest.raises(ValueError):
            c.command(tmp_path, args)
    assert ("confirm" in asked[-1]) is removed
