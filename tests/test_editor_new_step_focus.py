"""A step chosen from the menu with the keyboard takes the focus, not the page."""

from test_editor_menus import browser, editor  # noqa: F401  (fixture)

JOB = """collect: {orders: orders.csv}
serve: {s.t: {from: orders, mode: overwrite}}
"""


def test_focus_stays_with_the_new_step(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.csv").write_text("a\n1\n")
    (tmp_path / "orders.yaml").write_text(JOB)
    with editor(tmp_path, browser, "en") as page:
        for kind in "cols filt dd chk join union agg sql split embed load".split():
            page.reload()
            source = page.locator('#cv .n[data-k="orders"]')
            source.focus()
            page.keyboard.press("+")
            page.locator(f'.mn button[data-t="{kind}"]').focus()
            page.keyboard.press("Enter")
            page.wait_for_function(
                """() => {
                  const a = document.activeElement;
                  return sel !== "orders" && a !== document.body
                    && (!!a.closest("#ins") || a.dataset.k === sel);
                }"""
            )
            page.evaluate("sessionStorage.clear()")
