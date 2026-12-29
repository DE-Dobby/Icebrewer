"""The settings of the other features of 0.4.0 in the change history: they are
said in words, and a record which is put back brings every one of them."""
# The browser fixture is imported, so each test which asks for it "redefines" it.
# ruff: noqa: F811

import pytest

from editor_core import add_step, browser, editor, until  # noqa: F401
from history_fake import isolate
from icebrewer import budget, i18n, job_history as history, jobs
from test_range_web import day, ranged_job

BEFORE = """name: Daily sales
run_date: {days_ago: 1, timezone: Asia/Seoul}
retry: {times: 2, wait: 5m}
collect:
  refunds: {connection: shop, table: public.refunds, incremental: updated_at, overlap: 30m}
  orders: orders_{run_date}.csv
serve:
  shop.refunds: {from: refunds, mode: upsert, key: id, new_columns: add}
  shop.daily: {from: orders, mode: replace_date, date_column: order_date}
"""
AFTER = (
    BEFORE.replace("days_ago: 1", "days_ago: 2")
    .replace("retry: {times: 2, wait: 5m}\n", "retry: {times: 3, wait: 1h}\n")
    .replace("incremental: updated_at, overlap: 30m", "incremental: id, overlap: 0")
    .replace("new_columns: add", "new_columns: stop")
    .replace("date_column: order_date", "date_column: paid_date")
)


