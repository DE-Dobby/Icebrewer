"""One job stands once in the jobs list."""

from editor_core import browser, card, editor, kept  # noqa: F401


def test_a_draft_of_a_file_never_applied_is_on_the_files_row(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "en") as page:
        card(page, "paid").click()
        page.locator("#ins textarea").first.fill("SELECT * FROM orders WHERE amount > 5")
        page.keyboard.press("Tab")
        kept(page)
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        mark = page.locator(".draftMark")
        mark.wait_for()
        rows = page.locator("tr", has_text="Order import")
        assert rows.count() == 1
        assert rows.locator(".draftMark").count() == 1
        rows.locator("a.title[href*='draft=']").click()
        card(page, "paid").click()
        assert "> 5" in page.locator("#ins textarea").first.input_value()


def test_the_narrow_rail_of_the_editor_has_no_hole(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 900, "height": 720})
        page.wait_for_function("() => !document.querySelector('#rail .runs').offsetWidth")


def test_a_menu_item_without_help_shows_no_help_of_another(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "en") as page:
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.locator(".lb").nth(0).click()
        page.locator("[role=menu] [data-t=db]").hover()
        page.locator("#menuHint").wait_for()
        page.locator("[role=menu] [data-t=collect]").hover()
        page.locator("#menuHint").wait_for(state="hidden")
        assert not errors


def test_the_words_of_an_unused_step_stay_whole(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "ko") as page:
        rule = page.evaluate(
            """() => {const e = document.createElement("div"); e.id = "unused";
              document.body.append(e); return getComputedStyle(e).wordBreak}"""
        )
        assert rule == "keep-all"


def test_a_long_step_name_wraps_in_the_button_of_its_place(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "en") as page:
        rule = page.evaluate(
            """() => {const e = document.createElement("button");
              e.id = "applyInsertion"; e.className = "bt p";
              document.body.append(e); return getComputedStyle(e).whiteSpace}"""
        )
        assert rule == "normal"
