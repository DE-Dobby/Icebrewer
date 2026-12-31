"""The talk with the AI at the right of the editor, against a model which a
test plays."""

# ruff: noqa: F811

import json
import os
from urllib.parse import urljoin

import pytest

pytest.importorskip("playwright")
from access_fake import person  # noqa: E402
from test_ai_talk import AS_IT_IS, COUNTED, UNFILTERED  # noqa: E402
from editor_core import browser, editor, steps  # noqa: E402,F401
from test_ai_screens import (  # noqa: E402,F401
    CHANGE,
    ORDERS,
    fake,
    opened,
    project,
    ready,
    send,
    talk,
    until,
)

from icebrewer import ai_choices, ai_history  # noqa: E402

QUESTION = """DATA
```yaml
transform:
  top: {from: paid, sql: 'SELECT customer_id, SUM(amount) AS total FROM paid GROUP BY customer_id ORDER BY total DESC LIMIT 2'}
serve:
  answer.result: {from: top, mode: overwrite}
```
"""


def shot(page, name):
    """A picture to be looked at, where a folder is named for them."""
    if folder := os.environ.get("ICEBREWER_SHOTS"):
        page.screenshot(path=f"{folder}/{name}.png")


def test_what_is_typed_while_an_answer_comes_is_not_touched_by_it(tmp_path, browser, fake):
    project(tmp_path)
    key = ai_choices.job_key(tmp_path, tmp_path / "daily.yaml")
    for i in range(8):
        ai_history.add(
            tmp_path, key, request=f"Earlier {i}", mode="change_job", model="m",
            state="failed", reason=dict(en="No draft was made.", ko="초안이 없어요"),
        )
    fake.say(("wait", CHANGE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        before = steps(page)
        send(page, "Only 100 and over")
        until(lambda: fake.seen)
        page.keyboard.type("and then by month " * 12)
        # The box has grown; the seconds and Stop are still in sight.
        page.wait_for_timeout(300)
        stop = page.locator(".aiWait button").bounding_box()
        room = page.locator(".aiScroll").bounding_box()
        assert stop["y"] + stop["height"] <= room["y"] + room["height"] + 1
        fake.release.set()
        ready(page)
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        assert page.evaluate("document.activeElement.id") == "aiText"
        assert steps(page) == before


def test_a_question_shows_its_table_and_is_made_a_change_by_one_button(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(QUESTION)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        before = steps(page)
        send(page, "Who bought the most?")
        turn = page.locator(".aiTurn").last
        turn.locator("table").wait_for()
        assert "customer_id" in turn.inner_text() and "status is paid" in turn.inner_text()
        assert page.locator("#aiApply").count() == 0 and steps(page) == before
        fake.say(CHANGE)
        turn.get_by_role("button", name="Make it a change to the job").click()
        ready(page)
        assert "SCHEDULE:" not in str(fake.seen[-1])


def test_a_schedule_is_filled_in_and_not_saved(tmp_path, browser, fake):
    project(tmp_path)
    fake.say("SCHEDULE: daily 09:00")
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        # A job is scheduled once it has run.
        page.locator("#go").click()
        until(lambda: page.locator("#st").inner_text() == "Succeeded")
        talk(page)
        send(page, "Run it every morning")
        turn = page.locator(".aiTurn").last
        turn.locator("button.bt").first.click()
        page.locator(".scheduleIns").wait_for()
        page.wait_for_timeout(800)
        assert "09:00" in page.locator(".scheduleIns").evaluate(
            "e => [...e.querySelectorAll('input,select')].map(x => x.value).join(' ')"
        )
        assert "schedule:" not in (tmp_path / "daily.yaml").read_text()


def test_the_talk_is_there_after_a_reload_and_clearing_asks_once(tmp_path, browser, fake):
    project(tmp_path)
    (tmp_path / "other.yaml").write_text((tmp_path / "daily.yaml").read_text())
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only 100 and over")
        ready(page)
        page.locator("#aiApply").click()
        page.locator(".aiMark", has_text="Applied draft 1").wait_for()
        page.locator("#save").focus()
        page.keyboard.press("Control+z")
        page.locator(".aiMark", has_text="Undid applying draft 1").wait_for()
        opened(page, "other.yaml")
        assert page.locator(".aiMe").count() == 0
        opened(page)
        page.locator(".aiMe", has_text="Only 100 and over").wait_for()
        page.get_by_role("button", name="New talk").click()
        asked = page.get_by_role("alertdialog")
        assert page.evaluate("document.activeElement.textContent") == "Clear"
        page.keyboard.press("Escape")
        asked.wait_for(state="detached")
        assert page.locator(".aiMe").count() == 1
        page.get_by_role("button", name="New talk").click()
        asked.get_by_role("button", name="Clear").click()
        page.locator(".aiAbout").wait_for()
        opened(page)
        page.locator(".aiAbout").wait_for()
        assert page.locator(".aiMe").count() == 0


def test_chosen_files_stay_chosen_after_a_reload(tmp_path, browser, fake):
    (tmp_path / "orders.csv").write_text(ORDERS)
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        page.locator(".aiSource.on", has_text="orders.csv").wait_for()
        page.reload()
        page.locator(".aiSource.on", has_text="orders.csv").wait_for()


@pytest.mark.parametrize("may", [True, False])
def test_with_no_model_the_talk_says_what_to_do(tmp_path, browser, monkeypatch, may):
    monkeypatch.delenv("ICEBREWER_AI_URL", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        if not may:
            # A person who may not set connections, as the server writes it in the page.
            who = json.dumps(person(role="editor"), ensure_ascii=False).replace("<", "\\u003c")

            def signed_in(route):
                answer = route.fetch()
                block = f'<script type="application/json" id="me">{who}</script>'
                body = answer.text().replace("</title>", "</title>" + block, 1)
                route.fulfill(response=answer, body=body)

            page.route(lambda url: url.endswith("?file=daily.yaml"), signed_in)
        opened(page)
        side = page.locator("#aiTalk")
        side.locator(".aiAbout").wait_for()
        assert "sales.daily" in side.locator(".aiAbout").inner_text()
        assert page.locator("#aiText").count() == 0
        if may:
            side.get_by_role("button", name="Connect an AI").wait_for()
        else:
            side.get_by_text("Ask your administrator").wait_for()


def test_a_draft_which_is_no_longer_held_does_not_stop_the_talk(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only 100 and over")
        ready(page)
        (tmp_path / ".icebrewer" / "ai_talk.json").unlink()
        send(page, "And over 200")
        page.locator(".aiEnded").wait_for()
        assert page.locator("#aiText").input_value() == "And over 200"
        page.locator(".aiEnded").get_by_role("button", name="Ask again").click()
        until(lambda: page.locator(".aiTurns #aiDraft").count() and len(fake.seen) >= 2)


def test_why_it_failed_is_asked_from_the_address_of_the_run_page(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        (tmp_path / "orders.csv").write_text(ORDERS.replace("status,amount", "status,total"))
        page.locator("#go").click()
        until(lambda: page.locator("#st").inner_text() == "Failed")
        page.goto(urljoin(page.url, "/history"))
        page.get_by_role("link", name="daily").click()
        page.locator("#askWhy").click()
        page.locator("#aiTalk .aiMe", has_text="Why did the last run fail?").wait_for()
        page.locator("#aiTalk .aiTurn", has_text="amount").wait_for()
        # No way is chosen for the person: each is a button.
        page.locator(".aiGoneWays button").first.click()
        # Answered with a repair, it is not offered to be asked once more.
        page.locator("#aiDraft").wait_for()
        assert page.locator(".aiCompose .aiChip", has_text="Ask why").count() == 0
        assert "ai=why" not in page.url
        assert not fake.seen


def test_a_long_talk_of_long_sentences_stays_inside_a_narrow_window(tmp_path, browser, fake):
    project(tmp_path)
    key = ai_choices.job_key(tmp_path, tmp_path / "daily.yaml")
    korean = "지난달에 가장 많이 산 고객 다섯 명의 주문을 날짜마다 모아서 합계와 평균을 함께 보여 주세요 " * 3
    unbroken = "total_sales_amount_of_paid_orders_" * 5
    for i in range(30):
        ai_history.add(
            tmp_path, key, request=f"{i} {korean} {unbroken}", mode="change_job",
            model="m", state="failed", reason=dict(en=f"{unbroken} {korean}", ko=korean),
        )
    with editor(tmp_path, browser, "ko") as page:
        opened(page)
        page.set_viewport_size({"width": 1024, "height": 768})
        page.locator(".aiMe").nth(14).wait_for()
        page.wait_for_timeout(500)
        wide = page.evaluate("""() => [document.documentElement, document.querySelector('.aiScroll'),
            ...document.querySelectorAll('.aiScroll *')].filter(e => e.scrollWidth > e.clientWidth + 1
            && getComputedStyle(e).overflowX !== 'hidden' && e.clientWidth).map(e => e.className || e.tagName)""")
        page.screenshot(path=str(tmp_path / "long.png"))
        assert not wide, wide[:5]
        box = page.locator("#aiText").bounding_box()
        assert box["y"] + box["height"] <= 768 and box["x"] + box["width"] <= 1024
        # The latest turn is in sight, and the talk is read by a screen reader as a log.
        last = page.locator(".aiTurns > :last-child").bounding_box()
        assert last["y"] < box["y"]
        assert page.get_by_role("log").count() == 1
        assert page.locator("#railAi").get_attribute("aria-pressed") == "true"


@pytest.mark.parametrize("lang, sentence, head, waits", [
    ("ko", "건수도 넣어줘", "AI가 바꾸지 않았어요. 지금 작업이 이미 이렇게 해요:", "먼저 골라 주세요"),
    ("en", "Add the number of orders too", "The AI made no change. This is what the job does now:", "Choose first"),
])
def test_a_job_given_back_is_said_calmly_and_a_dropped_filter_is_not_chosen(
    tmp_path, browser, fake, lang, sentence, head, waits
):
    project(tmp_path, COUNTED)
    fake.say(AS_IT_IS)
    with editor(tmp_path, browser, lang) as page:
        opened(page)
        send(page, sentence)
        said = page.locator(".aiTurn").last.locator(".aiSaid")
        said.wait_for()
        for again in (False, True):
            if again:
                page.reload()
                talk(page)
                said.wait_for()
            assert said.inner_text().startswith(head) and "orders_count" in said.inner_text()
            assert page.locator(".aiEnded, .aiTurn [role=alert]").count() == 0
            assert page.locator("#aiText").input_value() == ""
            assert page.locator("#aiText").is_enabled()
        assert len(fake.seen) == 1
        shot(page, f"same-{lang}")

        fake.say(UNFILTERED)
        send(page, sentence)
        ready(page)
        for again in (False, True):
            if again:
                page.reload()
                talk(page)
                ready(page)
            card = page.locator("#aiDraft")
            assert card.locator(".aiOption[aria-pressed=true]").count() == 0
            assert card.locator(".aiOdd, .aiEnded").count() == 0
            assert page.locator("#aiApply").is_disabled()
            assert waits in card.inner_text()
            assert "2,160" in card.inner_text() and "3,000" in card.inner_text()
        shot(page, f"open-{lang}")
        card.locator(".aiOption").nth(1).click()
        until(lambda: page.locator("#aiApply").is_enabled())
