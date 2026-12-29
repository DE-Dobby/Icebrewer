"""The editor's switch for reading only changed rows, in a real browser and
against a real PostgreSQL."""

# The fixtures are imported, and a test names them as its arguments.
# ruff: noqa: F811

import json
from datetime import datetime, timedelta

import pytest

from icebrewer import i18n, storage

from editor_core import LANGS, browser, card, editor, idle, open_step, until  # noqa: F401
from test_incremental_postgres import connect, postgres  # noqa: F401

START = datetime(2026, 3, 1, 9, 0)
JOB = """collect:
  orders:
    connection: shop
    table: shop.orders
{extra}serve:
  shop.db_orders: {{from: orders, mode: upsert, key: id}}
"""


def source(connect, rows=20):
    db = connect()
    db.run("CREATE TABLE shop.orders(id int primary key, updated_at timestamp)")
    db.run("CREATE TABLE shop.other(code int, changed date)")
    for number in range(rows):
        add(db, number, START + timedelta(minutes=number))
    return db


def add(db, number, at):
    db.run("INSERT INTO shop.orders VALUES (:i, :a)", i=number, a=at)


def job(tmp_path, incremental=False):
    path = tmp_path / "orders.yaml"
    extra = "    incremental: updated_at\n" if incremental else ""
    path.write_text(JOB.format(extra=extra), encoding="utf-8")
    return path


def ids(tmp_path):
    table = storage.catalog(tmp_path).load_table("shop.db_orders")
    return sorted(table.scan().to_arrow()["id"].to_pylist())


def run(page):
    # The run has a process of its own; the answer comes when that has ended.
    with page.expect_response("**/run") as answer:
        page.locator("#go").click()
    assert answer.value.ok
    idle(page)


def columns(page):
    return page.locator("#incColumn option").evaluate_all(
        "all => all.map(o => o.value).filter(Boolean)"
    )


@pytest.mark.parametrize("lang", LANGS)
def test_switch_column_undo_save_reload_and_second_tab(
    tmp_path, browser, connect, lang
):
    source(connect)
    path = job(tmp_path)
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "orders")
        box = page.locator(".incBox")
        assert words["chgSwitch"] in box.inner_text()
        assert not page.locator("#incColumn").count()
        page.locator("#incremental").check()
        page.locator("#incColumn option[value=updated_at]").wait_for(state="attached")
        assert columns(page) == ["id", "updated_at"]
        page.locator("#incColumn").select_option("updated_at")
        assert "updated_at" in page.locator("#incHelp").inner_text()
        # The keyboard's undo is for the job, not for a box which has the focus.
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press("ControlOrMeta+z")
        page.wait_for_function("document.querySelector('#incColumn').value === ''")
        page.keyboard.press("ControlOrMeta+Shift+z")
        page.wait_for_function(
            "document.querySelector('#incColumn').value === 'updated_at'"
        )
        page.locator("#save").click()
        page.locator("#saveState.clean").wait_for()
        assert "incremental: updated_at" in path.read_text(encoding="utf-8")
        page.reload()
        open_step(page, "orders")
        assert page.locator("#incColumn").input_value() == "updated_at"
        other = page.context.new_page()
        other.goto(page.url)
        open_step(other, "orders")
        assert other.locator("#incColumn").input_value() == "updated_at"
        other.close()
        page.locator("#incremental").uncheck()
        page.locator("#save").click()
        page.locator("#saveState.clean").wait_for()
        assert "incremental" not in path.read_text(encoding="utf-8")


def test_a_switch_without_a_column_is_not_saved(tmp_path, browser, connect):
    source(connect)
    path = job(tmp_path)
    before = path.read_bytes()
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "orders")
        page.locator("#incremental").check()
        page.locator("#save").click()
        page.get_by_text("incremental").first.wait_for()
        page.wait_for_timeout(500)
        assert path.read_bytes() == before
        assert page.locator("#incremental").is_checked()


@pytest.mark.parametrize("lang", LANGS)
def test_run_preview_and_two_quick_clicks_on_from_the_start(
    tmp_path, browser, connect, lang
):
    db = source(connect)
    job(tmp_path, incremental=True)
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        run(page)
        until(page, lambda: ids_or_none(tmp_path) == list(range(20)))
        open_step(page, "orders")
        # The database is read once the settings of the step are touched.
        page.locator("#incColumn").focus()
        page.locator("#incUntil").wait_for()
        add(db, 100, START + timedelta(hours=1))
        page.locator("#verify").click()
        # A database is read for the preview only when it is asked for.
        page.locator("#flowAll").click()
        page.locator("#incCounts").wait_for()
        counts = page.locator("#incCounts").inner_text()
        assert words["chgRead"] in counts and words["chgSame"] in counts
        assert ids(tmp_path) == list(range(20))
        page.locator("#closeReport").click()
        # A row older than the mark less the overlap: only a full read finds it.
        add(db, 999, START - timedelta(days=30))
        asked = []
        page.on(
            "request",
            lambda r: (
                asked.append(json.loads(r.post_data))
                if r.url.endswith("/run")
                else None
            ),
        )
        with page.expect_response("**/run"):
            page.locator("#incAgain").dblclick()
        idle(page)
        assert [body.get("from_start") for body in asked] == [True]
        assert ids(tmp_path) == [*range(20), 100, 999]


def ids_or_none(tmp_path):
    try:
        return ids(tmp_path)
    except Exception:  # The table is not there yet.
        return None


def test_late_and_lost_answers(tmp_path, browser, connect):
    source(connect)
    job(tmp_path, incremental=True)
    held = []
    with editor(tmp_path, browser, "en") as page:
        # A lost answer leaves the column of the file in place.
        page.route("**/incremental", lambda route: route.abort())
        open_step(page, "orders")
        with page.expect_event("requestfailed"):
            page.locator("#incColumn").focus()
        page.wait_for_timeout(500)
        assert page.locator("#incColumn").input_value() == "updated_at"
        assert columns(page) == ["updated_at"]
        page.unroute("**/incremental")
        # The answer about the first table comes after the one about the second.
        page.route(
            "**/incremental",
            lambda route: (
                held.append((route, route.fetch())) if not held else route.continue_()
            ),
        )
        table = page.locator("#ins input[data-c='1']")
        page.locator("#incremental").uncheck()
        page.locator("#incremental").check()
        until(page, lambda: held)
        table.fill("shop.other")
        page.locator("#incColumn option[value=changed]").wait_for(state="attached")
        route, answer = held[0]
        route.fulfill(response=answer)
        page.wait_for_timeout(500)
        assert columns(page) == ["code", "changed"]
