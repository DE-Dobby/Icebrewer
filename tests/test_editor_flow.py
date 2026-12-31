"""The bar of steps below the flow, the small map and what a failed step says."""
# ruff: noqa: F811

from pathlib import Path

import pytest

from icebrewer import i18n
from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, editor, kept, keys, preview, ran, refocus, step, steps, until,
)


def expect_count(found, number):
    from playwright.sync_api import expect

    expect(found).to_have_count(number)

FAILING = """collect:
  a: a.csv
serve:
  qa.ids: {from: a, mode: append, check: {unique: id}}
"""


def line_middle(page, index):
    return page.locator(f'#sv .hit[data-i="{index}"]').evaluate(
        "p => {const at = p.getPointAtLength(p.getTotalLength() / 2)"
        ".matrixTransform(p.getScreenCTM()); return [at.x, at.y]}"
    )


def drag(page, kind, to):
    box = page.locator(f'#lbs [data-kind="{kind}"]').bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(*to, steps=8)


def test_a_step_of_the_bar_dropped_on_a_line_goes_between(tmp_path, browser):
    (tmp_path / "orders.csv").write_text("id,amount\n1,5\n2,7\n")
    with editor(tmp_path, browser, "en") as page:
        before = steps(page)

        def places(job):
            return {k: (v.get("inputs"), v["x"], v["y"]) for k, v in job.items()}

        def drop():
            drag(page, "sql", line_middle(page, 0))
            page.locator(".dragged [role=status]").wait_for()
            page.mouse.up()
            page.locator("#stepFinish").wait_for()
            return steps(page)

        # It is between the two as soon as it is let go.
        after = drop()
        (new,) = set(after) - set(before)
        assert after[new]["inputs"] == ["orders"]
        assert after["paid"]["inputs"] == [new]
        # Given up, the line is whole again.
        page.click("#stepCancel")
        page.locator(f"#cv .n[data-k='{new}']").wait_for(state="detached")
        assert steps(page)["paid"]["inputs"] == ["orders"]
        page.keyboard.press("ControlOrMeta+z")
        page.keyboard.press("ControlOrMeta+z")
        page.wait_for_function(
            "n => document.querySelectorAll('#cv .n').length === n", arg=len(before)
        )
        # One undo took the step, the line and the room made for it back.
        assert places(steps(page)) == places(before)
        after = drop()
        (new,) = set(after) - set(before)
        page.locator("#ins textarea").first.fill("SELECT * FROM orders")
        page.click("#stepFinish")
        page.locator("#stepFinish").wait_for(state="hidden")
        assert steps(page)[new]["inputs"] == ["orders"]
        assert steps(page)["paid"]["inputs"] == [new]


