import multiprocessing
import os
import re
import secrets
import sqlite3
import stat
import threading
import time

import pytest

from icebrewer import accounts
from icebrewer.accounts import FIRST_PASSWORD, Refused, Store
from icebrewer.state import StoreError

PASSWORD = "plainly-fake-" + secrets.token_hex(4)
OTHER = "another-fake-" + secrets.token_hex(4)
HERE = "127.0.0.1"


@pytest.fixture(autouse=True)
def cheap(monkeypatch):
    monkeypatch.setattr(accounts, "N", 2**4)


@pytest.fixture
def store(tmp_path):
    found = Store(tmp_path)
    found.first_admin(None, True)
    return found


def refused(key, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.key == key
    return error.value


def admin(store):
    """The admin with a password of its own, and its session."""
    token, _ = store.sign_in("admin", FIRST_PASSWORD, HERE)
    return store.change_password(token, PASSWORD)


def person(store, name, role="viewer"):
    user = store.add_user(name, role)
    token, found = store.join(store.new_link(user), PASSWORD, HERE)
    return user, token


def test_nothing_is_made_by_looking(tmp_path):
    store = Store(tmp_path)
    assert store.users() == [] and store.session("x") is None
    assert store.signin() is None and store.group_rules() == []
    assert store.password_sign_in() == "all" and store.link_name("x") is None
    assert store.take_pending("a", "b") is None
    store.record("cli", "password_reset", "change")
    store.record("schedule", "run", "run")
    assert store.audit_people()["people"] == []
    assert not list(tmp_path.iterdir())


def test_the_store_is_its_owners_alone(tmp_path):
    old = os.umask(0)
    try:
        Store(tmp_path).first_admin(None, True)
    finally:
        os.umask(old)
    path = tmp_path / ".icebrewer" / "access.db"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.chmod(0o644)
    Store(tmp_path).users()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_link_is_not_a_store(tmp_path):
    (tmp_path / ".icebrewer").mkdir()
    (tmp_path / "elsewhere").write_bytes(b"")
    (tmp_path / ".icebrewer" / "access.db").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ValueError):
        Store(tmp_path).first_admin(None, True)
    assert not (tmp_path / "elsewhere").read_bytes()


def test_a_damaged_store_refuses(store):
    store.path.write_bytes(b"not a database" * 100)
    for call in (
        lambda: store.sign_in("admin", FIRST_PASSWORD, HERE),
        lambda: store.session("x"),
        lambda: store.first_admin(None, True),
        store.users,
    ):
        with pytest.raises(StoreError):
            call()


def test_a_store_of_something_else_refuses(tmp_path):
    (tmp_path / ".icebrewer").mkdir()
    db = sqlite3.connect(tmp_path / ".icebrewer" / "access.db")
    db.execute("CREATE TABLE other(x)")
    db.close()
    with pytest.raises(StoreError):
        Store(tmp_path).first_admin(None, True)


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anything")
def test_a_read_only_store_lets_nobody_in(store):
    token = admin(store)
    store.path.chmod(0o400)
    try:
        with pytest.raises(StoreError):
            store.sign_in("admin", PASSWORD, HERE)
        with pytest.raises(StoreError):
            store.record("cli", "password_reset", "change")
        assert store.session(token).name == "admin"  # Reading alone goes on.
    finally:
        store.path.chmod(0o600)


def test_first_password(tmp_path):
    store = Store(tmp_path)
    refused("firstPasswordNeeded", store.first_admin, None, False)
    refused("firstPasswordNeeded", store.first_admin, FIRST_PASSWORD, False)
    refused("passwordShort", store.first_admin, "short", False)
    refused("passwordShort", store.first_admin, "", True)
    assert store.users() == []
    assert store.first_admin(None, True) == "new"
    assert store.first_admin(PASSWORD, True) == "unchanged"  # Read once only.
    refused("wrongSignIn", store.sign_in, "admin", PASSWORD, HERE)
    token, found = store.sign_in("Admin", FIRST_PASSWORD, HERE)
    assert found.must_change and found.admin


