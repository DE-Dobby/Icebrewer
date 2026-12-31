"""A past request with a hidden value is typed again before it is sent."""
# The fixtures of other tests are imported and then named as arguments.
# ruff: noqa: F811

import pytest

pytest.importorskip("playwright")
from editor_core import browser, editor  # noqa: E402,F401
from test_ai_screens import fake, opened, project  # noqa: E402,F401

from icebrewer import ai_choices, ai_history  # noqa: E402


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_past_request_with_hidden_values_cannot_be_sent_as_it_is(tmp_path, browser, fake, lang):
    from playwright.sync_api import expect

    project(tmp_path)
    key = ai_choices.job_key(tmp_path, tmp_path / "daily.yaml")
    ai_history.add(
        tmp_path, key, request="Leave out HIDDEN_1 and HIDDEN_2", mode="change_job",
        model="m", state="ready", reason={},
    )
    with editor(tmp_path, browser, lang) as page:
        opened(page)
        page.locator(".aiMe", has_text="HIDDEN_1").click()
        line, said = page.locator("#aiText"), page.locator("#aiHiddenLeft")
        expect(said).to_contain_text("HIDDEN_1, HIDDEN_2")
        expect(page.locator(".aiSend")).to_be_disabled()
        line.press("Enter")
        assert not fake.seen
        # The first one is selected: typing takes its place.
        expect(line).to_be_focused()
        page.keyboard.type("Kim")
        expect(line).to_have_value("Leave out Kim and HIDDEN_2")
        expect(said).to_contain_text("HIDDEN_2")
        line.fill("Leave out Kim")
        expect(said).to_have_count(0)
        expect(page.locator(".aiSend")).to_be_enabled()
