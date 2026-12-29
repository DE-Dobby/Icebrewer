"""The drawer of files and tables at the upper left of the flow."""
# ruff: noqa: F811

import pytest

from icebrewer import i18n
from editor_core import (  # noqa: F401  (browser is a fixture)
    browser, editor, step, steps,
)

JOB = """collect:
  a: a.csv
serve:
  qa.ids: {from: a, mode: append}
"""


def project(root):
    (root / "orders.yaml").write_text(JOB)
    (root / "a.csv").write_text("id\n1\n")
    (root / "data").mkdir()
    (root / "data" / "people.csv").write_text("id\n1\n")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_file_of_a_folder_becomes_a_source(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        asked = []
        page.on("request", lambda r: asked.append(r.url.rsplit("/", 1)[-1]))
        step(page, "a")
        assert "folder" not in asked and "editor-files.js" not in asked
        page.click("#filesButton")
        page.locator("#filesDrawer .drFolder").click()
        page.locator("#filesDrawer .drItem", has_text="people.csv").click()
        page.locator('#cv .n[data-k="people"]').wait_for()
        assert page.locator('#ins [data-c="0"]').input_value() == "data/people.csv"
        # One undo takes the step back with what it reads.
        page.locator("#cv").click(position={"x": 600, "y": 500})
        page.keyboard.press("Control+z")
        assert not page.locator('#cv .n[data-k="people"]').count()
        page.click('#filesDrawer [data-drawer="tables"]')
        page.locator("#filesDrawer .drList", has_text=t["filesEmptyCatalog"]).wait_for()
        page.click('#filesDrawer [data-drawer="files"]')
        page.fill("#filesSearch", "peo")
        page.locator("#filesDrawer .drItem", has_text="data/people.csv").wait_for()
        page.fill("#filesSearch", "zzz")
        page.locator("#filesDrawer .drList", has_text=t["filesNoMatch"]).wait_for()
        page.click("#filesClose")
        assert not page.locator("#filesDrawer").count()


def test_a_file_dragged_onto_the_flow_becomes_a_source(tmp_path, browser):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        step(page, "a")
        page.click("#filesButton")
        item = page.locator('#filesDrawer .drItem[data-value="a.csv"]')
        item.drag_to(page.locator("#vw"), target_position={"x": 700, "y": 300})
        page.locator('#cv .n[data-k="a_2"]').wait_for()


def test_the_drawer_says_that_a_list_failed_and_asks_again(tmp_path, browser):
    t = i18n.strings("en")
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        step(page, "a")
        page.route("**/folder", lambda route: route.abort())
        page.click("#filesButton")
        page.locator("#filesDrawer .error", has_text=t["filesFailed"]).wait_for()
        page.unroute("**/folder")
        page.locator("#filesDrawer .bt", has_text=t["filesRetry"]).click()
        page.locator("#filesDrawer .drItem", has_text="a.csv").wait_for()
