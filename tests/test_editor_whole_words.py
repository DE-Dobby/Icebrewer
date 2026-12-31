"""Names which are cut short can be read, and Korean words stay whole."""

from editor_core import browser, card, editor  # noqa: F401

# Whether a word of the element is drawn over more than one line.
SPLIT = """e => [...e.textContent.matchAll(/[가-힣]+/g)].some(m => {
  const range = document.createRange();
  range.setStart(e.firstChild, m.index);
  range.setEnd(e.firstChild, m.index + m[0].length);
  return range.getClientRects().length > 1;
})"""


def test_a_cut_name_of_a_step_or_file_can_be_read(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "en") as page:
        card(page, "paid").click()
        name = page.locator(".resName")
        assert name.get_attribute("title") == name.inner_text()
        page.locator("#flowView button").nth(1).click()
        name = page.locator("#yaml header b")
        assert name.get_attribute("title") == name.inner_text()


def test_korean_words_stay_whole_beside_the_flow(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "ko") as page:
        card(page, "paid").click()
        said = page.locator("#ins p.sqlSummary")
        said.wait_for()
        for width in range(240, 341, 10):
            said.evaluate("(e, w) => e.style.width = w + 'px'", width)
            assert not said.evaluate(SPLIT), width
        page.locator("#flowView button").nth(1).click()
        only = page.locator("#yaml header .mu")
        assert only.evaluate("e => e.getClientRects()[0].height < 30")
