"""The editor's choice for a source which gained a column."""
# ruff: noqa: F811

import pytest

from icebrewer import i18n, jobs, storage
from editor_core import browser, editor, kept, open_step, preview, saved, until  # noqa: F401

JOB = """collect:
  orders: orders.csv
serve:
  shop.orders:
    from: orders
    mode: append
"""
ADD = "    new_columns: add\n"
MORE = "id,amount,coupon\n4,40,WELCOME\n5,50,\n"


def project(root, extra=""):
    path = root / "orders.yaml"
    path.write_text(JOB + extra)
    (root / "orders.csv").write_text("id,amount\n1,10\n2,20\n3,30\n")
    jobs.apply(root, path, "orders", JOB + extra)
    jobs.run(root, "orders")
    (root / "orders.csv").write_text(MORE)
    return path


def table(root):
    return storage.catalog(root).load_table("shop.orders")


def rows(root):
    return table(root).scan().to_arrow().sort_by("id").to_pylist()


def settings(page):
    open_step(page, "publish")
    page.locator("#tsNew").wait_for()


def radio(page, value):
    return page.locator(f'[data-new-columns="{value}"]')


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_refused_load_says_one_reason_before_and_after_a_reload(tmp_path, browser, lang):
    project(tmp_path)
    words = i18n.strings(lang)
    reason = words["whyNewColumns"].format(new="coupon")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        card = page.locator(".n.failed[data-k=publish]")
        card.wait_for()
        said = []
        for reload in (False, True):
            if reload:
                page.reload()
                card.wait_for()
            card.click()
            error = page.locator("#ins p.error").first
            error.wait_for()
            said.append((error.inner_text(), card.get_attribute("title")))
        assert said[0] == said[1]
        assert reason in said[0][0]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_choose_preview_and_run(tmp_path, browser, lang):
    path = project(tmp_path)
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        settings(page)
        assert "coupon" in page.locator("#tsGained").inner_text()
        assert radio(page, "stop").is_checked()
        radio(page, "add").check()
        assert words["ncAddRows"].format(rows=3) in page.locator("#tsNew").inner_text()
        page.click("#save")
        saved(page)
        assert path.read_text() == JOB + ADD
        preview(page, "publish")
        said = page.locator("#report .pvStep .ncSay")
        said.wait_for()
        assert "coupon" in said.inner_text()
        assert words["ncEarlier"].format(rows=3) in said.inner_text()
        # The line at the top says it too, and the column is marked among rows.
        assert "coupon" in page.locator("#previewErrors").inner_text()
        head = page.locator("#report .pvRows th", has_text="coupon")
        assert words["flowColumnNew"] in head.inner_text()
        assert len(rows(tmp_path)) == 3
        # A second click while the run starts loads once.
        page.locator("#loadNow").dblclick()
        until(page, lambda: len(table(tmp_path).snapshots()) == 2)
        history = words["ncHistory"].format(columns="coupon")
        open_step(page, "publish")
        page.get_by_text(words["snapshot"], exact=True).click()
        page.locator(".sn", has_text=history).wait_for()
        assert len(table(tmp_path).snapshots()) == 2
        # The table step then says what the run added, and no longer that it came in.
        settings(page)
        assert words["addedColumns"] + " · coupon" in page.locator("#tsAdded").inner_text()
        assert not page.locator("#tsGained").count()
    assert [r["coupon"] for r in rows(tmp_path)] == [None] * 3 + ["WELCOME", None]


def test_clicked_back_and_forth(tmp_path, browser):
    path = project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        for _ in range(7):
            radio(page, "add").check()
            radio(page, "stop").check()
        radio(page, "add").check()
        page.click("#save")
        saved(page)
        assert path.read_text() == JOB + ADD
    assert len(rows(tmp_path)) == 3


def test_stop_takes_the_line_out_again(tmp_path, browser):
    path = project(tmp_path, ADD)
    jobs.run(tmp_path, "orders")
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        # The column is in the table now, so no count of rows is promised.
        words = i18n.strings("en")
        assert words["ncAddEarlier"] in page.locator("#tsNew").inner_text()
        radio(page, "stop").check()
        page.click("#save")
        saved(page)
        assert path.read_text() == JOB


def test_written_stop_stays(tmp_path, browser):
    path = project(tmp_path, "    new_columns: stop\n")
    (tmp_path / "orders.csv").write_text("id,amount\n4,40\n")
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "publish")
        page.locator("#tsStatus .tsOk").wait_for()
        assert not page.locator("#tsNew").count()
        page.fill("#nm", "Orders")
        page.click("#save")
        saved(page)
        assert "new_columns: stop" in path.read_text()


def test_undo_redo_reload_and_language(tmp_path, browser):
    path = project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        radio(page, "add").check()
        kept(page)
        # Outside the radio, so that the keys reach the page.
        page.locator("#tsNew").evaluate("() => document.activeElement.blur()")
        page.keyboard.press("ControlOrMeta+z")
        page.wait_for_function(
            "() => document.querySelector('[data-new-columns=stop]')?.checked"
        )
        page.keyboard.press("ControlOrMeta+Shift+z")
        page.wait_for_function(
            "() => document.querySelector('[data-new-columns=add]')?.checked"
        )
        kept(page)
        page.reload()
        settings(page)
        assert radio(page, "add").is_checked()
        page.context.add_cookies(
            [dict(name="lang", value="ko", url=page.url.split("?")[0])]
        )
        page.goto(page.url.replace("lang=en", "lang=ko"))
        settings(page)
        assert radio(page, "add").is_checked()
        assert path.read_text() == JOB


def test_refused_save_and_a_second_tab(tmp_path, browser):
    path = project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        radio(page, "add").check()
        page.route("**/save", lambda sent: sent.fulfill(json={"error": "refused here"}))
        page.click("#save")
        page.locator("#alert", has_text="refused here").wait_for()
        assert radio(page, "add").is_checked()
        assert path.read_text() == JOB
        page.unroute("**/save")
        kept(page)
        other = page.context.new_page()
        other.goto(page.url)
        settings(other)
        page.click("#save")
        saved(page)
        assert path.read_text() == JOB + ADD
        # The other tab holds the file as it was: it must not undo the save.
        other.bring_to_front()
        if other.locator("#save").is_enabled():
            other.click("#save")
            other.wait_for_timeout(1000)
        assert path.read_text() == JOB + ADD


def test_no_change_while_the_preview_is_on_its_way(tmp_path, browser):
    project(tmp_path)
    held = []
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        radio(page, "add").check()
        page.route("**/flow", lambda sent: held.append(sent))
        page.click("#verify")
        until(page, lambda: held)
        # The answer must be for the choice which is on the screen.
        assert page.locator("#report:modal").count()
        held[0].continue_()
        page.locator("#report #previewErrors", has_text="coupon").wait_for()
        assert len(rows(tmp_path)) == 3
        assert len(table(tmp_path).snapshots()) == 1
