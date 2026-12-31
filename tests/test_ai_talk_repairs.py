"""The talk says what is so: what is applied, undone, kept, cleared and left to do."""

# ruff: noqa: F811


import pytest

pytest.importorskip("playwright")
from editor_core import browser, editor, steps  # noqa: E402,F401
from test_ai_job import SERVE, TRANSFORM, block  # noqa: E402
from test_ai_screens import CHANGE, ORDERS, fake, opened, project, ready, send, talk, until  # noqa: E402,F401

from icebrewer import ai_choices, ai_history  # noqa: E402

SECOND = block(TRANSFORM.replace("status = 'paid'", "status = 'paid' AND amount >= 200"), SERVE)


def two_drafts(page, fake):
    send(page, "Only 100 and over")
    ready(page)
    fake.say(SECOND)
    send(page, "Only 200 and over")
    page.locator("#aiDraft", has_text="Draft 2").wait_for()


def test_apply_is_of_the_draft_which_is_shown(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        two_drafts(page, fake)
        page.get_by_role("button", name="Show draft 1").click()
        page.locator("#aiDraft", has_text="Draft 1").wait_for()
        assert page.locator("#aiApply").count() == 1
        page.locator("#aiApply").click()
        page.locator("#aiDraft").wait_for(state="detached")
        applied = str(steps(page))
        assert "amount >= 100" in applied and "amount >= 200" not in applied


def test_an_answer_about_a_draft_says_so_and_offers_only_saved_tables(tmp_path, browser, fake):
    project(tmp_path)
    renamed = SERVE.replace("sales.daily", "sales.top")
    fake.say(block(TRANSFORM, renamed))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Save it as top")
        ready(page)
        fake.say("DELETE: sales.top")
        send(page, "Delete all of it")
        page.locator(".aiOfDraft", has_text="draft 1").wait_for()
        assert "sales.top" not in page.locator(".aiTurn").last.locator("a.bt").inner_text()


@pytest.mark.parametrize("reload", [True, False])
def test_two_applies_undone_are_both_said_to_be_undone(tmp_path, browser, fake, reload):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        for sentence, reply in (("one", CHANGE), ("two", SECOND)):
            fake.say(reply)
            send(page, sentence)
            ready(page)
            page.locator("#aiApply").click()
            page.locator("#aiDraft").wait_for(state="detached")
        if reload:
            page.wait_for_timeout(1500)
            page.reload()
            page.locator(".aiMe").first.wait_for()
        page.locator(".aiTop h2").click()
        for _ in range(2):
            page.keyboard.press("Control+z")
            page.wait_for_timeout(500)
        assert "amount >=" not in str(steps(page))
        assert page.locator(".aiCardTalk", has_text="Applied").count() == 0


def test_asking_again_after_a_refused_apply_sends_the_sentence(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(("wait", CHANGE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only 100 and over")
        until(lambda: fake.seen)
        page.locator('#cv .n[data-k="daily"]').click()
        page.get_by_text("Delete", exact=True).click()
        fake.say(CHANGE)
        fake.release.set()
        page.locator("#railAi").click()
        ready(page)
        page.locator("#aiApply").click()
        page.get_by_role("button", name="Ask again").click()
        page.wait_for_timeout(1000)
        assert page.locator(".aiMe").last.inner_text().endswith("Only 100 and over")


def test_a_kept_talk_with_no_model_says_what_to_do(tmp_path, browser, fake, monkeypatch):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only 100 and over")
        ready(page)
    monkeypatch.delenv("ICEBREWER_AI_URL")
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator(".aiMe").first.wait_for()
        page.locator("#aiTalk .aiSetUp").wait_for()


def test_a_cleared_talk_stays_cleared(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        two_drafts(page, fake)
        page.wait_for_timeout(1000)
        page.evaluate("sessionStorage.clear()")
        page.reload()
        talk(page)
        held = []
        page.route("**/ai_job_open", lambda r: held.append((r, r.fetch())))
        page.get_by_role("button", name="Go on from draft 1").click()
        until(lambda: page.wait_for_timeout(50) or held)
        page.get_by_role("button", name="New talk").click()
        page.locator(".aiClear button.p").click()
        held[0][0].fulfill(response=held[0][1])
        page.wait_for_timeout(2000)
        assert page.locator(".aiMark, .aiViewing, .aiMe").count() == 0


def test_every_row_of_an_answer_can_be_seen(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(
        "DATA\n```yaml\ntransform:\n  top: {from: paid, sql: 'SELECT order_id FROM paid'}\n"
        "serve:\n  answer.result: {from: top, mode: overwrite}\n```\n"
    )
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "List every paid order")
        page.locator(".aiTurn table").wait_for()
        assert page.locator(".aiTurn table tbody tr").count() == 18


def test_a_reload_while_waiting_gives_the_sentence_back(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(("wait", CHANGE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only 100 and over")
        until(lambda: fake.seen)
        page.reload()
        talk(page)
        page.locator(".aiTurn", has_text="reloaded before the answer came").wait_for()
        assert page.locator("#aiText").input_value() == "Only 100 and over"
        fake.release.set()


def test_the_question_of_a_first_creation_is_no_empty_bubble_after_a_reload(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(block("name: Sales by day\n", TRANSFORM, SERVE, about="Money each day"))
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        page.get_by_role("button", name="Suggest from 1 →").click()
        page.locator(".aiCard").get_by_role("button", name="Make this").click()
        ready(page)
        page.wait_for_timeout(1500)
        page.reload()
        talk(page)
        page.locator(".aiMe").first.wait_for()
        for text in page.locator(".aiMe").all_inner_texts():
            assert text.replace("You:", "").strip(), "a sentence with no words"


def test_an_earlier_sentence_does_not_write_over_what_is_typed(tmp_path, browser, fake):
    project(tmp_path)
    fake.say("SCHEDULE: daily 09:00")
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Every morning")
        page.locator(".aiTurn").last.wait_for()
        page.locator("#aiText").fill("not sent yet")
        page.locator(".aiMe").first.click()
        assert page.locator("#aiText").input_value() == "not sent yet"
        page.get_by_role("button", name="Replace what you typed").click()
        assert page.locator("#aiText").input_value() == "Every morning"


def test_a_refused_reply_says_each_thing_once(tmp_path, browser, fake):
    project(tmp_path)
    fake.say("I would rather not.")
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only 100 and over")
        page.locator(".aiEnded").wait_for()
        lines = [
            line.strip()
            for line in page.locator(".aiTurn").last.inner_text().splitlines()
            if len(line.strip()) > 30
        ]
        assert len(lines) == len(set(lines)), lines


def test_stop_leaves_the_keyboard_in_the_box(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(("wait", CHANGE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only 100 and over")
        until(lambda: fake.seen)
        page.locator("#aiTalk").get_by_role("button", name="Stop").click()
        page.locator(".aiEnded").wait_for()
        assert page.evaluate("document.activeElement.id") == "aiText"
        fake.release.set()


def test_a_long_talk_says_that_older_ones_are_gone(tmp_path, browser, fake):
    project(tmp_path)
    key = ai_choices.job_key(tmp_path, tmp_path / "daily.yaml")
    for i in range(31):
        ai_history.add(
            tmp_path, key, request=f"q{i}", mode="change_job", model="m",
            state="failed", reason=dict(en="no", ko="no"),
        )
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator(".aiTurns", has_text="Only the latest").wait_for()


def test_the_closed_button_says_that_a_request_runs_or_a_draft_waits(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(("wait", CHANGE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only 100 and over")
        until(lambda: fake.seen)
        page.locator('#cv .n[data-k="daily"]').click()
        page.locator("#aiTalk").wait_for(state="hidden")
        page.locator('#railAi[aria-label*="waiting for an answer"]').wait_for()
        fake.say(CHANGE)
        fake.release.set()
        page.locator('#railAi[aria-label*="a draft waits"]').wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("width", [1024, 1280])
def test_the_bar_is_one_row_and_the_empty_talk_fits(tmp_path, browser, fake, lang, width):
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        opened(page)
        page.set_viewport_size({"width": width, "height": 800})
        page.locator(".aiNot").wait_for()
        page.wait_for_timeout(800)
        assert page.locator(".top").bounding_box()["height"] < 70
        find = page.locator("#findStep").bounding_box()
        arrange = page.locator(".zm").bounding_box()
        assert find["x"] + find["width"] <= arrange["x"]
        if width == 1280:
            assert page.eval_on_selector(".aiScroll", "e => e.scrollHeight <= e.clientHeight")


@pytest.mark.parametrize("width", [1024, 1280])
def test_run_stays_on_the_screen_beside_resume_and_a_draft(tmp_path, browser, fake, width):
    project(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        opened(page)
        page.set_viewport_size({"width": width, "height": 800})
        send(page, "100원 이상만")
        ready(page)
        # As after a run which failed and can be resumed.
        page.evaluate("document.querySelector('#goResume').hidden = false")
        box = page.locator("#go").bounding_box()
        assert box["x"] + box["width"] <= width
        assert page.locator(".top").bounding_box()["height"] < 70


def test_a_load_which_adds_and_data_which_moved_are_said(tmp_path, browser, fake):
    project(tmp_path, "collect:\n  orders: orders.csv\n" + TRANSFORM + SERVE)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator("#go").click()
        until(lambda: page.locator("#st").inner_text() == "Succeeded", 60)
        (tmp_path / "orders.csv").write_text(ORDERS + "25,1,2026-03-04,paid,500\n")
        send(page, "Only 100 and over")
        ready(page)
        page.locator(".aiCardTalk", has_text="The data has changed since then too").wait_for()


def test_two_meanings_of_one_reply_are_two_buttons(tmp_path, browser, fake):
    project(tmp_path)
    fake.say("DELETE: sales.daily\n" + CHANGE)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "delete old rows")
        page.locator(".aiEnded").wait_for()
        buttons = page.locator(".aiTurn").last.locator(".aiDo button")
        assert buttons.count() == 2
        fake.say(CHANGE)
        buttons.first.click()
        ready(page)


BACK = block(TRANSFORM, SERVE)


def apply(page, fake, sentence, reply):
    """A sentence answered by `reply`, and its draft applied."""
    fake.say(reply)
    send(page, sentence)
    ready(page)
    # A draft which takes something away asks whether to.
    remove = page.get_by_role("button", name="Remove", exact=True)
    if remove.count():
        with page.expect_response("**/ai_job_choose"):
            remove.click()
        page.wait_for_timeout(500)
    page.locator("#aiApply").click()
    page.locator("#aiDraft").wait_for(state="detached")


def undo(page, redo=False):
    page.locator(".aiTop h2").click()
    page.keyboard.press("Control+Shift+z" if redo else "Control+z")
    page.wait_for_timeout(700)


def said_applied(page):
    """The numbers of the drafts whose line says that they are applied."""
    cards = page.locator(".aiCardTalk", has_text="Applied")
    return [text.split()[1] for text in cards.all_inner_texts()]


def test_a_draft_which_takes_the_first_back_is_undone_and_redone_in_order(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        apply(page, fake, "Only 100 and over", CHANGE)
        apply(page, fake, "Back to how it was", BACK)
        assert said_applied(page) == ["1", "2"]
        for redo, then in ((False, ["1"]), (False, []), (True, ["1"]), (True, ["1", "2"])):
            undo(page, redo)
            assert said_applied(page) == then, page.locator("#aiTalk").inner_text()


def test_an_edit_by_hand_between_does_not_bring_a_draft_back(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        apply(page, fake, "Only 100 and over", CHANGE)
        undo(page)
        page.locator('#cv .n[data-k="daily"]').click()
        page.get_by_text("Delete", exact=True).click()
        page.locator("#railAi").click()
        undo(page)
        assert said_applied(page) == []


def test_after_a_save_and_a_reload_one_undo_takes_back_what_was_not_saved(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        apply(page, fake, "Only 100 and over", CHANGE)
        page.locator("#save").click()
        until(lambda: "amount >= 100" in (tmp_path / "daily.yaml").read_text())
        page.wait_for_timeout(1000)
        apply(page, fake, "Back to how it was", BACK)
        page.wait_for_timeout(1500)
        page.reload()
        talk(page)
        page.locator(".aiMe").nth(1).wait_for()
        page.wait_for_timeout(1000)
        undo(page)
        assert said_applied(page) == ["1"], page.locator("#aiTalk").inner_text()


def test_an_applied_draft_which_is_shown_is_applied_everywhere(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        apply(page, fake, "Only 100 and over", CHANGE)
        page.get_by_role("button", name="Show draft 1").click()
        page.locator(".aiTag.draft", has_text="Draft 1 · applied").wait_for()
        assert page.locator("#aiDraft").count() == 1
        assert page.locator("#aiDiscard").count() == 0
        assert page.locator("#aiApply").is_disabled()


def test_a_sentence_stays_once_through_two_reloads_and_twice_if_sent_twice(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(("wait", CHANGE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        mine = page.locator(".aiMe", has_text="Only 100 and over")
        for times in (1, 2):
            send(page, "Only 100 and over")
            until(lambda: len(fake.seen) >= times)
            for _ in range(2):
                page.reload()
                talk(page)
                page.wait_for_timeout(1500)
                assert mine.count() == times, page.locator(".aiTurns").inner_text()
            fake.say(("wait", CHANGE))
        fake.release.set()


def test_the_line_of_the_cards_stays_above_the_draft_made_from_them(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(block("name: Sales by day\n", TRANSFORM, SERVE, about="Money each day"))
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        page.get_by_role("button", name="Suggest from 1 →").click()
        page.locator(".aiCard").get_by_role("button", name="Make this").click()
        ready(page)
        page.wait_for_timeout(1500)
        page.reload()
        talk(page)
        page.wait_for_timeout(2500)
        said = page.locator(".aiTurns").inner_text()
        assert said.index("on the canvas. Pick") < said.index("Draft 1"), said


def test_only_a_table_of_the_saved_file_is_offered(tmp_path, browser, fake):
    project(tmp_path)
    moved = block(TRANSFORM, SERVE.replace("sales.daily", "sales.daily_2"))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        apply(page, fake, "Write it elsewhere", moved)
        fake.say("DELETE: sales.daily_2")
        send(page, "Delete the rows")
        link = page.locator(".aiTurn a.bt").last
        link.wait_for()
        assert link.get_attribute("href") == "/care?table=sales.daily"


def test_a_job_which_is_not_saved_has_no_table_to_open(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(block("name: Sales by day\n", TRANSFORM, SERVE))
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        send(page, "Sales by day")
        ready(page)
        page.locator("#aiApply").click()
        page.locator("#aiDraft").wait_for(state="detached")
        fake.say("DELETE: sales.daily")
        send(page, "Delete the rows")
        page.locator(".aiTurn", has_text="after the job is saved and run").wait_for()
        assert page.locator(".aiTurn a.bt").count() == 0


def test_a_sentence_asked_again_and_answered_leaves_the_box(tmp_path, browser, fake):
    project(tmp_path)
    fake.say("I cannot help.", "I cannot help.")
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only 100 and over")
        page.locator(".aiEnded").wait_for()
        assert page.locator("#aiText").input_value() == "Only 100 and over"
        fake.say(CHANGE)
        page.get_by_role("button", name="Ask again").click()
        ready(page)
        assert page.locator("#aiText").input_value() == ""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_no_button_is_cut_at_1024_after_a_failed_run_with_a_long_name(tmp_path, browser, fake, lang):
    name = "daily_sales_of_every_shop_and_every_product_by_region.yaml"
    project(tmp_path)
    broken = TRANSFORM.replace("status = 'paid'", "state = 'paid'")
    (tmp_path / name).write_text("collect:\n  orders: orders.csv\n" + broken + SERVE)
    with editor(tmp_path, browser, lang) as page:
        opened(page, name)
        page.locator("#go").click()
        # One Resume: in the bar of the result, so the top bar holds no second one.
        page.locator("#resumeRun").wait_for()
        if not page.locator("#aiText").is_visible():
            page.locator("#railAi").click()
        fake.say(CHANGE)
        send(page, "Only 100 and over")
        ready(page)
        page.set_viewport_size({"width": 1024, "height": 800})
        page.wait_for_timeout(800)
        for button in page.locator(".top button:visible").all():
            box = button.bounding_box()
            assert box["x"] + box["width"] <= 1024, (button.get_attribute("id"), box)
            assert button.evaluate("b => b.scrollWidth <= b.clientWidth + 2")
        assert page.locator(".top").bounding_box()["height"] < 70
        assert page.locator(".top .wf").get_attribute("title")


@pytest.mark.parametrize("lang, reason, key", [("en", "Choose first", "Enter"), ("ko", "먼저 골라 주세요", None)])
def test_apply_waits_until_a_changed_filter_is_chosen(tmp_path, browser, fake, lang, reason, key):
    project(tmp_path)
    fake.say(block('transform:\n  paid: {from: orders, filter: "status <> \'x\'"}\n'))
    with editor(tmp_path, browser, lang) as page:
        opened(page)
        page.locator('#cv .n[data-k="paid"]').click()
        page.locator("#railAi").click()
        send(page, "Tidy it up")
        ready(page)
        for reload in (False, True):
            if reload:
                page.wait_for_timeout(1500)
                page.reload()
                talk(page)
                ready(page)
            apply = page.locator("#aiApply")
            assert apply.is_disabled()
            assert page.locator("#aiFirst").inner_text() == reason
            assert page.locator(".aiQ.open [aria-pressed=false]").count() == 2
            assert page.locator(".aiQ.open [aria-pressed=true]").count() == 0
        option = page.locator(".aiQ.open button").first
        if key:
            option.focus()
            page.keyboard.press(key)
        else:
            option.click()
        until(lambda: apply.is_enabled())
        assert page.locator("#aiFirst").count() == 0
        apply.focus()
        page.keyboard.press("Enter")
        page.locator("#aiDraft").wait_for(state="detached")
        assert page.locator(".aiEnded").count() == 0