def test_escape_leaves_a_dragged_step_out_and_a_press_adds_one(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        before = keys(page)
        drag(page, "filt", line_middle(page, 0))
        page.locator(".dragged").wait_for()
        page.keyboard.press("Escape")
        page.locator(".dragged").wait_for(state="detached")
        page.mouse.up()
        assert keys(page) == before
        page.click('#lbs [data-kind="filt"]')
        page.wait_for_function(
            "n => document.querySelectorAll('#cv .n').length === n", arg=len(before) + 1
        )


def test_the_small_map_shows_for_a_job_larger_than_the_screen(tmp_path, browser):
    chain = "".join(
        f"  s{i}: {{from: {'a' if i == 1 else f's{i - 1}'}, sql: SELECT * FROM "
        f"{'a' if i == 1 else f's{i - 1}'}}}\n" for i in range(1, 25)
    )
    (tmp_path / "orders.yaml").write_text(
        f"collect:\n  a: a.csv\ntransform:\n{chain}serve:\n"
        "  qa.ids: {from: s24, mode: append}\n"
    )
    (tmp_path / "a.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, "en") as page:
        page.locator("#minimap").wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_failed_check_says_what_happened_and_the_page_still_answers(
    tmp_path, browser, lang
):
    (tmp_path / "orders.yaml").write_text(FAILING)
    (tmp_path / "a.csv").write_text("id\n1\n1\n")
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/run"):
            page.click("#go")
        ran(page)
        note = page.locator(".failNote")
        note.wait_for()
        assert "qa.ids" in note.inner_text()
        assert note.locator(".dupAdd").count() == 1
        # The page answers, so no redraw is chasing itself.
        assert step(page, "a")
        # A wider font takes more lines; none of the reason is cut off.
        page.add_style_tag(content="#cv .n small{letter-spacing:3px}")
        reason = page.locator("#cv .n.failed small span:last-child").first
        assert reason.evaluate(
            "x => x.scrollHeight <= x.clientHeight && x.scrollWidth <= x.clientWidth"
        )


PARTLY = """collect:
  a: a.csv
serve:
  qa.all: {from: a, mode: overwrite}
  qa.ids: {from: a, mode: overwrite, check: {unique: id}}
"""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_failed_check_leads_with_its_rows_and_offers_the_next_step(
    tmp_path, browser, lang
):
    words = i18n.strings(lang)
    (tmp_path / "orders.yaml").write_text(PARTLY)
    (tmp_path / "a.csv").write_text(
        "id\n" + "".join(f"{i}\n" for i in range(100, 120)) + "7\n7\n"
    )
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/run"):
            page.click("#go")
        ran(page)
        # In the head, and in the place of Run as the main action.
        assert page.locator("#resumeRun:visible, #goResume:visible").count() == 1
        page.locator("#cv .n.failed").first.click()
        note = page.locator(".failNote")
        note.wait_for()
        said = note.inner_text()
        assert words["failKept"].format(tables="qa.ids") in said
        assert words["failLoaded"].format(tables="qa.all") in said
        rows = page.locator(".resChips ~ .sc tr")
        assert [r.strip() for r in rows.all_inner_texts()] == ["id", "7", "7"]
        assert page.locator("#rowsFailed").inner_text() == words["resFailed"] + " · 2"
        page.click("#rowsAll")
        assert rows.count() == 11
        page.click("#changeCheck")
        page.locator("#ins [data-rule], #ins [data-c]").first.wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_nothing_of_a_new_join_is_cut_in_a_narrow_desktop_window(
    tmp_path, browser, lang
):
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1200, "height": 844})
        flow = page.locator("#vw").bounding_box()
        for button in page.locator("#lbs button").all():
            box = button.bounding_box()
            assert box["x"] >= flow["x"]
            assert box["x"] + box["width"] <= flow["x"] + flow["width"]
        assert page.locator("#lbs").evaluate("x => x.scrollWidth <= x.clientWidth")
        add_step(page, "join", "paid")
        page.locator(".combineHow button").first.wait_for()
        # No word of a join kind is split over two lines.
        assert page.locator(".combineHow span").evaluate_all(
            """all => all.every(span => {
              const text = span.firstChild, range = document.createRange();
              return [...text.data.matchAll(/\\S+/g)].every(word => {
                range.setStart(text, word.index);
                range.setEnd(text, word.index + word[0].length);
                return range.getClientRects().length === 1;
              });
            })"""
        )
        assert page.locator("#stepBar p").evaluate(
            "p => [p, ...p.children].every(e => e.scrollWidth <= e.clientWidth + 1"
            " && e.scrollHeight <= e.clientHeight + 1 || e.tagName === 'SMALL' && !e.clientWidth)"
        )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_step_says_what_it_did_to_the_rows_and_columns(tmp_path, browser, lang):
    t = i18n.strings(lang)
    (tmp_path / "orders.csv").write_text("id,user_id\n1,1\n1,1\n2,2\n")
    (tmp_path / "users.csv").write_text("user_id,city\n1,a\n2,b\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv, users: users.csv}\n"
        "transform:\n"
        "  once: {dedupe: id, from: orders}\n"
        "  joined: {join: [once, users], by: user_id}\n"
        "serve:\n  qa.out: {from: joined, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        delta = page.locator("#cv .n .delta")
        # Nothing is said before a preview or a run has counted.
        page.locator("#cv .n").first.wait_for()
        assert not delta.count()
        preview(page)
        page.keyboard.press("Escape")
        said = page.locator('#cv .n[data-k="once"] .delta')
        said.wait_for()
        assert "\u22121" in said.inner_text()
        more = page.locator('#cv .n[data-k="joined"] .delta')
        assert more.inner_text().strip() == t["changeColumn"].format(n="+1")


def test_a_job_opens_without_a_right_column_until_a_step_is_pressed(tmp_path, browser):
    (tmp_path / "orders.yaml").write_text(FAILING)
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, "en") as page:
        step(page, "a")
        assert not page.locator("#ins .setPane").count()
        wide = page.locator("#cv").bounding_box()["width"]
        page.locator('#cv .n[data-k="a"]').click()
        page.locator("#ins .setPane").wait_for()
        assert page.locator("#ins .setPane").bounding_box()["width"] > 300
        assert page.locator(".vb").bounding_box()["width"] < wide + 1


