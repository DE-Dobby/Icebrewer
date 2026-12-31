"""The sign-in and admin screens in a browser: what the pictures do not show."""
# The browser fixture is imported, so each test which asks for it "redefines" it.
# ruff: noqa: F811

import time
from contextlib import contextmanager
from urllib.parse import quote

import pytest
from access_fake import Fake, people, person, record, replies
from editor_core import browser  # noqa: F401


@contextmanager
def screen(browser, path, me=None, lang="en", **answers):
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        page = context.new_page()
        fake = Fake(page, me, lang)
        fake.answers.update(answers)
        fake.open(path)
        yield page, fake
        assert not fake.errors
    finally:
        context.close()


def expect():
    from playwright.sync_api import expect

    return expect


@pytest.fixture(params=["off", "on"])
def switch(request, monkeypatch):
    """The switch of the job AI: off is what is shipped."""
    if request.param == "on":
        monkeypatch.setenv("ICEBREWER_AI", "on")
    return request.param == "on"


def test_a_list_says_it_is_loading_and_a_failed_read_can_be_tried_again(browser):
    with screen(
        browser, "/admin?tab=people", person(), users_list=(500, {"error": "No."})
    ) as (page, fake):
        expect()(page.get_by_role("alert")).to_have_text("No.")
        fake.answers["users_list"] = {"users": [], "roles": []}
        fake.held.add("users_list")
        page.get_by_role("button", name="Try again").click()
        expect()(page.get_by_text("Loading…")).to_be_visible()
        fake.release()
        expect()(page.get_by_text("Nobody yet. Add a person.")).to_be_visible()


def test_the_answer_of_a_tab_which_was_left_changes_nothing(browser):
    with screen(browser, "/admin?tab=record", person()) as (page, fake):
        fake.held.add("users_list")
        page.get_by_role("link", name="People").click()
        page.get_by_role("link", name="Roles").click()
        expect()(page.get_by_text("Built in").first).to_be_visible()
        fake.release()
        expect()(page.get_by_role("columnheader", name="Last seen")).to_have_count(0)
        assert page.url.endswith("?tab=roles")


def test_a_second_press_sends_nothing_more(browser):
    with screen(browser, "/admin?tab=people", person()) as (page, fake):
        page.get_by_role("button", name="Add person").click()
        page.get_by_label("Name").fill("nari")
        fake.held.add("users_add")
        page.get_by_role("button", name="Add and make a link").dblclick()
        page.get_by_label("Name").press("Enter")
        page.wait_for_timeout(300)
        assert fake.of("users_add") == [{"name": "nari", "role": "viewer"}]
        fake.release()
        expect()(page.get_by_text("/join#")).to_be_visible()


def test_signed_out_in_the_middle_of_work_the_typed_text_stays(browser):
    signed_out = (401, {"error": "Sign in again.", "signin": True})
    with screen(browser, "/admin?tab=roles", person(), roles_save=signed_out) as (
        page,
        _fake,
    ):
        page.get_by_role("button", name="New role").click()
        page.get_by_label("Name of the role").fill("Month end")
        page.get_by_label("Run · stop").check()
        page.get_by_role("button", name="Save").click()
        bar = page.locator("#signedOut")
        expect()(bar).to_contain_text("What you typed is still here.")
        assert bar.get_by_role("link").get_attribute("target") == "_blank"
        assert page.get_by_label("Name of the role").input_value() == "Month end"
        assert page.get_by_label("Run · stop").is_checked()
        # Signed in again in the other tab: looking at this one takes the bar away.
        page.evaluate("dispatchEvent(new Event('focus'))")
        expect()(bar).to_have_count(0)


