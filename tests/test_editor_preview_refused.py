"""A preview which the server refuses opens the report with the reason: the top
button sends the comparison's fields with it, as the button inside does."""
# ruff: noqa: F811

from editor_core import details, browser, editor  # noqa: F401  (browser is a fixture)


def test_refused_preview_opens_the_report(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        page.route("**/verify", lambda sent: sent.fulfill(json={"error": "refused here"}))
        with page.expect_request("**/verify") as sent:
            details(page)
        assert sent.value.post_data_json["tolerance"] == "0"
        page.locator("#report[open]", has_text="refused here").wait_for()
