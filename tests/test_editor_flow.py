"""The preview window: which step and rows it opens on, how it leads to what
needs a look, how a long calculation looks, and that the graph stays as it was."""
# ruff: noqa: F811

import pytest

from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, calculated, card, editor, frames, idle, preview, until, view,
)
from icebrewer import i18n, storage

LANGS = ["en", "ko"]


def expect(found):
    from playwright.sync_api import expect  # Tests are collected without it.

    return expect(found)


JOB = """collect:
  orders: orders.csv
  members: members.csv
transform:
  paid: {from: orders, filter: status = 'paid'}
  named: {join: [paid, members], by: member, how: left}
  sums: {from: named, group_by: grade, metrics: {total: sum(amount)}}
serve:
  qa.sums: {from: sums, mode: overwrite, check: {not_null: [total]}}
"""

# Files of more than 1,000 bytes are large. A filter waits while "hold" exists.
LARGE = """
import time
from pathlib import Path
from icebrewer import engine, step_input
step_input.SMALL = 1000
transform = engine.transform
def held(step, *args, **kwargs):
    while step["type"] == "filter" and Path("hold").exists():
        time.sleep(.02)
    return transform(step, *args, **kwargs)
engine.transform = held
"""


def project(root, job=JOB, large=False):
    rows = ["1,a,paid,10", "2,b,cancelled,20", "3,x,paid,30", "4,,paid,40", "5,a,paid,50"]
    if large:
        rows += [f"{i},b,paid,1" for i in range(6, 3001)]
    (root / "orders.csv").write_text("id,member,status,amount\n" + "\n".join(rows) + "\n")
    (root / "members.csv").write_text("member,grade\na,gold\nb,silver\n")
    (root / "orders.yaml").write_text(job)


# The rows of a table by their key: one is new, one is changed, one stays.
UPSERT = """collect:
  orders: orders.csv
serve:
  qa.orders: {from: orders, mode: upsert, key: id}
"""


def listed(page, key):
    return page.locator(f'#report .pvSteps [data-k="{key}"]')


def mark(page, key):
    return listed(page, key).locator("small")


def figure(page, key):
    return listed(page, key).locator(".c")


def views(page):
    return page.locator("#report .pvViews button").evaluate_all(
        "all => all.map(b => b.dataset.view)"
    )


def cells(page):
    """The rows which are shown, without the head."""
    page.locator("#report .pvRows thead").wait_for()
    return page.locator("#report .pvRows tbody tr").evaluate_all(
        "all => all.map(r => [...r.cells].map(c => c.textContent.trim()))"
    )


def places(page):
    """Where everything of the window is on the screen, but for the bar."""
    return page.evaluate(
        "() => {document.querySelector('#report .pvSteps').scrollTop = 0;"
        "return [...document.querySelectorAll('#report .pvHead button, #report .pvLine,"
        " #report .pvSteps button, #report .pvStep h3, #report .pvViews button,"
        " #report .pvRows')].map(e => {const r = e.getBoundingClientRect();"
        "return [r.x, r.y, r.height].map(Math.round)})}"
    )


@pytest.mark.parametrize("lang", LANGS)
def test_the_window_opens_on_what_changes_in_the_first_table(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, UPSERT)
    orders = tmp_path / "orders.csv"
    orders.write_text("id,amount\n1,10\n2,20\n")
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/run"):
            page.click("#go")
        idle(page)
        orders.write_text("id,amount\n1,10\n2,25\n3,30\n")
        before = page.inner_html("#cv")
        preview(page)
        assert page.inner_text("#previewTitle") == t["preview"]
        assert t["notLoaded"] in page.inner_text("#report header")
        # There is nothing to look at, so there is no line about it.
        assert not page.locator("#report .pvLine").count()
        assert listed(page, "publish").get_attribute("aria-pressed") == "true"
        expect(figure(page, "publish")).to_have_text("3" + t["rows"])
        said = f"{t['flowAdded'].format(n=1)} · {t['flowChanged'].format(n=1)}"
        expect(mark(page, "publish")).to_have_text(said)

        assert views(page) == ["changes", "same", "about"]
        assert cells(page) == [[t["diffChanged"], "2", "20 25"], [t["diffAdded"], "3", "30"]]
        changed = page.locator("#report .pvRows td.changed")
        assert changed.locator("s").inner_text() == "20"
        page.click('#report [data-view="same"]')
        until(page, lambda: cells(page) == [["1", "10"]])
        # The cards say nothing of it, and Preview wrote nothing.
        page.keyboard.press("Escape")
        frames(page)
        assert page.inner_html("#cv") == before
        table = storage.catalog(tmp_path).load_table("qa.orders")
        assert table.scan().to_arrow()["amount"].to_pylist() == [10, 20]