def test_opening_to_others_takes_the_documented_password_away(store):
    token, _ = store.sign_in("admin", FIRST_PASSWORD, HERE)
    link = store.new_link(store.users()[0]["id"])
    refused("firstPasswordNeeded", store.first_admin, None, False)
    assert store.first_admin(PASSWORD, False) == "unchanged"
    assert store.session(token) is None and store.link_name(link) is None
    refused("wrongSignIn", store.sign_in, "admin", FIRST_PASSWORD, HERE)
    assert store.sign_in("admin", PASSWORD, HERE)[1].must_change


def test_change_of_the_first_password(store):
    token, _ = store.sign_in("admin", FIRST_PASSWORD, HERE)
    other, _ = store.sign_in("admin", FIRST_PASSWORD, HERE)
    refused("passwordShort", store.change_password, token, "eleven-char")
    refused("passwordDocumented", store.change_password, token, FIRST_PASSWORD)
    fresh = store.change_password(token, PASSWORD)
    assert store.session(token) is None and store.session(other) is None
    assert not store.session(fresh).must_change
    refused("signedOut", store.change_password, other, OTHER)
    # Nothing brings the documented password back, nor lets it be chosen.
    assert store.first_admin(None, False) is None
    assert store.first_admin(OTHER, True) is None
    refused("wrongSignIn", store.sign_in, "admin", FIRST_PASSWORD, HERE)
    refused(
        "passwordDocumented", store.change_password, fresh, FIRST_PASSWORD, PASSWORD
    )
    refused("passwordDocumented", store.reset_password, "admin", FIRST_PASSWORD)
    changed = [
        r for r in store.audit_list()["rows"] if r["action"] == "password_changed"
    ]
    assert changed[0]["detail"] == HERE


def test_a_given_first_password_must_change_too(tmp_path):
    store = Store(tmp_path)
    store.first_admin(PASSWORD, False)
    token, found = store.sign_in("admin", PASSWORD, HERE)
    assert found.must_change
    refused("passwordSame", store.change_password, token, PASSWORD)


def test_of_several_first_sign_ins_one_takes_the_account(store):
    tokens = [store.sign_in("admin", FIRST_PASSWORD, HERE)[0] for _ in range(4)]
    won, lost, start = [], [], threading.Barrier(4)

    def change(token, number):
        start.wait()
        try:
            won.append(store.change_password(token, PASSWORD + str(number)))
        except Refused as error:
            lost.append(error.key)

    threads = [
        threading.Thread(target=change, args=(t, i)) for i, t in enumerate(tokens)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(won) == 1 and lost == ["signedOut"] * 3
    assert store.session(won[0]) and not any(store.session(t) for t in tokens)


def _first(root):
    accounts.N = 2**4
    return Store(root).first_admin(None, True)


def test_two_processes_make_one_admin(tmp_path):
    with multiprocessing.get_context("spawn").Pool(3) as pool:
        said = pool.map(_first, [tmp_path] * 6)
    assert sorted(said) == ["new"] + ["unchanged"] * 5
    assert [u["name"] for u in Store(tmp_path).users()] == ["admin"]


def test_wrong_passwords_wait(store):
    for _ in range(5):
        refused("wrongSignIn", store.sign_in, "admin", OTHER, HERE)
    error = refused("signInWait", store.sign_in, "admin", FIRST_PASSWORD, HERE)
    assert error.status == 429 and error.wait >= 1
    # From another address the account is not locked.
    assert store.sign_in("admin", FIRST_PASSWORD, "10.0.0.2")


def test_an_address_which_guesses_names_waits(store):
    for number in range(20):
        refused("wrongSignIn", store.sign_in, f"nobody{number}", OTHER, HERE)
    refused("signInWait", store.sign_in, "admin", FIRST_PASSWORD, HERE)


def test_right_passwords_never_add_up(store):
    for _ in range(30):
        store.sign_in("admin", FIRST_PASSWORD, HERE)


def test_a_password_changed_while_it_is_checked(store, monkeypatch):
    real = accounts.verified

    def slow(password, kept):
        found = real(password, kept)
        monkeypatch.setattr(accounts, "verified", real)
        store.reset_password("admin", OTHER)
        return found

    monkeypatch.setattr(accounts, "verified", slow)
    refused("wrongSignIn", store.sign_in, "admin", FIRST_PASSWORD, HERE)


def test_sessions_end(store, monkeypatch):
    token = admin(store)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + accounts.IDLE + 1)
    assert store.session(token) is None
    monkeypatch.setattr(time, "time", real)
    token, _ = store.sign_in("admin", PASSWORD, HERE)
    for step in range(1, 40):  # Used every eleven hours, for two weeks and no more.
        monkeypatch.setattr(time, "time", lambda step=step: real() + step * 3600 * 11)
        if not store.session(token):
            break
    assert step * 11 == 341
    assert store.session(123) is None and store.session("") is None


