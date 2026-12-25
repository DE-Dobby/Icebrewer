"""Preview on the graph: what the cards and the panel under it show before a
run, how a long calculation looks, and that none of it moves the graph."""
# ruff: noqa: F811

import pytest

from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, card, details, editor, frames, idle, open_step, undo,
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


def mark(page, key):
    return card(page, key).locator("small .mark")


def ready(page):
    """The answer is there and drawn."""
    page.locator(".dockRows thead, .dockBody .error, .dockBody button").first.wait_for()
    expect(page.locator(".flowBar")).to_have_count(0)


def places(page):
    """Where the cards, the lines and Run are on the screen."""
    return page.evaluate(
        "() => [...document.querySelectorAll('#cv .n, #sv .px, #go')].map(e => {"
        "const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round)})"
    )


def cells(page):
    return page.locator(".dockRows tbody tr").evaluate_all(
        "all => all.map(r => [...r.cells].map(c => c.textContent))"
    )


@pytest.mark.parametrize("lang", LANGS)
def test_preview_marks_the_cards_and_opens_no_dialog(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        frames(page)
        size = [spot[2:] for spot in places(page)]
        page.click("#verify")
        ready(page)
        # The graph is not made smaller to make room for the panel.
        assert [spot[2:] for spot in places(page)] == size
        assert not page.locator("dialog[open]").count()
        n = lambda count: f"{count}{t['rows']}"
        expect(mark(page, "orders")).to_have_text(n(5))
        expect(mark(page, "paid")).to_have_text(f"{n(4)} · {t['flowRemoved'].format(n=1)}")
        # A left join drops nothing: it is not said to.
        expect(mark(page, "named")).to_have_text(f"⚠ {n(4)} · {t['flowUnmatched'].format(n=2)}")
        assert "caution" in mark(page, "named").get_attribute("class")
        expect(mark(page, "publish")).to_have_text(t["flowBeforeTables"])

        # What needs a look comes first, and a choice of the user stays.
        card(page, "named").click()
        tab = page.locator('#dock [role="tab"][aria-selected="true"]')
        expect(tab).to_have_text(t["dockUnmatched"])
        expect(page.locator(".dockRows tbody tr")).to_have_count(2)
        assert cells(page) == [["3", "x", "paid", "30"], ["4", "NULL", "paid", "40"]]
        page.click('#dock [data-view="rows"]')
        expect(page.locator(".dockRows tbody tr")).to_have_count(4)
        card(page, "paid").click()
        page.click('#dock [data-view="removed"]')
        expect(page.locator(".dockRows tbody tr")).to_have_count(1)
        assert cells(page) == [["2", "b", "cancelled", "20"]]
        # Preview wrote no table.
        assert not storage.catalog(tmp_path).list_namespaces()


@pytest.mark.parametrize("lang", LANGS)
def test_details_compares_with_the_tables(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        details(page)
        page.locator("#report[open]").wait_for()
        assert not page.inner_text("#previewErrors")
        assert "qa.sums" in page.inner_text("#targets")
        page.keyboard.press("Escape")
        page.locator("#flowDetails:focus").wait_for()
        expect(mark(page, "verify")).to_have_text("✓ " + t["flowChecksPassed"].format(n=1))
        # A new calculation takes the place of what Details said.
        page.click("#verify")
        expect(mark(page, "publish")).to_have_text(t["flowBeforeTables"])


@pytest.mark.parametrize("lang", LANGS)
def test_a_large_file_shows_its_start_and_then_all(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, large=True)
    with editor(tmp_path, browser, lang, LARGE) as page:
        page.click("#verify")
        ready(page)
        expect(mark(page, "orders")).to_contain_text("1,000")
        # Numbers which the rest of the file changes are not shown.
        expect(mark(page, "paid")).to_have_text(t["flowPart"])
        expect(mark(page, "sums")).to_have_text(t["flowColumnsOnly"])
        expect(mark(page, "publish")).to_have_text(t["flowAfterFull"])
        # The small partner was read to its end, so the missing ones are certain.
        expect(mark(page, "named")).to_contain_text(t["flowHeadUnmatched"].format(n="1,000", m=2))
        expect(page.locator("#flowState")).to_have_text(t["flowPartOf"].format(n="1,000"))
        assert page.locator("#verify").get_attribute("data-does") == "all"

        page.click("#verify")
        expect(mark(page, "orders")).to_have_text("3,000" + t["rows"])
        expect(mark(page, "sums")).to_have_text("3" + t["rows"])
        expect(page.locator("#flowState")).to_have_text(t["flowWhole"])
        assert page.locator("#verify").get_attribute("data-does") == "again"


@pytest.mark.parametrize("width", [390, 1080, 1280])
def test_a_long_calculation_moves_nothing(tmp_path, browser, width):
    t = i18n.strings("ko")
    project(tmp_path, large=True)
    with editor(tmp_path, browser, "ko", LARGE) as page:
        page.set_viewport_size({"width": width, "height": 800})
        card(page, "orders").click()
        page.click("#verify")
        ready(page)
        frames(page)
        before = places(page)
        seen = cells(page)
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
        page.locator("#verify").focus()
        page.keyboard.press("Enter")
        page.locator(".n.calc[data-k=paid]").wait_for()
        assert places(page) == before
        assert page.locator(".n.calc").count() == 1
        assert page.locator("#sv .e.go").count() == 1
        expect(page.locator("#flowState")).to_contain_text("paid")
        expect(page.locator("#flowState")).to_contain_text(t["flowSeconds"].format(n=1))
        expect(mark(page, "orders")).to_have_text("3,000" + t["rows"])
        expect(mark(page, "sums")).to_have_text(t["flowWaits"])
        assert page.locator("#verify").get_attribute("data-does") == "stop"
        # The rows of the last answer stay, and Run can still be pressed.
        assert cells(page) == seen
        assert page.is_enabled("#go")
        hold.unlink()
        expect(page.locator("#flowState")).to_have_text(t["flowWhole"])
        frames(page)
        assert places(page) == before
        assert page.evaluate("document.activeElement.id") == "verify"
        assert said.json_value() == [t["flowStarted"], t["flowDone"]]


@pytest.mark.parametrize("lang", LANGS)
def test_stop_goes_back_at_once(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, large=True)
    with editor(tmp_path, browser, lang, LARGE) as page:
        page.click("#verify")
        ready(page)
        card(page, "orders").click()
        expect(page.locator(".dockRows tbody tr")).to_have_count(200)
        hold = tmp_path / "hold"
        hold.touch()
        # The second click of a double click does not stop it.
        page.locator("#verify").dblclick(delay=20)
        page.locator('#verify[data-does="stop"]').wait_for()
        page.locator(".n.calc").wait_for()
        page.wait_for_timeout(600)
        page.click("#verify")
        # The server still holds the step. The page does not wait for it.
        expect(page.locator("#flowState")).to_have_text(t["flowPartOf"].format(n="1,000"), timeout=1000)
        assert page.locator("#verify").get_attribute("data-does") == "all"
        expect(page.locator("#flowSaid")).to_have_text(t["flowStopped"])
        assert len(cells(page)) == 200
        expect(mark(page, "paid")).to_have_text(t["flowPart"])
        hold.unlink()
        # The next one is not confused by the one which was stopped.
        page.click("#verify")
        expect(mark(page, "orders")).to_have_text("3,000" + t["rows"])


def test_a_short_calculation_shows_no_loading(tmp_path, browser):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.route("**/flow", lambda sent: sent.continue_())
        page.evaluate(
            """() => {window.loading = 0; new MutationObserver(() => {
              if (document.querySelector('.flowBar, .n.calc, #verify[data-does="stop"]')) window.loading++;
            }).observe(document.body, {subtree: true, childList: true, attributes: true})}"""
        )
        page.click("#verify")
        ready(page)
        # The first one may load libraries. The second one is only the work.
        page.evaluate("window.loading = 0")
        with page.expect_response("**/flow") as answer:
            page.click("#verify")
        took = answer.value.request.timing["responseEnd"]
        frames(page)
        assert took > 250 or not page.evaluate("window.loading")


def test_reduced_motion_moves_nothing(tmp_path, browser):
    project(tmp_path, large=True)
    with editor(tmp_path, browser, "en", LARGE) as page:
        page.emulate_media(reduced_motion="reduce")
        page.click("#verify")
        ready(page)
        hold = tmp_path / "hold"
        hold.touch()
        page.click("#verify")
        page.locator(".n.calc").wait_for()
        running = "document.getAnimations().filter(a => a.playState === 'running').length"
        page.wait_for_function(running + " === 0", timeout=2000)
        # It is told in words, too.
        expect(mark(page, "paid")).to_have_text(i18n.strings("en")["flowCalculating"])
        hold.unlink()


@pytest.mark.parametrize("lang", LANGS)
def test_values_of_other_settings_are_marked(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.click("#verify")
        ready(page)
        open_step(page, "named")
        page.click('[data-f="how:inner"]')
        expect(mark(page, "named")).to_contain_text(t["flowOld"])
        expect(mark(page, "sums")).to_contain_text(t["flowOld"])
        # What comes before the change still holds.
        expect(mark(page, "paid")).not_to_contain_text(t["flowOld"])
        assert page.locator("#verify").get_attribute("data-does") == "preview"
        assert page.locator(".dockRows.old").count() == 1
        undo(page)
        expect(mark(page, "named")).not_to_contain_text(t["flowOld"])
        assert not page.locator(".dockRows.old").count()


@pytest.mark.parametrize("lang", LANGS)
def test_an_error_is_on_its_card_and_leads_there(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, JOB.replace("status = 'paid'", "nothing > 1"))
    with editor(tmp_path, browser, lang) as page:
        page.click("#verify")
        ready(page)
        page.locator(".n.failed[data-k=paid]").wait_for()
        expect(mark(page, "paid")).to_contain_text("✕")
        expect(mark(page, "sums")).to_have_text(t["flowBlocked"])
        # The rest of the graph was calculated.
        expect(mark(page, "members")).to_have_text("2" + t["rows"])
        card(page, "sums").click()
        page.locator(".dockBody button", has_text="paid").click()
        page.locator(".n.s[data-k=paid]").wait_for()
        assert "nothing" in page.inner_text(".dockBody .error")


def test_the_panel_is_resized_folded_and_remembered(tmp_path, browser):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.click("#verify")
        ready(page)
        height = lambda: page.locator("#dock").bounding_box()["height"]
        first = height()
        page.locator(".dockGrip").focus()
        page.keyboard.press("ArrowUp")
        assert height() == first + 24
        grip = page.locator(".dockGrip").bounding_box()
        page.mouse.move(400, grip["y"] + 4)
        page.mouse.down()
        page.mouse.move(400, grip["y"] - 36, steps=4)
        page.mouse.up()
        tall = height()
        assert first + 55 < tall < first + 75
        zoom = page.locator("#cv").evaluate("e => getComputedStyle(e).transform")
        page.click("#dockFold")
        assert height() == 40
        page.reload()
        page.click("#verify")
        page.locator("#dock.folded").wait_for()
        page.click("#dockFold")
        ready(page)
        assert height() == tall
        assert page.locator("#cv").evaluate("e => getComputedStyle(e).transform").split(",")[0] == zoom.split(",")[0]
        # As usual in a row of tabs, the arrows go between them.
        card(page, "named").click()
        page.locator('#dock [role="tab"][aria-selected="true"]').focus()
        page.keyboard.press("ArrowRight")
        expect(page.locator('#dock [data-view="rows"]')).to_be_focused()
        expect(page.locator('#dock [data-view="rows"]')).to_have_attribute("aria-selected", "true")


def test_a_run_takes_the_place_of_the_preview(tmp_path, browser):
    t = i18n.strings("en")
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.click("#verify")
        ready(page)
        page.click("#go")
        page.locator(".n.ok[data-k=publish]").wait_for()
        idle(page)
        assert not page.locator("#dock").count()
        sign = "e => getComputedStyle(e, '::before').content"
        for key in ("orders", "paid", "sums", "publish"):
            said = card(page, key).locator("small span:last-child")
            assert said.evaluate(sign) == '"✓ "', key
        # A run says the same of a step as the calculation did.
        expect(mark(page, "named")).to_contain_text(t["flowUnmatched"].format(n=2))
        # The rows without a grade are a group of their own.
        assert storage.catalog(tmp_path).load_table("qa.sums").scan().count() == 2


@pytest.mark.parametrize("lang", LANGS)
def test_an_unfinished_step_leaves_the_rest(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        # A filter without a condition, on its way between the join and its sums.
        add_step(page, "filt", "named", between=True)
        page.click("#verify")
        expect(mark(page, "paid")).to_contain_text(t["flowRemoved"].format(n=1))
        assert not page.locator("dialog[open]").count()
        # It is not between the two before it is finished, so they still go on.
        expect(mark(page, "sums")).to_have_text("2" + t["rows"])
        expect(page.locator(".dockBody")).to_have_text(t["flowUnfinished"])


@pytest.mark.parametrize("lang", LANGS)
def test_a_lost_calculation_says_so_until_the_next(tmp_path, browser, lang):
    down = i18n.strings(lang)["serverDown"]
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.route("**/flow", lambda sent: sent.abort("connectionreset"))
        page.click("#verify")
        said = page.locator(".dockBody .error")
        expect(said).to_contain_text(down)
        with page.expect_response("**/progress"):
            pass
        frames(page)
        expect(said).to_contain_text(down)
        page.unroute("**/flow")
        page.click("#verify")
        page.locator(".dockRows thead").wait_for()
        expect(said).to_have_count(0)
