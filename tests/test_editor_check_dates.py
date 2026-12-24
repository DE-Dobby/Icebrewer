"""The fields of the Checks panel for allowed values and ranges."""

import pytest

from icebrewer import i18n
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

JOB = """collect: {orders: orders.csv}
serve:
  qa.out: {from: orders, mode: overwrite, check: {min_rows: 1}}
run_date: {days_ago: 0, timezone: UTC}
"""


def test_run_date_bounds_are_shown_without_quotes(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.csv").write_text("d,code\n2026-01-01,1\n")
    text = JOB.replace(
        "min_rows: 1",
        'range: {d: [$run_date, $run_date]}, values: {code: ["1", "a, b", paid]}',
    )
    (tmp_path / "orders.yaml").write_text(text)
    with editor(tmp_path, browser, "en") as page:
        rules = page.evaluate("Object.values(N).find(n => n.t === 'chk').rules")
        args = {r["kind"]: r["arg"] for r in rules}
        assert args["range"] == "$run_date, $run_date"
        # Text which would read as a number or as two values keeps its quotes.
        assert args["values"] == '"1", "a, b", paid'
        key = page.evaluate("Object.keys(N).find(k => N[k].t === 'chk')")
        step = page.evaluate(f"serialize()['{key}']")
        assert step["range"] == {"d": ["$run_date", "$run_date"]}
        assert step["values"] == {"code": ["1", "a, b", "paid"]}


@pytest.mark.parametrize("column,value", [("s", "paid"), ("n", "1")])
def test_one_of_card_has_one_place_for_values(tmp_path, browser, column, value):  # noqa: F811
    t = i18n.strings("en")
    (tmp_path / "orders.csv").write_text("s,n,d\npaid,1,2026-01-01\nopen,2,2026-01-02\n")
    text = JOB.replace("min_rows: 1", f'values: {{{column}: ["{value}"]}}')
    (tmp_path / "orders.yaml").write_text(text)
    with editor(tmp_path, browser, "en") as page:
        key = page.evaluate("Object.keys(N).find(k => N[k].t === 'chk')")
        page.locator(f'.n[data-k="{key}"]').click()
        page.click('#ins [data-b="cfg"]')
        page.locator('#ins [data-f^="checks:line:values"]').click()
        page.locator("#ins .checksValues input").nth(1).wait_for()
        card = page.locator("#ins .checksEdit")
        # Search, a box for each of the two values, and another value.
        assert card.locator("input").count() == 4
        assert card.get_by_label(t["listHint"]).count() == 0
