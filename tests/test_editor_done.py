"""Required values, Finish step, Cancel, leaving a step and Save job."""

import json
import os
from pathlib import Path

import pytest

from icebrewer import i18n
from icebrewer.pipeline import parse
from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, card, chosen, draft_state, drafts, editor, focused, frames, kept, open_step, page_job, shown_tab, step, to_finish, until, view,
)

LANGS = ["en", "ko"]
ORDERS = "id,amount,region\n1,10,Seoul\n2,20,Busan\n"
YAML = """name: Order import
collect:
  orders: orders.csv
transform:
  paid: {from: orders, filter: amount > 0}
serve:
  sales.orders: {from: paid, mode: upsert, key: id}
"""


def project(tmp_path, text=YAML):
    (tmp_path / "orders.csv").write_text(ORDERS)
    (tmp_path / "orders.yaml").write_text(text)


def shot(page, name):
    if folder := os.environ.get("ICEBREWER_SHOTS"):
        page.screenshot(path=Path(folder) / f"{name}.png")


def left(t, count):
    return t["requiredLeftOne" if count == 1 else "requiredLeft"].format(n=count)


def bar(page):
    return page.locator("#stepBar p").inner_text()


def red(page):
    return page.locator('#ins [aria-invalid="true"]').count()


def clear(selector):
    def action(page):
        page.fill(selector, "")

    return action


def fill(selector, value):
    def action(page):
        page.fill(selector, value)

    return action


def nothing(page):
    pass


def new_rule(page):
    page.click('#ins [data-f="checks:add"]')
    page.click('#ins [data-f="checks:kind:not_null"]')


def rule_column(page):
    # The closed list, not the box that stands there until the columns are here.
    button = page.locator('button[data-rule="0"][data-field="col"]')
    if button.get_attribute("aria-expanded") != "true":
        button.click()
    search = page.locator(".checksEdit .sfPop input")
    search.fill("id")
    page.locator(".checksEdit .sfPop .sfOption", has_text="id").first.wait_for()
    search.press("Enter")


def db_values(page):
    page.select_option('#ins [data-c="0"]', "shop")
    page.fill('#ins [data-c="1"]', "public.orders")


def filter_values(page):
    page.locator('[data-f="0:col"]').press("Enter")
    search = page.locator('[data-f="0:col:search"]:focus')
    search.fill("amount")
    page.locator(".sfList .sfOption").first.wait_for()
    search.press("Enter")
    page.fill('[data-f="0:a"]', "10")


def pick(page, opener, column):
    """Keyboard only: open a column list, search and take the first match."""
    page.locator(f'#ins [data-f="{opener}"]').press("Enter")
    search = page.locator(f'[data-f="{opener}:search"]:focus')
    search.fill(column)
    page.locator("#ins .sfList .sfOption", has_text=column).first.wait_for()
    search.press("Enter")


def join_values(page):
    page.select_option("#parentStep", "paid")
    pick(page, "k0:0", "id")


def calc_values(page):
    page.locator('#ins [data-f="addCalc"]').press("Enter")
    pick(page, "c0:col", "amount")


def no_calcs(page):
    page.click('#ins [data-f="c0:remove"]')


