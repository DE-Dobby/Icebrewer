"""Names, values and titles which look like markup are shown, never read as markup.

The page's policy would stop a handler inside them from running, so the tests
look for the element itself.
"""

import json
from html import escape

import pytest

from icebrewer import i18n
from editor_core import details, open_step
from test_editor_menus import browser, editor  # noqa: F401  (fixture)
from test_parts import para, word

# A column, a value and a title. The quote would end an attribute.
COLUMN = '"><img class=harm src=x>'
VALUE = "<img class=harm src=y>"
TITLE = "<img class=harm src=z>"

STEPS = {
    "filtered": "filter: order_id > 0",
    "summed": "group_by: region, metrics: {n: count(*)}",
    "unique_rows": "dedupe: order_id",
    "tidied": "columns: {}, skip: [other]",
    "query": "sql: SELECT * FROM orders",
}


def project(tmp_path):
    header = '"' + COLUMN.replace('"', '""') + '"'
    (tmp_path / "orders.csv").write_text(
        f"order_id,region,other,{header}\n1,{VALUE},a,{VALUE}\n2,b,b,c\n"
    )
    steps = "".join(
        f"  {name}: {{title: '{TITLE} {name}', from: orders, {body}}}\n"
        for name, body in STEPS.items()
    )
    served = "".join(f"  qa.{name}: {{from: {name}, mode: overwrite}}\n" for name in STEPS)
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        f"transform:\n{steps}"
        f"  joined: {{title: '{TITLE} join', join: [orders, filtered], by: order_id, how: left}}\n"
        f"  combined: {{title: '{TITLE} union', union: [orders, filtered], missing: null}}\n"
        f"serve:\n{served}  qa.joined: {{from: joined, mode: overwrite}}\n"
        "  qa.combined: {from: combined, mode: overwrite}\n"
        "  qa.checked:\n    from: orders\n    mode: overwrite\n"
        f"    check: {{values: {{region: [b, {json.dumps(VALUE)}]}}, unique: {json.dumps(COLUMN)}}}\n"
    )


def leave(page):
    """Takes back what the last panel changed, so that another can be opened."""
    cancel = page.locator("#stepCancel")
    if cancel.is_visible():
        cancel.click()