@pytest.mark.parametrize("lang", LANGS)
def test_each_step_has_the_views_which_mean_something_there(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        preview(page)
        n = lambda count: f"{count}{t['rows']}"
        groups = page.locator("#report .pvSteps h4").all_inner_texts()
        assert [g.lower() for g in groups] == [t[k].lower() for k in ("table", "collect", "transform")]
        expect(figure(page, "orders")).to_have_text(n(5))
        expect(figure(page, "paid")).to_have_text(n(4))
        expect(mark(page, "paid")).to_have_text(t["flowRemoved"].format(n=1))
        # A left join drops nothing: it is not said to.
        expect(mark(page, "named")).to_have_text(t["flowUnmatched"].format(n=2))
        expect(figure(page, "verify")).to_have_text(t["flowPassed"])

        for key, found in dict(
            orders=["rows"], paid=["rows", "removed"], named=["rows", "unmatched_left"],
            sums=["rows"], verify=["rows"], publish=["changes", "about"],
        ).items():
            listed(page, key).click()
            assert views(page) == found, key
        listed(page, "paid").click()
        page.click('#report [data-view="removed"]')
        until(page, lambda: cells(page) == [["2", "b", "cancelled", "20"]])


@pytest.mark.parametrize("lang", LANGS)
def test_the_alert_leads_to_its_rows(tmp_path, browser, lang):
    t = i18n.strings(lang)
    # A filter which nothing uses is the second thing to look at.
    project(tmp_path, JOB.replace("  sums:", "  spare: {from: paid, filter: amount > 10}\n  sums:"))
    with editor(tmp_path, browser, lang) as page:
        preview(page)
        said = page.locator("#previewErrors")
        assert t["flowAlerts"].format(n=2) in said.inner_text()
        assert t["flowAlertUnmatched"].format(name="named", n=2) in said.inner_text()
        page.click("#flowGo")
        assert listed(page, "named").get_attribute("aria-pressed") == "true"
        until(page, lambda: [r[:4] for r in cells(page)] == [["3", "x", "paid", "30"], ["4", t["flowEmpty"], "paid", "40"]])
        page.click("#flowNext")
        assert f"spare · {t['unwired']}" in said.inner_text()
        assert listed(page, "spare").get_attribute("aria-pressed") == "true"
        assert "2/2" in page.inner_text("#report .turn")
        page.click("#flowNext")
        assert listed(page, "named").get_attribute("aria-pressed") == "true"


@pytest.mark.parametrize("lang", LANGS)
def test_a_large_file_shows_its_start_and_then_all(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, large=True)
    with editor(tmp_path, browser, lang, LARGE) as page:
        preview(page, "orders")
        expect(figure(page, "orders")).to_have_text("1,000" + t["rows"])
        # Numbers which the rest of the file changes are not shown.
        expect(mark(page, "paid")).to_have_text(t["flowPart"])
        expect(mark(page, "sums")).to_have_text(t["flowColumnsOnly"])
        # The small partner was read to its end, so the missing ones are certain.
        said = t["flowAlertHead"].format(name="named", n="1,000", m=2)
        assert said in page.inner_text("#previewErrors")
        expect(page.locator("#flowState")).to_have_text(t["flowPartOf"].format(n="1,000"))
        # Nothing is claimed of the table. It says why, and offers the rest.
        listed(page, "publish").click()
        expect(mark(page, "publish")).to_have_text(t["flowNeedsAll"])
        expect(figure(page, "publish")).to_have_text("")
        assert t["flowPartOfTable"].format(n="1,000") in page.inner_text("#report .pvStep")
        assert "changes" not in views(page)

        page.locator("#report .pvStep button", has_text=t["flowFull"]).click()
        expect(figure(page, "orders")).to_have_text("3,000" + t["rows"])
        expect(figure(page, "sums")).to_have_text("3" + t["rows"])
        expect(page.locator("#flowState")).to_have_text(t["flowWhole"])
        expect(mark(page, "publish")).to_have_text(t["flowAdded"].format(n=3))
        assert len(cells(page)) == 3


@pytest.mark.parametrize("width", [390, 1080, 1280])
def test_a_long_calculation_moves_nothing(tmp_path, browser, width):
    t = i18n.strings("ko")
    project(tmp_path, large=True)
    with editor(tmp_path, browser, "ko", LARGE) as page:
        page.set_viewport_size({"width": width, "height": 800})
        preview(page, "orders")
        seen = cells(page)
        before = places(page)
        said = page.evaluate_handle(
            """() => {
              const all = [];
              new MutationObserver(() => {
                const text = document.getElementById('flowSaid').textContent;
                if (text && all.at(-1) !== text) all.push(text);
              }).observe(document.getElementById('flowSaid'), {subtree: true, childList: true, characterData: true});
              return all;
            }"""
        )
        hold = tmp_path / "hold"
        hold.touch()
        page.locator("#flowAll").focus()
        page.keyboard.press("Enter")
        expect(figure(page, "paid")).to_have_text(t["flowCalculating"])
        expect(page.locator("#report .pvBar")).to_have_count(1)
        assert places(page) == before
        expect(page.locator("#flowState")).to_contain_text("paid")
        expect(page.locator("#flowState")).to_contain_text(t["flowSeconds"].format(n=1))
        # What is finished can be looked at while the rest is calculated.
        expect(figure(page, "orders")).to_have_text("3,000" + t["rows"])
        until(page, lambda: len(cells(page)) > 100)
        listed(page, "members").click()
        until(page, lambda: cells(page) == [["a", "gold"], ["b", "silver"]])
        listed(page, "orders").click()
        until(page, lambda: cells(page) == seen)
        assert places(page) == before
        hold.unlink()
        expect(page.locator("#flowState")).to_have_text(t["flowWhole"])
        frames(page)
        assert places(page) == before
        assert said.json_value() == [t["flowStarted"], t["flowDone"]]


@pytest.mark.parametrize("lang", LANGS)
def test_stop_goes_back_at_once(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, large=True)
    with editor(tmp_path, browser, lang, LARGE) as page:
        preview(page, "orders")
        shown = len(cells(page))
        hold = tmp_path / "hold"
        hold.touch()
        # The second click of a double click does not stop it.
        page.locator("#flowAll").dblclick(delay=20)
        page.locator("#flowStop").wait_for()
        page.wait_for_timeout(600)
        page.click("#flowStop")
        # The server still holds the step. The page does not wait for it.
        expect(page.locator("#flowState")).to_have_text(t["flowPartOf"].format(n="1,000"), timeout=1000)
        expect(page.locator("#flowSaid")).to_have_text(t["flowStopped"])
        assert len(cells(page)) == shown
        expect(mark(page, "paid")).to_have_text(t["flowPart"])
        hold.unlink()
        # Later than the second press of a double click, which is not heard.
        page.wait_for_timeout(600)
        # The next one is not confused by the one which was stopped.
        page.click("#flowAll")
        expect(figure(page, "orders")).to_have_text("3,000" + t["rows"])


def test_closing_stops_the_calculation(tmp_path, browser):
    project(tmp_path, large=True)
    with editor(tmp_path, browser, "en", LARGE) as page:
        preview(page)
        hold = tmp_path / "hold"
        hold.touch()
        page.click("#flowAll")
        page.locator("#flowStop").wait_for()
        with page.expect_request("**/flow_stop"):
            page.keyboard.press("Escape")
        page.locator("#report").wait_for(state="hidden")
        hold.unlink()
        preview(page)
        expect(figure(page, "orders")).to_have_text("1,000 rows")


def test_a_short_calculation_shows_no_loading(tmp_path, browser):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        # The first one may load libraries. The second one is only the work.
        preview(page)
        page.click("#closeReport")
        page.evaluate(
            """() => {window.loading = 0; new MutationObserver(() => {
              if (document.querySelector('.pvBar, #flowStop')) window.loading++;
            }).observe(document.body, {subtree: true, childList: true, attributes: true})}"""
        )
        with page.expect_response("**/flow") as answer:
            page.click("#verify")
        took = answer.value.request.timing["responseEnd"]
        calculated(page)
        assert took > 250 or not page.evaluate("window.loading")


def test_reduced_motion_moves_nothing(tmp_path, browser):
    project(tmp_path, large=True)
    with editor(tmp_path, browser, "en", LARGE) as page:
        page.emulate_media(reduced_motion="reduce")
        preview(page)
        hold = tmp_path / "hold"
        hold.touch()
        page.click("#flowAll")
        # It is told in words, too.
        expect(figure(page, "paid")).to_have_text(i18n.strings("en")["flowCalculating"])
        running = "document.getAnimations().filter(a => a.playState === 'running').length"
        page.wait_for_function(running + " === 0", timeout=2000)
        hold.unlink()


@pytest.mark.parametrize("lang", LANGS)
def test_an_error_leads_to_its_settings(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, JOB.replace("status = 'paid'", "nothing > 1"))
    with editor(tmp_path, browser, lang) as page:
        preview(page)
        assert "bad" in mark(page, "paid").get_attribute("class")
        expect(mark(page, "sums")).to_have_text(t["flowBlocked"])
        # The rest of the graph was calculated, and Run waits for the repair.
        expect(figure(page, "members")).to_have_text("2" + t["rows"])
        assert page.is_disabled("#loadNow")
        listed(page, "sums").click()
        page.locator("#report .pvStep button", has_text="paid").click()
        assert "nothing" in page.inner_text("#report .pvStep .error")
        page.click("#flowFix")
        page.locator(".n.s[data-k=paid]").wait_for()
        assert view(page) == ["paid", "cfg"]
        assert not page.locator("dialog[open]").count()


@pytest.mark.parametrize("lang", LANGS)
def test_a_failed_check_shows_the_rows_which_fail(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, UPSERT.replace("key: id", "key: id, check: {not_null: [member]}"))
    with editor(tmp_path, browser, lang) as page:
        preview(page)
        expect(mark(page, "publish")).to_have_text(t["flowStopsTable"])
        page.click("#flowGo")
        assert listed(page, "verify").get_attribute("aria-pressed") == "true"
        until(page, lambda: [r[1:3] for r in cells(page)] == [["4", t["flowEmpty"]]])
        assert cells(page)[0][0] == t["not_null"]


@pytest.mark.parametrize("lang", LANGS)
def test_closing_gives_the_graph_back_as_it_was(tmp_path, browser, lang):
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 900, "height": 500})
        card(page, "named").click()
        page.locator("#vw").evaluate("e => e.scrollTo(30, 60)")
        frames(page)
        where = """() => [document.querySelector('.n.s').dataset.k, vw.scrollLeft, vw.scrollTop,
          getComputedStyle(cv).transform]"""
        before = page.evaluate(where)
        # From the settings of a card, the window stands on that step.
        page.click("#previewStep")
        calculated(page)
        assert listed(page, "named").get_attribute("aria-pressed") == "true"
        expect(listed(page, "named")).to_be_focused()
        listed(page, "orders").click()
        page.keyboard.press("Escape")
        page.locator("#report").wait_for(state="hidden")
        assert page.evaluate(where) == before
        expect(page.locator("#previewStep")).to_be_focused()
        # From the top it stands on the table, whatever is selected.
        page.locator("#verify").focus()
        page.keyboard.press("Enter")
        calculated(page)
        assert listed(page, "publish").get_attribute("aria-pressed") == "true"
        page.click("#closeReport")
        expect(page.locator("#verify")).to_be_focused()
        assert page.evaluate(where) == before