# kind: source, make a value missing, missing count, first missing field, fill it
CASES = {
    "file": (
        None,
        nothing,
        1,
        '#ins [data-c="0"]',
        fill('#ins [data-c="0"]', "orders.csv"),
    ),
    "db": (None, nothing, 2, '#ins [data-c="0"]', db_values),
    "ice": (
        None,
        nothing,
        1,
        '#ins [data-c="0"]',
        fill('#ins [data-c="0"]', "raw.orders"),
    ),
    "filt": ("orders", nothing, 1, '[data-f="0:col"]', filter_values),
    "dd": (
        "orders",
        nothing,
        1,
        '#ins [data-f="addKey"]',
        lambda page: pick(page, "addKey", "id"),
    ),
    "chk": (
        "orders",
        new_rule,
        1,
        '[data-rule="0"][data-field="col"]',
        rule_column,
    ),
    "join": ("orders", nothing, 3, "#parentStep", join_values),
    "union": (
        "orders",
        nothing,
        1,
        "#parentStep",
        lambda page: page.select_option("#parentStep", "paid"),
    ),
    "agg": ("orders", no_calcs, 1, '#ins [data-f="addCalc"]', calc_values),
    "sql": (
        "orders",
        clear('#ins [data-c="0"]'),
        1,
        '#ins [data-c="0"]',
        fill('#ins [data-c="0"]', "SELECT * FROM orders"),
    ),
    "split": (
        "orders",
        clear('#ins [data-c="0"]'),
        1,
        '#ins [data-c="0"]',
        fill('#ins [data-c="0"]', "400"),
    ),
    "embed": (
        "orders",
        clear('#ins [data-c="0"]'),
        1,
        '#ins [data-c="0"]',
        fill('#ins [data-c="0"]', "region"),
    ),
    "load": (
        "paid",
        nothing,
        1,
        "#ins #newSchema",
        lambda page: (page.fill("#ins #newSchema", "sales"), page.fill("#ins #newName", "copy")),
    ),
}


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("kind", CASES)
def test_required_values_of_every_step(tmp_path, browser, monkeypatch, kind, lang):  # noqa: F811
    t = i18n.strings(lang)
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "postgresql://r@127.0.0.1:1/shop")
    source, make_missing, count, first, values = CASES[kind]
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        key = add_step(page, kind, source)
        page.locator("#stepBar").wait_for()
        # A new step does not start red.
        assert not red(page)
        make_missing(page)
        page.locator("#stepBar.need").wait_for()
        assert left(t, count) in bar(page)
        assert "! " + left(t, count) in card(page, key).inner_text()
        field = page.locator(first).first
        assert field.get_attribute("aria-required") == "true"
        assert page.locator("#ins .req").first.inner_text() == t["requiredMark"]

        page.click("#stepFinish")
        assert focused(page, first)
        assert field.get_attribute("aria-invalid") == "true"
        # Counts arriving repaint the card, and its message gets another id.
        page.wait_for_function(
            """at => {
              const field = document.querySelector(at);
              const id = field.getAttribute("aria-describedby");
              const hint = document.getElementById(id);
              return hint?.textContent && hint.checkVisibility();
            }""",
            arg=first,
        )
        assert page.locator("#stepBar p small").inner_text().strip()
        assert shown_tab(page) == "main"
        shot(page, f"missing-{kind}-{lang}")

        values(page)
        page.locator("#stepBar:not(.need)").wait_for()
        # Typing a path may rename a new source.
        key = chosen(page)
        assert bar(page) == t["stepOnly"] and not red(page)
        assert "!" not in card(page, key).inner_text()
        shot(page, f"ready-{kind}-{lang}")
        page.click("#stepFinish")
        # A CSV whose path was just typed is looked at first.
        page.locator("#stepBar").wait_for(state="hidden")
        assert card(page, key).evaluate("e=>e===document.activeElement")
        # Finishing a step never writes the job file.
        assert (tmp_path / "orders.yaml").read_text() == YAML


