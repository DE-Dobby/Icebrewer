"""The browser's own undo must not carry what was typed into one step's name
into the step which is open now."""
# ruff: noqa: F811

from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, editor, open_step, step,
)


def test_native_undo_keeps_other_names(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "publish")
        page.locator("#nm").click()
        page.keyboard.press("End")
        page.keyboard.type("xy")
        added = add_step(page, "load", "paid")
        # The note of the applied step stays while the pointer rests on it.
        page.mouse.move(0, 0)
        page.click("#rdChip")
        page.locator("#rdOn").click()
        # The run date panel is a dialog which leaves the rest of the page live.
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press("ControlOrMeta+z")
        assert "name" not in step(page, added)
        assert step(page, "publish")["name"].endswith("xy")
