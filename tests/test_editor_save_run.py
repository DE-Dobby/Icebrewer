"""Run on unsaved changes saves first, and asks once where a full replace would
change rows which the table has now."""
# ruff: noqa: F811


from editor_core import browser, editor, open_step, until  # noqa: F401

JOB = """name: daily
collect:
  orders: orders.csv
transform:
  paid:
    from: orders
    sql: SELECT * FROM orders WHERE amount > 0
serve:
  sales.daily:
    from: paid
    mode: overwrite
"""


def test_a_change_of_a_full_replace_is_asked_once(tmp_path, browser):
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n2,20\n3,30\n")
    with editor(tmp_path, browser, "en") as page:
        go = page.locator("#go")
        assert go.inner_text().strip() == "Run"
        go.click()
        page.locator("#st", has_text="Succeeded").wait_for()
        assert not page.locator("#saveRun").is_visible()

        open_step(page, "paid")
        page.locator("#ins textarea").first.fill("SELECT * FROM orders WHERE amount > 15")
        page.locator("#ins textarea").first.blur()
        until(page, lambda: go.inner_text().strip() == "Save & run")
        go.click()
        asked = page.locator("#saveRun")
        asked.wait_for()
        until(page, lambda: "counting" not in asked.inner_text())
        said = asked.inner_text()
        assert "3 rows" in said and "2 rows" in said and "amount > 0 → " in said and "amount > 15" in said
        assert "amount > 15" not in (tmp_path / "orders.yaml").read_text()
        page.click("#cancelSaveRun")
        assert "amount > 15" not in (tmp_path / "orders.yaml").read_text()

        go.click()
        page.click("#saveAndRun")
        page.locator("#st", has_text="Succeeded").wait_for()
        assert "amount > 15" in (tmp_path / "orders.yaml").read_text()
        until(page, lambda: go.inner_text().strip() == "Run")


def test_a_change_which_keeps_the_rows_is_asked_too(tmp_path, browser):
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n2,20\n")
    with editor(tmp_path, browser, "en") as page:
        page.click("#go")
        page.locator("#st", has_text="Succeeded").wait_for()
        open_step(page, "paid")
        page.locator("#ins textarea").first.fill("SELECT * FROM orders WHERE amount > 1")
        page.locator("#ins textarea").first.blur()
        until(page, lambda: page.locator("#go").inner_text().strip() == "Save & run")
        page.click("#go")
        # The numbers fill the question; they never take a table out of it.
        asked = page.locator("#saveRun")
        until(page, lambda: "2 rows → 2 rows" in asked.inner_text())


def test_the_question_never_shows_the_same_text_twice(tmp_path, browser):
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n2,20\n3,30\n")
    with editor(tmp_path, browser, "en") as page:
        go = page.locator("#go")
        go.click()
        page.locator("#st", has_text="Succeeded").wait_for()
        open_step(page, "paid")
        sql = page.locator("#ins textarea").first
        was = sql.input_value()
        sql.fill(was.replace(" FROM ", "\nFROM "))
        sql.blur()
        until(page, lambda: go.inner_text().strip() == "Save & run")
        go.click()
        asked = page.locator("#saveRun")
        asked.wait_for()
        said = asked.inner_text()
        assert "only spaces or line breaks differ" in said, said
        assert "→ SELECT" not in said
