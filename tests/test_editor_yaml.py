"""The YAML beside the flow in a real browser."""

import pytest

from editor_core import browser, editor, open_step, until  # noqa: F401
from icebrewer import i18n

LANGS = pytest.mark.parametrize("lang", ["en", "ko"])

JOB = """collect: {orders: orders.csv}
# token: hunter2pass
transform:
  sums:
    from: orders
    group_by: region
    metrics:
      password: sum(amount)
serve:
  qa.out: {from: sums, mode: overwrite}
"""


def project(tmp_path):
    (tmp_path / "orders.csv").write_text("region,amount\nSeoul,1\n")
    (tmp_path / "orders.yaml").write_text(JOB)


def open_yaml(page, t):
    page.get_by_role("button", name=t["yamlBoth"]).click()
    page.locator(".yamlText>div").first.wait_for()


@LANGS
def test_a_hidden_value_is_said_and_the_rest_is_copied(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        page.evaluate("navigator.clipboard.writeText = x => (window.copied = x, Promise.resolve())")
        open_yaml(page, t)
        assert page.inner_text("#yaml .yamlNote") == t["yamlHiddenOne"]
        page.click("#yamlCopy")
        until(page, lambda: page.inner_text("#yamlCopy") == t["yamlCopiedOne"])
        copied = page.evaluate("window.copied")
        assert "hunter2pass" not in copied and "password: sum(amount)" in copied


@LANGS
def test_a_lost_read_is_asked_again_and_nothing_old_is_copied(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        open_yaml(page, t)
        copy = page.locator("#yamlCopy")
        held = []
        page.route("**/yaml", held.append)
        open_step(page, "sums")
        page.fill("#nm", "other")
        until(page, lambda: held)
        # The text on the screen is from before the edit.
        assert copy.is_disabled()
        held[0].abort()
        page.locator("#yamlAgain").wait_for()
        assert copy.is_disabled()
        page.unroute("**/yaml")
        # Nothing more is done by the person.
        page.locator("#yamlAgain").wait_for(state="hidden")
        until(page, lambda: copy.is_enabled())


def test_a_press_on_a_line_chooses_its_step(tmp_path, browser):  # noqa: F811
    project(tmp_path)
    t = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        open_yaml(page, t)
        chosen = page.locator(".n.s")
        page.locator(".yamlText>div", has_text="group_by").click()
        until(page, lambda: chosen.count() and chosen.get_attribute("data-k") == "sums")
        page.locator('.yamlText>[role=button]', has_text="qa.out").focus()
        page.keyboard.press("Enter")
        until(page, lambda: chosen.get_attribute("data-k") == "publish")


@LANGS
def test_in_a_narrow_window_the_yaml_is_brought_into_sight(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size(dict(width=900, height=700))
        open_yaml(page, t)
        until(page, lambda: page.evaluate("document.querySelector('#yaml header').getBoundingClientRect().bottom <= innerHeight"))


@LANGS
def test_the_question_about_two_versions_comes_without_an_error(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "sums")
        page.fill("#nm", "other")
        (tmp_path / "orders.yaml").write_text(JOB.replace("overwrite", "append"))
        page.click("#save")
        page.locator("#conflict[open]").wait_for()
        page.wait_for_timeout(500)
        assert t["actionError"] not in page.inner_text("body")
