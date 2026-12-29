"""A number out of range stays in its box, is not applied, and the panel says the limit."""

import pytest
import yaml

from icebrewer import i18n
from editor_panels import Drafts
from test_editor_menus import browser, editor  # noqa: F401
from test_editor_tidy import field, project

JOB = """collect:
  docs: {path: "*.txt"}
  remote: {connection: sales, table: public.orders, row_limit: 10}
transform:
  pieces: {from: docs, split: 100}
serve:
  s.p: {from: pieces, mode: overwrite}
run_date: {days_ago: 1, timezone: UTC}
"""


def panel(page, step):
    page.locator(f'#cv .n[data-k="{step}"]').click()
    page.wait_for_selector("#stepBar", state="attached")


@pytest.mark.parametrize(
    "step,index,typed,least",
    [
        ("pieces", 0, "0", 1),
        ("pieces", 0, "1.5", 1),
        ("pieces", 1, "-1", 0),
        ("remote", 3, "0", 1),
    ],
)
def test_panel_number_says_its_limit(tmp_path, browser, step, index, typed, least):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB)
    with editor(tmp_path, browser, "en") as page:
        panel(page, step)
        box = page.locator(f'#ins [data-c="{index}"]')
        if not box.is_visible():
            page.locator("#ins details > summary").first.click()
        box.fill(typed)
        hint = page.locator("#ins .fieldError", has_text=f"{least} or more")
        hint.wait_for()
        assert box.input_value() == typed
        assert box.get_attribute("aria-invalid") == "true"
        page.locator("#save").click()
        assert f"{least} or more" in page.locator("#alert").inner_text()
        assert (tmp_path / "orders.yaml").read_text() == JOB
        box.fill("5")
        page.wait_for_function("() => !document.querySelector('#ins [data-number-bad]')")
        assert page.locator("#ins .fieldError", has_text="or more").count() == 0


@pytest.mark.parametrize("typed", ["400", "1000", "3660"])
def test_days_ago_out_of_range_is_not_applied(tmp_path, browser, typed):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB)
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        page.locator("#rdChip").click()
        page.locator("#rdKind").select_option("n")
        box = page.locator("#rdAgo")
        box.select_text()
        page.keyboard.type(typed)
        page.keyboard.press("Tab")
        assert box.input_value() == typed
        assert "from 0 to 366" in page.locator("#rdAgoLimit").inner_text()
        assert drafts.state()["run_date"]["days_ago"] == 2
        page.keyboard.press("Escape")
        page.locator("#go").click()
        assert page.locator("#rdPanel").is_visible()
        assert box.input_value() == typed
        box.fill("30")
        box.press("Tab")
        assert page.locator("#rdAgoLimit").is_hidden()
        page.wait_for_function("() => !document.querySelector('#alert')?.innerText")
        assert drafts.state()["run_date"]["days_ago"] == 30
    assert yaml.safe_load((tmp_path / "orders.yaml").read_text())["run_date"]["days_ago"] == 1


@pytest.mark.parametrize("lang,said", [("en", "from 1 to 9999"), ("ko", "1부터 9999까지")])
def test_parallel_number_says_its_limit(tmp_path, browser, lang, said):  # noqa: F811
    with editor(tmp_path, browser, lang) as page:
        page.goto(page.url.split("?")[0] + "connections")
        page.wait_for_selector("#parallelMode")
        page.locator("#parallelMode").select_option("custom")
        box = page.locator("#parallelValue")
        for typed in ["10000", "1.5", "0", ""]:
            box.fill(typed)
            page.locator("#saveParallel").click()
            assert said in page.locator("#parallelStatus").inner_text(), typed
            assert box.input_value() == typed
            assert box.get_attribute("aria-invalid") == "true"
        box.fill("3")
        assert page.locator("#parallelStatus").inner_text() == ""


@pytest.mark.parametrize("part,typed", [("scale", "1.5"), ("precision", "40")])
def test_tidy_decimal_size_stays_as_typed(tmp_path, browser, part, typed):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        page.locator(".n[data-k=paid]").press("+")
        page.locator(".mn section").first.locator("button").first.press("Enter")
        page.locator("#tidy .tidyRow").first.wait_for()
        field(page, "type:amount").select_option("decimal")
        box = field(page, f"{part}:amount")
        box.fill(typed)
        assert box.input_value() == typed
        said = page.locator("#tidy").inner_text()
        assert i18n.strings("en")["tidyBadDecimal"] in said
        assert drafts.step()["columns"]["amount"]["type"].count(typed) == 1
