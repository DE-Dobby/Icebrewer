"""A day partly loaded, a file with a header only, a run which waits to be
tried again and a run of all jobs seen from a second page."""

# The browser fixture is imported, so each test which asks for it "redefines" it.
# ruff: noqa: F811

import threading
import time
from contextlib import suppress

import pytest

from editor_core import LANGS, browser, editor, until  # noqa: F401
from icebrewer import chains, i18n, jobs, retry, turns
from test_range_web import day, write_day


def address(page):
    return page.url.split("?")[0].rstrip("/")


@pytest.mark.parametrize("lang", LANGS)
def test_a_day_with_one_table_in_is_partly_loaded(tmp_path, browser, lang):
    for ago in (2, 1):
        write_day(tmp_path, ago)
    file = tmp_path / "orders.yaml"
    file.write_text(
        "run_date: {days_ago: 1, timezone: Asia/Seoul}\n"
        "collect:\n  orders: orders_{run_date}.csv\n"
        "serve:\n  shop.all: {from: orders, mode: replace_date, date_column: order_date}\n"
        "  shop.one:\n    from: orders\n    mode: replace_date\n    date_column: order_date\n"
        "    check: {unique: order_date}\n"
    )
    jobs.apply(tmp_path, file, validate=False)
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        page.goto(address(page) + "?job=orders")
        page.click("#go")
        page.click("#rgToggle")
        page.fill("#rdRunDate", day(2))
        page.fill("#rgLast", day(1))
        page.click("#rdRun .rdGo:has-text('2')")
        row = page.locator('#range tbody tr[data-status="failed"]')
        row.wait_for(timeout=90000)
        said = row.inner_text()
        assert words["partialRun"] in said and words["failed"] not in said
        assert "shop.all" in said and "shop.one" in said
        assert "shop.all" in page.locator("#range h3, #range h2").first.inner_text()


@pytest.mark.parametrize("lang", LANGS)
def test_a_file_with_a_header_only_says_so_in_the_list_and_on_the_run(tmp_path, browser, lang):
    (tmp_path / "empty.csv").write_text("id,memo\n")
    file = tmp_path / "empty.yaml"
    file.write_text("collect: {a: empty.csv}\nserve:\n  d.t: {from: a, mode: append}\n")
    jobs.apply(tmp_path, file, validate=False)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, "empty")
    run = jobs.logs(tmp_path, "empty")[0]["run_id"]
    said = i18n.translate_error("CSV header only. Add rows or set types: for id, memo", lang)
    with editor(tmp_path, browser, lang) as page:
        base = address(page)
        page.goto(base + "/jobs")
        page.locator('#items tr[data-id="empty"]').get_by_text(said).wait_for()
        page.goto(base + f"/history?job=empty&run={run}")
        page.get_by_text(said).first.wait_for()


def waiting_run(tmp_path, monkeypatch, start):
    """A run which cannot reach its database and waits to be tried again."""
    monkeypatch.setattr(retry, "MIN_WAIT", 1)
    monkeypatch.setenv("ICEBREWER_SHARED", str(tmp_path / "line"))
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "postgresql://u:p@127.0.0.1:1/shop")
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    (tmp_path / "line").mkdir(mode=0o700)
    file = tmp_path / "away.yaml"
    file.write_text(
        "retry: {times: 1, wait: 600s}\ncollect:\n"
        "  p: {connection: shop, table: public.t}\n"
        "serve:\n  shop.waited: {from: p, mode: overwrite}\n"
    )
    jobs.apply(tmp_path, file, validate=False)

    def work():
        with suppress(BaseException):
            start()

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    for _ in range(600):
        if (found := jobs.logs(tmp_path, "away")) and found[0].get("retry"):
            break
        time.sleep(0.1)
    return thread, jobs.logs(tmp_path, "away")[0]["run_id"]


def end(thread):
    for entry in [*turns.look()["running"], *turns.look()["waiting"]]:
        turns.act("stop", entry["id"])
    thread.join(60)


@pytest.mark.parametrize("lang", LANGS)
def test_a_run_which_waits_to_be_tried_again_is_not_over_on_its_page(
    tmp_path, browser, monkeypatch, lang
):
    thread, run = waiting_run(tmp_path, monkeypatch, lambda: jobs.run(tmp_path, "away"))
    words = i18n.strings(lang)
    try:
        with editor(tmp_path, browser, lang) as page:
            page.goto(address(page) + f"/history?job=away&run={run}")
            page.locator("#steps").wait_for()
            for part in ("#steps", ".targets", ".flowCard"):
                said = page.locator(part).inner_text()
                assert words["rtState"] in said, part
                for over in (words["failed"], words["historyKeptRows"], "Step failed"):
                    assert over not in said, (part, over)
            assert not page.locator(".failedRow, .target.no").count()
    finally:
        end(thread)


@pytest.mark.parametrize("lang", LANGS)
def test_another_page_knows_that_all_jobs_are_running(tmp_path, browser, monkeypatch, lang):
    thread, _ = waiting_run(tmp_path, monkeypatch, lambda: chains.run_all(tmp_path))
    words = i18n.strings(lang)
    try:
        with editor(tmp_path, browser, lang) as page:
            page.goto(address(page) + "/jobs")
            page.locator(f"#skipped:text-is('{words['runAllGoing']}')").wait_for()
            assert page.locator("#runAll").is_disabled()
            end(thread)
            page.locator("#runAll:not([disabled])").wait_for()
            assert page.locator("#skipped").inner_text() == ""
    finally:
        end(thread)
