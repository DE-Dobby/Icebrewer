"""What the editor says after a failure or a refusal, and words which are not cut."""
# ruff: noqa: F811

import pytest

from icebrewer import i18n
from editor_core import (  # noqa: F401  (browser is a fixture)
    browser, editor, open_step, ran,
)

LANGS = ["en", "ko"]


def job(tmp_path, serve="qa.ids: {from: a, mode: append}", transform=""):
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        f"collect: {{a: a.csv}}\n{transform}serve:\n  {serve}\n"
    )


def run(page):
    with page.expect_response("**/run"):
        page.click("#go")
    ran(page)


@pytest.mark.parametrize("lang", LANGS)
def test_a_reload_still_names_the_new_column_and_says_once(tmp_path, browser, lang):
    t = i18n.strings(lang)
    job(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        run(page)
        (tmp_path / "a.csv").write_text("id,extra\n2,x\n")
        run(page)
        page.reload()
        note = page.locator("#cv .n.failed small").first
        note.wait_for()
        assert "extra" in note.inner_text()
        # The file changed after the run, which the line says once.
        (tmp_path / "a.csv").write_text("id,extra\n3,y\n")
        page.reload()
        page.locator("#resumeReason", has_text=t["resumeSource"]).wait_for()
        assert t["cannotResume"] not in page.inner_text("#resumeReason")


@pytest.mark.parametrize("lang", LANGS)
def test_a_refused_save_of_a_read_only_job_is_not_a_failed_run(tmp_path, browser, lang):
    t = i18n.strings(lang)
    job(tmp_path)
    file = tmp_path / "orders.yaml"
    before = file.read_text()
    file.chmod(0o444)
    try:
        with editor(tmp_path, browser, lang) as page:
            open_step(page, "a")
            page.fill("#nm", "renamed")
            page.keyboard.press("Tab")
            page.click("#save")
            said = t["fileReadOnly"].format(name="orders.yaml")
            page.locator("#alert", has_text=said).wait_for()
            assert t["failed"] not in page.inner_text("#st")
            assert file.read_text() == before
    finally:
        file.chmod(0o644)


@pytest.mark.parametrize("lang", LANGS)
def test_the_share_of_gone_rows_stays_on_one_line(tmp_path, browser, lang):
    job(tmp_path, "qa.ids: {from: a, mode: upsert, key: id, remove_missing: 20%}")
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "qa.ids" if page.locator('#cv [data-k="qa.ids"]').count() else "publish")
        share = page.locator("#tableStep .tsShare")
        share.wait_for()
        # A wider font moves the pair to the next line, and does not part it.
        page.add_style_tag(content="#tableStep .tsLimit{letter-spacing:1px}")
        box = page.locator("#tableStep [data-limit]").bounding_box()
        assert share.bounding_box()["height"] < box["height"] * 1.6


@pytest.mark.parametrize("lang", LANGS)
def test_the_operator_of_a_condition_is_not_cut(tmp_path, browser, lang):
    (tmp_path / "a.csv").write_text("amount\n1\n2\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: a.csv}\ntransform:\n  big: {from: a, filter: 'amount > 1'}\n"
        "serve:\n  qa.ids: {from: big, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        open_step(page, "big")
        operator = page.locator('#conditions select[data-f="0:op"]')
        operator.wait_for()
        operator.select_option("gt")
        short = operator.evaluate(
            """el => { const css = getComputedStyle(el), pen = document.createElement('canvas').getContext('2d');
            pen.font = css.fontWeight + ' ' + css.fontSize + ' ' + css.fontFamily;
            const around = ['paddingLeft', 'paddingRight', 'borderLeftWidth', 'borderRightWidth'];
            return pen.measureText(el.options[el.selectedIndex].text).width
              + around.reduce((sum, side) => sum + parseFloat(css[side]), 0) - el.offsetWidth; }"""
        )
        assert short <= 0
