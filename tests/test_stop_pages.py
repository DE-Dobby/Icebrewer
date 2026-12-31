"""Stop on the pages, pressed as soon as it shows."""

import pytest
from editor_core import LANGS, browser, editor, until  # noqa: F401  (a fixture)
from test_line_pages import HELD, project, rows  # noqa: F401  (a fixture)
from test_line_register import listed, row

from icebrewer import i18n, jobs, server


@pytest.mark.parametrize("lang", LANGS)
def test_the_editor_stops_at_the_first_offer(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(project, browser, lang, HELD) as page:
        page.click("#go")
        page.locator("#lineStop").click()  # The moment it shows.
        said = expect(page.locator("body"))
        said.to_contain_text(t["lineStoppedEarly"], timeout=60_000)
        said.not_to_contain_text("The job is no longer in the line")
        expect(page.locator("#line")).to_be_hidden(timeout=60_000)
    assert rows(project, "orders") is None


@pytest.mark.parametrize("lang", LANGS)
def test_the_list_stops_at_the_first_offer(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(project, browser, lang, HELD) as page:
        listed(page)
        row(page, "stock").locator(".run").click()
        stop = row(page, "stock").locator('[data-line="stop"]')
        stop.wait_for()
        # A second click on one spot within 0.45 s counts as a double click of Run.
        page.wait_for_timeout(500)
        stop.click()
        expect(page.locator("body")).to_contain_text(
            t["lineStoppedEarly"], timeout=60_000
        )
    assert rows(project, "stock") is None


@pytest.mark.parametrize("lang", LANGS)
def test_a_stop_at_once_is_not_shown_beside_the_success_of_the_run_before(
    project, browser, lang  # noqa: F811
):
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    (project / "orders.go").touch()  # The run before this one is not held.
    jobs.run(project, project / "orders.yaml")
    (project / "orders.go").unlink()
    (project / "orders.csv").write_text("id\n3\n")
    with editor(project, browser, lang, HELD) as page:
        expect(page.locator("#lastRun")).to_contain_text(t["lastRun"])
        page.click("#go")
        page.locator("#lineStop").click()
        expect(page.locator("body")).to_contain_text(
            t["lineStoppedEarly"], timeout=60_000
        )
        expect(page.locator("#line")).to_be_hidden(timeout=60_000)
        # The present state is the stop; the success is named as the run before.
        assert t["success"] not in page.inner_text("#st")
        last = page.locator("#lastRun")
        expect(last).to_contain_text(t["runBefore"])
        assert last.get_attribute("class") == "mu"


@pytest.mark.parametrize("lang", LANGS)
def test_the_tables_of_the_run_before_are_named_so_after_a_stop_at_once(
    project, browser, lang  # noqa: F811
):
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    (project / "orders.csv").unlink()  # The run before loads nothing.
    with pytest.raises(Exception):
        jobs.run(project, project / "orders.yaml")
    (project / "orders.csv").write_text("id\n3\n")
    with editor(project, browser, lang, HELD) as page:
        summary = page.locator("#loadSummary")
        expect(summary).to_be_visible()
        expect(summary).not_to_contain_text(t["runBefore"])
        page.click("#restartRun")
        page.locator("#lineStop").click()
        expect(page.locator("body")).to_contain_text(
            t["lineStoppedEarly"], timeout=60_000
        )
        expect(summary).to_contain_text(t["runBefore"])


@pytest.mark.parametrize("lang", LANGS)
def test_a_stop_during_a_step_is_said_of_that_run_and_not_of_one_before(
    project, browser, lang  # noqa: F811
):
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(project, browser, lang, HELD) as page:
        page.click("#go")
        until(page, (project / "orders.going").exists)
        page.click("#lineStop")
        expect(page.locator("#line")).to_be_hidden(timeout=60_000)
        last = page.locator("#lastRun")
        expect(last).to_contain_text(t["lastRun"], timeout=60_000)
        expect(page.locator("body")).not_to_contain_text(t["runBefore"])
    assert jobs.logs(project, "orders")[0]["stopped"]


@pytest.mark.parametrize("lang", LANGS)
def test_the_history_says_of_a_stopped_run_what_the_list_of_jobs_says(lang):
    for loaded in ([], ["shop.orders"]):
        item = dict(error="Interrupted", stopped=True, stopped_loaded=loaded)
        server.words_of_run(item, lang)
        assert item["reason"] == i18n.stopped_said(item, lang)
