"""The Checks panel offers date columns for a range and for allowed values."""

import pytest

from icebrewer import i18n
from icebrewer.pipeline import compile_graph, parse
from editor_core import steps, take_option
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

JOB = """collect: {orders: orders.csv}
serve:
  qa.out: {from: orders, mode: overwrite, check: {min_rows: 1}}
run_date: {days_ago: 0, timezone: UTC}
"""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_range_and_values_of_a_date_column(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "orders.csv").write_text(
        "n,d,at\n1,2026-01-01,2026-01-01 10:00:00\n2,2026-01-02,2026-01-02 11:00:00\n"
    )
    (tmp_path / "orders.yaml").write_text(JOB)
    note = i18n.strings(lang)["checksDateNote"]
    with editor(tmp_path, browser, lang) as page:
        page.locator("#cv .n[data-k^=verify]").click()
        page.click('#ins [data-b="cfg"]')

        def add(kind, column):
            page.locator('#ins [data-f="checks:add"]').click()
            page.locator("#ins button, .mn button").filter(
                has_text=i18n.strings(lang)[kind]
            ).first.click()
            search = page.locator('#ins [data-f$=":search"][data-f^="checks:col"]')
            take_option(search, column)

        add("checksKindRange", "d")
        page.locator("#ins", has_text=note).wait_for()
        page.locator('#ins [data-f^="checks:arg"]').fill("2026-01-01")
        page.locator('#ins [data-f="checks:high"]').fill("$run_date")
        add("checksKindValues", "d")
        page.locator('#ins [data-f="checks:value:2026-01-01"]').check()
        page.locator('#ins [data-f="checks:value:2026-01-02"]').check()
        with page.expect_response("**/save") as written:
            page.click("#save")
        assert written.value.ok
    compiled = compile_graph(parse((tmp_path / "orders.yaml").read_text()))["steps"]
    check = next(s for s in compiled.values() if s["type"] == "check")
    assert check["range"] == {"d": ["2026-01-01", "$run_date"]}
    assert check["values"] == {"d": ["2026-01-01", "2026-01-02"]}


def test_run_date_bounds_are_shown_without_quotes(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.csv").write_text("d,code\n2026-01-01,1\n")
    text = JOB.replace(
        "min_rows: 1",
        'range: {d: [$run_date, $run_date]}, values: {code: ["1", "a, b", paid]}',
    )
    (tmp_path / "orders.yaml").write_text(text)
    with editor(tmp_path, browser, "en") as page:
        (step,) = [s for s in steps(page).values() if s["type"] == "check"]
        assert step["range"] == {"d": ["$run_date", "$run_date"]}
        assert step["values"] == {"code": ["1", "a, b", "paid"]}
        page.locator("#cv .n[data-k^=verify]").click()
        page.click('#ins [data-b="cfg"]')
        page.locator('#ins [data-f^="checks:line:range"]').click()
        low = page.locator('#ins [data-f^="checks:arg"]')
        assert low.input_value() == "$run_date"
        assert page.input_value('#ins [data-f="checks:high"]') == "$run_date"
    # Where the columns cannot be read, a rule is one box with its whole text.
    with editor(tmp_path, browser, "en") as page:
        for action in ("step_input", "schema"):
            page.route(f"**/{action}", lambda route: route.fulfill(json={"error": "no"}))
        page.locator("#cv .n[data-k^=verify]").click()
        page.click('#ins [data-b="cfg"]')
        page.locator('#ins [data-f^="checks:line:values"]').click()
        # Text which would read as a number or as two values keeps its quotes.
        box = page.locator('#ins [data-f^="checks:arg"]')
        assert box.input_value() == '"1", "a, b", paid'


@pytest.mark.parametrize("column,value", [("s", "paid"), ("n", "1"), ("d", "2026-01-01")])
def test_one_of_card_has_one_place_for_values(tmp_path, browser, column, value):  # noqa: F811
    t = i18n.strings("en")
    (tmp_path / "orders.csv").write_text("s,n,d\npaid,1,2026-01-01\nopen,2,2026-01-02\n")
    text = JOB.replace("min_rows: 1", f'values: {{{column}: ["{value}"]}}')
    (tmp_path / "orders.yaml").write_text(text)
    with editor(tmp_path, browser, "en") as page:
        page.locator("#cv .n[data-k^=verify]").click()
        page.click('#ins [data-b="cfg"]')
        page.locator('#ins [data-f^="checks:line:values"]').click()
        page.locator("#ins .checksValues input").nth(1).wait_for()
        card = page.locator("#ins .checksEdit")
        # Search, a box for each of the two values, and another value.
        assert card.locator("input").count() == 4
        assert card.get_by_label(t["listHint"]).count() == 0
