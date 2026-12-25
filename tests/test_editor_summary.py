"""The Aggregate and Remove duplicates editors in the real editor."""

import os
from pathlib import Path

import pytest

from icebrewer import i18n
from icebrewer.pipeline import parse
from editor_core import add_step, saved as core_saved, step, take_option
from editor_panels import Drafts, switch_language
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

LONG = "아주 긴 이름을 가진 매출 지역 구분 열 " * 3 + '"quoted"'
LANGS = ["en", "ko"]


def project(tmp_path, transform, csv=None):
    csv = csv or [
        "order_id,amount,order_date,region",
        "1,10,2026-01-05,Seoul",
        "1,20,2026-02-05,Seoul",
        "2,30,2026-02-06,Busan",
        "3,,2026-03-07,Busan",
    ]
    (tmp_path / "orders.csv").write_text("\n".join(csv) + "\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        f"transform:\n  step:\n{transform}"
        "serve:\n  qa.out: {from: step, mode: overwrite}\n"
    )


AGG = (
    "    from: orders\n"
    "    group_by: region\n"
    "    metrics: {total: sum(amount), orders: count(*)}\n"
)
DEDUPE = "    from: orders\n    dedupe: order_id\n"


def settings(page, key="step"):
    page.locator(f".n[data-k={key}]").click()
    page.click('[data-b="cfg"]')
    page.locator("#summaryStep .sfHead").first.wait_for()


def field(page, name):
    return page.locator(f'#summaryStep [data-f="{name}"]')


def pick(page, opener, column):
    """Keyboard only: open a column list, search and take the first match."""
    field(page, opener).press("Enter")
    search = page.locator(f'[data-f="{opener}:search"]:focus')
    take_option(search, column)


def saved(page, tmp_path, key="step"):
    with page.expect_response("**/save") as response:
        page.click("#save")
    assert response.value.ok
    # The panel takes no key until the page has taken in the answer.
    core_saved(page)
    return parse((tmp_path / "orders.yaml").read_text())["transform"][key]


def effect(page, text):
    page.locator("#stepEffect.done b").filter(has_text=text).wait_for()


def shot(page, name):
    if folder := os.environ.get("ICEBREWER_SHOTS"):
        page.screenshot(path=Path(folder) / f"{name}.png")


def fits(page):
    return page.evaluate(
        "document.body.scrollWidth<=innerWidth && "
        "document.querySelector('#ins').scrollWidth<="
        "document.querySelector('#ins').clientWidth"
    )


@pytest.mark.parametrize("lang", LANGS)
def test_text_job_opens_as_rows_and_is_not_rewritten(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, AGG)
    before = (tmp_path / "orders.yaml").read_text()
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        assert field(page, "g0").inner_text() == "region"
        assert field(page, "c0:fn").input_value() == "sum"
        assert field(page, "c0:name").input_value() == "total"
        assert field(page, "c1:fn").input_value() == "count"
        assert page.locator("#ins .fs label:visible").count() == 0
        effect(page, t["summaryGives"].format(rows=2))
        assert page.locator("#save").is_disabled()
        # A change and its return keep the text as it was written.
        field(page, "c0:fn").select_option("avg")
        assert drafts.step("step")["metrics"].startswith("total: avg(amount)")
        assert page.locator("#save").is_enabled()
        field(page, "c0:fn").select_option("sum")
        assert page.locator("#save").is_disabled()
        assert (tmp_path / "orders.yaml").read_text() == before


