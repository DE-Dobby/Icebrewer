"""Undo makes the rows of the group step anew: the focus stays where it was."""

import pytest
from editor_core import (  # noqa: F401  (browser is a fixture)
    browser, card, editor,
)

JOB = """collect:
  orders: orders.csv
transform:
  totals: {from: orders, group_by: region, metrics: {n: count(*), total: sum(amount)}}
serve:
  qa.totals: {from: totals, mode: overwrite}
"""
FOCUSED = "() => document.activeElement.dataset.f || document.activeElement.tagName"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_undo_keeps_the_focus_in_the_group_step(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("region,amount\na,1\nb,2\n")
    (tmp_path / "orders.yaml").write_text(JOB)
    with editor(tmp_path, browser, lang) as page:
        card(page, "totals").click()
        tab = page.locator('#ins [data-b="cfg"]')
        if tab.get_attribute("aria-selected") != "true":
            tab.click()
        # A removed calculation: the focus is on the link below, before and after.
        remove = page.locator('#ins [data-f="c0:remove"]')
        remove.click()
        expect(page.locator('#ins [data-f="c1:fn"]')).to_have_count(0)
        assert page.evaluate(FOCUSED) == "addCalc"
        page.keyboard.press("ControlOrMeta+z")
        expect(page.locator('#ins [data-f="c1:fn"]')).to_have_count(1)
        assert page.evaluate(FOCUSED) == "addCalc"
        # Another function: the focus stays on the list it was chosen in.
        function = page.locator('#ins [data-f="c1:fn"]')
        function.focus()
        function.select_option("avg")
        page.wait_for_timeout(500)
        page.keyboard.press("ControlOrMeta+z")
        expect(function).to_have_value("sum")
        assert page.evaluate(FOCUSED) == "c1:fn"