def test_a_tick_brings_what_it_needs_and_a_stale_save_shows_theirs(browser, switch):
    tick = "Use the AI" if switch else "Write and approve Python"
    changed = (409, {"error": "Changed by somebody else."})
    with screen(browser, "/admin?tab=roles", person(), roles_save=changed) as (
        page,
        fake,
    ):
        expect()(page.get_by_label("Use the AI")).to_have_count(int(switch))
        page.get_by_label(tick).check()
        assert page.get_by_label("Change · preview").is_checked()
        page.get_by_role("button", name="Save").click()
        expect()(page.get_by_role("alert")).to_contain_text("Changed by somebody else.")
        sent = fake.of("roles_save")[0]
        assert (
            sent["id"] == "r1"
            and sent["version"] == 1
            and "jobs.edit" in sent["permissions"]
        )
        # The role of administrators is only read.
        page.get_by_role("button", name="Admin Built in").click()
        assert page.get_by_label(tick).is_disabled()


def test_a_role_in_use_is_deleted_only_with_a_place_to_move_to(browser):
    with screen(browser, "/admin?tab=roles", person()) as (page, fake):
        page.get_by_role("button", name="Delete").click()
        dialog = page.get_by_role("dialog")
        sure = dialog.get_by_role("button", name="Delete")
        assert sure.is_disabled()
        dialog.get_by_role("combobox").select_option("viewer")
        sure.click()
        expect()(dialog).to_have_count(0)
        assert fake.of("roles_delete") == [{"id": "r1", "move_to": "viewer"}]


def test_disabling_names_the_schedules_and_pauses_only_the_chosen(browser):
    with screen(browser, "/admin?tab=people", person()) as (page, fake):
        page.get_by_role("button", name="taeho", exact=True).click()
        page.get_by_label("가게 주문").check()
        page.get_by_role("button", name="Disable · pause 1 schedules").click()
        expect()(page.get_by_role("dialog")).to_have_count(0)
        assert fake.of("users_disable") == [
            {"id": 7, "disabled": True, "pause": ["orders.yaml"]}
        ]


def test_the_emergency_account_has_neither_role_choice_nor_disabling(browser):
    with screen(browser, "/admin?tab=people", person()) as (page, _fake):
        page.get_by_role("button", name="admin", exact=True).click()
        dialog = page.get_by_role("dialog")
        expect()(dialog).to_contain_text("cannot be disabled")
        assert dialog.get_by_role("radio").count() == 0
        assert dialog.get_by_role("button", name="Disable").count() == 0
        page.keyboard.press("Escape")
        expect()(dialog).to_have_count(0)


def test_somebody_who_only_reads_the_record_has_that_tab_alone(browser):
    auditor = person("auditor", "r9", permissions=["audit.view"], admin=False)
    with screen(browser, "/admin?tab=people", auditor) as (page, fake):
        expect()(page.get_by_role("columnheader", name="Person")).to_be_visible()
        expect()(
            page.get_by_role("navigation", name="Admin").get_by_role("link")
        ).to_have_count(1)
        assert not fake.of("users_list") and not fake.of("roles_list")


def test_like_entries_are_one_line_which_opens(browser):
    with screen(browser, "/admin?tab=record", person()) as (page, _fake):
        page.get_by_role("button", name="doyun@example.com").click()
        line = page.get_by_role("button", name="Saved a job × 4")
        assert line.get_attribute("aria-expanded") == "false"
        expect()(page.get_by_text("v3 → v6")).to_be_visible()
        line.press("Enter")
        expect()(page.get_by_text("v4", exact=True)).to_be_visible()
        page.get_by_role("combobox", name="All kinds").select_option("fail")
        expect()(page.get_by_role("button", name="doyun@example.com")).to_have_count(0)
        page.get_by_role("searchbox").fill("nothing like this")
        expect()(page.get_by_text("Nothing recorded in this period.")).to_be_visible()


@pytest.mark.parametrize(
    "asked,followed",
    [
        ("//evil.example/x", "/jobs"),
        ("https://evil.example", "/jobs"),
        ("/\\evil.example", "/jobs"),
        ("/connections", "/connections"),
    ],
)
def test_signing_in_goes_only_to_a_path_of_this_server(browser, asked, followed):
    with screen(
        browser, "/login", login={"ok": True, "mustChange": False, "next": asked}
    ) as (page, _fake):
        page.get_by_label("Name").fill("taeho")
        page.get_by_label("Password").fill("a plainly fake password")
        with page.expect_navigation():
            page.get_by_role("button", name="Sign in", exact=True).click()
        assert page.url == "http://icebrewer.test" + followed


