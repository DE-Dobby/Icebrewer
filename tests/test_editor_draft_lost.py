"""Lost answers of the draft do not pass for another tab."""
# ruff: noqa: F811

from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, editor, kept, until,
)
from icebrewer import i18n


def test_two_lost_answers_are_not_another_tab(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        lost = []

        def lose(sent):
            sent.fetch()  # The server does the work; only its answer goes.
            lost.append(sent.request.url)
            sent.abort()

        page.route("**/draft_put", lose, times=1)
        page.route("**/draft_get", lose, times=1)
        add_step(page, "load")
        page.wait_for_function("() => document.querySelector('#draftNotice')?.checkVisibility()")
        for _ in range(100):
            if len(lost) == 2:
                break
            page.wait_for_timeout(100)
        assert len(lost) == 2
        kept(page)
        assert i18n.strings("en")["draftChanged"] not in page.inner_text("body")


def test_a_lost_answer_of_save_is_not_another_tab(tmp_path, browser):
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n")
    with editor(tmp_path, browser, "en") as page:
        def lose(sent):
            sent.fetch()  # The job is written and its draft taken away.
            sent.abort()

        def rename(name):
            page.fill("#nm", name)
            page.keyboard.press("Tab")

        # A job opens with no step chosen.
        page.locator("#cv .n").first.click()
        rename("before")
        kept(page)
        page.route("**/save", lose, times=1)
        page.click("#save")
        until(page, lambda: "before" in (tmp_path / "orders.yaml").read_text())
        page.wait_for_load_state("networkidle")
        with page.expect_response("**/draft_get"):
            rename("after")
        kept(page)
        assert i18n.strings("en")["draftChanged"] not in page.inner_text("body")
