"""Ranges of dates and waiting runs on the pages, in a real browser."""

import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from icebrewer import i18n, jobs, storage
from editor_core import (  # noqa: F401  (browser is a fixture)
    browser, editor, until,
)

pytestmark = pytest.mark.usefixtures("one_day")
# Each day of a range runs in a process of its own, which alone takes seconds to
# start and over ten on a busy machine. A wait for several days allows for that.
DAYS_WAIT = 150_000

JOB = """run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  orders: orders_{run_date}.csv
serve:
  shop.daily: {from: orders, mode: replace_date, date_column: order_date}
"""
# Each day takes long enough to be seen running.
SLOW = """
import time
from icebrewer import jobs
real = jobs.execute_one
def slow(*args, **kwargs):
    time.sleep(1.5)
    return real(*args, **kwargs)
jobs.execute_one = slow
"""


def day(ago):
    return str(datetime.now(ZoneInfo("Asia/Seoul")).date() - timedelta(ago))


def write_day(folder, ago, rows=2):
    value = day(ago)
    (folder / f"orders_{value}.csv").write_text(
        "order_id,order_date\n" + "".join(f"{i},{value}\n" for i in range(rows))
    )


def ranged_job(folder, have=(5, 4, 3, 2, 1)):
    for ago in have:
        write_day(folder, ago, 6 - ago)
    (folder / "orders.yaml").write_text(JOB)


def shot(page, lang, name):
    if folder := os.environ.get("ICEBREWER_SHOTS"):
        page.set_viewport_size({"width": 1280, "height": 800})
        page.screenshot(path=Path(folder) / f"{name}-{lang}.png")


def statuses(page):
    return page.locator("#range tbody tr").evaluate_all(
        "rows => rows.map(row => row.dataset.status)"
    )


def table_rows(folder):
    catalog = storage.catalog(folder)
    rows = catalog.load_table("shop.daily").scan().to_arrow().to_pylist()
    counts = {}
    for row in rows:
        value = str(row["order_date"])
        counts[value] = counts.get(value, 0) + 1
    return counts


def ask_range(page, first, last):
    page.click("#go")
    page.click("#rgToggle")
    page.fill("#rdRunDate", first)
    page.fill("#rgLast", last)


