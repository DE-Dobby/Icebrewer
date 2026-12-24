"""Typing Korean: an open syllable is neither doubled by a redraw nor left
out of a save.

Chrome's own input-method commands stand in for the keyboard.
"""

from pathlib import Path

import pytest

from test_editor_menus import browser, editor  # noqa: F401


def saved(page, path):
    """The file once the save is written; unsaved text stays as it was."""
    before = (path.parent / "before.yaml").read_text(encoding="utf-8")
    for _ in range(200):
        if (text := path.read_text(encoding="utf-8")) != before:
            return text
        page.wait_for_timeout(50)
    return before


def files(tmp_path):
    """What the example workflow reads, so that it can be saved."""
    examples = Path(__file__).resolve().parents[1] / "examples"
    for source, name in (("orders.yaml", "before.yaml"), ("orders.csv", "orders.csv")):
        (tmp_path / name).write_bytes((examples / source).read_bytes())


def compose(page, keys, *stages):
    for stage in stages:
        keys.send(
            "Input.imeSetComposition",
            {"text": stage, "selectionStart": len(stage), "selectionEnd": len(stage)},
        )


def step_name(page, key):
    page.locator(f'.n[data-k="{key}"]').click()
    field = page.locator("#nm")
    field.fill("")
    field.click()
    return field


def test_redraw_during_a_syllable_does_not_double_it(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    with editor(tmp_path, browser, "ko") as page:
        keys = page.context.new_cdp_session(page)
        field = step_name(page, "orders")
        compose(page, keys, "ㅎ", "하")
        page.evaluate("draw()")
        compose(page, keys, "한")
        keys.send("Input.insertText", {"text": "한"})
        expect(field).to_have_value("한")
        # The redraw which waited is made once the syllable is finished.
        compose(page, keys, "ㄱ", "글")
        keys.send("Input.insertText", {"text": "글"})
        expect(field).to_have_value("한글")
        expect(field).to_be_focused()


def test_held_redraw_is_made_after_the_syllable(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    with editor(tmp_path, browser, "ko") as page:
        keys = page.context.new_cdp_session(page)
        step_name(page, "orders")
        page.evaluate("window.before = document.querySelector('#nm')")
        compose(page, keys, "하")
        page.evaluate("draw()")
        assert page.evaluate("before.isConnected")
        keys.send("Input.insertText", {"text": "하"})
        for _ in range(100):
            if not page.evaluate("before.isConnected"):
                break
            page.wait_for_timeout(50)
        assert not page.evaluate("before.isConnected")
        expect(page.locator("#nm")).to_have_value("하")
        expect(page.locator("#nm")).to_be_focused()


def test_a_step_editor_drawing_itself_keeps_the_syllable(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    files(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        keys = page.context.new_cdp_session(page)
        page.evaluate("add('cols', 300, 200, 'orders'); draw()")
        field = page.locator('#tidy input:not([type="checkbox"]):not([type="search"])')
        field = field.first
        field.fill("")
        field.click()
        compose(page, keys, "ㅎ", "하")
        page.evaluate("tidyRender()")
        compose(page, keys, "한")
        keys.send("Input.insertText", {"text": "한"})
        expect(field).to_have_value("한")


def test_redraw_keeps_the_scroll_of_a_long_text(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "ko") as page:
        page.locator('.n[data-k="paid"]').click()
        area = page.locator("#ins textarea").first
        area.fill("\n".join(f"-- {line}" for line in range(80)))
        area.evaluate("a => a.scrollTop = 300")
        page.evaluate("draw()")
        assert area.evaluate("a => a.scrollTop") == 300


@pytest.mark.parametrize("order", ["open", "safari"])
def test_save_during_a_syllable_saves_what_is_seen(tmp_path, browser, order):  # noqa: F811
    from playwright.sync_api import expect

    files(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        keys = page.context.new_cdp_session(page)
        step_name(page, "paid")
        compose(page, keys, "ㅎ", "하", "한")
        if order == "safari":
            keys.send("Input.insertText", {"text": "한"})
            page.evaluate(
                """document.querySelector('#nm').dispatchEvent(new KeyboardEvent('keydown',
                    {key:'s',code:'KeyS',keyCode:229,ctrlKey:true,bubbles:true,cancelable:true}))"""
            )
        else:
            page.keyboard.press("Control+s")
        assert "한" in saved(page, tmp_path / "orders.yaml")
        expect(page.locator("#nm")).to_have_value("한")
        expect(page.locator("#nm")).to_be_focused()
