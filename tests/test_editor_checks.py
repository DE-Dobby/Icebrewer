"""The Check step's rule lines in the real editor."""

import os
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import i18n
from icebrewer.pipeline import parse
from editor_core import chosen, frames, late_columns, run_says, steps, take_option, to_finish, until
from editor_panels import Drafts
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
    page.locator(".checks").wait_for()


def rule(page, kind):
    return page.locator(f'.checksRule[data-kind="{kind}"]')


def sent(page):
    """The check as it would be saved now, also where nothing is edited."""
    (check,) = [s for s in steps(page).values() if s["type"] == "check"]
    return check


def add(page, kind):
    page.click('[data-f="checks:add"]')
    page.click(f'[data-f="checks:kind:{kind}"]')


def pick(page, name):
    search = page.locator(".checksEdit .sfPop input")
    take_option(search, name)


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
        before = sent(page)
        rule(page, "not_null").first.locator(".checksTitle").click()
        assert sent(page) == before
        assert page.locator("#save").is_disabled()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_add_every_kind_undo_and_save(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        add(page, "unique")
        pick(page, "id")
        pick_more = page.locator('[data-f="checks:col:unique"]')
        pick_more.click()
        pick(page, "line")
        assert drafts.of("check")["unique"] == ["id", "line"]
        rule(page, "unique").locator(".checksResult.pass").wait_for()
        assert t["checksUniqueTogether"] in page.inner_text(".checks")

        add(page, "not_null")
        to_finish(page)
        assert t["checksNeedColumn"] in page.inner_text("#alert")
        page.locator('[data-f="checks:col:0"]').click()
        pick(page, "amount")

        add(page, "range")
        pick(page, "amount")
        to_finish(page)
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
        assert drafts.of("check")["values"] == {"region": ["north", "south", "east"]}
        rule(page, "values").locator(".checksResult.pass").wait_for()
        shot(page, f"check-values-{lang}")

        whole = drafts.of("check")
        rule(page, "range").locator(".checksDel").click()
        assert "range" not in drafts.of("check")
        page.locator(".wf").click()
        page.keyboard.press("ControlOrMeta+z")
        settings(page)
        assert drafts.of("check") == whole
        page.locator(".wf").click()
        page.keyboard.press("ControlOrMeta+Shift+z")
        settings(page)
        assert "range" not in drafts.of("check")

        with page.expect_response("**/save"):
            page.keyboard.press("ControlOrMeta+s")
        page.locator("#save:disabled").wait_for()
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
        drafts = Drafts(page)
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
        assert drafts.of("check")["values"] == {"region": ["gold", "silver", "tin"]}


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
        # The closed list, not the box that stands there until the columns are here.
        page.click('button[data-f="checks:col:0"]')
        pick(page, "amount")
        assert sent(page)["not_null"] == ["region", "amount"]


def test_a_kind_held_once_opens_the_rule_there(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    project(
        tmp_path,
        "{unique: id, min_rows: 2, values: {region: [north, south]}}",
    )
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        before = sent(page)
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
        assert sent(page) == before


def test_suggestions_are_added_only_by_a_click(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        offers = page.locator(".checksSuggest button")
        offers.first.wait_for()
        assert t["checksSoFar"] in page.inner_text(".checks")
        assert offers.first.locator("small").inner_text().strip()
        assert set(sent(page)) & {"unique", "not_null", "values", "range"} == set()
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
        drafts = Drafts(page)
        settings(page)
        add(page, "exists_in")
        pick(page, "customer")
        page.select_option('[data-f="checks:table"]', "ref.customers")
        page.select_option('[data-f="checks:arg:0"]', "customer")
        assert drafts.of("check")["exists_in"] == {"customer": "ref.customers.customer"}
        # 9 is not a known customer.
        rule(page, "exists_in").locator(".checksResult.fail").wait_for()
        assert "9" in rule(page, "exists_in").inner_text()
        shot(page, "check-reference-en")
        page.click('[data-f="checks:type"]')
        page.fill('[data-f="checks:arg:0"]', "other.place.id")
        assert drafts.of("check")["exists_in"] == {"customer": "other.place.id"}


def test_reference_falls_back_to_typing(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, "en") as page:
        page.route(
            "**/tables",
            lambda route: route.fulfill(json={"error": "Unknown action"}),
        )
        drafts = Drafts(page)
        settings(page)
        add(page, "exists_in")
        pick(page, "customer")
        page.locator(".checksEdit", has_text=t["checksNoTables"]).wait_for()
        page.locator('[data-f="checks:arg:0"]').press_sequentially("sales.c.id")
        assert drafts.of("check")["exists_in"] == {"customer": "sales.c.id"}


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
        drafts = Drafts(page)
        settings(page)
        add(page, "not_null")
        page.locator(".checksEdit .sfPop [role=option]").nth(199).wait_for()
        pick(page, names[199])
        line = rule(page, "not_null")
        line.locator(".checksResult").filter(has_text=t["checksPassed"]).wait_for()
        height = line.locator(".checksHead").bounding_box()["height"]
        # A new run of the rules keeps every line where it is.
        # A return to the window reads everything again.
        with page.expect_response("**/step_input"):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        line.locator(".checksResult").filter(has_text=t["checksPassed"]).wait_for()
        assert line.locator(".checksHead").bounding_box()["height"] == height
        assert page.locator("#ins").evaluate("e=>e.scrollWidth<=e.clientWidth")
        shot(page, f"check-wide-{lang}")

        add(page, "range")
        drafts.state()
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
        drafts = Drafts(page)
        page.locator(".n[data-k]").first.click()
        page.locator(".lb").nth(1).click()
        page.click("[data-t=chk]")
        page.locator(".checks").wait_for()
        assert page.locator(".checksRule").count() == 0
        new = chosen(page)
        rules = {"unique", "not_null", "values", "range", "min_rows", "exists_in"}
        step = drafts.step(new)
        assert step["type"] == "check" and not rules & set(step), step
        # Suggestions come from the data and wait for a click.
        page.locator(".checksSuggest button").first.wait_for()
        assert page.locator(".checksRule").count() == 0
        assert not rules & set(drafts.step(new))
        to_finish(page)
        page.locator("#alert").filter(has_text=t["checksNone"]).wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_numbers_read_with_separators_and_may_be_typed_so(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "{min_rows: 30, range: {amount: [0, 1000000]}}")
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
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
        assert drafts.of("check")["range"]["amount"] == [0, 2000000]
        rule(page, "min_rows").locator(".checksHead button").first.click()
        page.locator('[data-f="checks:min"]').press_sequentially("00")
        page.locator('[data-f="checks:min"]').fill("3,000")
        assert drafts.of("check")["min_rows"] == 3000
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


def test_late_columns_open_the_list_of_a_box_nobody_typed_in(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, "en") as page:
        with late_columns(page) as arrive:
            settings(page)
            add(page, "not_null")
            # The page put the focus into the box: there is no list to show yet.
            expect(page.locator(".checksEdit input")).to_be_focused()
            arrive()
            expect(page.locator(".checksEdit .sfPop input")).to_be_focused()
        pick(page, "amount")


def test_late_columns_keep_the_focus_on_a_rule_to_repair(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{min_rows: 30}")
    with editor(tmp_path, browser, "en") as page:
        with late_columns(page) as arrive:
            check = dict(ok=False, rule="unique", columns=["id"])
            run_says(page, {"verify": dict(status="failed", checks=[check])})
            page.press("#repair", "Enter")
            expect(page.locator('#ins input[data-c="0"]')).to_be_focused()
            arrive()
            # The box gave way to the list's button, which holds the focus now.
            expect(page.locator('#ins button[data-c="0"]')).to_be_focused()


def test_late_columns_leave_a_box_somebody_clicked(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{not_null: [region]}")
    with editor(tmp_path, browser, "en") as page:
        with late_columns(page) as arrive:
            settings(page)
            rule(page, "not_null").locator(".checksTitle").click()
            box = page.locator('.checksEdit input[data-f="checks:col:0"]')
            box.click()
            arrive()
            # The chips of the other columns show that the names are here.
            page.wait_for_load_state("networkidle")
            frames(page)
            expect(box).to_be_focused()
            page.keyboard.press("End")
            page.keyboard.type("_id")
            expect(box).to_have_value("region_id")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_value_search_does_not_follow_to_the_next_rule(tmp_path, browser, lang):  # noqa: F811
    rows = ["region,city", "north,seoul", "south,busan"]
    project(tmp_path, "{values: {region: [north], city: [seoul]}}", rows)
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        titles = rule(page, "values").locator(".checksTitle")
        titles.first.click()
        page.locator('[data-f="checks:value:south"]').wait_for()
        # The other rule is chosen before the pause after the typing has passed,
        # as happens on a slow page. In one task it always is.
        page.evaluate(
            """() => {
              const box = document.querySelector('[data-f="checks:values"]');
              const value = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");
              value.set.call(box, "sou");
              box.dispatchEvent(new Event("input", { bubbles: true }));
              document.querySelectorAll('.checksRule[data-kind="values"] .checksTitle')[1].click();
            }"""
        )
        page.locator('[data-f="checks:value:busan"]').wait_for()
        page.wait_for_timeout(600)  # longer than the pause
        assert page.input_value('[data-f="checks:values"]') == ""
        assert page.locator('[data-f="checks:value:busan"]').count() == 1


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_rule_which_can_hold_nothing_is_not_finished(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "{range: {amount: [0, 100]}}")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        rule(page, "range").locator(".checksHead button").first.click()
        page.fill('[data-f="checks:high"]', "-5")
        page.click("#stepFinish")
        page.get_by_text(t["checksReversed"]).first.wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_blank_is_no_allowed_value(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{values: {region: [Seoul]}}")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        rule(page, "values").locator(".checksHead button").first.click()
        page.fill('[data-f="checks:typed"]', "  ")
        page.click('[data-f="checks:typedAdd"]')
        page.fill('[data-f="checks:typed"]', "Busan")
        page.click('[data-f="checks:typedAdd"]')
        until(page, lambda: "Busan" in str(sent(page)["values"]))
        assert sent(page)["values"] == {"region": ["Seoul", "Busan"]}
