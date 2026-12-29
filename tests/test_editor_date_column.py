"""The date column of a database step opens at one press, in each browser engine."""

import sqlite3

import pytest

from icebrewer import i18n
from editor_core import editor, until
from test_editor_run_date_state import JOB, SQLITE, turn_on


@pytest.fixture(params=["chromium", "webkit"])
def engine(request):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        try:
            browser = getattr(pw, request.param).launch()
        except playwright.Error as error:
            pytest.skip(str(error).splitlines()[0])
        yield browser
        browser.close()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_one_press_opens_the_date_columns(tmp_path, engine, monkeypatch, lang):
    pytest.importorskip("pg8000")
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "postgresql://u:p@127.0.0.1:1/shop")
    with sqlite3.connect(tmp_path / "shop.db") as db:
        db.execute("CREATE TABLE orders (id INTEGER, day DATE)")
    (tmp_path / "orders.yaml").write_text(
        JOB.replace("orders.csv", "{connection: shop, table: orders}")
    )
    words = i18n.strings(lang)
    with editor(tmp_path, engine, lang, SQLITE) as page:
        turn_on(page)
        held = []
        page.route("**/schema", held.append)
        page.locator(".n[data-k=orders]").click()
        button = page.locator('#rdRange [data-f="rdColumn"]')
        page.wait_for_timeout(500)
        assert not held, "a click on the step reads no database"
        button.click()
        options = page.locator("#rdRange [role=listbox] [role=option]")
        page.locator("#rdRange .sfNote").filter(has_text=words["fieldReading"]).wait_for()
        assert button.get_attribute("aria-expanded") == "true"
        until(page, lambda: held)
        for route in held:
            route.continue_()
        page.unroute("**/schema")
        options.filter(has_text="day").wait_for()
        assert options.count() == 2
        # By the keyboard: down to the day, and back on the button once chosen.
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        until(page, lambda: "day" in button.inner_text())
        assert button.evaluate("e => e === document.activeElement")
        assert not page.locator("#rdRange [role=listbox]").count()
        button.press("Enter")
        options.first.wait_for()
        page.keyboard.press("Escape")
        assert button.evaluate("e => e === document.activeElement")
        # The first choice takes no column again.
        button.click()
        options.filter(has_text=words["rdAllRows"]).click()
        until(page, lambda: words["rdAllRows"] in button.inner_text())