@pytest.mark.parametrize("lang", LANGS)
def test_aggregate_from_keyboard(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, AGG)
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        field(page, "g0:remove").press("Enter")
        page.locator("#sumGroupLine").filter(has_text=t["summaryOneRow"]).wait_for()
        effect(page, t["summaryGivesOne"].format(rows=1))
        pick(page, "addGroup", "order_date")
        field(page, "g0").press("Enter")
        field(page, "gunit0").select_option("month")
        assert field(page, "gname0").input_value() == "order_date_month"
        effect(page, t["summaryGives"].format(rows=3))
        field(page, "addCalc").press("Enter")
        field(page, "c2:fn").select_option("max")
        pick(page, "c2:col", "order_date")
        assert field(page, "c2:name").input_value() == "max_order_date"
        field(page, "c2:fn").select_option("sum")
        # A date cannot be summed, so the column is asked for again.
        assert t["fieldChooseColumn"] in field(page, "c2:col").inner_text()
        field(page, "c2:col").press("Enter")
        options = page.locator("#summaryStep [role=option]")
        assert options.locator("span").first.inner_text() == "order_id"
        assert "region" not in options.all_inner_texts()[-1]
        page.keyboard.press("Escape")
        page.click("#save")
        assert t["summaryNeedColumn"] in page.inner_text("#alert")
        pick(page, "c2:col", "amount")
        assert field(page, "c2:name").input_value() == "total_amount"
        field(page, "c2:name").fill("합계 금액")
        result = saved(page, tmp_path)
        assert result["group_by"] == {
            "order_date_month": "CAST(date_trunc('month', order_date) AS DATE)"
        }
        assert result["metrics"] == {
            "total": "sum(amount)",
            "orders": "count(*)",
            "합계 금액": "sum(amount)",
        }
        page.reload()
        settings(page)
        assert "order_date" in field(page, "g0").inner_text()
        assert field(page, "c2:name").input_value() == "합계 금액"
        effect(page, t["summaryGives"].format(rows=3))


