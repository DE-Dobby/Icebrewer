"""A column picked from the lists which the input lost is said to be missing."""

from icebrewer import i18n
from editor_core import steps
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

JOB = """collect: {orders: orders.csv}
transform:
  total: {from: orders, group_by: region, metrics: {total: sum(amt)}}
serve: {s.t: {from: total, mode: overwrite}}
"""


def test_renamed_columns_are_not_shown_as_formulas(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    (tmp_path / "orders.csv").write_text("area,paid\na,1\n")
    (tmp_path / "orders.yaml").write_text(JOB)
    with editor(tmp_path, browser, "en") as page:
        page.locator('.n[data-k="total"]').click()
        page.click('#ins [data-b="cfg"]')
        chip = page.locator('#summaryStep [data-f="g0"]')
        chip.wait_for()
        assert chip.inner_text() == f"region · {t['summaryNotInInput']}"
        panel = page.inner_text("#summaryStep")
        assert t["summaryGroupText"] not in panel
        assert t["summaryMissing"].format(column="amt") in panel
        # Nothing was changed, so the text stays as it was written.
        total = steps(page)["total"]
        assert total["group_by"] == "region"
        assert total["metrics"] == "total: sum(amt)"