def test_link_is_used_once(store):
    user = store.add_user("sora", "editor")
    old = store.new_link(user)
    link = store.new_link(user)
    assert store.link_name(old) is None and store.link_name(link) == "sora"
    refused("passwordShort", store.join, link, "short", HERE)
    token, found = store.join(link, PASSWORD, HERE)
    assert found.roles == ("editor",) and not found.must_change and not found.company
    refused("linkUsed", store.join, link, OTHER, HERE)


def test_disable_ends_everything_and_admin_stays(store):
    user, token = person(store, "taeho")
    link = store.new_link(user)
    store.disable(user, True)
    assert store.session(token) is None and store.link_name(link) is None
    refused("wrongSignIn", store.sign_in, "taeho", PASSWORD, HERE)
    refused("accountDisabled", store.new_link, user)
    first = next(u for u in store.users() if u["name"] == "admin")["id"]
    refused("adminFixed", store.disable, first, True)
    refused("adminFixed", store.set_role, first, "viewer")
    refused("adminFixed", store.set_role, first, None)


def test_names(store):
    store.add_user("Sora", "viewer")
    refused("nameTaken", store.add_user, "sora", "viewer")
    refused("nameTaken", store.add_user, "ADMIN", "viewer")
    refused("nameTaken", store.add_user, "schedule", "viewer")
    refused("nameInvalid", store.add_user, "a\nb", "viewer")
    refused("nameInvalid", store.add_user, "  ", "viewer")
    refused("roleGone", store.add_user, "nari", "nothing")


def test_a_role_changes_while_in_use(store):
    role = store.save_role(None, "당직", ["jobs.run", "tables.view"])
    _, token = person(store, "sora", role)
    assert store.session(token).permissions == {"jobs.view", "jobs.run", "tables.view"}
    assert store.session(token).role_name == "당직"
    store.save_role(role, "당직", ["tables.view"], 1)
    assert store.session(token).permissions == {"tables.view"}
    refused("roleChanged", store.save_role, role, "당직", [], 1)
    refused("unknownPermission", store.save_role, None, "x", ["admin"])
    refused("roleNameTaken", store.save_role, None, "Editor", [])
    refused("roleFixed", store.save_role, "viewer", "mine", [], 1)
    refused("roleFixed", store.delete_role, "admin")
    error = refused("roleInUse", store.delete_role, role)
    assert error.words["people"] == 1
    refused("roleInUse", store.delete_role, role, role)
    refused("roleGone", store.delete_role, role, "nothing")
    store.delete_role(role, "viewer")
    assert store.session(token).roles == ("viewer",)
    refused("roleGone", store.set_role, _id(store, "sora"), role)


def _id(store, name):
    return next(u["id"] for u in store.users() if u["name"] == name)


def test_a_role_with_no_ticks_and_an_unknown_tick(store):
    role = store.save_role(None, "empty", [])
    _, token = person(store, "sora", role)
    assert store.session(token).permissions == frozenset()
    with sqlite3.connect(store.path) as db:
        db.execute("INSERT INTO role_permissions VALUES(?, 'admin')", (role,))
    found = store.session(token)
    assert found.permissions == frozenset() and not found.admin


