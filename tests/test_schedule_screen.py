"""The schedule panel of the editor, against a file which changes under it."""

import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from urllib.parse import urljoin

import yaml
from editor_core import until
from test_editor_menus import browser, editor  # noqa: F401

from icebrewer import schedule, schedule_api, schedule_state

JOB = """collect:
  orders: orders.csv
serve:
  shop.out: {from: orders, mode: overwrite}
"""
FILE = 'timezone: Asia/Seoul\njobs:\n  nightly: {daily: "03:00"}\n  other: {daily: "04:00"}\n'


def project(tmp_path):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "nightly.yaml").write_text(JOB)
    cli(tmp_path, "apply", "nightly.yaml")
    (tmp_path / "icebrewer-schedule.yaml").write_text(FILE)


def panel(page):
    page.goto(urljoin(page.url, "/?file=nightly.yaml"))
    page.locator("#railSchedule").click()
    page.locator('.scPanel [data-f="sched:daily"]').wait_for()


def held(tmp_path):
    return yaml.safe_load((tmp_path / "icebrewer-schedule.yaml").read_text())


def test_a_save_against_a_changed_file_says_so(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        panel(page)
        # The terminal changes the zone and another job.
        (tmp_path / "icebrewer-schedule.yaml").write_text(
            FILE.replace("Asia/Seoul", "UTC").replace('"04:00"', '"07:00"')
        )
        page.locator('.scPanel input[type="time"]').fill("05:30")
        page.locator('[data-f="sched:save"]').click()
        expect(page.locator('[data-f="sched:useMine"]')).to_be_visible()
        page.screenshot(path="/tmp/ibai/moved-ko.png")
        assert held(tmp_path)["timezone"] == "UTC"
        assert held(tmp_path)["jobs"]["nightly"] == {"daily": "03:00"}
        page.locator('[data-f="sched:useMine"]').click()
        until(page, lambda: held(tmp_path)["jobs"]["nightly"] == {"daily": "05:30"})
        assert held(tmp_path)["timezone"] == "UTC"
        assert held(tmp_path)["jobs"]["other"] == {"daily": "07:00"}


def test_the_second_tab_does_not_undo_the_first(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        panel(page)
        second = page.context.new_page()
        second.set_viewport_size({"width": 1280, "height": 800})
        second.goto(page.url)
        second.locator("#railSchedule").click()
        second.locator('.scPanel [data-f="sched:daily"]').wait_for()
        page.locator(".scPanel select").select_option("UTC")
        expect(page.locator(".scPanel")).to_contain_text("all jobs")
        page.locator('[data-f="sched:save"]').click()
        until(page, lambda: held(tmp_path)["timezone"] == "UTC")
        second.locator('.scPanel input[type="time"]').fill("06:00")
        second.locator('[data-f="sched:save"]').click()
        second.locator('[data-f="sched:useFile"]').click()
        expect(second.locator(".scPanel select")).to_have_value("UTC")
        assert held(tmp_path)["jobs"]["nightly"] == {"daily": "03:00"}


def cli(tmp_path, *args):
    subprocess.run(
        [sys.executable, "-c", "from icebrewer.entry import main; main()", *args],
        cwd=tmp_path, check=True, capture_output=True, timeout=120,
        # The Icebrewer beside these tests, whichever one is installed.
        env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])),
    )


def test_a_resumed_run_is_said_as_one_thing(tmp_path):
    """Never the time of the run which was resumed with the verdict before."""
    project(tmp_path)
    cli(tmp_path, "run", "nightly", "--run-id", "scheduled-1")
    with schedule_state.edit(tmp_path) as data:
        data.setdefault("entries", {})["job.nightly"] = dict(
            last=dict(
                id="scheduled-1", at="2000-01-01T00:00:00+00:00",
                finished="2000-01-01T00:00:00+00:00", status="failed",
                error="nightly: gone", errors={},
            )
        )
    listed = schedule_api.request(tmp_path, "schedule_list", {}, "en")
    last = next(x for x in listed["entries"] if x["key"] == "job.nightly")["last"]
    assert (last["resumed"], last["status"], last["error"]) == (True, "success", None)
    assert last["at"] == last["started"] > "2001"