@pytest.fixture
def job(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    file = tmp_path / "orders.yaml"
    for text in (BEFORE, AFTER):
        file.write_text(text)
        history.record(tmp_path)
    return file


def test_every_setting_is_compared_and_comes_back(job):
    root = job.parent
    newest, first = history.listing(root, "orders")["records"]
    found = history.compare(root, "orders", first["id"], newest["id"])
    assert {s["setting"] for s in found["job"]} == {"run_date", "retry"}
    changed = {s["setting"] for c in found["changed"] for s in c["settings"]}
    assert changed == {"incremental", "overlap", "new_columns", "date_column"}
    history.restore(root, ["orders"], first["id"])
    assert job.read_text() == BEFORE


def test_a_registered_job_gets_the_settings_back(tmp_path, job):
    root = job.parent
    jobs.apply(root, job, "orders", validate=False)
    first = history.listing(root, "orders")["records"][-1]
    history.restore(root, ["orders"], first["id"])
    with jobs.database(root) as db:
        assert jobs.definitions(db)["orders"]["version"] == BEFORE


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_comparison_says_the_settings_in_words(tmp_path, browser, job, lang):
    words = i18n.strings(lang)
    failed = []
    with editor(tmp_path, browser, lang) as page:
        page.on("pageerror", lambda error: failed.append(str(error)))
        page.click("#railChanges")
        page.locator(".hsFlow .hsBox").first.wait_for()
        assert words["drawFailed"] not in page.locator(".hsHost").inner_text()
        page.locator(".hsHead button", has_text=words["histRestoreBefore"]).click()
        page.locator(".hsAsk .hsRows").wait_for()
        asked = page.locator(".hsAsk .hsRows").inner_text()
        for key in ("rdName", "histRetryRule", "rdDaysAgo", "rdYesterday"):
            assert words[key].replace("{n}", "2") in asked, key
        for raw in ("run_date", "retry", "days_ago", "[object", "3600"):
            assert raw not in asked, raw
    assert not failed


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_part_of_another_build_does_not_run_and_the_edits_stay(tmp_path, browser, job, lang):
    words = i18n.strings(lang)
    failed = []
    with editor(tmp_path, browser, lang) as page:
        page.on("pageerror", lambda error: failed.append(str(error)))
        page.locator("#railChanges").wait_for()
        page.wait_for_load_state("networkidle")
        add_step(page, "filt", "orders")
        cards = page.locator("#cv .n").count()
        # As a page which was opened before the program was updated.
        page.evaluate("document.querySelector('meta[name=icebrewer-build]').content = 'before'")
        page.click("#railChanges")
        later = page.locator(".hsHost .codeLater")
        until(page, lambda: words["partUpdated"] in later.inner_text())
        assert not later.locator("button").count()
        assert not page.locator(".hsFlow").count()
        page.keyboard.press("Escape")
        page.locator(".hsHost").wait_for(state="detached")
        assert page.locator("#cv .n").count() == cards
        # Reloaded, the page is of this build and has the edit.
        page.on("dialog", lambda dialog: dialog.accept())
        page.reload()
        until(page, lambda: page.locator("#cv .n").count() == cards)
    assert not failed


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_dialogs_of_the_jobs_page_say_that_they_are_slow_or_lost(
    tmp_path, browser, monkeypatch, lang
):
    isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-home"))
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    budget.choose("custom", 4 << 30, 1)
    ranged_job(tmp_path)
    words = i18n.strings(lang)
    failed = []
    with editor(tmp_path, browser, lang) as page:
        page.on("pageerror", lambda error: failed.append(str(error)))
        page.goto(page.url.split("/?")[0].rstrip("/") + "/jobs")
        run = page.locator('[data-op="run-file"]').first
        later = page.locator("#partLater[open]")
        page.route("**/part/jobs-more.js", lambda route: route.abort())
        run.click()
        until(page, lambda: words["codeLoadFailed"] in later.inner_text())
        # Closed, the press is over and the next one asks again.
        later.get_by_role("button", name=words["close"]).click()
        later.wait_for(state="detached")
        # A part which hangs is called slow, and another try asks anew.
        page.unroute("**/part/jobs-more.js")
        held = []
        page.route("**/part/jobs-more.js", held.append)
        run.click()
        until(page, lambda: held and later.count() and words["codeLoadSlow"] in later.inner_text())
        later.get_by_role("button", name=words["codeLoadAgain"]).click()
        until(page, lambda: len(held) == 2)
        held[1].continue_()
        page.locator("#rdRun[open]").wait_for()
        assert not page.locator("#partLater").count()
    assert not failed


def test_history_is_not_open_while_several_days_run(tmp_path, browser, monkeypatch):
    isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    ranged_job(tmp_path, have=(3, 2, 1))
    history.record(tmp_path)
    slow = (
        "import time\nfrom icebrewer import jobs\nreal = jobs.execute_one\n"
        "def slow(*a, **k):\n    time.sleep(3)\n    return real(*a, **k)\n"
        "jobs.execute_one = slow\n"
    )
    with editor(tmp_path, browser, "en", slow) as page:
        page.click("#go")
        page.click("#rgToggle")
        page.fill("#rdRunDate", day(3))
        page.fill("#rgLast", day(1))
        page.locator("#rdRun .rdGo", has_text="3").wait_for()
        # The history is open as the days begin, so it makes way for them.
        page.evaluate("document.querySelector('#rdRun').close()")
        page.click("#railChanges")
        page.locator(".hsHost").wait_for()
        page.click("#go")
        page.click("#rgToggle")
        page.fill("#rdRunDate", day(3))
        page.fill("#rgLast", day(1))
        page.click("#rdRun .rdGo:has-text('3')")
        page.locator(".hsHost").wait_for(state="detached")
        page.locator("#range[open]").wait_for()
        page.click("#rgClose")
        assert page.locator("#railChanges").is_disabled()
        until(page, lambda: page.locator("#railChanges").is_enabled(), 150)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_history_screens_are_fetched_when_first_opened(tmp_path, browser, job, lang):
    words = i18n.strings(lang)
    failed = []
    with editor(tmp_path, browser, lang) as page:
        page.on("pageerror", lambda error: failed.append(str(error)))
        asked = []
        page.on("request", lambda r: "/part/" in r.url and asked.append(r.url))
        page.locator("#railChanges").wait_for()
        page.wait_for_load_state("networkidle")
        assert not asked
        later = page.locator(".hsHost .codeLater")
        # A failure is told, and the history closes from there.
        page.route("**/part/editor-history.js", lambda route: route.abort())
        page.click("#railChanges")
        until(page, lambda: words["codeLoadFailed"] in later.inner_text())
        page.keyboard.press("Escape")
        page.locator(".hsHost").wait_for(state="detached")
        page.click("#railChanges")
        until(page, lambda: words["codeLoadFailed"] in later.inner_text())
        # A slow answer is told too, and another try asks again.
        page.unroute("**/part/editor-history.js")
        held = []
        page.route("**/part/editor-history.js", held.append)
        later.locator("button").click()
        until(page, lambda: held and words["codeLoadSlow"] in later.inner_text())
        later.locator("button").click()
        until(page, lambda: len(held) == 2)
        held[1].continue_()
        page.locator(".hsFlow .hsBox").first.wait_for()
        # The answer of the try which was given up comes late, and changes nothing.
        try:
            held[0].continue_()
        except Exception:
            pass  # The browser has already dropped it.
        page.wait_for_timeout(500)
        assert page.locator(".hsHost").count() == 1
        assert page.locator(".hsFlow .hsBox").count()
        page.click(".hsClose")
        page.click("#railChanges")
        page.locator(".hsFlow .hsBox").first.wait_for()
        assert len(asked) == 4  # Once here, it is not fetched again.
    assert not failed
