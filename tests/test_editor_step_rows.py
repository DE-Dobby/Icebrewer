"""The strip under the canvas shows the rows of the pressed step from one
calculation of all steps, until a setting changes."""
# ruff: noqa: F811


from editor_core import browser, editor, open_step, until  # noqa: F401

JOB = """name: daily
collect:
  orders: orders.csv
transform:
  paid:
    from: orders
    filter: amount > 10
serve:
  sales.daily:
    from: paid
    mode: overwrite
"""


def test_rows_of_a_step_are_read_once_for_all_steps(tmp_path, browser):
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id,status,amount\n1,new,10\n2,paid,2000\n3,paid,3000\n")
    with editor(tmp_path, browser, "en") as page:
        asked = []
        page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/flow") else None)
        open_step(page, "paid")
        page.click("#readRows")
        strip = page.locator(".stepRows")
        strip.locator("tbody tr").nth(1).wait_for()
        said = strip.inner_text()
        assert "Kept 2" in said and "Of all rows" in said
        assert "paid 2" in said and "2000 ~ 3000" in said
        strip.locator("[data-view=removed]").click()
        until(page, lambda: "new" in strip.inner_text() and "3000" not in strip.inner_text())
        open_step(page, "orders")
        strip.locator("tbody tr").nth(2).wait_for()
        assert len(asked) == 1 and not page.locator("#readRows").count()

        open_step(page, "paid")
        page.fill("#nm", "settled")
        page.locator("#readRows").wait_for()
        assert not page.locator(".stepRows").count() and len(asked) == 1


def test_the_preview_opens_on_what_the_load_changes(tmp_path, browser):
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id,status,amount\n1,new,10\n2,paid,20\n")
    with editor(tmp_path, browser, "en") as page:
        page.click("#verify")
        page.locator("#report .pvStep h3", has_text="sales.daily").wait_for()
