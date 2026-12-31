"""Two tabs, two browsers or a text editor on one job: nobody's work goes without a word."""

import json
import re

import pytest

from icebrewer import i18n
from icebrewer.pipeline import layout_file
from editor_core import until
from test_editor_draft_two import drafts, value
from test_editor_late import project
from test_editor_menus import browser, editor  # noqa: F401  (fixture)


def second(page, context=None):
    other = context.new_page() if context else page.context.new_page()
    other.goto(page.url)
    other.locator("#cv .n").first.wait_for()
    return other


def type_in(page, amount):
    with page.expect_response("**/draft_put"):
        value(page).fill(str(amount))


def saved(page):
    with page.expect_response("**/save"):
        page.click("#save")


def file(tmp_path, name="orders.yaml"):
    return (tmp_path / name).read_text()


def both_edit(tmp_path, page, other):
    """The first keeps a draft with 111, the second types 222 beside it."""
    from playwright.sync_api import expect

    type_in(page, 111)
    other.reload()
    other.locator("#cv .n").first.wait_for()
    expect(value(other)).to_have_value("111")
    type_in(page, 112)
    value(other).fill("222")
    expect(other.locator("#draftMessage.error")).to_be_visible(timeout=60_000)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("choice", ["keepEdits", "loadFile", "saveAs"])
def test_saved_by_the_first_while_the_second_edits(tmp_path, browser, lang, choice):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        other = second(page)
        both_edit(tmp_path, page, other)
        expect(other.locator("#draftWho")).to_contain_text(t["byTab"])
        saved(page)
        assert '"amount" > 112' in file(tmp_path)
        # Learns without pressing anything, by whom, and keeps the own edit.
        banner = other.locator("#changedElsewhere")
        expect(banner).to_contain_text(t["byTab"], timeout=60_000)
        expect(value(other)).to_have_value("222")
        # A reload keeps it, too.
        other.on("dialog", lambda d: d.accept())
        other.reload()
        held = other.locator("#cv .n[data-k='step']")
        expect(held).to_have_attribute("title", re.compile("222"))
        dialog = other.locator("#conflict[open]")
        expect(dialog.locator("#differs li")).to_contain_text("112")
        expect(dialog.locator("#differs li")).to_contain_text("222")
        assert '"amount" > 112' in file(tmp_path)
        if choice == "keepEdits":
            with other.expect_response("**/save"):
                other.click("#keepEdits")
            until(other, lambda: '"amount" > 222' in file(tmp_path))
            expect(other.locator("#draftNotice")).to_be_hidden()
            # And the first is told in turn.
            expect(page.locator("#changedElsewhere")).to_be_visible(timeout=60_000)
        elif choice == "loadFile":
            other.click("#loadFile")
            expect(value(other)).to_have_value("112")
            expect(other.locator("#draftNotice")).to_be_hidden()
            assert '"amount" > 112' in file(tmp_path)
        else:
            expect(other.locator("#saveAsName")).to_have_value("orders_copy.yaml")
            with other.expect_response("**/save"):
                other.click("#saveAs")
            until(other, lambda: (tmp_path / "orders_copy.yaml").exists())
            until(other, lambda: "orders_copy" in other.url)
            expect(value(other)).to_have_value("222")
            assert '"amount" > 222' in file(tmp_path, "orders_copy.yaml")
            assert '"amount" > 112' in file(tmp_path)
            assert not drafts(tmp_path)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("choice", ["keepEdits", "loadFile"])
