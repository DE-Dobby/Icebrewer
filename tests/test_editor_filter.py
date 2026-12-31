"""The Filter step's condition rows in the real editor."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from icebrewer import i18n
from icebrewer.pipeline import parse
from editor_core import add_step, steps, to_finish, undo
from editor_panels import Drafts
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

WIDE = "아주 긴 이름을 가진 매출 지역 구분 열 " * 4


def project(tmp_path, condition=None, rows=None):
    lines = ["id,amount,order_date,region"] + (
        rows
        or [
            "1,0,2026-11-30,Seoul",
            "2,100,2026-12-02,Seoul",
            "3,200,2026-12-03,Busan",
            "4,300,2026-12-04,",
            "5,400,2026-12-05,O'Brien",
        ]
    )
    (tmp_path / "orders.csv").write_text("\n".join(lines) + "\n")
    condition = condition or "id > 0"
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "transform:\n  paid:\n    from: orders\n    filter: |-\n"
        f"      {condition}\n"
        "serve:\n  qa.out: {from: paid, mode: overwrite}\n"
    )


def settings(page, key="paid"):
    page.locator(f".n[data-k={key}]").click()


def condition(drafts):
    return drafts.step()["condition"]


def unchanged(page):
    """The condition where nothing is edited: what Preview would send."""
    assert page.locator("#save").is_disabled()
    return steps(page)["paid"]["condition"]


def counted(page, lang, kept, total):
    t = i18n.strings(lang)
    name = "condStayOne" if kept == 1 else "condStay"
    try:
        page.locator("#condCount.done b").filter(
            has_text=t[name].format(kept=kept)
        ).wait_for()
    except Exception as exc:
        # What it says instead tells a slow count from a refused one.
        raise AssertionError(page.inner_text("#condCount")) from exc
    assert t["condGone"].format(gone=total - kept, total=total) in page.inner_text(
        "#condCount"
    )


def pick_column(page, row, name):
    page.locator(f'[data-f="{row}:col"]').press("Enter")
    search = page.locator(f'[data-f="{row}:col:search"]:focus')
    search.fill(name)
    page.locator(".sfList .sfOption").first.wait_for()
    search.press("Enter")


def shot(page, name):
    if folder := os.environ.get("ICEBREWER_SHOTS"):
        page.screenshot(path=Path(folder) / f"{name}.png")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_new_filter_from_keyboard_to_saved_yaml(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        add_step(page, "filt", "orders")
        card = page.locator("#conditions .sfCard")
        card.wait_for()
        assert card.count() == 1
        assert page.locator('[data-f="0:op"]').is_disabled()
        # An unfinished row is named in plain words and nothing is saved.
        to_finish(page)
        assert t["condNeedColumn"] in page.inner_text("#alert")
        assert page.locator('[data-f="0:col"]:focus').count()
        assert not page.locator("#report[open]").count()

        pick_column(page, 0, "amo")
        assert page.locator('[data-f="0:op"]:focus').count()
        page.select_option('[data-f="0:op"]', "gt")
        to_finish(page)
        assert t["condNeedValue"] in page.inner_text("#alert")
        value = page.locator('[data-f="0:a"]')
        value.press_sequentially("1,0")
        to_finish(page)
        assert t["condNeedWhole"] in page.inner_text("#alert")
        value.fill("")
        value.press_sequentially("100")
        assert value.evaluate("e=>e===document.activeElement")
        assert condition(drafts) == '"amount" > 100'
        counted(page, lang, 3, 5)

        page.click('[data-f="add"]')
        pick_column(page, 1, "order_date")
        page.select_option('[data-f="1:op"]', "before")
        page.fill('[data-f="1:a"]', "2026-12-05")
        counted(page, lang, 2, 5)
        page.click('[data-f="match:any"]')
        assert condition(drafts) == (
            '"amount" > 100 OR "order_date" < DATE \'2026-12-05\''
        )
        counted(page, lang, 5, 5)
        page.click('[data-f="match:all"]')
        counted(page, lang, 2, 5)

        # A step which no table uses holds back the save until it is connected.
        page.click("#ins [data-place]")
        page.locator("#notConnected").wait_for(state="detached")
        page.click("#save")
        page.locator("#save:disabled").wait_for()
        page.locator("#ins:not([inert])").wait_for()
        saved = parse((tmp_path / "orders.yaml").read_text())["transform"]
        assert saved["filtered"]["filter"] == (
            '"amount" > 100 AND "order_date" < DATE \'2026-12-05\''
        )
        page.reload()
        settings(page, "filtered")
        page.locator('[data-f="1:a"]').wait_for()
        assert page.input_value('[data-f="1:a"]') == "2026-12-05"
        assert page.input_value('[data-f="1:op"]') == "before"
        counted(page, lang, 2, 5)


def shows_in_full(page, selector):
    return page.locator(selector).evaluate(
        """e=>{const c=document.createElement("canvas").getContext("2d");
        c.font=getComputedStyle(e).font;
        return c.measureText(e.selectedOptions[0].text).width<e.clientWidth-30}"""
    )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_date_operators_and_typed_separators(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "amount > 0")
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        page.locator('[data-f="0:a"]').fill("1,5")
        to_finish(page)
        assert t["condNeedWhole"] in page.inner_text("#alert")
        page.locator('[data-f="0:a"]').fill("1,000")
        assert condition(drafts) == '"amount" > 1000'
        counted(page, lang, 0, 5)
        page.locator('[data-f="0:a"]').fill("0")

        pick_column(page, 0, "order_date")
        select = '[data-f="0:op"]'
        names = ["On", "Onafter", "Onbefore", "After", "Before", "BetweenDays"]
        labels = [t[f"cond{name}"] for name in names]
        options = page.locator(f"{select} option").all_inner_texts()
        assert options == labels + [t["condEmpty"], t["condNotempty"]]
        page.fill('[data-f="0:a"]', "2026-12-03")
        # Rows dated 11-30, 12-02, 12-03, 12-04 and 12-05.
        cases = [
            ("on", "=", 1),
            ("onafter", ">=", 3),
            ("onbefore", "<=", 3),
            ("after", ">", 2),
            ("before", "<", 2),
        ]
        for op, sign, kept in cases:
            page.select_option(select, op)
            assert condition(drafts) == f"\"order_date\" {sign} DATE '2026-12-03'"
            counted(page, lang, kept, 5)
        page.select_option(select, "between")
        page.fill('[data-f="0:b"]', "2026-12-04")
        counted(page, lang, 2, 5)
        for width, height in ((1280, 720), (640, 360)):  # 640 is 200% of 1280
            page.set_viewport_size(dict(width=width, height=height))
            for op in ["on", "onafter", "onbefore", "after", "before", "between"]:
                page.select_option(select, op)
                page.locator(select).scroll_into_view_if_needed()
                assert shows_in_full(page, select), (width, op)
                shot(page, f"dates-{lang}-{width}-{op}")
        page.set_viewport_size(dict(width=1280, height=720))
        page.select_option(select, "onbefore")
        page.click("#save")
        page.locator("#save:disabled").wait_for()
        page.reload()
        settings(page)
        page.locator('[data-f="0:a"]').wait_for()
        assert page.input_value(select) == "onbefore"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_written_sql_is_kept(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    text = "amount>100 and ID < 5"
    project(tmp_path, text)
    with editor(tmp_path, browser, lang) as page:
        original = (tmp_path / "orders.yaml").read_text()
        drafts = Drafts(page)
        settings(page)
        # Read as rows, but left exactly as written until a row changes.
        page.locator('[data-f="1:a"]').wait_for()
        assert unchanged(page) == text
        page.click('[data-f="mode"]')
        assert page.input_value('#ins [data-c="0"]') == text
        page.click('[data-f="mode"]')
        assert unchanged(page) == text
        value = page.locator('[data-f="0:a"]')
        value.fill("200")
        assert condition(drafts) == '"amount" > 200 AND "id" < 5'
        value.fill("100")
        page.locator("#save:disabled").wait_for()
        assert unchanged(page) == text
        page.click('[data-f="add"]')
        page.click('[data-f="2:remove"]')
        assert unchanged(page) == text

        # SQL that rows cannot say stays SQL, and says why.
        page.click('[data-f="mode"]')
        other = "amount > 100 AND (id < 5 OR lower(region) = 'busan')"
        page.fill('#ins [data-c="0"]', other)
        counted(page, lang, 2, 5)
        page.click('[data-f="mode"]')
        page.locator("#conditions .sfNote").filter(has_text=t["condNotRows"]).wait_for()
        assert page.is_visible('#ins [data-c="0"]') and condition(drafts) == other
        assert not page.locator("#conditions .sfCard").count()
        page.keyboard.press("Escape")
        assert (tmp_path / "orders.yaml").read_text() == original


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_value_list_and_empty_rows(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    rows = [
        f"{i},1,2026-12-01,{('Seoul', 'Seoul', 'Busan', '')[i % 4]}" for i in range(40)
    ]
    project(
        tmp_path, rows=rows + [f"{100 + i},1,2026-12-01,v{i:03}" for i in range(250)]
    )
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        add_step(page, "filt", "orders")
        pick_column(page, 0, "region")
        page.select_option('[data-f="0:op"]', "oneof")
        to_finish(page)
        assert t["condNeedPick"] in page.inner_text("#alert")
        page.click('[data-f="0:values"]')
        items = page.locator(".sfList .sfOption")
        items.nth(200).wait_for()
        assert items.count() == 201  # 200 values and (empty)
        assert items.first.inner_text().split("\n") == ["Seoul", "20"]
        assert items.last.inner_text().split("\n") == [t["condEmptyValue"], "10"]
        assert t["condFirst"].format(shown=200, total=252) in page.inner_text(".sfPop")
        search = page.locator('[data-f="0:find"]')
        search.fill("v249")
        page.locator(".sfList .sfOption").filter(has_text="v249").wait_for()
        assert items.count() == 2
        search.fill("seo")
        items.filter(has_text="Seoul").wait_for()
        page.locator(".sfList input").first.press("Space")
        search.fill("")
        items.nth(200).wait_for()
        page.locator('[data-f="0:v:empty"]').check()
        assert condition(drafts) == (
            '("region" IN (\'Seoul\') OR "region" IS NULL OR "region" = \'\')'
        )
        counted(page, lang, 30, 290)
        assert t["condSelected"].format(n=2) in page.inner_text('[data-f="0:values"]')
        page.keyboard.press("Escape")
        assert page.locator('[data-f="0:values"]:focus').count()
        assert not page.locator(".sfPop").count()

        # "none of" keeps or drops empty rows, and the label says which.
        # The picked values carry over to it.
        page.click('[data-f="0:values"]')
        page.locator('[data-f="0:v:empty"]').uncheck()
        page.locator(".sfList input").first.uncheck()
        page.keyboard.press("Escape")
        page.select_option('[data-f="0:op"]', "noneof")
        page.click('[data-f="0:values"]')
        items.nth(200).wait_for()
        label = page.locator('[data-f="0:op"] option:checked')
        assert label.inner_text() == t["condNoneof"]
        # The label about empty rows is not cut off.
        select = page.locator('[data-f="0:op"]')
        assert select.evaluate(
            """e=>{const c=document.createElement("canvas").getContext("2d");
            const s=getComputedStyle(e);c.font=s.font;
            return c.measureText(e.selectedOptions[0].text).width<e.clientWidth-30}"""
        )
        page.locator(".sfList input").first.check()
        assert condition(drafts) == '("region" NOT IN (\'Seoul\') OR "region" IS NULL)'
        counted(page, lang, 270, 290)
        page.locator('[data-f="0:v:empty"]').check()
        assert label.inner_text() == t["condNoneofDrops"]
        assert condition(drafts) == "\"region\" NOT IN ('Seoul', '')"
        counted(page, lang, 260, 290)

        page.select_option('[data-f="0:op"]', "isnot")
        assert label.inner_text() == t["condIsnot"]
        page.fill('[data-f="0:a"]', "O'Brien")
        assert condition(drafts) == "(\"region\" <> 'O''Brien' OR \"region\" IS NULL)"
        counted(page, lang, 290, 290)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_counts_have_thousands_separators(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, rows=[f"{i},1,2026-12-01,Seoul" for i in range(12000)])
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        page.locator("#condCount.done").filter(has_text="11,999").wait_for()
        assert "12,000" in page.inner_text("#condCount")
        page.click('[data-f="add"]')
        pick_column(page, 1, "region")
        page.select_option('[data-f="1:op"]', "oneof")
        page.click('[data-f="1:values"]')
        page.locator(".sfList .sfOption").filter(has_text="12,000").wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_large_input_counts_on_request(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    setup = "from icebrewer import step_input; step_input.SMALL = -1"
    with editor(tmp_path, browser, lang, setup) as page:
        settings(page)
        button = page.locator('[data-f="count"]')
        button.wait_for()
        assert not page.locator("#condCount b").count()
        button.click()
        counted(page, lang, 5, 5)
        # A changed condition never keeps the old number.
        page.locator('[data-f="0:a"]').fill("3")
        assert not page.locator("#condCount b").count()
        button.wait_for()
        button.click()
        counted(page, lang, 2, 5)
        # Neither does a return to the window, when files may have changed.
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        button.wait_for()
        pick_column(page, 0, "region")
        page.select_option('[data-f="0:op"]', "oneof")
        page.click('[data-f="0:values"]')
        page.get_by_role("button", name=t["condLoadValues"]).click()
        page.locator(".sfList .sfOption").filter(has_text="Busan").wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_unknown_columns_load_on_request(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    setup = """
