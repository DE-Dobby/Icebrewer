"""What the server answers, or that it does not, is on the page."""

import json

import pytest

from icebrewer import i18n
from test_editor_checks import add, pick, project, settings
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

REASON = "The server's own reason"


def refuse(route):
    route.fulfill(body=json.dumps({"error": REASON}), content_type="application/json")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_jobs_and_connections_say_once_that_the_server_stopped(
    tmp_path, browser, lang  # noqa: F811
):
    project(tmp_path, "{min_rows: 1}")
    sentence = i18n.strings(lang)["serverDown"]
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/run"):
            page.click("#go")
        home = page.url.split("?")[0].rstrip("/")

        page.goto(home + "/jobs")
        page.wait_for_load_state("networkidle")
        page.route("**/*", lambda route: route.abort())
        page.locator('#items [data-op="start"]').first.click()
        page.locator("#error").filter(has_text=sentence).wait_for()
        # The action and the list of jobs have both failed by now.
        page.wait_for_timeout(4500)
        assert page.inner_text("#error") == sentence
        assert page.inner_text("body").count(sentence) == 1
        page.unroute("**/*")

        page.goto(home + "/connections")
        page.wait_for_load_state("networkidle")
        page.route("**/*", lambda route: route.abort())
        page.click("#saveParallel")
        page.locator("#parallelStatus").filter(has_text=sentence).wait_for()
        assert page.inner_text("body").count(sentence) == 1
        assert "fetch" not in page.inner_text("body")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_past_run_and_an_old_snapshot_say_why(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, lang) as page:
        for _ in range(2):
            with page.expect_response("**/run"):
                page.click("#go")
            page.locator("#go:enabled").wait_for()
        page.locator(".n[data-k=publish]").click()
        page.route("**/snapshot_rows", refuse)
        page.click(".sn[data-s='0']")
        page.locator("#snapshotRows").filter(has_text=REASON).wait_for()

        page.route("**/past", refuse)
        page.evaluate("commands.logs()")
        page.locator("#logbody [data-index]").first.click()
        page.locator("#logbody [role=alert]").filter(has_text=REASON).wait_for()
        # The list is still there to choose from.
        assert page.locator("#logbody [data-index]").count() == 2


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_tables_of_a_reference_rule_say_why(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, lang) as page:
        page.route("**/tables", refuse)
        settings(page)
        add(page, "exists_in")
        pick(page, "customer")
        page.locator(".checks .checksError").filter(has_text=REASON).wait_for()
        none = i18n.strings(lang)["checksNoTables"]
        # The hint to type the name stays under the reason.
        assert none in page.inner_text(".checks")
        page.set_viewport_size({"width": 860, "height": 700})
        assert page.locator(".checks .checksError").is_visible()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_preview_names_the_card_of_a_failed_step(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\n"
        "transform:\n  paid: {from: a, filter: nope > 0, title: Paid ones}\n"
        "serve:\n  qa.out: {from: paid, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        page.click("#verify")
        said = page.locator("#previewErrors .error").first
        said.wait_for()
        assert said.inner_text().startswith("Paid ones: "), said.inner_text()
