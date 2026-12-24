"""The Tidy columns step in the real editor, against the real engine."""

import pytest

from icebrewer import i18n
from icebrewer.pipeline import compile_graph, parse
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

AREA = '고객 "지역"'
LONG = "아주 긴 이름을 가진 매출 지역 구분 열 " * 4
ROWS = [
    "order_id,amount,qty,order_date,memo,code,Code2,select",
    "1,100,2,2026-11-30,a,A-001,서울,x",
    "2,250,0,2026-12-02,,B-002,,y",
    "3,75,4,2026-12-03,c,C-003,부산,z",
]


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
    page.click('[data-b="cfg"]')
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


def stored(page):
    return page.evaluate("serialize()[sel]")


def saved(tmp_path):
    text = (tmp_path / "orders.yaml").read_text(encoding="utf-8")
    return compile_graph(parse(text))["steps"]


def pick(page, id, name):
    field(page, id).press("Enter")
    search = page.locator(f'#tidy [data-f="{id}:search"]:focus')
    search.fill(name)
    search.press("Enter")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_from_the_menu_by_keyboard_to_saved_yaml(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=paid]").press("+")
        first = page.locator(".mn section").first.locator("button").first
        assert first.get_attribute("data-label") == t["tidyStep"]
        assert t["tidyHelp"] in first.inner_text() + page.inner_text("#menuHint")
        first.press("Enter")
        page.locator("#tidy .tidyRow").first.wait_for()
        key = page.evaluate("sel")
        assert page.evaluate("N[sel].n") == t["tidyStep"]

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
        assert stored(page)["columns"] == {
            "order_id": {"type": "int"},
            "금액 합계": {"from": "amount", "type": "decimal(12,3)"},
        }
        assert stored(page)["skip"] == ["memo"]
        row = page.locator('.tidyRow[data-from="amount"]')
        assert "changed" in row.get_attribute("class")
        assert t["tidyIsChanged"] in row.inner_text()
        card = page.locator(f'.n[data-k="{key}"]').get_attribute("title")
        assert t["tidyRenamed"].format(n=1) in card
        assert t["tidyLeft"].format(n=1) in card

        # One row is put back and undo brings it again.
        field(page, "back:memo").press("Enter")
        assert "skip" not in stored(page)
        field(page, "new").focus()
        page.keyboard.press("ControlOrMeta+z")
        assert stored(page)["skip"] == ["memo"]
        assert not field(page, "keep:memo").is_checked()
        page.keyboard.press("ControlOrMeta+Shift+z")
        assert "skip" not in stored(page)
        field(page, "keep:memo").uncheck()

        # A name used twice, even by case, stops the save in plain words.
        field(page, "name:qty").fill("ORDER_ID")
        page.click("#save")
        assert t["tidyDuplicate"] in page.inner_text("#alert")
        assert "tidy" not in saved(tmp_path)
        field(page, "back:qty").click()
        page.click("#save")
        for _ in range(100):
            if key in saved(tmp_path):
                break
            page.wait_for_timeout(100)
        page.locator("#save:disabled").wait_for()
        step = saved(tmp_path)[key]
        assert step["columns"]["금액 합계"]["from"] == "amount"
        assert step["skip"] == ["memo"]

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


