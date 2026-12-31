# ruff: noqa: F811
"""A draft which was not calculated, on the screen."""

import pytest
from editor_core import browser, editor  # noqa: F401
from test_ai_late import CROSS, reply
from test_ai_screens import fake, opened, send, until  # noqa: F401


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_it_is_asked_before_apply_and_stays_on_the_job(tmp_path, browser, fake, lang):
    # Large enough that a process of its own, with its real limit, gives up.
    rows = "".join(f"{i},{i % 9}\n" for i in range(20000))
    (tmp_path / "orders.csv").write_text("order_id,amount\n" + rows)
    fake.say(reply(CROSS))
    with editor(tmp_path, browser, lang) as page:
        opened(page, new=True)
        send(page, "totals by group")
        # The whole time of a calculation passes.
        page.locator("#aiDraft").wait_for(timeout=90000)
        page.locator(".aiLate").wait_for()
        page.screenshot(path=str(tmp_path / "late.png"))
        # Enter does not apply; the button asks first.
        page.locator("#aiDraft").press("Enter")
        page.locator("#aiApply").click()
        page.locator("#aiApplyAnyway").wait_for()
        page.screenshot(path=str(tmp_path / "asked.png"))
        assert "8,000,000,000,000" in page.locator("dialog[open]").inner_text()
        page.locator("#aiApplyAnyway").click()
        until(lambda: page.locator("#aiUnproven").count())
        page.screenshot(path=str(tmp_path / "unproven.png"))
