"""The draft cannot be read for a while: what was typed then, and what was on disk."""

import json

import pytest

from icebrewer import i18n
from editor_core import card, command, undo, until
from test_editor_late import project
from test_editor_menus import browser, editor  # noqa: F401  (fixture)


def value(page):
    card(page, "step").click()
    page.click('#ins [data-b="cfg"]')
    return page.locator('[data-f="0:a"]')


def drafts(tmp_path):
    found = (tmp_path / ".icebrewer").rglob("*.json")
    return [p.read_text() for p in found if p.parent.name == "drafts"]


def start(tmp_path, page, older):
    """Reloads with the first two reads of the draft failing."""
    from playwright.sync_api import expect

    if older:
        with page.expect_response("**/draft_put"):
            value(page).fill("111")
        expect(page.locator("#draftNotice")).to_be_hidden()
        assert len(drafts(tmp_path)) == 1
    failed, puts = [], []

    def read(route):
        if len(failed) >= 2:
            return route.fallback()
        failed.append(1)
        route.fulfill(json={"error": "boom", "reason": "disk"})

    page.route("**/draft_get", read)
    page.on(
        "request",
        lambda r: r.url.endswith("/draft_put") and puts.append(r.post_data_json),
    )
    page.reload()
    page.locator("#cv .n").first.wait_for()
    return failed, puts


