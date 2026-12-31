"""The keyboard at the flow: lines can be cut, a step panel shut, and the code
box shows that it has the keyboard."""

# ruff: noqa: F811

from urllib.parse import urljoin

from test_editor_menus import browser, editor  # noqa: F401


def test_escape_shuts_the_panel_and_tab_reaches_the_cut_of_a_line(tmp_path, browser):
    from playwright.sync_api import expect

    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=orders.yaml"))
        page.locator("#cv .n").first.click()
        expect(page.locator(".setPane #nm")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator(".setPane #nm")).to_have_count(0)
        assert page.evaluate("document.activeElement.classList.contains('n')")
        cuts = page.locator("#cv .px")
        assert cuts.count() and all(
            cuts.nth(i).get_attribute("tabindex") == "0" for i in range(cuts.count())
        )
        page.locator('#lbs [data-kind="collect"]').click()
        page.locator('[data-f="pyStep:size"]').click()
        code = page.locator('[data-f="pyStep:code"]')
        code.focus()
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Tab")
        assert code.evaluate("e => getComputedStyle(e).outlineStyle") == "solid"