from icebrewer import step_input, source_schema
step_input.SMALL = -1
def unknown(*args): raise ValueError("unknown")
source_schema.local_schema = unknown
"""
    with editor(tmp_path, browser, lang, setup) as page:
        settings(page)
        load = page.get_by_role("button", name=t["fieldLoadColumns"])
        load.wait_for()
        # Never an empty column list.
        assert not page.locator('[data-f="0:col"]').count()
        load.click()
        page.locator('[data-f="0:col"]').wait_for()
        assert "id" in page.inner_text('[data-f="0:col"]')
        page.click('[data-f="0:col"]')
        assert page.locator(".sfList .sfOption").count() == 4


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_rows_survive_drafts_undo_and_language(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "amount > 100")
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        page.locator('[data-f="0:a"]').wait_for()
        page.click('[data-f="add"]')
        pick_column(page, 1, "region")
        page.click('[data-f="match:any"]')
        for _ in range(3):
            undo(page)
        # Back at the saved job, so there is nothing to save.
        page.locator("#save:disabled").wait_for()
        assert page.locator("#conditions .sfCard").count() == 1
        for _ in range(3):
            undo(page, redo=True)
        assert page.locator("#conditions .sfCard").count() == 2
        assert page.get_attribute('[data-f="match:any"]', "aria-pressed") == "true"
        drafts.state()
        page.reload()
        page.locator('[data-f="1:col"]').wait_for()
        assert "region" in page.inner_text('[data-f="1:col"]')
        assert page.get_attribute('[data-f="match:any"]', "aria-pressed") == "true"
        page.click("#gear")
        page.click("#lang")
        other = "ko" if lang == "en" else "en"
        page.locator('[data-f="add"]').filter(
            has_text=i18n.strings(other)["condAdd"]
        ).wait_for()
        assert page.locator("#conditions .sfCard").count() == 2
        assert "region" in page.inner_text('[data-f="1:col"]')
        to_finish(page)
        assert i18n.strings(other)["condNeedValue"] in page.inner_text("#alert")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_search_before_columns_arrive(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        errors, held = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/step_input", lambda route: held.append(route))
        add_step(page, "filt", "orders")
        page.click('[data-f="0:col"]')
        page.fill('[data-f="0:col:search"]', "reg")
        assert i18n.strings(lang)["fieldReading"] in page.inner_text(".sfPop")
        for route in list(held):
            route.continue_()
        page.unroute("**/step_input")
        option = page.locator(".sfList .sfOption")
        option.filter(has_text="region").wait_for()
        assert option.count() == 1 and not errors
        assert page.locator('[data-f="0:col:search"]:focus').count()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_many_long_columns(tmp_path, browser, lang):  # noqa: F811
    names = [f"{WIDE}{i}" for i in range(200)]
    (tmp_path / "orders.csv").write_text(
        ",".join(names) + "\n" + ",".join("x" * 200 for _ in names) + "\n"
    )
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\nserve: {qa.out: {from: orders, mode: overwrite}}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        add_step(page, "filt", "orders")
        page.click('[data-f="0:col"]')
        options = page.locator(".sfList .sfOption")
        options.nth(199).wait_for()

        def fits():
            return page.evaluate(
                "['ins','conditions'].map(i=>document.getElementById(i))"
                ".every(e=>e.scrollWidth<=e.clientWidth+1)"
            )

        assert fits()
        shot(page, f"columns-{lang}")
        # Arrow keys and Enter choose without a pointer.
        search = page.locator('[data-f="0:col:search"]')
        search.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        assert drafts.step()["build"]["rows"][0]["col"] == names[1]
        add = page.locator('[data-f="add"]').bounding_box()["y"]
        page.locator('[data-f="0:op"]').select_option("oneof")
        assert page.locator('[data-f="add"]').bounding_box()["y"] == add
        page.locator('[data-f="0:op"]').select_option("empty")
        assert page.locator('[data-f="add"]').bounding_box()["y"] == add
        assert fits()
        page.click('[data-f="0:col"]')
        page.keyboard.press("Escape")
        assert page.locator('[data-f="0:col"]:focus').count()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_counts_wait_for_a_run(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    (tmp_path / "running").touch()
    setup = """
