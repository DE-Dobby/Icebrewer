"""The table step in the editor: finder, load types and the columns dialog."""

import pyarrow as pa
import pytest
from test_editor_menus import browser, editor  # noqa: F401 - shared fixture

from icebrewer import i18n, storage
from icebrewer.pipeline import parse

LANGS = ["en", "ko"]
JOB = """# Daily orders job
collect:
  daily: daily.csv
serve:
  # where the rows go
  shop.daily_orders:
    from: daily
    mode: overwrite  # replace each day
"""


def project(tmp_path, job=JOB):
    (tmp_path / "daily.csv").write_text(
        "order_id,order_date,amt,memo\n1,2026-12-18,76781.80,\n2,2026-12-18,1.50,gift\n"
    )
    (tmp_path / "orders.yaml").write_text(job)


def make_table(tmp_path, name, data):
    catalog = storage.catalog(tmp_path)
    catalog.create_namespace_if_not_exists(name.split(".")[0])
    catalog.create_table(name, data.schema).append(data)


def settings(page, key="publish"):
    page.evaluate("key=>selectStep(key,true)", key)


def open_columns(page):
    page.click("#openColumns")
    page.locator("#columnsDlg[open] tr[data-row]").first.wait_for()


def row(page, i, field):
    return page.locator(f"#cdBody tr[data-row='{i}'] [data-f={field}]")


def pick(page, field, name):
    """Choose a key (2) or group (3) column from the list."""
    page.click(f"[data-f=pick{field}]")
    page.locator(f"[data-columns='{field}'] [role=option][data-name='{name}']").click()


def chips(page, field):
    found = page.locator(f"[data-columns='{field}'] [data-chip]")
    return found.evaluate_all("list=>list.map(c=>c.dataset.chip)")


def save(page):
    with page.expect_response("**/save") as response:
        page.click("#save")
    assert "error" not in response.value.json(), response.value.json().get("error")
    page.wait_for_function("()=>!busy")