def test_the_first_password_must_be_changed_before_anything_else(browser):
    with screen(
        browser, "/login", login={"ok": True, "mustChange": True, "next": "/jobs"}
    ) as (page, fake):
        page.get_by_label("Name").fill("admin")
        page.get_by_label("Password").fill("a plainly fake password")
        page.get_by_role("button", name="Sign in", exact=True).click()
        new, again = page.get_by_label("New password"), page.get_by_label("Once more")
        save = page.get_by_role("button", name="Set and sign in")
        for first, second, said in [
            ("short", "short", "12 characters"),
            ("long enough fake", "another fake one", "differ"),
        ]:
            new.fill(first)
            again.fill(second)
            save.click()
            expect()(page.get_by_role("alert")).to_contain_text(said)
        assert not fake.of("password")
        new.fill("long enough fake")
        again.fill("long enough fake")
        with page.expect_navigation():
            save.click()
        assert fake.of("password") == [{"new": "long enough fake"}]


def test_too_many_tries_wait_and_a_silent_company_offers_a_retry(browser):
    options = {
        "company": {"provider": "keycloak", "down": True},
        "passwords": "emergency",
    }
    with screen(
        browser,
        "/login",
        login_options=options,
        login=(429, {"error": "Wait.", "wait": 30}),
    ) as (page, _fake):
        expect()(page.get_by_role("alert").first).to_have_text(
            "Company sign-in does not answer"
        )
        page.get_by_label("Name").fill("admin")
        page.get_by_label("Password").fill("a plainly fake password")
        button = page.get_by_role("button", name="Sign in", exact=True)
        button.click()
        expect()(page.get_by_text("Try again in")).to_be_visible()
        assert button.is_disabled()


def test_a_used_link_says_so(browser):
    with screen(browser, "/join#gone", join_info=(404, {"error": "No such link."})) as (
        page,
        fake,
    ):
        expect()(page.get_by_role("link", name="Go to sign-in")).to_be_visible()
        assert fake.of("join_info") == [{"token": "gone"}]


def test_signing_out_from_the_rail_keeps_nothing_in_the_browser(browser):
    with screen(browser, "/admin?tab=record", person()) as (page, _fake):
        page.evaluate(
            "localStorage.setItem('kept', 'x'); sessionStorage.setItem('kept', 'y')"
        )
        page.get_by_role("button", name="My account").click()
        with page.expect_navigation():
            page.get_by_role("button", name="Sign out", exact=True).click()
        assert page.url.endswith("/login")
        assert page.evaluate("[localStorage.length, sessionStorage.length]") == [0, 0]


@pytest.mark.parametrize(
    "reason,said",
    [
        ("oidcDenied", "did not finish signing in"),
        ("signInExpired", "took too long"),
        ("oidcClock", "clocks of this server"),
        ("oidcSecretRefused", "not set up correctly"),
        ("accountDisabled", "turned off"),
        ("<b>pay me</b>", "did not finish."),
    ],
)
def test_a_failed_company_sign_in_says_what_to_do(browser, reason, said):
    with screen(browser, "/login?failed=" + quote(reason)) as (page, _fake):
        note = page.get_by_role("alert").first
        expect()(note).to_contain_text(said)
        expect()(note).not_to_contain_text("pay me")
        expect()(page.get_by_role("button", name="Sign in")).to_be_enabled()


def test_a_failed_test_sign_in_is_said_in_words(browser):
    tested = {"name": None, "groups": [], "roles": [], "error": "oidcSecretRefused"}
    read = replies()["signin_get"] | {"tested": tested}
    with screen(browser, "/admin?tab=signin", person(), signin_get=read) as (page, _):
        expect()(page.get_by_text("refused the client secret")).to_be_visible()


