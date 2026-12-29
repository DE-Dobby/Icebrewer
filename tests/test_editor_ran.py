"""The counts of the last run stay on the cards for as long as they are true."""
# ruff: noqa: F811

import pytest

from icebrewer import i18n
from editor_core import browser, editor, open_step, saved, undo, until  # noqa: F401

JOB = """collect: {orders: orders.csv}
transform:
  paid: {from: orders, filter: amount > 1}
  big: {from: paid, sql: "SELECT * FROM paid WHERE amount > 2"}
serve:
  qa.out: {from: big, mode: overwrite}
"""


def project(root):
    (root / "orders.csv").write_text("id,amount\n1,1\n2,2\n3,3\n4,4\n")
    (root / "orders.yaml").write_text(JOB)


def counts(page):
    # The mark of an unsaved edit is no part of the counts.
    changed = i18n.strings("en")["changedMark"]
    found = page.locator("#cv .n").evaluate_all(
        "all => Object.fromEntries(all.map(n => [n.dataset.k, n.innerText.replace(/^.*\\n/, '')]))"
    )
    return {k: v.removesuffix("\n" + changed) for k, v in found.items()}


def run(page, t):
    page.click("#go")
    until(page, lambda: page.locator("#st").inner_text() == t["success"])
    saved(page)


def change_filter(page, value="3"):
    page.fill("#conditions input[inputmode=decimal]", value)


def change_sql(page):
    page.fill("#ins textarea", "SELECT * FROM paid WHERE amount > 3")


def cancel(page):
    page.click("#stepCancel")


STEPS = {"filter": ("paid", change_filter), "sql": ("big", change_sql)}


@pytest.mark.parametrize("reload", [False, True])
@pytest.mark.parametrize("kind", STEPS)
def test_cancel_and_undo_bring_the_counts_back(tmp_path, browser, kind, reload):
    t = i18n.strings("en")
    key, change = STEPS[kind]
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        run(page, t)
        if reload:
            page.reload()
            page.locator("#cv .n").first.wait_for()
        ran = counts(page)
        for back in (cancel, undo):
            open_step(page, key)
            change(page)
            until(page, lambda: counts(page) != ran)
            # What the changed step reads from is still as it ran.
            assert counts(page)["orders"] == ran["orders"]
            back(page)
            until(page, lambda: counts(page) == ran)


def test_the_old_value_typed_back_brings_the_counts_back(tmp_path, browser):
    t = i18n.strings("en")
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        run(page, t)
        ran = counts(page)
        open_step(page, "paid")
        change_filter(page)
        until(page, lambda: counts(page) != ran)
        change_filter(page, "1")
        until(page, lambda: counts(page) == ran)
        # The draft of an unsaved change is shown over the run which was saved.
        change_filter(page)
        page.locator("#saveState.clean").wait_for(state="detached")
        page.wait_for_timeout(1500)
        page.reload()
        until(page, lambda: page.locator("#cv .n").count() == 4)
        until(page, lambda: counts(page)["orders"] == ran["orders"])
        open_step(page, "paid")
        change_filter(page, "1")
        until(page, lambda: counts(page) == ran)


def test_a_name_and_a_moved_card_keep_the_counts(tmp_path, browser):
    t = i18n.strings("en")
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        run(page, t)
        ran = counts(page)
        open_step(page, "paid")
        page.fill("#nm", "Paid orders")
        until(page, lambda: page.locator("#cv .n[data-k=paid]").inner_text().startswith("Paid orders"))
        assert counts(page) == ran
        card = page.locator("#cv .n[data-k=big]")
        before = card.bounding_box()
        page.mouse.move(before["x"] + 20, before["y"] + 20)
        page.mouse.down()
        page.mouse.move(before["x"] + 20, before["y"] + 120, steps=8)
        page.mouse.up()
        until(page, lambda: card.bounding_box()["y"] > before["y"] + 40)
        assert counts(page) == ran
