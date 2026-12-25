"""Discarding an unfinished step takes back the run date only when the step
itself turned it on."""
# ruff: noqa: F811

from editor_core import (  # noqa: F401  (browser is a fixture)
    browser, card, editor, open_step, page_job,
)


def discard(page):
    card(page, "publish").click()
    page.click('#stepLeave [data-choice="drop"]')


def test_run_date_of_the_panel_stays(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "paid")
        page.fill("#ins textarea", "")
        page.click("#rdChip")
        page.click("#rdOn")
        page.click("#rdClose")
        discard(page)
        assert page_job(page)["run_date"]


def test_run_date_of_the_step_goes(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "orders")
        path = page.locator("#ins [data-c='0']")
        path.fill("orders_{run_date}.csv")
        page.click('#ins [data-b="main"]')
        page.click('#ins [data-b="cfg"]')
        page.click("#ins [data-f='rdUse']")
        assert page_job(page)["run_date"]
        path.fill("")
        discard(page)
        assert not page_job(page)["run_date"]