def identity(subject="1", groups=("team",), **more):
    return dict(
        issuer="https://id.example.com",
        subject=subject,
        name="Yuna",
        email="yuna@example.com",
        groups=None if groups is None else list(groups),
        session_hours=12,
        **more,
    )


def test_company_sign_in_waits_for_a_role(store):
    token, found = store.company_sign_in(identity())
    assert found.roles == () and found.company and found.permissions == frozenset()
    assert store.users()[0]["waiting"]
    refused("noPassword", store.new_link, found.id)
    refused("noPassword", store.change_password, token, PASSWORD)


def test_group_and_hand_roles(store):
    own = store.save_role(None, "ops", ["jobs.run"])
    store.save_group_rules(
        [dict(value="team", role="editor"), dict(value="ops", role=own)]
    )
    token, found = store.company_sign_in(identity(groups=["team", "ops"]))
    assert set(found.roles) == {"editor", own} and "jobs.run" in found.permissions
    store.set_role(found.id, "viewer")
    assert store.session(token).roles == ("viewer",)
    row = next(u for u in store.users() if u["id"] == found.id)
    assert row["hand"] and set(row["group_roles"]) == {"editor", own}
    store.set_role(found.id, None)
    assert set(store.session(token).roles) == {"editor", own}
    for groups in ([], None):
        assert store.company_sign_in(identity(groups=groups))[1].roles == ()
    refused("roleInUse", store.delete_role, own)


def test_the_same_address_is_not_the_same_person(store):
    one = store.company_sign_in(identity("1"))[1]
    two = store.company_sign_in(identity("2"))[1]
    assert one.id != two.id and one.name != two.name
    person(store, "yuna2")
    named = store.company_sign_in(dict(identity("3"), email="admin"))[1]
    assert named.name == "admin (2)" and not named.admin


def test_linking_and_merging(store):
    user, _ = person(store, "sora", "editor")
    token, found = store.company_sign_in(identity(), link_to=user)
    assert found.id == user and found.roles == ("editor",)
    assert store.company_sign_in(identity())[1].id == user
    other, _ = person(store, "nari")
    refused("identityTaken", store.company_sign_in, identity(), link_to=other)
    waiting = store.company_sign_in(identity("9"))[1]
    refused("notWaiting", store.merge, other, user)
    first = _id(store, "admin")
    refused("adminFixed", store.merge, waiting.id, first)
    refused("adminFixed", store.company_sign_in, identity("8"), link_to=first)
    store.merge(waiting.id, other)
    assert store.company_sign_in(identity("9"))[1].id == other


def test_a_disabled_company_account(store):
    token, found = store.company_sign_in(identity())
    store.disable(found.id, True)
    assert store.session(token) is None
    refused("accountDisabled", store.company_sign_in, identity())


def test_company_sessions_are_short(store, monkeypatch):
    token, _ = store.company_sign_in(dict(identity(), session_hours=99))
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 12 * 3600 + 1)
    assert store.session(token) is None


def test_pending_once_and_in_the_same_browser(store, monkeypatch):
    store.keep_pending("state", "browser", dict(nonce="n"))
    assert store.take_pending("state", "another") is None
    assert store.take_pending("state", "browser") == dict(nonce="n")
    assert store.take_pending("state", "browser") is None
    monkeypatch.setattr(accounts, "PENDING_CAP", 3)
    for number in range(9):
        store.keep_pending(str(number), "browser", {})
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT COUNT(*) FROM pending").fetchone()[0] == 3


def test_only_a_test_of_these_settings_switches_them_on(store):
    values = dict(issuer="https://id.example.com", client_id="ice")
    refused("notTested", store.enable_signin)
    store.save_signin(values)
    refused("notTested", store.enable_signin)
    refused("notTested", store.tested, dict(name="x"))
    store.keep_pending("s", "b", dict(purpose="test"))
    store.take_pending("s", "b")
    store.save_signin(dict(values, client_id="changed"))
    refused("notTested", store.tested, dict(name="x"))
    store.keep_pending("t", "b", dict(purpose="test"))
    store.take_pending("t", "b")
    store.tested(dict(name="x", error="no"))
    refused("notTested", store.enable_signin)
    store.tested(dict(name="x", error=None))
    store.enable_signin()
    assert store.signin()["client_id"] == "changed"
    token, _ = store.company_sign_in(identity())
    store.disable_signin()
    assert store.signin() is None and store.session(token) is None


