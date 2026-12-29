"""Column lineage on the React editor: the calculations and the marks on cards."""

import pytest

from editor_core import preview
from test_editor_menus import browser, editor  # noqa: F401

MARKS = """() => Object.fromEntries([...document.querySelectorAll('#cv .n')].map(card =>
  [card.dataset.k, ['traced', 'influences', 'faded'].filter(c => card.classList.contains(c))]))"""


def project(tmp_path):
    (tmp_path / "orders.csv").write_text("id,amount\n1,100\n")
    (tmp_path / "other.csv").write_text("z\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv, other: other.csv}\n"
        "transform:\n"
        "  doubled: {from: orders, sql: 'select id, amount * 2 as twice from orders'}\n"
        "serve:\n"
        "  qa.out: {from: doubled, mode: overwrite}\n"
        "  qa.other: {from: other, mode: overwrite}\n"
    )


def test_a_calculated_column_shows_its_calculation_and_marks_cards(
    tmp_path,
    browser,  # noqa: F811
    monkeypatch,
):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.click("#go")
        page.wait_for_load_state("networkidle")
        page.click(".n[data-k=doubled]")
        page.click('[data-b="main"]')
        page.click("#lineage button")
        page.select_option("#lineage select", "twice")
        page.click("#lineage summary")
        assert "amount * 2" in page.inner_text("#lineage code")
        marks = page.evaluate(MARKS)
        assert marks["orders"] == ["traced"]
        assert marks["other"] == ["faded"]
        page.select_option("#lineage select", "")
        assert not any(page.evaluate(MARKS).values())
        page.select_option("#lineage select", "twice")
        # The marks go when another step is chosen.
        page.click(".n[data-k=orders]")
        assert not any(page.evaluate(MARKS).values())
        assert not errors


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_switching_the_run_date_closes_the_picker_with_its_marks(
    tmp_path,
    browser,  # noqa: F811
    lang,
):
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.wait_for_load_state("networkidle")
        page.click(".n[data-k=doubled]")
        page.click('[data-b="main"]')
        page.click("#lineage button")
        page.select_option("#lineage select", "twice")
        assert page.evaluate(MARKS)["orders"] == ["traced"]
        page.click("#rdChip")
        page.click("#rdOn")
        page.wait_for_selector("#lineage button")
        assert not page.locator("#lineage select").count()
        assert not any(page.evaluate(MARKS).values())


def rename(page):
    page.locator("#ins #nm").press("End")
    page.keyboard.type("x")


def drag(page):
    box = page.locator("#cv .n[data-k=doubled]").bounding_box()
    # By its shape: a step has no box, so the corners around it are the canvas.
    x = box["x"] + box["width"] / 2
    page.mouse.move(x, box["y"] + 20)
    page.mouse.down()
    page.mouse.move(x + 60, box["y"] + 20, steps=6)
    page.mouse.up()


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize(
    "act",
    [rename, drag],
    ids=["rename", "drag"],
)
def test_the_picker_does_not_stay_open_without_its_marks(
    tmp_path,
    browser,  # noqa: F811
    lang,
    act,
):
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.wait_for_load_state("networkidle")
        page.click(".n[data-k=doubled]")
        page.click('[data-b="main"]')
        page.click("#lineage button")
        page.select_option("#lineage select", "twice")
        assert page.evaluate(MARKS)["orders"] == ["traced"]
        # The preview has a window of its own, and the marks are still there after it.
        preview(page)
        page.click("#closeReport")
        assert page.locator("#lineage select").input_value() == "twice"
        assert page.evaluate(MARKS)["orders"] == ["traced"]
        act(page)
        page.wait_for_selector("#lineage button")
        assert not page.locator("#lineage select").count()
        assert not any(page.evaluate(MARKS).values())


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_run_in_another_tab_closes_the_picker_of_the_earlier_run(
    tmp_path,
    browser,  # noqa: F811
    lang,
):
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.wait_for_load_state("networkidle")
        page.click(".n[data-k=doubled]")
        page.click('[data-b="main"]')
        page.click("#lineage button")
        page.select_option("#lineage select", "twice")
        other = page.context.new_page()
        other.goto(page.url)
        other.click("#go")
        other.wait_for_load_state("networkidle")
        page.bring_to_front()
        page.wait_for_selector("#lineage button")
        other.close()
        assert not any(page.evaluate(MARKS).values())


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_failed_reading_gives_the_button_back_on_the_card_and_on_the_tab(
    tmp_path,
    browser,  # noqa: F811
    lang,
):
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.wait_for_load_state("networkidle")
        page.click(".n[data-k=doubled]")
        page.click('[data-b="main"]')
        page.route("**/lineage", lambda route: route.abort())
        for again in (".n[data-k=doubled]", '[data-b="main"]'):
            page.click("#lineage button")
            page.wait_for_selector("#lineage button", state="detached")
            page.click(again)
            page.wait_for_selector("#lineage button", timeout=3000)
        page.unroute("**/lineage")
        page.click("#lineage button")
        page.select_option("#lineage select", "twice")
