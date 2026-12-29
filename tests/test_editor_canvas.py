"""The editor's canvas and right panel: large jobs, wide tables and first clicks."""

import pytest
from editor_core import (  # noqa: F401  (browser is a fixture)
    browser, editor, zoom,
)

from icebrewer import i18n


def chain(tmp_path, count):
    text = "collect:\n  orders: orders.csv\ntransform:\n"
    source = "orders"
    for i in range(1, count - 1):
        text += f"  step_{i}: {{from: {source}, filter: id > 0}}\n"
        source = f"step_{i}"
    text += f"serve:\n  qa.out: {{from: {source}, mode: overwrite}}\n"
    (tmp_path / "orders.yaml").write_text(text)
    (tmp_path / "orders.csv").write_text("id\n1\n")


def name_size(page):
    """The height on screen of the text in the first card's name."""
    size = page.locator(".n b").first.evaluate(
        "e => parseFloat(getComputedStyle(e).fontSize)"
    )
    return size * zoom(page)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("count", [30, 100])
def test_large_job_opens_as_named_cards(tmp_path, browser, lang, count):  # noqa: F811
    t = i18n.strings(lang)
    chain(tmp_path, count)
    with editor(tmp_path, browser, lang) as page:
        for width, height in ((1440, 900), (1280, 720)):
            page.set_viewport_size({"width": width, "height": height})
            page.locator("#cv.far").wait_for()
            assert not page.is_visible("#overview")
            assert page.inner_text("#switchView") == t["summaryView"]
            assert page.locator(".n").count() == count
            # A very large job scrolls instead of shrinking past reading.
            assert zoom(page) >= 0.55
            assert name_size(page) >= 11.99
            assert page.locator(".n b").first.inner_text() == "orders"
        page.click("#zo")
        page.click("#zo")
        assert zoom(page) < 0.55
        assert name_size(page) >= 11.99
        assert not page.is_visible(".n small >> nth=0")
        page.click("#zi")
        page.click("#switchView")
        assert page.is_visible("#overview")
        assert page.inner_text("#switchView") == t["graphView"]
        page.click("#switchView")
        assert page.is_visible("#vw")