TWO = """collect:
  a: a.csv
  b: a.csv
serve:
  qa.one: {from: a, mode: append}
  qa.two: {from: b, mode: append}
"""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_file_read_anew_keeps_the_choice_of_the_person(tmp_path, browser, lang):
    path = tmp_path / "orders.yaml"
    path.write_text(TWO)
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, lang) as page:
        step(page, "b")
        card = lambda key: page.locator(f'#cv .n[data-k="{key}"]')
        panel = page.locator("#ins .setPane")

        def changed(text):
            path.write_text(text)
            refocus(page)
            page.locator("#reviewed").click()

        # Nothing was chosen: nothing is.
        changed(TWO.replace("qa.two", "qa.other"))
        until(page, lambda: "qa.other" in page.inner_text("#cv"))
        assert not panel.count()
        # The chosen step is there still: it stays chosen.
        card("a").click()
        panel.wait_for()
        changed(TWO)
        until(page, lambda: "qa.two" in page.inner_text("#cv"))
        assert page.locator("#nm").input_value() == "a"
        # It is gone from the file: nothing is chosen in its place.
        changed("collect:\n  b: a.csv\nserve:\n  qa.two: {from: b, mode: append}\n")
        until(page, lambda: not page.locator('#cv .n[data-k="a"]').count())
        expect_count(panel, 0)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_save_and_load_theirs_choose_no_step_by_themselves(tmp_path, browser, lang):
    path = tmp_path / "orders.yaml"
    path.write_text(TWO)
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, lang) as page:
        panel = page.locator("#ins .setPane")

        def rename(name):
            step(page, "a")
            page.locator('#cv .n[data-k="a"]').click()
            page.fill("#nm", name)
            page.keyboard.press("Tab")

        def unchoose():
            box = page.locator("#cv").bounding_box()
            page.mouse.click(box["x"] + 20, box["y"] + box["height"] / 2)
            expect_count(panel, 0)

        rename("Mine")
        unchoose()
        with page.expect_response("**/save"):
            page.click("#save")
        page.locator("#save:disabled").wait_for()
        assert not panel.count()

        rename("Edited")
        unchoose()
        path.write_text(TWO.replace("qa.two", "qa.theirs"))
        refocus(page)
        page.click("#loadFile")
        until(page, lambda: "qa.theirs" in page.inner_text("#cv"))
        assert not panel.count()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_draft_found_later_leaves_the_choice_of_this_tab(tmp_path, browser, lang):
    path = tmp_path / "orders.yaml"
    path.write_text(TWO)
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, lang) as page:
        card = lambda key: page.locator(f'#cv .n[data-k="{key}"]')
        step(page, "a")
        card("b").click()
        page.fill("#nm", "Other tab")
        page.keyboard.press("Tab")
        kept(page)
        # The draft cannot be read at first, and this tab goes on with the file.
        page.route("**/draft_get", lambda route: route.abort("connectionreset"))
        page.reload()
        page.locator("#draftMessage.error").wait_for()
        card("a").click()
        page.fill("#nm", "Mine")
        page.keyboard.press("Tab")
        page.unroute("**/draft_get")
        page.click("#loadFile")
        until(page, lambda: "Other tab" in page.inner_text("#cv"))
        assert page.locator("#nm").input_value() == "a"


