"""The server with sign-in: what each kind of person is answered at each address,
and requests which no page of it would send."""

import json
import os
import secrets
import socket
import subprocess
import sys
from contextlib import contextmanager
from http.client import HTTPConnection
from threading import Thread

import pytest

from icebrewer import access, accounts, signin

JOB_AI = True  # With the tick and the requests of the job AI.

# Fake, made anew for each run.
PASSWORD = "test-only-" + secrets.token_hex(8)
# Turning a schedule on writes into the computer's own scheduler.
NOT_ON_THIS_COMPUTER = {"schedule_on", "schedule_off", "schedule_entry"}
KINDS = {
    "waiting": None,
    "viewer": "viewer",
    "editor": "editor",
    "admin": "admin",
    "audit_only": ["audit.view"],
    "run_without_edit": ["jobs.run"],
    "download": ["tables.download"],
    "maintain": ["tables.maintain"],
    "connections_only": ["connections.manage"],
}


def free_port():
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        return held.getsockname()[1]


def environment(home, **more):
    kept = {
        k: v
        for k, v in os.environ.items()
        # The switch is the module's: see job_ai in conftest.py. And the line in
        # which jobs wait is this process's own, not that of the whole machine.
        if not k.startswith("ICEBREWER_") or k in ("ICEBREWER_AI", "ICEBREWER_SHARED")
    }
    return dict(kept, HOME=str(home), **more)


class Server:
    def __init__(self, root, port):
        self.root = root
        self.host = f"127.0.0.1:{port}"
        self.cookie = f"icebrewer_{port}"

    def ask(self, method, path, body=None, token=None, headers=None, raw=None):
        sent = {"Host": self.host}
        if method == "POST":
            sent["Origin"] = f"http://{self.host}"
            sent["Content-Type"] = "application/json"
        if token:
            sent["Cookie"] = f"{self.cookie}={token}"
        sent.update(headers or {})
        connection = HTTPConnection(self.host, timeout=60)
        if raw is None and method == "POST":
            raw = json.dumps(body or {}).encode()
        sent = {k: v for k, v in sent.items() if v is not None}
        connection.putrequest(method, path, skip_host=True)
        for key, value in sent.items():
            connection.putheader(key, value)
        if raw is not None:
            connection.putheader("Content-Length", str(len(raw)))
        connection.endheaders(raw)
        answer = connection.getresponse()
        found = dict(answer.getheaders())
        # By name, as a browser keeps them.
        for cookie in answer.headers.get_all("Set-Cookie", []):
            name, _, value = cookie.partition("=")
            found[name] = value.partition(";")[0]
            found["Set-Cookie:" + name] = cookie
        return answer.status, found, answer.read()

    def post(self, path, body=None, token=None, **more):
        status, headers, data = self.ask("POST", path, body, token, **more)
        if headers.get("Content-Type", "").startswith("application/json"):
            data = json.loads(data)
        return status, data

    def token_of(self, headers):
        return headers[self.cookie]


@contextmanager
def serving(root, *flags, port=None, **env):
    port = port or free_port()
    process = subprocess.Popen(
        [sys.executable, "-c", "from icebrewer.cli import main; main()"]
        + ["--root", str(root), "ui", "--port", str(port)]
        + [f.format(port=port) for f in flags],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment(root, **env),
    )
    try:
        if not process.stdout.readline():
            raise RuntimeError(process.stderr.read().decode())
        # A pipe which nothing reads fills up and holds the server.
        for output in (process.stdout, process.stderr):
            Thread(target=output.read, daemon=True).start()
        yield Server(root, port)
    finally:
        process.kill()
        process.wait(timeout=30)