from pathlib import Path
from icebrewer import memory, step_input
step_input.TINY = -1
memory.busy = lambda: Path("running").exists()
"""
    with editor(tmp_path, browser, lang, setup) as page:
        settings(page)
        page.locator("#condCount").get_by_text(t["stepBusy"]).wait_for()
        assert not page.locator("#condCount b").count()
        shot(page, f"busy-{lang}")
        # The count appears by itself once the run has ended.
        (tmp_path / "running").unlink()
        counted(page, lang, 5, 5)


def test_cancel_takes_back_the_run_date_a_condition_turned_on(tmp_path, browser):  # noqa: F811
    project(tmp_path, "order_date = DATE '2026-12-05'")
    with editor(tmp_path, browser, "en") as page:
        off = page.inner_text("#rdChip")
        settings(page)
        page.select_option('[data-f="0:rel"]', "day")
        assert page.inner_text("#rdChip") != off
        page.click("#stepCancel")
        assert page.inner_text("#rdChip") == off


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_value_list_stays_open_when_the_match_changes(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, condition="region IN ('Seoul') AND id > 0")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        page.click('[data-f="0:values"]')
        page.locator('[data-f="0:find"]').wait_for()
        page.click('[data-f="match:any"]')
        assert page.get_attribute('[data-f="match:any"]', "aria-pressed") == "true"
        assert page.get_attribute('[data-f="0:values"]', "aria-expanded") == "true"
        assert page.locator('[data-f="0:find"]').count() == 1


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_value_list_stays_open_when_the_operator_changes(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        add_step(page, "filt", "orders")
        pick_column(page, 0, "region")
        page.select_option('[data-f="0:op"]', "oneof")
        page.click('[data-f="0:values"]')
        page.locator(".sfList .sfOption").first.wait_for()
        page.select_option('[data-f="0:op"]', "noneof")
        assert page.get_attribute('[data-f="0:values"]', "aria-expanded") == "true"
        assert page.locator(".sfList .sfOption").count()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_value_search_keeps_the_focus_after_a_run_elsewhere(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, condition="region IN ('Seoul')")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        page.click('[data-f="0:values"]')
        page.locator(".sfList .sfOption").first.wait_for()
        page.locator('[data-f="0:find"]:focus').wait_for()
        # A run in another tab: the values are read again.
        asked = lambda request: '"values"' in (request.post_data or "")
        with page.expect_request(asked, timeout=60000):
            subprocess.run(
                [sys.executable, "-c", "from icebrewer.cli import main; main()", "run", "orders.yaml"],
                cwd=tmp_path,
                env=dict(os.environ, HOME=str(tmp_path), ICEBREWER_CATALOG="local"),
                check=True,
                capture_output=True,
            )
        page.locator(".sfList .sfOption").first.wait_for()
        page.keyboard.type("Bu")
        assert page.input_value('[data-f="0:find"]') == "Bu"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_condition_is_marked_required_while_the_columns_are_read_again(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.route("**/step_input", lambda route: route.fulfill(json={"error": "no input"}))
        page.route("**/schema", lambda route: route.fulfill(json={"error": "no input"}))
        add_step(page, "filt", "orders")
        load = page.locator('#conditions [data-f="load"]')
        load.wait_for()
        held = []
        page.route("**/step_input", lambda route: held.append(route))
        # Read again: no row is there while the answer is awaited.
        load.click()
        load.wait_for(state="detached")
        mark = page.locator("#ins .reqHead .req")
        assert mark.is_visible()
        assert mark.inner_text() == i18n.strings(lang)["requiredMark"]
        page.unroute_all(behavior="ignoreErrors")
