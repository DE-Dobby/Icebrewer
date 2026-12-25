"""A fault while one part of a page draws leaves the rest of the page, the
edits and the draft. The fault is made on purpose: the page fills every sentence
with String.replace, which is told here to fail for one of them."""
# ruff: noqa: F811

import json

import pytest

from editor_core import (  # noqa: F401  (browser is a fixture)
    LANGS, browser, draft_state, drafts, editor, keys, kept, open_step, until,
)
from icebrewer import i18n

BREAK = """window.broken = new Set(%s);
const real = String.prototype.replace;
String.prototype.replace = function (...found) {
  if (window.broken.has(String(this))) throw new Error("broken on purpose");
  return real.apply(this, found);
};"""


def said(page, place, lang):
    text = i18n.strings(lang)["drawFailed"]
    page.locator(f"{place} .error", has_text=text).first.wait_for()


def draft_holds(page, root, words):
    """On the disk, since the top bar which says so may be the part which failed."""
    until(page, lambda: drafts(root) and words in json.dumps(draft_state(root), ensure_ascii=False))


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize(
    "part,sentence,place",
    [
        ("panel", "sqlStepRun", "#ins"),
        ("canvas", "fit", ".vb"),
        ("top", "saveJobTip", ".app"),
    ],
)
def test_one_part_fails(tmp_path, browser, lang, part, sentence, place):
    with editor(tmp_path, browser, lang) as page:
        pageerrors = []
        page.on("pageerror", lambda e: pageerrors.append(str(e)))
        open_step(page, "paid")
        page.fill("#nm", "First name")
        kept(page)
        page.evaluate(BREAK % "[]")
        words = i18n.strings(lang)[sentence]
        page.evaluate("s => window.broken.add(s)", words)
        if part == "panel":
            page.click('#ins [data-b="main"]')
            page.click('#ins [data-b="cfg"]')
        else:
            page.fill("#nm", "Second name")
        said(page, place, lang)
        # The rest stays usable, and what is typed now is kept too.
        page.fill("#nm", "Kept name")
        assert page.input_value("#nm") == "Kept name"
        draft_holds(page, tmp_path, "Kept name")
        if part != "canvas":
            assert len(keys(page)) == 4
        if part != "top":
            assert page.locator("#gear").is_visible()
        else:
            page.keyboard.press("ControlOrMeta+s")
        # The part comes back at the next change once the fault is gone.
        page.evaluate("window.broken.clear()")
        page.fill("#nm", "Kept name again")
        page.locator(f"{place} .error", has_text=i18n.strings(lang)["drawFailed"]).wait_for(state="detached")
        assert len(keys(page)) == 4 and page.locator("#save").is_visible()
        # And after a reload the draft is there.
        draft_holds(page, tmp_path, "Kept name again")
        page.reload()
        page.locator("#cv .n", has_text="Kept name again").wait_for()
        assert not [e for e in pageerrors if "broken on purpose" not in e]


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize(
    "path,sentence,place,rest",
    [
        ("jobs", "notRunYet", "#items", "#jobSearch"),
        ("connections", "connCurrent", "#locations", "#setMemory"),
    ],
)
def test_a_list_row_fails(tmp_path, browser, lang, path, sentence, place, rest):
    with editor(tmp_path, browser, lang) as page:
        page.add_init_script(BREAK % json.dumps([i18n.strings(lang)[sentence]]))
        page.goto(page.url.split("?")[0].rsplit("/", 1)[0] + "/" + path)
        said(page, place, lang)
        assert page.locator(rest).is_visible()


@pytest.mark.parametrize("lang", LANGS)
def test_a_dialog_fails(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        page.add_init_script(BREAK % json.dumps([i18n.strings(lang)["memoryDefault"]]))
        page.goto(page.url.split("?")[0].rsplit("/", 1)[0] + "/connections")
        page.click("#setMemory")
        said(page, "#memory", lang)
        page.locator("#memory button", has_text=i18n.strings(lang)["close"]).click()
        page.locator("#memory").wait_for(state="hidden")
        page.evaluate("window.broken.clear()")
        assert page.locator("#language").is_visible()
