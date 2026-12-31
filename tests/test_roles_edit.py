"""The ticks of Viewer and Editor can be changed; a removed one stops working."""

import pytest

from icebrewer import access, accounts
from test_signin import PASSWORD, serving, signed_in

JOB_AI = True  # With the tick and the requests of the job AI.

STAFF = [dict(value="staff", role="editor")]


@pytest.fixture
def server(tmp_path):
    flags = "--url", "http://127.0.0.1:{port}"
    with serving(tmp_path, *flags, ICEBREWER_ADMIN_PASSWORD=PASSWORD) as found:
        yield found


@pytest.fixture
def people(server):
    found = {
        kind: signed_in(server.root, "p_" + kind, kind)
        for kind in ("viewer", "editor", "admin")
    }
    found["grouped"] = accounts.Store(server.root).company_sign_in(
        dict(issuer="https://id.example", subject="g", name="g", groups=["staff"]),
        rules=STAFF,
    )[0]
    return found


def listed(server, people, ident):
    status, answer = server.post("/roles_list", {}, people["admin"])
    assert status == 200
    return next(r for r in answer["roles"] if r["id"] == ident)


def save(server, people, ident, ticks, who="admin", **more):
    body = dict(id=ident, name=ident, permissions=sorted(ticks))
    body["version"] = listed(server, people, ident)["version"]
    return server.post("/roles_save", {**body, **more}, people[who])


def status(server, people, who, path, body=None):
    return server.post(path, body or {}, people[who])[0]


def me(server, people, who):
    return set(server.post("/me", {}, people[who])[1]["permissions"])


def test_a_removed_tick_stops_the_next_request(server, people):
    for who in ("editor", "grouped"):
        assert status(server, people, who, "/resume_all") != 403
    ticks = access.ROLES["editor"] - {"jobs.run"}
    assert save(server, people, "editor", ticks)[0] == 200
    for who in ("editor", "grouped"):
        assert status(server, people, who, "/resume_all") == 403, who
        assert me(server, people, who) == ticks, who
    found = listed(server, people, "editor")
    assert set(found["permissions"]) == ticks
    assert found["editable"] and found["changed"]


def test_every_tick_can_go(server, people):
    assert save(server, people, "viewer", [])[0] == 200
    assert listed(server, people, "viewer")["permissions"] == []
    assert me(server, people, "viewer") == set()
    assert status(server, people, "viewer", "/list") == 403


def test_an_added_tick_works_and_reset_takes_it_back(server, people):
    python = dict(op="try")
    assert status(server, people, "editor", "/python", python) == 403
    ticks = access.ROLES["editor"] | {"python.write"}
    assert save(server, people, "editor", ticks)[0] == 200
    for who in ("editor", "grouped"):
        assert status(server, people, who, "/python", python) != 403, who
    version = listed(server, people, "editor")["version"]
    body = dict(id="editor", version=version)
    assert server.post("/roles_reset", body, people["admin"]) == (200, {"ok": True})
    for who in ("editor", "grouped"):
        assert status(server, people, who, "/python", python) == 403, who
    found = listed(server, people, "editor")
    assert set(found["permissions"]) == access.ROLES["editor"]
    assert not found["changed"] and found["version"] > version


def test_what_a_tick_needs_comes_with_it(server, people):
    assert save(server, people, "viewer", ["python.write"])[0] == 200
    assert me(server, people, "viewer") == access.closed(["python.write"])


def test_saving_the_starting_ticks_is_no_change(server, people):
    assert save(server, people, "viewer", access.ROLES["viewer"])[0] == 200
    assert not listed(server, people, "viewer")["changed"]


def test_both_roles_of_a_person_count(server, people):
    store = accounts.Store(server.root)
    both = store.session(people["grouped"])
    store.set_role(both.id, "viewer")
    assert save(server, people, "viewer", ["audit.view"])[0] == 200
    # The role given by hand is the one in force, with the ticks as they are now.
    assert me(server, people, "grouped") == {"audit.view"}


def test_what_stays_fixed(server, people):
    admin = listed(server, people, "admin")
    assert not admin["editable"] and not admin["changed"]
    assert save(server, people, "admin", [])[0] == 409
    assert save(server, people, "editor", [], name="Writer")[0] == 409
    assert save(server, people, "editor", [], name="viewer")[0] == 409
    for ident in ("viewer", "editor", "admin"):
        body = dict(id=ident)
        assert server.post("/roles_delete", body, people["admin"])[0] == 409
    version = listed(server, people, "admin")["version"]
    body = dict(id="admin", version=version)
    assert server.post("/roles_reset", body, people["admin"])[0] == 409
    own = save_own(server, people)
    body = dict(id=own, version=1)
    assert server.post("/roles_reset", body, people["admin"])[0] == 409
    for ident in ("viewer", "editor"):
        assert not listed(server, people, ident)["changed"]
    assert me(server, people, "admin") == set(access.PERMISSIONS)


def save_own(server, people):
    body = dict(name="own", permissions=["jobs.view"])
    status, answer = server.post("/roles_save", body, people["admin"])
    assert status == 200
    found = listed(server, people, answer["id"])
    assert found["editable"] and not found["changed"]
    return answer["id"]


def test_only_an_admin(server, people):
    for who in ("viewer", "editor", "grouped"):
        assert save(server, people, "editor", access.PERMISSIONS, who=who)[0] == 403
        body = dict(id="editor", version=1)
        assert server.post("/roles_reset", body, people[who])[0] == 403
    assert server.post("/roles_reset", dict(id="editor", version=1))[0] == 401
    assert not listed(server, people, "editor")["changed"]


def test_a_save_of_an_older_version_is_refused(server, people):
    old = listed(server, people, "editor")["version"]
    assert save(server, people, "editor", ["jobs.view"])[0] == 200
    for version in (old, None):
        assert save(server, people, "editor", [], version=version)[0] == 409
        body = dict(id="editor", version=version)
        assert server.post("/roles_reset", body, people["admin"])[0] == 409
    assert listed(server, people, "editor")["permissions"] == ["jobs.view"]


def test_the_record_names_the_ticks(server, people):
    assert save(server, people, "viewer", ["jobs.view"])[0] == 200
    version = listed(server, people, "viewer")["version"]
    body = dict(id="viewer", version=version)
    assert server.post("/roles_reset", body, people["admin"])[0] == 200
    entries = server.post("/audit_list", {}, people["admin"])[1]["rows"]
    said = {e["action"]: (e["name"], e["detail"]) for e in entries}
    before = sorted(access.ROLES["viewer"])
    assert said["roles_save"] == ("p_admin", f"viewer: {before} → ['jobs.view']")
    assert said["roles_reset"] == ("p_admin", f"viewer: ['jobs.view'] → {before}")


def test_a_store_from_before_keeps_its_data(tmp_path):
    """The store has no new table or column: one without kept ticks is old."""
    store = accounts.Store(tmp_path)
    token = signed_in(tmp_path, "old", "editor")
    assert store.session(token).permissions == access.ROLES["editor"]
    assert [r["changed"] for r in store.roles()] == [False, False, False]
    store.save_role("editor", None, ["jobs.view"], 1)
    assert store.session(token).permissions == {"jobs.view"}
    assert store.session(token).name == "old"
