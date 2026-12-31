"""The schedules are changed from their tab of the list of jobs, with the form
which the editor has. Nothing here reaches the timers of the computer."""

# ruff: noqa: F811

from pathlib import Path
from urllib.parse import urljoin

import pytest
import yaml
from test_editor_menus import browser, editor  # noqa: F401
from test_schedule_screen import FILE, JOB, cli, held, project

from icebrewer import schedule, schedule_api, schedule_state

APPEND = JOB.replace("shop.out", "shop.log").replace("overwrite", "append")


def tab(page, lang_path="/jobs?tab=schedule"):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(urljoin(page.url, lang_path))
    page.locator(".scTable tbody tr").first.wait_for()


def row(page, job):
    return page.locator(f'.scTable tr[data-job="{job}"]')


def pictures(page, name):
    folder = Path(__file__).resolve().parents[1] / ".trial" / "schedule-edit"
    folder.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(folder / (name + ".png")))


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_row_is_changed_in_place(tmp_path, browser, lang):
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        tab(page)
        pictures(page, "tab-" + lang)
        button = page.locator('[data-f="sched:edit:nightly"]')
        expect(button).to_have_text("수정" if lang == "ko" else "Edit")
        button.click()
        form = page.locator(".scSide")
        form.locator('input[type="time"]').fill("07:30")
        expect(form.locator('[data-f="sched:save"]')).to_be_enabled()
        pictures(page, "form-" + lang)
        form.locator('[data-f="sched:save"]').click()
        expect(form).to_have_count(0)
        expect(row(page, "nightly")).to_contain_text("07:30")
        expect(button).to_be_focused()
        assert held(tmp_path)["jobs"]["nightly"] == {"daily": "07:30"}
        # Every row's buttons stand inside the table, with their words inside.
        assert page.evaluate(FITS)


