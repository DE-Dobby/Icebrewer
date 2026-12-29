"""The SQL step's editor: names, completion, running and the large view."""

import os
from pathlib import Path

import pytest

from icebrewer import i18n
from icebrewer.pipeline import parse
from editor_panels import Drafts
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

HEADER = 'id,amount,Amount,order,region name,지역,"say ""hi"""'


def project(tmp_path, query="SELECT * FROM orders", header=HEADER, rows=None):
    width = len(header.split(","))
    rows = rows or [",".join([str(i)] * width) for i in (1, 2, 3)]
    (tmp_path / "orders.csv").write_text(
        "\n".join([header, *rows]) + "\n", encoding="utf-8"
    )
    body = "".join(f"      {line}\n" for line in query.split("\n"))
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "transform:\n  paid:\n    from: orders\n    sql: |-\n"
        + body
        + "serve:\n  qa.out: {from: paid, mode: overwrite}\n",
        encoding="utf-8",
    )


def settings(page):
    page.locator(".n[data-k=paid]").click()
    page.locator(".sqlStep .sqlChips button").nth(1).wait_for()
    return page.locator('textarea[data-c="0"]')


def options(page):
    return page.locator(".sqlPop:not([hidden]) [role=option] span").all_inner_texts()


def run(page):
    page.locator('textarea[data-c="0"]').press("ControlOrMeta+Enter")


def shot(page, name):
    if folder := os.environ.get("ICEBREWER_SHOTS"):
        page.screenshot(path=Path(folder) / f"{name}.png")


def test_click_inserts_quoted_names_and_undo_stays(tmp_path, browser):  # noqa: F811
    # "order" and "sort" are words of SQL, and quoted as names.
    project(tmp_path, header=HEADER + ",sort")
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        area = settings(page)
        area.fill("SELECT ")
        for name in ["id", "Amount", "order", "region name", "지역", 'say "hi"', "sort"]:
            page.locator(".sqlChips button").get_by_text(name, exact=True).click()
            area.press_sequentially(",")
        assert drafts.step("paid")["query"] == (
            'SELECT id,"Amount","order","region name","지역","say ""hi""","sort",'
        )
        assert area.evaluate("e=>e===document.activeElement")
        area.press("Backspace")
        area.press_sequentially(" FROM ")
        page.locator(".sqlChips button.sqlName").click()
        assert drafts.step("paid")["query"].endswith('"sort" FROM orders')
        run(page)
        page.locator(".sqlDone").wait_for()
        assert page.locator(".sqlTable th").count() == 7
        # The inserted name is one step of the text's own undo.
        area.press("ControlOrMeta+z")
        assert drafts.step("paid")["query"].endswith("FROM ")


def test_completion_by_keyboard_and_mouse(tmp_path, browser):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        area = settings(page)
        area.fill("SELECT ")
        area.press_sequentially("reg")
        assert options(page)[0] == "region name"
        area.press("Enter")
        assert drafts.step("paid")["query"] == 'SELECT "region name"'
        assert not options(page)
        area.press_sequentially(", cou")
        assert options(page)[0] == "count( )"
        area.press("Tab")
        assert drafts.step("paid")["query"].endswith("count(*)")
        area.press_sequentially(", su")
        area.press("Enter")
        area.press_sequentially("amo")
        assert options(page)[:2] == ["amount", "Amount"]
        area.press("ArrowDown")
        area.press("Enter")
        assert drafts.step("paid")["query"].endswith('sum("Amount")') or drafts.step("paid")["query"].endswith(
            'sum("Amount"'
        )
        # End stops where the line wraps, so place the caret after the last letter.
        area.evaluate("e=>e.setSelectionRange(e.value.length,e.value.length)")
        area.press_sequentially(" FROM ord")
        page.locator(".sqlPop [role=option]", has_text="orders").click()
        assert drafts.step("paid")["query"].endswith("FROM orders")
        assert area.evaluate("e=>e===document.activeElement")
        # Nothing is offered inside text or a comment, and Escape closes.
        area.press_sequentially(" WHERE 'am")
        assert not options(page)
        area.press_sequentially("' <> '' -- am")
        assert not options(page)
        area.press("Enter")
        area.press_sequentially("am")
        assert options(page)
        area.press("Escape")
        assert not options(page)
        area.press("Control+Space")
        assert "amount" in options(page)
        area.press("Escape")
        area.press("Enter")
        assert drafts.step("paid")["query"].endswith("am\n")


