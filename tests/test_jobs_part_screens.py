"""The jobs page: a run of all jobs which was cut, a job which follows another,
and the failure notices. The webhook is only ever a listener of this test."""
# ruff: noqa: F811  (fixtures of another test file)

import re

from editor_core import until
from test_editor_menus import browser, editor  # noqa: F401
from test_jobs_part import Listener, broken, good

from icebrewer import chains, i18n, jobs

# The key store of the server process: a dictionary, never the computer's.
KEYS = """
from icebrewer import secret_store
kept = {}
def access(root, record, operation="get", value=None):
    key = str(record)
    if operation == "set":
        kept[key] = value
    elif operation == "delete":
        kept.pop(key, None)
    elif key in kept:
        return kept[key]
    else:
        raise secret_store.Missing()
secret_store.access = access
"""


def test_a_run_of_all_which_was_cut_stays_above_the_list(tmp_path, browser):
    t = i18n.strings("en")
    good(tmp_path, "a")
    broken(tmp_path, "bad")
    good(tmp_path, "c", "after: [bad]\n")
    good(tmp_path, "z")  # It never has its turn.
    chains.run_all(tmp_path, stop_on_failure=True)
    cut = chains.cut(tmp_path)
    said = t["resumeFailedLeft"].format(failed=cut["failed"], left=cut["left"] - cut["failed"])
    with editor(tmp_path, browser, "en") as page:
        page.goto(page.url.split("/?")[0].rstrip("/") + "/jobs")
        banner = page.locator("#cut")
        banner.wait_for()
        button = banner.get_by_role("button", name=said)
        assert button.is_visible()
        # What a follower says instead of having no schedule.
        page.fill("#jobSearch", "nothing holds this")
        assert button.is_visible()
        page.get_by_role("button", name=t["schedTitle"], exact=True).click()
        page.fill("#jobSearch", "")
        row = page.locator('.scTable tr[data-job="c"]')
        row.wait_for()
        assert t["schedAfterJob"].format(job="bad") in row.inner_text()
        assert t["schedNoEntry"] not in row.inner_text()
        assert not banner.is_visible()


def test_the_failure_notices_are_set_up_and_tried_on_the_page(tmp_path, browser):
    t = i18n.strings("en")
    hook = Listener()
    good(tmp_path, "a")
    try:
        with editor(tmp_path, browser, "en", setup=KEYS) as page:
            page.goto(page.url.split("/?")[0].rstrip("/") + "/jobs")
            page.get_by_role("button", name=t["notifyShort"], exact=True).click()
            box = page.locator("dialog.notices")
            box.wait_for()
            box.locator("#noticeUrl").fill(hook.url)
            box.get_by_role("button", name=t["notifySave"]).click()
            box.get_by_role("button", name=t["notifyTestSend"]).click()
            until(page, lambda: len(hook.calls) == 1)
            box.get_by_role("status").wait_for()
            # Never read back.
            assert box.locator("#noticeUrl").input_value() == ""
            assert "SECRETPART" not in page.content()
            box.get_by_role("button", name=t["close"]).click()
            page.get_by_role("button", name=t["notifyShortOn"]).wait_for()
    finally:
        hook.close()


def test_a_job_registered_in_the_panel_can_be_scheduled_at_once(tmp_path, browser):
    t = i18n.strings("en")
    good(tmp_path, "a")
    (tmp_path / "fresh.yaml").write_text(
        "collect:\n  a: in/a.csv\nserve:\n  d.fresh: {from: a, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        page.goto(page.url.split("/?")[0].rstrip("/") + "/jobs?tab=schedule")
        row = page.locator(".scTable tr").filter(has_text="fresh")
        row.locator("td.actions button").click()
        button = page.locator('[data-f="sched:register"]')
        button.click()
        # The form of a schedule, not "run the job once".
        page.get_by_text(t["schedRunFirst"]).wait_for(state="detached")
        page.locator(".scPanel .scTabs").wait_for()


def test_the_heading_stays_one_line_from_1024_up_in_both_languages(tmp_path, browser):
    good(tmp_path, "a")
    for lang in ("en", "ko"):
        with editor(tmp_path, browser, lang) as page:
            page.set_viewport_size(dict(width=1024, height=768))
            page.goto(page.url.split("/?")[0].rstrip("/") + "/jobs")
            page.locator("#jobSearch").wait_for()
            page.locator("#notices").wait_for()
            # Every filter with two figures, and the button which ends a run of all.
            page.locator("#count button b", has_text=re.compile("\\d")).first.wait_for()
            # A line with room keeps its usual gaps.
            for wide in (1280, 1024):
                page.set_viewport_size(dict(width=wide, height=800))
                page.wait_for_function("() => !document.querySelector('.heading[data-tight]')")
            page.evaluate(
                """([stop, on]) => {
                  for (const b of document.querySelectorAll('#count button')) {
                    b.hidden = false; b.querySelector('b').textContent = '24';
                  }
                  // As with a webhook set, while a run of all goes on.
                  document.querySelector('#notices').lastChild.textContent = on;
                  const s = document.createElement('button');
                  s.className = 'bt'; s.textContent = stop;
                  document.querySelector('#newJob').before(s);
                }""",
                [i18n.strings(lang)[k] for k in ("stopAll", "notifyShortOn")],
            )
            for wide in (1024, 1101, 1200, 1280, 1365, 1366, 1440):
                page.set_viewport_size(dict(width=wide, height=800))
                heading, width = page.evaluate(
                    "() => [document.querySelector('.heading').offsetHeight,"
                    " document.querySelector('#jobSearch').offsetWidth]"
                )
                assert width >= 140 and heading < 80, (lang, wide, width, heading)


def test_the_tables_of_a_job_start_a_line_of_their_own(tmp_path, browser):
    good(tmp_path, "a")
    jobs.run(tmp_path, "a")
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1400, "height": 800})
        page.goto(page.url.split("/?")[0].rstrip("/") + "/jobs")
        table = page.locator(".jobCell .tname").first
        table.wait_for()
        name = page.locator(".jobCell .title").first
        assert table.bounding_box()["y"] >= name.bounding_box()["y"] + 14