def test_the_secret_goes_to_the_keyring_or_nowhere(store, monkeypatch):
    kept = {}

    def keyring(root, record, operation="get", value=None):
        if operation == "set":
            kept[tuple(record)] = value
        return kept.get(tuple(record))

    monkeypatch.setattr(accounts.secret_store, "access", keyring)
    values = dict(issuer="https://id.example.com", client_id="ice")
    secret = "fake-" + secrets.token_hex(8)
    store.save_signin(values, secret)
    assert store.signin_secret("draft") == secret
    assert "secret_id" not in store.signin("draft")
    assert secret.encode() not in store.path.read_bytes()
    store.save_signin(values)
    assert store.signin_secret("draft") == secret
    store.save_signin(dict(values, issuer="https://elsewhere.example.com"))
    refused("noSecret", store.signin_secret, "draft")

    def none(*args):
        raise accounts.secret_store.Unavailable()

    monkeypatch.setattr(accounts.secret_store, "access", none)
    refused("noKeyring", store.save_signin, values, secret)


def test_emergency_only(store):
    admin(store)
    refused("needCompanyAdmin", store.set_password_sign_in, "emergency")
    user, token = person(store, "sora")
    found = store.company_sign_in(identity())[1]
    store.set_role(found.id, "admin")
    store.set_password_sign_in("emergency")
    assert store.session(token) is None
    refused("passwordSignInOff", store.sign_in, "sora", PASSWORD, HERE)
    refused("passwordSignInOff", store.new_link, user)
    assert store.sign_in("admin", PASSWORD, HERE)
    refused("passwordsValue", store.set_password_sign_in, "none")


def test_the_record_keeps_the_name_then_and_folds(store):
    user, token = person(store, "sora", "editor")
    who = store.session(token)
    store.record(who, "save", "change", job="orders")
    for _ in range(5):
        store.record(who, "care_start", "change", table="a.b", outcome="refused")
    store.record("schedule", "run", "run", job="rates")
    found = store.audit_people()
    sora = next(p for p in found["people"] if p["name"] == "sora")
    assert sora["counts"] == dict(run=0, change=1, download=0, ai=0, signin=1, fail=5)
    assert sora["role"] == "editor" and found["people"][-1]["special"] == "schedule"
    assert found["total"]["total"] == sum(p["total"] for p in found["people"])
    rows = store.audit_list(sora["key"])["rows"]
    assert [r["count"] for r in rows if r["kind"] == "fail"] == [5]
    assert store.audit_list(search="ORD")["rows"][0]["job"] == "orders"
    assert store.audit_list(kind="run")["rows"][0]["name"] == "schedule"
    assert store.audit_list(limit=1)["more"]


def test_a_name_typed_at_sign_in_is_no_special_line(store):
    refused("wrongSignIn", store.sign_in, "cli", OTHER, HERE)
    assert store.audit_people()["people"][0]["special"] is None


def test_refusals_cannot_fill_the_record(store, monkeypatch):
    monkeypatch.setattr(accounts, "FLOOD", 10)
    for number in range(50):
        store.record("sora", "open", "fail", job=str(number), outcome="refused")
    found = store.audit_list()["rows"]
    assert len(found) == 10 and sum(r["count"] for r in found) == 50


def test_the_password_alone_can_be_checked(store):
    user, token = person(store, "sora")
    store.check_password(user, PASSWORD, HERE)
    before = store.audit_list()["rows"]
    for _ in range(5):
        refused("wrongPassword", store.check_password, user, OTHER, HERE)
    refused("signInWait", store.check_password, user, PASSWORD, HERE)
    assert store.audit_list()["rows"] == before and store.session(token)


