"""Behaviour of the editor which no test held before the pages are rewritten."""

from contextlib import contextmanager

from icebrewer import i18n
from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, card, chosen, editor, keys, open_step, page_job, undo,
)

EN = i18n.strings("en")
JOB = """collect:
  orders: orders.csv
transform:
  paid: {from: orders, filter: amount > 0}
serve:
  qa.out: {from: paid, mode: overwrite}
"""


def project(root):
    (root / "orders.csv").write_text("id,amount\n1,10\n2,20\n")
    (root / "orders.yaml").write_text(JOB)


@contextmanager
def touch(browser, url):  # noqa: F811
    """The same editor on a wide screen which is touched: no mouse, no hover."""
    context = browser.new_context(
        viewport={"width": 1280, "height": 720}, has_touch=True, is_mobile=True
    )
    try:
        page = context.new_page()
        page.set_default_timeout(60_000)
        page.goto(url)
        page.locator("#cv .n").first.wait_for()
        yield page
    finally:
        context.close()


def test_undo_in_a_field_is_the_fields_own(tmp_path, browser):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        # An edit of the job, made outside any field.
        card(page, "paid").click()
        page.keyboard.press("Delete")
        card(page, "paid").wait_for(state="detached")
        open_step(page, "orders")
        name = page.locator("#nm")
        was = name.input_value()
        name.press("End")
        page.keyboard.type("xyz")
        for _ in range(8):
            page.keyboard.press("ControlOrMeta+z")
            if name.input_value() == was:
                break
        assert name.input_value() == was
        # However often it is pressed there, the job's own edit stays.
        for _ in range(3):
            page.keyboard.press("ControlOrMeta+z")
        assert name.input_value() == was and not card(page, "paid").count()
        # Outside the field the same key takes back the job's edits.
        for _ in range(8):
            undo(page)
            if card(page, "paid").count():
                break
        card(page, "paid").wait_for()


def test_a_card_is_dragged_by_touch(tmp_path, browser):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, "en") as desk:
        with touch(browser, desk.url) as page:
            before = page_job(page)["steps"]
            paid = card(page, "paid")
            box = paid.bounding_box()
            x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            finger = page.context.new_cdp_session(page)

            def send(kind, at=None):
                points = [] if at is None else [dict(x=at[0], y=at[1])]
                finger.send("Input.dispatchTouchEvent", dict(type=kind, touchPoints=points))

            send("touchStart", (x, y))
            for step in range(1, 9):
                send("touchMove", (x + 20 * step, y + 5 * step))
            send("touchEnd")
            page.wait_for_function(
                "([x]) => document.querySelector(\"#cv .n[data-k=paid]\")"
                ".getBoundingClientRect().x > x",
                arg=[box["x"] + 50],
            )
            after = page_job(page)["steps"]
            assert after["paid"]["x"] > before["paid"]["x"]
            assert after["paid"]["y"] > before["paid"]["y"]
            # Only that card moved, and nothing was connected anew.
            assert after["paid"]["inputs"] == before["paid"]["inputs"]
            assert after["orders"] == before["orders"]
            assert chosen(page) == "paid"


def open_menu(page, tap):
    button = page.locator(".lb").nth(1)
    button.tap() if tap else button.click()
    menu = page.locator('[role=menu]')
    menu.wait_for()
    return menu


def rows(menu):
    """How high the choices are, and how many tell what they do."""
    return menu.evaluate(
        """menu => {
          const rows = [...menu.querySelectorAll('[role=menuitem]')];
          return [Math.min(...rows.map(r => r.getBoundingClientRect().height)),
            rows.filter(r => r.querySelector('small')?.checkVisibility()).length,
            rows.length];
        }"""
    )


def test_the_menu_is_a_sheet_under_a_finger(tmp_path, browser):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, "en") as desk:
        height, told, count = rows(open_menu(desk, False))
        # Under a mouse the rows are low and explain nothing by themselves.
        assert height < 48 and told == 0 and count > 5
        desk.keyboard.press("Escape")
        with touch(browser, desk.url) as page:
            menu = open_menu(page, True)
            height, told, many = rows(menu)
            assert height >= 48 and told == many == count
            assert "inline" in menu.get_attribute("class").split()
            menu.locator('[data-t="sql"]').tap()
            page.locator("#cv .n").nth(3).wait_for()
            # The entries of the More menu are high enough for a finger too.
            page.locator("#more").tap()
            assert rows(page.locator("[role=menu]"))[0] >= 44


def test_focus_and_caret_stay_over_a_redraw(tmp_path, browser):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "orders")
        field = page.locator('#ins [data-c="0"]')
        field.focus()
        field.evaluate("e => e.setSelectionRange(2, 5)")
        # A run from the command line finished: the page draws all anew.
        page.route(
            "**/progress",
            lambda sent: sent.fulfill(
                json=dict(
                    run=dict(run_id="b" * 32, status="success", started="2026-01-01T00:00:00"),
                    same_version=False,
                    run_date=None,
                )
            ),
        )
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.locator("#notice").filter(has_text=EN["earlierCounts"]).wait_for()
        assert field.evaluate(
            "e => [e === document.activeElement, e.selectionStart, e.selectionEnd]"
        ) == [True, 2, 5]
