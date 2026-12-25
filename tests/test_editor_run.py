"""Around a run: the jobs list, the run view, snapshots and the words used."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from editor_core import (  # noqa: F401  (browser is a fixture)
    browser, command, editor, open_step, preview,
)

from icebrewer import files, i18n, jobs

JOB = """collect: {a: orders.csv}
transform:
  kept: {from: a, filter: id > 0}
serve:
  qa.out: {from: kept, mode: overwrite, check: {unique: id}}
"""

# Hold the transform while a file named "pause" exists.
SLOW = """
from icebrewer import engine
from pathlib import Path
import time
original = engine.transform
def slow(*a, **kw):
    if Path("pause").exists():
        Path("started").touch()
        for _ in range(600):
            if Path("release").exists():
                break
            time.sleep(.05)
    return original(*a, **kw)
engine.transform = slow
"""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_blocked_table_keeps_its_snapshots(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.locator(".n.ok[data-k=publish]").wait_for()
        (tmp_path / "orders.csv").write_text("id\n1\n1\n")
        page.click("#go")
        page.locator(".n.failed[data-k=verify]").wait_for()
        for reload in (False, True):
            if reload:
                page.reload()
            page.locator(".n[data-k=publish]").click()
            page.locator("#ins .sn").wait_for()
            assert page.locator("#ins .sn").count() == 1
        command(page, "#more", "logs")
        page.locator("dialog[open]").wait_for()
        history = page.locator("dialog[open]").inner_text()
        assert f"{t['rowsUpdated']} 0" in history


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_run_view_replaces_open_step_settings(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, lang, SLOW) as page:
        page.locator(".n[data-k=kept]").click()
        page.locator("#ins [data-b=cfg]").click()
        page.locator("#ins.framed").wait_for()
        (tmp_path / "pause").touch()
        try:
            page.click("#go")
            page.locator("#live").wait_for()
            assert page.locator("#ins").is_hidden()
        finally:
            (tmp_path / "release").touch()
        page.locator(".n.ok[data-k=publish]").wait_for()
        assert page.locator("#ins").is_visible()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_jobs_counts_and_keyboard_focus(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "second.yaml").write_text(JOB.replace("qa.out", "qa.second"))
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, lang) as page:
        page.click('a[href="/jobs"]')
        page.locator("[data-file]").nth(1).wait_for()
        counts = page.locator("#count").inner_text()
        with page.expect_response(lambda r: r.url.endswith("/files")):
            page.fill("#jobSearch", "nothing-like-this")
        page.locator("#items tr.empty").wait_for()
        assert page.locator("#count").inner_text() == counts
        with page.expect_response(lambda r: r.url.endswith("/files")):
            page.fill("#jobSearch", "")

        # A run started from the keyboard leaves the focus where it was.
        row = page.locator('#items tr[data-file="second.yaml"]')
        row.locator(".run").focus()
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        page.locator("#items tr[data-state=success]").wait_for()
        page.wait_for_function(
            "() => document.activeElement.matches('#items tr[data-state=success] .run')"
        )


def test_korean_messages_speak_one_way():
    polite = [
        key
        for key, value in i18n.strings("ko").items()
        if re.search("니다|덮어쓰기는", str(value))
    ]
    assert not polite
    package = Path(i18n.__file__).parent
    for name in ("i18n.py", "database.py", "cli.py"):
        assert "니다" not in (package / name).read_text(), name


def test_stored_failure_reasons_stay_korean():
    for category in (
        "Duplicate key",
        "Null key",
        "Step failed",
        "missing input",
        "Required column",
        "Cannot convert value",
        "Publication conflict",
    ):
        said = i18n.translate_error(category, "ko")
        assert category not in said and re.search("[가-힣]", said), category


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_names_values_and_check_status(tmp_path, browser, lang):  # noqa: F811
    t, other = i18n.strings(lang), i18n.strings("en" if lang == "ko" else "ko")
    table = "sales.daily_orders"
    (tmp_path / "orders.yaml").write_text(f"""collect:
  a: {{path: orders.csv, title: {other["file"]}}}
  b: {{path: orders.csv, title: Mine}}
serve:
  {table}: {{from: a, mode: append, check: {{unique: id}}}}
