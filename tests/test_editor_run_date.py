"""The run date screens in a real browser."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from icebrewer import i18n, run_date, storage
from editor_core import (  # noqa: F401  (browser is a fixture)
    browser, editor,
)

pytestmark = pytest.mark.usefixtures("one_day")

SEOUL = ZoneInfo("Asia/Seoul")

JOB = """run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  orders: orders.csv
transform:
  step: {from: orders, filter: '"order_date" = $run_date'}
serve:
  shop.daily: {from: step, mode: replace_date, date_column: order_date}
"""


def yesterday():
    return datetime.now(SEOUL).date() - timedelta(1)


def dated_job(tmp_path):
    days = [yesterday() - timedelta(n) for n in range(4)]
    (tmp_path / "orders.csv").write_text(
        "order_id,order_date\n" + "".join(f"{i},{d}\n" for i, d in enumerate(days))
    )
    (tmp_path / "orders.yaml").write_text(JOB)
    return days


def note(page, day):
    asked = lambda r: r.url.endswith("/revision") and str(day) in (r.post_data or "")
    # The answer to this question: an earlier one about the same day can still be on its way.
    with page.expect_request(asked) as request:
        page.fill("#rdRunDate", str(day))
    request.value.response().finished()
    # Until the page has drawn what it read.
    page.evaluate("() => new Promise(done => requestAnimationFrame(() => setTimeout(done)))")
    note = page.locator("#rdRunNote")
    return note.inner_text() if note.is_visible() else ""


def run(page, day):
    page.click("#go")
    page.fill("#rdRunDate", str(day))
    with page.expect_response("**/run") as done:
        page.click("#rdRun .rdGo")
    assert done.value.ok
    page.locator("#go:enabled").wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_loaded_day_is_named_in_the_dialog_and_snapshots(
    tmp_path, browser, lang  # noqa: F811
):
    days = dated_job(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        card = page.locator(".n[data-k=step]").inner_text()
        assert "order_date = " + i18n.strings(lang)["rdName"] in card
        assert "$run_date" not in card
        run(page, days[2])
        page.click("#go")
        weekday = "요일" if lang == "ko" else "day"
        assert page.locator("#rdRun").inner_text().count(weekday)
        assert str(days[2])[5:] in note(page, days[2])
        assert note(page, days[3]) == ""
        page.click("#rdRunCancel")
        page.locator(".n:has-text('shop.daily')").click()
        settings = page.locator("#ins")
        settings.get_by_text(f"{i18n.strings(lang)['rdName']} {days[2]}").first.wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_missing_dated_file_is_named_before_and_after_the_run(
    tmp_path, browser, lang  # noqa: F811
):
    days = dated_job(tmp_path)
    (tmp_path / "orders.yaml").write_text(
        JOB.replace("orders: orders.csv", "orders: orders.csv\n  more: more.csv")
    )
    (tmp_path / "more.csv").write_text("id\n1\n")
    labels = i18n.strings(lang)
    missing = f"more_{days[0]}.csv"
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n:has-text('more.csv')").click()
        page.click('[data-b="cfg"]')
        page.click('#rdPath [data-f="rdInsert"]')
        note = page.locator(".rdMissing")
        note.wait_for()
        assert labels["rdMissing"].format(file=missing) in note.inner_text()
        page.click('#rdPath [data-f="rdUndoPath"]')
        assert page.locator('[data-c="0"]').input_value() == "more.csv"
        for day in days[1:]:
            (tmp_path / f"more_{day}.csv").write_text("id\n1\n")
        page.click('#rdPath [data-f="rdInsert"]')
        note.wait_for()
        assert note.locator("li").all_inner_texts() == [
            f"more_{day}.csv" for day in days[1:4]
        ]
        page.click("#stepFinish")
        page.click("#save")
        page.locator("#save:disabled").wait_for()
        page.click("#go")
        with page.expect_response("**/run"):
            page.click("#rdRun .rdGo")
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        reason = labels["rdNoFile"].format(date=days[0], file=missing)
        page.get_by_text(reason).wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_failed_date_does_not_block_another(tmp_path, browser, lang):  # noqa: F811
    days = dated_job(tmp_path)
    old = days[0] - timedelta(20)
    labels = i18n.strings(lang)
    (tmp_path / "orders.yaml").write_text(
        JOB.replace("orders: orders.csv", "orders: 'orders_{run_date}.csv'")
    )
    (tmp_path / f"orders_{days[0]}.csv").write_text(
        (tmp_path / "orders.csv").read_text()
    )
    with editor(tmp_path, browser, lang) as page:
        card = page.locator(".n[data-k=orders]").inner_text()
        assert f"orders_{labels['rdName']}.csv" in card
        page.click("#go")
        page.fill("#rdRunDate", str(old))
        with page.expect_response("**/run"):
            page.click("#rdRun .rdGo")

        def offered(selector):
            page.click(selector)
            value = page.input_value("#rdRunDate")
            page.click("#rdRunCancel")
            return value

        assert offered("#restartRun") == str(old)
        assert offered("#go") == str(days[0])
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        page.locator("#items .more").click()
        assert offered('#items [data-f="restart"]') == str(old)
        assert offered("#items button.run") == str(days[0])


# Ids 2 and 3 fall on 2024-06-01 in Seoul, 1 and 4 just outside it.
DAY_ROWS = {
    "date": ["2024-05-31", "2024-06-01", "2024-06-01", "2024-06-02"],
    "timestamp": [
        "2024-05-31 23:59:59",
        "2024-06-01 00:00:00",
        "2024-06-01 23:59:59",
        "2024-06-02 00:00:00",
    ],
    "zoned timestamp": [
        "2024-05-31T14:59:59Z",
        "2024-05-31T15:00:00Z",
        "2024-06-01T14:59:59Z",
        "2024-06-01T15:00:00Z",
    ],
}


@pytest.mark.parametrize("kind", DAY_ROWS)
def test_a_filter_made_on_the_screen_keeps_one_seoul_day(
    tmp_path, browser, monkeypatch, kind  # noqa: F811
):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    (tmp_path / "orders.csv").write_text(
        "id,at\n"
        + "".join(f"{i},{v}\n" for i, v in enumerate(DAY_ROWS[kind], 1))
    )
    (tmp_path / "orders.yaml").write_text(
        """run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  orders: orders.csv
