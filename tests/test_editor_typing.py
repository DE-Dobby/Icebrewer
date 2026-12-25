"""Typing Korean: an open syllable is neither doubled by a redraw nor left
out of a save.

Chrome's own input-method commands stand in for the keyboard.
"""

from pathlib import Path

from contextlib import contextmanager

import pytest
from editor_core import frames, until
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


@contextmanager
def late(page, route):
    """The server's answer waits, so that it arrives when the block calls it in:
    a redraw at a moment of the test's choosing."""
    waiting, open_ = [], []

    def hold(sent):
        sent.continue_() if open_ else waiting.append(sent)

    def arrive():
        until(page, lambda: waiting)
        open_.append(True)
        with page.expect_response(route):
            while waiting:
                waiting.pop().continue_()
        frames(page)

    page.route(route, hold)
    yield arrive
    assert open_, "The answer was never let in"


def test_redraw_during_a_syllable_does_not_double_it(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    files(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        keys = page.context.new_cdp_session(page)
        with late(page, "**/tables") as arrive:
            # The table step, drawn again once the tables there are have come.
            page.locator("#cv .n").last.click()
            field = page.locator("#nm")
            field.fill("")
            field.click()
            compose(page, keys, "ㅎ", "하")
            arrive()
            compose(page, keys, "한")
            keys.send("Input.insertText", {"text": "한"})
        expect(field).to_have_value("한")
        # The redraw which waited has been made, and typing goes on.
        compose(page, keys, "ㄱ", "글")
        keys.send("Input.insertText", {"text": "글"})
        expect(field).to_have_value("한글")
        expect(field).to_be_focused()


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