def finish(tmp_path, page, expected):
    """Save, reload and close: the file holds it, and nothing is left over."""
    from playwright.sync_api import expect

    with page.expect_response("**/save"):
        page.click("#save")
    expect(page.locator("#draftNotice")).to_be_hidden()
    assert f'"amount" > {expected}' in (tmp_path / "orders.yaml").read_text()
    assert not drafts(tmp_path)
    asked = []
    page.on("dialog", lambda d: (asked.append(d.type), d.accept()))
    page.reload()
    expect(value(page)).to_have_value(str(expected))
    expect(page.locator("#draftNotice")).to_be_hidden()
    assert not page.locator("#conflict[open]").count()
    # Drafting goes on as usual.
    with page.expect_response("**/draft_put"):
        value(page).fill("444")
    with page.expect_response("**/draft_drop"):
        value(page).fill(str(expected))
    # The page asks until it has taken that answer in, which is later than here.
    until(
        page,
        lambda: page.evaluate(
            """() => window.dispatchEvent(
              new Event("beforeunload", { cancelable: true }))"""
        ),
    )
    # A question would come before the close: wait for it, so that it is counted.
    with page.expect_event("close"):
        page.close(run_before_unload=True)
    assert not asked


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("older", [False, True])
def test_read_again_without_typing(tmp_path, browser, lang, older):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        failed, _ = start(tmp_path, page, older)
        note = page.locator("#draftNotice")
        if older:
            expect(note).to_contain_text(i18n.strings(lang)["draftRestored"], timeout=10000)
            expect(value(page)).to_have_value("111")
        else:
            expect(note).to_be_hidden(timeout=10000)
            value(page).fill("333")
        assert len(failed) == 2
        finish(tmp_path, page, 111 if older else 333)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_typed_while_there_was_no_draft(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        _, puts = start(tmp_path, page, False)
        value(page).fill("222")
        expect(page.locator("#draftMessage")).not_to_have_class("error", timeout=10000)
        page.wait_for_timeout(1500)
        assert puts and "222" in json.dumps(puts[-1])
        finish(tmp_path, page, 222)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("choice", ["keepEdits", "loadFile", "later"])
def test_typed_while_an_older_draft_was_unread(tmp_path, browser, lang, choice):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        _, puts = start(tmp_path, page, True)
        before = drafts(tmp_path)
        field = value(page)
        field.fill("222")
        # The sentence follows what is so, and nothing interrupts the typing.
        expect(page.locator("#draftMessage")).to_have_text(t["draftChanged"], timeout=10000)
        page.wait_for_timeout(1200)
        dialog = page.locator("#conflict[open]")
        assert not dialog.count()
        field.blur()
        dialog.wait_for()
        # Neither is gone before the choice.
        assert not puts and drafts(tmp_path) == before
        expect(field).to_have_value("222")
        if choice == "later":
            page.keyboard.press("Escape")
            expect(dialog).to_have_count(0)
            page.click("#save")
            dialog.wait_for()
            assert not puts and drafts(tmp_path) == before
            assert 'amount > 100' in (tmp_path / "orders.yaml").read_text()
            choice = "keepEdits"
        if choice == "keepEdits":
            with page.expect_response("**/save"):
                page.click("#keepEdits")
            expect(page.locator("#draftNotice")).to_be_hidden()
            assert '"amount" > 222' in (tmp_path / "orders.yaml").read_text()
            assert not drafts(tmp_path)
            # The next edit and Save, as usual.
            with page.expect_response("**/draft_put"):
                value(page).fill("333")
            finish(tmp_path, page, 333)
        else:
            page.click("#loadFile")
            expect(value(page)).to_have_value("111")
            expect(page.locator("#draftMessage")).to_have_text(t["draftRestored"])
            expect(page.locator("#discardDraft")).to_be_visible()
            assert drafts(tmp_path) == before
            finish(tmp_path, page, 111)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_silent_server_is_not_named_beside_the_two_versions(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/draft_put"):
            value(page).fill("111")
        down, seen, held, polls = [True], [], [], []

        def answer(route):
            url = route.request.url
            # No poll gets through, so only the draft can say that the server answers.
            if url.endswith("/progress") and seen:
                return polls.append(route)
            if url.endswith("/draft_get") and down:
                lost.append(route)
                return route.abort("connectionreset")
            # Any other request which got through would take the sentence away
            # before it is seen.
            if lost and not seen:
                return held.append(route)
            route.fallback()

        lost = []
        page.route("**/*", answer)
        page.reload()
        alert = page.locator("#alert")
        expect(alert).to_contain_text(t["serverDown"])
        seen.append(True)
        for route in held:
            route.fallback()
        page.locator("#cv .n").first.wait_for()
        field = value(page)
        field.fill("222")
        down.clear()
        expect(page.locator("#draftMessage")).to_have_text(t["draftChanged"], timeout=10000)
        expect(alert).not_to_contain_text(t["serverDown"])
        field.blur()
        page.locator("#conflict[open]").wait_for()


def lose(page, pattern, answered=False):
    """The first such request is lost, or only its answer."""
    lost = []

    def once(route):
        if lost:
            return route.fallback()
        lost.append(1)
        if answered:
            route.fetch()
        route.abort()

    page.route(pattern, once)
    return lost


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_typed_within_the_pause_after_a_lost_read(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/draft_put"):
            value(page).fill("111")
        before, reads = drafts(tmp_path), []

        def read(route):
            reads.append(route)
            if len(reads) == 1:
                return route.abort()
            if len(reads) > 2:
                route.fallback()
            # The second one is held until something is typed: answered sooner,
            # it restores the older draft, and the typing goes on top of that.

        page.route("**/draft_get", read)
        page.reload()
        page.locator("#cv .n").first.wait_for()
        field = value(page)
        field.fill("222")
        until(page, lambda: len(reads) > 1)
        reads[1].fallback()
        # Not that the draft could not be saved: the next read found the older one.
        expect(page.locator("#draftMessage")).to_have_text(t["draftChanged"], timeout=10000)
        # Neither what was typed nor the older draft is gone.
        expect(field).to_have_value("222")
        assert drafts(tmp_path) == before


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_all_undone_after_the_question_was_closed(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        start(tmp_path, page, True)
        field = value(page)
        field.fill("222")
        expect(page.locator("#draftMessage")).to_have_text(t["draftChanged"], timeout=10000)
        field.blur()
        page.locator("#conflict[open]").wait_for()
        page.keyboard.press("Escape")
        expect(page.locator("#conflict[open]")).to_have_count(0)
        undo(page)
        # Nothing of this tab stands against the draft any more, so it opens.
        expect(page.locator("#draftMessage")).to_have_text(t["draftRestored"], timeout=10000)
        expect(value(page)).to_have_value("111")


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("answered", [False, True])
def test_the_removal_of_the_draft_after_a_run_is_lost(tmp_path, browser, lang, answered):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/draft_put"):
            value(page).fill("111")
        lost = lose(page, "**/draft_drop", answered)
        page.click("#go")
        expect(page.locator("#draftMessage.error")).to_be_visible(timeout=20000)
        assert lost
        # Asked again: the sentence goes, and the draft with it.
        expect(page.locator("#draftNotice")).to_be_hidden(timeout=20000)
        assert not drafts(tmp_path)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("undone", ["before the loss", "after the loss"])
def test_all_undone_where_the_first_write_lost_its_answer(tmp_path, browser, lang, undone):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        held = []

        def keep(route):
            if held:
                return route.fallback()
            route.fetch()  # the draft is on the disk
            held.append(route)

        page.route("**/draft_put", keep)
        value(page).fill("111")
        until(page, lambda: held)
        assert drafts(tmp_path)
        if undone == "after the loss":
            held[0].abort("connectionreset")
            expect(page.locator("#draftMessage.error")).to_be_visible()
            undo(page)
        else:
            undo(page)
            held[0].abort("connectionreset")
        until(page, lambda: not drafts(tmp_path))
        expect(page.locator("#draftNotice")).to_be_hidden()
        page.reload()
        expect(value(page)).to_have_value("100")


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("first_write", ["answered", "lost"])
def test_all_undone_beside_another_tabs_draft_holds_nobody(tmp_path, browser, lang, first_write):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        puts = []

        def put(route):
            puts.append(1)
            if len(puts) > 1:
                return route.fulfill(json={"error": "draft_changed"})
            if first_write == "answered":
                return route.fallback()
            route.fetch()  # on the disk, and the page is not told
            route.abort("connectionreset")

        page.route("**/draft_put", put)
        another = {"id": "other", "token": "t", "state": {"steps": {}}}
        page.route("**/draft_get", lambda route: route.fulfill(json={"draft": another}))
        field = value(page)
        field.fill("111")
        if first_write == "answered":
            until(page, lambda: drafts(tmp_path))
            field.fill("112")
        expect(page.locator("#draftMessage")).to_have_text(t["draftChanged"], timeout=15000)
        undo(page)
        if first_write == "answered":
            undo(page)
        expect(page.locator("#save")).to_be_disabled()
        asked = []
        page.on("dialog", lambda d: (asked.append(d.type), d.dismiss()))
        command(page, "#gear", "lang")
        other = {"en": "ko", "ko": "en"}[lang]
        expect(page.locator("html")).to_have_attribute("lang", other, timeout=10000)
        assert not asked