def test_korean_input_method_is_never_disturbed(tmp_path, browser):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        drafts = Drafts(page)
        area = settings(page)
        area.fill("SELECT ")
        cdp = page.context.new_cdp_session(page)
        for text in ("ㅈ", "지", "징"):
            cdp.send(
                "Input.imeSetComposition",
                {"text": text, "selectionStart": 1, "selectionEnd": 1},
            )
        cdp.send(
            "Input.imeSetComposition",
            {"text": "지", "selectionStart": 1, "selectionEnd": 1},
        )
        # Keys sent while a syllable is composed belong to the input method.
        for key in ("Enter", "ArrowDown", "Escape", "Tab"):
            assert area.evaluate(
                "(e,key)=>e.dispatchEvent(new KeyboardEvent('keydown',"
                "{key,isComposing:true,bubbles:true,cancelable:true}))",
                key,
            )
        cdp.send("Input.insertText", {"text": "지"})
        assert drafts.step("paid")["query"] == "SELECT 지"
        assert options(page)[0] == "지역"
        area.press("Enter")
        assert drafts.step("paid")["query"] == 'SELECT "지역"'
        area.press("ControlOrMeta+z")
        assert drafts.step("paid")["query"] == "SELECT 지"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_run_here_errors_and_old_results(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "SELECT id, amount FROM orders")
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        area = settings(page)
        assert t["sqlStepNotRun"] in page.inner_text(".sqlResult")
        run(page)
        page.locator(".sqlDone").wait_for()
        text = page.inner_text(".sqlResult")
        assert t["sqlStepRows"].format(rows=3) in text
        assert i18n.strings(lang)["typeLong"] in text
        assert area.evaluate("e=>e===document.activeElement")
        shot(page, f"sql-result-{lang}")
        assert not list(tmp_path.rglob("*.parquet"))

        area.press_sequentially(" WHERE id > 1")
        assert t["sqlStepOld"] in page.inner_text(".sqlResult")
        assert not page.locator(".sqlDone").count()
        run(page)
        page.locator(".sqlDone").wait_for()
        assert t["sqlStepRows"].format(rows=2) in page.inner_text(".sqlResult")

        area.fill("SELECT id,\n  amout\nFROM orders")
        run(page)
        page.locator(".sqlFail").wait_for()
        assert t["sqlStepOnLine"].format(line=2) + " · " + t["sqlStepUnknown"].format(
            name="amout"
        ) in page.inner_text(".sqlFail")
        shot(page, f"sql-error-{lang}")
        page.click('[data-f="sqlStep:fix"]')
        assert drafts.step("paid")["query"] == "SELECT id,\n  amount\nFROM orders"
        run(page)
        page.locator(".sqlDone").wait_for()

        # The syntax error names its line once.
        area.fill("SELEC ((")
        run(page)
        page.locator(".sqlFail").wait_for()
        where = t["sqlStepOnLine"].format(line=1).lower()
        assert page.inner_text(".sqlFail").lower().count(where) == 1


def test_large_view_keeps_text_undo_and_actions(tmp_path, browser):  # noqa: F811
    names = [f"아주_긴_열_이름_{i:03}_" + "x" * 60 for i in range(200)]
    project(tmp_path, header=",".join(names))
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 720})
        drafts = Drafts(page)
        area = settings(page)
        assert page.locator("#ins").evaluate("e=>e.scrollWidth<=e.clientWidth")
        area.fill("SELECT ")
        area.press_sequentially("1")
        handle = area.element_handle()
        page.click('[data-f="sqlStep:size"]')
        big = page.locator(".sqlStep.sqlBig")
        assert big.get_attribute("role") == "dialog"
        # The top bar and the rail stay in use, so it does not claim to be alone.
        assert big.get_attribute("aria-modal") is None
        assert handle.evaluate("e=>e.isConnected && e===document.activeElement")
        area.press_sequentially(" AS one FROM orders")
        page.locator(".sqlList button").nth(199).wait_for(state="attached")
        for width, height in ((1280, 720), (720, 450)):
            page.set_viewport_size({"width": width, "height": height})
            for name in ("sqlStep:run", "sqlStep:size"):
                box = page.locator(f'[data-f="{name}"]').bounding_box()
                assert box["y"] >= 0 and box["y"] + box["height"] <= height
            assert big.evaluate("e=>e.scrollWidth<=e.clientWidth")
        page.set_viewport_size({"width": 1280, "height": 720})
        run(page)
        page.locator(".sqlDone").wait_for()
        shot(page, "sql-large-en")
        for _ in range(40):
            page.keyboard.press("Tab")
            assert page.evaluate("()=>!!document.activeElement.closest('.sqlBig')")
        area.focus()
        area.press("Escape")
        assert not page.locator(".sqlBig").count()
        area.focus()
        whole = drafts.step("paid")["query"]
        area.press("ControlOrMeta+z")
        assert drafts.step("paid")["query"] != whole
        area.press("ControlOrMeta+Shift+z")
        assert drafts.step("paid")["query"] == whole
        with page.expect_response("**/save"):
            page.keyboard.press("ControlOrMeta+s")
        page.locator("#save:disabled").wait_for()
        doc = parse((tmp_path / "orders.yaml").read_text(encoding="utf-8"))
        assert doc["transform"]["paid"]["sql"].strip() == whole.strip()
