"""Faults seen in the pictures of the documents: a chosen card, the foot of the
results, the bar of steps in a narrow flow and the list of what to compare with."""
# ruff: noqa: F811

import pytest

from icebrewer import i18n
from editor_core import browser, editor, saved, until  # noqa: F401  (browser is a fixture)

JOB = """collect: {orders: orders.csv, customers: customers.csv}
transform:
  paid: {from: orders, filter: id > 1}
  enriched: {join: [paid, customers], by: cid, how: left}
serve:
  shop.daily_by_region_of_the_shop: {from: enriched, mode: overwrite}
"""


def project(root):
    (root / "orders.csv").write_text("id,cid\n1,1\n2,2\n3,1\n")
    (root / "customers.csv").write_text("cid,region\n1,a\n2,b\n")
    (root / "orders.yaml").write_text(JOB)


def open_job(page, root):
    page.set_viewport_size({"width": 1440, "height": 900})


def run(page, lang):
    page.click("#go")
    until(page, lambda: page.locator("#st").inner_text() == i18n.strings(lang)["success"])
    saved(page)


def outside(card):
    """The parts of a card which its box does not hold."""
    return card.evaluate("""n => {
        const box = n.getBoundingClientRect();
        return [...n.querySelectorAll('.station, b, small')].filter(e => {
            const r = e.getBoundingClientRect();
            return r.height && (r.top < box.top - 1 || r.bottom > box.bottom + 1);
        }).map(e => e.textContent);
    }""")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_box_of_a_chosen_card_holds_all_of_it(tmp_path, browser, lang):
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        open_job(page, tmp_path)
        cards = page.locator("#cv .n")
        for _ in range(2):
            long = cards.filter(has_text="shop.daily")
            assert long.locator("b").bounding_box()["height"] > 30, "the name is on two lines"
            for i in range(cards.count()):
                cards.nth(i).click()
                assert outside(cards.nth(i)) == []
            # And with the counts and the change of rows.
            run(page, lang)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_results_end_in_room_which_fades_and_not_in_half_a_line(tmp_path, browser, lang):
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        open_job(page, tmp_path)
        run(page, lang)
        page.locator("#cv .n[data-k=enriched]").click()
        body = page.locator(".resBody:visible")
        fade, room, gap = body.evaluate("""box => {
            box.scrollTop = box.scrollHeight;
            const last = Math.max(...[...box.querySelectorAll('*')].filter(e => e.getClientRects().length)
                .map(e => e.getBoundingClientRect().bottom));
            const style = getComputedStyle(box);
            return [style.maskImage, parseFloat(style.paddingBottom), box.getBoundingClientRect().bottom - last];
        }""")
        assert "linear-gradient" in fade
        # At the end of the scroll the fade lies over nothing.
        assert room >= 28 and gap >= 27


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_bar_of_steps_leaves_steps_out_and_does_not_press_names(tmp_path, browser, lang):
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        open_job(page, tmp_path)
        page.get_by_role("button", name=i18n.strings(lang)["yamlBoth"], exact=True).click()
        page.locator("#cv .n[data-k=enriched]").click()
        buttons = page.locator("#lbs .dk:visible")
        bar = page.locator("#lbs")
        until(page, lambda: bar.evaluate("b => b.scrollWidth <= b.clientWidth + 1"))
        for kind in ("cols", "filt", "join", "agg", "sql", "py", "load"):
            assert page.locator(f"#lbs [data-kind={kind}]").is_visible(), kind
        # Remove duplicates leaves first, then Union, then Check.
        gone = [page.locator(f"#lbs [data-kind={kind}]").is_hidden() for kind in ("dd", "union", "chk")]
        assert gone == sorted(gone, reverse=True), gone
        if lang == "en":
            assert gone[0]
        boxes = buttons.evaluate_all("""all => all.map(b => {
            const label = b.querySelector('span').getBoundingClientRect(), box = b.getBoundingClientRect();
            return [box.left, box.right, label.height, label.width <= box.width];
        })""")
        assert all(height < 20 and fits for _, _, height, fits in boxes), boxes
        assert all(a[1] <= b[0] + 0.5 for a, b in zip(boxes, boxes[1:])), boxes