def test_the_refused_page_names_the_screen_and_every_permission_which_opens_it(browser):
    viewer = person(
        "haneul", "viewer", permissions=["jobs.view"], admin=False,
        view="denied", needs="/connections",
    )
    with screen(browser, "/connections", viewer) as (page, _fake):
        said = "The Connections screen needs a role with “Change jobs” or “Change connections”."
        expect()(page.get_by_text(said)).to_be_visible()
        expect()(page.get_by_role("button", name="Sign out")).to_be_visible()


def test_the_record_names_jobs_and_says_versions_rows_and_reasons(browser):
    def entry(action, kind, job, **more):
        found = dict(
            time=time.time() - 60, person="4", name="doyun", action=action, kind=kind,
            job=job, table=None, detail=None, outcome="ok", count=1,
        )
        return found | more

    rows = [
        entry("save", "change", "orders", detail="v6", change={"record": "a" * 40}),
        entry("start", "run", "blocks", ran={"rows": 1508}),
        entry("run_failed", "fail", "orders", ran={"error": "The check failed"}),
        entry("delete", "change", "gone"),
    ]
    jobs = {
        "orders": {"name": "Shop orders", "file": "orders.yaml"},
        "blocks": {"name": "blocks", "file": "blocks.yaml"},
    }
    answer = {"rows": rows, "more": False, "jobs": jobs}
    with screen(browser, "/admin?tab=record", person(), audit_list=answer) as (page, _):
        page.get_by_role("button", name="By time").click()
        line = page.locator("tr.entry")
        expect()(line.nth(0)).to_contain_text("Shop orders orders")
        expect()(line.nth(0).get_by_role("link", name="v6")).to_have_attribute(
            "href", "/?file=orders.yaml&change=" + "a" * 40
        )
        expect()(line.nth(1)).to_contain_text("1,508 rows")
        expect()(line.nth(2)).to_contain_text("The check failed")
        expect()(line.nth(3)).to_contain_text("gone")


def test_the_record_by_person_fits_a_narrow_window_with_long_job_names(browser):
    found = replies()["audit_people"]({})
    jobs = {}
    for one in found["people"]:
        one["last"] |= dict(action="schedule_resume", job="daily_exchange_rates")
        jobs["daily_exchange_rates"] = dict(name="Daily exchange rates", file="a.yaml")
    with screen(
        browser, "/admin?tab=record", person(), audit_people=found | dict(jobs=jobs)
    ) as (page, _):
        page.set_viewport_size({"width": 1280, "height": 800})
        expect()(page.get_by_text("daily_exchange_rates").first).to_be_visible()
        wide = page.locator(".acTable").first.evaluate("e => e.scrollWidth - e.clientWidth")
        assert wide <= 0


def test_a_second_save_of_a_role_keeps_what_the_colleague_saved(browser):
    state = {"version": 1, "extra": []}

    def listed(body):
        found = replies()["roles_list"]({})["roles"]
        found[-1] |= dict(version=state["version"])
        found[-1]["permissions"] = found[-1]["permissions"] + state["extra"]
        return {"roles": found}

    def saved(body):
        if body["version"] != state["version"]:
            return 409, {"error": "Someone else changed this role."}
        return {"id": "r1"}

    with screen(browser, "/admin?tab=roles", person(), roles_list=listed, roles_save=saved) as (page, fake):
        run = page.get_by_label("Run · stop · pause a schedule", exact=False)
        run.uncheck()
        state.update(version=2, extra=["audit.view"])  # A colleague saves.
        save = page.get_by_role("button", name="Save")
        save.click()
        expect()(page.get_by_text("Someone else changed this role.")).to_be_visible()
        # Theirs is shown, and what was ticked stands beside it.
        audit = page.get_by_label("See who did what", exact=False)
        expect()(audit).to_be_checked()
        expect()(run).to_be_checked()
        expect()(page.get_by_text("You had: off").first).to_be_visible()
        expect()(save).to_be_disabled()
        run.uncheck()
        save.click()
        expect()(page.get_by_text("Saved")).to_have_count(1)
        assert "audit.view" in fake.of("roles_save")[-1]["permissions"]