def test_save_while_the_other_has_not_saved(tmp_path, browser, lang, choice):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        context = browser.new_context()
        other = second(page, context)
        both_edit(tmp_path, page, other)
        expect(other.locator("#draftWho")).to_contain_text(t["byBrowser"])
        before = file(tmp_path)
        other.click("#save")
        dialog = other.locator("#conflict[open]")
        expect(dialog.locator("#changedTitle")).to_have_text(t["draftOtherTitle"])
        expect(dialog.locator("#differs li")).to_contain_text("222")
        assert file(tmp_path) == before
        if choice == "keepEdits":
            with other.expect_response("**/save"):
                other.click("#keepEdits")
            until(other, lambda: '"amount" > 222' in file(tmp_path))
            # The first one's unsaved changes stay.
            assert len(drafts(tmp_path)) == 1 and "112" in drafts(tmp_path)[0]
            expect(value(page)).to_have_value("112")
            expect(page.locator("#changedElsewhere")).to_contain_text(
                t["byBrowser"], timeout=60_000
            )
        else:
            other.click("#loadFile")
            expect(value(other)).to_have_value("112")
            assert file(tmp_path) == before
        context.close()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_file_is_changed_outside(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        expect(value(page)).to_have_value("100")
        path = tmp_path / "orders.yaml"
        path.write_text(path.read_text().replace("100", "300"))
        banner = page.locator("#changedElsewhere")
        expect(banner).to_contain_text(t["byOutside"], timeout=60_000)
        page.click("#compareChanged")
        expect(value(page)).to_have_value("300")
        expect(banner).to_be_hidden()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_keep_my_edits_with_an_unfinished_setting(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{from: orders, filter: amount > 100}")
    path = tmp_path / "orders.yaml"
    with editor(tmp_path, browser, lang) as page:
        field = value(page)
        field.fill("")
        path.write_text("# a note\n" + path.read_text())
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        page.click("#keepEdits")
        # The Save is refused for the empty value. The page goes on from the file
        # as it is now: its values and checks are read.
        expect(page.locator("#conflict[open]")).to_have_count(0)
        assert "# a note" in path.read_text()
        said = i18n.strings(lang)["fileChanged"]
        expect(page.get_by_text(said).locator("visible=true")).to_have_count(0)
        value(page).fill("222")
        expect(page.get_by_text(said).locator("visible=true")).to_have_count(0)
        saved(page)
        until(page, lambda: '"amount" > 222' in path.read_text())
        expect(page.locator("#conflict[open]")).to_have_count(0)


MINE = "'\"amount\" > 222'"


def taken(page, lang):
    """Nothing was asked, and the page stands on the file."""
    from playwright.sync_api import expect

    said = i18n.strings(lang)["sameSaved"]
    expect(page.locator("#notice")).to_contain_text(said, timeout=60_000)
    expect(page.locator("#conflict[open]")).to_have_count(0)
    expect(page.locator("#changedElsewhere")).to_be_hidden()
    expect(page.locator("#draftNotice")).to_be_hidden()
    expect(page.locator("#save")).to_be_disabled()
    expect(page.locator("#cv .n[data-k='step']")).to_have_attribute(
        "title", re.compile("222")
    )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_save_whose_answer_was_lost_asks_nothing(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        type_in(page, 222)

        def lose(route):
            route.fetch()
            route.abort("connectionreset")

        page.route("**/save", lose)
        page.click("#save")
        taken(page, lang)
        assert '"amount" > 222' in file(tmp_path)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_draft_which_the_file_holds_asks_nothing(tmp_path, browser, lang):  # noqa: F811
    """The server died after writing the file and before it removed the draft."""
    project(tmp_path, "{from: orders, filter: amount > 100}")
    path = tmp_path / "orders.yaml"
    with editor(tmp_path, browser, lang) as page:
        type_in(page, 222)
        page.goto("about:blank")
        path.write_text(path.read_text().replace("amount > 100", MINE))
        page.go_back()
        taken(page, lang)
        assert not drafts(tmp_path)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_second_tab_with_the_same_edit_is_not_asked(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        other = second(page)
        type_in(page, 222)
        value(other).fill("222")
        other.evaluate("document.activeElement.blur()")
        saved(page)
        taken(other, lang)
        assert '"amount" > 222' in file(tmp_path)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_same_unsaved_edit_in_two_tabs_is_saved_without_a_question(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        other = second(page)
        type_in(page, 222)
        value(other).fill("222")
        saved(other)
        expect(other.locator("#conflict[open]")).to_have_count(0)
        until(other, lambda: '"amount" > 222' in file(tmp_path))


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("what", ["comments", "layout", "settings"])
def test_the_window_names_what_alone_differs(tmp_path, browser, lang, what):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    project(tmp_path, "{from: orders, filter: amount > 100}")
    path = tmp_path / "orders.yaml"
    with editor(tmp_path, browser, lang) as page:
        type_in(page, 222)
        # Outside, the same edit is made, and something the steps do not show.
        text = path.read_text().replace("amount > 100", MINE)
        if what == "comments":
            text = "# checked by hand\n" + text
        elif what == "settings":
            text += "retry: {times: 3, wait: 5m}\n"
        else:
            where = layout_file(path)
            where.parent.mkdir(exist_ok=True)
            where.write_text(json.dumps({"step": [8, 900]}))
        path.write_text(text)
        page.evaluate("document.activeElement.blur()")
        page.click("#save")
        said = page.locator("#conflict[open] #differs")
        key = {"comments": "onlyComments", "layout": "onlyLayout"}.get(what, "onlySettings")
        expect(said).to_contain_text(t[key])
        expect(said).not_to_contain_text(t["differsNone"])
        assert path.read_text() == text


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_differences_are_shown_beside_an_unfinished_check(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    project(tmp_path, "{from: orders, filter: amount > 100}")
    path = tmp_path / "orders.yaml"
    with editor(tmp_path, browser, lang) as page:
        type_in(page, 222)
        # A check which no table takes yet cannot be written.
        page.click("#lbs [data-kind=chk]")
        path.write_text(path.read_text().replace("amount > 100", "amount > 333"))
        page.evaluate("document.activeElement.blur()")
        page.click("#save")
        page.get_by_role("button", name=t["compareChoose"], exact=True).click()
        said = page.locator("#conflict[open] #differs")
        expect(said.locator("li")).to_contain_text("222")
        # Named as on its card, not by the key of the step.
        expect(said.locator("#differsLeft")).to_have_text(
            t["differsLeft"].replace("{names}", t["checksTitle"])
        )
        assert t["differsFailed"] not in said.inner_text()
        assert "connect the check" not in said.inner_text()
