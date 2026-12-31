"""Lines of the graph, edited with the mouse and the keyboard: what is put
between two steps, taken away, refused, and what a run then loads."""
# ruff: noqa: F811

import pytest

from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, card, editor, idle, kept, open_step, step, steps, take_option, undo,
)
from icebrewer import i18n, storage

LANGS = ["en", "ko"]

PLAIN = """collect: {orders: orders.csv}
serve:
  qa.plain: {from: orders, mode: overwrite}
"""

JOIN = """collect: {orders: orders.csv, users: users.csv}
transform:
  joined: {join: [orders, users], by: user_id, how: left}
serve:
  qa.joined: {from: joined, mode: overwrite}
"""


def project(root, job):
    (root / "orders.csv").write_text(
        "id,user_id,status\n1,1,paid\n2,2,open\n3,3,paid\n4,9,paid\n"
    )
    (root / "users.csv").write_text("user_id,city\n1,a\n2,b\n3,c\n5,d\n6,e\n")
    (root / "orders.yaml").write_text(job)


def rows(root, table):
    return storage.catalog(root).load_table(table).scan().to_arrow().num_rows


def key_of(page, kind):
    (key,) = [k for k, s in steps(page).items() if s["type"] == kind]
    return key


def run(page):
    page.click("#go")
    page.wait_for_selector(".app.executing")
    page.wait_for_selector(".app:not(.executing)")
    idle(page)


def finish(page):
    page.click("#stepFinish")
    page.locator("#stepBar").wait_for(state="hidden")


def middle(box):
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def on_line(page, index, part=0.5):
    """Where a line is on the screen, part of the way along it."""
    return page.locator(f'#sv .hit[data-i="{index}"]').evaluate(
        "(p, part) => {const at = p.getPointAtLength(p.getTotalLength() * part)"
        ".matrixTransform(p.getScreenCTM()); return [at.x, at.y]}",
        part,
    )


def index_of(page, start, end):
    """The place of a line among all of them, which follows the inputs."""
    lines = page.locator("#sv .px").evaluate_all(
        "all => all.map(e => e.getAttribute('aria-label'))"
    )
    (found,) = [
        i for i, label in enumerate(lines) if f"{start} → {end}" in label
    ]
    return found


def drag(page, start, x, y, release=True):
    """From the output dot of a card to a point."""
    page.mouse.move(*middle(card(page, start).locator(".out").bounding_box()))
    page.mouse.down()
    page.mouse.move(x, y, steps=8)
    if release:
        page.mouse.up()



@pytest.mark.parametrize("lang", LANGS)
def test_a_filter_from_a_card_goes_before_its_table(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, PLAIN)
    with editor(tmp_path, browser, lang) as page:
        card(page, "orders").focus()
        page.keyboard.press("+")
        assert page.inner_text(".mnPlace") == t["placeBefore"].format(name="qa.plain")
        page.click('[role=menu] [data-t="filt"]')
        page.locator("#placeStep").wait_for()
        fill_filter(page)
        page.click("#stepFinish")
        page.locator("#stepFinish").wait_for(state="hidden")
        filtered = key_of(page, "filter")
        page.wait_for_function(
            "() => document.querySelectorAll('#sv .hit').length === 2"
        )
        assert step(page, key_of(page, "load"))["inputs"] == [filtered]
        assert step(page, key_of(page, "load"))["mode"] == "overwrite"
        run(page)
        assert rows(tmp_path, "qa.plain") == 3
        undo(page)
        assert "filter" not in [s["type"] for s in steps(page).values()]


def fill_filter(page):
    """status = paid, chosen as a user does."""
    page.click("#ins [data-f='0:col']")
    take_option(page.locator("#ins [data-f='0:col:search']"), "status")
    page.fill("#ins [data-f='0:a']", "paid")


@pytest.mark.parametrize("start", ["card", "band", "line"])
def test_every_plus_puts_the_step_before_the_check(tmp_path, browser, start):
    project(
        tmp_path,
        "collect: {orders: orders.csv}\nserve:\n"
        "  qa.plain: {from: orders, mode: upsert, key: id, check: {not_null: [id]}}\n",
    )
    with editor(tmp_path, browser, "en") as page:
        before = step(page, key_of(page, "load"))
        if start == "card":
            key = add_step(page, "sql", "orders", between=True)
        elif start == "band":
            key = add_step(page, "sql")
        else:
            page.locator("#sv .pl").first.press("Enter")
            page.click('[role=menu] [data-t="sql"]')
            key = page.locator("#cv .n.s").get_attribute("data-k")
        finish(page)
        check, table = step(page, key_of(page, "check")), key_of(page, "load")
        assert check["inputs"] == [key] and step(page, key)["inputs"] == ["orders"]
        after = step(page, table)
        assert {**after, "x": 0, "y": 0} == {**before, "x": 0, "y": 0}