def test_a_role_given_meanwhile_is_shown_and_the_choice_kept(browser):
    state = {"role": "viewer"}

    def listed(body):
        found = replies()["users_list"]({})
        found["users"] = [
            u | dict(role=state["role"], hand=True, waiting=False) if u["id"] == 4 else u
            for u in found["users"]
        ]
        return found

    def give(body):
        state["role"] = "editor"
        return 409, {"error": "Someone else changed this person."}

    with screen(browser, "/admin?tab=people", person(), users_list=listed, users_role=give) as (page, fake):
        name = next(u for u in listed({})["users"] if u["id"] == 4)["name"]
        page.locator("tbody tr.open-row", has_text=name).click()
        panel = page.get_by_role("dialog")
        panel.get_by_label("Admin", exact=True).check()
        panel.get_by_role("button", name="Save").click()
        expect()(panel.get_by_label("Editor", exact=True)).to_be_checked()
        expect()(panel.get_by_text("You had: Admin")).to_be_visible()
        assert fake.of("users_role")[0]["was"] == "viewer"


def test_settings_and_rules_changed_meanwhile_are_shown_and_mine_kept(browser):
    read = replies()["signin_get"] | {"version": "v1", "rules": []}
    state = {"read": read}

    def save(body):
        theirs = read["draft"] | {"client_id": "theirs"}
        state["read"] = read | {"draft": theirs, "version": "v2"}
        return 409, {"error": "Someone else changed these settings."}

    def rules(body):
        state["read"] = state["read"] | {"rules": [{"value": "/theirs", "role": "admin"}]}
        return 409, {"error": "Someone else changed the groups."}

    with screen(
        browser, "/admin?tab=signin", person(),
        signin_get=lambda body: state["read"], signin_save=save, signin_rules=rules,
    ) as (page, fake):
        client = page.get_by_label("Client ID")
        client.fill("mine")
        page.get_by_role("button", name="Test sign-in").click()
        expect()(client).to_have_value("theirs")
        expect()(page.get_by_text("You had: Client ID = mine")).to_be_visible()
        assert fake.of("signin_save")[0]["version"] == "v1"
        page.get_by_role("button", name="Group", exact=True).click()
        page.get_by_label("Group", exact=True).fill("/mine")
        page.get_by_role("button", name="Save the rules").click()
        expect()(page.get_by_label("Group", exact=True)).to_have_value("/theirs")
        expect()(page.get_by_text("You had: /mine → Viewer")).to_be_visible()
        assert fake.of("signin_rules")[0]["was"] == []


def test_a_settings_file_leaves_the_password_rule_to_the_file(browser):
    read = replies()["signin_get"] | {"readonly": True, "draft": None, "active": replies()["signin_get"]["draft"]}
    with screen(browser, "/admin?tab=signin", person(), signin_get=read) as (page, _):
        expect()(page.get_by_role("button", name="Everyone")).to_be_disabled()


def test_the_emergency_account_is_not_offered_to_be_joined(browser):
    found = replies()["users_list"]({})
    admin = next(u for u in found["users"] if u["emergency"])
    waiting = next(u for u in found["users"] if u["waiting"])
    with screen(browser, "/admin?tab=people", person()) as (page, _):
        page.locator("tbody tr.open-row", has_text=waiting["name"]).click()
        options = page.get_by_role("dialog").locator("select option")
        expect()(options.first).to_be_attached()
        assert admin["name"] not in options.all_inner_texts()


def test_a_joined_link_goes_where_the_server_says(browser):
    with screen(browser, "/join#token", join={"ok": True, "next": "/admin"}) as (page, _):
        for box in page.locator("input[type=password]").all():
            box.fill("plainly-fake-pass-1")
        page.locator("form button").click()
        page.wait_for_url("**/admin")


def test_older_entries_are_asked_for_from_the_last_one_shown(browser):
    row = dict(time=100.5, id=7, person="4", name="doyun", action="save", kind="change",
               job="orders", table=None, detail=None, outcome="ok", count=1)
    def answer(body):
        found = row | dict(id=6, action="export", kind="download") if body.get("before") else row
        return {"rows": [found], "more": "before" not in body}

    with screen(browser, "/admin?tab=record", person(), audit_list=answer) as (page, fake):
        page.get_by_role("button", name="By time").click()
        page.locator(".acMore button").click()
        expect()(page.locator("tr.entry").nth(1)).to_be_attached()
        assert fake.of("audit_list")[-1]["before"] == [100.5, 7]


