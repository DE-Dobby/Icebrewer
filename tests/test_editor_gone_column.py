"""A column picked from the lists which the input lost is said to be missing."""

import pytest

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


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_lost_column_is_said_with_the_number_of_its_line(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    (tmp_path / "orders.csv").write_text("region,paid\na,1\n")
    metrics = "{rows: count(*), total: sum(amt)}"
    (tmp_path / "orders.yaml").write_text(JOB.replace("{total: sum(amt)}", metrics))
    with editor(tmp_path, browser, lang) as page:
        page.locator('.n[data-k="total"]').click()
        missing = t["summaryMissing"].format(column="amt")
        said = page.locator("#summaryStep").get_by_text(missing)
        said.wait_for()
        assert said.inner_text() == t["summaryCalcProblem"].format(n=2, problem=missing)