def signed_in(root, name, kind):
    """A session of a new account, made in the store as the pages would."""
    store = accounts.Store(root)
    if kind is None:
        token, _ = store.company_sign_in(
            dict(issuer="https://id.example", subject=name, name=name, groups=[])
        )
        return token
    role = kind
    if isinstance(kind, list):
        role = store.save_role(None, name, sorted(access.closed(kind)), None)
    user = store.add_user(name, role)
    token, _ = store.join(store.new_link(user), PASSWORD, "127.0.0.1")
    return token


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    root = tmp_path_factory.mktemp("project")
    flags = "--url", "http://127.0.0.1:{port}"
    with serving(root, *flags, ICEBREWER_ADMIN_PASSWORD=PASSWORD) as found:
        yield found


@pytest.fixture(scope="module")
def people(server):
    found = {name: signed_in(server.root, "p_" + name, kind) for name, kind in KINDS.items()}
    return found


def bodies(rule):
    """One request for each way in which an operation has a rule."""
    if not isinstance(rule, dict):
        return [{}]
    if "by" in rule:
        return [{rule["by"]: value} for value in rule["cases"]]
    if "if" in rule:
        return [{}, {rule["if"]: None}]
    return [{}]


@pytest.mark.parametrize("kind", KINDS)
def test_every_address_against_each_kind_of_person(server, people, kind):
    token = people[kind]
    store = accounts.Store(server.root)
    person = store.session(token)
    wrong = []
    for operation, rule in access.OPERATIONS.items():
        # These end the session or change what the next requests come as.
        # signin_off ends every company session.
        if operation in ("logout", "signout_all", "password", "link_company") or (
            operation == "signin_off" and person.admin
        ):
            continue
        if rule == "open":
            continue
        for body in bodies(rule):
            allowed = access.holds(person, access.needed(operation, body))
            if allowed and operation in NOT_ON_THIS_COMPUTER:
                continue
            status, said = server.post("/" + operation, body, token)
            turned = status == 401 or (status == 403 and "denied" in said)
            if turned == allowed:
                wrong.append((operation, body, status))
    assert not wrong


def test_what_the_roles_mean(server, people):
    """Written out, so that a wrong rule in the list does not pass by itself."""
    refused = [
        ("viewer", "/run", {}),
        ("viewer", "/save", {}),
        # An answer about changed tables can build a table anew: an editor's.
        ("run_without_edit", "/run", {"new_tables": "from-start", "shown": []}),
        ("run_without_edit", "/run", {"was": {"new": "old"}}),
        ("run_without_edit", "/run", {"from_start": True}),
        ("viewer", "/start", {}),
        ("viewer", "/python", {"op": "try"}),
        ("viewer", "/users_list", {}),
        ("viewer", "/audit_people", {}),
        ("editor", "/python", {"op": "save"}),
        ("editor", "/python", {"op": "try"}),
        ("editor", "/schedule_on", {}),
        ("editor", "/connections", {"action": "add"}),
        ("editor", "/users_add", {"name": "x", "role": "admin"}),
        ("editor", "/roles_save", {"name": "x", "permissions": []}),
        ("editor", "/signin_save", {"values": {}}),
        ("run_without_edit", "/save", {}),
        ("run_without_edit", "/start", {"filename": "a.yaml"}),
        ("audit_only", "/list", {}),
        ("audit_only", "/users_list", {}),
        ("waiting", "/list", {}),
        ("waiting", "/tables", {}),
    ]
    for kind, path, body in refused:
        assert server.post(path, body, people[kind])[0] == 403, (kind, path, body)
    for kind, path in [("viewer", "/list"), ("audit_only", "/audit_people")]:
        assert server.post(path, {}, people[kind])[0] == 200, (kind, path)


def test_nobody_signed_in(server):
    for operation, rule in access.OPERATIONS.items():
        if rule != "open":
            assert server.post("/" + operation)[0] == 401, operation
    for path in ("/nosuch", "/list?x=1", "/list/", "/"):
        assert server.post(path)[0] == 401, path


def test_an_address_without_a_rule_is_refused(server, people):
    for path in ("/nosuch", "/list?x=1", "/list/", "/", "/Users_list"):
        assert server.post(path, {}, people["admin"])[0] == 403, path


