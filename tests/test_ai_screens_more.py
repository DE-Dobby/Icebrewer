"""What a tester found in the AI screens of the editor."""

# ruff: noqa: F811

import pytest
from editor_core import browser, editor  # noqa: F401
from test_ai_job import SERVE, TRANSFORM, block
from test_ai_screens import CHANGE, ORDERS, fake, opened, project, ready, send, talk, until  # noqa: F401


def focused(page):
    return page.evaluate(
        "() => [document.activeElement.tagName, document.activeElement.id, "
        "document.activeElement.className, document.activeElement.innerText || '']"
    )


def test_after_a_choice_enter_does_not_apply(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only the big ones")
        ready(page)
        page.locator(".aiQ .aiOption", has_text="All rows").click()
        until(lambda: page.locator(".aiQ .aiOption[aria-pressed=true]", has_text="All rows").count())
        page.wait_for_function("() => !document.querySelector('#aiApply').disabled")
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        assert page.locator("#aiDraft").count() == 1
        page.locator("#aiApply").click()
        page.locator("#aiDraft").wait_for(state="detached")


def test_enter_on_another_choice_and_space_press_it(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only the big ones")
        ready(page)
        other = page.locator(".aiQ .aiOption", has_text="All rows")
        other.focus()
        page.keyboard.press("Enter")
        until(lambda: other.get_attribute("aria-pressed") == "true")
        assert page.locator("#aiTalk").count()


def test_the_job_name_stays_whole_beside_a_draft(tmp_path, browser, fake):
    project(tmp_path, "name: Sales of every day\n" + "collect:\n  orders: orders.csv\n" + TRANSFORM + SERVE)
    for lang in ("en", "ko"):
        with editor(tmp_path, browser, lang) as page:
            opened(page)
            send(page, "Only the big ones")
            ready(page)
            cut = "e => e.scrollWidth > e.clientWidth || e.clientWidth < 40"
            assert not page.locator(".top .wf").evaluate(cut), lang
            assert not page.locator(".aiTag.draft").evaluate(cut), lang


def test_more_sources_than_one_request_takes_are_said_before_the_click(tmp_path, browser, fake):
    for i in range(9):
        (tmp_path / f"part{i}.csv").write_text(ORDERS)
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        for i in range(9):
            page.locator(".aiSource", has_text=f"part{i}.csv").click()
        assert page.locator(".aiGo .bt.p").is_disabled()
        assert "at most 8" in page.locator(".aiGo [role=alert]").inner_text()
        page.locator(".aiSource", has_text="part8.csv").click()
        assert page.locator(".aiGo .bt.p").is_enabled()
        assert not fake.seen


def test_the_keyboard_stays_after_the_dialog_the_table_name_and_the_cards(tmp_path, browser, fake):
    (tmp_path / "orders.csv").write_text(ORDERS)
    one = lambda name: block(
        f"name: {name}\n", TRANSFORM, SERVE.replace("sales.daily", f"sales.{name}"), about=name
    )
    other = one("b").replace("SUM(amount)", "MAX(amount)")
    fake.say(one("a") + "\n" + other + "\n" + one("c").replace("SUM(amount)", "MIN(amount)"))
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        link = page.get_by_role("button", name="See what is sent")
        link.focus()
        page.keyboard.press("Enter")
        page.locator("dialog.aiDialog pre").wait_for()
        page.keyboard.press("Escape")
        until(lambda: focused(page)[3] == "See what is sent")
        page.locator(".aiGo .bt.p").focus()
        page.keyboard.press("Enter")
        page.locator(".aiCard").first.wait_for()
        until(lambda: focused(page)[3] == "Make this")
        page.keyboard.press("Enter")
        ready(page)
        # The pressed card is gone: the keyboard is at the draft or the box, not lost.
        until(lambda: focused(page)[1] in ("aiDraft", "aiText"))
        name = page.locator(".aiQ.text input")
        name.fill("sales.other")
        name.press("Enter")
        until(lambda: page.locator(".aiNode", has_text="sales.other").count())
        assert focused(page)[0] == "INPUT", focused(page)


def test_a_closed_dialog_does_not_take_the_keyboard_back_later(tmp_path, browser, fake):
    # The dialog gives the keyboard back as it closes. The page hears of the
    # closing only later, by when it may have gone on to another button.
    (tmp_path / "orders.csv").write_text(ORDERS)
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        page.get_by_role("button", name="See what is sent").click()
        page.locator("dialog.aiDialog pre").wait_for()
        page.evaluate(
            "() => { document.querySelector('dialog.aiDialog').close();"
            " document.querySelector('.aiGo .bt.p').focus() }"
        )
        page.locator("dialog.aiDialog").wait_for(state="detached")
        assert focused(page)[2] == "bt p", focused(page)


def test_only_a_fault_of_the_ai_offers_to_connect(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(("status", 401))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only the big ones")
        page.locator(".aiEnded").wait_for()
        connect = page.locator(".aiEnded button", has_text="Connect")
        assert connect.count() == 1
        fake.say("MISSING: the city of a customer")
        send(page, "By city")
        page.locator(".aiEnded", has_text="city").wait_for()
        # The first end keeps its button; the new one offers none.
        assert connect.count() == 1


# The words wrap in the box, which is high enough for them.
ROOM = "e => e.clientHeight - e.scrollHeight"


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_words_of_an_empty_line_are_not_cut(tmp_path, browser, fake, lang):
    step = "a_step_with_a_rather_long_name_to_repair"
    text = TRANSFORM.replace("daily", step).replace("SUM(amount)", "SUM(nothing)")
    project(tmp_path, "collect:\n  orders: orders.csv\n" + text + SERVE.replace("from: daily", "from: " + step))
    with editor(tmp_path, browser, lang) as page:
        opened(page)
        page.locator("#go").click()
        until(lambda: page.locator("#st").inner_text() in ("Failed", "실패"))
        talk(page)
        page.locator(".aiScope").wait_for()
        for width in (1280, 1100):
            page.set_viewport_size({"width": width, "height": 800})
            page.wait_for_timeout(500)
            assert page.locator("#aiText").evaluate(ROOM) >= 0, width


def test_a_card_does_not_say_its_sentence_twice(tmp_path, browser, fake):
    project(tmp_path)
    # A name in another script than the page's: the sentence stands for it.
    fake.say(block("name: Daily sales\n", TRANSFORM, SERVE, about="날짜마다 매출을 모아요"))
    with editor(tmp_path, browser, "ko") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        page.locator(".aiGo .bt.p").click()
        card = page.locator(".aiCard").first
        card.wait_for()
        assert card.inner_text().count("날짜마다 매출을 모아요") == 1


def test_a_changed_key_of_the_file_is_headed_by_words(tmp_path, browser, fake):
    one = "  one: {from: orders, dedupe: order_id, keep: {latest: order_date}}\n"
    project(tmp_path, "collect:\n  orders: orders.csv\ntransform:\n" + one +
            "serve:\n  sales.one: {from: one, mode: overwrite}\n")
    fake.say(block("transform:\n" + one.replace("latest", "oldest")))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator('#cv .n[data-k="one"]').click()
        talk(page)
        send(page, "The oldest instead")
        ready(page)
        assert page.locator(".aiDiff b").all_inner_texts() == ["Which row stays?"]


def test_another_column_of_a_repair_is_chosen_after_one_button(tmp_path, browser, fake):
    project(tmp_path)
    priced = "".join(
        line + (",list_price" if not i else "," + str(100 + 10 * i)) + "\n"
        for i, line in enumerate(ORDERS.splitlines())
    )
    (tmp_path / "orders.csv").write_text(priced)
    fake.say(block(TRANSFORM.replace("SUM(amount)", "SUM(total_amount)"), SERVE))
    with editor(tmp_path, browser, "ko") as page:
        opened(page)
        page.locator("#go").click()
        until(lambda: "성공" in page.locator("#st").inner_text())
        (tmp_path / "orders.csv").write_text(priced.replace("amount,", "total_amount,", 1))
        page.locator("#go").click()
        until(lambda: "실패" in page.locator("#st").inner_text())
        talk(page)
        page.locator("#aiText").press("Enter")
        ready(page)
        question = page.locator(".aiQ", has_text="total_amount")
        assert question.locator("button").all_inner_texts() == ["네", "다른 열 고르기"]
        question.get_by_role("button", name="다른 열 고르기").click()
        other = question.get_by_role("button", name="list_price")
        other.click()
        until(lambda: other.get_attribute("aria-pressed") == "true")
        until(lambda: "list_price" in page.locator(".aiDiff .now").inner_text())
        assert page.evaluate("() => document.activeElement.textContent") == "list_price"


def test_a_sent_sentence_stays_in_the_talk_and_a_later_one_in_the_box(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(CHANGE, block(TRANSFORM.replace("SUM(amount)", "SUM(total_amount)"), SERVE))
    with editor(tmp_path, browser, "en") as page:
        line = page.locator("#aiText")
        opened(page)
        send(page, "Only 100 and over")
        ready(page)
        page.locator("#aiDiscard").click()
        page.locator("#aiDraft").wait_for(state="detached")
        # It is in the talk, also after a reload, and a press puts it in the box.
        opened(page)
        assert line.input_value() == ""
        page.locator(".aiMe", has_text="Only 100 and over").click()
        assert line.input_value() == "Only 100 and over"
        line.fill("Split by city")
        (tmp_path / "orders.csv").write_text(ORDERS.replace("amount\n", "total_amount\n", 1))
        page.locator("#go").click()
        until(lambda: page.locator("#st").inner_text() == "Failed")
        talk(page)
        # Written before the run failed: it stays, and Enter does not send it.
        page.locator(".aiHeld").wait_for()
        asked = len(fake.seen)
        line.press("Enter")
        page.wait_for_timeout(400)
        assert len(fake.seen) == asked and line.input_value() == "Split by city"
        # The send button does.
        page.locator(".aiSend").click()
        ready(page)
        assert "Split by city" in str(fake.seen[-1])
        assert not page.locator(".aiHeld").count()
        # What is written about this failure stays.
        line.fill("Use total_amount")
        page.locator("#aiDiscard").click()
        page.locator("#aiDraft").wait_for(state="detached")
        page.locator("#cv .n").first.click()
        page.locator("#cv .n[data-k=daily]").click()
        talk(page)
        assert line.input_value() == "Use total_amount"


def test_an_answer_which_repeats_the_sources_of_the_job_is_a_draft(tmp_path, browser, fake):
    project(tmp_path)
    changed = TRANSFORM.replace("status = 'paid'", "status = 'paid' AND amount >= 100")
    fake.say(block("collect:\n  orders: orders.csv\n", changed, SERVE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only the big ones")
        ready(page)
