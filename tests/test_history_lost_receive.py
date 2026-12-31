"""The answer to Receive is lost: the page shows how things are now."""

import pytest

from icebrewer import i18n
from history_fake import JOB, changed, records, save
from editor_core import editor
from test_editor_menus import browser  # noqa: F401  (fixture)
from test_history_remote import alone, give, hub, one, two  # noqa: F401  (fixtures)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_receive_without_an_answer(browser, one, two, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    save(one, changed(JOB))
    records(one)
    give(one)
    with editor(two, browser, lang) as page:
        page.goto(page.url.split("?")[0] + "?file=daily.yaml")
        page.get_by_role("button", name=t["histTitle"]).click()
        page.get_by_role("complementary").get_by_role("button", name=t["histSettings"]).click()
        page.get_by_role("button", name=t["histCheck"], exact=True).click()
        receive = page.get_by_role("button", name=t["histReceive"].format(count=1))
        expect(receive).to_be_visible(timeout=60_000)

        def lose(route):
            route.fetch()  # received, and the page is not told
            route.abort("connectionreset")

        page.route("**/changes_receive", lose)
        receive.click()
        expect(page.get_by_text(t["histLost"])).to_be_visible(timeout=60_000)
        assert (two / "daily.yaml").read_text() == changed(JOB)
        # What was received is not offered again.
        expect(receive).to_have_count(0)
