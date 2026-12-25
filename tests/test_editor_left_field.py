"""A required field of a new step says so once it was left, also when the step
came from the + of its band, which puts the focus into the field at once."""
# ruff: noqa: F811

from editor_core import add_step, browser, editor  # noqa: F401  (browser is a fixture)


def test_band_added_step_marks_the_left_field(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        add_step(page, "load")
        field = page.locator("#ins [data-c='0']")
        field.wait_for()
        assert field.evaluate("e => e === document.activeElement")
        assert field.get_attribute("aria-invalid") != "true"
        page.locator("#nm").focus()
        page.locator("#ins [data-c='0'][aria-invalid='true']").wait_for()
