"""Who runs the schedule, on the screen: the bar, the line about the Airflow
file, its column, and what the forms say. The timers of the computer are
stand-ins."""

# ruff: noqa: F811

import os
from pathlib import Path

import pytest
from test_editor_menus import browser, editor  # noqa: F401
from test_schedule_edit import tab
from test_schedule_screen import FILE, cli, held, panel, project

from icebrewer import schedule_state

# A cron line whose days Airflow reads another way than Icebrewer does.
ODD = FILE.replace('other: {daily: "04:00"}', 'other: {cron: "0 3 */2 * 1"}')
AIRFLOW = "runs_on: airflow\n" + FILE


@pytest.fixture(autouse=True)
def timers(tmp_path_factory, monkeypatch):
    """Every command which would reach a timer does nothing."""
    folder = tmp_path_factory.mktemp("timers")
    for name in ("crontab", "launchctl", "systemctl"):
        (folder / name).write_text("#!/bin/sh\nexit 0\n")
        (folder / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    # The server of the screen has this home, too: the switch of a computer lies there.
    monkeypatch.setenv("HOME", str(tmp_path_factory.getbasetemp() / "none"))


def picture(page, name):
    folder = Path(__file__).resolve().parents[1] / ".trial" / "airflow-page"
    folder.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(folder / (name + ".png")))


def file_of(page, job):
    return page.locator(f'.scTable tr[data-job="{job}"] [data-file]')


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_place_is_chosen_and_asked_about(tmp_path, browser, lang):
    from playwright.sync_api import expect

    project(tmp_path)
    ko = lang == "ko"
    with editor(tmp_path, browser, lang) as page:
        tab(page)
        picture(page, "here-" + lang)
        expect(page.locator('[data-f="sched:place:here"]')).to_have_attribute("aria-pressed", "true")
        page.locator('[data-f="sched:place:airflow"]').click()
        asked = page.locator("dialog[open]")
        # Nothing was on, so nothing is said to be turned off.
        expect(asked).not_to_contain_text("예약을 꺼요" if ko else "is turned off")
        picture(page, "ask-airflow-" + lang)
        page.locator('[data-f="sched:placeYes"]').click()
        expect(page.locator(".scHead")).to_contain_text(
            "이 컴퓨터의 예약은 꺼져 있어요" if ko else "schedule of this computer is off")
        assert held(tmp_path)["runs_on"] == "airflow"
        # No switch and nothing to turn on; the column of the file stands there.
        expect(page.locator('.scTable [role="switch"]')).to_have_count(0)
        expect(page.locator('[data-f="sched:turnOn"]')).to_have_count(0)
        expect(page.locator(".scTable thead")).to_contain_text("Airflow 파일" if ko else "Airflow file")
        expect(page.locator(".scTable thead")).not_to_contain_text("다음 실행" if ko else "Next run")
        expect(file_of(page, "nightly")).to_have_attribute("data-file", "none")
        expect(page.locator(".scCompares")).to_contain_text("알 수 없어요" if ko else "cannot be seen")
        expect(page.locator(".scCare")).to_contain_text("Airflow")
        picture(page, "airflow-" + lang)
        page.locator('[data-f="sched:place:here"]').click()
        expect(asked).to_contain_text("멈추거나 지워" if ko else "pause or remove")
        picture(page, "ask-here-" + lang)
        page.locator('[data-f="sched:placeYes"]').click()
        expect(page.locator('[data-f="sched:turnOn"]')).to_be_visible()
        assert "runs_on" not in held(tmp_path)
        assert schedule_state.switch(tmp_path) is None


def test_what_was_on_is_said_to_be_turned_off(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    os.environ["HOME"] = str(tmp_path)  # Put back by the fixture.
    schedule_state.set_switch(tmp_path, dict(since="2026-01-01T00:00:00+00:00"))
    with editor(tmp_path, browser, "en") as page:
        tab(page)
        page.locator('[data-f="sched:place:airflow"]').click()
        expect(page.locator("dialog[open]")).to_contain_text("is turned off")
        page.locator('[data-f="sched:placeYes"]').click()
        expect(file_of(page, "nightly")).to_be_visible()
        assert schedule_state.switch(tmp_path) is None


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_line_above_the_table_and_the_file_which_is_taken(tmp_path, browser, lang):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "other.yaml").write_text((tmp_path / "nightly.yaml").read_text().replace("shop.out", "shop.two"))
    cli(tmp_path, "apply", "other.yaml")
    (tmp_path / "icebrewer-schedule.yaml").write_text(AIRFLOW)
    ko = lang == "ko"
    with editor(tmp_path, browser, lang) as page:
        tab(page)
        line = page.locator(".scNotice")
        expect(line).to_contain_text("nightly")
        make = page.locator('[data-f="sched:makeFile"]')
        make.click()
        box = page.locator("dialog[open]")
        expect(box.locator("select")).to_have_value("")
        box.locator("summary").first.click()
        expect(box.locator("pre")).to_contain_text("DAG")
        # Only looking takes nothing.
        page.locator('[data-f="sched:dagClose"]').click()
        expect(file_of(page, "nightly")).to_have_attribute("data-file", "none")
        make.click()
        with page.expect_download():
            page.locator('[data-f="sched:download"]').click()
        expect(file_of(page, "nightly")).to_have_attribute("data-file", "current")
        page.locator('[data-f="sched:dagClose"]').click()
        expect(line).to_have_count(0)
        # A change of one timing marks that one, and no other.
        (tmp_path / "icebrewer-schedule.yaml").write_text(AIRFLOW.replace('"03:00"', '"05:30"'))
        page.reload()
        expect(file_of(page, "nightly")).to_have_attribute("data-file", "old")
        expect(file_of(page, "other")).to_have_attribute("data-file", "current")
        expect(line).to_contain_text("nightly 예약이 바뀌었어요" if ko else "schedule of nightly changed")
        picture(page, "changed-" + lang)
        # A schedule which is gone and whose DAG was taken is named.
        (tmp_path / "icebrewer-schedule.yaml").write_text(AIRFLOW.replace('  other: {daily: "04:00"}\n', ""))
        page.reload()
        expect(line).to_contain_text("Airflow에서 지워" if ko else "Remove it from Airflow")
        expect(line).to_contain_text("other")


