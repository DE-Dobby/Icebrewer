"""The preview and run history dialogs in a real browser."""

import pytest
from history_core import history, run_view

from icebrewer import i18n
from editor_core import preview
from test_editor_menus import browser, editor  # noqa: F401
from test_editor_run_date import dated_job, run

LANGS = pytest.mark.parametrize("lang", ["en", "ko"])

APPEND = """collect:
  a: a.csv
serve:
  qa.ids: {from: a, mode: append, check: {unique: id}}
"""

# Two checks fail, so the two tables behind them cannot run.
TWO_FAILURES = """collect:
  a: a.csv
serve:
  qa.first: {from: a, mode: overwrite, check: {unique: id}}
  qa.second: {from: a, mode: overwrite, check: {not_null: [name]}}
"""


def project(tmp_path, job, rows):
    (tmp_path / "orders.yaml").write_text(job)
    (tmp_path / "a.csv").write_text(rows)


def run_now(page):
    with page.expect_response("**/run"):
        page.click("#go")
    page.locator("#go:enabled").wait_for()


def newest_run(page):
    history(page)
    run_view(page)


def at_top_right(page, dialog, close):
    box = page.locator(dialog).bounding_box()
    button = page.locator(close).bounding_box()
    assert button["x"] > box["x"] + box["width"] / 2
    assert button["y"] < box["y"] + 60


@LANGS
def test_preview_says_a_file_was_already_loaded(
    tmp_path, browser, lang  # noqa: F811
):
    project(tmp_path, APPEND, "id\n1\n2\n")
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        run_now(page)
        preview(page)
        said = page.locator("#previewErrors")
        assert "id" in said.inner_text()
        assert t["previewRepeated"] not in said.inner_text()
        page.click("#flowNext")
        assert t["previewRepeated"] in said.inner_text()
        page.click("#closeReport")
        # Other rows that repeat a loaded key are not the same file.
        (tmp_path / "a.csv").write_text("id\n1\n3\n")
        preview(page)
        assert said.count() and not page.locator("#flowNext").count()
        assert t["previewRepeated"] not in page.inner_text("#report")


@LANGS
def test_history_names_every_failed_step_and_opens_preview(
    tmp_path, browser, lang  # noqa: F811
):
    project(tmp_path, TWO_FAILURES, "id,name\n1,\n1,b\n")
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/run"):
            page.click("#go")
        page.locator("#repair").wait_for()
        newest_run(page)
        banner = page.inner_text("#stoppedAt b")
        assert banner.startswith(t["historyStoppedAt"].split("{")[0])
        assert len(banner.split(", ")) == 2
        rows = page.locator("#steps tr.failedRow")
        assert rows.count() == 2
        assert not rows.filter(has_text="qa.").count()
        status = rows.first.locator("td").nth(1)
        assert status.evaluate("e=>getComputedStyle(e).color") == "rgb(194, 26, 71)"
        page.locator("#steps .examples a").first.click()
        page.locator("#report[open]").wait_for()


@LANGS
def test_history_preview_uses_that_runs_date(
    tmp_path, browser, lang  # noqa: F811
):
    days = dated_job(tmp_path)
    job = tmp_path / "orders.yaml"
    job.write_text(
        job.read_text().replace(
            "date_column: order_date", "date_column: order_date, check: {unique: n}"
        )
    )
    (tmp_path / "orders.csv").write_text(
        "order_id,order_date,n\n" + f"1,{days[2]},7\n2,{days[2]},7\n"
    )
    with editor(tmp_path, browser, lang) as page:
        run(page, days[2])
        newest_run(page)
        with page.expect_request("**/flow") as asked:
            page.locator("#steps .examples a").first.click()
        assert asked.value.post_data_json["date"] == str(days[2])
        page.locator("#report[open]").wait_for()


@LANGS
def test_preview_does_not_repeat_the_day_table(
    tmp_path, browser, lang  # noqa: F811
):
    days = dated_job(tmp_path)
    (tmp_path / "orders.csv").write_text(f"order_id,order_date\n1,{days[0]}\n")
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        preview(page)
        does = page.inner_text("#report .does")
        assert does.count(str(days[0])) == 1
        assert t["flowNewTable"].split("{")[0] not in does
    # Without a day table the numbers stay.
    project(tmp_path, APPEND, "id\n1\n2\n")
    with editor(tmp_path, browser, lang) as page:
        preview(page)
        assert t["flowNewTable"].split("{")[0] in page.inner_text("#report .does")
        page.click("#report [data-view=about]")
        assert t["incoming"] in page.inner_text("#report .stats")


@LANGS
def test_close_is_at_the_top_right(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, APPEND, "id\n1\n2\n")
    with editor(tmp_path, browser, lang) as page:
        preview(page)
        at_top_right(page, "#report", "#closeReport")
        page.click("#closeReport")
        page.click("#rdChip")
        at_top_right(page, "#rdPanel", "#rdClose")
        page.click("#rdClose")
        page.locator(".lb").first.click()
        page.click("[data-t=file]")
        page.click("#browseFiles")
        page.locator(".chooserItem").first.wait_for()
        at_top_right(page, "#chooser", "#chooserClose")


@pytest.mark.parametrize("how", ["button", "Escape"])
def test_closing_the_preview_returns_focus_to_its_button(
    tmp_path, browser, how  # noqa: F811
):
    project(tmp_path, APPEND, "id\n1\n2\n")
    with editor(tmp_path, browser, "en") as page:
        preview(page)
        if how == "button":
            page.click("#closeReport")
        else:
            page.keyboard.press("Escape")
        page.locator("#verify:focus").wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_arrow_from_the_filter_goes_to_what_it_found(
    tmp_path, browser, lang  # noqa: F811
):
    project(tmp_path, APPEND, "id\n1\n")
    (tmp_path / "zebra.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, lang) as page:
        page.locator(".lb").first.click()
        page.click("[data-t=file]")
        page.click("#browseFiles")
        page.locator(".chooserItem").first.wait_for()
        page.fill("#chooser input", "zebra")
        page.locator(".chooserItem", has_text="zebra").wait_for()
        page.keyboard.press("ArrowDown")
        assert "zebra" in page.evaluate("document.activeElement.textContent")
