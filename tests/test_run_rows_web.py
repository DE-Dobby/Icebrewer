"""The button for the rows of this run, and the two ways a database step is filled."""

import json

import pytest

from editor_core import browser, editor, open_step, until  # noqa: F401
from icebrewer import i18n, jobs
from test_incremental_postgres import connect, postgres  # noqa: F401

JOB = """collect:
  refunds: {connection: shop, table: public.refunds, incremental: updated_at}
serve:
  shop.refunds: {from: refunds, mode: upsert, key: refund_id}
"""

# Everything but the database itself is the server's own.
SOURCE = """
from datetime import datetime
import pyarrow as pa
from icebrewer import database
database.read = lambda step, sample=None, **_: pa.table(dict(
    refund_id=[7001, 7002], updated_at=[datetime(2026, 12, 27, 7, i) for i in (1, 2)]))
"""

FOUND = dict(
    column="updated_at", since="2026-12-27T06:58:00", total=2, more=False,
    columns=[dict(name="refund_id", type="long"), dict(name="updated_at", type="timestamp")],
    rows=[["7001", "2026-12-27 07:01:00"], ["7002", None]],
)


def job(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "postgresql://reader:x@127.0.0.1:1/shop")
    (tmp_path / "orders.yaml").write_text(JOB)


def asked_for(page):
    asked = []
    page.on("request", lambda r: r.url.endswith("/flow") and asked.append(json.loads(r.post_data)))
    return asked


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_rows_are_read_only_when_asked_for(tmp_path, browser, monkeypatch, lang):  # noqa: F811
    job(tmp_path, monkeypatch)
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang, SOURCE) as page:
        asked = asked_for(page)
        open_step(page, "refunds")
        button = page.locator("#runRowsSee")
        button.wait_for()
        assert button.inner_text() == words["runRowsSee"]
        page.wait_for_timeout(800)
        assert asked == [] and not page.locator("#runRowsCount").count()
        button.click()
        count = page.locator("#runRowsCount")
        count.wait_for()
        assert count.inner_text() == words["runRowsAll"].replace("{n}", "2")
        assert page.locator(".runRows th.mark").inner_text().startswith("updated_at")
        assert page.locator(".runRows td.mark").count() == 2
        assert len(asked) == 1 and asked[0]["only"] == "refunds" and asked[0]["read"] == "head"


def test_answers_which_are_late_lost_or_refused(tmp_path, browser, monkeypatch):  # noqa: F811
    job(tmp_path, monkeypatch)
    words = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        held, asked = [], asked_for(page)
        page.route("**/flow", lambda r: held.append(r))
        open_step(page, "refunds")
        button = page.locator("#runRowsSee")
        # A second press while the first is under way asks nothing.
        button.dblclick()
        until(page, lambda: held)
        assert button.is_disabled() and button.inner_text() == words["runRowsReading"]
        assert len(asked) == 1
        held.pop().fulfill(json=dict(error="The database does not answer"))
        page.locator(".runRows .error", has_text="does not answer").wait_for()

        button.click()
        until(page, lambda: held)
        held.pop().abort()
        page.wait_for_function("() => !document.querySelector('#runRowsSee').disabled")
        assert page.locator(".runRows .error").count() == 1

        button.click()
        until(page, lambda: held)
        held.pop().fulfill(json=dict(changed=FOUND))
        page.locator("#runRowsCount").wait_for()
        assert page.inner_text("#runRowsCount") == words["runRowsChanged"].replace("{n}", "2")
        assert not page.locator(".runRows .error").count()

        # An answer for another column is not shown for this one.
        button.click()
        until(page, lambda: held)
        late = held.pop()
        page.select_option("#incColumn", "")
        page.wait_for_selector("#runRowsSee", state="detached")
        late.fulfill(json=dict(changed=FOUND))
        page.wait_for_timeout(500)
        assert not page.locator("#runRowsCount").count()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_one_of_table_and_query_is_marked_as_required(tmp_path, browser, monkeypatch, lang):  # noqa: F811
    job(tmp_path, monkeypatch)
    with editor(tmp_path, browser, lang) as page:
        page.locator(".lb").first.click()
        page.click("[data-t=db]")
        table, query = page.locator('#ins [data-c="1"]'), page.locator('#ins [data-c="2"]')
        marks = lambda box: page.locator(f"#ins label:has([data-c='{box}']) .req").count()
        assert (marks(1), marks(2)) == (1, 0) and query.is_visible()

        table.fill("public.refunds")
        page.locator("#dbQueryOpen").wait_for()
        assert not query.is_visible()
        assert (marks(1), marks(2)) == (1, 0)
        assert query.get_attribute("aria-required") is None

        page.click("#dbQueryOpen")
        assert query.is_visible()
        assert page.evaluate("document.activeElement.dataset.c") == "2"
        table.fill("")
        query.fill("SELECT 1")
        page.wait_for_function("() => !document.querySelector(\"#ins label:has([data-c='1']) .req\")")
        assert (marks(1), marks(2)) == (0, 1)
        assert table.get_attribute("aria-required") is None
        # Emptied while it is written in, the box stays open.
        table.fill("public.refunds")
        query.fill("")
        assert query.is_visible()


def test_the_rows_of_a_real_postgresql(tmp_path, browser, connect):  # noqa: F811
    db = connect()
    db.run("CREATE TABLE shop.asked(id int primary key, updated_at timestamp)")
    for number in (1, 2, 3):
        db.run(f"INSERT INTO shop.asked VALUES ({number}, '2026-03-01 0{number}:00')")
    path = tmp_path / "orders.yaml"
    path.write_text(
        "collect:\n  asked: {connection: shop, table: shop.asked, incremental: updated_at}\n"
        "serve:\n  shop.asked: {from: asked, mode: upsert, key: id}\n"
    )
    jobs.run(tmp_path, path)
    db.run("INSERT INTO shop.asked VALUES (4, '2026-03-01 04:00')")
    words = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "asked")
        page.click("#runRowsSee")
        count = page.locator("#runRowsCount")
        count.wait_for()
        # The newest row of the run before is read again, as a run would.
        assert count.inner_text() == words["runRowsChanged"].replace("{n}", "2")
        assert page.locator(".runRows td.mark").count() == 2
