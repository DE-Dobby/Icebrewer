"""The table of a load which a check stopped."""

from test_editor_menus import browser, editor  # noqa: F401 - shared fixture

JOB = """collect:
  orders: orders.csv
serve:
  shop.orders: {from: orders, mode: overwrite, check: {unique: id}}
"""


def test_the_last_run_is_named_over_what_a_stopped_load_says(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    (tmp_path / "orders.csv").write_text("id\n1\n2\n", encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        run = page.get_by_role("button", name="Run", exact=True)
        run.click()
        page.get_by_text("Completed", exact=True).first.wait_for()
        (tmp_path / "orders.csv").write_text("id\n1\n1\n", encoding="utf-8")
        run.click()
        page.get_by_text("Failed", exact=True).first.wait_for()
        page.locator(".n[data-k]").filter(has_text="shop.orders").click()
        expect(page.locator("#ins")).to_contain_text("Blocked by")
        expect(page.locator("#ins b", has_text="Last run")).to_be_visible()