@pytest.mark.parametrize("lang", LANGS)
def test_optional_marks_and_red_after_leaving(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        key = add_step(page, "file")
        marks = page.locator("#ins label .opt")
        assert marks.first.text_content() == t["optionalMark"]
        path = page.locator('#ins [data-c="0"]')
        path.focus()
        assert not red(page)
        path.press("Tab")
        page.locator('#ins [data-c="0"][aria-invalid=true]').wait_for()
        hint = page.locator("#" + path.get_attribute("aria-describedby"))
        assert hint.inner_text() == t["requiredValue"]
        path.fill("orders.csv")
        assert path.get_attribute("aria-invalid") == "false" and not red(page)
        key = chosen(page)
        page.click("#stepFinish")
        # A step with one field has nothing optional to tell apart.
        add_step(page, "union", "orders", between=True)
        assert not page.locator("#ins .opt").all_inner_texts()[1:]
        # Reopened unfinished: the missing value shows at once.
        open_step(page, key)
        path.fill("")
        key = chosen(page)
        card(page, "orders").click()
        page.click('#stepLeave [data-choice="leave"]')
        open_step(page, key)
        assert path.get_attribute("aria-invalid") == "true"


@pytest.mark.parametrize("lang", LANGS)
def test_cancel(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        start = page_job(page)
        open_step(page, "publish")
        # The table is not in the catalog, so its name is typed as a new one.
        page.fill("#newName", "other")
        page.fill("#nm", "Other name")
        page.keyboard.press("Escape")
        assert step(page, "publish")["table"] == "sales.other"
        edited = page_job(page)
        assert edited != start
        page.click("#stepCancel")
        assert page_job(page) == start
        # Cancel is one undo step: one undo brings all of the edits back.
        page.keyboard.press("ControlOrMeta+z")
        assert page_job(page) == edited
        page.keyboard.press("ControlOrMeta+Shift+z")
        assert page_job(page) == start

        key = add_step(page, "dd", "orders")
        page.click("#stepCancel")
        assert page_job(page) == start
        assert not card(page, key).count()
        page.keyboard.press("ControlOrMeta+z")
        assert card(page, key).count()


@pytest.mark.parametrize("lang", LANGS)
def test_leaving_a_finished_step(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        start = page_job(page)
        open_step(page, "orders")
        card(page, "paid").click()
        assert not page.locator("#applied").is_visible()

        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "other.csv")
        # The result tab of the same step is not leaving.
        page.click('[data-b="main"]')
        assert not page.locator("#applied").is_visible()
        card(page, "paid").click()
        note = page.locator("#applied")
        assert t["stepApplied"] in note.inner_text()
        assert not page.locator("#stepLeave[open]").count()
        shot(page, f"applied-{lang}")
        note.get_by_role("button", name=t["stepUndo"]).click()
        assert page_job(page) == start
        assert not note.is_visible()

        # The canvas is leaving too.
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "other.csv")
        page.locator("#vw").click(position={"x": 700, "y": 60})
        assert note.is_visible() and chosen(page) is None


@pytest.mark.parametrize("lang", LANGS)
def test_leaving_an_unfinished_step(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        dialog = page.locator("#stepLeave[open]")
        paid = step(page, "paid")
        open_step(page, "orders")
        path = page.locator('#ins [data-c="0"]')
        path.fill("")
        card(page, "paid").click()
        assert dialog.count() == 1
        assert t["stepNotFinished"].format(step="orders") in dialog.inner_text()
        # Nothing moves until it is answered.
        assert view(page) == ["orders", "main"]
        assert page.locator("#stepBar").is_visible() and path.is_visible()
        assert "s" in card(page, "orders").get_attribute("class").split()
        assert t["leaveEmptyOne"].split(":")[0].format(n=1) in dialog.inner_text()
        assert [b.inner_text() for b in dialog.locator("button").all()] == [
            t["stepKeepEditing"],
            t["stepLeaveUnfinished"],
            t["stepDiscard"],
        ]
        shot(page, f"leave-step-{lang}")
        page.keyboard.press("Escape")
        # The dialog closes before the focus reaches the field.
        page.locator('#ins [data-c="0"]:focus').wait_for()
        assert path.input_value() == "" and view(page) == ["orders", "main"]

        card(page, "paid").click()
        page.click('#stepLeave [data-choice="keep"]')
        page.locator("#cv .n.s[data-k=orders]").wait_for()
        card(page, "paid").click()
        page.click('#stepLeave [data-choice="leave"]')
        page.locator("#cv .n.s[data-k=paid]").wait_for()
        assert not dialog.count()
        assert "! " + left(t, 1) in card(page, "orders").inner_text()
        # Asked once. Looking and moving on asks nothing.
        open_step(page, "orders")
        card(page, "paid").click()
        assert not dialog.count()

        open_step(page, "orders")
        path.fill("orders.csv")
        path.fill("")
        card(page, "paid").click()
        assert not dialog.count()

        open_step(page, "orders")
        path.fill("orders.csv")
        open_step(page, "paid")
        page.locator('[data-f="0:a"]').fill("")
        card(page, "orders").click()
        page.click('#stepLeave [data-choice="drop"]')
        page.locator("#cv .n.s[data-k=orders]").wait_for()
        assert step(page, "paid") == paid


@pytest.mark.parametrize("lang", LANGS)
def test_adding_a_step_asks_first(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "")
        count = page.locator("#cv .n").count()
        page.locator(".lb").nth(1).click()
        page.click("[data-t=dd]")
        page.locator("#stepLeave[open]").wait_for()
        assert page.locator("#cv .n").count() == count
        page.click('#stepLeave [data-choice="keep"]')
        assert page.locator("#cv .n").count() == count
        page.locator(".lb").nth(1).click()
        page.click("[data-t=dd]")
        page.click('#stepLeave [data-choice="leave"]')
        page.locator("#cv .n").nth(count).wait_for()
        assert page.locator("#cv .n").count() == count + 1
        added = step(page, chosen(page))
        # Still connected to the step it was added from.
        assert added["type"] == "dedupe" and added["inputs"] == ["orders"]


@pytest.mark.parametrize("lang", LANGS)
def test_inserting_between_two_steps(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        start = page_job(page)

        def insert():
            page.locator("#sv .pl").first.press("Enter")
            page.click("[data-t=dd]")
            page.locator("#applyInsertion").wait_for()

        insert()
        page.click("#stepCancel")
        assert page_job(page) == start
        insert()
        key = chosen(page)
        pick(page, "addKey", "id")
        page.click("#stepFinish")
        page.locator("#stepBar").wait_for(state="hidden")
        assert not page.locator("#applyInsertion").count()
        # The new step stands between two which were connected before.
        steps = page_job(page)["steps"]
        (parent,) = steps[key]["inputs"]
        (child,) = [k for k, s in steps.items() if key in s["inputs"]]
        assert parent in start["steps"][child]["inputs"]
        assert parent not in steps[child]["inputs"]
        kept(page)
        assert not draft_state(tmp_path)["pendingInsert"]


@pytest.mark.parametrize("lang", LANGS)
def test_status_changed_marks_and_save_job(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        state = page.locator("#saveState")
        assert state.inner_text() == t["savedToFile"]
        assert page.locator("#save").inner_text() == t["saveJob"]
        assert not page.locator(".changed").count()
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "other.csv")
        assert state.inner_text() == t["stepChangedOne"].format(n=1)
        assert t["changedMark"] in card(page, "orders").inner_text()
        shot(page, f"changed-{lang}")

        # A missing value: Save job goes there and says why.
        page.fill('#ins [data-c="0"]', "")
        assert t["changedMark"] not in card(page, "orders").inner_text()
        card(page, "paid").click()
        page.click('#stepLeave [data-choice="leave"]')
        page.click("#save")
        assert view(page) == ["orders", "main"]
        assert t["cannotSaveJob"] in page.inner_text("#alert")
        assert not page.locator("#stepLeave[open]").count()
        assert (tmp_path / "orders.yaml").read_text() == YAML

        # An open, complete step is finished and then saved. The panel stays.
        (tmp_path / "other.csv").write_text(ORDERS)
        page.fill('#ins [data-c="0"]', "other.csv")
        page.keyboard.press("ControlOrMeta+s")
        saved_to_file = page.locator("#saveState.clean")
        saved_to_file.wait_for()
        assert state.inner_text() == t["savedToFile"]
        page.locator("#ins:not([inert]) #stepBar").wait_for(state="attached")
        assert not page.locator(".changed").count()
        saved = parse((tmp_path / "orders.yaml").read_text())
        assert saved["collect"]["orders"] in ("other.csv", {"path": "other.csv"})
        # Cancel now goes back to what was saved.
        page.fill('#ins [data-c="0"]', "third.csv")
        page.click("#stepCancel")
        assert step(page, "orders")["path"] == "other.csv"


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("button", ["#verify", "#go"])
def test_run_and_preview_open_the_unfinished_step(tmp_path, browser, button, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "")
        card(page, "paid").click()
        page.click('#stepLeave [data-choice="leave"]')
        to_finish(page) if button == "#verify" else page.click(button)
        assert view(page) == ["orders", "main"]
        assert t["path"] in page.inner_text("#alert") or "orders" in page.inner_text(
            "#alert"
        )
        assert focused(page, '#ins [data-c="0"]') and red(page) == 1
        assert not page.locator("#stepLeave[open], #report[open]").count()


@pytest.mark.parametrize("lang", LANGS)
def test_a_lost_background_read_does_not_take_the_previews_message_away(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "")
        card(page, "paid").click()
        page.click('#stepLeave [data-choice="leave"]')
        to_finish(page)
        alert = page.locator("#alert")
        expect(alert).to_contain_text(t["path"])
        page.evaluate(
            """down => new MutationObserver(() => {
              if (document.getElementById("alert").textContent.includes(down)) window.said = true;
            }).observe(document.body, { subtree: true, childList: true, characterData: true })""",
            t["serverDown"],
        )
        lost = []

        def lose_once(route):
            if lost:
                return route.fallback()
            lost.append(route)
            route.abort("connectionreset")

        # Coming back to the window asks whether the file has changed.
        page.route("**/revision", lose_once)
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        until(page, lambda: page.evaluate("window.said"))
        # The next answered read takes the sentence away, not what stood before it.
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(alert).not_to_contain_text(t["serverDown"])
        expect(alert).to_contain_text(t["path"])


@pytest.mark.parametrize("heals", [True, False])
def test_saving_when_the_answer_about_the_draft_is_lost(tmp_path, browser, heals):  # noqa: F811
    """The server has written the draft and the page has not heard so, as when
    it is slow. That write is the page's own: Save must not call it another's."""
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        (tmp_path / "other.csv").write_text(ORDERS)

        def lose_the_answer(route):
            assert route.fetch().ok
            route.abort()

        page.route("**/draft_put", lose_the_answer)
        open_step(page, "orders")
        with page.expect_event("requestfailed"):
            page.fill('#ins [data-c="0"]', "other.csv")
        if heals:
            # The write before leaving meets the lost one, and not only Save.
            page.unroute("**/draft_put")
        page.click('a[href="/jobs"]')
        page.locator("#leave[open]").wait_for()
        if heals:
            # Nothing is unconfirmed, and no complaint about the draft.
            assert page.inner_text("#keepLeave") == i18n.strings("en")["leaveAsDraft"]
            assert not page.locator("#draftMessage.error").count()
        page.click("#saveLeave")
        page.wait_for_url("**/jobs")
    assert "other.csv" in (tmp_path / "orders.yaml").read_text()


def test_a_save_beside_another_tabs_draft_asks_first(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    project(tmp_path)
    before = (tmp_path / "orders.yaml").read_text()
    with editor(tmp_path, browser, "en") as page:
        (tmp_path / "other.csv").write_text(ORDERS)
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "other.csv")
        kept(page)
        # Another tab opens the draft and writes it.
        other = page.context.new_page()
        other.set_default_timeout(60_000)
        other.goto(page.url)
        other.locator("#cv .n").first.wait_for()
        open_step(other, "orders")
        other.fill('#ins [data-c="0"]', "theirs.csv")
        kept(other)
        assert draft_state(tmp_path)["steps"]["orders"]["path"] == "theirs.csv"
        page.bring_to_front()
        page.fill('#ins [data-c="0"]', "mine.csv")
        page.click("#save")
        asked = page.locator("#conflict[open] #changedTitle")
        asked.wait_for()
        assert asked.inner_text() == t["draftOtherTitle"]
        assert draft_state(tmp_path)["steps"]["orders"]["path"] == "theirs.csv"
    assert (tmp_path / "orders.yaml").read_text() == before


def edited(page, value="other.csv"):
    """An edit of the orders step whose draft is on the disk."""
    open_step(page, "orders")
    page.fill('#ins [data-c="0"]', value)
    kept(page)


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("way", ['a[href="/jobs"]', "#rail .home", "#railLogs"])
def test_leaving_without_saving_drops_the_draft(tmp_path, browser, lang, way):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        url = page.url
        edited(page)
        page.click(way)
        dialog = page.locator("#leave[open]")
        dialog.wait_for()
        assert page.inner_text("#leaveWithout") == t["leaveWithout"]
        assert page.inner_text("#keepLeave") == t["leaveAsDraft"]
        shot(page, f"leave-without-{lang}")
        page.click("#leaveWithout")
        page.wait_for_url(lambda now: now != url)
        assert not list((tmp_path / ".icebrewer/drafts").glob("*.json"))
        page.goto(url)
        open_step(page, "orders")
        assert page.input_value('#ins [data-c="0"]') == "orders.csv"
        assert page.locator("#draftNotice").is_hidden()
    assert (tmp_path / "orders.yaml").read_text() == YAML


@pytest.mark.parametrize("lang", LANGS)
def test_a_draft_which_cannot_be_removed_keeps_the_page(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        url = page.url
        edited(page)
        page.route("**/draft_drop", lambda route: route.fulfill(status=500, json={"error": "no"}))
        page.click("#rail .home")
        page.click("#leaveWithout")
        said = page.locator("#leave[open] #leaveFailed")
        said.wait_for()
        assert said.inner_text() == t["leaveFailed"]
        assert page.url == url and draft_state(tmp_path)
        page.click("#stay")
        assert page.input_value('#ins [data-c="0"]') == "other.csv"
        page.unroute("**/draft_drop")
        page.click("#rail .home")
        assert not page.locator("#leaveFailed").count()
        page.click("#leaveWithout")
        page.wait_for_url("**/jobs")
        assert not list((tmp_path / ".icebrewer/drafts").glob("*.json"))


def test_with_the_server_gone_and_no_draft_the_page_is_left(tmp_path, browser):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        # Nothing reaches the server, as where it was stopped.
        page.route("**/draft_*", lambda route: route.abort("connectionrefused"))
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "other.csv")
        page.click("#rail .home")
        page.click("#leaveWithout")
        page.wait_for_url("**/jobs")


def test_leaving_without_saving_keeps_the_draft_of_another_tab(tmp_path, browser):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        url = page.url
        edited(page)
        # The other tab writes over it, as a user who keeps theirs does.
        path = next((tmp_path / ".icebrewer/drafts").glob("*.json"))
        record = json.loads(path.read_text())
        record["token"] = "0" * len(record["token"])
        record["state"]["steps"]["orders"]["path"] = "theirs.csv"
        path.write_text(json.dumps(record))
        page.click("#rail .home")
        page.click("#leaveWithout")
        page.locator("#leave[open] #leaveFailed").wait_for()
        assert page.url == url
        # Told, and asked again: it goes, and theirs stays.
        page.click("#leaveWithout")
        page.wait_for_url("**/jobs")
        assert draft_state(tmp_path)["steps"]["orders"]["path"] == "theirs.csv"


@pytest.mark.parametrize("lang", LANGS)
def test_leaving_the_editor(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        url = page.url
        dialog = page.locator("#leave[open]")
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "")
        page.click('a[href="/jobs"]')
        dialog.wait_for()
        assert page.inner_text("#stay") == t["leaveStay"]
        assert page.inner_text("#keepLeave") == t["leaveAsDraft"]
        assert page.inner_text("#saveLeave") == t["saveLeave"]
        assert page.locator("#saveLeave").is_disabled()
        assert t["saveLeaveBlocked"].format(step="orders") in dialog.inner_text()
        shot(page, f"leave-editor-{lang}")
        page.click("#stay")
        assert page.input_value('#ins [data-c="0"]') == ""
        # The logo, now on the rail, leaves the editor too.
        page.click("#rail .home")
        dialog.wait_for()
        page.click("#keepLeave")
        page.wait_for_url("**/jobs")
        # The draft kept the unfinished input.
        page.goto(url)
        page.locator("#cv .n").first.wait_for()
        open_step(page, "orders")
        assert page.input_value('#ins [data-c="0"]') == ""
        assert red(page) == 1
        page.fill('#ins [data-c="0"]', "other.csv")
        kept(page)
        asked = []
        page.on("dialog", lambda d: (asked.append(d.type), d.accept()))
        # Written to the draft: nothing to lose, so no question.
        page.reload()
        page.locator("#cv .n").first.wait_for()
        assert not asked
        assert step(page, "orders")["path"] == "other.csv"
        page.route("**/draft_put", lambda route: route.abort())
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "third.csv")
        page.reload()
        page.locator("#cv .n").first.wait_for()
        assert asked == ["beforeunload"]
        page.unroute("**/draft_put")
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "other.csv")
        (tmp_path / "other.csv").write_text(ORDERS)
        page.click('a[href="/jobs"]')
        page.click("#saveLeave")
        # A save can take longer than a click on a busy machine.
        page.wait_for_url("**/jobs", timeout=60_000)
        assert "other.csv" in (tmp_path / "orders.yaml").read_text()


@pytest.mark.parametrize("lang", LANGS)
def test_keyboard(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "orders")
        page.press('#ins [data-c="0"]', "ControlOrMeta+Enter")
        assert not page.locator("#stepBar").is_visible()
        assert card(page, "orders").evaluate("e=>e===document.activeElement")
        # With something missing it goes to the field, like the button.
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "")
        page.press("#nm", "ControlOrMeta+Enter")
        assert focused(page, '#ins [data-c="0"]') and red(page) == 1
        page.fill('#ins [data-c="0"]', "orders.csv")
        # In the SQL step this key is the editor's own.
        add_step(page, "sql", "orders")
        page.press('#ins [data-c="0"]', "ControlOrMeta+Enter")
        assert page.locator("#stepBar").is_visible()


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("width,height", [(1440, 900), (1280, 720), (640, 360)])
def test_bar_stays_in_view(tmp_path, browser, width, height, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": width, "height": height})
        key = add_step(page, "file")
        page.locator("#stepBar").wait_for()
        page.locator("#ins .fs details summary").click()
        before = page.locator('#ins [data-c="0"]').bounding_box()
        page.click("#stepFinish")
        page.locator('#ins [data-c="0"]').scroll_into_view_if_needed()
        after = page.locator('#ins [data-c="0"]').bounding_box()
        assert (before["width"], before["height"]) == (after["width"], after["height"])
        for where in ("#nm", "#ins .fs details summary"):
            page.locator(where).scroll_into_view_if_needed()
            box = page.locator("#stepFinish").bounding_box()
            assert box and box["y"] >= 0 and box["y"] + box["height"] <= height
            assert box["x"] + box["width"] <= width
            shot(page, f"bar-{width}-{lang}-{where.split()[0].strip('#')}")
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        assert card(page, key).count()


@pytest.mark.parametrize("lang", LANGS)
def test_no_shift_when_a_field_turns_red(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        add_step(page, "file")
        page.locator("#ins .fs details summary").click()
        below = page.locator('#ins [data-c="2"], #ins .rawBox').first
        below.wait_for(state="attached")
        # A font which arrives late moves lines by a part of a pixel.
        page.evaluate("document.fonts.ready")
        before = page.locator("#ins .rawBox:not(.citeBox)").bounding_box()
        page.locator('#ins [data-c="0"]').focus()
        page.locator('#ins [data-c="0"]').press("Tab")
        page.locator('#ins [data-c="0"][aria-invalid=true]').wait_for()
        assert page.locator("#ins .rawBox:not(.citeBox)").bounding_box() == before


@pytest.mark.parametrize("lang", LANGS)
def test_language_switch_and_run_keep_working(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "")
        kept(page)
        page.click("#gear")
        with page.expect_navigation():
            page.locator("#lang").click()
        page.locator("#stepBar").wait_for()
        other = i18n.strings("ko" if lang == "en" else "en")
        assert left(other, 1) in bar(page) and red(page) == 1
        page.fill('#ins [data-c="0"]', "orders.csv")
        page.click("#go")
        page.locator("#cv:not(.live) .n.ok").first.wait_for()
        assert not page.locator("#stepBar").is_visible()
        assert page.locator("#saveState").inner_text() == other["savedToFile"]


@pytest.mark.parametrize("lang", LANGS)
def test_applied_note_waits_for_pointer_and_focus(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.clock.install()
        open_step(page, "orders")
        page.fill('#ins [data-c="0"]', "other.csv")
        # A draft write still unanswered when the clock jumps times out, and the
        # notice of that pushes the note out from under the pointer.
        kept(page)
        card(page, "paid").click()
        note = page.locator("#applied")
        assert note.inner_text().split() == [*t["stepApplied"].split(), t["stepUndo"]]
        page.clock.run_for(5000)
        assert note.is_visible()
        note.hover()
        page.clock.run_for(20000)
        assert note.is_visible()
        note.locator("button").focus()
        page.mouse.move(2, 400)
        page.clock.run_for(20000)
        assert note.is_visible()
        note.locator("button").blur()
        page.clock.run_for(6100)
        assert not note.is_visible()


# Every part of the card the Changed badge must not touch.
TOUCHED = """key => {
  const card=document.querySelector(`#cv .n[data-k="${key}"]`);
  const badge=card.querySelector('.changed').getBoundingClientRect();
  const hits=r=>r.width&&badge.left<r.right&&r.left<badge.right&&badge.top<r.bottom&&r.top<badge.bottom;
  const text=el=>{const range=document.createRange();range.selectNodeContents(el);return [...range.getClientRects()]};
  const found=[];
  for(const el of card.querySelectorAll('b,small span'))if(text(el).some(hits))found.push(el.tagName+' '+el.textContent);
  for(const el of card.querySelectorAll('.station,.pt,.rawBadge'))if(hits(el.getBoundingClientRect()))found.push(el.getAttribute('class'));
  const all=card.getBoundingClientRect();
  if(badge.left<all.left||badge.right>all.right||badge.top<all.top||badge.bottom>all.bottom)found.push('outside');
  return found;
}"""


WRITTEN = """svg => {
  svg.classList.replace("tile", "written");
}"""


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("width,height", [(1440, 900), (640, 360)])
def test_changed_badge_touches_nothing(tmp_path, browser, width, height, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": width, "height": height})
        for name in ("p", "아주 긴 이름의 주문 정리 단계 " * 3, "w" * 60):
            open_step(page, "paid")
            page.fill("#nm", name)
            assert page.evaluate(TOUCHED, "paid") == []
        # A computer without the fonts of the page draws the word wider.
        page.add_style_tag(content="#cv .n .changed{letter-spacing:0!important}")
        assert page.evaluate(TOUCHED, "paid") == []
        card(page, "paid").scroll_into_view_if_needed()
        shot(page, f"badge-{width}-{lang}")
        # The picture of a written table stays clear too.
        # The page shows that picture only until the next edit, so it is put in
        # the card from here, with the classes of the written table.
        page.locator("#cv .n[data-k=paid] .station").evaluate(WRITTEN)
        assert page.evaluate(TOUCHED, "paid") == []


@pytest.mark.parametrize("lang", LANGS)
def test_join_card_shows_only_finished_keys(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    (tmp_path / "other.csv").write_text("order_id,zone\n1,west\n")
    text = YAML.replace(
        "  orders: orders.csv\n", "  orders: orders.csv\n  other: other.csv\n"
    )
    (tmp_path / "orders.yaml").write_text(text)
    with editor(tmp_path, browser, lang) as page:
        key = add_step(page, "join", "paid")
        page.select_option("#parentStep", "other")
        line = card(page, key).locator("small span").first
        # No name is shared, so no key is filled in for you.
        pick(page, "k0:0", "id")
        assert "=" not in line.inner_text() and "id" not in line.inner_text()
        pick(page, "k0:1", "order_id")
        assert line.inner_text().endswith("id = order_id")
        page.click('#ins [data-f="addKey"]')
        pick(page, "k1:0", "region")
        assert line.inner_text().endswith("id = order_id")


def marked(page):
    """The cards that look chosen or ringed, and the step named in the panel."""
    return page.evaluate("""() => {
      const cards=[...document.querySelectorAll('#cv .n')];
      const look=c=>getComputedStyle(c).outlineStyle!=='none'&&c.matches(':focus-visible');
      const chosen=cards.filter(c=>c.classList.contains('s'));
      return {
        chosen:chosen.map(c=>c.dataset.k),
        ringed:cards.filter(look).map(c=>c.dataset.k),
        panel:document.querySelector('#nm')?.value,
        name:chosen[0]?.querySelector('b').textContent,
      };
    }""")


def assert_panel_is_the_outlined_card(page):
    state = marked(page)
    assert len(state["chosen"]) == 1, state
    assert state["panel"] == state["name"], state
    assert set(state["ringed"]) <= set(state["chosen"]), state


@pytest.mark.parametrize("choice", ["keep", "leave", "drop"])
@pytest.mark.parametrize("to", ["paid", "orders"])
@pytest.mark.parametrize("how", ["mouse", "keyboard"])
def test_outlined_card_is_the_step_in_the_panel(tmp_path, browser, choice, to, how):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        new = add_step(page, "chk", "orders")
        page.locator("#stepBar").wait_for()
        # A new step with a change in it, still unfinished.
        page.fill("#nm", "Draft check")
        assert_panel_is_the_outlined_card(page)
        if how == "mouse":
            card(page, to).click()
        else:
            card(page, to).focus()
            page.keyboard.press("Enter")
        if page.locator("#stepLeave[open]").count():
            assert_panel_is_the_outlined_card(page)
            page.click(f'#stepLeave [data-choice="{choice}"]')
        page.wait_for_function("() => !document.querySelector('#stepLeave[open]')")
        frames(page)
        assert_panel_is_the_outlined_card(page)
        expected = new if choice == "keep" else to
        assert chosen(page) == expected


@pytest.mark.parametrize("choice", ["keep", "leave", "drop"])
def test_outlined_card_after_adding_over_an_unfinished_step(tmp_path, browser, choice):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        add_step(page, "chk", "orders")
        page.fill("#nm", "Draft check")
        page.locator(".lb").nth(1).click()
        page.click("[data-t=sql]")
        if page.locator("#stepLeave[open]").count():
            assert_panel_is_the_outlined_card(page)
            page.click(f'#stepLeave [data-choice="{choice}"]')
        page.wait_for_function("() => !document.querySelector('#stepLeave[open]')")
        frames(page)
        assert_panel_is_the_outlined_card(page)


def test_one_name_for_the_history_in_the_rail_of_every_page(tmp_path, browser):  # noqa: F811
    project(tmp_path)
    name = i18n.strings("en")["railHistory"]
    with editor(tmp_path, browser, "en") as page:
        assert page.inner_text("#railLogs").strip() == name
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        assert page.inner_text("#rail .runs").strip() == name


@pytest.mark.parametrize("lang", LANGS)
def test_cancel_leaves_the_counts_of_the_last_run(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        until(page, lambda: page.locator("#st").inner_text() == t["success"])
        counted = card(page, "paid").inner_text()
        assert t["success"] not in counted
        open_step(page, "paid")
        page.fill("#nm", "Renamed")
        page.click("#stepCancel")
        assert card(page, "paid").inner_text() == counted


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_draft_left_behind_by_a_lost_answer_is_not_offered_again(tmp_path, browser, lang):  # noqa: F811
    """The write reached the disk, its answer was lost, and the server cannot be
    reached when the page is left without saving."""
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        (tmp_path / "other.csv").write_text(ORDERS)

        def lose_the_answer(route):
            assert route.fetch().ok
            route.abort()

        page.route("**/draft_put", lose_the_answer)
        open_step(page, "orders")
        with page.expect_event("requestfailed"):
            page.fill('#ins [data-c="0"]', "other.csv")
        address = page.url
        page.route("**/draft_*", lambda route: route.abort())
        page.click('a[href="/jobs"]')
        page.click("#leaveWithout")
        page.wait_for_url("**/jobs")
        assert draft_state(tmp_path)["steps"]["orders"]["path"] == "other.csv"
        page.unroute("**/draft_*")
        page.unroute("**/draft_put")
        page.goto(address)
        page.locator("#cv .n").first.wait_for()
        open_step(page, "orders")
        assert page.input_value('#ins [data-c="0"]') == "orders.csv"
        assert not page.locator("#draftMessage:visible").count()
        until(page, lambda: not drafts(tmp_path))
