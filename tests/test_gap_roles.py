"""A table which lacks rows is said to everybody, and the way to build it anew is
offered to who may run it."""

# ruff: noqa: F811

from urllib.parse import urljoin, urlsplit

import pytest

pytest.importorskip("playwright")

import test_gate_lists as lists  # noqa: E402
from editor_core import until  # noqa: E402
from playwright.sync_api import expect  # noqa: E402
from test_editor_menus import browser, editor  # noqa: E402,F401
from test_new_tables_screens import consent, renamed  # noqa: E402

from icebrewer import access, storage  # noqa: E402

SAID = "demo.blocks: 1 뒤 행이 일부 없어요."
ROLES = {
    "viewer": access.ROLES["viewer"],
    "edit_without_run": access.closed(["jobs.edit"]),
    "editor": access.ROLES["editor"],
}


def lacks(root):
    table = storage.catalog(root).load_table("demo.blocks")
    return "icebrewer.collect.gap" in table.current_snapshot().summary.additional_properties


def test_building_anew_is_offered_to_who_may_run(tmp_path, browser, monkeypatch):
    renamed(tmp_path, monkeypatch)
    with editor(tmp_path, browser, "ko") as page:
        page.goto(urljoin(page.url, "/?file=feed.yaml"))
        page.locator("#go").click()
        modal = page.locator("#tablesConfirm")
        modal.get_by_label("아니요, 다른 단계예요").check()
        modal.locator('[data-given="from-now"]').click()
        consent(page)
        until(page, lambda: lacks(tmp_path))
        expect(page.locator("#gapSaid")).to_contain_text(SAID)
        split = urlsplit(page.url)
        origin = f"{split.scheme}://{split.netloc}"
        for role, ticks in ROLES.items():
            monkeypatch.setitem(lists.ROLES, role, ticks)
            walk = lists.Walk(browser, origin, role)
            walk.context.add_cookies([{"name": "lang", "value": "ko", "url": origin}])
            runs = lists.allows(role, "run")
            try:
                walk.open("/jobs", "small.warnText")
                expect(walk.page.locator("small.warnText")).to_contain_text(SAID)
                assert walk.page.locator("small.warnText a").count() == runs, role
                walk.open("/history", "#runs tbody tr")
                walk.page.locator('a[href*="run="]').first.click()
                expect(walk.page.locator("#gaps")).to_contain_text(SAID)
                assert walk.page.locator("#gaps a").count() == runs, role
                if lists.allows(role, "save"):
                    walk.open("/?file=feed.yaml&rebuild", ".colGaps")
                    button = walk.page.locator('[data-f="colStep:anew"]')
                    assert button.count() == runs, role
                assert not walk.errors, walk.errors
            finally:
                walk.close()
