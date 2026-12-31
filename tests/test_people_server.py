"""Where a person is led, what the record keeps of a change, and who a run says
has started it, on a server with sign-in."""
# The fixtures are imported, so each test which asks for one "redefines" it.
# ruff: noqa: F811

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

from icebrewer import accounts, jobs, project_files
from test_signin import PASSWORD, environment, serving, signed_in

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    root = tmp_path_factory.mktemp("people")
    for name in ("orders.yaml", "orders.csv"):
        shutil.copy(EXAMPLES / name, root / name)
    flags = "--url", "http://127.0.0.1:{port}"
    with serving(root, *flags, ICEBREWER_ADMIN_PASSWORD=PASSWORD) as found:
        yield found


@pytest.fixture(scope="module")
def admin(server):
    return signed_in(server.root, "boss", "admin")


def block(page):
    """The person which the server has put into a page."""
    text = page.decode().split('<script type="application/json" id="me">')[1]
    return json.loads(text.split("</script>")[0])


@pytest.mark.parametrize(
    "ticks,first", [(["tables.view"], "/care"), (["audit.view"], "/admin")]
)
def test_the_bare_address_leads_to_the_first_screen_allowed(server, ticks, first):
    token = signed_in(server.root, "only_" + ticks[0].replace(".", "_"), ticks)
    status, headers, _ = server.ask("GET", "/", token=token)
    assert (status, headers.get("Location")) == (303, first)
    # A screen which was asked for is refused, and offers that one instead.
    status, _, page = server.ask("GET", "/connections", token=token)
    assert status == 403 and block(page)["home"] == first


def test_a_person_who_may_open_nothing_is_offered_no_screen(server):
    store = accounts.Store(server.root)
    role = store.save_role(None, "nothing", [], None)
    token = signed_in_as(store, "nobody", role)
    status, _, page = server.ask("GET", "/", token=token)
    assert status == 403 and block(page)["home"] is None


def signed_in_as(store, name, role):
    user = store.add_user(name, role)
    token, _ = store.join(store.new_link(user), PASSWORD, "127.0.0.1")
    return token


def entries(server, admin, action):
    status, found = server.post("/audit_list", {"days": 1}, admin)
    assert status == 200
    return [r["detail"] for r in found["rows"] if r["action"] == action]


def test_the_record_keeps_names_of_roles(server, admin):
    status, made = server.post(
        "/roles_save", {"name": "Night duty", "permissions": ["jobs.run"]}, admin
    )
    assert status == 200
    server.post("/users_add", {"name": "min", "role": "viewer"}, admin)
    user = accounts.Store(server.root)
    person = next(u for u in user.users() if u["name"] == "min")
    server.post("/users_role", {"id": person["id"], "role": made["id"]}, admin)
    assert "min: viewer → Night duty" in entries(server, admin, "users_role")
    server.post(
        "/roles_delete", {"id": made["id"], "move_to": "viewer"}, admin
    )
    # The name stays after the role is gone.
    assert "Night duty → viewer" in entries(server, admin, "roles_delete")


def test_an_entry_of_before_names_a_role_which_is_still_there(server, admin):
    store = accounts.Store(server.root)
    role = store.save_role(None, "Old hands", ["jobs.view"], None)
    store.record("cli", "users_role", "change", detail=f"seo: viewer → {role}")
    assert "seo: viewer → Old hands" in entries(server, admin, "users_role")


def test_the_record_keeps_the_new_value_of_a_server_setting(server, admin):
    for setting, value in (("memory", "1GB"), ("parallel", 2)):
        revision = server.post("/" + setting, {}, admin)[1]["revision"]
        body = {"value": value, "revision": revision}
        assert not server.post("/" + setting, body, admin)[1].get("error")
    assert entries(server, admin, "memory") == ["memory=1GB"]
    assert entries(server, admin, "parallel") == ["parallel=2"]
    server.post("/signin_passwords", {"value": "all"}, admin)
    assert entries(server, admin, "signin_passwords") == ["all"]


def test_the_record_keeps_company_settings_and_no_secret(server, admin):
    values = {
        "provider": "keycloak",
        "issuer": "https://sso.example.test/r",
        "client_id": "icebrewer-app",
    }
    status, said = server.post("/signin_save", {"values": values}, admin)
    assert status == 200, said
    (detail,) = entries(server, admin, "signin_save")
    assert "client_id=icebrewer-app" in detail and "client_secret" not in detail


def test_the_page_of_a_run_says_who_started_it(server, admin):
    editor = signed_in(server.root, "doyun", "editor")
    file = server.root / "orders.yaml"
    item = dict(
        id=project_files.job_id(file),
        path=str(file.resolve()),
        version=file.read_text(encoding="utf-8"),
    )
    jobs.register(server.root, item["id"], candidate=item, expected="missing")
    job, run_id = item["id"], uuid4().hex
    revision = jobs.applied(jobs.lookup(server.root, job))
    status, said = server.post(
        "/start",
        {"job": job, "run_id": run_id, "revision": revision, "detach": True},
        editor,
    )
    assert status == 200 and not said.get("error"), said
    asked = {"job": job, "run_id": run_id}
    for _ in range(200):
        if server.post("/history_run", asked, admin)[1].get("status") == "success":
            break
        time.sleep(0.1)
    assert server.post("/history_run", asked, admin)[1]["by"] == {"name": "doyun"}
    # Without the record the name is not said.
    assert "by" not in server.post("/history_run", asked, editor)[1]


def test_sign_in_settings_are_in_the_record_only_for_who_manages_them(server, admin):
    status, made = server.post(
        "/roles_save", {"name": "Record only", "permissions": ["audit.view"]}, admin
    )
    assert status == 200, made
    reader = signed_in(server.root, "rec", made["id"])
    values = dict(provider="keycloak", client_id="shown-to-admins",
                  issuer="http://127.0.0.1:1/realm")
    assert server.post("/signin_save", {"values": values}, admin)[0] == 200

    def saved(token):
        rows = server.post("/audit_list", {}, token)[1]["rows"]
        return next(r for r in rows if r["action"] == "signin_save")

    assert "shown-to-admins" in saved(admin)["detail"]
    found = saved(reader)
    assert found["detail"] is None and found["name"] == "boss"
    assert "shown-to-admins" not in json.dumps(server.post("/audit_people", {}, reader)[1])


def test_help_says_that_a_published_port_has_sign_in(tmp_path):
    found = subprocess.run(
        [sys.executable, "-c", "from icebrewer.cli import main; main()"]
        + ["--lang", "en", "ui", "--help"],
        capture_output=True,
        text=True,
        env=environment(tmp_path, COLUMNS="200"),
        check=True,
    ).stdout
    assert "with sign-in on" in found
    assert "without authentication" not in found