def test_the_body_of_a_stranger_is_not_read(server):
    status, _ = server.post("/save", raw=b"not json at all")
    assert status == 401
    big = b'{"name": "' + b"a" * signin.SMALL + b'"}'
    assert server.post("/login", raw=big)[0] == 413


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.example"},
        {"Host": "localhost"},
        {"Origin": "http://evil.example"},
        {"Origin": None},
        {"Content-Type": "text/plain"},
        {"Content-Type": "application/x-www-form-urlencoded"},
    ],
)
def test_requests_of_another_page(server, people, headers):
    status, _, data = server.ask(
        "POST", "/list", {}, people["admin"], headers=headers
    )
    assert status == 403 and b'"jobs"' not in data


def test_a_forwarded_host_is_not_believed(server, people):
    status, _ = server.post(
        "/list",
        {},
        people["admin"],
        headers={"Host": "evil.example", "X-Forwarded-Host": server.host},
    )
    assert status == 403


def test_health_needs_no_name(server):
    status, _, data = server.ask("GET", "/healthz", headers={"Host": "10.0.0.7"})
    assert (status, data) == (200, b"ok")


def test_the_cookie(server, people):
    token = people["viewer"]
    name = server.cookie
    for cookie in (
        f"{name}={token}; {name}=other",
        f"icebrewer={token}",
        f"{name}={token}x",
        f'{name}="{token}"',
    ):
        status, _ = server.post("/list", headers={"Cookie": cookie})
        assert status == 401, cookie


def test_signing_in_and_out(server):
    signed_in(server.root, "carol", "viewer")
    status, headers, _ = server.ask(
        "POST", "/login", {"name": "carol", "password": PASSWORD}
    )
    assert status == 200
    cookie = headers["Set-Cookie:" + server.cookie]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Path=/" in cookie
    token = server.token_of(headers)
    assert server.post("/list", {}, token)[0] == 200
    assert server.post("/logout", {}, token)[0] == 200
    assert server.post("/list", {}, token)[0] == 401


def test_the_first_password_must_be_changed_first(server):
    status, headers, data = server.ask(
        "POST", "/login", {"name": "admin", "password": PASSWORD}
    )
    assert status == 200 and json.loads(data)["mustChange"]
    token = server.token_of(headers)
    for path in ("/list", "/users_list", "/users_add", "/audit_people", "/nosuch"):
        status, said = server.post(path, {}, token)
        assert status == 403, path
    assert server.post("/me", {}, token)[1]["view"] == "password"
    new = PASSWORD + "-new"
    status, headers, _ = server.ask("POST", "/password", {"new": new}, token)
    assert status == 200
    assert server.post("/me", {}, token)[0] == 401
    assert server.post("/users_list", {}, server.token_of(headers))[0] == 200


def test_wrong_passwords_have_to_wait(server):
    body = {"name": "nobody-of-that-name", "password": "wrong-" + PASSWORD}
    found = [server.post("/login", body)[0] for _ in range(8)]
    assert found[0] == 403 and 429 in found


def test_another_persons_run(server, people):
    run_id = secrets.token_hex(16)
    # No such run: the answer says so to whoever asks.
    assert server.post("/ran", {"run_id": run_id}, people["editor"])[0] == 200


def test_the_record_holds_what_was_refused(server):
    # One who has been refused often has the rest counted on one row.
    token = signed_in(server.root, "once", "viewer")
    server.post("/users_list", {}, token)
    rows = accounts.Store(server.root).audit_list(days=1, kind="fail")["rows"]
    assert any(r["name"] == "once" and r["detail"] == "users_list" for r in rows)


