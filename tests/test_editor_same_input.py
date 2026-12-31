"""An input which is connected already stands apart in the list, and a step
joined with itself names its sides and leaves the key to the person."""
# ruff: noqa: F811


from editor_core import add_step, browser, editor, open_step  # noqa: F401


def test_the_same_input_is_offered_apart_and_the_sides_are_named(tmp_path, browser):
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n")
    with editor(tmp_path, browser, "en") as page:
        added = add_step(page, "join")
        open_step(page, added)
        page.select_option("#parentStep", "orders")
        apart = page.locator("#parentStep optgroup[label='Use the same input again'] option")
        assert apart.all_inner_texts() == ["orders · same as the left"]
        page.select_option("#parentStep", "orders")
        page.locator("#ins", has_text="orders (left)").first.wait_for()
        page.locator("#ins", has_text="orders (right)").first.wait_for()
        page.wait_for_timeout(1500)
        assert page.locator("#ins .combinePair .sfCombo", has_text="Choose a column").count() == 2