""")
    (tmp_path / "orders.csv").write_text("id\n1\n2\n3\n4\n5\n")
    with editor(tmp_path, browser, lang) as page:
        # A default name follows the screen; a chosen one does not.
        assert page.locator(".n[data-k=a] b").inner_text() == t["file"]
        assert page.locator(".n[data-k=b] b").inner_text() == "Mine"
        page.click("#go")
        page.locator(".n.ok[data-k=publish]").wait_for()
        page.locator(".n[data-k=publish]").click()
        assert page.locator("#fullName").is_hidden()
        page.click("#go")
        page.click("#confirmRestart")
        page.locator(".n.failed[data-k=verify]").wait_for()
        page.locator(".n[data-k=verify]").click()
        said = page.inner_text("#ins")
        assert "1, 2, 3" + t["andMore"].format(n=2) in said and "[1" not in said
        page.locator("#ins [data-b=cfg]").click()
        page.locator(".checksStatus").filter(has_text=t["checksClash"]).wait_for()
        assert t["checksAllPass"] not in page.inner_text("#ins")


def test_error_places_use_names():
    said = i18n.translate_error(
        "serve.sales.daily_orders (line 32): Duplicate key: a", "ko"
    )
    assert said.startswith("sales.daily_orders: ") and "line" not in said
    said = i18n.translate_error(
        "transform.paid (line 5): Unknown column amout.",
        "en",
        {"paid": "Paid (net)"},
    )
    assert said.startswith("Paid (net): ") and "transform." not in said
    assert "line 3" in i18n.translate_error("Invalid YAML on line 3, column 2", "en")


def test_lookup_files_do_not_count_as_appended_again():
    steps = {
        "o": {"type": "file"},
        "c": {"type": "file"},
        "j": {"type": "join", "how": "left", "inputs": ["o", "c"]},
        "out": {"type": "load", "mode": "append", "inputs": ["j"]},
    }
    assert files.append_sources(steps, "out") == ["o"]
    steps["j"]["how"] = "inner"
    assert sorted(files.append_sources(steps, "out")) == ["c", "o"]


def test_drafts_show_a_code_only_when_names_collide(tmp_path, browser):  # noqa: F811
    from icebrewer import drafts

    with editor(tmp_path, browser, "en") as page:
        for name in ("same", "same", "one"):
            drafts.put(tmp_path, {"path": None, "name": name, "state": {"steps": {}}})
        page.click('a[href="/jobs"]')
        rows = page.locator("#items tr[data-state=notsaved]")
        rows.nth(2).wait_for()
        assert rows.filter(has_text="same").locator(".ident").count() == 2
        assert rows.filter(has_text="one").locator(".ident").count() == 0


def test_resume_and_start_over_keep_focus_after_failing_again(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id\n1\n1\n")
    with editor(tmp_path, browser, "en") as page:
        page.click("#go")
        page.locator(".n.failed[data-k=verify]").wait_for()
        for button in ("#resumeRun", "#restartRun"):
            page.focus(button)
            with page.expect_response("**/run"):
                page.keyboard.press("Enter")
            page.locator(f"{button}:focus:enabled").wait_for()


def test_a_failed_preview_marks_its_steps_in_the_window_alone(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id\n1\n1\n")
    with editor(tmp_path, browser, "en") as page:
        preview(page)
        check = page.locator("#report .pvSteps [data-k=verify]")
        name = check.locator("b").inner_text()
        assert check.locator(".bad").count() == 1
        assert page.locator("#report .pvSteps [data-k=publish] .bad").count() == 1
        said = page.inner_text("#previewErrors")
        assert f"{name} · " in said and "Duplicate" in said and "publish" not in said
        page.click("#flowGo")
        page.locator("#report .pvRows [data-mark]").first.wait_for()
        page.click("#flowFix")
        assert not page.locator(".n.failed, .n.blocked").count()
        page.locator("#ins [data-rule], #ins [data-c]").first.wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_step_result_names_a_column_filled_with_null(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve:\n  qa.out: {from: a, mode: overwrite}\n"
    )
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.locator(".n.ok[data-k=publish]").wait_for()
        assert page.locator(".n.warned").count() == 0
        (tmp_path / "orders.csv").write_text("id\n2\n")
        page.click("#go")
        card = page.locator(".n.warned[data-k=publish]")
        card.wait_for()
        assert t["filledNull"] in card.get_attribute("title")
        assert card.get_attribute("title").count("amount")
        card.click()
        page.locator("#ins").get_by_text(t["filledNull"]).first.wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_failed_next_job_says_where_to_resume(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    after = tmp_path / "later.yaml"
    after.write_text(
        "after: [orders]\ncollect: {a: orders.csv}\n"
        "serve:\n  qa.later: {from: a, mode: append, check: {min_rows: 9}}\n"
    )
    jobs.apply(tmp_path, tmp_path / "orders.yaml")
    jobs.apply(tmp_path, after)
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        alert = page.locator("#alert")
        resume = t["downstreamResume"].format(job="later")
        alert.filter(has_text=resume).wait_for()
        # One message says it, not a second banner beside it.
        assert page.locator("#notice").is_hidden()


def test_a_blocked_step_says_why_on_its_settings_too(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "en") as page:
        # The example's file is not there, so the run fails at it.
        page.click("#go")
        page.locator("#cv .n.failed").first.wait_for()
        open_step(page, "paid")
        name = page.locator("#cv .n[data-k='orders'] b").inner_text()
        words = i18n.strings("en")["blockedByStep"].replace("{step}", name)
        page.locator("#ins p", has_text=words).wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_focus_returns_after_a_run_in_another_tab(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "kept")
        tab = page.locator('#ins [data-b="cfg"]')
        tab.focus()
        (tmp_path / "pause").touch()
        run = subprocess.Popen(
            [sys.executable, "-c", SLOW + "from icebrewer.cli import main; main()", "run", "orders.yaml"],
            cwd=tmp_path,
            env=dict(os.environ, HOME=str(tmp_path), ICEBREWER_CATALOG="local"),
            stdout=subprocess.DEVNULL,
        )
        try:
            # The settings give way to the run, and the browser drops their focus.
            page.locator("#ins").wait_for(state="hidden")
        finally:
            (tmp_path / "release").touch()
            assert run.wait(60) == 0
        tab.wait_for()
        expect(tab).to_be_focused()
