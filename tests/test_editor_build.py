"""What a new user met while building jobs step by step."""

import re

import pytest

from icebrewer import i18n
from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, card, chosen, editor, kept, keys, open_step, page_job, saved, step, undo, until, view,
)


def project(root, transform, serve):
    (root / "orders.csv").write_text("id,user_id,amount\n1,1,10\n1,1,10\n2,2,20\n")
    (root / "users.csv").write_text("user_id,city\n1,a\n2,b\n")
    (root / "orders.yaml").write_text(
        "collect: {orders: orders.csv, users: users.csv}\n"
        + (f"transform:\n{transform}" if transform else "")
        + f"serve:\n{serve}"
    )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_inputs_with_one_name_are_told_apart(tmp_path, browser, lang):  # noqa: F811
    project(
        tmp_path,
        "  joined: {join: [orders, users], by: user_id}\n",
        "  qa.out: {from: joined, mode: overwrite}\n",
    )
    with editor(tmp_path, browser, lang) as page:
        for key in ("orders", "users"):
            open_step(page, key)
            page.fill("#nm", "File")
        open_step(page, "joined")
        text = page.locator("#combine").inner_text()
        assert "orders" in text and "users" in text and "File" not in text
        # A name of its own is still what is shown.
        open_step(page, "users")
        page.fill("#nm", "People")
        open_step(page, "joined")
        text = page.locator("#combine").inner_text()
        assert "File" in text and "People" in text
        assert "orders" not in text and "users" not in text


def test_card_follows_a_change_made_by_click(tmp_path, browser):  # noqa: F811
    project(
        tmp_path,
        "  once: {dedupe: id, from: orders}\n",
        "  qa.out: {from: once, mode: overwrite}\n",
    )
    with editor(tmp_path, browser, "ko") as page:
        open_step(page, "once")
        card = page.locator(".n[data-k=once] small")
        assert "id" in card.inner_text()
        page.locator("#summaryStep .sumChip button").last.click()
        assert i18n.strings("ko")["summaryNoKey"] in card.inner_text()