def test_records_are_written_out_after_they_are_kept(store, capsys):
    store.echo = True
    free = []

    def look(*args, **kwargs):
        with sqlite3.connect(store.path, timeout=0) as db:
            db.execute("BEGIN IMMEDIATE")  # Fails while another holds the store.
        free.append(args[0])

    store.record("schedule", "run", "run", job="rates")
    assert '"job": "rates"' in capsys.readouterr().out
    accounts.print = look
    try:
        store.record("schedule", "run", "run", job="daily")
    finally:
        del accounts.print
    assert len(free) == 1


def test_an_address_everybody_shares_locks_nobody_out(store):
    user, _ = person(store, "sora")
    for number in range(40):
        refused("wrongSignIn", store.sign_in, f"nobody{number}", OTHER, HERE, True)
    assert store.sign_in("admin", FIRST_PASSWORD, HERE, shared=True)
    store.check_password(user, PASSWORD, HERE, shared=True)
    for _ in range(5):
        refused("wrongPassword", store.check_password, user, OTHER, HERE, True)
    refused("signInWait", store.sign_in, "sora", PASSWORD, HERE, True)


def test_a_store_made_anew_takes_no_company_account(store):
    store.path.unlink()
    with pytest.raises(StoreError):
        store.company_sign_in(identity())
    assert store.first_admin(None, True) == "new"


def test_groups_which_are_no_list_give_nothing(store):
    store.save_group_rules([dict(value="t", role="editor")])
    assert store.company_sign_in(dict(identity(), groups="team"))[1].roles == ()


def test_a_known_browser_does_not_wait_for_strangers(store, monkeypatch):
    token = store.known_token("admin")
    assert len(token) < 200 and re.fullmatch(r"[A-Za-z0-9._-]+", token)
    real, clock = time.time, [0]
    monkeypatch.setattr(time, "time", lambda: real() + clock[0])
    for number in range(40):  # A stranger who never pauses longer than asked.
        try:
            store.sign_in("admin", OTHER, HERE, shared=number % 2 == 0)
        except Refused as error:
            assert error.wait is None or error.wait <= 61
            clock[0] += error.wait or 0
    for shared in (False, True):
        with pytest.raises(Refused):
            store.sign_in("admin", OTHER, HERE, shared=shared)
        refused("signInWait", store.sign_in, "admin", FIRST_PASSWORD, HERE, shared)
        assert store.sign_in("Admin", FIRST_PASSWORD, HERE, shared, known=token)
    user = store.users()[0]["id"]
    refused("signInWait", store.check_password, user, FIRST_PASSWORD, HERE)
    store.check_password(user, FIRST_PASSWORD, HERE, known=token)


def test_only_a_true_known_value_counts(store):
    token = store.known_token("admin")
    unique, mac = token.split(".")
    for _ in range(5):
        refused("wrongSignIn", store.sign_in, "admin", OTHER, HERE)
    for false in (
        None,
        "",
        "x",
        f"{unique}.{mac[:-1]}0" if mac[-1] != "0" else f"{unique}.{mac[:-1]}1",
        "0" * 32 + "." + mac,
        store.known_token("sora"),
        "é.é",
        123,
    ):
        refused("signInWait", store.sign_in, "admin", FIRST_PASSWORD, HERE, known=false)
    # It waits for its own wrong passwords, and for nobody else's.
    for _ in range(5):
        refused("wrongSignIn", store.sign_in, "admin", OTHER, HERE, known=token)
    refused("signInWait", store.sign_in, "admin", FIRST_PASSWORD, HERE, known=token)
    store.reset_password("admin", PASSWORD)
    assert store.sign_in("admin", PASSWORD, HERE, known=token)


def test_the_record_knows_who_saved_a_version(tmp_path):
    store = accounts.Store(tmp_path)
    store.first_admin("a-plainly-fake-password", False)
    store.record("cli", "save", "change", job="orders", version="abc")
    assert store.saver("abc", 0)["name"] == "cli"
    assert store.saver("abc", time.time() + 60) is None