@pytest.mark.parametrize("lang", LANGS)
def test_with_several_next_steps_the_place_is_asked(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(
        tmp_path,
        "collect: {orders: orders.csv}\nserve:\n"
        "  qa.a: {from: orders, mode: overwrite}\n"
        "  qa.b: {from: orders, mode: overwrite}\n",
    )
    with editor(tmp_path, browser, lang) as page:
        key = add_step(page, "sql", "orders", between=True)
        place = page.locator("#placeStep")
        assert place.input_value() == ""
        assert place.locator("option").all_inner_texts() == [
            t["placeChoose"], t["placeBefore"].format(name="qa.a"),
            t["placeBefore"].format(name="qa.b"), t["placeAll"], t["placeBranch"],
        ]
        page.click("#stepFinish")
        assert t["placeChoose"] in page.inner_text("#stepBar")
        place.select_option("all")
        finish(page)
        tables = [s for s in steps(page).values() if s["type"] == "load"]
        assert [s["inputs"] for s in tables] == [[key], [key]]


def test_with_no_step_chosen_the_line_is_picked(tmp_path, browser):
    project(tmp_path, JOIN)
    with editor(tmp_path, browser, "en") as page:
        key = add_step(page, "sql")
        page.locator("#placeStep").select_option(label="Between users and joined")
        finish(page)
        assert step(page, "joined")["inputs"] == ["orders", key]


@pytest.mark.parametrize("lang", LANGS)
def test_a_join_line_which_comes_back_keeps_its_side(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, JOIN)
    with editor(tmp_path, browser, lang) as page:
        run(page)
        before = rows(tmp_path, "qa.joined")
        page.mouse.click(*on_line(page, index_of(page, "orders", "joined")))
        page.keyboard.press("Delete")
        assert page.inner_text("#removedEdit").startswith(t["removedLine"])
        open_step(page, "joined")
        first = page.locator("#parentStep option").first
        assert first.inner_text() == t["joinLeftFirst"]
        drag(page, "orders", *middle(card(page, "joined").bounding_box()))
        assert step(page, "joined")["inputs"] == ["orders", "users"]
        run(page)
        assert rows(tmp_path, "qa.joined") == before == 4


@pytest.mark.parametrize("lang", LANGS)
def test_a_step_which_no_table_uses_is_marked_and_asked_about(
    tmp_path, browser, lang
):
    t = i18n.strings(lang)
    project(tmp_path, PLAIN.replace(
        "serve:", "transform:\n  only: {filter: \"status = 'paid'\", from: orders}\nserve:"
    ))
    with editor(tmp_path, browser, lang) as page:
        mark = card(page, "only").locator(".mark.caution")
        assert t["unwired"] in mark.inner_text()
        assert t["unwired"] in card(page, "only").get_attribute("aria-label")
        ask = page.locator("#unwiredConfirm[open]")
        page.click("#go")
        ask.wait_for()
        said = page.inner_text("#unwiredText")
        assert said == t["unwiredRows"].format(
            name="only", table="qa.plain", source="orders"
        )
        page.click("#cancelUnwired")
        ask.wait_for(state="detached")
        assert not storage.catalog(tmp_path).table_exists("qa.plain")
        page.click("#go")
        page.click("#runUnwired")
        page.wait_for_selector(".app.executing")
        page.wait_for_selector(".app:not(.executing)")
        idle(page)
        assert rows(tmp_path, "qa.plain") == 4
        # The step goes where it was meant to be, and the run goes on.
        page.click("#go")
        page.locator("#unwiredConfirm [data-place]").click()
        page.click("#saveAndRun")  # The table gets fewer rows than it has.
        page.wait_for_selector(".app.executing")
        page.wait_for_selector(".app:not(.executing)")
        idle(page)
        assert rows(tmp_path, "qa.plain") == 3
        assert not page.locator(".mark.caution").count()


def test_a_new_unused_step_holds_back_the_save(tmp_path, browser):
    project(tmp_path, PLAIN)
    with editor(tmp_path, browser, "en") as page:
        add_step(page, "sql", "orders")
        finish(page)
        before = (tmp_path / "orders.yaml").read_text()
        page.click("#save")
        page.locator("#alert", has_text="not connected").wait_for()
        assert (tmp_path / "orders.yaml").read_text() == before
        page.click("#ins [data-place]")
        page.locator("#notConnected").wait_for(state="detached")
        page.click("#save")
        page.locator("#saveState.clean").wait_for()
        assert "query:" in (tmp_path / "orders.yaml").read_text()


@pytest.mark.parametrize("lang", LANGS)
def test_a_short_line_is_chosen_at_its_middle(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, PLAIN.replace("}\n", ", check: {not_null: [id]}}\n").replace(
        "orders.csv, check: {not_null: [id]}}", "orders.csv}"))
    with editor(tmp_path, browser, lang) as page:
        for index in range(2):
            # The buttons of the line show before the press, as under a hand:
            # none of them may stand where the line was pointed at.
            page.mouse.move(*on_line(page, index))
            page.locator("#sv .tools.over").wait_for()
            page.mouse.down()
            page.mouse.up()
            assert not page.locator(".mn").count()
            top = page.locator("#sv .e.on").last
            assert top.evaluate("e => getComputedStyle(e).stroke") == "rgb(217, 72, 15)"
            assert page.locator("#ins #del").inner_text() == t["disconnect"]
            page.keyboard.press("Escape")
            assert not page.locator("#sv .e.on").count()
        # The line of a check has no plus, and its focus takes the key all the same.
        page.mouse.click(*on_line(page, 1))
        page.keyboard.press("Delete")
        assert page.locator("#sv .hit").count() == 1
        undo(page)
        # The cross beside the line shows with the pointer on it.
        page.mouse.move(*on_line(page, 0))
        cross = page.locator("#sv .px[data-p='0']")
        page.mouse.click(*middle(cross.bounding_box()))
        assert page.locator("#sv .hit").count() == 1
        page.click("#undoEdit")
        assert page.locator("#sv .hit").count() == 2
        # An empty place lets go of the line.
        page.mouse.click(*on_line(page, 0))
        box = page.locator("#vw").bounding_box()
        page.mouse.click(box["x"] + box["width"] - 100, box["y"] + box["height"] * 0.75)
        assert not page.locator("#sv .e.on").count()


def test_the_nearest_of_two_lines_is_chosen(tmp_path, browser):
    project(tmp_path, JOIN)
    with editor(tmp_path, browser, "en") as page:
        for index in range(2):
            page.mouse.click(*on_line(page, index, 0.8))
            assert page.locator("#sv .pl.on").get_attribute("data-p") == str(index)


def test_a_line_let_go_near_the_input_dot_joins(tmp_path, browser):
    project(tmp_path, PLAIN + "  qa.other: {from: orders, mode: overwrite}\n")
    with editor(tmp_path, browser, "en") as page:
        key = add_step(page, "sql", "orders")
        page.click("#stepFinish")
        (table,) = [
            k for k, s in steps(page).items() if s.get("table") == "qa.other"
        ]
        x, y = middle(card(page, table).locator(".in").bounding_box())
        drag(page, key, x + 6, y - 9, release=False)
        assert "aim" in card(page, table).get_attribute("class")
        page.mouse.up()
        assert not page.locator(".mn").count()
        assert step(page, table)["inputs"] == [key]
        assert "→" in page.inner_text("#removedEdit")


@pytest.mark.parametrize("lang", LANGS)
def test_a_refused_line_says_why_in_red(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, JOIN)
    (tmp_path / "items.csv").write_text("user_id\n1\n")
    text = (tmp_path / "orders.yaml").read_text()
    (tmp_path / "orders.yaml").write_text(
        text.replace("users: users.csv", "users: users.csv, items: items.csv")
    )
    with editor(tmp_path, browser, lang) as page:
        drag(page, "items", *middle(card(page, "joined").bounding_box()))
        alert = page.locator("#alert")
        assert alert.inner_text() == t["linkFull"].format(left="orders", right="users")
        assert alert.evaluate("e => getComputedStyle(e).color") == "rgb(153, 19, 56)"
        assert not page.inner_text("#st")
        assert step(page, "joined")["inputs"] == ["orders", "users"]
        card(page, "users").click()
        assert alert.inner_text() == ""


@pytest.mark.parametrize("lang", LANGS)
def test_taking_a_middle_step_away_joins_its_neighbours(tmp_path, browser, lang):
    t = i18n.strings(lang)
    project(tmp_path, PLAIN.replace(
        "serve:", "transform:\n  only: {filter: \"status = 'paid'\", from: orders}\nserve:"
    ).replace("{from: orders, mode", "{from: only, mode"))
    with editor(tmp_path, browser, lang) as page:
        table = key_of(page, "load")
        card(page, "only").click()
        page.keyboard.press("Delete")
        assert page.inner_text("#removedEdit").startswith(t["bridged"])
        assert step(page, table)["inputs"] == ["orders"]
        page.click("#undoEdit")
        assert step(page, table)["inputs"] == ["only"]


def test_the_empty_side_and_the_place_are_kept_in_the_draft(tmp_path, browser):
    project(tmp_path, JOIN)
    with editor(tmp_path, browser, "en") as page:
        page.locator("#sv .pl[data-p='0']").focus()
        page.keyboard.press("Delete")
        kept(page)
        page.reload()
        card(page, "joined").wait_for()
        drag(page, "orders", *middle(card(page, "joined").bounding_box()))
        assert step(page, "joined")["inputs"] == ["orders", "users"]
        assert "vacant" not in (tmp_path / "orders.yaml").read_text()