def test_the_list_is_walked_with_the_keyboard(tmp_path, browser):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        preview(page)
        order = page.locator("#report .pvSteps button").evaluate_all(
            "all => all.map(b => b.dataset.k)"
        )
        assert order[0] == "publish"
        for key in order[1:]:
            page.keyboard.press("ArrowDown")
            expect(listed(page, key)).to_be_focused()
            assert page.inner_text("#report .pvStep h3") == listed(page, key).get_attribute("title")
        page.keyboard.press("ArrowDown")
        expect(listed(page, order[-1])).to_be_focused()
        page.keyboard.press("Home")
        expect(listed(page, order[0])).to_be_focused()


@pytest.mark.parametrize("width", [390, 1280])
def test_many_steps_and_columns_scroll_by_themselves(tmp_path, browser, width):
    columns = [f"column_{i}" for i in range(24)]
    (tmp_path / "wide.csv").write_text(
        ",".join(columns) + "\n" + (",".join(map(str, range(24))) + "\n") * 60
    )
    steps = ["wide"] + [f"a_step_with_a_rather_long_name_{i}" for i in range(14)]
    (tmp_path / "orders.yaml").write_text(
        "collect: {wide: wide.csv}\ntransform:\n"
        + "".join(
            f"  {name}: {{from: {steps[i]}, filter: column_1 = 1}}\n"
            for i, name in enumerate(steps[1:])
        )
        + f"serve: {{qa.wide: {{from: {steps[-1]}, mode: overwrite}}}}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": width, "height": 800})
        preview(page, "wide")
        assert len(cells(page)) == 60
        scrolls = lambda part: page.locator("#report " + part).evaluate(
            "e => [e.scrollWidth > e.clientWidth, e.scrollHeight > e.clientHeight]"
        )
        assert scrolls(".pvRows") == [True, True]
        assert any(scrolls(".pvSteps"))
        for whole in ("#report", "#report .pvBody"):
            wide, high = page.locator(whole).evaluate(
                "e => [e.scrollWidth - e.clientWidth, e.scrollHeight - e.clientHeight]"
            )
            assert wide <= 0 and high <= 0, whole
        box = page.locator("#report").bounding_box()
        rows = page.locator("#report .pvRows").bounding_box()
        assert box["width"] >= width * 0.9 and box["height"] >= 700
        # The rows take the height which is left.
        assert box["y"] + box["height"] - rows["y"] - rows["height"] < 40
        # The names of the columns stay, with the type beside them.
        page.locator("#report .pvRows").evaluate("e => e.scrollTo(0, 400)")
        head = page.locator("#report .pvRows th").first.bounding_box()
        assert abs(head["y"] - rows["y"]) < 3 and head["height"] < 40


