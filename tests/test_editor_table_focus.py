"""Coming back to the window keeps what was chosen in the panel of a table."""
# ruff: noqa: F811

import pytest

from editor_core import (  # noqa: F401  (browser is a fixture)
    details,
    add_step, browser, editor, frames, open_step, refocus,
)


def test_new_table_stays_chosen(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        add_step(page, "load")
        page.click("#ins [data-kind='new']")
        page.locator("#ins #newName").wait_for()
        page.wait_for_load_state("networkidle")
        asked = []
        page.on("request", lambda sent: sent.url.endswith("/tables") and asked.append(sent))
        refocus(page)
        page.wait_for_load_state("networkidle")
        frames(page)
        assert page.locator("#ins #newName").is_visible()
        assert not asked


def test_chosen_kind_stays_through_a_preview(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "publish")
        page.locator("#ins #newName").wait_for()
        page.click("#ins [data-kind='existing']")
        page.locator("#ins #newName").wait_for(state="detached")
        page.route("**/verify", lambda sent: sent.fulfill(json=dict(
            ok=False, errors=["refused"], targets={}, results={}, steps={}, run_date=None)))
        details(page)
        page.click("#closeReport")
        frames(page)
        assert not page.locator("#ins #newName").count()


def test_one_input_field_on_a_table_step_without_input(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        add_step(page, "load")
        page.locator("#ins #tableStep").wait_for()
        assert page.locator("#ins select#parentStep").count() == 1


def test_failed_catalog_is_read_again_on_coming_back(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        page.route("**/tables", lambda sent: sent.abort())
        add_step(page, "load")
        page.locator("#ins [data-retry='catalog']").wait_for()
        page.unroute("**/tables")
        refocus(page)
        page.locator("#ins [data-retry='catalog']").wait_for(state="detached", timeout=5000)


def test_missing_input_stays_said_after_a_refused_save(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        add_step(page, "load")
        page.click("#save")
        page.locator("#alert").get_by_text("Input").wait_for()
        page.wait_for_load_state("networkidle")
        frames(page)
        assert page.locator("#ins select#parentStep ~ .fieldError:not(.frameHint)").inner_text() == "Missing input"


def test_the_empty_field_is_marked_after_staying_on_the_step(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "publish")
        page.click("#ins [data-f='pick2:remove:id']")
        page.click("#cv .n[data-k=orders]")
        page.click("#stepLeave [data-choice=keep]")
        frames(page)
        assert page.locator("#ins .fieldError", has_text="Enter a value.").count() == 1


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_undo_behind_a_menu_takes_nothing_from_the_name(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "publish")
        name = page.locator("#ins #nm")
        name.fill("")
        name.press_sequentially("sales.total")
        page.locator("#ins [role=tab][aria-selected=true]").click()
        for opener in ("#more", "#gear"):
            page.click(opener)
            page.locator("[role=menu]").wait_for()
            page.keyboard.press("ControlOrMeta+z")
            frames(page)
            assert name.input_value() == "sales.total"
            page.keyboard.press("Escape")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_undo_in_the_search_of_a_list_takes_nothing_from_the_name(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "publish")
        name = page.locator("#ins #nm")
        name.fill("")
        name.press_sequentially("sales.total")
        page.click("#ins [data-f='pick2']")
        page.locator("#ins [data-f='pick2:search']:focus").wait_for()
        page.keyboard.press("ControlOrMeta+z")
        frames(page)
        assert name.input_value() == "sales.total"
        # What was typed in the search itself is still taken back there.
        page.keyboard.type("order")
        page.keyboard.press("ControlOrMeta+z")
        frames(page)
        assert page.input_value("#ins [data-f='pick2:search']") != "order"
        assert name.input_value() == "sales.total"
