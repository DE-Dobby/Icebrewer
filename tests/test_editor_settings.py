"""Step and table settings: what a failed read, the inputs line and the boxes say."""

import pytest

from test_editor_combine import join_project, said, settings, union_project
from editor_core import keys, open_step
from editor_panels import Drafts
from icebrewer import drafts as disk
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

SIZES = [(1440, 900), (1280, 720)]

# True when a box sits on top of a visible control above it in the settings.
COVERS = """() => {
  const box = document.querySelector('#combineEffect').getBoundingClientRect();
  return [...document.querySelectorAll('#combine > :not(#combineEffect)')].some(e => {
    const r = e.getBoundingClientRect();
    return r.height && r.top < box.bottom - 1 && r.bottom > box.top + 1;
  });
}"""


@pytest.mark.parametrize("lang,title", [("ko", "짝이 맞는 행이 하나도 없어요"), ("en", "No rows match at all")])
def test_join_says_at_the_top_when_no_row_matches(tmp_path, browser, lang, title):  # noqa: F811
    join_project(tmp_path)
    (tmp_path / "customers.csv").write_text("customer_id,grade,region\n9,A,KR\n")
    with editor(tmp_path, browser, lang) as page:
        for width, height in SIZES:
            page.set_viewport_size({"width": width, "height": height})
            settings(page, "joined")
            said(page, title)
            assert page.locator("#combine > :first-child").get_attribute("id") == "combineEffect"
            assert "1,500" in page.locator("#combineEffect").inner_text()
            assert not page.evaluate(COVERS)


@pytest.mark.parametrize("project,key", [(join_project, "joined"), (union_project, "combined")])
def test_green_box_stays_below_the_settings(tmp_path, browser, project, key):  # noqa: F811
    project(tmp_path)
    if key == "joined":
        (tmp_path / "customers.csv").write_text("customer_id,grade,region\n0,A,KR\n1,B,KR\n")
    else:
        for name in ("online", "store"):
            (tmp_path / f"{name}.csv").write_text("order_id,amount\n1,10\n")
    with editor(tmp_path, browser, "ko") as page:
        for width, height in SIZES:
            page.set_viewport_size({"width": width, "height": height})
            settings(page, key)
            page.locator("#combineEffect.done").wait_for()
            assert page.locator("#combine > :last-child").get_attribute("id") == "combineEffect"
            assert not page.evaluate(COVERS)


@pytest.mark.parametrize(
    "lang,head,finish",
    [("ko", "입력: Tidy it", "'Tidy it' 단계를 먼저 끝내 주세요"), ("en", "Inputs: Tidy it", "Finish the 'Tidy it' step first")],
)
@pytest.mark.parametrize("step", ["cols", "filt", "dd", "agg"])
def test_unfinished_step_is_named_and_opened(tmp_path, browser, lang, head, finish, step):  # noqa: F811
    (tmp_path / "in.csv").write_text("a,b\n1,2\n")
    body = {
        "cols": "columns: {a: {from: a, type: string}}",
        "filt": "filter: a > 0",
        "dd": "dedupe: a, keep: {latest: b}",
        "agg": "group_by: a, metrics: {n: count(*)}",
    }[step]
    (tmp_path / "orders.yaml").write_text(
        f"collect: {{src: in.csv}}\ntransform:\n  mid: {{title: Tidy it, from: src, {body}}}\n"
        "serve:\n  qa.out: {from: mid, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=mid]").wait_for()
        # An unfinished step cannot be saved, so it is emptied in the draft on
        # disk: a new name for the load step makes the page keep one.
        drafts = Drafts(page)
        (load,) = set(keys(page)) - {"src", "mid"}
        open_step(page, load)
        with page.expect_response("**/draft_put") as answered:
            page.fill("#nm", "Out")
        sent = answered.value.request.post_data_json
        state = drafts.state()
        for field in ("condition", "columns", "skip", "key", "keep", "metrics", "build"):
            state["steps"]["mid"].pop(field, None)
        if step == "agg":
            state["steps"]["mid"]["group_by"] = ""
        record = answered.value.json()
        written = disk.put(
            tmp_path,
            {**sent, "id": record["id"], "token": record["token"], "state": state},
        )
        assert written["token"], written
        page.reload()
        open_step(page, load)
        page.locator("#stepInputs").filter(has_text=head).wait_for()
        box = page.locator("#tsStatus .sfWait")
        box.filter(has_text=finish).wait_for()
        assert not page.locator('#tsStatus [data-retry="incoming"]').count()
        box.locator("button").click()
        page.locator(".n.s[data-k=mid]").wait_for()


def test_a_real_read_error_keeps_its_message_and_retry(tmp_path, browser):  # noqa: F811
    (tmp_path / "in.csv").write_text("a\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {src: in.csv}\nserve:\n  qa.out: {from: src, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "ko") as page:
        (tmp_path / "in.csv").unlink()
        page.locator(".n[data-k=qa_out], .n[data-k='qa.out'], .n.sv, .n").last.click()
        page.click('[data-b="cfg"]')
        page.locator('#tsStatus [data-retry="incoming"]').wait_for()
        assert not page.locator(".sfWait").count()


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_column_type_names_can_be_read(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "in.csv").write_text("sales_total\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {src: in.csv}\ntransform:\n"
        '  tidy: {from: src, columns: {sales_total: {from: sales_total, type: "decimal(18,2)"}}}\n'
        "serve:\n  qa.out: {from: tidy, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        for width, height in SIZES:
            page.set_viewport_size({"width": width, "height": height})
            page.locator(".n[data-k=tidy]").click()
            page.click('[data-b="cfg"]')
            page.locator("#tidy select.tidyType").wait_for()
            text, room, name = page.evaluate(
                """() => {
                  const s = document.querySelector('#tidy select.tidyType'), n = document.querySelector('#tidy input.tidyName');
                  const c = document.createElement('canvas').getContext('2d');
                  c.font = getComputedStyle(s).font;
                  const longest = Math.max(...[...s.options].map(o => c.measureText(o.text).width));
                  return [longest, s.clientWidth - 24, n.scrollWidth - n.clientWidth];
                }"""
            )
            assert text <= room and name <= 0
            assert "(" not in page.locator("#tidy select.tidyType option:checked").inner_text()


def test_a_saved_split_step_shows_that_it_keeps_the_source(tmp_path, browser):  # noqa: F811
    (tmp_path / "rules.md").write_text("# Refunds\n\nWithin seven days.\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {docs: rules.md}\n"
        "transform:\n  pieces: {from: docs, split: 500, cite: true}\n"
        "serve:\n  kb.pieces: {from: pieces, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "pieces")
        assert page.is_checked("#ins [data-c='2']")