# Where the line starts which has no button for adding a step on it.
BARE_LINES = """() => [...document.querySelectorAll('#sv .eg')]
  .filter(line => !document.querySelector(
    `#sv .pl[data-p="${line.querySelector('.hit').dataset.i}"]`))
  .map(line => {
    const path = line.querySelector('.hit');
    const at = path.getPointAtLength(0).matrixTransform(path.getScreenCTM());
    return [...document.querySelectorAll('#cv .n')].find(card => {
      const box = card.getBoundingClientRect();
      // The flow runs from left to right: a line leaves the right of its shape.
      const z = box.width / 132;
      return Math.abs(at.x - box.x - box.width / 2 - 24 * z) < 3
        && Math.abs(at.y - box.y - 22 * z) < 3;
    })?.dataset.k;
  })"""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_only_a_table_follows_a_check(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(
        tmp_path,
        "  other: {filter: 'user_id > 0', from: users}\n",
        "  qa.out: {from: orders, mode: overwrite, check: {not_null: [id]}}\n",
    )
    with editor(tmp_path, browser, lang) as page:
        steps = page_job(page)["steps"]
        (check,) = [k for k, s in steps.items() if s["type"] == "check"]
        (table,) = [k for k, s in steps.items() if s["type"] == "load"]
        assert page.evaluate(BARE_LINES) == [check]
        card(page, check).focus()
        page.keyboard.press("+")
        offered = page.locator("[role=menuitem]:visible")
        assert offered.count() == 1
        page.keyboard.press("Escape")
        # Drag the check's output onto a step which is not a table.
        start = card(page, check).locator(".out").bounding_box()
        end = card(page, "other").bounding_box()
        page.mouse.move(start["x"] + start["width"] / 2, start["y"] + start["height"] / 2)
        page.mouse.down()
        page.mouse.move(end["x"] + end["width"] / 2, end["y"] + end["height"] / 2, steps=8)
        page.mouse.up()
        page.get_by_text(t["badLink"], exact=True).wait_for()
        assert step(page, "other") == steps["other"]

        # Without its table the job is not saved, and the step is shown
        # in place of the key that the engine names.
        card(page, table).click()
        page.click("#del")
        card(page, table).wait_for(state="detached")
        assert card(page, check).count()
        card(page, "other").click()
        page.click("#save")
        said = t["checkAside"].format(name=page.inner_text(f".n[data-k='{check}'] b"))
        page.locator("#alert").filter(has_text=said).wait_for()
        assert "serve." not in page.inner_text("#alert")
        assert chosen(page) == check


def refused_save(page):
    """Save a job whose table takes each key once while its rows repeat one.
    Returns the step of the table."""
    steps = page_job(page)["steps"]
    (table,) = [k for k, s in steps.items() if s["type"] == "load"]
    open_step(page, "orders")
    page.fill("#nm", "Rows")
    assert chosen(page) == "orders"
    page.click("#save")
    return table


def test_save_error_names_the_table_not_its_key(tmp_path, browser):  # noqa: F811
    project(tmp_path, "", "  qa.out: {from: orders, mode: upsert, key: id}\n")
    with editor(tmp_path, browser, "ko") as page:
        key = refused_save(page)
        page.locator("#alert").filter(has_text="qa.out: ").wait_for()
        assert f"{key}:" not in page.inner_text("#alert")
        assert chosen(page) == key


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_calculation_row_and_its_missing_message(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(
        tmp_path,
        "  totals: {from: orders, group_by: user_id, metrics: {n: 'count(*)'}}\n",
        "  qa.out: {from: totals, mode: overwrite}\n",
    )
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "totals")
        page.get_by_text(t["summaryAddCalc"]).click()
        row = page.locator("#summaryStep .sumCalc").last
        picker = row.locator(".sfCombo").bounding_box()
        remove = row.locator(".sfDel").bounding_box()
        assert picker["width"] > 60
        assert abs(picker["y"] - remove["y"]) < 8
        # The function has room for its own words, and the result name the line below.
        short = row.locator("select").evaluate(
            """el => { const css = getComputedStyle(el), pen = document.createElement('canvas').getContext('2d');
            pen.font = css.fontWeight + ' ' + css.fontSize + ' ' + css.fontFamily;
            const around = ['paddingLeft', 'paddingRight', 'borderLeftWidth', 'borderRightWidth'];
            return pen.measureText(el.options[el.selectedIndex].text).width
              + around.reduce((sum, side) => sum + parseFloat(css[side]), 0) - el.offsetWidth; }"""
        )
        assert short <= 0
        assert row.locator("input").bounding_box()["y"] > picker["y"] + picker["height"]
        row.locator("select").select_option("avg")
        assert row.locator(".sfCombo>span").first.evaluate(
            "el => el.scrollWidth <= el.clientWidth"
        )
        page.click("#stepFinish")
        line = page.inner_text("#stepBar p")
        assert not re.search(r"(\S+): \1 ", line), line


def test_unfinished_table_step(tmp_path, browser):  # noqa: F811
    t = i18n.strings("ko")
    project(tmp_path, "", "  qa.out: {from: orders, mode: overwrite}\n")
    with editor(tmp_path, browser, "ko") as page:
        key = add_step(page, "load", "users")
        page.click("#stepFinish")
        field = page.locator("#tableStep #newSchema")
        box = field.bounding_box()
        mark = page.locator("#tableStep label:has(#newSchema) .req").bounding_box()
        hint = page.locator("#tableStep .fieldError:not(:empty)").bounding_box()
        # The mark is beside the label, the message under the whole row.
        assert mark["y"] + mark["height"] <= box["y"] + 2
        assert hint["y"] >= box["y"] + box["height"] - 2
        # A table that is not named yet keeps its title over a reload.
        title = page.locator(f".n[data-k={key}] b").inner_text()
        kept(page)
        page.reload()
        page.locator(f".n[data-k={key}]").wait_for()
        assert page.locator(f".n[data-k={key}] b").inner_text() == title != key
        assert t["draftRestored"] in page.inner_text("#draftNotice")


def test_removal_notice_is_not_against_the_edge(tmp_path, browser):  # noqa: F811
    project(tmp_path, "", "  qa.out: {from: orders, mode: overwrite}\n")
    with editor(tmp_path, browser, "ko") as page:
        page.locator(".n[data-k=users]").click()
        page.click("#del")
        notice = page.locator("#removedEdit")
        assert notice.evaluate("e=>parseFloat(getComputedStyle(e).paddingLeft)") >= 8


def test_filter_names_its_field_as_the_panel_does(tmp_path, browser):  # noqa: F811
    t = i18n.strings("ko")
    project(
        tmp_path,
        "  big: {filter: 'amount > 1', from: orders}\n",
        "  qa.out: {from: big, mode: overwrite}\n",
    )
    with editor(tmp_path, browser, "ko") as page:
        open_step(page, "big")
        page.fill('[data-f="0:a"]', "")
        card(page, "users").click()
        said = page.locator("#stepLeave[open] p").first.inner_text()
        assert said == t["leaveEmptyOne"].format(n=1, fields=t["condition"])


def test_large_sql_editor_on_a_short_screen(tmp_path, browser):  # noqa: F811
    project(
        tmp_path,
        "  q: {sql: 'SELECT * FROM orders', from: orders}\n",
        "  qa.out: {from: q, mode: overwrite}\n",
    )
    with editor(tmp_path, browser, "ko") as page:
        open_step(page, "q")
        page.get_by_role("button", name=i18n.strings("ko")["sqlStepBigger"]).click()
        page.set_viewport_size({"width": 640, "height": 360})
        # The edges follow at the resize event. At this width the rail lies above.
        page.wait_for_function("() => document.querySelector('.sqlBig').getBoundingClientRect().left === 0")
        columns = page.locator(".sqlBig .sqlColumns").bounding_box()
        main = page.locator(".sqlBig .sqlMain").bounding_box()
        assert columns["x"] + columns["width"] <= main["x"]


def test_check_screen_wording_is_polite_plain():
    t = i18n.strings("ko")
    for key, value in t.items():
        if key.startswith(("checks", "sqlStep", "scope")) or key in (
            "duplicateRule",
            "noIdentity",
        ):
            assert not re.search("니다|니까", value), key


def test_first_undo_keeps_a_restored_new_job(tmp_path, browser):  # noqa: F811
    project(tmp_path, "", "  qa.out: {from: orders, mode: overwrite}\n")
    with editor(tmp_path, browser, "ko") as page:
        page.goto(page.url.split("?")[0].rstrip("/") + "/?file=fresh.yaml&new=")
        page.locator(".emptyAdd").first.wait_for()
        add_step(page, "file")
        page.wait_for_url("**draft=**")
        page.reload()
        page.locator(".n").wait_for()
        undo(page)
        assert page.locator(".n").count() == 1


def test_source_is_titled_by_its_file_until_renamed(tmp_path, browser):  # noqa: F811
    project(tmp_path, "", "  qa.out: {from: orders, mode: overwrite}\n")
    (tmp_path / "Sales_2026.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, "ko") as page:
        add_step(page, "file")
        path = page.locator('#ins [data-c="0"]')
        name = page.locator("#cv .n.s b")
        for typed, title in [
            ("Sales_2026.csv", "Sales_2026"),
            # Another source is called "users" already.
            ("users.csv", "users 2"),
            ("", "users 2"),
        ]:
            path.fill(typed)
            assert name.inner_text() == page.input_value("#nm") == title
        page.fill("#nm", "people")
        path.fill("orders.csv")
        assert name.inner_text() == page.input_value("#nm") == "people"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_one_name_per_type(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "", "  qa.out: {from: orders, mode: overwrite}\n")
    spellings = [
        (["int32", "int"], "typeInt"),
        (["int64", "long"], "typeLong"),
        (["double", "decimal"], "typeDecimal"),
        (["string", "large_string"], "typeText"),
        (["date32[day]", "date"], "typeDate"),
        (["timestamp[us]", "timestamptz"], "typeTime"),
        (["bool", "boolean"], "typeBool"),
    ]
    # A preview's answer whose table has a column of every spelling.
    columns = [dict(name=name, type=name) for spelled, _ in spellings for name in spelled]
    rows = dict(total=0, whole=True, columns=columns, rows=[])
    with editor(tmp_path, browser, lang) as page:
        page.route("**/flow_rows", lambda sent: sent.fulfill(json=rows))
        page.click("#verify")
        shown = page.locator("#report .pvRows th small")
        shown.first.wait_for()
        assert shown.all_inner_texts() == [
            t[key] for spelled, key in spellings for _ in spelled
        ]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_duplicate_keys_offer_the_step_that_removes_them(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "", "  qa.out: {from: orders, mode: upsert, key: id}\n")
    with editor(tmp_path, browser, lang) as page:
        refused_save(page)
        page.locator("#alert .dupAdd").wait_for()
        text = page.inner_text("#alert")
        assert "id" in text and "SELECT" not in text and "docs/" not in text
        page.click("#alert .dupAdd")
        added = step(page, chosen(page))
        assert [added["type"], added["key"]] == ["dedupe", "id"]
        assert page.input_value("#nm") == i18n.strings(lang)["dedupe"]
        # It stands before the table at once, not beside the line.
        page.locator("#applyInsertion").wait_for(state="hidden")
        until(page, lambda: step(page, "publish")["inputs"] == [chosen(page)])


def test_another_refusal_offers_no_deduplicate(tmp_path, browser):  # noqa: F811
    project(tmp_path, '  big: {from: orders, filter: "amount > 0"}\n', "  qa.out: {from: big, mode: overwrite}\n")
    with editor(tmp_path, browser, "en") as page:
        page.route("**/flow", lambda sent: sent.fulfill(json=dict(error="big: refused")))
        page.click("#verify")
        page.locator("#report .error").get_by_text("refused").wait_for()
        assert not page.locator(".dupAdd").count()


def test_error_names_the_step_not_its_line(tmp_path, browser):  # noqa: F811
    project(
        tmp_path,
        "  q: {sql: 'SELECT * FROM orders', from: orders}\n",
        "  qa.out: {from: q, mode: overwrite}\n",
    )
    with editor(tmp_path, browser, "ko") as page:
        open_step(page, "q")
        page.fill("#nm", "SQL")
        page.route(
            "**/save",
            lambda sent: sent.fulfill(
                status=400, json={"error": "transform.q (line 21): nope"}
            ),
        )
        page.click("#save")
        page.locator("#alert").filter(has_text="nope").wait_for()
        assert page.inner_text("#alert") == "SQL: nope"


def test_a_file_card_names_its_kind(tmp_path, browser):  # noqa: F811
    # ORC is read, so its card says so, as a Parquet or Avro card does.
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: a.parquet, b: b.avro, c: c.orc}\n"
        "serve:\n  qa.out: {from: a, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        assert [
            page.locator(f".n[data-k={key}] small em").inner_text() for key in "abc"
        ] == ["PARQUET", "AVRO", "ORC"]