BRANCHES = """collect:
  a: a.csv
  b: a.csv
  c: a.csv
  d: a.csv
transform:
  one: {from: a, sql: SELECT * FROM a}
serve:
  qa.one: {from: one, mode: append}
  qa.two: {from: b, mode: append}
  qa.three: {from: c, mode: append}
  qa.four: {from: d, mode: append}
"""


def spot(page, key):
    """The middle of a card's shape on the screen."""
    return tuple(
        page.locator(f"#cv .n[data-k='{key}'] .shape, #cv .n[data-k='{key}'] svg")
        .first.evaluate(
            "s => {const r = s.getBoundingClientRect();"
            "return [r.x + r.width / 2, r.y + r.height / 2]}"
        )
    )


def dropped(page, to):
    before = set(keys(page))
    drag(page, "filt", to)
    page.locator(".dragged").wait_for()
    page.mouse.up()
    page.wait_for_function(
        "n => document.querySelectorAll('#cv .n').length === n", arg=len(before) + 1
    )
    (new,) = set(keys(page)) - before
    return new


def near(got, wanted):
    return abs(got[0] - wanted[0]) < 12 and abs(got[1] - wanted[1]) < 12


def test_a_step_of_the_bar_lands_where_it_is_let_go(tmp_path, browser):
    # Under the column of the transforms, clear of every step and of the bar.
    (tmp_path / "orders.yaml").write_text(BRANCHES)
    (tmp_path / "a.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1440, "height": 1100})
        page.wait_for_timeout(300)
        lowest = max(spot(page, key)[1] for key in keys(page))
        to = (spot(page, "one")[0], lowest + 60)
        others = {key: spot(page, key) for key in keys(page)}
        new = dropped(page, to)
        page.wait_for_timeout(300)
        assert near(spot(page, new), to), (spot(page, new), to)
        assert all(near(spot(page, key), at) for key, at in others.items())


def test_a_step_let_go_on_a_line_stands_between_its_two_steps(tmp_path, browser):
    (tmp_path / "orders.yaml").write_text(BRANCHES)
    (tmp_path / "a.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1440, "height": 900})
        page.wait_for_timeout(300)
        edges = [
            (a, b)
            for b, s in steps(page).items()
            for a in s.get("inputs", [])
        ]
        for a, b in (("a", "one"),):
            index = next(
                int(i)
                for i in page.locator("#sv .hit").evaluate_all(
                    "all => all.map(p => p.dataset.i)"
                )
                if (a, b) == edges[int(i)]
            )
            at = line_middle(page, index)
            new = dropped(page, at)
            page.wait_for_timeout(300)
            left, here, right = spot(page, a), spot(page, new), spot(page, b)
            assert left[0] < here[0] < right[0], (left, here, right)
            assert abs(here[1] - at[1]) < 12, (here, at)
            boxes = [
                page.locator(f"#cv .n[data-k='{key}']").bounding_box()
                for key in (a, new, b)
            ]
            assert boxes[0]["x"] + boxes[0]["width"] <= boxes[1]["x"] + 1
            assert boxes[1]["x"] + boxes[1]["width"] <= boxes[2]["x"] + 1


def test_the_heading_of_the_last_run_does_not_run_into_the_words_before_it(
    tmp_path, browser
):
    (tmp_path / "orders.csv").write_text("id,amount\n1,5\n2,7\n")
    with editor(tmp_path, browser, "en") as page:
        with page.expect_response("**/run"):
            page.click("#go")
        ran(page)
        # Opened again, the page has the run's counts and no sample rows.
        page.reload()
        page.locator("#cv .n[data-k='paid']").click()
        hint = page.get_by_text("Preview to see sample rows.").bounding_box()
        heading = page.get_by_text("Last run", exact=True).bounding_box()
        assert heading["y"] >= hint["y"] + hint["height"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_yaml_of_the_job_stands_beside_its_flow(tmp_path, browser, lang):
    t = i18n.strings(lang)
    (tmp_path / "orders.csv").write_bytes(Path("examples/orders.csv").read_bytes())
    path = tmp_path / "orders.yaml"
    path.write_text(
        "collect:\n  orders: orders.csv\n\n"
        "transform:\n  paid:\n    from: orders\n"
        "    sql: SELECT * FROM orders WHERE 'password=hunter22' <> ''\n\n"
        "serve:\n  sales.orders:\n    from: paid\n    mode: append\n"
    )
    with editor(tmp_path, browser, lang) as page:
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        asked = []
        page.on("request", lambda request: asked.append(request.url))
        page.reload()
        page.locator("#cv .n").first.wait_for()
        assert not page.locator("#yaml").count()
        assert not [url for url in asked if "editor-yaml" in url]

        page.get_by_role("button", name=t["yamlBoth"], exact=True).click()
        text = page.locator("#yaml .yamlText")
        text.filter(has_text="orders: orders.csv").wait_for()
        assert [url for url in asked if url.endswith("/part/editor-yaml.js")]
        # The narrower flow keeps its controls apart.
        page.set_viewport_size({"width": 1100, "height": 860})
        page.wait_for_function(
            "() => {const a = document.querySelector('#finder').getBoundingClientRect(),"
            " b = document.querySelector('.zm').getBoundingClientRect();"
            " return a.right <= b.left || a.bottom <= b.top}"
        )
        # A password which was written into the file is not shown.
        assert "password=[redacted]" in text.inner_text()
        assert "hunter22" not in page.locator("#yaml").inner_text()

        # The chosen step's own lines are marked, and no others.
        page.locator("#cv .n[data-k=orders]").click()
        marked = page.locator("#yaml .yamlText .on")
        marked.filter(has_text="orders: orders.csv").wait_for()
        assert marked.count() == 1

        # An edit which is not saved is in it, and the file is as it was.
        before = path.read_bytes()
        page.locator("#cv .n[data-k=paid]").click()
        marked.filter(has_text="paid:").wait_for()
        page.fill("#nm", "settled")
        page.press("#nm", "Tab")
        marked.filter(has_text="title: settled").wait_for()
        assert path.read_bytes() == before

        page.click("#yamlCopy")
        page.locator("#yamlCopy").filter(has_text=t["aiCopied"]).wait_for()
        copied = page.evaluate("navigator.clipboard.readText()")
        assert "title: settled" in copied and "hunter22" not in copied

        # The browser keeps the choice.
        page.reload()
        page.locator("#yaml .yamlText").wait_for()
        page.get_by_role("button", name=t["yamlFlow"], exact=True).click()
        assert not page.locator("#yaml").count()
        page.reload()
        page.locator("#cv .n").first.wait_for()
        assert not page.locator("#yaml").count()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_an_older_server_without_the_yaml_part_is_not_said_to_be_down(tmp_path, browser, lang):
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        # As a server of an earlier version, which has no such part.
        page.route("**/part/editor-yaml.js", lambda route: route.fulfill(status=404, body="no"))
        page.get_by_role("button", name=t["yamlBoth"], exact=True).click()
        later = page.locator(".codeLater")
        later.filter(has_text=t["partUpdated"]).wait_for()
        assert not later.locator("button").count()


OUTSIDE = """() => {
  const out = [];
  const inside = (boxes, frame) => {
    const room = document.querySelector(frame).getBoundingClientRect();
    for (const e of document.querySelectorAll(boxes)) {
      const b = e.getBoundingClientRect();
      if (b.width && (b.left < room.left - 1 || b.right > room.right + 1))
        out.push(frame + ": " + (e.id || e.dataset.kind || e.className));
    }
  };
  inside("#lbs, #lbs button, .zm, .zm button, #filesButton, #finder", ".vb");
  inside(".resPane .resHead > *", ".resPane");
  if (!document.querySelector("#lbs [data-kind=load]").getBoundingClientRect().width)
    out.push("no table button");
  return out;
}"""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_no_part_of_the_bar_lies_outside_the_flow(tmp_path, browser, lang):
    for name in ("orders.csv", "orders.yaml"):
        (tmp_path / name).write_bytes(Path("examples", name).read_bytes())
    with editor(tmp_path, browser, lang) as page:
        for yaml in (False, True):
            page.locator("#flowView button").nth(int(yaml)).click()
            for chosen in (False, True):
                if chosen:
                    page.locator("#cv .n[data-k=paid]").click()
                for width in (900, 1080, 1100, 1280, 1440, 1600, 1920):
                    page.set_viewport_size({"width": width, "height": 900})
                    page.evaluate("new Promise(f => setTimeout(f, 150))")
                    said = (width, yaml, chosen)
                    assert page.evaluate(OUTSIDE) == [], said
            page.reload()
            page.locator("#cv .n").first.wait_for()


READS_BY_NAME = """collect:
  orders: orders.csv
transform:
  paid:
    from: orders
    sql: SELECT orders.id, 'orders' AS src FROM orders WHERE orders.amount > 0
serve:
  qa.paid: {from: paid, mode: append}
"""


def test_a_sql_which_names_the_schema_still_reads_its_input(tmp_path, browser):
    (tmp_path / "orders.csv").write_text("id,amount\n1,5\n2,7\n3,9\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  orders: orders.csv\n\ntransform:\n  paid:\n    from: orders\n"
        "    sql: SELECT public.orders.id, amount FROM datafusion.public.orders\n\n"
        "serve:\n  sales.orders:\n    from: paid\n    mode: append\n"
    )
    with editor(tmp_path, browser, "en") as page:
        before = keys(page)
        page.locator("#sv .pl").first.focus()
        page.keyboard.press("Enter")
        page.click('[role=menu] [data-t="filt"]')
        (new,) = set(keys(page)) - set(before)
        page.click('#ins [data-f="mode"]')  # Write SQL.
        page.fill('#ins [data-c="0"]', "amount > 6")
        page.click("#applyInsertion")
        page.wait_for_function("() => !document.querySelector('#applyInsertion')")
        wanted = f"SELECT public.{new}.id, amount FROM datafusion.public.{new}"
        assert steps(page)["paid"]["query"] == wanted
        preview(page)
        counted = page.locator('#report .pvSteps [data-k="paid"] .c')
        assert counted.text_content().startswith("2")


@pytest.mark.parametrize("way", ["plus", "drag", "menu"])
def test_a_filter_put_before_sql_is_what_the_sql_reads(tmp_path, browser, way):
    (tmp_path / "orders.csv").write_text("id,amount\n1,5\n2,7\n3,9\n")
    (tmp_path / "orders.yaml").write_text(READS_BY_NAME)
    with editor(tmp_path, browser, "en") as page:
        before = keys(page)
        if way == "drag":
            new = dropped(page, line_middle(page, 0))
        else:
            if way == "plus":
                page.locator("#sv .pl").first.focus()
                page.keyboard.press("Enter")
            else:
                page.locator('#sv .hit[data-i="0"]').click(force=True)
                page.click("#bt")
            page.click('[role=menu] [data-t="filt"]')
            (new,) = set(keys(page)) - set(before)
        page.click('#ins [data-f="mode"]')  # Write SQL.
        page.fill('#ins [data-c="0"]', "amount > 6")
        page.click("#stepFinish" if way == "drag" else "#applyInsertion")
        page.wait_for_function(
            "() => !document.querySelector('#applyInsertion')"
        )
        job = steps(page)
        assert job["paid"]["inputs"] == [new]
        # Its columns say which table they come from, and the text stays.
        wanted = f"SELECT {new}.id, 'orders' AS src FROM {new} WHERE {new}.amount > 0"
        assert job["paid"]["query"] == wanted
        preview(page)
        counted = page.locator('#report .pvSteps [data-k="paid"] .c')
        assert counted.text_content().startswith("2")
        page.click("#closeReport")

        # Taken out again, the SQL reads the table before it.
        page.locator(f"#cv .n[data-k='{new}']").click()
        page.click("#del")
        job = steps(page)
        assert job["paid"]["inputs"] == ["orders"]
        assert "FROM orders WHERE orders.amount > 0" in job["paid"]["query"]
        # One undo takes back the step, the lines and the SQL together.
        page.keyboard.press("ControlOrMeta+z")
        job = steps(page)
        assert job["paid"]["inputs"] == [new] and job["paid"]["query"] == wanted


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_name_the_sql_cannot_follow_is_said_and_nothing_runs(tmp_path, browser, lang):
    t = i18n.strings(lang)
    (tmp_path / "orders.csv").write_text("id,amount\n1,5\n2,7\n")
    # "orders" is a column's name here as well, so it is not rewritten.
    (tmp_path / "orders.yaml").write_text(
        READS_BY_NAME.replace("'orders' AS src", "id AS orders")
    )
    with editor(tmp_path, browser, lang) as page:
        new = dropped(page, line_middle(page, 0))
        page.click('#ins [data-f="mode"]')  # Write SQL.
        page.fill('#ins [data-c="0"]', "amount > 6")
        page.click("#stepFinish")
        page.locator("#cv .n[data-k=paid]").click()
        said = t["sqlNotInput"].format(name="orders", inputs=new)
        assert page.inner_text("#sqlName") == said
        ran_at_all = []
        page.on("request", lambda r: ran_at_all.append(r.url.endswith("/run")))
        page.click("#go")
        page.wait_for_timeout(1000)
        assert not any(ran_at_all)
        page.fill("#ins textarea", f"SELECT id AS orders FROM {new}")
        page.locator("#sqlName").wait_for(state="detached")


def test_a_chosen_step_of_a_long_job_is_shown_whole_in_the_yaml(tmp_path, browser):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    steps_ = "".join(
        f"  f{i}:\n    from: orders\n    filter: id > {i}\n" for i in range(30)
    )
    tall = "".join(f"      , id AS c{i}\n" for i in range(80))
    (tmp_path / "orders.yaml").write_text(
        f"collect:\n  orders: orders.csv\ntransform:\n{steps_}"
        f"  tall:\n    from: orders\n    sql: |\n      SELECT id\n{tall}      FROM orders\n"
    )
    shown = """() => {
      const room = document.querySelector('#yaml .yamlText').getBoundingClientRect();
      const on = [...document.querySelectorAll('#yaml .yamlText .on')]
        .map(e => e.getBoundingClientRect());
      if (!on.length) return null;
      return [on[0].top - room.top, on.at(-1).bottom - room.bottom, on.at(-1).bottom - on[0].top, room.height];
    }"""
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1440, "height": 900})
        page.get_by_role("button", name=i18n.strings("en")["yamlBoth"], exact=True).click()
        page.locator("#yaml .yamlText>div").first.wait_for()
        page.locator("#cv .n[data-k=f25]").click()
        page.locator("#yaml .on").filter(has_text="f25:").wait_for()
        top, bottom, height, room = page.evaluate(shown)
        assert height < room and top >= -1 and bottom <= 1, (top, bottom)
        page.locator("#cv .n[data-k=tall]").click()
        page.locator("#yaml .on").filter(has_text="tall:").wait_for()
        top, _, height, room = page.evaluate(shown)
        assert height > room and abs(top) < 12, (top, height, room)


def test_a_hand_which_moves_a_little_on_the_plus_only_presses(tmp_path, browser):
    (tmp_path / "orders.yaml").write_text(TWO)
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, "en") as page:
        dot = page.locator('#cv .n[data-k="a"] .pt.out').bounding_box()
        x, y = dot["x"] + dot["width"] / 2, dot["y"] + dot["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 7, y + 3, steps=3)
        # No line is drawn after the hand: this is no drag.
        assert not page.locator("#sv path.e.on").count()
        page.mouse.up()
        page.locator("[role=menu]").wait_for()
        page.keyboard.press("Escape")
        # A pull which is meant still draws it.
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 60, y + 40, steps=5)
        assert page.locator("#sv path.e.on").count() == 1
        page.mouse.up()
