"""Every step panel in a window 900 pixels wide."""

import pytest

from editor_core import open_step
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

LONG = "아주 긴 이름을 가진 매출 지역 구분 열 " * 3

# What sticks out of the window or the panel. A box which scrolls sideways by
# itself may hold wider things than it shows.
OUTSIDE = """() => {
  const panel = document.querySelector('#ins'), out = [];
  if (document.scrollingElement.scrollWidth > innerWidth) out.push('page');
  if (panel.scrollWidth > panel.clientWidth + 1) out.push('panel');
  const frame = panel.getBoundingClientRect();
  if (frame.left < -1 || frame.right > innerWidth + 1) out.push('panel box');
  for (const e of panel.querySelectorAll('button,input,select,textarea')) {
    if (!e.checkVisibility({visibilityProperty: true})) continue;
    let scrolls = false;
    for (let up = e.parentElement; up && up !== panel; up = up.parentElement)
      if (['auto', 'scroll', 'hidden'].includes(getComputedStyle(up).overflowX)
          && up.scrollWidth > up.clientWidth + 1) scrolls = true;
    const box = e.getBoundingClientRect();
    if (!scrolls && box.width && (box.left < frame.left - 1 || box.right > frame.right + 1))
      out.push(e.outerHTML.slice(0, 80));
  }
  return out;
}"""

STEPS = {
    "filtered": "{from: orders, filter: amount > 1}",
    "joined": "{join: [orders, names], by: region, how: left}",
    "combined": "{union: [orders, names], missing: null}",
    "summed": "{from: orders, group_by: region, metrics: {total: sum(amount)}}",
    "unique_rows": "{from: orders, dedupe: order_id, keep: {latest: amount}}",
    "tidied": "{from: orders, columns: {amount: {from: amount, type: long}}}",
    "query": "{from: orders, sql: SELECT * FROM orders}",
}
# Something of each panel which shows once it has read what it needs.
SHOWN = {
    "filtered": '#conditions [data-f="0:a"]',
    "joined": "#combine .combinePair",
    "combined": "#combine table",
    "summed": '#summaryStep [data-f="c0:fn"]',
    "unique_rows": '#summaryStep [data-f="k0"]',
    "tidied": "#tidy .tidyRow",
    "query": ".sqlStep textarea",
}


def project(tmp_path):
    (tmp_path / "orders.csv").write_text(
        f'order_id,amount,region,"{LONG}"\n1,10,a,x\n2,20,b,y\n'
    )
    (tmp_path / "names.csv").write_text("region,name\na,x\n")
    steps = "".join(f"  {name}: {body}\n" for name, body in STEPS.items())
    served = "".join(f"  qa.{name}: {{from: {name}, mode: overwrite}}\n" for name in STEPS)
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv, names: names.csv}\n"
        f"transform:\n{steps}serve:\n{served}"
        "  qa.checked:\n    from: orders\n    mode: overwrite\n"
        "    check: {unique: order_id, range: {amount: [0, 100]}, min_rows: 1}\n"
    )


def narrow(page):
    page.set_viewport_size({"width": 900, "height": 720})


def fits(page):
    assert page.evaluate(OUTSIDE) == []


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("step", list(STEPS))
def test_transform_panel(tmp_path, browser, lang, step):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        narrow(page)
        open_step(page, step)
        page.locator(SHOWN[step]).first.wait_for()
        fits(page)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_table_and_check_panels(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        narrow(page)
        page.locator("#cv .n[data-k^=verify]").click()
        page.click('#ins [data-b="cfg"]')
        page.locator(".checksRule").nth(2).wait_for()
        fits(page)
        for head in range(3):
            page.locator(".checksRule .checksHead button").nth(head).click()
            fits(page)
        open_step(page, "publish")
        page.locator("#tsLoad").wait_for()
        fits(page)
        page.click('#ins [data-load="incremental"]')
        fits(page)
        page.click("#openColumns")
        page.locator("#columnsDlg[open] tr[data-row]").first.wait_for()
        box = page.locator("#cdOk").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 900


@pytest.mark.usefixtures("local_tokenizer")
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_document_panels(tmp_path, browser, lang):  # noqa: F811
    """The parts of a document, the pieces and the search with its kept answers."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text(f"# {LONG}\n\n" + "words " * 300)
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  docs: docs/*\ntransform:\n  pieces: {from: docs, split: 500}\n"
        "  vectors: {from: pieces, embed: text}\n"
        "serve:\n  help.documents:\n    from: vectors\n    mode: upsert\n"
        "    key: [document_id, piece_id]\n    replace_by: document_id\n"
    )
    found = (
        "from icebrewer import retrieval\n"
        "retrieval.search=lambda *args: [{'distance': 0.1, 'path': 'a.md',"
        f" 'piece_id': '1', 'text': {LONG * 4!r}}}]"
    )
    with editor(tmp_path, browser, lang, found) as page:
        narrow(page)
        open_step(page, "docs")
        page.locator(".ptRow").first.wait_for()
        fits(page)
        open_step(page, "pieces")
        fits(page)
        page.locator("#cv .n").last.click()
        page.click('#ins [data-b="search"]')
        page.fill("#searchForm input", LONG)
        page.click("#searchForm button")
        page.locator("#hits .hit").wait_for()
        fits(page)
