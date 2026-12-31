"""What the live run of company sign-in found in the Sign-in tab."""
# The browser fixture is imported, so each test which asks for it "redefines" it.
# ruff: noqa: F811

from access_fake import person, replies
from editor_core import browser  # noqa: F401
from test_access_screens import expect, screen

from icebrewer import accounts


def test_settings_which_are_on_are_not_offered_to_be_turned_on(browser):
    read = replies()["signin_get"]
    read = read | {"active": read["draft"], "changed": False}
    with screen(browser, "/admin?tab=signin", person(), signin_get=read) as (page, _):
        expect()(page.get_by_text("Company sign-in is on")).to_be_visible()
        expect()(page.get_by_role("button", name="Turn off")).to_be_enabled()
        expect()(page.get_by_role("button", name="Turn on")).to_have_count(0)


def test_settings_of_a_file_offer_nothing_which_would_be_refused(browser):
    read = replies()["signin_get"]
    read = read | {
        "active": read["draft"],
        "draft": None,
        "tested": None,
        "readonly": True,
        "rules": [{"value": "/admins", "role": "admin"}],
    }
    with screen(browser, "/admin?tab=signin", person(), signin_get=read) as (page, _):
        expect()(page.get_by_text("Company sign-in is on")).to_be_visible()
        expect()(page.get_by_role("button", name="Test sign-in")).to_have_count(0)
        expect()(page.get_by_role("button", name="Group", exact=True)).to_have_count(0)
        expect()(page.get_by_label("Group", exact=True)).to_be_disabled()
        expect()(page.get_by_label("Role")).to_be_disabled()


def test_the_store_says_whether_a_draft_is_still_to_be_turned_on(tmp_path, monkeypatch):
    kept = {}

    def keyring(root, record, operation="get", value=None):
        if operation == "set":
            kept[record[-1]] = value
        return kept.get(record[-1])

    monkeypatch.setattr(accounts.secret_store, "access", keyring)
    store = accounts.Store(tmp_path)
    values = {"issuer": "https://sso.example.test/r", "client_id": "icebrewer"}
    for secret, changed in (("fake-secret-one", True), (None, False)):
        store.save_signin(values, secret)
        with store._db(write=True) as db:
            store._set_meta(db, "testing", store._meta(db, "draft"))
        store.tested({"name": "a", "groups": [], "roles": [], "error": None})
        assert store.signin_changed() is changed
        store.enable_signin()
        assert store.signin_changed() is False
    store.save_signin(values, "fake-secret-two")
    assert store.signin_changed() is True