@pytest.mark.parametrize(
    "flags",
    [
        ["--url", "http://127.0.0.1:{port}"],
        ["--url", "http://server.example"],
        ["--host", "0.0.0.0"],
        ["--no-sign-in"],
        ["--url", "https://a.example", "--publish-port", "{port}"],
        ["--trusted-proxy", "10.0.0.0/8"],
        ["--url", "https://a.example/sub"],
    ],
)
def test_a_start_which_would_be_unsafe_is_refused(tmp_path, flags):
    with pytest.raises(RuntimeError):
        with serving(tmp_path, *flags):
            pass


def test_one_own_computer_takes_the_documented_password(tmp_path):
    port = free_port()
    with serving(tmp_path, "--publish-port", "{port}", port=port) as server:
        status, said = server.post(
            "/login", {"name": "admin", "password": accounts.FIRST_PASSWORD}
        )
        assert status == 200 and said["mustChange"]
    # The same project opened to others must not keep it.
    with pytest.raises(RuntimeError):
        with serving(tmp_path, "--url", "https://a.example"):
            pass


def test_without_the_flags_nothing_is_new(tmp_path):
    with serving(tmp_path) as server:
        status, _, data = server.ask("GET", "/jobs")
        assert status == 200 and b'id="me"' not in data
        for path in ("/login", "/join", "/admin", "/healthz", "/oidc/start"):
            assert server.ask("GET", path)[0] == 404, path
        assert server.post("/list")[0] == 200
        assert not (tmp_path / ".icebrewer" / "access.db").exists()


def me_of(data):
    found = data.split(b'<script type="application/json" id="me">')
    return json.loads(found[1].split(b"</script>")[0]) if len(found) == 2 else None


@pytest.mark.parametrize(
    "kind, path, status, view",
    [
        ("viewer", "/jobs", 200, None),
        ("viewer", "/care", 200, None),
        ("viewer", "/connections", 403, "denied"),
        ("viewer", "/admin", 403, "denied"),
        ("editor", "/connections", 200, None),
        ("audit_only", "/admin", 200, None),
        ("audit_only", "/jobs", 403, "denied"),
        ("waiting", "/jobs", 403, "waiting"),
        ("connections_only", "/connections", 200, None),
        ("connections_only", "/history", 403, "denied"),
    ],
)
def test_pages_for_each_kind_of_person(server, people, kind, path, status, view):
    token = people[kind]
    found, _, data = server.ask("GET", path, token=token)
    me = me_of(data)
    assert (found, me["view"]) == (status, view)
    assert me["rules"] == access.RULES
    # The menu comes with the rail, and only a page which shows one has it.
    assert (b"<style>" in data) and me["signIn"]


def test_pages_for_nobody(server):
    for path in ("/", "/jobs", "/care", "/history", "/connections", "/admin"):
        status, headers, _ = server.ask("GET", path)
        assert status == 303 and headers["Location"].startswith("/login?next=")
    for path in ("/login", "/join"):
        status, _, data = server.ask("GET", path)
        assert status == 200 and me_of(data) is None, path


def test_the_next_page_stays_on_this_server():
    for said in ("//evil.example", "https://evil.example", "/\\evil", "/a\\b", "/ x"):
        assert signin._local(said) == "/jobs", said
    assert signin._local("/history?job=a") == "/history?job=a"


def test_a_stranger_behind_an_unnamed_proxy_shuts_out_nobody_else(server):
    """Everybody has one address there, so it is not counted."""
    signed_in(server.root, "dana", "viewer")
    for number in range(30):
        body = {"name": f"guess-{number}", "password": "wrong-" + PASSWORD}
        assert server.post("/login", body)[0] == 403
    assert server.post("/login", {"name": "dana", "password": PASSWORD})[0] == 200
    # The name which is guessed does wait.
    body = {"name": "guess-again", "password": "wrong-" + PASSWORD}
    assert 429 in [server.post("/login", body)[0] for _ in range(8)]


