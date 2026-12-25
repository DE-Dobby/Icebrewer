"""A save which cannot go through keeps the focus, and brings the step which
it chose into sight."""
# ruff: noqa: F811


from editor_core import add_step, browser, card, editor, focused, open_step, until  # noqa: F401


def test_refused_save_keeps_the_focus(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "paid")
        page.fill("#nm", "Renamed")
        page.route("**/save", lambda sent: sent.fulfill(json={"error": "refused here"}))
        page.click("#save")
        page.locator("#alert", has_text="refused here").wait_for()
        until(page, lambda: focused(page, "#save"))


def test_unfinished_step_is_brought_into_sight(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        added = add_step(page, "load")
        open_step(page, "orders", leave=True)
        for _ in range(6):
            page.click("#zi")
        page.locator("#vw").evaluate("v => v.scrollTo(0, 0)")

        def seen():
            box, view = card(page, added).bounding_box(), page.locator("#vw").bounding_box()
            return box["x"] >= view["x"] and box["x"] + box["width"] <= view["x"] + view["width"] + 1

        assert not seen()
        page.click("#save")
        until(page, seen)
