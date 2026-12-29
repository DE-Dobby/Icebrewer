"""A server which does not answer is said in words, until it answers again."""

import pytest

from icebrewer import i18n
from editor_core import (  # noqa: F401  (browser is a fixture)
    browser, editor, frames, refocus,
)

JOB = """collect: {orders: orders.csv}
serve: {qa.out: {from: orders, mode: overwrite}}
"""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_server_down(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    (tmp_path / "orders.csv").write_text("a\n1\n")
    (tmp_path / "orders.yaml").write_text(JOB)
    with editor(tmp_path, browser, lang) as page:
        alert = page.locator("#alert")
        page.route("**/*", lambda route: route.abort())
        refocus(page)
        alert.filter(has_text=t["serverDown"]).wait_for()
        # Nothing is unsaved, so nothing is said about it.
        assert alert.inner_text() == t["serverDown"]
        page.unroute("**/*")
        refocus(page)
        page.wait_for_function("() => !document.querySelector('#alert').textContent")

        page.locator('.n[data-k="orders"]').click()
        page.locator("#nm").fill("sales")
        page.route("**/*", lambda route: route.abort())
        page.click("#save")
        alert.filter(has_text=t["serverDownEdits"]).wait_for()
        assert alert.inner_text() == f"{t['serverDown']} {t['serverDownEdits']}"
        assert "fetch" not in page.inner_text("body")
        page.unroute("**/*")
        # Only the save is lost. The check which gets through afterwards must
        # not hide that nothing was saved.
        page.route("**/save", lambda route: route.abort(), times=1)
        with page.expect_event("requestfailed"):
            page.click("#save")
        alert.filter(has_text=t["serverDown"]).wait_for()
        page.locator("#save:enabled").wait_for()
        # No run failed, so nothing by the title says so.
        assert page.inner_text("#st") != t["failed"]
        with page.expect_response("**/revision") as read:
            refocus(page)
        read.value.finished()
        frames(page)
        assert alert.inner_text() == f"{t['serverDown']} {t['serverDownEdits']}"
        with page.expect_response("**/save"):
            page.click("#save")
        page.locator("#save:disabled").wait_for()
        assert t["serverDown"] not in page.inner_text("body")