def test_behind_a_named_proxy_each_address_counts(tmp_path):
    flags = "--url", "http://127.0.0.1:{port}", "--trusted-proxy", "127.0.0.1"
    with serving(tmp_path, *flags, ICEBREWER_ADMIN_PASSWORD=PASSWORD) as server:

        def tried(name, address):
            body = {"name": name, "password": "wrong-" + PASSWORD}
            return server.post("/login", body, headers={"X-Forwarded-For": address})[0]

        found = [tried(f"guess-{n}", "203.0.113.9") for n in range(30)]
        assert 429 in found
        assert tried("admin", "203.0.113.10") == 403


def test_a_known_browser_does_not_wait_for_a_strangers_guesses(server):
    signed_in(server.root, "erin", "viewer")
    right = {"name": "erin", "password": PASSWORD}
    status, headers, _ = server.ask("POST", "/login", right)
    assert status == 200
    known = "; ".join(
        f"{name}={value}"
        for name, value in headers.items()
        if name.startswith(server.cookie + "_k")
    )
    assert known
    wrong = {"name": "erin", "password": "wrong-" + PASSWORD}
    assert 429 in [server.post("/login", wrong)[0] for _ in range(20)]
    assert server.post("/login", right)[0] == 429
    assert server.post("/login", right, headers={"Cookie": known})[0] == 200
    # It is good for this name and for nothing else.
    assert server.post("/list", headers={"Cookie": known})[0] == 401


def test_half_a_character_is_answered_not_dropped(server):
    raw = b'{"name": "a\\ud800", "password": "x"}'
    assert server.post("/login", raw=raw)[0] == 400


def test_a_new_password_gives_the_browser_a_new_known_cookie(server):
    signed_in(server.root, "finn", "viewer")
    right = {"name": "finn", "password": PASSWORD}
    _, first, _ = server.ask("POST", "/login", right)
    name = next(n for n in first if n.startswith(server.cookie + "_k"))
    change = {"current": PASSWORD, "new": PASSWORD + "-next"}
    kept = {"Cookie": f"{server.cookie}={first[server.cookie]}; {name}={first[name]}"}
    status, after, _ = server.ask("POST", "/password", change, headers=kept)
    assert status == 200 and after[name] != first[name]
    wrong = {"name": "finn", "password": "wrong-" + PASSWORD}
    assert 429 in [server.post("/login", wrong)[0] for _ in range(20)]
    right["password"] = change["new"]
    known = {"Cookie": f"{name}={after[name]}"}
    assert server.post("/login", right, headers=known)[0] == 200


def test_a_time_is_set_only_by_one_who_may_also_run_the_job(server):
    """A job given a time runs by itself, so changing jobs alone sets none."""
    editor = signed_in(server.root, "times_edit", ["jobs.edit"])
    path = server.root / "icebrewer-schedule.yaml"
    for body in (
        {"changes": {"daily": {"daily": "03:00"}}},
        {"changes": {"daily": None}},
        {"text": 'timezone: UTC\njobs:\n  daily: {daily: "03:00"}\n'},
    ):
        status, said = server.post("/schedule_save", body, editor)
        assert (status, said["denied"]) == (403, "jobs.run")
    assert not path.exists()
    both = signed_in(server.root, "times_both", ["jobs.edit", "jobs.run"])
    assert server.post("/schedule_save", {"changes": {}}, both)[0] != 403


def test_the_record_says_whose_schedule_was_changed(server):
    person = signed_in(server.root, "times_record", ["jobs.edit", "jobs.run"])
    changes = {"first": {"daily": "03:00"}, "job.second": None, "all": None}
    server.post("/schedule_save", {"changes": changes}, person)
    rows = accounts.Store(server.root).audit_list(days=1)["rows"]
    rows = [r for r in rows if r["action"] == "schedule_save"]
    rows = [r for r in rows if r["name"] == "times_record"]
    assert sorted((r["job"] or "", r["detail"] or "") for r in rows) == [
        ("", "all"),
        ("first", ""),
        ("second", ""),
    ]