@pytest.mark.parametrize("lang", LANGS)
def test_new_table_writes_only_changes(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    labels = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        assert page.is_checked("[data-load=overwrite]")
        # Looking at the columns and closing them writes nothing.
        open_columns(page)
        page.click("#cdOk")
        assert page.is_disabled("#save")

        open_columns(page)
        row(page, 2, "name").fill("amount")
        row(page, 2, "kind").select_option("decimal")
        assert row(page, 2, "p").input_value() == "18"
        row(page, 3, "include").uncheck()
        assert "ch" in page.locator("#cdBody tr[data-row='2'] td").nth(2).get_attribute(
            "class"
        )
        page.keyboard.press("Escape")
        count = labels["tbColumnCount"].replace("{count}", "3")
        assert page.inner_text("#openColumns").startswith(count + " · ")
        # Closed with Escape and opened again, the choices are still there.
        open_columns(page)
        assert row(page, 2, "name").input_value() == "amount"
        assert not row(page, 3, "include").is_checked()
        page.click("#cdOk")

        page.check("[data-load=incremental]")
        pick(page, 2, "order_id")
        open_columns(page)
        assert row(page, 0, "required").is_checked()
        page.click("#cdOk")
        page.select_option("[data-part='0']", "order_date")
        page.select_option("[data-grain='0']", "day")
        page.select_option("[data-sort='0']", "order_id")
        page.click("#addSort")
        page.select_option("[data-sort='1']", "amount")
        page.select_option("[data-order='1']", "desc")
        page.select_option("[data-compression]", "snappy")
        offered = page.locator("[data-part='0'] option").all_inner_texts()
        assert "order_date" in offered

        word = f"{labels['tbByKey']} · order_id"
        assert word in page.inner_text("#plans")
        assert word in page.locator(".n.s").inner_text()
        save(page)
        text = (tmp_path / "orders.yaml").read_text()
        for comment in ("# Daily orders job", "# where the rows go", "# replace each"):
            assert comment in text
        assert parse(text)["serve"]["shop.daily_orders"] == {
            "from": "daily",
            "mode": "upsert",
            "key": "order_id",
            "columns": {
                "amount": {"from": "amt", "type": "decimal(18,2)"},
                "order_id": {"required": True},
            },
            "skip": ["memo"],
            "table": {
                "partition": ["day(order_date)"],
                "sort": ["order_id", "amount desc"],
                "compression": "snappy",
            },
        }
        # Saving what was reopened changes nothing.
        page.reload()
        page.locator(".n").first.wait_for()
        settings(page)
        open_columns(page)
        page.click("#cdOk")
        assert page.is_disabled("#save")


@pytest.mark.parametrize("lang", LANGS)
def test_column_choices_survive_undo_reload_and_language(
    tmp_path,
    browser,  # noqa: F811
    lang,
):
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        before = page.evaluate("graphKey()")
        open_columns(page)
        row(page, 2, "name").fill("amount")
        page.click("#cdOk")
        edited = page.evaluate("graphKey()")
        page.locator(".n").first.focus()
        page.keyboard.press("Control+z")
        assert page.evaluate("graphKey()") == before
        page.keyboard.press("Control+Shift+z")
        assert page.evaluate("graphKey()") == edited

        # An unfinished name is kept, blocks Save and survives a reload.
        settings(page)
        open_columns(page)
        row(page, 3, "name").fill("Amount")
        assert page.inner_text("#cdError")
        page.keyboard.press("Escape")
        page.click("#save")
        t = i18n.strings(lang)
        assert page.inner_text("#alert") == t["tbFixColumns"] + " " + t["cannotSaveJob"]
        page.evaluate("flushDraft()")
        page.reload()
        page.wait_for_selector("#discardDraft")
        settings(page)
        open_columns(page)
        assert row(page, 3, "name").input_value() == "Amount"
        assert row(page, 2, "name").input_value() == "amount"
        row(page, 3, "name").fill("note")
        page.click("#cdOk")

        other = "ko" if lang == "en" else "en"
        with page.expect_navigation():
            page.evaluate("commands.lang()")
        page.wait_for_selector("#discardDraft")
        assert page.evaluate("document.documentElement.lang") == other
        assert page.evaluate("Object.keys(serialize().publish.columns)") == [
            "amount",
            "note",
        ]
        settings(page)
        open_columns(page)
        page.click("#cdReset")
        page.click("#cdOk")
        assert page.evaluate("serialize().publish.columns") is None


@pytest.mark.parametrize("lang", LANGS)
def test_finder_keyboard_retry_and_new_table(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    for name in ("practice.customers", "shop.by_grade", "shop.orders"):
        make_table(tmp_path, name, pa.table({"id": [1]}))
    down = tmp_path / "down"
    down.touch()
    setup = f"""
import os
from icebrewer import catalog_browse
real = catalog_browse.bounded
def bounded(fn):
    if os.path.exists({str(down)!r}):
        # Slow to fail, so a stale Retry button would be there to click early.
        import time
        time.sleep(1)
        raise ValueError("no catalog")
    return real(fn)
catalog_browse.bounded = bounded
"""
    with editor(tmp_path, browser, lang, setup) as page:
        details = []
        page.on(
            "request",
            lambda r: r.url.endswith("/table") and details.append(r.post_data_json),
        )
        settings(page)
        page.locator("#tsStatus [data-retry=catalog]").wait_for()
        page.click("#changeTable")
        page.locator("#fdRetry").wait_for()
        down.unlink()
        page.click("#fdRetry")
        page.locator("#fdTables [role=option]").first.wait_for()
        assert page.evaluate("document.activeElement.id") == "fdSearch"
        page.keyboard.type("o")
        page.wait_for_timeout(400)
        # Only the highlighted table is read, not every match.
        assert len(details) <= 2
        page.fill("#fdSearch", "grade")
        page.locator("#fdDetail .fdKv").first.wait_for()
        page.keyboard.press("Enter")
        assert page.evaluate("serialize().publish.table") == "shop.by_grade"
        assert page.evaluate("document.activeElement.id") == "changeTable"

        page.keyboard.press("Enter")
        page.locator("#fdTables [role=option]").first.wait_for()
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        assert page.evaluate("serialize().publish.table") == "shop.orders"

        page.click("#changeTable")
        page.keyboard.type("shop.fresh")
        page.keyboard.press("Enter")
        assert page.evaluate("serialize().publish.table") == "shop.fresh"
        assert page.input_value("#newSchema") == "shop"
        assert page.input_value("#newName") == "fresh"
        # The last schema is offered again for a new step.
        assert page.evaluate("lastSchema()") == "shop"


@pytest.mark.parametrize("lang", LANGS)
def test_existing_table_columns_are_matched(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, JOB.replace("daily_orders", "orders"))
    make_table(
        tmp_path,
        "shop.orders",
        pa.table(
            {
                "order_id": [1],
                "order_date": pa.array([0], pa.date32()),
                "amount": pa.array([None], pa.decimal128(18, 2)),
            }
        ),
    )
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        page.locator("#tsStatus .tsWarn").wait_for()
        assert not page.locator("#tsOptions select").count()
        open_columns(page)
        amount = page.locator("tr[data-column=amount]")
        amount.locator("[data-f=source]").select_option("amt")
        # Numbers go into a number column without a type to tick.
        assert not amount.locator("[data-f=convert]").count()
        page.locator("#cdBody [data-f=leave]").check()
        page.click("#cdOk")
        page.locator("#tsStatus .tsOk").wait_for()
        save(page)
        target = parse((tmp_path / "orders.yaml").read_text())["serve"]["shop.orders"]
        assert target["columns"] == {"amount": {"from": "amt"}}
        assert target["skip"] == ["memo"]
        with page.expect_response("**/run") as response:
            page.click("#go")
        assert "error" not in response.value.json()


@pytest.mark.parametrize("lang", LANGS)
def test_load_types_and_older_jobs(tmp_path, browser, lang):  # noqa: F811
    job = """collect:
  daily: daily.csv
serve:
  shop.daily_orders:
    from: daily
    mode: upsert
    key: [order_id, order_date]
    replace_by: order_date
"""
    project(tmp_path, job)
    labels = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        assert page.is_checked("[data-load=group]")
        page.wait_for_function(
            "text=>document.querySelector('[data-note=group]').textContent===text",
            arg=labels["tbGroupDates"].replace("{column}", "order_date"),
        )
        # Another load type and back keeps the group column.
        page.check("[data-load=overwrite]")
        assert page.evaluate("serialize().publish.replace_by") is None
        page.check("[data-load=incremental]")
        assert page.is_checked("[data-load=group]")
        assert chips(page, 3) == ["order_date"]
        assert page.is_disabled("#save")
        page.check("[data-load=append]")
        word = labels["tbAppendOnly"]
        assert word in page.locator(".n.s").inner_text()
        assert word in page.inner_text("#plans")
        page.click("#onlyNewOn")
        assert page.evaluate("serialize().daily.only_new") is True
        assert not page.locator("#onlyNewOn").count()


@pytest.mark.parametrize("lang", LANGS)
def test_fix_offers_load_types_without_switching(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, JOB.replace("overwrite", "create"))
    make_table(tmp_path, "shop.daily_orders", pa.table({"id": [1]}))
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.click("#repair")
        page.locator("#tsRepair").wait_for()
        assert page.locator("[data-repair]").count() == 4
        assert page.evaluate("serialize().publish.mode") == "create"
        assert page.is_checked("[data-load=create]")
        page.click("[data-repair=overwrite]")
        assert page.evaluate("serialize().publish.mode") == "overwrite"
        assert not page.locator("#tsRepair").count()


@pytest.mark.parametrize("lang", LANGS)
def test_fix_opens_the_failed_column(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, JOB + "    columns:\n      memo: {type: int}\n")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.click("#repair")
        page.locator("#columnsDlg[open] tr[data-row]").first.wait_for()
        page.wait_for_function("()=>document.activeElement.dataset.f==='kind'")
        assert page.evaluate("document.activeElement.value") == "int"
        assert "memo" in page.evaluate(
            "document.activeElement.closest('tr').textContent"
        )


@pytest.mark.parametrize("lang", LANGS)
def test_many_long_columns_keep_actions_visible(tmp_path, browser, lang):  # noqa: F811
    names = [f"a_rather_long_descriptive_column_name_number_{i:02}" for i in range(60)]
    project(tmp_path)
    (tmp_path / "daily.csv").write_text(
        ",".join(names) + "\n" + ",".join(["1"] * 60) + "\n"
    )
    with editor(tmp_path, browser, lang) as page:
        for width, height in ((1440, 900), (1280, 720), (720, 450)):
            page.set_viewport_size({"width": width, "height": height})
            settings(page)
            open_columns(page)
            row(page, 59, "kind").scroll_into_view_if_needed()
            assert page.evaluate(
                """()=>{const b=cdOk.getBoundingClientRect();
                return b.top>=0 && b.bottom<=innerHeight && b.right<=innerWidth &&
                  cdBody.scrollWidth<=cdBody.clientWidth+1}"""
            )
            page.click("#cdOk")


@pytest.mark.parametrize("lang", LANGS)
def test_key_columns_are_chosen_not_typed(tmp_path, browser, lang):  # noqa: F811
    job = """collect:
  daily: daily.csv
serve:
  shop.daily_orders:
    from: daily
    mode: upsert
    key: [order_id, gone]
    columns:
      amount: {from: amt}
"""
    project(tmp_path, job)
    labels = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        assert not page.locator(
            "#tableStep [data-c='2'], #tableStep [data-c='3']"
        ).count()
        # A name the columns do not have stays, marked.
        page.locator("[data-chip=gone].bad").wait_for()
        assert chips(page, 2) == ["order_id", "gone"]
        assert labels["tbUnknownColumn"] in page.inner_text("[data-columns='2']")
        assert page.is_disabled("#save")

        # The list has the names after renaming, with type and example.
        page.focus("[data-f=pick2]")
        page.keyboard.press("Enter")
        options = page.locator("[data-columns='2'] [role=option]")
        offered = options.evaluate_all("list=>list.map(o=>o.dataset.name)")
        assert offered == ["order_date", "amount", "memo"]
        assert "2026-12-18" in options.first.inner_text()
        assert options.first.locator("small").inner_text() == i18n.strings(lang)["typeDate"]
        page.keyboard.type("amo")
        assert options.count() == 1
        page.keyboard.press("Enter")
        assert chips(page, 2) == ["order_id", "gone", "amount"]
        assert page.evaluate("document.activeElement.dataset.f") == "pick2"
        assert page.evaluate("serialize().publish.key") == [
            "order_id",
            "gone",
            "amount",
        ]

        page.click("[data-f='pick2:remove:gone']")
        assert chips(page, 2) == ["order_id", "amount"]
        page.locator(".n").first.focus()
        page.keyboard.press("Control+z")
        assert page.evaluate("serialize().publish.key").count("gone") == 1
        page.keyboard.press("Control+Shift+z")

        settings(page)
        page.check("[data-load=group]")
        pick(page, 3, "amount")
        assert chips(page, 3) == ["amount"]
        # A group column that is no longer a key stays, marked.
        page.click("[data-f='pick2:remove:amount']")
        page.locator("[data-columns='3'] [data-chip=amount].bad").wait_for()
        assert labels["tbNotKey"] in page.inner_text("[data-columns='3']")
        page.click("[data-f='pick3:remove:amount']")
        page.click("[data-f='pick2:remove:order_id']")

        # Saving without a key points at the list.
        page.click("#save")
        assert page.evaluate("document.activeElement.dataset.f") == "pick2"
        assert labels["tbKeyColumns"] in page.inner_text("#alert")
        sizes = page.locator("#tsLoad small").evaluate_all(
            "list=>list.map(e=>parseFloat(getComputedStyle(e).fontSize))"
        )
        assert min(sizes) >= 12


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_name_save_would_refuse_is_refused_in_the_panel(
    tmp_path,
    browser,  # noqa: F811
    lang,
):
    project(tmp_path)
    labels = i18n.strings(lang)
    refused = labels["badTable"]
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        for name in ("bad name!", "2024", "new-table"):
            page.fill("#newName", name)
            page.locator("#tsNameError").filter(has_text=refused).wait_for()
            page.click("#stepFinish")
            assert page.is_visible("#newName")
            assert page.get_attribute("#newName", "aria-invalid") == "true"
        # Save refuses the same name in the same words.
        page.click("#save")
        page.locator("#alert").filter(has_text=refused).wait_for()

        # A letter first, then letters of any language: Save accepts it.
        page.fill("#newName", "a주문_2024")
        page.locator("#tsNameError").wait_for(state="detached")
        page.click("#stepFinish")
        page.locator("#newName").wait_for(state="detached")
        save(page)
    assert "shop.a주문_2024" in (tmp_path / "orders.yaml").read_text(encoding="utf-8")


def test_a_written_type_survives_a_rename(tmp_path, browser):  # noqa: F811
    project(tmp_path, JOB + "    columns:\n      memo: {type: string}\n")
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        open_columns(page)
        row(page, 3, "name").fill("note")
        page.click("#cdOk")
        assert page.evaluate("serialize().publish.columns.note") == {
            "from": "memo",
            "type": "string",
        }


def test_renaming_the_date_column_keeps_it_chosen(tmp_path, browser):  # noqa: F811
    job = JOB.replace("mode: overwrite  # replace each day", "mode: replace_date")
    project(tmp_path, "run_date: {days_ago: 1}\n" + job + "    date_column: order_date\n")
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        open_columns(page)
        row(page, 1, "name").fill("sold_on")
        page.click("#cdOk")
        assert page.input_value("#tsDay") == "sold_on"
        save(page)
        assert "date_column: sold_on" in (tmp_path / "orders.yaml").read_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("exists", [False, True])
def test_a_column_which_stopped_arriving_is_said(tmp_path, browser, lang, exists):  # noqa: F811
    project(tmp_path, JOB + "    columns:\n      money: {from: gone}\n    skip: [lost]\n")
    if exists:
        make_table(tmp_path, "shop.daily_orders", pa.table({"order_id": ["1"]}))
    said = i18n.strings(lang)["tbRunStops"].format(names="gone, lost")
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        page.locator("#tsStatus .tsWarn").get_by_text(said).wait_for()
        assert not page.locator("#tsStatus .tsOk").count()