def harmless(page, *shown):
    """No element came out of the data, and the text is there to read."""
    assert page.locator(".harm").count() == 0
    text = page.inner_text("body")
    for words in shown:
        assert words in text, words


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_every_transform_panel(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        harmless(page, TITLE)
        open_step(page, "filtered")
        # The column list and the values of a column.
        page.locator('[data-f="0:col"]').click()
        page.locator(".sfList .sfOption").filter(has_text=COLUMN).wait_for()
        harmless(page, COLUMN)
        page.fill('[data-f="0:col:search"]', "region")
        page.press('[data-f="0:col:search"]', "Enter")
        page.select_option('[data-f="0:op"]', "oneof")
        page.click('[data-f="0:values"]')
        page.locator(".sfList .sfOption").filter(has_text=VALUE).wait_for()
        harmless(page, VALUE)
        page.keyboard.press("Escape")

        leave(page)
        open_step(page, "summed")
        page.locator('#summaryStep [data-f="addGroup"]').click()
        page.locator("#summaryStep [role=option]").filter(has_text=COLUMN).wait_for()
        harmless(page, COLUMN)
        page.keyboard.press("Escape")

        leave(page)
        open_step(page, "unique_rows")
        page.locator('#summaryStep [data-f="addKey"]').click()
        page.locator("#summaryStep [role=option]").filter(has_text=COLUMN).wait_for()
        harmless(page, COLUMN)
        page.keyboard.press("Escape")

        leave(page)
        open_step(page, "tidied")
        page.locator("#tidy .tidyRow").nth(3).wait_for()
        assert page.locator("#tidy .tidyName").last.input_value() == COLUMN
        harmless(page)
        page.locator('#tidy [data-f="new"]').click()
        page.locator('#tidy [data-f="form:kind"]').select_option("fill")
        page.locator('#tidy [data-f="form:col"]').click()
        page.locator("#tidy .sfList .sfOption").filter(has_text=COLUMN).wait_for()
        harmless(page, COLUMN)
        page.keyboard.press("Escape")

        leave(page)
        open_step(page, "query")
        page.locator(".sqlChips button").filter(has_text=COLUMN).wait_for()
        page.click('[data-f="sqlStep:run"]')
        page.locator(".sqlDone").wait_for()
        harmless(page, COLUMN, VALUE)

        leave(page)
        open_step(page, "joined")
        page.locator("#combine .combineChips button").first.wait_for()
        harmless(page, COLUMN)
        leave(page)
        open_step(page, "combined")
        page.locator("#combine table").wait_for()
        page.click('[data-f="same"]') if page.locator('[data-f="same"]').count() else None
        harmless(page)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_table_checks_and_run(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.locator("#cv .n[data-k^=verify]").click()
        page.click('#ins [data-b="cfg"]')
        page.locator(".checksRule").first.wait_for()
        page.locator('.checksRule[data-kind="values"] .checksHead button').first.click()
        page.locator(".checksValues label").filter(has_text=VALUE).wait_for()
        harmless(page, COLUMN, VALUE)

        leave(page)
        open_step(page, "publish")
        page.click("#openColumns")
        page.locator("#columnsDlg[open] tr[data-row]").first.wait_for()
        harmless(page, COLUMN)
        page.click("#cdOk")
        page.click('#ins [data-load="incremental"]')
        page.click("[data-f=pick2]")
        page.locator("[data-columns='2'] [role=option]").first.wait_for()
        harmless(page, COLUMN)
        page.keyboard.press("Escape")
        page.click('#ins [data-load="overwrite"]')

        leave(page)
        details(page)
        page.locator("#report[open]").wait_for()
        harmless(page, TITLE)
        page.click("#closeReport")
        with page.expect_response("**/run"):
            page.click("#go")
        page.locator("#go:enabled").wait_for()
        harmless(page, TITLE)
        open_step(page, "filtered", "main")
        page.locator("#ins table").wait_for()
        harmless(page, COLUMN, VALUE)
        page.click("#more")
        page.click("#logs")
        page.locator("#logbody button").first.click()
        page.locator("#logbody table").wait_for()
        harmless(page, TITLE)


@pytest.mark.usefixtures("local_tokenizer")
def test_parts_pieces_and_search(tmp_path, browser):  # noqa: F811
    """A heading of a document, a text of a piece and what a search answers."""
    (tmp_path / "docs").mkdir()
    name = "<img class=harm src=f>.docx"
    word(tmp_path / "docs" / name, para(escape(TITLE), "H1") + para(escape(VALUE)))
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  docs: docs/*\ntransform:\n  pieces: {from: docs, split: 500}\n"
        "  vectors: {from: pieces, embed: text}\n"
        "serve:\n  help.documents:\n    from: vectors\n    mode: upsert\n"
        "    key: [document_id, piece_id]\n    replace_by: document_id\n"
    )
    found = (
        "from icebrewer import retrieval\n"
        "retrieval.search=lambda *args: [{'distance': 0.1, "
        f"'path': {name!r}, 'piece_id': '1', 'text': {VALUE!r}, "
        f"'heading': {TITLE!r}}}]"
    )
    with editor(tmp_path, browser, "en", found) as page:
        open_step(page, "docs")
        page.locator(".ptRow").first.wait_for()
        harmless(page, name)
        page.get_by_role(
            "button", name=f"{i18n.strings('en')['ptChoose']} {name}"
        ).click()
        box = page.locator("#ptDialog")
        box.get_by_role("checkbox").first.check()
        box.locator("pre").wait_for()
        harmless(page, TITLE, VALUE)
        box.get_by_role(
            "button", name=i18n.strings("en")["ptUse"], exact=True
        ).click()
        open_step(page, "pieces", "main")
        page.locator("#cv .n").last.click()
        page.click('#ins [data-b="search"]')
        page.fill("#searchForm input", "src")
        page.click("#searchForm button")
        page.locator("#hits .hit").wait_for()
        harmless(page, TITLE, VALUE)
