"""The Split step's switch shows what the job says."""
# ruff: noqa: F811

from editor_core import browser, editor  # noqa: F401  (browser is a fixture)

JOB = """collect:
  docs: docs.csv
transform:
  pieces: {from: docs, split: 500, cite: true}
serve:
  help.pieces:
    from: pieces
    mode: overwrite
"""


def test_a_saved_cite_is_shown_on(tmp_path, browser):
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    (tmp_path / "docs.csv").write_text("text\nOne.\n", encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        page.locator('.n[data-k="pieces"]').click()
        tab = page.locator('[data-b="cfg"]')
        tab.click()
        switch = page.locator("#ins .citeBox input")
        assert switch.is_checked()
        switch.click()
        assert not switch.is_checked()
        switch.click()
        assert switch.is_checked()