def test_long_name_keeps_both_ends_when_zoomed_out(tmp_path, browser):  # noqa: F811
    chain(tmp_path, 30)
    path = tmp_path / "orders.yaml"
    name = "qa." + "long_table_name_" * 4
    path.write_text(path.read_text().replace("qa.out", name))
    with editor(tmp_path, browser, "en") as page:
        page.locator("#cv.far").wait_for()
        shown = page.locator(".n b").last.inner_text()
        # Trimmed to the card's width, not to two letters at each end.
        head, tail = shown.split("…")
        assert len(head) >= 5 and name.startswith(head) and name.endswith(tail)
        page.locator(".n").last.click()
        # The panel is drawn again when its data arrives. Ask the field which is there now.
        page.wait_for_function(
            "()=>{const e=document.querySelector('#nm');"
            "return e&&getComputedStyle(e).textOverflow==='ellipsis'}"
        )


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)])
def test_wide_table_says_it_scrolls(tmp_path, browser, lang, size):  # noqa: F811
    columns = [f"long_column_name_{i}" for i in range(8)]
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  orders: orders.csv\n  narrow: narrow.csv\n"
        "serve:\n  qa.wide: {from: orders, mode: overwrite}\n"
        "  qa.narrow: {from: narrow, mode: overwrite}\n"
    )
    (tmp_path / "orders.csv").write_text(
        ",".join(columns) + "\n" + ",".join("1" for _ in columns) + "\n"
    )
    (tmp_path / "narrow.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": size[0], "height": size[1]})
        with page.expect_response("**/run"):
            page.click("#go")
        page.wait_for_selector(".n.sv.ok >> nth=1")
        page.click(".n[data-k=orders]")
        box = page.locator("#ins .sc:has(>table)")
        hint = page.locator("#ins .moreHint")
        page.wait_for_selector("#ins .sc.more")
        assert hint.inner_text() == i18n.strings(lang)["moreColumns"] + " →"
        assert box.evaluate("e=>getComputedStyle(e).boxShadow") != "none"
        box.evaluate("e=>e.scrollLeft=e.scrollWidth")
        page.wait_for_selector("#ins .sc:not(.more)")
        assert not hint.is_visible()
        box.evaluate("e=>e.scrollLeft=0")
        page.wait_for_selector("#ins .sc.more")
        assert hint.is_visible()
        page.click(".n[data-k=narrow]")
        page.wait_for_selector("#ins .moreHint", state="attached")
        assert not hint.is_visible()
        assert page.locator("#ins .sc.more").count() == 0


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_click_shows_the_settings_and_the_result_at_once(tmp_path, browser, lang):  # noqa: F811
    chain(tmp_path, 3)
    with editor(tmp_path, browser, lang) as page:
        for ran in (False, True):
            if ran:
                with page.expect_response("**/run"):
                    page.click("#go")
                page.wait_for_selector(".n.sv.ok")
            for key in ("step_1", "publish"):
                page.click(f".n[data-k='{key}']")
                page.locator("#ins .setPane #stepInputs").wait_for()
                assert page.locator("#ins .setPane #nm").input_value()
                assert page.locator('#ins .resPane [data-b="main"]').is_visible()
                assert page.locator("#ins .resBody").is_visible() == ran
                assert not page.locator('#ins [data-b="cfg"]').count()
                # Only looked at: nothing to finish, and nothing changed.
                assert not page.locator("#stepBar").is_visible()
                assert page.locator("#save").is_disabled()
                assert not page.locator("#discardDraft").is_visible()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_scrolling_job_finds_a_step_on_its_cards(tmp_path, browser, lang):  # noqa: F811
    chain(tmp_path, 100)
    with editor(tmp_path, browser, lang) as page:
        field = page.locator("#findStep")
        in_view = """()=>{const a=document.querySelector('.n.s').getBoundingClientRect(),
          b=document.getElementById('vw').getBoundingClientRect();return a.top>=b.top&&a.bottom<=b.bottom}"""
        for width, height in ((1440, 900), (1280, 720)):
            page.set_viewport_size({"width": width, "height": height})
            field.wait_for()
            assert not page.is_visible("#overview")
            assert field.get_attribute("placeholder") == (
                i18n.strings(lang)["findStep"]
            )
        field.fill("step_7")
        assert page.locator("#found button").first.inner_text() == "step_7"
        page.click("#found button >> text=step_73")
        assert page.locator(".n.s").get_attribute("data-k") == "step_73"
        assert page.evaluate(in_view)
        assert not page.is_visible("#found")
        field.fill("step_42")
        field.press("Enter")
        assert page.locator(".n.s").get_attribute("data-k") == "step_42"
        assert page.evaluate(in_view)
        # Escape stays on the cards, since the search did not start in the icons.
        page.keyboard.press("Escape")
        assert not page.is_visible("#overview")
        page.click("#switchView")
        assert page.is_visible("#overview #findStep")
        assert not page.is_visible("#found")


def test_job_that_fits_has_no_search_on_its_cards(tmp_path, browser):  # noqa: F811
    chain(tmp_path, 3)
    with editor(tmp_path, browser, "en") as page:
        # The canvas always has its search; only the list of matches waits for words.
        assert page.is_visible("#findStep")
        assert not page.is_visible("#found")


# The cards which the line leaving one card for a table passes through.
CROSSED = """([from, filter]) => {
  const cards = [...document.querySelectorAll('#cv .n')];
  const box = k => cards.find(c => c.dataset.k === k).getBoundingClientRect();
  const along = line => [...Array(401).keys()].map(i => line
    .getPointAtLength(line.getTotalLength() * i / 400)
    .matrixTransform(line.getScreenCTM()));
  const source = box(from), z = source.width / 132;
  // The flow runs from left to right: the line leaves the right side of its
  // shape (132 wide, its middle 22 down) and does not end at the filter.
  const leaves = (p, b) => Math.abs(p.x - (b.x + b.width / 2 + 24 * z)) < 3
    && Math.abs(p.y - (b.y + 22 * z)) < 3;
  const comes = (p, b) => Math.abs(p.x - (b.x + b.width / 2 - 24 * z)) < 3
    && Math.abs(p.y - (b.y + 22 * z)) < 3;
  const [points] = [...document.querySelectorAll('#sv .eg .e')].map(along).filter(p =>
    leaves(p[0], source) && !comes(p[p.length - 1], box(filter)));
  const end = points[points.length - 1];
  return cards.filter(card => {
    const r = card.getBoundingClientRect(), k = card.dataset.k;
    const itsEnd = k === from || comes(end, r);
    // A step is its shape and its words, 60 wide around its middle.
    const mid = r.x + r.width / 2;
    return !itsEnd && points.some(
      p => p.x > mid - 30 * z && p.x < mid + 30 * z && p.y > r.top && p.y < r.bottom);
  }).map(card => card.dataset.k);
}"""