def test_a_paused_job_says_so_on_every_screen(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path)
    cli(tmp_path, "schedule", "pause", "nightly")
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        base = page.url.split("?")[0].rstrip("/")
        panel(page)
        expect(page.locator("#railSchedule")).to_contain_text("일시 정지")
        expect(page.locator(".scPanel")).to_contain_text("일시 정지")
        # The times are shown, with the word that nothing runs at them now.
        expect(page.locator(".scTimes").first).to_contain_text("03:00")
        expect(page.locator(".scPanel")).to_contain_text("지금은 실행되지 않아요")
        page.screenshot(path="/tmp/ibai/paused-panel.png")
        page.locator("#go").click()
        expect(page.locator(".scStill")).to_be_visible()
        page.screenshot(path="/tmp/ibai/paused-ran.png")
        page.goto(base + "/jobs?tab=schedule")
        expect(page.locator("table.scTable")).to_contain_text("일시 정지")
        page.screenshot(path="/tmp/ibai/paused-tab.png")
        page.goto(base + "/jobs")
        expect(page.locator("body")).to_contain_text("일시 정지")
        panel(page)
        page.locator('[data-f="sched:resume"]').click()
        # Now it is only this computer which does not run it.
        expect(page.locator("#railSchedule")).to_contain_text("여기서는 꺼짐")
        expect(page.locator(".scPanel")).to_contain_text("여기서는 꺼짐")


def test_a_broken_file_is_one_sentence_and_is_read_again(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        panel(page)
        (tmp_path / "icebrewer-schedule.yaml").write_text(FILE + "  bad: {daily: \n")
        page.reload()
        page.locator("#railSchedule").click()
        said = page.locator(".scPanel .scBox.bad")
        expect(said).to_contain_text("번째 줄")
        expect(page.locator('.scPanel [data-f="sched:daily"]')).to_have_count(0)
        assert "unicode" not in page.locator(".scPanel").inner_text()
        page.screenshot(path="/tmp/ibai/broken-panel.png")
        listed = page.context.new_page()
        listed.set_viewport_size({"width": 1280, "height": 800})
        listed.goto(urljoin(page.url, "/jobs?tab=schedule"))
        expect(listed.locator(".scHead")).to_contain_text("예약 멈춤")
        expect(listed.locator(".scTable")).not_to_contain_text("04:00 ·")
        listed.screenshot(path="/tmp/ibai/broken-list.png")
        (tmp_path / "icebrewer-schedule.yaml").write_text(FILE)
        expect(page.locator('.scPanel input[type="time"]')).to_have_value("03:00")
        expect(said).to_have_count(0)


def test_an_entry_of_a_job_which_is_gone_can_be_taken_out(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/jobs?tab=schedule"))
        row = page.locator('tr[data-job="other"]')
        expect(row).to_contain_text("여기에 없는 작업이에요")
        # Nothing to pause or run: only its form, which takes it out.
        expect(row.locator("button")).to_have_count(1)
        page.screenshot(path="/tmp/ibai/gone.png")
        row.locator('[data-f="sched:edit:other"]').click()
        page.locator('.scSide [data-f="sched:remove"]').click()
        page.locator('[data-f="sched:removeYes"]').click()
        expect(row).to_have_count(0)
        assert list(held(tmp_path)["jobs"]) == ["nightly"]


def test_the_time_of_table_care_is_seen(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/jobs?tab=schedule"))
        switch = page.get_by_role("switch", name="Table care")
        expect(switch).to_have_attribute("aria-checked", "false")
        switch.click()
        expect(page.locator('[data-f="sched:careTime"]')).to_have_text("daily 04:00 ▾")
        assert held(tmp_path)["maintain"] == {"daily": "04:00"}


def test_the_keyboard_stays_on_the_row_after_pause_and_resume(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path)
    cli(tmp_path, "schedule", "pause", "nightly")
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/jobs?tab=schedule"))
        switch = page.get_by_role("switch", name="Schedule of nightly")
        expect(switch).to_have_attribute("aria-checked", "false")
        switch.focus()
        page.keyboard.press("Enter")
        expect(switch).to_have_attribute("aria-checked", "true")
        expect(switch).to_be_focused()
        page.keyboard.press(" ")
        expect(switch).to_have_attribute("aria-checked", "false")
        expect(switch).to_be_focused()


def test_a_clock_which_was_set_back_is_said_on_the_screen(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path)
    now = schedule.utcnow()
    with schedule_state.edit(tmp_path) as data:
        data["clock"] = dict(was=(now + timedelta(days=40)).isoformat(), at=now.isoformat())
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/jobs?tab=schedule"))
        said = page.locator(".scBox", has_text="시계가 앞서")
        expect(said).to_contain_text("부터 원래 시각대로")
        # Times as the rest of the screen writes them.
        expect(said).not_to_contain_text("+00:00")
        page.screenshot(path="/tmp/ibai/clock.png")