def test_every_form_runs_and_opens_again(tmp_path, browser):  # noqa: F811
    header = 'order_id,amount,qty,order_date,memo,code,"고객 ""지역""",select'
    tidy = "    skip: [memo]\n"
    project(tmp_path, tidy, header=header)
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        page.locator('.tidyRow[data-from="amount"]').wait_for()
        for form in FORMS:
            answer = page.evaluate(
                """async form => {
                    const columns=tidyColumns(sel);
                    const rows=(form.rows||[]).map(r=>({...blankRow(),...r,
                        type:columns.find(c=>c.name===r.col).type}));
                    const full={...tidyBlankForm(form.kind),...form};
                    if(rows.length)full.rows=rows;
                    const made=tidyFormSQL(full,columns);
                    if(!made.sql)return made;
                    const steps=serialize();
                    steps[sel]={...steps[sel],columns:{result:{sql:made.sql}},skip:[]};
                    const data=await tidyAsk(sel,steps);
                    let found=tidyParse(made.sql,columns);
                    if(found?.condition){
                        const types=Object.fromEntries(columns.map(c=>[c.name,c.type]));
                        const read=await editorRead("conditions",{sql:found.condition,types});
                        found=read.rows&&{...tidyBlankForm("case"),match:read.rows.match,
                            rows:read.rows.rows.map(r=>({...r,type:types[r.col],a:r.a??"",b:r.b??""})),
                            then:found.then,else:found.else};
                    }
                    const again=found&&tidyFormSQL(found,columns).sql;
                    return {sql:made.sql,again,kind:found?.kind,error:data.error};
                }""",
                form,
            )
            assert not answer.get("problem"), (form, answer)
            assert not answer.get("error"), (form, answer)
            assert answer["again"] == answer["sql"], (form, answer)
            assert answer["kind"] == form["kind"], (form, answer)

        # Text that a form cannot say exactly is not turned into one.
        for sql in [
            "amount * 1.1 + 1",
            "date_trunc('month', order_date)",
            '"amount" + "qty" -- total',
            '"amount" / "qty"',
            'upper("code")',
            'coalesce("amount", "qty", 0)',
        ]:
            assert page.evaluate("s=>tidyParse(s,tidyColumns(sel))", sql) is None, sql
        # Spacing, keyword case and unquoted lowercase names are the same text.
        assert (
            page.evaluate(
                "s=>tidyParse(s,tidyColumns(sel))?.kind",
                "cast( DATE_TRUNC('month',order_date) as date )",
            )
            == "date"
        )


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
        assert "month" not in stored(page)["columns"]
        page.click("#save")
        assert page.locator("#save").is_disabled() or t["tidyFinishForm"] in (
            page.inner_text("#alert")
        )
        field(page, "form:apply").press("Enter")
        assert stored(page)["columns"]["month"] == {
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
        assert stored(page)["columns"]["spaced"] == {"sql": "amount  +  qty"}
        field(page, "edit:2").click()
        page.locator('#tidy [data-f="form:a:0"]').wait_for()
        assert field(page, "form:a:0").input_value() == "100"
        field(page, "form:apply").click()
        assert stored(page)["columns"]["flag"] == {
            "sql": "CASE WHEN amount >= 100 THEN 1 ELSE 0 END"
        }
        field(page, "edit:2").click()
        field(page, "form:a:0").fill("200")
        field(page, "form:apply").click()
        assert stored(page)["columns"]["flag"] == {
            "sql": 'CASE WHEN "amount" >= 200 THEN 1 ELSE 0 END'
        }
        assert list(stored(page)["columns"]) == ["hand", "spaced", "flag", "month"]
        field(page, "remove:3").click()
        assert "month" not in stored(page)["columns"]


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
        assert stored(page)["columns"]["order_id"] == {"type": "string"}


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_many_long_columns(tmp_path, browser, lang):  # noqa: F811
    names = [f"{LONG}{i:03}" for i in range(200)]
    project(
        tmp_path,
        "    skip: ['%s']\n" % names[0],
        rows=[",".join(names), ",".join(["1"] * 200), ",".join(["2"] * 200)],
    )
    with editor(tmp_path, browser, lang) as page:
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
        assert len(stored(page)["columns"]) == 1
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
        sql = stored(page)["columns"]["picked"]["sql"]
        assert "IN ('C-003', 'A-001')" in sql
        field(page, "edit:0").click()
        field(page, "form:list:0").click()
        assert page.locator("#tidy label.sfOption input:checked").count() == 2


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_wide_list(tmp_path, browser, lang):  # noqa: F811
    names = [f"{LONG}{i:03}" for i in range(30)]
    project(
        tmp_path,
        "    skip: ['%s']\n" % names[0],
        rows=[",".join(names), ",".join(["1"] * 30)],
    )
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        page.locator("#tidy .tidyRow").nth(29).wait_for()
        narrow = page.locator("#tidy .tidyName").nth(1).bounding_box()["width"]
        field(page, "wide").press("Enter")
        dialog = page.locator("#tidyDlg[open]")
        dialog.wait_for()
        assert dialog.locator(".tidyRow").count() == 30
        name = dialog.locator(".tidyName").nth(1)
        # Beside the panel an English name already has the whole line.
        assert name.bounding_box()["width"] > (2 if lang == "ko" else 1.2) * narrow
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
        assert len(stored(page)["skip"]) == 1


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
    project(tmp_path, "    skip: [memo]\n")
    with editor(tmp_path, browser, "en") as page:
        found = page.evaluate(
            """() => ["int32","int16","float","decimal128(10, 2)","int64"].map(type => {
                const columns=[{name:"x",type}];
                const form={...tidyBlankForm("fill"),col:"x",with:"value",value:"5"};
                const made=tidyFormSQL(form,columns).sql;
                // Jobs saved before keep their form and their text.
                return [made,!!tidyParse(made,columns),!!tidyParse("coalesce(x, 5)",columns)];
            })"""
        )
    assert found == [
        ["coalesce(\"x\", CAST(5 AS INT))", True, True],
        ["coalesce(\"x\", CAST(5 AS SMALLINT))", True, True],
        ["coalesce(\"x\", CAST(5 AS REAL))", True, True],
        ["coalesce(\"x\", CAST('5' AS DECIMAL(10,2)))", True, True],
        ["coalesce(\"x\", 5)", True, True],
    ]
