"""A zoomed canvas is fitted again when the file is read anew, and when the
steps which the server answers with have to be laid out again."""
# ruff: noqa: F811

import pytest

from icebrewer import i18n
from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, calculated, editor, open_step, preview, refocus, reply, saved, undo, until, zoom,
)


def fitted_again(page, out):
    until(page, lambda: zoom(page) > out + 0.01)


def zoomed_out(page):
    fitted = zoom(page)
    page.click("#zo")
    page.click("#zo")
    out = zoom(page)
    assert out < fitted - 0.05
    return out


def test_fit_after_the_file_changed(tmp_path, browser):
    with editor(tmp_path, browser, "en", press=True) as page:
        out = zoomed_out(page)
        path = tmp_path / "orders.yaml"
        path.write_text(path.read_text().replace("amount > 0", "amount > 1"))
        refocus(page)
        fitted_again(page, out)


@pytest.mark.parametrize("answer", ["run"])
def test_fit_after_steps_laid_out_again(tmp_path, browser, answer):
    def crowd(body):
        for step in body.get("steps", {}).values():
            step["x"], step["y"] = 300, 100

    with editor(tmp_path, browser, "en") as page:
        open_step(page, "paid")
        page.fill("#nm", "Renamed")
        out = zoomed_out(page)
        reply(page, f"**/{answer}", crowd)
        page.click("#go")
        saved(page)
        fitted_again(page, out)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_fit_after_another_tab_saves(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang, press=True) as page:
        out = zoomed_out(page)
        # Saving asks that the files are there.
        (tmp_path / "orders.csv").write_text("id,amount\n1,10\n2,20\n")
        other = page.context.new_page()
        other.goto(page.url)
        open_step(other, "paid")
        other.fill("#nm", "Renamed")
        with other.expect_response("**/save"):
            other.click("#save")
        other.close()
        page.bring_to_front()
        refocus(page)
        page.locator("#cv .n").filter(has_text="Renamed").wait_for()
        fitted_again(page, out)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_review_names_no_table_which_is_not_chosen(tmp_path, browser, lang):
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        path = tmp_path / "orders.yaml"
        path.write_text(path.read_text().replace("amount > 0", "amount > 1"))
        refocus(page)
        page.locator("#reviewed").wait_for()
        before = page.inner_text("#destinations")
        add_step(page, "load")
        until(page, lambda: words["chooseTable"] in page.inner_text("#destinations"))
        assert "undefined" not in page.inner_text("#destinations")
        undo(page)
        until(page, lambda: page.inner_text("#destinations") == before)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_new_preview_starts_without_the_key_of_the_last(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        (tmp_path / "orders.csv").write_text("id,amount\n1,10\n2,20\n")
        preview(page)
        page.click("#report [data-view=about]")
        page.fill("#diffKey", "id")
        with page.expect_request("**/flow") as sent:
            page.click("#diffAgain")
        assert sent.value.post_data_json["key"] == "id"
        calculated(page)
        # The answer comes to the same view, and the key is there to be changed.
        assert page.input_value("#diffKey") == "id"
        page.click("#closeReport")
        with page.expect_request("**/flow") as sent:
            preview(page)
        assert sent.value.post_data_json["key"] == ""
        assert not page.locator("#diffKey").count()
        page.click("#report [data-view=about]")
        assert page.input_value("#diffKey") == ""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_header_still_says_a_run_is_over_after_another_action(tmp_path, browser, lang):
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\nserve:\n  qa.out: {from: orders, mode: overwrite}\n"
    )
    done = i18n.strings(lang)["success"]
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        expect(page.locator("#st")).to_have_text(done, timeout=60_000)
        # The server answers that the file is not what this tab holds.
        page.route("**/flow", lambda route: route.fulfill(
            status=409, json={"conflict": True, "error": "changed"}
        ))
        page.click("#verify")
        page.locator("#report .error", has_text=i18n.strings(lang)["fileChanged"]).wait_for()
        expect(page.locator("#st")).to_have_text(done, timeout=1000)
