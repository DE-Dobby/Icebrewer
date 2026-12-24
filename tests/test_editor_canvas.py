"""The editor's canvas and right panel: large jobs, wide tables and first clicks."""

import pytest
from test_editor_menus import browser, editor  # noqa: F401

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


# The height on screen of the text in the first card's name.
NAME_SIZE = "parseFloat(getComputedStyle(document.querySelector('.n b')).fontSize)*z"


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("count", [30, 100])
def test_large_job_opens_as_named_cards(tmp_path, browser, lang, count):  # noqa: F811
    t = i18n.strings(lang)
    chain(tmp_path, count)
    with editor(tmp_path, browser, lang) as page:
        for width, height in ((1440, 900), (1280, 720)):
            page.set_viewport_size({"width": width, "height": height})
            page.wait_for_function("()=>cv.classList.contains('far')")
            assert not page.is_visible("#overview")
            assert page.inner_text("#switchView") == t["summaryView"]
            assert page.locator(".n").count() == count
            # A very large job scrolls instead of shrinking past reading.
            assert page.evaluate("z") >= 0.55
            assert page.evaluate(NAME_SIZE) >= 12
            assert page.locator(".n b").first.inner_text() == "orders"
        page.click("#zo")
        page.click("#zo")
        assert page.evaluate("z") < 0.55
        assert page.evaluate(NAME_SIZE) >= 12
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
        page.wait_for_function("()=>cv.classList.contains('far')")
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
def test_step_opens_settings_until_it_has_a_result(tmp_path, browser, lang):  # noqa: F811
    chain(tmp_path, 3)
    with editor(tmp_path, browser, lang) as page:
        current = page.locator("#ins .tabs [aria-selected=true]")
        for key in ("step_1", "orders", "publish"):
            page.click(f".n[data-k='{key}']")
            assert current.get_attribute("data-b") == "cfg"
        with page.expect_response("**/run"):
            page.click("#go")
        page.wait_for_selector(".n.sv.ok")
        for key in ("step_1", "orders", "publish"):
            page.click(f".n[data-k='{key}']")
            assert current.get_attribute("data-b") == "main"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_scrolling_job_finds_a_step_on_its_cards(tmp_path, browser, lang):  # noqa: F811
    chain(tmp_path, 100)
    with editor(tmp_path, browser, lang) as page:
        field = page.locator("#findStep")
        in_view = """()=>{const a=document.querySelector('.n.s').getBoundingClientRect(),
          b=vw.getBoundingClientRect();return a.top>=b.top&&a.bottom<=b.bottom}"""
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
        assert not page.is_visible("#findStep")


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
        crossed = page.evaluate(
            """() => {
              const i = E.findIndex(([a, b]) => a === "s9" && N[b].t === "load");
              const line = document.querySelectorAll("#sv .eg .e")[i];
              const points = [...Array(401).keys()].map(
                k => line.getPointAtLength(line.getTotalLength() * k / 400));
              return Object.keys(N).filter(k => !E[i].includes(k) && points.some(
                p => p.x > N[k].x && p.x < N[k].x + W
                  && p.y > viewY(N[k].y) && p.y < viewY(N[k].y) + H));
            }"""
        )
    assert crossed == []
