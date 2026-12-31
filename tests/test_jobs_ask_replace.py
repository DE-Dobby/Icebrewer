"""The jobs list starts an unchanged job at once. Where the file would replace a
table otherwise than its last load did, the editor asks its own question."""

from editor_core import browser, editor  # noqa: F401  (browser is a fixture)

from icebrewer import jobs, storage

JOB = """name: Kept rows
collect:
  a: orders.csv
transform:
  kept:
    from: a
    sql: |
      SELECT * FROM a WHERE id > 0
serve:
  qa.out:
    from: kept
    mode: overwrite
"""


def test_the_list_leads_to_the_question_of_the_editor(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")

    def rows():
        return storage.catalog(tmp_path).load_table("qa.out").scan().to_arrow().num_rows

    with editor(tmp_path, browser, "en") as page:
        page.click("#go")
        page.locator("#st", has_text="Succeeded").wait_for()
        page.click('a[href="/jobs"]')
        start = page.locator('#items [data-op="start"]')
        with page.expect_response("**/start"):
            start.click()
        page.locator("#items tr[data-state=success]").wait_for()
        assert "/jobs" in page.url

        path = tmp_path / "orders.yaml"
        path.write_text(path.read_text().replace("id > 0", "id > 1"))
        # The list starts the registered job, so the change is registered.
        item = dict(id="orders", path=str(path.resolve()), version=path.read_text())
        applied = jobs.applied(jobs.lookup(tmp_path, "orders"))
        jobs.register(
            tmp_path, "orders", candidate=item, expected=applied, source="app"
        )
        page.reload()
        start.click()
        page.locator("#saveRun[open]").wait_for()
        assert "ask=" not in page.url and rows() == 2
        page.click("#cancelSaveRun")
        assert rows() == 2
        page.click("#go")
        page.locator("#saveRun[open]").wait_for()
        page.click("#saveAndRun")
        page.locator("#st", has_text="Succeeded").wait_for()
        assert rows() == 1