def test_line_on_a_wide_canvas_goes_around_cards(tmp_path, browser):  # noqa: F811
    # The cards of a row leave no lane between them, so the only one is past
    # the last card, which here is beyond the narrowest canvas.
    (tmp_path / "o.csv").write_text("order_id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n"
        + "".join(f"  s{i}: o.csv\n" for i in range(10))
        + "transform:\n"
        + "".join(f"  t{i}: {{from: s{i}, filter: order_id > 0}}\n" for i in range(10))
        + "serve:\n"
        + "".join(f"  qa.o{i}: {{from: t{i}, mode: overwrite}}\n" for i in range(9))
        + "  qa.direct: {from: s9, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        crossed = page.evaluate(CROSSED, ["s9", "t9"])
    assert crossed == []


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_source_added_after_discarding_a_step_is_placed_as_without_it(
    tmp_path, browser, lang  # noqa: F811
):
    def add_source(page):
        page.locator(".lb").nth(0).click()
        page.click('[role=menu] [data-t="file"]')

    def placed(folder, discard_first):
        folder.mkdir()
        (folder / "orders.csv").write_text("id\n1\n")
        (folder / "orders.yaml").write_text(
            "collect: {orders: orders.csv}\nserve:\n"
            + "".join(
                f"  qa.t{i}: {{from: orders, mode: overwrite}}\n" for i in range(3)
            )
        )
        with editor(folder, browser, lang) as page:
            page.locator(".lb").nth(2).click()  # An unfinished table widens the job.
            page.locator("#ins #nm").fill("named")  # It is asked about only once changed.
            wide = zoom(page)
            if discard_first:
                page.click("#cv .n[data-k=orders]")
                page.click('#stepLeave [data-choice="drop"]')
                add_source(page)
            else:
                add_source(page)
                page.click('#stepLeave [data-choice="drop"]')
            card = page.locator("#cv .n[data-k=file]")
            card.wait_for()
            # Discarding it fits the job anew. The new source takes the free
            # row, so the job may be as tall as before.
            assert page.locator("#cv .n.sv").count() == 3
            assert zoom(page) >= wide
            # Sources share a column: the free place of one is its row.
            return card.evaluate("n => parseFloat(n.style.top)")

    assert placed(tmp_path / "after", False) == pytest.approx(
        placed(tmp_path / "first", True), abs=1
    )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_step_added_after_discarding_a_setting_is_placed_in_the_fitted_view(
    tmp_path, browser, lang  # noqa: F811
):
    def placed(folder, scrolled):
        folder.mkdir()
        (folder / "orders.csv").write_text("id\n1\n")
        (folder / "orders.yaml").write_text(
            "collect: {orders: orders.csv}\nserve:\n"
            + "".join(
                f"  qa.t{i}: {{from: orders, mode: overwrite}}\n" for i in range(5)
            )
        )
        with editor(folder, browser, lang) as page:
            page.set_viewport_size({"width": 900, "height": 800})
            page.click("#cv .n[data-k=orders]")
            page.fill('#ins [data-c="0"]', "")
            if scrolled:
                was, now = page.locator("#vw").evaluate(
                    "v => { const was = v.scrollTop; v.scrollTop += 90;"
                    " return [was, v.scrollTop]; }"
                )
                assert now > was
            before = set(page.locator("#cv .n").evaluate_all("all => all.map(n => n.dataset.k)"))
            page.locator(".lb").nth(1).click()
            page.click('[role=menu] [data-t="agg"]')
            page.click('#stepLeave [data-choice="drop"]')
            page.wait_for_function("n => document.querySelectorAll('#cv .n').length > n", arg=len(before))
            return page.locator("#cv .n").evaluate_all(
                "(all, before) => parseFloat(all.find(n => !before.includes(n.dataset.k)).style.top)",
                list(before),
            )

    assert placed(tmp_path / "scrolled", True) == pytest.approx(
        placed(tmp_path / "still", False), abs=1
    )