def test_copying_takes_the_file_as_saving_does(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "icebrewer-schedule.yaml").write_text(AIRFLOW)
    with editor(tmp_path, browser, "en") as page:
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        tab(page)
        page.locator('[data-f="sched:makeFile"]').click()
        page.locator('[data-f="sched:copy"]').click()
        expect(file_of(page, "nightly")).to_have_attribute("data-file", "current")


def test_the_file_can_be_made_again_from_the_bar(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "icebrewer-schedule.yaml").write_text(AIRFLOW)
    with editor(tmp_path, browser, "en") as page:
        tab(page)
        page.locator('[data-f="sched:menu"]').click()
        page.locator('[data-f="sched:airflow"]').click()
        expect(page.locator("dialog[open] select")).to_have_value("")


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_forms_say_that_airflow_runs_it(tmp_path, browser, lang):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "icebrewer-schedule.yaml").write_text(AIRFLOW)
    ko = lang == "ko"
    said = "Airflow에서 해요" if ko else "are done in Airflow"
    with editor(tmp_path, browser, lang) as page:
        tab(page)
        page.locator('[data-f="sched:edit:nightly"]').click()
        side = page.locator(".scSide")
        expect(side).to_contain_text(said)
        expect(side.locator(".scSwitch")).to_have_count(0)
        # Nothing waits to be turned on here: Airflow runs it.
        expect(side.locator(".scTimes").first).to_be_visible()
        expect(side).not_to_contain_text("켜면 이 시각에" if ko else "Nothing runs until")
        picture(page, "panel-" + lang)
        panel(page)
        form = page.locator(".scPanel")
        expect(form).to_contain_text("실행하는 곳: Airflow" if ko else "Runs on: Airflow")
        expect(form).to_contain_text(said)
        expect(form.locator(".scSwitch")).to_have_count(0)
        picture(page, "editor-" + lang)


def test_a_job_which_airflow_cannot_run_says_why_in_its_row(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "other.yaml").write_text((tmp_path / "nightly.yaml").read_text().replace("shop.out", "shop.two"))
    cli(tmp_path, "apply", "other.yaml")
    (tmp_path / "icebrewer-schedule.yaml").write_text("runs_on: airflow\n" + ODD)
    with editor(tmp_path, browser, "en") as page:
        tab(page)
        row = page.locator('.scTable tr[data-job="other"]')
        expect(row).to_contain_text("Airflow may run the cron line")
        expect(row.locator("[data-file]")).to_have_count(0)
        expect(page.locator(".scNotice")).not_to_contain_text("other")


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_server_has_words_of_its_own_and_no_switch(tmp_path, browser, lang):
    from playwright.sync_api import expect

    project(tmp_path)
    ko = lang == "ko"
    # As in a container: only "schedule run" can start a run.
    setup = "from icebrewer import schedule\nschedule.by_command_only = lambda: True\n"
    with editor(tmp_path, browser, lang, setup=setup) as page:
        tab(page)
        head = page.locator(".scHead")
        expect(page.locator('[data-f="sched:place:here"]')).to_have_text("이 서버" if ko else "This server")
        expect(head).to_contain_text("예약 실행기가 멈춰" if ko else "scheduler is not running")
        expect(head).not_to_contain_text("이 컴퓨터" if ko else "this computer")
        expect(page.locator('[data-f="sched:turnOn"], [data-f="sched:turnOff"]')).to_have_count(0)
        picture(page, "server-" + lang)
        page.locator('[data-f="sched:place:airflow"]').click()
        page.locator('[data-f="sched:placeYes"]').click()
        expect(head).to_contain_text("이 서버는 아무것도" if ko else "This server starts nothing")
