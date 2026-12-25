"""A drag whose release never reached the card does not go on."""
# ruff: noqa: F811

from editor_core import browser, editor  # noqa: F401  (browser is a fixture)


def test_a_card_taken_away_while_held_is_not_dragged_afterwards(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        page.locator(".lb").nth(1).click()
        page.get_by_role("menuitem").first.click()
        added = page.locator(".n.s")
        key = added.get_attribute("data-k")
        card = page.locator(f'.n[data-k="{key}"]')

        def middle(locator):
            box = locator.bounding_box()
            return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

        x, y = middle(card)
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 30, y, steps=3)
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press("ControlOrMeta+z")
        card.wait_for(state="detached")
        page.mouse.up()
        page.keyboard.press("ControlOrMeta+Shift+z")
        card.wait_for()
        place = card.get_attribute("style")
        x, y = middle(page.locator('.n[data-k="paid"]'))
        page.mouse.move(x, y)
        page.mouse.move(x + 80, y + 20, steps=4)
        assert card.get_attribute("style") == place