transform:
  step: {from: orders, filter: "id > 0"}
serve:
  shop.daily: {from: step, mode: overwrite}
"""
    )
    with editor(tmp_path, browser, "en") as page:
        page.locator(".n[data-k=step]").click()
        page.click('[data-b="cfg"]')
        page.click('[data-f="0:col"]')
        page.click('#conditions [data-name="at"]')
        page.select_option('[data-f="0:op"]', "on")
        page.select_option('[data-f="0:rel"]', "day")
        page.locator("#condCount.done").wait_for()
        page.click("#stepFinish")
        page.click("#save")
        page.locator("#save:disabled").wait_for()
        run(page, "2024-06-01")
        rows = storage.catalog(tmp_path).load_table("shop.daily").scan()
        assert sorted(rows.to_arrow()["id"].to_pylist()) == [2, 3]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_name_to_be_read_is_the_one_the_run_reads(
    tmp_path, browser, lang  # noqa: F811
):
    dated_job(tmp_path)
    # Every code a job may use in a file name.
    path = "more_{run_date:%Y.%y.%m.%d.%j.%b.%B.%a.%A.%G.%V.%u.%U.%%}.csv"
    (tmp_path / "orders.yaml").write_text(
        JOB.replace("orders: orders.csv", f"orders: orders.csv\n  more: '{path}'")
    )
    with run_date.bound(
        {"days_ago": 1, "timezone": "Asia/Seoul"}, yesterday()
    ):
        read = run_date.fill_path(path)
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n:has-text('more_')").click()
        page.click('[data-b="cfg"]')
        page.get_by_text(f"{i18n.strings(lang)['rdWillRead']} {read}").wait_for()


def test_the_date_goes_before_the_whole_ending_of_a_compressed_file(
    tmp_path, browser  # noqa: F811
):
    dated_job(tmp_path)
    endings = [".csv"] + [f".csv.{c}" for c in ("gz", "zst", "bz2", "xz")]
    endings += [ending.upper() for ending in endings] + [".Jsonl.Zst"]
    with editor(tmp_path, browser, "en") as page:
        page.locator(".n[data-k=orders]").click()
        page.click('[data-b="cfg"]')
        field = page.locator('#ins [data-c="0"]')
        written = []
        for ending in endings:
            field.fill("data/x" + ending)
            page.click('#rdPath [data-f="rdInsert"]')
            written.append(field.input_value())
    assert written == ["data/x_{run_date}" + ending for ending in endings]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_name_the_server_refuses_stays_as_typed(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    days = dated_job(tmp_path)
    (tmp_path / "orders.yaml").write_text(JOB.replace("orders.csv", '"orders_{run_date}.csv"'))
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=orders]").click()
        page.click('[data-b="cfg"]')
        name = page.locator("#rdPath > .rdHint b")  # not the warning that no such file is there
        expect(name).to_have_text(f"orders_{days[0]}.csv")
        page.route("**/dated_file", lambda route: route.fulfill(json={"error": "no"}))
        page.fill('#ins [data-c="0"]', "other_{run_date}.csv")
        expect(name).to_have_text("other_{run_date}.csv")