@pytest.mark.parametrize("lang", LANGS)
def test_a_run_from_the_window(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        preview(page)
        seen = {k: figure(page, k).inner_text() for k in ("orders", "paid", "named", "sums")}
        table = figure(page, "publish").inner_text()
        page.click("#loadNow")
        page.locator(".n.ok[data-k=publish]").wait_for()
        idle(page)
        # The run says the same of each step as the preview did.
        for key, rows in seen.items():
            assert card(page, key).locator("small span").last.inner_text() == rows, key
        # The rows without a grade are a group of their own.
        written = storage.catalog(tmp_path).load_table("qa.sums").scan().count()
        assert f"{written}{t['rows']}" == table == "2" + t["rows"]
        # The next preview compares with what was loaded.
        preview(page)
        assert views(page) == ["incoming", "about"] or "same" in views(page)


@pytest.mark.parametrize("lang", LANGS)
def test_an_unfinished_step_leaves_the_rest(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        # A filter without a condition, on its way between the join and its sums.
        add_step(page, "filt", "named", between=True)
        preview(page)
        expect(mark(page, "paid")).to_have_text(t["flowRemoved"].format(n=1))
        # It is not between the two before it is finished, so they still go on.
        expect(figure(page, "sums")).to_have_text("2" + t["rows"])
        page.locator("#report .pvSteps button", has_text=t["flowUnfinishedMark"]).click()
        assert t["flowUnfinished"] in page.inner_text("#report .pvStep")
        assert t["condNeedColumn"] in page.inner_text("#report .pvStep")


@pytest.mark.parametrize("lang", LANGS)
def test_a_lost_calculation_says_so_until_the_next(tmp_path, browser, lang):
    down = i18n.strings(lang)["serverDown"]
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.route("**/flow", lambda sent: sent.abort("connectionreset"))
        page.click("#verify")
        said = page.locator("#report .pvLine .error")
        expect(said).to_contain_text(down)
        with page.expect_response("**/progress"):
            pass
        frames(page)
        expect(said).to_contain_text(down)
        page.unroute("**/flow")
        page.click("#flowAgain")
        page.locator("#report .pvRows thead").wait_for()
        expect(said).to_have_count(0)