def jobs_page(page):
    page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_range_stops_at_the_failed_day_and_resumes_there(
    tmp_path, browser, lang  # noqa: F811
):
    words = i18n.strings(lang)
    ranged_job(tmp_path, have=(5, 4, 3, 1))
    with editor(tmp_path, browser, lang, SLOW) as page:
        page.click("#go")
        assert page.locator("#rgLast").count() == 0
        assert page.locator("#rdRun .rdGo").inner_text() == words["run"]
        shot(page, lang, "0-start")
        page.click("#rgToggle")
        # One date chosen as both ends is still a range of one day.
        page.locator("#rdRun .rdGo:enabled").wait_for()
        page.fill("#rdRunDate", day(5))
        page.fill("#rgLast", day(1))
        go = page.locator("#rdRun .rdGo")
        page.locator(f"#rdRun .rdGo:text-is('{words['rgGo'].format(count=5)}')").wait_for()
        shot(page, lang, "1-choose")
        go.click()
        page.locator("#range[open] tbody tr[data-status=running]").wait_for()
        shot(page, lang, "2-running")
        assert page.locator("#go").is_disabled()
        page.locator("#range #rgResume").wait_for(timeout=DAYS_WAIT)
        assert statuses(page) == ["success", "success", "success", "failed", "notrun"]
        shot(page, lang, "3-failed")
        assert table_rows(tmp_path) == {day(5): 1, day(4): 2, day(3): 3}

        # Closed, it is one press away, and again after a reload.
        page.click("#rgClose")
        page.click("#rgShow")
        page.locator("#range[open]").wait_for()
        page.click("#rgClose")
        page.reload()
        page.click("#rgShow")
        page.locator("#range #rgResume").wait_for()

        write_day(tmp_path, 2, 4)
        again_from = page.locator(f"#range tr[data-date='{day(2)}'] .rgDate b").inner_text()
        page.locator("#rgResume").dblclick()
        # The days which had run are passed over, and the head counts from there.
        going = words["rgRunning"].format(first=again_from, total=2)
        page.locator(f"#rgHead:text-is('{going}')").wait_for(timeout=DAYS_WAIT)
        done = page.locator(f"#rgHead:text-is('{words['rgDone'].format(total=2)}')")
        done.wait_for(timeout=DAYS_WAIT)
        assert statuses(page) == ["skipped"] * 3 + ["success"] * 2
        # The time of a day is the one which the history shows for its run.
        for run in jobs.logs(tmp_path, "orders"):
            if run["status"] == "success" and run["run_date"] in (day(2), day(1)):
                shown = page.locator(f"#range tr[data-date='{run['run_date']}'] .rgDetail")
                assert shown.inner_text() == words["rgTook"].format(
                    n=f"{round(run['duration'], 1):g}"
                )
        assert table_rows(tmp_path) == {
            day(5): 1, day(4): 2, day(3): 3, day(2): 4, day(1): 5
        }
        page.click("#rgClose")
        # All done: the question says so and has nothing to run.
        ask_range(page, day(5), day(1))
        page.locator(f"#rdRunNote:text-is('{words['rgNone']}')").wait_for()
        assert page.locator("#rdRun .rdGo").is_disabled()
        page.click("#rgToggle")
        assert page.locator("#rgLast").count() == 0
        assert page.locator("#rdRun .rdGo").is_enabled()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_refusals_stand_in_the_question(tmp_path, browser, lang):  # noqa: F811
    ranged_job(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        ask_range(page, day(1), day(3))
        note = page.locator("#rdRunNote")
        first = i18n.translate_error(
            f"The first day {day(1)} is after the last day {day(3)}", lang
        )
        page.locator(f"#rdRunNote:text-is('{first}')").wait_for()
        assert page.locator("#rdRun .rdGo").is_disabled()
        page.fill("#rdRunDate", day(120))
        page.fill("#rgLast", day(1))
        until(page, lambda: "92" in note.inner_text())
        assert page.locator("#rdRun .rdGo").is_disabled()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_jobs_list_runs_a_range_and_shows_it_again(
    tmp_path, browser, lang  # noqa: F811
):
    ranged_job(tmp_path)
    with editor(tmp_path, browser, lang, SLOW) as page:
        jobs_page(page)
        page.locator("[data-op=run-file]").first.click()
        page.click("#rgToggle")
        page.fill("#rdRunDate", day(3))
        page.fill("#rgLast", day(1))
        page.locator("#rdRun .rdGo:enabled").wait_for()
        page.locator("#rdRun .rdGo").click()
        page.locator("#range[open] tbody tr[data-status=running]").wait_for()
        page.click("#rgClose")
        page.locator(".rangeLink").click()
        page.locator("#range[open]").wait_for()
        page.reload()
        page.locator(".rangeLink").click()
        page.click("#rgStop")
        page.locator("#rgStop:disabled, #rgResume").first.wait_for()
        # The day which runs is finished first.
        page.locator("#rgResume").wait_for(timeout=DAYS_WAIT)
        assert statuses(page)[-1] == "notrun"
        page.click("#rgResume")
        last = page.locator("#range tbody tr:last-child[data-status=success]")
        last.wait_for(timeout=DAYS_WAIT)
    assert table_rows(tmp_path) == {day(3): 3, day(2): 4, day(1): 5}


# A database which never answers: the port is closed.
WAITING = """run_date: {days_ago: 1, timezone: Asia/Seoul}
retry: {times: 3, wait: 5m}
collect:
  orders: {connection: shop, query: "select * from orders where day = $run_date"}
serve:
  shop.daily: {from: orders, mode: overwrite}
"""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_waiting_run_is_said_and_can_be_stopped(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    words = i18n.strings(lang)
    monkeypatch.setenv(
        "ICEBREWER_CONNECTION_SHOP", "postgresql://reader:x@127.0.0.1:1/shop"
    )
    (tmp_path / "orders.yaml").write_text(WAITING)
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.click("#rdRun .rdGo")
        page.locator("#live #retryStop").wait_for()
        page.locator(f"#st:has-text('{words['rtState']}')").wait_for()
        shot(page, lang, "4-waiting-editor")
        other = page.context.new_page()
        other.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        # It waits in the line, with why and when, and Cancel ends the trying.
        row = other.locator("#items tr[data-state=waiting]")
        row.locator("[data-line=cancel]").wait_for()
        assert row.locator(".sub.bad").inner_text()
        assert row.locator(".jobCell .sub").count() >= 2
        shot(other, lang, "4-waiting")
        row.locator("[data-line=cancel]").click()
        other.locator("#items tr[data-state=failed]").wait_for()
        page.locator("#live").wait_for(state="hidden")
    [found] = jobs.logs(tmp_path, "orders", latest=True)
    assert found["status"] == "failed"


def start_range(page, first, last):
    ask_range(page, first, last)
    page.locator("#rdRun .rdGo:enabled").wait_for()
    page.locator("#rdRun .rdGo").click()


def finished(page, total, lang="en"):
    said = i18n.strings(lang)["rgDone"].format(total=total)
    page.locator(f"#rgHead:text-is('{said}')").wait_for(timeout=DAYS_WAIT)


def test_a_lost_answer_to_the_button_starts_one_range(tmp_path, browser):  # noqa: F811
    ranged_job(tmp_path)
    with editor(tmp_path, browser, "en", SLOW) as page:
        sent = []

        def lose(route):
            sent.append(1)
            route.fetch()  # The server began it.
            route.abort()

        page.route("**/range_start", lose)
        start_range(page, day(3), day(1))
        page.locator("#range[open] tbody tr").first.wait_for()
        finished(page, 3)
        assert len(sent) == 1
    assert [r["status"] for r in jobs.logs(tmp_path, "orders")] == ["success"] * 3


def test_late_and_lost_answers_about_the_days(tmp_path, browser):  # noqa: F811
    ranged_job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        held = []
        page.route("**/range_plan", lambda route: held.append(route))
        ask_range(page, day(5), day(1))
        until(page, lambda: any(day(5) in r.request.post_data and day(1) in r.request.post_data for r in held))
        # Nothing is run from days which nobody counted.
        assert page.locator("#rdRun .rdGo").is_disabled()
        page.fill("#rgLast", day(2))
        until(page, lambda: day(2) in held[-1].request.post_data)
        held[-1].continue_()
        four = i18n.strings("en")["rgGo"].format(count=4)
        page.locator(f"#rdRun .rdGo:text-is('{four}')").wait_for()
        # The answers about other dates come late and change nothing.
        for route in held[:-1]:
            route.continue_()
        page.wait_for_timeout(500)
        assert page.locator("#rdRun .rdGo").inner_text() == four
        lost = []
        page.route(
            "**/range_plan",
            lambda route: route.continue_() if lost else (lost.append(1), route.abort()),
        )
        page.fill("#rgLast", day(1))
        page.locator(
            f"#rdRun .rdGo:text-is('{i18n.strings('en')['rgGo'].format(count=5)}')"
        ).wait_for()
    assert jobs.logs(tmp_path, "orders") == []


def test_a_second_tab_sees_the_range_and_cannot_start_another(
    tmp_path, browser  # noqa: F811
):
    ranged_job(tmp_path)
    with editor(tmp_path, browser, "en", SLOW) as page:
        second = page.context.new_page()
        second.goto(page.url)
        second.locator(".n").first.wait_for()
        ask_range(second, day(2), day(1))
        second.locator("#rdRun .rdGo:enabled").wait_for()
        start_range(page, day(5), day(1))
        page.locator("#range[open] tbody tr").first.wait_for()
        second.locator("#rdRun .rdGo").click()
        said = second.locator("body")
        until(second, lambda: "already" in said.inner_text())
        third = page.context.new_page()
        third.goto(page.url)
        third.locator("#range[open] tbody tr[data-status=running]").wait_for()
        assert third.locator("#go").is_disabled()
        finished(page, 5)
        finished(third, 5)
    assert [r["status"] for r in jobs.logs(tmp_path, "orders")] == ["success"] * 5


def test_unsaved_edits_are_saved_before_the_range_and_undo_is_kept(
    tmp_path, browser  # noqa: F811
):
    ranged_job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.click("#rdChip")
        page.select_option("#rdKind", "0")
        page.click("#rdClose")
        page.locator("#save:enabled").wait_for()
        start_range(page, day(3), day(1))
        finished(page, 3)
        assert "days_ago: 0" in (tmp_path / "orders.yaml").read_text()
        page.click("#rgClose")
        page.locator("#go:enabled").wait_for()
        assert page.locator("#save").is_disabled()


def test_a_refused_save_runs_no_day(tmp_path, browser):  # noqa: F811
    ranged_job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.click("#rdChip")
        page.select_option("#rdKind", "0")
        page.click("#rdClose")
        ask_range(page, day(3), day(1))
        page.locator("#rdRun .rdGo:enabled").wait_for()
        page.route(
            "**/save",
            lambda route: route.fulfill(json={"error": "The save was refused"}),
        )
        page.locator("#rdRun .rdGo").click()
        page.get_by_text("The save was refused").first.wait_for()
        page.wait_for_timeout(1000)
        assert page.locator("#range[open]").count() == 0
    assert jobs.logs(tmp_path, "orders") == []


def test_stop_ends_the_wait_of_a_day_of_a_range(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    monkeypatch.setenv(
        "ICEBREWER_CONNECTION_SHOP", "postgresql://reader:x@127.0.0.1:1/shop"
    )
    (tmp_path / "orders.yaml").write_text(WAITING)
    with editor(tmp_path, browser, "en") as page:
        start_range(page, day(2), day(1))
        page.locator("#range[open] tr[data-status=retrying]").wait_for()
        page.click("#rgStop")
        # Well under the five minutes which the day would wait.
        page.locator("#rgResume").wait_for(timeout=60000)
        # A day which only waited is said as one which never started.
        assert statuses(page) == ["notrun", "notrun"]
    [found] = jobs.logs(tmp_path, "orders")
    assert found["status"] == "failed" and found["resume"]["available"]


def test_try_again_now_ends_the_wait_once(tmp_path, browser, monkeypatch):  # noqa: F811
    words = i18n.strings("en")
    monkeypatch.setenv(
        "ICEBREWER_CONNECTION_SHOP", "postgresql://reader:x@127.0.0.1:1/shop"
    )
    (tmp_path / "orders.yaml").write_text(WAITING)
    with editor(tmp_path, browser, "en") as page:
        start_range(page, day(2), day(1))
        row = page.locator("#range[open] tr[data-status=retrying]")
        row.locator("td", has_text=words["rtSoon"].split("(")[1].format(attempt=1, times=3)).wait_for()
        # The wait is five minutes, so only the button can bring the second attempt.
        page.locator("#rgNow").dblclick()
        row.locator("td", has_text="attempt 2 of 3").wait_for(timeout=60_000)
        assert page.locator("#rgNow").is_enabled()
        shot(page, "en", "5-again")
        page.click("#rgStop")
        # Well under the five minutes which the day would wait.
        page.locator("#rgResume").wait_for(timeout=60000)
    [found] = jobs.logs(tmp_path, "orders")
    assert found["status"] == "failed"


def test_an_ending_comes_with_the_days_as_they_ended(tmp_path, monkeypatch):
    from icebrewer import range_server

    ranges = range_server.Ranges(tmp_path, lambda *args: "why", None)
    running = [{"date": "2026-01-01", "status": "running", "run_id": "r"}]
    item = dict(id="x", job="orders", first="2026-01-01", last="2026-01-01", days=running,
                seconds={}, again=False, status="running", stopping=True, error=None, failed_job=None)
    ranges.items["orders"] = item

    def ends_meanwhile(name, run_id):
        item["days"] = [{"date": "2026-01-01", "status": "failed"}]
        item["status"] = "failed"

    monkeypatch.setattr(ranges, "waiting", ends_meanwhile)
    first = ranges.status("orders", "en")
    assert (first["status"], first["days"][0]["status"]) == ("running", "running")
    second = ranges.status("orders", "en")
    assert (second["status"], second["days"][0]["status"]) == ("failed", "failed")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_finished_days_run_again_when_ticked(tmp_path, browser, lang):  # noqa: F811
    words = i18n.strings(lang)
    ranged_job(tmp_path, have=(3, 2, 1))
    with editor(tmp_path, browser, lang) as page:
        start_range(page, day(3), day(1))
        finished(page, 3, lang)
        page.click("#rgClose")
        ask_range(page, day(3), day(1))
        page.locator(f"#rdRunNote:text-is('{words['rgNone']}')").wait_for()
        page.check("#rgAgain")
        go = page.locator(f"#rdRun .rdGo:text-is('{words['rgGo'].format(count=3)}')")
        go.wait_for()
        assert page.locator("#rdRunCommand").text_content().endswith(" --again")
        shot(page, lang, "6-again")
        (tmp_path / f"orders_{day(2)}.csv").unlink()
        go.click()
        page.locator("#range #rgResume").wait_for(timeout=DAYS_WAIT)
        assert statuses(page) == ["success", "failed", "notrun"]
        write_day(tmp_path, 2, 4)
        page.click("#rgResume")
        # The last day had succeeded before, and runs again as was asked.
        finished(page, 2, lang)
        assert statuses(page) == ["success", "success"]
    ran = [r["run_date"] for r in jobs.logs(tmp_path, "orders") if r["status"] == "success"]
    assert ran.count(day(3)) == ran.count(day(1)) == 2
    assert ran.count(day(2)) == 2


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_head_after_a_stopped_range(tmp_path, browser, lang):  # noqa: F811
    words = i18n.strings(lang)
    ranged_job(tmp_path)
    with editor(tmp_path, browser, lang, SLOW) as page:
        start_range(page, day(3), day(1))
        page.locator("#range[open] tbody tr[data-status=running]").wait_for()
        page.click("#rgStop")
        page.locator("#rgResume").wait_for(timeout=DAYS_WAIT)
        left = page.locator("#range tbody tr[data-status=notrun] .rgDate b").first.inner_text()
        # The first day had not begun to write, so it was not loaded.
        said = words["rgStoppedByYou"].format(date=left) + " "
        said += words["rgLoadedNone"]
        page.click("#rgClose")
        page.locator(f"#st:text-is('{said}')").wait_for()
        assert page.locator("#rgShow").count() == 1
        # A later run of one day is what the head speaks of from then on.
        page.click("#go")
        page.fill("#rdRunDate", day(4))
        page.click("#rdRun .rdGo")
        # The head said "Completed" of the range's last day too: the history says
        # when this run has ended.
        ran = lambda: any(
            r["run_date"] == day(4) and r["status"] == "success"
            for r in jobs.logs(tmp_path, "orders")
        )
        until(page, ran, seconds=DAYS_WAIT // 1000)
        page.locator(f"#st:text-is('{words['success']}')").wait_for(timeout=DAYS_WAIT)
        assert page.locator("#rgShow").count() == 0
        page.reload()
        page.locator(".n").first.wait_for()
        page.wait_for_timeout(1500)
        assert page.locator("#rgShow").count() == 0
