"""The Check step's rule lines in the real editor."""

import os
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import i18n
from icebrewer.pipeline import parse
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

WIDE = "아주 긴 이름을 가진 고객 구분 열 " * 4
ROWS = [
    "id,line,amount,region,customer",
    "1,1,10,north,7",
    "1,2,20,south,8",
    "2,1,30,north,9",
    "3,1,40,,7",
]


def project(tmp_path, check, rows=ROWS):
    (tmp_path / "orders.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "serve:\n  qa.out:\n    from: orders\n    mode: overwrite\n"
        f"    check: {check}\n",
        encoding="utf-8",
    )


def settings(page):
    page.locator(".n[data-k^=verify]").click()
    page.click('[data-b="cfg"]')
    page.locator(".checks").wait_for()


def rule(page, kind):
    return page.locator(f'.checksRule[data-kind="{kind}"]')


def saved(page):
    return page.evaluate("()=>Object.values(serialize()).find(s=>s.type==='check')")


def add(page, kind):
    page.click('[data-f="checks:add"]')
    page.click(f'[data-f="checks:kind:{kind}"]')


def pick(page, name):
    search = page.locator(".checksEdit .sfPop input")
    search.fill(name)
    search.press("Enter")


def shot(page, name):
    if folder := os.environ.get("ICEBREWER_SHOTS"):
        page.screenshot(path=Path(folder) / f"{name}.png")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_each_rule_has_its_own_result(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "{unique: id, not_null: [region, amount], min_rows: 30}")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        assert t["checksStops"] in page.inner_text(".checks")
        # One line per rule, also for two columns held by one YAML list.
        assert page.locator(".checksRule").count() == 4
        rule(page, "unique").locator(".checksResult.fail").wait_for()
        assert "1" in rule(page, "unique").inner_text()
        assert (
            rule(page, "not_null").nth(1).locator(".checksResult.pass").inner_text()
            == "✓ " + t["checksPassed"]
        )
        assert rule(page, "not_null").first.locator(".checksResult.fail").count()
        assert (
            t["checksRowsOnly"].format(n=4)
            in rule(page, "min_rows").locator(".checksResult").inner_text()
        )
        shot(page, f"check-results-{lang}")
        # Opening a saved job rewrites nothing.
        before = saved(page)
        rule(page, "not_null").first.locator(".checksTitle").click()
        assert saved(page) == before
        assert page.locator("#save").is_disabled()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_add_every_kind_undo_and_save(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        add(page, "unique")
        pick(page, "id")
        pick_more = page.locator('[data-f="checks:col:unique"]')
        pick_more.click()
        pick(page, "line")
        assert saved(page)["unique"] == ["id", "line"]
        rule(page, "unique").locator(".checksResult.pass").wait_for()
        assert t["checksUniqueTogether"] in page.inner_text(".checks")

        add(page, "not_null")
        page.click("#verify")
        assert t["checksNeedColumn"] in page.inner_text("#alert")
        page.locator('[data-f="checks:col:0"]').click()
        pick(page, "amount")

        add(page, "range")
        pick(page, "amount")
        page.click("#verify")
        assert t["checksNeedValue"].format(
            rule=t["checksKindRange"]
        ) in page.inner_text("#alert")
        page.locator('[data-f="checks:arg:1"]').press_sequentially("0")
        page.locator('[data-f="checks:high"]').press_sequentially("35")
        rule(page, "range").locator(".checksResult.fail").wait_for()

        add(page, "values")
        pick(page, "region")
        # Values come from the data, with their counts.
        option = page.locator(".checksValues label", has_text="north")
        assert t["checksTimes"].format(n=2) in option.inner_text()
        option.locator("input").check()
        page.locator(".checksValues label", has_text="south").locator("input").check()
        page.fill('[data-f="checks:typed"]', "east")
        page.press('[data-f="checks:typed"]', "Enter")
        assert saved(page)["values"] == {"region": ["north", "south", "east"]}
        rule(page, "values").locator(".checksResult.pass").wait_for()
        shot(page, f"check-values-{lang}")

        whole = saved(page)
        rule(page, "range").locator(".checksDel").click()
        assert "range" not in saved(page)
        page.locator(".wf").click()
        page.keyboard.press("ControlOrMeta+z")
        settings(page)
        assert saved(page) == whole
        page.locator(".wf").click()
        page.keyboard.press("ControlOrMeta+Shift+z")
        settings(page)
        assert "range" not in saved(page)

        page.keyboard.press("ControlOrMeta+s")
        page.wait_for_function("()=>!busy && $('save').disabled")
        check = parse((tmp_path / "orders.yaml").read_text())["serve"]["qa.out"][
            "check"
        ]
        assert check["unique"] == ["id", "line"]
        assert check["not_null"] == ["amount"]
        assert check["values"] == {"region": ["north", "south", "east"]}
        assert check["min_rows"] == 1


def test_values_typed_one_after_another_are_all_kept(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        add(page, "values")
        pick(page, "region")
        typed = '[data-f="checks:typed"]'
        for count, value in enumerate(("gold", "silver"), 1):
            page.click(typed)
            page.keyboard.type(value)
            page.keyboard.press("Enter")
            page.locator(".checksChips button").nth(count - 1).wait_for()
        page.click(typed)
        page.keyboard.type("tin")
        page.click('[data-f="checks:typedAdd"]')
        page.locator(".checksChips button").nth(2).wait_for()
        assert saved(page)["values"] == {"region": ["gold", "silver", "tin"]}


def test_a_column_type_is_shown_as_text(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{not_null: tags}")
    pq.write_table(pa.table({"tags": pa.array([[1]])}), tmp_path / "orders.parquet")
    job = tmp_path / "orders.yaml"
    job.write_text(job.read_text().replace("orders.csv", "orders.parquet"))
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        page.locator(".checksTitle").click()
        chosen = page.locator(".checksEdit .sfCombo small")
        chosen.wait_for()
        assert chosen.inner_text() == "list<element: int64>"


def test_a_column_of_the_same_list_is_not_taken_twice(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{not_null: [region, amount]}")
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        rule(page, "not_null").first.locator(".checksTitle").click()
        page.click('[data-f="checks:col:0"]')
        pick(page, "amount")
        assert saved(page)["not_null"] == ["region", "amount"]


def test_a_kind_held_once_opens_the_rule_there(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    project(
        tmp_path,
        "{unique: id, min_rows: 2, values: {region: [north, south]}}",
    )
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        before = saved(page)
        add(page, "unique")
        assert t["checksOneOnly"] in page.inner_text(".checksEdit")
        add(page, "min_rows")
        assert t["checksOneMin"] in page.inner_text(".checksEdit")
        assert page.input_value('[data-f="checks:min"]') == "2"
        add(page, "values")
        pick(page, "region")
        assert t["checksTaken"].format(column="region") in page.inner_text(
            ".checksEdit"
        )
        assert rule(page, "values").count() == 1
        assert saved(page) == before


def test_suggestions_are_added_only_by_a_click(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        offers = page.locator(".checksSuggest button")
        offers.first.wait_for()
        assert t["checksSoFar"] in page.inner_text(".checks")
        assert offers.first.locator("small").inner_text().strip()
        assert set(saved(page)) & {"unique", "not_null", "values", "range"} == set()
        # Three first. The rest are one click away.
        assert offers.count() == 4
        page.click('[data-f="checks:allSuggestions"]')
        assert offers.count() > 3
        words = offers.first.inner_text()
        offers.first.click()
        assert page.locator(".checksRule").count() == 2
        page.locator(".checksSuggest button", has_text=words).wait_for(state="detached")
        assert "2" in page.locator(".n[data-k^=verify]").inner_text()
        shot(page, "check-suggest-en")


def test_reference_from_the_list_or_typed(tmp_path, browser):  # noqa: F811
    (tmp_path / "customers.csv").write_text("customer\n7\n8\n")
    project(tmp_path, "{min_rows: 1}")
    (tmp_path / "seed.yaml").write_text(
        "collect: {customers: customers.csv}\n"
        "serve:\n  ref.customers: {from: customers, mode: overwrite}\n"
    )
    setup = (
        "from pathlib import Path\n"
        "from icebrewer.cli import main as seed\n"
        "import sys, contextlib, io\n"
        "args, sys.argv = sys.argv, ['icebrewer', 'run', 'seed.yaml']\n"
        "with contextlib.redirect_stdout(io.StringIO()), "
        "contextlib.suppress(SystemExit): seed()\n"
        "sys.argv = args\n"
    )
    with editor(tmp_path, browser, "en", setup) as page:
        settings(page)
        add(page, "exists_in")
        pick(page, "customer")
        page.select_option('[data-f="checks:table"]', "ref.customers")
        page.select_option('[data-f="checks:arg:0"]', "customer")
        assert saved(page)["exists_in"] == {"customer": "ref.customers.customer"}
        # 9 is not a known customer.
        rule(page, "exists_in").locator(".checksResult.fail").wait_for()
        assert "9" in rule(page, "exists_in").inner_text()
        shot(page, "check-reference-en")
        page.click('[data-f="checks:type"]')
        page.fill('[data-f="checks:arg:0"]', "other.place.id")
        assert saved(page)["exists_in"] == {"customer": "other.place.id"}


def test_reference_falls_back_to_typing(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, "en") as page:
        page.route(
            "**/tables",
            lambda route: route.fulfill(json={"error": "Unknown action"}),
        )
        settings(page)
        add(page, "exists_in")
        pick(page, "customer")
        page.locator(".checksEdit", has_text=t["checksNoTables"]).wait_for()
        page.locator('[data-f="checks:arg:0"]').press_sequentially("sales.c.id")
        assert saved(page)["exists_in"] == {"customer": "sales.c.id"}


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_wide_input_draft_and_steady_layout(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    names = [WIDE + str(i) for i in range(200)]
    project(
        tmp_path,
        "{min_rows: 1}",
        [",".join(names), ",".join(["1"] * 200)],
    )
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1280, "height": 720})
        settings(page)
        add(page, "not_null")
        page.locator(".checksEdit .sfPop [role=option]").nth(199).wait_for()
        pick(page, names[199])
        line = rule(page, "not_null")
        line.locator(".checksResult").filter(has_text=t["checksPassed"]).wait_for()
        height = line.locator(".checksHead").bounding_box()["height"]
        # A new run of the rules keeps every line where it is.
        page.evaluate("stepStale()")
        line.locator(".checksResult").filter(has_text=t["checksPassed"]).wait_for()
        assert line.locator(".checksHead").bounding_box()["height"] == height
        assert page.locator("#ins").evaluate("e=>e.scrollWidth<=e.clientWidth")
        shot(page, f"check-wide-{lang}")

        add(page, "range")
        page.wait_for_function("() => !!draftRef && !writing && !unconfirmed()")
        page.reload()
        page.locator(".n:visible").first.wait_for()
        settings(page)
        assert page.locator(".checksRule").count() == 3
        assert rule(page, "range").count() == 1
        assert rule(page, "not_null").count() == 1


def test_answers_never_replace_the_field_being_typed_in(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, "ko") as page:
        settings(page)
        add(page, "range")
        pick(page, "amount")
        low = page.locator('[data-f="checks:arg:0"]')
        low.click()
        handle = low.element_handle()
        low.press_sequentially("15")
        rule(page, "range").locator(".checksResult.fail").wait_for()
        assert handle.evaluate("e=>e.isConnected && e===document.activeElement")
        low.press("ControlOrMeta+z")
        assert low.input_value() != "15"
        add(page, "values")
        pick(page, "region")
        page.locator(".checksValues label").first.wait_for()
        search = page.locator('[data-f="checks:values"]')
        search.click()
        handle = search.element_handle()
        cdp = page.context.new_cdp_session(page)
        for text in ("ㄴ", "노"):
            cdp.send(
                "Input.imeSetComposition",
                {"text": text, "selectionStart": 1, "selectionEnd": 1},
            )
            page.wait_for_timeout(400)
        cdp.send("Input.insertText", {"text": "nor"})
        page.wait_for_function(
            "()=>document.querySelectorAll('.checksValues label').length===1"
        )
        assert handle.evaluate("e=>e.isConnected && e===document.activeElement")
        assert search.input_value() == "nor"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_new_check_step_guesses_no_column(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "{unique: id}")
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k]").first.click()
        page.locator(".lb").nth(1).click()
        page.click("[data-t=chk]")
        page.locator(".checks").wait_for()
        assert page.locator(".checksRule").count() == 0
        new = "()=>Object.values(N).filter(n=>n.t==='chk').at(-1)"
        assert page.evaluate(f"({new})().c.map(c=>c[1])") == ["", ""]
        # Suggestions come from the data and wait for a click.
        page.locator(".checksSuggest button").first.wait_for()
        assert page.locator(".checksRule").count() == 0
        assert page.evaluate(f"invalidDraft(({new})())[1]") == t["checksNone"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_numbers_read_with_separators_and_may_be_typed_so(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "{min_rows: 30, range: {amount: [0, 1000000]}}")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        low, high = "0", "1000000"
        words = t["checksLineRange"].format(column="amount", low=low, high=high)
        assert words in rule(page, "range").inner_text()
        rule(page, "min_rows").locator(".checksResult.fail").wait_for()
        assert t["checksRowsOnly"].format(n=4) in rule(page, "min_rows").inner_text()

        rule(page, "range").locator(".checksHead button").first.click()
        top = page.locator('[data-f="checks:high"]')
        assert top.input_value() == "1000000"
        top.fill("2,000,000")
        assert saved(page)["range"]["amount"] == [0, 2000000]
        rule(page, "min_rows").locator(".checksHead button").first.click()
        page.locator('[data-f="checks:min"]').press_sequentially("00")
        page.locator('[data-f="checks:min"]').fill("3,000")
        assert saved(page)["min_rows"] == 3000
        # The fields keep the typed text after the editor is opened again.
        assert page.locator('[data-f="checks:min"]').input_value() == "3,000"
        least = t["checksLineMinRows"].format(n="3,000")
        rule(page, "min_rows").get_by_text(least).wait_for()
        rule(page, "range").locator(".checksHead button").first.click()
        assert top.input_value() == "2,000,000"


@pytest.mark.parametrize("lang", ["en"])
def test_saving_keeps_numbers_which_are_not_finite(tmp_path, browser, lang):  # noqa: F811
    project(
        tmp_path,
        "{values: {amount: [1.5, .nan, .inf]}, range: {line: [-.inf, .inf]}}",
        ["id,line,amount", "1,1.5,1.5", "2,2.5,nan"],
    )
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        assert ".nan" in page.inner_text(".checks")
        rule(page, "values").locator(".checksResult.pass").wait_for()
        add(page, "unique")
        pick(page, "id")
        page.click("#save")
        page.locator("#save:disabled").wait_for()
    check = parse((tmp_path / "orders.yaml").read_text())["serve"]["qa.out"]["check"]
    values, bounds = check["values"]["amount"], check["range"]["line"]
    assert [repr(float(v)) for v in values] == ["1.5", "nan", "inf"]
    assert [repr(float(v)) for v in bounds] == ["-inf", "inf"]
    assert [type(v) is str for v in (*values, *bounds)] == [False] * 5


@pytest.mark.parametrize("lang", ["en"])
def test_a_long_decimal_ticked_and_saved_stays_as_written(tmp_path, browser, lang):  # noqa: F811
    long = "1234567890123.4567"
    values = pa.array([Decimal(long), Decimal("1.0000")], pa.decimal128(18, 4))
    pq.write_table(pa.table({"v": values}), tmp_path / "a.parquet")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: a.parquet}\n"
        "serve:\n  qa.out:\n    from: a\n    mode: overwrite\n"
        "    check: {values: {v: [1.0000]}, range: {v: [1.0000, 1234567890123.4568]}}\n",
        encoding="utf-8",
    )
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        rule(page, "range").locator(".checksResult.pass").wait_for()
        rule(page, "values").locator(".checksHead button").first.click()
        page.locator(f'[data-f="checks:value:{long}"]').check()
        rule(page, "values").locator(".checksResult.pass").wait_for()
        page.click("#save")
        # The button is off while the save runs, too: wait for the file itself.
        for _ in range(100):
            if f"{long}]" in (tmp_path / "orders.yaml").read_text():
                break
            page.wait_for_timeout(100)
    text = (tmp_path / "orders.yaml").read_text()
    assert f"[1.0000, {long}]" in text
    assert "range: {v: [1.0000, 1234567890123.4568]}" in text