@pytest.mark.usefixtures("local_tokenizer")
@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("width", [1280, 420])
def test_the_search_box_and_its_button_share_a_row(
    tmp_path, browser, lang, width  # noqa: F811
):
    (tmp_path / "docs.csv").write_text("document_id,text\n1,hello\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {docs: docs.csv}\n"
        "transform:\n  vectors: {embed: text, from: docs}\n"
        "serve:\n  kb.docs: {from: vectors, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": width, "height": 800})
        (table,) = set(keys(page)) - {"docs", "vectors"}
        card(page, table).click()
        page.click('#ins [data-b="search"]')
        field = page.locator("#searchForm input").bounding_box()
        button = page.locator("#searchForm button").bounding_box()
        assert field["y"] == button["y"] and field["width"] > 3 * button["width"]


@pytest.mark.usefixtures("local_tokenizer")
def test_a_search_hit_without_a_distance_is_shown(tmp_path, browser):  # noqa: F811
    (tmp_path / "docs.csv").write_text("document_id,text\n1,hello\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {docs: docs.csv}\n"
        "transform:\n  vectors: {embed: text, from: docs}\n"
        "serve:\n  kb.docs: {from: vectors, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        # What the server answers for a vector of zeros.
        page.route(
            "**/search",
            lambda route: route.fulfill(
                json={
                    "hits": [{"distance": None, "text": "row 0", "path": None}],
                    "words": [["apple", True]],
                }
            ),
        )
        (table,) = set(keys(page)) - {"docs", "vectors"}
        card(page, table).click()
        page.click('#ins [data-b="search"]')
        page.fill("#searchForm input", "apple")
        page.click("#searchForm button")
        page.locator("#hits").filter(has_text="row 0").wait_for()
        # The place stands where the distance stood, and nothing says "null".
        assert page.locator("#hits b").inner_text() == "1"
        assert "null" not in page.locator("#hits").inner_text()


def test_two_sources_are_not_given_one_name(tmp_path, browser):  # noqa: F811
    project(tmp_path, "", "  qa.out: {from: orders, mode: overwrite}\n")
    (tmp_path / "more").mkdir()
    (tmp_path / "more/orders.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, "en") as page:
        first = page.locator(".n[data-k=orders]").get_attribute("data-full")
        add_step(page, "file")
        page.fill('[data-c="0"]', "more/orders.csv")
        page.locator('[data-c="0"]').press("Tab")
        until(page, lambda: page.input_value("#nm").startswith("orders"))
        assert first and page.input_value("#nm") == "orders 2"
