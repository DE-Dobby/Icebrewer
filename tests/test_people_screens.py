"""What the admin screens and the sign-in page say, against a fake server."""
# The browser fixture is imported, so each test which asks for it "redefines" it.
# ruff: noqa: F811

import time

from access_fake import person, replies
from editor_core import browser  # noqa: F401
from test_access_screens import expect, screen


def entry(action, detail, **more):
    found = dict(
        time=time.time() - 60, person="4", name="minseo", action=action,
        kind="change", job=None, table=None, detail=detail, outcome="ok", count=1,
    )
    return found | more


def test_a_new_link_is_shown_whole_and_is_selected(browser):
    link = "https://icebrewer.example.com/join#f3Kq9dVx2mTe8RbW"
    with screen(browser, "/admin?tab=people", person()) as (page, _):
        page.get_by_role("button", name="Add person").click()
        page.get_by_label("Name").fill("nari")
        expect()(page.locator(".acMay")).to_contain_text("For all jobs and tables")
        page.get_by_role("button", name="Add and make a link").click()
        field = page.get_by_label("Link to hand on")
        expect()(field).to_have_value(link)
        field.focus()
        chosen = "e => e.value.slice(e.selectionStart, e.selectionEnd)"
        assert field.evaluate(chosen) == link


def test_a_link_which_was_made_is_not_said_to_be_used(browser):
    rows = [entry("password_link", "min")]
    found = {"rows": rows, "more": False, "jobs": {}}
    with screen(browser, "/admin?tab=record", person(), audit_list=found) as (page, _):
        page.get_by_role("button", name="By time").click()
        line = page.locator("tr.entry")
        expect()(line).to_contain_text("Issued a password link")
        expect()(line).not_to_contain_text("Used")
    users = replies()["users_list"]({})
    users["users"][0]["link_pending"] = True
    with screen(browser, "/admin?tab=people", person(), users_list=users) as (page, _):
        expect()(page.get_by_text("Link not used").first).to_be_visible()


def test_the_record_says_roles_permissions_and_settings_in_words(browser):
    rows = [
        entry("users_role", "min: viewer → Night duty"),
        entry("roles_save", "Night duty: ['jobs.view'] → ['jobs.run', 'jobs.view']"),
        entry("memory", "memory=32GB"),
        entry("parallel", "parallel=auto"),
        entry("signin_save", "client_id=app · client_secret"),
    ]
    found = {"rows": rows, "more": False, "jobs": {}}
    with screen(browser, "/admin?tab=record", person(), audit_list=found) as (page, _):
        page.get_by_role("button", name="By time").click()
        table = page.locator(".acRecord")
        for said in (
            "min: Viewer → Night duty",
            "Night duty: On: Run jobs",
            "Memory limit: 32GB",
            "Parallel steps: Auto",
            "Client ID: app · Client secret changed",
        ):
            expect()(table).to_contain_text(said, ignore_case=True)


def test_company_settings_stay_over_a_look_at_another_tab(browser):
    with screen(browser, "/admin?tab=signin", person()) as (page, _):
        page.get_by_label("Client ID").fill("typed-here")
        page.get_by_label("Client secret").fill("not-to-be-kept")
        page.get_by_role("button", name="Group", exact=True).click()
        page.get_by_label("Group", exact=True).last.fill("night")
        page.get_by_role("link", name="Roles").click()
        expect()(page.get_by_text("Built in").first).to_be_visible()
        page.get_by_role("link", name="Sign-in").click()
        expect()(page.get_by_label("Client ID")).to_have_value("typed-here")
        expect()(page.get_by_label("Group", exact=True).last).to_have_value("night")
        expect()(page.get_by_label("Client secret")).to_have_value("")


def test_the_sign_in_page_offers_both_languages(browser):
    with screen(browser, "/login") as (page, _):
        group = page.get_by_role("group", name="Language")
        expect()(group.get_by_role("button", name="English")).to_have_attribute(
            "aria-pressed", "true"
        )
        group.get_by_role("button", name="한국어").click()
        page.wait_for_load_state()
        assert "lang=ko" in page.evaluate("document.cookie")


def test_a_change_of_language_asks_before_it_drops_what_was_typed(browser):
    with screen(browser, "/admin?tab=signin", person()) as (page, _):
        asked = []

        def answer(dialog):
            asked.append(dialog.message)
            dialog.dismiss()

        page.on("dialog", answer)
        page.get_by_label("Client ID").fill("typed-here")
        page.get_by_role("link", name="Roles").click()
        expect()(page.get_by_text("Built in").first).to_be_visible()
        page.get_by_role("button", name="My account").click()
        page.get_by_role("button", name="한국어").click()
        page.keyboard.press("Escape")
        page.get_by_role("link", name="Sign-in").click()
        expect()(page.get_by_label("Client ID")).to_have_value("typed-here")
        assert len(asked) == 1 and "not saved" in asked[0]
        assert "lang=ko" not in page.evaluate("document.cookie")


def answering(page, accept, after=0):
    """The browser's and the page's questions, and how they were answered."""
    asked = []

    def answer(dialog):
        asked.append(dialog.type)
        time.sleep(after)
        dialog.accept() if accept else dialog.dismiss()

    page.on("dialog", answer)
    return asked


HOLD = "addEventListener('beforeunload', e => e.preventDefault())"


def test_staying_at_the_browsers_question_keeps_the_old_language(browser):
    with screen(browser, "/admin?tab=roles", person()) as (page, _):
        asked = answering(page, accept=False, after=2)
        page.evaluate(HOLD)
        page.get_by_role("button", name="My account").click()
        page.get_by_role("button", name="한국어").click()
        page.wait_for_timeout(1500)
        assert asked == ["beforeunload"]
        assert "lang=ko" not in page.evaluate("document.cookie")


def test_leaving_at_the_browsers_question_changes_the_language(browser):
    with screen(browser, "/admin?tab=roles", person()) as (page, _):
        asked = answering(page, accept=True, after=2)
        page.evaluate(HOLD)
        page.get_by_role("button", name="My account").click()
        with page.expect_navigation():
            page.get_by_role("button", name="한국어").click()
        page.wait_for_timeout(1500)
        assert asked == ["beforeunload"]
        assert "lang=ko" in page.evaluate("document.cookie")


def test_a_tick_taken_back_and_a_value_typed_back_are_no_change(browser):
    with screen(browser, "/admin?tab=roles", person()) as (page, _):
        asked = answering(page, accept=False)
        page.get_by_role("button", name="당직").click()
        box = page.get_by_label("Download")
        box.click()
        box.click()
        page.get_by_role("link", name="Sign-in").click()
        field = page.get_by_label("Client ID")
        had = field.input_value()
        field.fill("other")
        field.fill(had)
        page.get_by_role("button", name="My account").click()
        with page.expect_navigation():
            page.get_by_role("button", name="한국어").click()
        assert asked == []


def test_a_typed_number_of_parallel_steps_is_asked_about(browser):
    with screen(browser, "/connections", person()) as (page, _):
        asked = answering(page, accept=False)
        page.locator("#parallelMode").select_option("custom")
        page.locator("#parallelValue").fill("7")
        page.locator("#language").get_by_role("button", name="한국어").click()
        assert asked == ["confirm"]
        assert "lang=ko" not in page.evaluate("document.cookie")
        expect()(page.locator("#parallelValue")).to_have_value("7")