def test_the_ticks_of_editor_are_changed_and_saved_without_a_name(browser, switch):
    tick, taken = ("Use the AI", "ai.use") if switch else ("Run · stop", "jobs.run")
    with screen(browser, "/admin?tab=roles", person()) as (page, fake):
        expect()(page.get_by_role("button", name="Editor Built in · 2 people")).to_be_visible()
        page.get_by_role("button", name="Editor Built in").click()
        expect()(page.get_by_role("heading", name="Editor")).to_be_visible()
        expect()(page.get_by_role("button", name="Delete")).to_have_count(0)
        expect()(page.get_by_role("button", name="Back to default")).to_have_count(0)
        reach = page.get_by_text("Applies to 2 people right away")
        expect()(reach).to_have_count(0)
        page.get_by_label(tick).uncheck()
        expect()(reach).to_be_visible()
        page.get_by_role("button", name="Save").click()
        expect()(page.get_by_text("Saved")).to_have_count(1)
        sent = fake.of("roles_save")[-1]
        assert sent["id"] == "editor" and sent["version"] == 1 and "name" not in sent
        assert taken not in sent["permissions"]


def test_a_changed_base_role_goes_back_to_its_default(browser):
    state = {"changed": True}

    def listed(body):
        found = replies()["roles_list"]({})["roles"]
        found[0] |= dict(changed=state["changed"], version=4)
        return {"roles": found}

    def reset(body):
        state["changed"] = False
        return {"ok": True}

    with screen(browser, "/admin?tab=roles", person(), "ko", roles_list=listed, roles_reset=reset) as (page, fake):
        page.get_by_role("button", name="뷰어").click()
        back = page.get_by_role("button", name="기본값으로 되돌리기")
        back.click()
        expect()(back).to_have_count(0)
        assert fake.of("roles_reset") == [{"id": "viewer", "version": 4}]


def test_admin_has_every_tick_locked_and_says_why(browser, switch):
    every = 10 if switch else 9
    with screen(browser, "/admin?tab=roles", person(), "ko") as (page, fake):
        page.get_by_role("button", name="관리자").click()
        expect()(page.get_by_text("관리자는 항상 모든 일을 할 수 있어요.")).to_be_visible()
        ticks = page.locator(".acTicks input")
        assert ticks.count() == every
        assert all(ticks.nth(i).is_checked() and ticks.nth(i).is_disabled() for i in range(every))
        expect()(page.get_by_role("button", name="저장")).to_have_count(0)


