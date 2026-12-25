"""A line taken away with the keyboard on its button: the focus stays on a line."""

import pytest
from editor_core import (  # noqa: F401  (browser is a fixture)
    browser, editor,
)

ON_LINE = "() => document.activeElement.closest('.pl')?.dataset.p ?? document.activeElement.tagName"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_deleting_a_line_keeps_the_focus_at_its_place(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    with editor(tmp_path, browser, lang) as page:
        lines = page.locator("#cv .hit")
        before = lines.count()
        lines.first.dispatch_event("click")
        page.locator("#cv .pl[data-p='0']").focus()
        page.keyboard.press("Delete")
        expect(lines).to_have_count(before - 1)
        page.wait_for_timeout(300)
        assert page.evaluate(ON_LINE) == "0"
        page.keyboard.press("ControlOrMeta+z")
        expect(lines).to_have_count(before)
        page.wait_for_timeout(300)
        assert page.evaluate(ON_LINE) != "BODY"
