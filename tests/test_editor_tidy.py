"""The Tidy columns step in the real editor, against the real engine."""

import json

import pytest

from icebrewer import i18n
from icebrewer.pipeline import compile_graph, parse
from editor_core import chosen, frames, late_columns, step, take_option
from editor_panels import Drafts
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

AREA = '고객 "지역"'
LONG = "아주 긴 이름을 가진 매출 지역 구분 열 " * 4
ROWS = [
    "order_id,amount,qty,order_date,memo,code,Code2,select",
    "1,100,2,2026-11-30,a,A-001,서울,x",
    "2,250,0,2026-12-02,,B-002,,y",
    "3,75,4,2026-12-03,c,C-003,부산,z",
]


def expect(locator):
    from playwright.sync_api import expect

    return expect(locator)


def project(tmp_path, tidy=None, rows=None, header=None):
    lines = rows or ROWS
    if header:
        lines = [header, *lines[1:]]
    (tmp_path / "orders.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    text = "collect: {orders: orders.csv}\n"
    if tidy:
        if "columns:" not in tidy:
            tidy = "    columns: {}\n" + tidy
        text += "transform:\n  tidy:\n    from: orders\n" + tidy
    else:
        text += "transform:\n  paid: {from: orders, filter: order_id > 0}\n"
    text += "serve:\n  qa.out: {from: %s, mode: overwrite}\n" % (
        "tidy" if tidy else "paid"
    )
    (tmp_path / "orders.yaml").write_text(text, encoding="utf-8")


def settings(page, key="tidy"):
    page.locator(f".n[data-k={key}]").click()
    page.locator("#tidy").wait_for()


def field(page, id):
    escaped = id.replace("\\", "\\\\").replace('"', '\\"')
    return page.locator(f'#tidy [data-f="{escaped}"]')


def effect(page, lang, rows, columns):
    text = i18n.strings(lang)["tidyOut"].format(rows=rows, columns=columns)
    try:
        page.locator("#tidyEffect.done b").filter(has_text=text).wait_for()
    except Exception as exc:
        raise AssertionError(page.inner_text("#tidyEffect")) from exc


def saved(tmp_path):
    text = (tmp_path / "orders.yaml").read_text(encoding="utf-8")
    return compile_graph(parse(text))["steps"]


def pick(page, id, name):
    field(page, id).press("Enter")
    search = page.locator(f'#tidy [data-f="{id}:search"]:focus')
    take_option(search, name)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_from_the_menu_by_keyboard_to_saved_yaml(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        page.locator(".n[data-k=paid]").press("+")
        first = page.locator(".mn section").first.locator("button").first
        assert first.get_attribute("data-label") == t["tidyStep"]
        assert t["tidyHelp"] in first.inner_text() + page.inner_text("#menuHint")
        first.press("Enter")
        page.locator("#tidy .tidyRow").first.wait_for()
        key = chosen(page)
        assert page.input_value("#nm") == t["tidyStep"]

        name = field(page, "name:amount")
        name.fill("금액 합계")
        name.press("ArrowDown")
        assert page.evaluate("document.activeElement.dataset.f") == "name:qty"
        field(page, "keep:memo").press("Space")
        field(page, "type:order_id").select_option("int")
        field(page, "type:amount").select_option("decimal")
        field(page, "precision:amount").fill("12")
        field(page, "scale:amount").fill("3")
        effect(page, lang, 3, 7)
        assert drafts.step()["columns"] == {
            "order_id": {"type": "int"},
            "금액 합계": {"from": "amount", "type": "decimal(12,3)"},
        }
        assert drafts.step()["skip"] == ["memo"]
        row = page.locator('.tidyRow[data-from="amount"]')
        assert "changed" in row.get_attribute("class")
        assert t["tidyIsChanged"] in row.inner_text()
        card = page.locator(f'.n[data-k="{key}"]').get_attribute("title")
        assert t["tidyRenamed"].format(n=1) in card
        assert t["tidyLeft"].format(n=1) in card

        # One row is put back and undo brings it again.
        field(page, "back:memo").press("Enter")
        assert "skip" not in drafts.step()
        field(page, "new").focus()
        page.keyboard.press("ControlOrMeta+z")
        assert drafts.step()["skip"] == ["memo"]
        assert not field(page, "keep:memo").is_checked()
        page.keyboard.press("ControlOrMeta+Shift+z")
        assert "skip" not in drafts.step()
        field(page, "keep:memo").uncheck()

        # A name used twice, even by case, stops the save in plain words.
        field(page, "name:qty").fill("ORDER_ID")
        page.click("#save")
        assert t["tidyDuplicate"] in page.inner_text("#alert")
        assert "tidy" not in saved(tmp_path)
        field(page, "back:qty").click()
        # It stands before the next step, and takes that place when finished.
        page.click("#stepFinish")
        page.locator("#stepFinish").wait_for(state="hidden")
        page.click("#save")
        for _ in range(100):
            if key in saved(tmp_path):
                break
            page.wait_for_timeout(100)
        page.locator("#save:disabled").wait_for()
        written = saved(tmp_path)[key]
        assert written["columns"]["금액 합계"]["from"] == "amount"
        assert written["skip"] == ["memo"]

        page.reload()
        page.locator(".n").first.wait_for()
        settings(page, key)
        assert field(page, "name:amount").input_value() == "금액 합계"
        assert field(page, "precision:amount").input_value() == "12"
        assert not field(page, "keep:memo").is_checked()
        assert page.locator("#save").is_disabled()


FORMS = [
    dict(kind="date", part="year", col="order_date"),
    dict(kind="date", part="yearMonth", col="order_date"),
    dict(kind="date", part="date", col="order_date"),
    dict(kind="math", a="amount", op="+", bk="col", b="qty"),
    dict(kind="math", a="amount", op="-", bk="num", b="-5"),
    dict(kind="math", a="amount", op="*", bk="num", b="1.5"),
    dict(kind="math", a="amount", op="/", bk="col", b="qty"),
    dict(kind="math", a="amount", op="/", bk="num", b="4"),
    dict(kind="part", col="code", mode="chars", start="3", length=""),
    dict(kind="part", col="code", mode="chars", start="1", length="1"),
    dict(kind="part", col="code", mode="split", sep="-", index="2"),
    dict(kind="concat", sep=" '/' ", cols=["code", AREA, "order_id"]),
    dict(kind="concat", sep="", cols=["code", "select"]),
    dict(kind="fill", col=AREA, **{"with": "value"}, value="O'Brien"),
    dict(kind="fill", col="amount", **{"with": "value"}, value="0"),
    dict(kind="fill", col="memo", **{"with": "col"}, other="code"),
    dict(kind="fill", col="order_date", **{"with": "value"}, value="2026-01-01"),
    dict(
        kind="case",
        match="all",
        rows=[dict(col="amount", op="ge", a="100"), dict(col=AREA, op="notempty")],
        then=dict(k="text", v="big"),
        **{"else": dict(k="col", v="code")},
    ),
    dict(
        kind="case",
        match="any",
        rows=[dict(col="code", op="oneof", list=["A-001", "B-002"])],
        then=dict(k="number", v="-1.5"),
        **{"else": dict(k="empty", v="")},
    ),
]


def put(page, name, value):
    """A field of the column form: a list to choose from, or a box to type in."""
    control = field(page, name)
    if control.evaluate("e=>e.tagName") == "SELECT":
        control.select_option(value)
    else:
        control.fill(value)


def write_form(page, form):
    """Fill the form of a new column as a user would."""
    kind = form["kind"]
    put(page, "form:kind", kind)
    if kind == "date":
        put(page, "form:part", form["part"])
        pick(page, "form:col", form["col"])
    elif kind == "math":
        pick(page, "form:a", form["a"])
        put(page, "form:op", form["op"])
        put(page, "form:bk", form["bk"])
        if form["bk"] == "col":
            pick(page, "form:b", form["b"])
        else:
            put(page, "form:number", form["b"])
    elif kind == "part":
        pick(page, "form:col", form["col"])
        put(page, "form:mode", form["mode"])
        for name in ("start", "length", "sep", "index"):
            if name in form:
                put(page, "form:" + name, form[name])
    elif kind == "concat":
        for i, column in enumerate(form["cols"]):
            if i > 1:
                field(page, "form:more").click()
            pick(page, f"form:cols:{i}", column)
        put(page, "form:sep", form["sep"])
    elif kind == "fill":
        pick(page, "form:col", form["col"])
        put(page, "form:with", form["with"])
        if form["with"] == "col":
            pick(page, "form:other", form["other"])
        else:
            put(page, "form:value", form["value"])
    else:
        for i, row in enumerate(form["rows"]):
            if i:
                field(page, "form:addRow").click()
            pick(page, f"form:row:{i}", row["col"])
            put(page, f"form:op:{i}", row["op"])
            if "a" in row:
                put(page, f"form:a:{i}", row["a"])
            if "list" in row:
                field(page, f"form:list:{i}").click()
                for value in row["list"]:
                    option = page.locator("#tidy label.sfOption")
                    option.filter(has_text=value).locator("input").check()
                field(page, f"form:list:{i}:find").press("Escape")
        if len(form["rows"]) > 1:
            put(page, "form:match", form["match"])
        for side in ("then", "else"):
            value = form[side]
            put(page, f"form:{side}:k", value["k"])
            if value["k"] == "col":
                pick(page, f"form:{side}:col", value["v"])
            elif value["k"] != "empty":
                put(page, f"form:{side}:v", value["v"])


def add_column(page, name, form):
    field(page, "new").click()
    field(page, "form:name").fill(name)
    write_form(page, form)
    field(page, "form:apply").click()
    field(page, "form:name").wait_for(state="detached")


def save_and_reopen(page):
    with page.expect_response("**/save") as response:
        page.click("#save")
    assert not response.value.json().get("error"), response.value.json()
    page.locator("#save:disabled").wait_for()
    page.reload()
    page.locator(".n").first.wait_for()
    settings(page)


def test_every_form_runs_and_opens_again(tmp_path, browser):  # noqa: F811
    header = 'order_id,amount,qty,order_date,memo,code,"고객 ""지역""",select'
    tidy = "    skip: [memo]\n"
    project(tmp_path, tidy, header=header)
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        settings(page)
        page.locator('.tidyRow[data-from="amount"]').wait_for()
        for i, form in enumerate(FORMS):
            add_column(page, f"c{i}", form)
        columns = drafts.step("tidy")["columns"]
        assert list(columns) == [f"c{i}" for i in range(len(FORMS))]
        # The engine takes every one of them: an error would be said instead.
        effect(page, "en", 3, 7 + len(FORMS))
        save_and_reopen(page)
        kept = saved(tmp_path)["tidy"]["columns"]
        assert kept == columns
        for i, form in enumerate(FORMS):
            field(page, f"edit:{i}").click()
            # A form, and the same kind of it, not the box for written SQL.
            expect(field(page, "form:kind")).to_have_value(form["kind"])
            field(page, "form:apply").click()
            field(page, "form:name").wait_for(state="detached")
        # What the forms read writes the same text again.
        assert step(page, "tidy")["columns"] == kept


def test_text_no_form_can_say_stays_text(tmp_path, browser):  # noqa: F811
    written = [
        "amount * 1.1 + 1",
        "date_trunc('month', order_date)",
        '"amount" + "qty" -- total',
        '"amount" / "qty"',
        'upper("code")',
        'coalesce("amount", "qty", 0)',
    ]
    # Spacing, keyword case and unquoted lowercase names are the same text.
    spaced = "cast( DATE_TRUNC('month',order_date) as date )"
    columns = {f"h{i}": {"sql": sql} for i, sql in enumerate([*written, spaced])}
    project(tmp_path, f"    columns: {json.dumps(columns)}\n")
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        for i, sql in enumerate(written):
            field(page, f"edit:{i}").click()
            expect(field(page, "form:kind")).to_have_value("sql")
            expect(field(page, "form:sql")).to_have_value(sql)
            field(page, "form:cancel").click()
        field(page, f"edit:{len(written)}").click()
        expect(field(page, "form:kind")).to_have_value("date")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_new_column_preview_and_reopen(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(
        tmp_path,
        "    columns:\n"
        "      hand: {sql: 'amount * 2 + 1'}\n"
        "      spaced: {sql: 'amount  +  qty'}\n"
        "      flag: {sql: 'CASE WHEN amount >= 100 THEN 1 ELSE 0 END'}\n",
    )
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        effect(page, lang, 3, 11)
        assert page.locator("#save").is_disabled()

        field(page, "new").press("Enter")
        field(page, "form:name").fill("month")
        field(page, "form:kind").select_option("date")
        pick(page, "form:col", "order_date")
        preview = page.locator(".tidyPreview table")
        preview.wait_for()
        assert "2026-11-01" in preview.inner_text()
        assert "2026-12-02" in preview.inner_text()
        # Not part of the step until it is added.
        assert "month" not in drafts.step()["columns"]
        page.click("#save")
        assert page.locator("#save").is_disabled() or t["tidyFinishForm"] in (
            page.inner_text("#alert")
        )
        field(page, "form:apply").press("Enter")
        assert drafts.step()["columns"]["month"] == {
            "sql": "CAST(date_trunc('month', \"order_date\") AS DATE)"
        }
        effect(page, lang, 3, 12)

        # A form opens only for SQL it can say, and applying keeps the text.
        field(page, "edit:0").click()
        assert field(page, "form:kind").input_value() == "sql"
        assert field(page, "form:sql").input_value() == "amount * 2 + 1"
        field(page, "form:sql").press("Escape")
        field(page, "edit:1").click()
        assert field(page, "form:kind").input_value() == "math"
        field(page, "form:apply").click()
        assert drafts.step()["columns"]["spaced"] == {"sql": "amount  +  qty"}
        field(page, "edit:2").click()
        page.locator('#tidy [data-f="form:a:0"]').wait_for()
        assert field(page, "form:a:0").input_value() == "100"
        field(page, "form:apply").click()
        assert drafts.step()["columns"]["flag"] == {
            "sql": "CASE WHEN amount >= 100 THEN 1 ELSE 0 END"
        }
        field(page, "edit:2").click()
        field(page, "form:a:0").fill("200")
        field(page, "form:apply").click()
        assert drafts.step()["columns"]["flag"] == {
            "sql": 'CASE WHEN "amount" >= 200 THEN 1 ELSE 0 END'
        }
        assert list(drafts.step()["columns"]) == ["hand", "spaced", "flag", "month"]
        field(page, "remove:3").click()
        assert "month" not in drafts.step()["columns"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_strict_type_and_vanished_column(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "    columns:\n      total: {from: gone_col, type: long}\n")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        row = page.locator('.tidyRow[data-from="gone_col"]')
        gone = t["tidyGone"].format(column="gone_col")
        row.locator(".wrong").filter(has_text=gone).wait_for()
        assert field(page, "name:gone_col").input_value() == "total"
        field(page, "name:qty").fill("quantity")
        page.click("#save")
        assert gone in page.inner_text("#alert")
        assert "total" in saved(tmp_path)["tidy"]["columns"]
        field(page, "back:gone_col").click()
        assert not page.locator('.tidyRow[data-from="gone_col"]').count()
        effect(page, lang, 3, 8)

        field(page, "type:code").select_option("long")
        row = page.locator('.tidyRow[data-from="code"] .wrong')
        row.wait_for()
        assert "A-001" in row.inner_text() and "code" in row.inner_text()
        assert t["tidyBad"].format(n=3) in row.inner_text()
        assert "A-001" in page.inner_text("#tidyEffect")
        assert not page.locator("#tidyEffect.done").count()
        field(page, "type:code").select_option("")
        effect(page, lang, 3, 8)
        assert not page.locator(".tidySub .wrong").count()


def test_type_matching_what_is_read_is_not_blank(tmp_path, browser):  # noqa: F811
    # A CSV column made text is already read as text.
    project(tmp_path, "    columns:\n      order_id: {type: string}\n")
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        kind = field(page, "type:order_id")
        assert "string" in kind.evaluate("e=>e.selectedOptions[0]?.text||''")
        assert step(page, "tidy")["columns"]["order_id"] == {"type": "string"}


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_many_long_columns(tmp_path, browser, lang):  # noqa: F811
    names = [f"{LONG}{i:03}" for i in range(200)]
    project(
        tmp_path,
        "    skip: ['%s']\n" % names[0],
        rows=[",".join(names), ",".join(["1"] * 200), ",".join(["2"] * 200)],
    )
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        page.locator("#tidy .tidyRow").nth(199).wait_for()
        effect(page, lang, 2, 199)
        add = field(page, "new")
        assert add.is_visible()
        overflow = page.evaluate(
            "[...document.querySelectorAll('#ins,#tidy,.tidyList')]"
            ".map(e=>e.scrollWidth-e.clientWidth)"
        )
        assert max(overflow) <= 1
        search = field(page, "search")
        assert "200" in search.get_attribute("placeholder")
        before = add.bounding_box()
        search.fill("열 150")
        assert page.locator("#tidy .tidyRow:visible").count() == 1
        assert abs(add.bounding_box()["y"] - before["y"]) < 2
        search.press("Enter")
        assert page.evaluate("document.activeElement.dataset.f").endswith("150")
        page.keyboard.type("x")
        assert len(drafts.step()["columns"]) == 1
        # A search is not an edit, and the field keeps the focus.
        assert page.evaluate("document.activeElement.dataset.f").startswith("name:")
        search.fill("nothing like this")
        assert i18n.strings(lang)["fieldNoMatch"] in page.inner_text(".tidyList")


def test_open_form_survives_draft_language_and_undo(tmp_path, browser):  # noqa: F811
    project(tmp_path, "    skip: [memo]\n")
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        field(page, "new").click()
        field(page, "form:name").fill("tag")
        field(page, "form:kind").select_option("sql")
        field(page, "form:sql").fill('upper("code")')
        page.locator(".tidyPreview td").filter(has_text="A-001").first.wait_for()
        field(page, "name:qty").fill("수량")
        page.locator("#draftKept").filter(has_text=i18n.strings("en")["draftKept"])
        page.wait_for_timeout(2000)
        page.click("#gear")
        page.click('[data-key="lang"]')
        page.locator("html[lang=ko]").wait_for()
        page.locator(".n").first.wait_for()
        settings(page)
        assert field(page, "form:name").input_value() == "tag"
        assert field(page, "form:sql").input_value() == 'upper("code")'
        assert field(page, "name:qty").input_value() == "수량"
        assert i18n.strings("ko")["tidyNewColumn"] in page.inner_text("#tidy") or (
            i18n.strings("ko")["tidyAdd"] in page.inner_text("#tidy")
        )


def test_large_input_counts_on_request(tmp_path, browser):  # noqa: F811
    project(tmp_path, "    skip: [memo]\n")
    setup = "from icebrewer import step_input; step_input.SMALL=1"
    t = i18n.strings("en")
    with editor(tmp_path, browser, "en", setup) as page:
        settings(page)
        page.click("#tidyEffect button")
        effect(page, "en", 3, 7)
        field(page, "name:qty").fill("quantity")
        # The old number does not stay for the new settings.
        page.locator("#tidyEffect button").filter(has_text=t["tidyCount"]).wait_for()
        assert not page.locator("#tidyEffect.done").count()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_one_of_picks_values_with_counts(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(
        tmp_path,
        "    skip: [memo]\n",
        rows=[ROWS[0], ROWS[1], ROWS[2], ROWS[3], ROWS[3].replace("3,", "4,", 1)],
    )
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        field(page, "new").click()
        field(page, "form:kind").select_option("case")
        field(page, "form:name").fill("picked")
        pick(page, "form:row:0", "code")
        field(page, "form:op:0").select_option("oneof")
        button = field(page, "form:list:0")
        assert t["condPickValues"] in button.inner_text()
        button.press("Enter")
        option = page.locator("#tidy label.sfOption").filter(has_text="C-003")
        assert option.locator("small").inner_text() == "2"
        # The value and its count share one line, as in the Filter step.
        assert option.bounding_box()["height"] < 40
        option.locator("input").check()
        page.locator("#tidy label.sfOption").filter(has_text="A-001").locator(
            "input"
        ).check()
        assert t["condSelected"].format(n=2) in button.inner_text()
        field(page, "form:then:v").fill("yes")
        page.locator("#tidy .tidyPreview td").filter(has_text="yes").first.wait_for()
        # Escape shuts the list and leaves the form.
        field(page, "form:list:0:find").press("Escape")
        assert page.locator("#tidy .sfPop").count() == 0
        assert field(page, "form:list:0").is_visible()
        field(page, "form:apply").click()
        sql = drafts.step()["columns"]["picked"]["sql"]
        assert "IN ('C-003', 'A-001')" in sql
        field(page, "edit:0").click()
        field(page, "form:list:0").click()
        assert page.locator("#tidy label.sfOption input:checked").count() == 2


@pytest.mark.parametrize("wide", [False, True])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_unchecking_a_vanished_column_lets_go_of_it(tmp_path, browser, lang, wide):  # noqa: F811
    t = i18n.strings(lang)
    tidy = "    columns: {gone_col: {type: long}, qty: {type: string}}\n"

    def let_go(folder, press):
        folder.mkdir()
        project(folder, tidy)
        with editor(folder, browser, lang) as page:
            settings(page)
            row = page.locator('.tidyRow[data-from="gone_col"]')
            row.locator(".wrong").wait_for()
            page.locator("#stepBar.need").wait_for()
            if wide:
                field(page, "wide").click()
                page.locator("#tidyDlg[open]").wait_for()
            press(page)
            row.wait_for(state="detached")
            page.locator("#stepBar.need").wait_for(state="hidden")
            if press is uncheck:
                # The focus stays in the list, on the row beside it.
                assert page.evaluate("document.activeElement.dataset.f") == "keep:select"
            if wide:
                field(page, "wide:close").click()
                page.locator("#tidyDlg").wait_for(state="detached")
            effect(page, lang, 3, 8)
            # One step of Undo brings the settings back, and Redo drops them.
            page.evaluate("document.activeElement.blur()")
            page.keyboard.press("ControlOrMeta+z")
            row.locator(".wrong").filter(has_text=t["tidyGone"].format(column="gone_col")).wait_for()
            assert field(page, "keep:gone_col").is_checked()
            assert field(page, "type:gone_col").input_value() == "long"
            page.keyboard.press("ControlOrMeta+Shift+z")
            row.wait_for(state="detached")
            page.click("#stepFinish")
            page.click("#save")
            page.locator("#saveState.clean").wait_for()
        return (folder / "orders.yaml").read_text(encoding="utf-8")

    def uncheck(page):
        field(page, "keep:gone_col").press("Space")

    written = let_go(tmp_path / "unchecked", uncheck)
    assert "gone_col" not in written and "qty" in written
    back = let_go(tmp_path / "back", lambda page: field(page, "back:gone_col").click())
    assert written == back


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_wide_list(tmp_path, browser, lang):  # noqa: F811
    names = [f"{LONG}{i:03}" for i in range(30)]
    project(
        tmp_path,
        "    skip: ['%s']\n" % names[0],
        rows=[",".join(names), ",".join(["1"] * 30)],
    )
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page)
        page.locator("#tidy .tidyRow").nth(29).wait_for()
        narrow = page.locator("#tidy .tidyName").nth(1).bounding_box()["width"]
        field(page, "wide").press("Enter")
        dialog = page.locator("#tidyDlg[open]")
        dialog.wait_for()
        assert dialog.locator(".tidyRow").count() == 30
        name = dialog.locator(".tidyName").nth(1)
        # Beside the panel a name already has the whole line, in both languages.
        assert name.bounding_box()["width"] > 1.2 * narrow
        assert page.evaluate(
            "[...document.querySelectorAll('#tidyDlg,#tidyDlg .tidyList')]"
            ".every(e=>e.scrollWidth-e.clientWidth<=1)"
        )
        name.fill("short")
        keep = dialog.locator(".tidyRow input[type=checkbox]").nth(2)
        keep.click()
        # The step's own shortcuts wait while the dialog is up.
        keep.press("Delete")
        dialog.locator(".tidyRow button:not([disabled])").first.click()
        assert dialog.locator(".tidyRow.left").count() == 1
        page.keyboard.press("Escape")
        page.locator("#tidyDlg").wait_for(state="detached")
        assert page.evaluate("document.activeElement.dataset.f") == "wide"
        assert page.locator("#tidy .tidyName").nth(1).input_value() == "short"
        assert page.locator(".n[data-k=tidy]").count() == 1
        field(page, "wide").click()
        field(page, "wide:close").click()
        page.locator("#tidyDlg").wait_for(state="detached")
        assert len(drafts.step()["skip"]) == 1


def test_overflow_is_shown_before_a_run(tmp_path, browser):  # noqa: F811
    project(
        tmp_path,
        '    columns: {total: {sql: "amount * qty"}}\n',
        rows=[ROWS[0], f"1,{2**62},4,2026-11-30,a,A,B,x"],
    )
    with editor(tmp_path, browser, "ko") as page:
        settings(page)
        page.locator("#tidyEffect").filter(has_text=f"{2**62} * 4").wait_for()
        assert "total 열의 값이 너무 커서" in page.inner_text("#tidyEffect")


def test_a_value_for_empty_cells_keeps_the_column_type(tmp_path, browser):  # noqa: F811
    types = {
        "a": "INT",
        "b": "SMALLINT",
        "c": "REAL",
        "d": "DECIMAL(10,2)",
        "e": "BIGINT",
    }
    casts = ", ".join(f"CAST(x AS {kind}) AS {name}" for name, kind in types.items())
    # Jobs saved before have the plain text.
    plain = {f"plain_{name}": {"sql": f"coalesce({name}, 5)"} for name in types}
    (tmp_path / "orders.csv").write_text("x\n1\n2\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "transform:\n"
        f"  typed: {{from: orders, sql: 'SELECT {casts} FROM orders'}}\n"
        f"  tidy: {{from: typed, columns: {json.dumps(plain)}}}\n"
        "serve:\n  qa.out: {from: tidy, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        settings(page)
        for name in types:
            add_column(
                page,
                f"new_{name}",
                {"kind": "fill", "col": name, "with": "value", "value": "5"},
            )
        columns = drafts.step("tidy")["columns"]
        assert [columns[f"new_{name}"]["sql"] for name in types] == [
            'coalesce("a", CAST(5 AS INT))',
            'coalesce("b", CAST(5 AS SMALLINT))',
            'coalesce("c", CAST(5 AS REAL))',
            'coalesce("d", CAST(\'5\' AS DECIMAL(10,2)))',
            'coalesce("e", 5)',
        ]
        save_and_reopen(page)
        # The old plain text and the new text both open as this form.
        for i in range(len(columns)):
            field(page, f"edit:{i}").click()
            expect(field(page, "form:kind")).to_have_value("fill")
            expect(field(page, "form:value")).to_have_value("5")
            field(page, "form:cancel").click()


MONTH = "CAST(date_trunc('month', \"order_date\") AS DATE)"


@pytest.mark.parametrize("touched", [False, True], ids=["left alone", "clicked into"])
def test_a_column_opened_before_the_columns_becomes_a_form(tmp_path, browser, touched):  # noqa: F811
    project(tmp_path, f"    columns: {json.dumps({'m': {'sql': MONTH}})}\n")
    written = (tmp_path / "orders.yaml").read_text(encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        with late_columns(page) as arrive:
            page.reload()
            page.locator(".n").first.wait_for()
            settings(page)
            saves = []
            page.on("request", lambda r: r.url.endswith("/save") and saves.append(r.url))
            field(page, "edit:0").click()
            expect(field(page, "form:sql")).to_have_value(MONTH)
            # Save in this moment: whatever it writes, the step stays as saved.
            page.click("#save")
            expect(page.get_by_text(i18n.strings("en")["tidyFinishForm"]).first).to_be_visible()
            assert not saves
            assert (tmp_path / "orders.yaml").read_text(encoding="utf-8") == written
            if touched:
                field(page, "form:sql").click()
            arrive()
            expect(page.locator("#tidy [data-f^=name]").first).to_be_visible()
            page.wait_for_load_state("networkidle")
            frames(page)
            if touched:
                expect(field(page, "form:sql")).to_be_focused()
                # End does not move the caret in a box of text on a Mac.
                field(page, "form:sql").evaluate("e => e.setSelectionRange(e.value.length, e.value.length)")
                page.keyboard.type(" ")
                expect(field(page, "form:sql")).to_have_value(MONTH + " ")
            else:
                expect(field(page, "form:kind")).to_have_value("date")
                expect(field(page, "form:part")).to_have_value("yearMonth")
                expect(field(page, "form:name")).to_be_focused()
    assert (tmp_path / "orders.yaml").read_text(encoding="utf-8") == written


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_wide_list_keeps_focus_when_its_row_goes(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "    columns: {amount: {from: amount, type: long}}\n")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        page.locator("#tidy .tidyRow").nth(7).wait_for()
        field(page, "wide").press("Enter")
        dialog = page.locator("#tidyDlg[open]")
        dialog.locator('[data-f="name:order_id"]').focus()
        # The columns cannot be read again, so only the changed one stays.
        for path in ("step", "step_input", "schema"):
            page.route("**/" + path, lambda route: route.abort())
        page.evaluate("dispatchEvent(new Event('focus'))")
        dialog.locator('[data-f="name:order_id"]').wait_for(state="detached")
        frames(page)
        assert page.evaluate("document.activeElement.dataset.f") == "wide:close"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_kept_search_also_holds_for_columns_which_arrive(tmp_path, browser, lang):  # noqa: F811
    names = [f"col{i}" for i in range(14)]

    def write(heads):
        text = ",".join(heads) + "\n" + ",".join("1" for _ in heads) + "\n"
        (tmp_path / "orders.csv").write_text(text, encoding="utf-8")

    project(tmp_path, tidy="    columns: {col0: {type: string}}\n")
    write(names)
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        field(page, "search").fill("col13")
        shown = page.locator("#tidy .tidyRow:visible")
        assert shown.count() == 1
        write(["col0", "other", *names[2:]])
        page.evaluate("dispatchEvent(new Event('focus'))")
        page.locator("#tidy .tidyRow[data-from=other]").wait_for(state="attached")
        assert shown.evaluate_all("rows => rows.map(r => r.dataset.from)") == ["col13"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_kept_search_follows_a_name_which_undo_puts_back(tmp_path, browser, lang):  # noqa: F811
    names = [f"col{i}" for i in range(14)]
    project(tmp_path, tidy="    columns: {col0: {type: string}}\n")
    text = ",".join(names) + "\n" + ",".join("1" for _ in names) + "\n"
    (tmp_path / "orders.csv").write_text(text, encoding="utf-8")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        field(page, "name:col2").fill("town")
        field(page, "search").fill("town")
        shown = page.locator("#tidy .tidyRow:visible")
        assert shown.count() == 1
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press("ControlOrMeta+z")
        assert shown.count() == 0
        page.keyboard.press("ControlOrMeta+Shift+z")
        assert shown.count() == 1


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_press_after_going_back_to_a_taken_name_is_not_lost(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, tidy="    columns: {amount: {type: string}}\n")
    (tmp_path / "orders.csv").write_text(
        "order_id,amount,city,day\n1,5,Seoul,2026-01-01\n", encoding="utf-8"
    )
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        page.locator("#tidyEffect.done").wait_for()
        name = field(page, "name:amount")
        name.fill("order_id")
        page.locator("#tidyEffect:not(.done)").wait_for()
        # Left and entered again: leaving it from here marks it as unfinished.
        name.press("Tab")
        name.focus()
        keep = field(page, "keep:day")
        keep.evaluate("e => e.scrollIntoView({block: 'center'})")
        box = keep.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        # The panel is drawn for the box which was left while the button is down.
        page.locator("#tidy .frameHint", has_text="amount").wait_for(state="attached")
        page.mouse.up()
        expect(keep).not_to_be_checked()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_click_after_typing_a_taken_name_is_not_lost(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, tidy="    columns: {amount: {type: string}}\n")
    (tmp_path / "orders.csv").write_text(
        "order_id,amount,city,day\n1,5,Seoul,2026-01-01\n", encoding="utf-8"
    )
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        # The panel has its columns and its count: nothing more draws it by itself.
        page.locator("#tidyEffect.done").wait_for()
        field(page, "name:amount").fill("order_id")
        page.locator("#tidyEffect:not(.done)").wait_for()
        keep = field(page, "keep:day")
        keep.click()
        assert not keep.is_checked()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_typing_before_the_focus_settled_loses_no_click(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, tidy="    columns: {amount: {type: string}}\n")
    (tmp_path / "orders.csv").write_text(
        "order_id,amount,city,day\n1,5,Seoul,2026-01-01\n", encoding="utf-8"
    )
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        page.locator("#tidyEffect.done").wait_for()
        # On a slow page the typing comes before what waits for the focus to settle.
        # In one task it always does.
        field(page, "name:amount").evaluate(
            """box => {
              box.focus();
              const value = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");
              value.set.call(box, "order_id");
              box.dispatchEvent(new Event("input", { bubbles: true }));
            }"""
        )
        page.locator("#tidyEffect:not(.done)").wait_for()
        keep = field(page, "keep:day")
        keep.click()
        assert not keep.is_checked()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_finish_waits_while_a_value_cannot_be_converted(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "    columns:\n      quantity: {from: qty}\n")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        field(page, "type:code").select_option("long")
        # Pressed before the answer about the new type is back.
        page.click("#stepFinish")
        page.locator('.tidyRow[data-from="code"] .wrong').wait_for()
        page.wait_for_timeout(1000)
        assert page.locator("#tidy").is_visible()
        field(page, "type:code").select_option("")
        page.click("#stepFinish")
        page.locator("#stepBar").wait_for(state="hidden")
