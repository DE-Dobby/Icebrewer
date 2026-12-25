"""Undo on a step which was just added: the focus stays, and no page error."""

import json

import pytest
from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, editor,
)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_undo_of_the_first_connection_keeps_the_focus(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / ".icebrewer").mkdir()
    item = dict(kind="postgres", name="db", host="127.0.0.1", port="1", user="u", database="d", tls=False)
    (tmp_path / ".icebrewer/connections.json").write_text(json.dumps(dict(items={"db": item}, catalog="local")))
    with editor(tmp_path, browser, lang) as page:
        add_step(page, "db")
        select = page.locator("#ins select[data-c='0']")
        select.focus()
        select.select_option("db")
        page.wait_for_timeout(500)
        page.keyboard.press("ControlOrMeta+z")
        expect(select).to_have_value("")
        page.wait_for_timeout(500)
        expect(select).to_be_focused()
        expect(page.locator("#ins .frameHint:not(:empty)")).to_have_count(0)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_undo_of_an_added_tidy_step_raises_no_page_error(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    with editor(tmp_path, browser, lang) as page:
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        source = page.locator("#cv .n").first.get_attribute("data-k")
        step = add_step(page, "cols", source, between=True)
        page.locator("#ins [data-b='cfg']").click()
        page.wait_for_timeout(500)
        page.keyboard.press("ControlOrMeta+z")
        expect(page.locator(f"#cv .n[data-k='{step}']")).to_have_count(0)
        page.wait_for_timeout(500)
        assert errors == []