@pytest.mark.parametrize("lang, words", [
    ("ko", ("AI", "시간순", "저장한 AI 연결 ‘office’에 데이터를 보냈어요",
            "서버 환경 설정(ICEBREWER_AI_URL)의 AI에 데이터를 보냈어요", "AI 요청 · 실패")),
    ("en", ("AI", "By time", "Data was sent to the saved AI connection “office”",
            "Data was sent to the AI of the server settings (ICEBREWER_AI_URL)",
            "AI request · failed")),
])
def test_the_record_says_where_data_for_the_ai_went(browser, lang, words):
    kind, by_time, saved, set_outside, failed = words

    def entry(action, kind, detail, job, ago):
        return dict(
            id=ago, time=time.time() - ago, person="4", name="doyun", action=action,
            kind=kind, job=job, table=None, detail=detail, outcome="ok", count=1,
        )

    rows = [
        entry("ai_job_start", "ai", "office", "orders", 60),
        entry("answer", "ai", "$ICEBREWER_AI_URL", "blocks", 120),
        entry("ai_job_start", "fail", None, "orders", 180),
        entry("answer", "ai", None, "old", 240),  # Kept before the name was.
    ]
    answer = {"rows": rows, "more": False, "jobs": {}}
    with screen(browser, "/admin?tab=record", person(), lang, audit_list=answer) as (page, _):
        expect()(page.locator(".acRecord thead th.n")).to_have_count(6)
        expect()(page.locator(".acRecord thead th.n").nth(3)).to_have_text(kind)
        page.locator(".acTools select").first.select_option("ai")
        page.get_by_role("button", name=by_time).click()
        line = page.locator("tr.entry")
        expect()(line.nth(0)).to_contain_text(saved)
        expect()(line.nth(1)).to_contain_text(set_outside)
        expect()(line.nth(2)).to_contain_text(failed)
        expect()(line.nth(3).locator(".det, .acMu").last).to_have_text("")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_record_by_person_is_as_wide_as_its_columns_on_a_pc(browser, lang):
    """Six counts fit in 1280, and an opened entry reaches the last of them."""
    found = replies()["audit_people"]({})
    jobs = {"orders": dict(name="Shop orders", file="orders.yaml")}
    for one in found["people"]:
        one["last"] |= dict(action="ai_job_start", kind="ai", job="orders")
    ran = dict(
        id=1, time=time.time() - 60, person="4", name="doyun", action="ai_job_start", kind="ai",
        job="orders", table=None, detail="office", outcome="ok", count=1,
    )
    answers = dict(
        audit_people=found | dict(jobs=jobs),
        audit_list=dict(rows=[ran], more=False, jobs=jobs),
    )
    with screen(browser, "/admin?tab=record", person(), lang, **answers) as (page, _):
        page.set_viewport_size({"width": 1280, "height": 800})
        page.locator(".acRecord button.twist").first.click()
        expect()(page.locator("tr.entry td.t").first).to_be_visible()
        table = page.locator(".acTable").first
        assert table.evaluate("e => e.scrollWidth - e.clientWidth") <= 0
        spans = "r => [...r.cells].reduce((n, c) => n + c.colSpan, 0)"
        columns = page.locator(".acRecord thead tr").evaluate(spans)
        assert page.locator("tr.entry").first.evaluate(spans) == columns


SPLIT_WORDS = """e=>{
  const split=[], walk=document.createTreeWalker(e,NodeFilter.SHOW_TEXT);
  for(let n;(n=walk.nextNode());) for(const m of n.data.matchAll(/[가-힣]{2,}/g)){
    const range=document.createRange();
    range.setStart(n,m.index);
    range.setEnd(n,m.index+m[0].length);
    if(range.getClientRects().length>1) split.push(m[0]);
  }
  return split;
}"""


@pytest.mark.parametrize(
    "path, box, answers",
    [
        ("/join#gone", ".acDoor", {"join_info": (404, {"error": "받으세요 " * 20})}),
        ("/admin?tab=people", ".acTable", {}),
        ("/admin?tab=roles", ".acTicks", {}),
    ],
    ids=["sign-in card", "people table", "role warnings"],
)
def test_korean_words_are_not_broken(browser, path, box, answers):
    me = person() if path.startswith("/admin") else None
    with screen(browser, path, me, "ko", **answers) as (page, fake):
        width = 940 if box == ".acTicks" else 560
        page.set_viewport_size({"width": width, "height": 900})
        page.locator(f"{box} :text-matches('[가-힣]')").first.wait_for()
        assert page.locator(box).evaluate(SPLIT_WORDS) == []


@pytest.mark.parametrize("width", [1160, 1380])
def test_long_names_leave_the_counts_of_the_record_in_sight(browser, width):
    names = ["data-platform-on-call-rotation@example.com", "Alexandria Montgomery-Fitz"]
    rows = [dict(r, name=names[r["time"] % 2 > 0]) for r in record()]
    rows[0]["name"] = names[0]
    with screen(
        browser, "/admin?tab=record", person(), audit_people=people(rows)
    ) as (page, fake):
        page.set_viewport_size({"width": width, "height": 900})
        page.locator(".acRecord .twist").first.wait_for()
        over = page.locator(".acTable").evaluate("e=>e.scrollWidth-e.clientWidth")
        assert over <= 0
