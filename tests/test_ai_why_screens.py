"""Why a request did not work, on the screen: the buttons do what they say, a
short request gets examples, and the requests of before stand in the talk."""

# ruff: noqa: F811

import pytest
from editor_core import browser, editor  # noqa: F401
from test_ai_job import SERVE, TRANSFORM, block
from test_ai_screens import CHANGE, fake, opened, project, ready, send  # noqa: F401


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_column_which_has_the_name_is_taken_up_by_one_press(tmp_path, browser, fake, lang):
    project(tmp_path)
    (tmp_path / "customers.csv").write_text("customer_id,city\n1,a\n2,b\n3,c\n")
    fake.say(block(TRANSFORM.replace("group_by: order_date", "group_by: city"), SERVE))
    with editor(tmp_path, browser, lang) as page:
        opened(page)
        send(page, "by city")
        page.locator(".aiEnded .aiTries li").first.wait_for()
        assert page.locator(".aiEnded .aiTries li").count() == 2
        assert "city" in page.locator(".aiEnded .aiWhat").inner_text()
        page.locator(".aiEnded .aiAnswer summary").first.click()
        assert "city" in page.locator(".aiEnded .aiAnswer mark").first.inner_text()
        fake.say(CHANGE)
        page.locator('.aiEnded [data-do="source"]').click()
        ready(page)
        assert "customers.csv" in str(fake.seen[-1])
        # And what was asked before stands in the talk.
        assert page.locator(".aiMe", has_text="by city").count() == 2
        assert not (tmp_path / "daily.yaml").read_text().count("by city")


def test_a_short_request_gets_examples_which_a_press_puts_in(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only 100 and over")
        ready(page)
        page.locator("#aiText").fill("sum")
        example = page.locator(".aiHint button").first
        example.wait_for()
        said = example.inner_text()
        example.click()
        assert page.locator("#aiText").input_value() == said
        assert len(fake.seen) == 1