@pytest.mark.parametrize("lang", LANGS)
def test_written_sql_is_kept(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(
        tmp_path,
        "    from: orders\n"
        "    group_by: upper(region)\n"
        "    metrics: {total: sum(amount * 2)}\n",
    )
    before = (tmp_path / "orders.yaml").read_text()
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        assert page.locator("#ins .fs input:visible").input_value() == "upper(region)"
        assert field(page, "c0:expr").input_value() == "sum(amount * 2)"
        assert page.locator("#save").is_disabled()
        field(page, "c0:expr").fill("sum(amount * 3)")
        assert drafts.step("step")["group_by"] == "upper(region)"
        field(page, "c0:mode").press("Enter")
        assert field(page, "c0:expr").input_value() == "sum(amount * 3)"
        assert t["summaryNotList"] in page.inner_text("#summaryStep")
        field(page, "addCalc").press("Enter")
        field(page, "c1:fn").select_option("count")
        assert drafts.step("step")["group_by"] == "upper(region)"
        page.locator("#ins .fs input:visible").fill("lower(region)")
        page.locator("#ins .fs input:visible").blur()
        assert drafts.step("step")["group_by"] == "lower(region)"
        assert field(page, "c1:fn").input_value() == "count"
        page.locator("#ins .fs input:visible").fill("upper(region)")
        page.locator("#ins .fs input:visible").blur()
        field(page, "c1:remove").press("Enter")
        field(page, "c0:expr").fill("sum(amount * 2)")
        assert page.locator("#save").is_disabled()
        assert (tmp_path / "orders.yaml").read_text() == before


@pytest.mark.parametrize("lang", LANGS)
def test_remove_duplicates(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, DEDUPE)
    before = (tmp_path / "orders.yaml").read_text()
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        assert field(page, "keep:any").is_checked()
        effect(page, t["summaryStay"].format(rows=3))
        assert t["summaryRemoved"].format(rows=1, total=4) in page.inner_text(
            "#stepEffect"
        )
        # The only date column is offered, but any row stays chosen.
        assert t["summaryWouldBy"].format(column="order_date") in page.inner_text(
            "#summaryStep"
        )
        assert t["summaryExampleAny"] in page.inner_text("#stepEffect")
        assert page.locator("#save").is_disabled()
        field(page, "keep:latest").press("Space")
        # The only date column is chosen already.
        assert "order_date" in field(page, "by").inner_text()
        assert drafts.step("step")["keep"] == {"latest": "order_date"}
        kept = page.locator("#stepEffect tr.kept")
        kept.filter(has_text="2026-02-05").wait_for()
        assert t["summaryStays"] in kept.inner_text()
        pick(page, "addKey", "region")
        assert drafts.step("step")["key"] == ["order_id", "region"]
        field(page, "keep:oldest").press("Space")
        kept.filter(has_text="2026-01-05").wait_for()
        page.keyboard.press("ControlOrMeta+z")
        assert drafts.step("step")["keep"] == {"latest": "order_date"}
        page.keyboard.press("ControlOrMeta+Shift+z")
        assert drafts.step("step")["keep"] == {"oldest": "order_date"}
        result = saved(page, tmp_path)
        assert result["dedupe"] == ["order_id", "region"]
        assert result["keep"] == {"oldest": "order_date"}
        field(page, "keep:any").press("Space")
        field(page, "k1:remove").press("Enter")
        field(page, "k0:remove").press("Enter")
        page.click("#save")
        assert (
            page.inner_text("#alert") == t["summaryNeedKey"] + " " + t["cannotSaveJob"]
        )
        pick(page, "addKey", "order_id")
        result = saved(page, tmp_path)
        assert "keep" not in result
        assert "order_id" in before


@pytest.mark.parametrize("lang", LANGS)
def test_unfinished_rows_survive_draft_and_language(tmp_path, browser, lang):  # noqa: F811
    other = {"en": "ko", "ko": "en"}[lang]
    project(tmp_path, AGG)
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        field(page, "addCalc").press("Enter")
        field(page, "c2:fn").select_option("max")
        # Finished rows are written, the unfinished one is not.
        assert drafts.step("step")["metrics"].count("\n") == 1
        page.click("#gear")
        with page.expect_navigation():
            page.click("#lang")
        page.locator(".n").first.wait_for()
        settings(page)
        assert field(page, "c2:fn").input_value() == "max"
        assert i18n.strings(other)["summaryCalcHead"] in page.inner_text("#summaryStep")
        page.click("#save")
        assert i18n.strings(other)["summaryNeedColumn"] in page.inner_text("#alert")


@pytest.mark.parametrize("lang", LANGS)
def test_long_names_many_columns_and_small_screens(tmp_path, browser, lang):  # noqa: F811
    names = [f"column_{i:03}" for i in range(198)] + [LONG, "when"]
    quoted = ['"' + n.replace('"', '""') + '"' for n in names]
    row = ["1"] * 199 + ["2026-01-01"]
    project(
        tmp_path,
        "    from: orders\n    group_by: column_000\n    metrics: {n: count(*)}\n",
        [",".join(quoted), ",".join(row)],
    )
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        pick(page, "addGroup", "아주 긴")
        field(page, "addCalc").press("Enter")
        pick(page, "c1:col", "아주 긴")
        assert field(page, "c1:name").input_value() == "total_" + LONG
        field(page, "addGroup").press("Enter")
        assert page.locator("#summaryStep [role=option]").count() > 190
        page.keyboard.press("Escape")
        assert field(page, "addGroup").evaluate("e=>e===document.activeElement")
        effect(page, "1")
        for width, height, label in [
            (1440, 900, "1440"),
            (1280, 720, "1280"),
            (720, 450, "zoom200"),
        ]:
            page.set_viewport_size({"width": width, "height": height})
            assert fits(page), label
            shot(page, f"summary-long-{lang}-{label}")


@pytest.mark.parametrize("lang", LANGS)
def test_large_input_waits_for_count(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    filler = "x" * 1000
    rows = ["order_id,memo"] + [f"{i % 7000},{filler}" for i in range(11000)]
    project(tmp_path, DEDUPE, rows)
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=step]").click()
        page.click('[data-b="cfg"]')
        count = page.locator("#stepEffect button")
        count.wait_for(timeout=20000)
        assert count.inner_text() == t["summaryCountNow"]
        count.click()
        page.locator("#stepEffect.done").wait_for(timeout=30000)
        assert t["summaryCountedAt"].split("{")[0].strip() in page.inner_text(
            "#stepEffect"
        )


@pytest.mark.parametrize("lang", LANGS)
def test_awkward_names_and_times_run(tmp_path, browser, lang):  # noqa: F811
    project(
        tmp_path,
        "    from: orders\n    group_by: ''\n    metrics: {n: count(*)}\n",
        [
            "Amount,amount,order,매출 합,at",
            "1,10,a,5,2026-01-05 10:00:00",
            "2,20,b,6,2026-01-05 23:00:00",
            "3,30,b,7,2026-01-06 01:00:00",
        ],
    )
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        pick(page, "addGroup", "at")
        # A time is grouped by day unless chosen otherwise.
        assert drafts.step("step")["group_by"] == {"at_day": "date_trunc('day', at)"}
        for i, column in enumerate(["Amount", "매출", "order"], 1):
            field(page, "addCalc").press("Enter")
            if column == "order":
                field(page, f"c{i}:fn").select_option("distinct")
            field(page, f"c{i}:col").press("Enter")
            page.locator(f'#summaryStep [data-name^="{column}"]').first.click()
        metrics = drafts.step("step")["metrics"]
        assert metrics == {
            "n": "count(*)",
            "total_Amount": 'sum("Amount")',
            "total_매출 합": 'sum("매출 합")',
            "distinct_order": 'count(DISTINCT "order")',
        }
        effect(page, i18n.strings(lang)["summaryGives"].format(rows=2))
        # Mappings come back from a draft as they were.
        before = drafts.step("step")
        switch_language(page)
        settings(page)
        # Read from the restored page, not from what was sent before it.
        after = step(page, "step")
        assert after["metrics"] == before["metrics"]
        assert after["group_by"] == before["group_by"]
        saved(page, tmp_path)
        page.click("#go")
        page.locator(".n.ok[data-k=step]").wait_for(timeout=20000)


@pytest.mark.parametrize("lang", LANGS)
def test_new_steps_and_engine_errors(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "    from: orders\n    dedupe: nothing\n")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        # A key that is not in the input is named, not guessed.
        assert t["summaryNotInInput"] in field(page, "k0").inner_text()
        field(page, "k0:remove").press("Enter")
        pick(page, "addKey", "region")
        effect(page, t["summaryStay"].format(rows=2))
        add_step(page, "agg", "orders")
        page.locator("#summaryStep .sumCalc").wait_for()
        assert page.locator("#sumGroupLine").inner_text() == t["summaryOneRow"]
        effect(page, t["summaryGivesOne"].format(rows=1))
        field(page, "addCalc").press("Enter")
        field(page, "c1:mode").press("Enter")
        field(page, "c1:name").fill("broken")
        field(page, "c1:expr").fill("sum(missing)")
        page.locator("#stepEffect .error").filter(has_text="missing").wait_for()
        assert not page.locator("#stepEffect.done").count()


@pytest.mark.parametrize("lang", LANGS)
def test_new_dedupe_key_starts_empty(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, DEDUPE)
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        add_step(page, "dd", "orders")
        page.locator('#summaryStep [data-f="suggestKey"]').wait_for()
        assert "key" not in drafts.step()
        assert t["summaryNoKey"] in page.inner_text(".n.s")
        page.click("#save")
        assert (
            page.inner_text("#alert") == t["summaryNeedKey"] + " " + t["cannotSaveJob"]
        )
        field(page, "suggestKey").press("Enter")
        assert drafts.step()["key"] == "order_id"
        assert field(page, "keep:any").is_checked()
        assert not field(page, "suggestKey").count()
        field(page, "keep:latest").press("Space")
        assert drafts.step()["keep"] == {"latest": "order_date"}


@pytest.mark.parametrize("lang", LANGS)
def test_ties_are_said(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    rows = ["order_id,amount,order_date", "1,10,2026-01-05", "1,20,2026-01-05"]
    project(tmp_path, DEDUPE + "    keep: {latest: order_date}\n", rows)
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        effect(page, t["summaryStayOne"].format(rows=1))
        said = page.inner_text("#stepEffect")
        assert t["summaryTiesOne"].format(keys=1) in said
        assert t["summaryExampleTie"] in said
        shot(page, f"dedupe-tie-{lang}")


@pytest.mark.parametrize("name", ["current_date", "current_timestamp", "top", "trim"])
def test_chosen_column_named_like_sql_is_the_column(tmp_path, browser, name):  # noqa: F811
    project(tmp_path, AGG, [f"region,amount,{name}", "a,10,x", "a,20,y", "b,30,y"])
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        settings(page)
        field(page, "g0:remove").press("Enter")
        pick(page, "addGroup", name)
        effect(page, i18n.strings("en")["summaryGives"].format(rows=2))
        assert drafts.step("step")["group_by"] == f'"{name}"'


def test_second_group_column_named_like_sql_runs(tmp_path, browser):  # noqa: F811
    project(tmp_path, AGG, ["region,amount,view,sort", "a,10,x,s", "a,20,y,s", "b,30,y,s"])
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        settings(page)
        pick(page, "addGroup", "view")
        effect(page, i18n.strings("en")["summaryGives"].format(rows=3))
        assert drafts.step("step")["group_by"] == 'region, "view"'
        pick(page, "addGroup", "sort")
        effect(page, i18n.strings("en")["summaryGives"].format(rows=3))
        assert drafts.step("step")["group_by"] == 'region, "view", "sort"'
        saved(page, tmp_path)
        page.click("#go")
        page.locator(".n.ok[data-k=publish]").wait_for()