def test_the_form_answers_a_file_which_changed_meanwhile(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        page.locator('[data-f="sched:edit:nightly"]').click()
        form = page.locator(".scSide")
        form.locator('input[type="time"]').fill("07:30")
        (tmp_path / "icebrewer-schedule.yaml").write_text(FILE.replace('"03:00"', '"05:00"'))
        form.locator('[data-f="sched:save"]').click()
        form.locator('[data-f="sched:useMine"]').click()
        expect(form).to_have_count(0)
        assert held(tmp_path)["jobs"]["nightly"] == {"daily": "07:30"}


def test_the_entry_of_all_jobs_is_changed_and_removed(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "icebrewer-schedule.yaml").write_text('timezone: UTC\nall: {daily: "03:00"}\n')
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        page.locator('[data-f="sched:edit:all"]').click()
        form = page.locator(".scSide")
        form.locator('input[type="time"]').fill("06:15")
        form.locator('[data-f="sched:save"]').click()
        expect(row(page, "all")).to_contain_text("06:15")
        assert held(tmp_path)["all"] == {"daily": "06:15"}
        page.locator('[data-f="sched:edit:all"]').click()
        form.locator('[data-f="sched:remove"]').click()
        page.locator('[data-f="sched:removeYes"]').click()
        expect(row(page, "all")).to_have_count(0)
        expect(page.locator(".scTable td.actions button:focus")).to_have_count(1)
        assert "all" not in held(tmp_path)


def test_a_job_without_a_schedule_is_a_row_and_gets_one(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "second.yaml").write_text(JOB.replace("shop.out", "shop.two"))
    cli(tmp_path, "apply", "second.yaml")
    (tmp_path / "unrun.yaml").write_text(JOB.replace("shop.out", "shop.three"))
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        expect(row(page, "second")).to_contain_text("예약 없음")
        expect(row(page, "second").get_by_role("switch")).to_have_count(0)
        form = page.locator(".scSide")
        row(page, "unrun").get_by_role("button", name="예약 추가").click()
        expect(form).to_contain_text("한 번 실행하면 예약할 수 있어요")
        expect(form.locator('[data-f="sched:save"]')).to_have_count(0)
        pictures(page, "add-cannot-ko")
        row(page, "second").get_by_role("button", name="예약 추가").click()
        form.locator('input[type="time"]').fill("08:00")
        form.locator('[data-f="sched:save"]').click()
        expect(row(page, "second")).to_contain_text("08:00")
        expect(page.locator('[data-f="sched:edit:second"]')).to_be_focused()
        expect(form).to_have_count(0)


def test_the_panel_narrows_the_table_and_escape_closes_it(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        columns = page.locator(".scTable thead th")
        expect(columns).to_contain_text(["상태", "작업", "적재 테이블", "예약", "다음 실행", "최근 예약 실행", "켜기", "동작"])
        page.locator('[data-f="sched:edit:nightly"]').click()
        expect(columns).to_have_text(["상태", "작업", "예약", "다음 실행", "켜기", "동작"])
        side = page.locator(".scSide")
        expect(side.locator("h2")).to_have_text("nightly")
        expect(side.locator(".scOf")).to_have_text("shop.out")
        expect(side.locator('[data-f="sched:open"]')).to_have_attribute("href", "/?job=nightly")
        expect(side.locator('[data-f="sched:run:nightly"]')).to_have_text("지금 실행")
        # The page stays usable: nothing of the table is under the panel.
        assert page.evaluate(
            "() => document.querySelector('.scTable').getBoundingClientRect().right"
            " <= document.querySelector('.scSide').getBoundingClientRect().left"
        )
        page.locator('[data-f="sched:switch:nightly"]').focus()
        page.keyboard.press("Escape")
        expect(side).to_have_count(0)
        expect(page.locator('[data-f="sched:edit:nightly"]')).to_be_focused()
        expect(columns).to_have_count(8)


def test_a_change_which_is_not_saved_is_asked_about(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "second.yaml").write_text(JOB.replace("shop.out", "shop.two"))
    cli(tmp_path, "apply", "second.yaml")
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        side = page.locator(".scSide")
        dialog = page.locator("dialog[open]")
        page.locator('[data-f="sched:edit:nightly"]').click()
        side.locator('input[type="time"]').fill("07:30")
        # Another row, closing, and leaving the page each ask.
        page.locator('[data-f="sched:edit:second"]').click()
        expect(dialog).to_contain_text("저장하지 않은 변경")
        pictures(page, "unsaved-ko")
        dialog.locator('[data-f="sched:keep"]').click()
        expect(side.locator('input[type="time"]')).to_have_value("07:30")
        row(page, "nightly").get_by_role("link", name="nightly").click()
        dialog.locator('[data-f="sched:keep"]').click()
        assert "tab=schedule" in page.url
        side.locator('[data-f="sched:close"]').click()
        dialog.locator('[data-f="sched:discard"]').click()
        expect(side).to_have_count(0)
        assert held(tmp_path)["jobs"]["nightly"] == {"daily": "03:00"}
        # Nothing changed, nothing asked.
        page.locator('[data-f="sched:edit:nightly"]').click()
        side.locator('input[type="time"]').wait_for()
        page.locator('[data-f="sched:edit:second"]').click()
        expect(side.locator("h2")).to_have_text("second")
        expect(dialog).to_have_count(0)


def test_days_of_the_week(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        side = page.locator(".scSide")
        save = side.locator('[data-f="sched:save"]')

        def choose(*days):
            page.locator('[data-f="sched:edit:nightly"]').click()
            side.locator('[data-f="sched:weekdays"]').click()
            for day in range(7):
                button = side.locator(f'[data-f="sched:day:{day}"]')
                if (button.get_attribute("aria-pressed") == "true") != (day in days):
                    button.click()

        def saved(expected, words):
            save.click()
            expect(side).to_have_count(0)
            assert held(tmp_path)["jobs"]["nightly"] == expected
            expect(row(page, "nightly")).to_contain_text(words)

        choose()
        expect(side).to_contain_text("요일을 하나 이상 골라 주세요")
        expect(save).to_be_disabled()
        side.locator('[data-f="sched:weekend"]').click()
        expect(save).to_be_enabled()
        side.locator('[data-f="sched:close"]').click()
        page.locator('[data-f="sched:discard"]').click()
        choose(1, 3, 5)
        pictures(page, "days-ko")
        saved({"cron": "0 3 * * 1,3,5"}, "월·수·금 03:00")
        # Read back as the days it is.
        page.locator('[data-f="sched:edit:nightly"]').click()
        expect(side.locator('[data-f="sched:weekdays"]')).to_have_attribute("aria-pressed", "true")
        expect(side.get_by_role("button", name="수요일")).to_have_attribute("aria-pressed", "true")
        expect(save).to_be_disabled()
        side.locator('[data-f="sched:close"]').click()
        choose(1, 2, 3, 4, 5)
        saved({"weekdays": "03:00"}, "평일 03:00")
        choose(0, 1, 2, 3, 4, 5, 6)
        saved({"daily": "03:00"}, "매일 03:00")
        # The editor has the same form, and says the days the same way.
        choose(2, 4)
        saved({"cron": "0 3 * * 2,4"}, "화·목 03:00")
        page.goto(urljoin(page.url, "/?job=nightly"))
        expect(page.locator("#railSchedule")).to_have_attribute("title", "화·목 03:00")
        page.locator("#railSchedule").click()
        expect(page.locator('.scPanel [data-f="sched:day:2"]')).to_have_attribute("aria-pressed", "true")
        page.goto(urljoin(page.url, "/jobs"))
        expect(page.locator("#jobs")).to_contain_text("화·목 03:00")


def test_the_last_scheduled_runs_of_a_job(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    cli(tmp_path, "run", "nightly", "--run-id", "sched-nightly-20261228T1800Z")
    cli(tmp_path, "run", "nightly", "--run-id", "by-hand")
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        page.locator('[data-f="sched:edit:nightly"]').click()
        runs = page.locator(".scRuns li")
        expect(runs).to_have_count(1)
        expect(runs).to_contain_text("성공 · ")


def test_the_time_of_table_care_is_changed(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "icebrewer-schedule.yaml").write_text(FILE + 'maintain: {daily: "04:00", keep_days: 9}\n')
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        button = page.locator('[data-f="sched:careTime"]')
        button.click()
        page.locator(".scCareForm input").fill("05:45")
        pictures(page, "care-ko")
        page.locator('[data-f="sched:careSave"]').click()
        expect(button).to_have_text("매일 05:45 ▾")
        expect(button).to_be_focused()
        assert held(tmp_path)["maintain"] == {"daily": "05:45", "keep_days": 9}
        page.get_by_role("switch", name="테이블 정리").click()
        expect(button).to_have_count(0)
        assert "maintain" not in held(tmp_path)


def test_table_care_sends_the_first_time_zone(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "icebrewer-schedule.yaml").write_text('jobs:\n  nightly: {every: "30m"}\n')
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        switch = page.get_by_role("switch", name="테이블 정리")
        switch.click()
        expect(switch).to_be_checked()
        assert held(tmp_path)["maintain"] and held(tmp_path)["timezone"]


def test_table_care_offered_in_the_panel_sends_the_first_time_zone(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "icebrewer-schedule.yaml").write_text('jobs:\n  nightly: {every: "30m"}\n')
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        page.locator('[data-f="sched:edit:nightly"]').click()
        care = page.locator('.scSide [data-f="sched:care"]')
        care.click()
        expect(care).to_have_count(0)
        assert held(tmp_path)["maintain"] and held(tmp_path)["timezone"]


@pytest.mark.parametrize("answer", ["refused", "failed"])
def test_every_switch_of_the_tab_says_why_it_did_not_save(tmp_path, browser, answer):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "icebrewer-schedule.yaml").write_text(FILE + 'maintain: {daily: "04:00"}\n')
    why = "no room on the disk"
    body = {"saved": False, "problems": [{"line": 1, "text": why}]} if answer == "refused" else {"error": why}
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        page.route("**/schedule_save", lambda route: route.fulfill(json=body))
        page.route("**/schedule_pause", lambda route: route.fulfill(json={"error": why}))
        said = page.locator(".scFail")

        def refused(press):
            page.reload()
            page.locator(".scTable tbody tr").first.wait_for()
            press()
            expect(said).to_have_text(why)

        refused(lambda: page.get_by_role("switch", name="테이블 정리").click())

        def time():
            page.locator('[data-f="sched:careTime"]').click()
            page.locator(".scCareForm input").fill("05:45")
            page.locator('[data-f="sched:careSave"]').click()

        refused(time)
        refused(lambda: page.locator('[data-f="sched:switch:nightly"]').click())
        # The list is still drawn: the answer of a save is not taken for it.
        expect(row(page, "nightly")).to_be_visible()


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_next_runs_show_while_nothing_is_on_and_follow_the_form(tmp_path, browser, lang):
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        tab(page)
        page.locator('[data-f="sched:edit:nightly"]').click()
        form = page.locator(".scSide")
        times = form.locator(".scTimes").first
        expect(times).to_contain_text("03:00")
        expect(form).to_contain_text("켜면 이 시각에" if lang == "ko" else "until it is on")
        form.locator('input[type="time"]').fill("07:30")
        expect(times).to_contain_text("07:30")
        pictures(page, "off-next-" + lang)


def test_escape_and_reload_ask_about_a_changed_form(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        page.locator('[data-f="sched:edit:nightly"]').click()
        field = page.locator('.scSide input[type="time"]')
        field.fill("07:30")
        keep = page.locator('[data-f="sched:keep"]')
        for start in (field, page.locator(".scSide h2"), page.locator(".scTable thead")):
            start.click()
            page.keyboard.press("Escape")
            expect(keep).to_be_visible()
            keep.click()
            expect(keep).to_have_count(0)
        asked = []
        page.on("dialog", lambda d: (asked.append(d.type), d.dismiss()))
        page.evaluate("setTimeout(() => location.reload())")
        page.wait_for_timeout(700)
        assert asked == ["beforeunload"]
        expect(field).to_have_value("07:30")


def test_removing_asks_once_and_names_the_job(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        page.locator('[data-f="sched:edit:nightly"]').click()
        page.locator('.scSide [data-f="sched:remove"]').click()
        box = page.locator(".scDialog")
        expect(box).to_contain_text("nightly")
        pictures(page, "remove-ko")
        page.keyboard.press("Escape")
        expect(box).to_have_count(0)
        expect(page.locator(".scSide")).to_be_visible()
        assert "nightly" in held(tmp_path)["jobs"]


def test_all_jobs_do_not_read_as_never_run(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "icebrewer-schedule.yaml").write_text('timezone: "Asia/Seoul"\nall: {daily: "03:00"}\n')
    cli(tmp_path, "run", "nightly")
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        expect(row(page, "all")).to_be_visible()
        page.wait_for_timeout(1500)
        expect(row(page, "all")).not_to_contain_text("실행 전")


def test_the_name_of_a_job_opens_it(tmp_path, browser):
    project(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        row(page, "nightly").get_by_role("link", name="nightly").click()
        page.wait_for_url("**/?job=nightly")
        page.locator(".n").first.wait_for()


def test_a_cure_leads_to_the_job_in_the_editor(tmp_path, browser):
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "nightly.yaml").write_text(APPEND)
    cli(tmp_path, "apply", "nightly.yaml")
    (tmp_path / "icebrewer-schedule.yaml").write_text('timezone: UTC\nall: {daily: "03:00"}\n')
    with editor(tmp_path, browser, "ko") as page:
        tab(page)
        page.locator('[data-f="sched:edit:all"]').click()
        form = page.locator(".scSide")
        cure = form.locator('[data-f="sched:cure:upsert"]')
        expect(cure).to_contain_text("nightly")
        pictures(page, "cures-ko")
        cure.click()
        page.wait_for_url("**/?job=nightly")
        # The mode of the table is changed, and not yet saved.
        expect(page.locator("#plans")).to_contain_text("shop.log (키로 갱신)")
        assert "append" in (tmp_path / "nightly.yaml").read_text()


FITS = """() => [...document.querySelectorAll('.scTable td.actions .bt')].every(b => {
  const range = document.createRange(); range.selectNodeContents(b);
  return b.getBoundingClientRect().right <= innerWidth - 12 && range.getBoundingClientRect().width <= b.clientWidth;
}) && document.documentElement.scrollWidth <= innerWidth"""


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_changing_a_paused_job_neither_resumes_nor_runs_it(tmp_path, browser, lang):
    from playwright.sync_api import expect

    project(tmp_path)
    cli(tmp_path, "schedule", "pause", "nightly")
    with editor(tmp_path, browser, lang) as page:
        tab(page)
        assert page.evaluate(FITS)
        pictures(page, "tab-paused-" + lang)
        page.locator('[data-f="sched:edit:nightly"]').click()
        form = page.locator(".scSide")
        said = "저장해도 일시정지는 풀리지 않고" if lang == "ko" else "Saving does not resume it"
        expect(form).to_contain_text(said)
        form.locator('[data-f="sched:every"]').click()
        pictures(page, "paused-" + lang)
        form.locator('[data-f="sched:save"]').click()
        expect(form).to_have_count(0)
    assert "nightly" in schedule_state.read(tmp_path)["paused"]
    started = []
    schedule.tick(tmp_path, start=lambda root, key: started.append(key))
    listed = schedule_api.request(tmp_path, "schedule_list", {}, "en")
    entry = next(x for x in listed["entries"] if x["key"] == "job.nightly")
    assert entry["state"] == "paused" and entry["last"] is None
    assert not schedule_state.read(tmp_path).get("entries", {}).get("job.nightly", {}).get("pending")


def test_the_form_of_all_jobs_names_the_job_which_is_left_out(tmp_path):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "nightly.yaml").write_text(APPEND)
    cli(tmp_path, "apply", "nightly.yaml")
    (tmp_path / "icebrewer-schedule.yaml").write_text('timezone: UTC\nall: {daily: "03:00"}\n')
    found = schedule_api.request(tmp_path, "schedule_job", {"job": "all", "all": True}, "en")
    assert found["registered"] and found["entry"] == {"daily": "03:00"}
    assert [(x["job"], x["code"]) for x in found["refused"]] == [("nightly", "scheduleAppend")]
    assert yaml.safe_load((tmp_path / "icebrewer-schedule.yaml").read_text())["all"]


DATED = """run_date: {days_ago: 1}
collect:
  orders: "orders_{run_date}.csv"
serve:
  shop.log: {from: orders, mode: append}
"""


def test_a_set_of_days_is_refused_where_daily_is_not(tmp_path):
    """A day which is left out is a date which is never read."""
    (tmp_path / "nightly.yaml").write_text(DATED)
    (tmp_path / "orders_2026-12-01.csv").write_text("id\n1\n")
    cli(tmp_path, "apply", "nightly.yaml", "--date", "2026-12-01")
    (tmp_path / "icebrewer-schedule.yaml").write_text("timezone: UTC\n")

    def refused(timing):
        found = schedule_api.request(tmp_path, "schedule_job", {"job": "nightly", "timing": timing, "timezone": "UTC"}, "en")
        return [x["code"] for x in found["refused"]]

    assert refused({"daily": "03:00"}) == refused({"weekdays": "03:00"}) == []
    assert refused({"cron": "0 3 * * 1,3,5"}) == ["scheduleAppend"]


@pytest.mark.parametrize("line", ["0 3 * * 1,3,5", "30 14 * * 0,6", "0 3 * * 2"])
def test_airflow_runs_a_set_of_days_on_the_same_days(tmp_path, line):
    """The line goes to Airflow as it is, and means the same days there: 0 is
    Sunday in cron."""
    from datetime import datetime, timezone

    from icebrewer import airflow_dag, schedule_file

    project(tmp_path)
    (tmp_path / "icebrewer-schedule.yaml").write_text(f'timezone: UTC\njobs:\n  nightly: {{cron: "{line}"}}\n')
    text, said = airflow_dag.printed(tmp_path, job="nightly")
    assert not said and f"schedule='{line}'" in text.replace('"', "'")
    entry = schedule_file.parse((tmp_path / "icebrewer-schedule.yaml").read_text()).entry("job.nightly")
    at, seen = datetime(2027, 1, 1, tzinfo=timezone.utc), set()
    for _ in range(14):
        at = entry.when.after(at)
        seen.add((at.astimezone(timezone.utc).weekday() + 1) % 7)
    assert seen == {int(day) for day in line.split()[-1].split(",")}


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_tab_and_the_panel_at_1280(tmp_path, browser, lang):
    """As the drawing has it: a few jobs, the schedule on, one row chosen. The
    switch of this computer is a file of the test's own home: no timer is made."""
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("id\n1\n")
    for name in ("bitcoin", "daily", "shop_api", "ethereum"):
        (tmp_path / f"{name}.yaml").write_text(JOB.replace("shop.out", f"sales.{name}"))
        if name != "ethereum":
            cli(tmp_path, "apply", f"{name}.yaml")
    (tmp_path / "icebrewer-schedule.yaml").write_text(
        'timezone: Asia/Seoul\njobs:\n  bitcoin: {every: "15m"}\n'
        '  daily: {cron: "0 3 * * 1,3,5"}\n  shop_api: {every: "1h"}\n'
        'maintain: {daily: "04:00"}\n'
    )
    cli(tmp_path, "run", "bitcoin", "--run-id", "sched-bitcoin-20261230T0600Z")
    cli(tmp_path, "run", "daily", "--run-id", "sched-daily-20261227T1800Z")
    cli(tmp_path, "schedule", "pause", "shop_api")
    with editor(tmp_path, browser, lang) as page:
        # The editor's server has its home here: the switch is a file below it.
        switches = tmp_path / ".config" / "icebrewer"
        switches.mkdir(parents=True, exist_ok=True)
        (switches / "schedule.json").write_text(
            '{"%s": {"since": "%s"}}' % (tmp_path.resolve(), schedule.utcnow().isoformat())
        )
        tab(page)
        expect(page.locator(".scTable tbody tr")).to_have_count(5)  # orders.yaml too
        pictures(page, "tab-" + lang)
        page.locator('[data-f="sched:edit:daily"]').click()
        side = page.locator(".scSide")
        side.locator(".scRuns li").wait_for()
        expect(side.locator('[data-f="sched:day:3"]')).to_have_attribute("aria-pressed", "true")
        pictures(page, "panel-" + lang)
        assert page.evaluate(FITS)
        assert page.evaluate(
            "() => document.querySelector('.scTable').getBoundingClientRect().right"
            " <= document.querySelector('.scSide').getBoundingClientRect().left"
        )
        # The foot of a long panel is reached by scrolling it, not the page.
        side.locator('[data-f="sched:save"]').scroll_into_view_if_needed()
        pictures(page, "panel-foot-" + lang)
