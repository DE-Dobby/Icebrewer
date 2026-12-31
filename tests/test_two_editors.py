"""Two administrators at once, a settings file, a link which was joined and a
record which grows while it is read."""

from types import SimpleNamespace

import pytest

from icebrewer import accounts, signin

PASSWORD = "plainly-fake-pass-1"
RULE = dict(value="/admins", role="admin")


@pytest.fixture
def server(tmp_path, monkeypatch):
    kept = {}

    def keyring(root, record, operation="get", value=None):
        if operation == "set":
            kept[record[-1]] = value
        return kept.get(record[-1])

    monkeypatch.setattr(accounts.secret_store, "access", keyring)
    found = signin.SignIn(tmp_path, signin.settings(url="https://a.example"))
    found.store.first_admin(PASSWORD, False)
    return found


def do(server, operation, body, permissions=()):
    who = SimpleNamespace(permissions=frozenset(permissions))
    handler = SimpleNamespace(language=lambda: "en")
    # The record keeps the command line's name for whoever did it here.
    server.done = lambda *a: dict(ok=True)
    return getattr(server, "do_" + operation)(handler, who, body, [])


def refused(server, operation, body):
    with pytest.raises(accounts.Refused) as found:
        do(server, operation, body)
    assert found.value.status == 409
    return found.value.key


def test_a_role_given_meanwhile_is_not_overwritten(server):
    ident = server.store.add_user("haneul", "viewer")
    server.store.set_role(ident, "editor")  # A colleague.
    body = dict(id=ident, role="admin", was="viewer")
    assert refused(server, "users_role", body) == "personChanged"
    assert server.named(ident)["role"] == "editor"
    do(server, "users_role", body | dict(was="editor"))
    assert server.named(ident)["role"] == "admin"


def test_group_rules_saved_meanwhile_are_not_overwritten(server):
    server.store.save_group_rules([RULE])  # A colleague.
    body = dict(rules=[dict(value="/mine", role="viewer")], was=[])
    assert refused(server, "signin_rules", body) == "rulesChanged"
    assert server.store.group_rules() == [RULE]
    do(server, "signin_rules", body | dict(was=[RULE]))
    assert server.store.group_rules() == body["rules"]


def test_settings_saved_meanwhile_are_not_overwritten_or_turned_on(server):
    values = dict(
        provider="keycloak", issuer="https://sso.example.test/r", client_id="mine"
    )
    mine = do(server, "signin_get", {})["version"]
    theirs = do(
        server,
        "signin_save",
        dict(values=values | dict(client_id="theirs"), version=mine),
    )["version"]
    body = dict(values=values, version=mine, secret="fake-secret-value")
    assert refused(server, "signin_save", body) == "signinChanged"
    assert server.store.signin("draft")["client_id"] == "theirs"
    assert refused(server, "signin_enable", dict(version=mine)) == "signinChanged"
    assert do(server, "signin_save", body | dict(version=theirs))["version"] != theirs


def test_with_a_settings_file_the_password_rule_is_not_changed(tmp_path):
    config = tmp_path / "auth.toml"
    config.write_text(
        'provider = "keycloak"\nissuer = "https://sso.example.test/r"\n'
        'client_id = "icebrewer"\n'
    )
    found = signin.SignIn(
        tmp_path, signin.settings(url="https://a.example", auth_config=config)
    )
    found.store.first_admin(PASSWORD, False)
    assert refused(found, "signin_passwords", dict(value="all")) == "setInFile"


def test_a_joined_link_leads_to_the_first_screen_of_the_person(server, monkeypatch):
    audit = server.store.save_role(None, "record only", ["audit.view"])
    link = server.store.new_link(server.store.add_user("nari", audit))
    monkeypatch.setattr(server, "address", lambda handler: "127.0.0.1")
    monkeypatch.setattr(server, "now_known", lambda *a: None)
    monkeypatch.setattr(server, "signed_in", lambda token: "")
    assert do(server, "join", dict(token=link, password=PASSWORD))["next"] == "/admin"


def test_older_entries_neither_repeat_nor_skip_when_new_ones_come(server):
    for number in range(5):
        server.store.record("cli", "save", "change", job=f"job{number}")
    first = server.store.audit_list(limit=2)["rows"]
    server.store.record("cli", "save", "change", job="newer")
    last = first[-1]
    older = server.store.audit_list(limit=10, before=(last["time"], last["id"]))
    assert [r["job"] for r in first + older["rows"]] == [
        f"job{n}" for n in (4, 3, 2, 1, 0)
    ]
    body = dict(before=[last["time"], last["id"]])
    found = do(server, "audit_list", body, ["jobs.view"])["rows"]
    assert [r["job"] for r in found] == ["job2", "job1", "job0"]
