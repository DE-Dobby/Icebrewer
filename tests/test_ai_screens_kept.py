"""What was typed, and a draft, are not lost by one key, a reload or a click."""
# The fixtures of other tests are imported and then named as arguments.
# ruff: noqa: F811

import pytest

pytest.importorskip("playwright")
from editor_core import browser, editor, steps  # noqa: E402,F401
from test_ai_job import block  # noqa: E402
from test_ai_screens import fake, opened, project, ready, send, talk, until  # noqa: E402,F401


def new_draft(page):
    opened(page, "new.yaml", new=True)
    page.locator(".aiSource", has_text="orders.csv").click()
    send(page, "Sales by day")
    ready(page)
    return page.locator(".aiQ.text input")


def test_escape_in_a_field_undoes_the_field_and_nothing_else(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        field = new_draft(page)
        was = field.input_value()
        field.fill("sales.other")
        field.press("Escape")
        assert field.input_value() == was
        assert page.locator("#aiDraft").count() == 1
        # With nothing to undo the field is left, and the draft stays.
        field.press("Escape")
        assert page.evaluate("document.activeElement.id") == "aiDraft"
        assert page.locator("#aiDraft").count() == 1
        # Nor does Escape in the line throw a draft away: it closes the talk.
        page.locator("#aiText").press("Escape")
        page.locator("#aiTalk").wait_for(state="detached")
        page.locator("#railAi").click()
        ready(page)


def test_the_first_press_on_apply_takes_the_name_just_typed(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        field = new_draft(page)
        field.fill("sales.typed")
        page.locator("#aiApply").click()
        page.locator("#aiDraft").wait_for(state="detached")
        tables = [s.get("table") for s in steps(page).values()]
        assert "sales.typed" in tables, tables


def test_a_reload_keeps_the_talk_and_its_draft_and_asks_nothing(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Sales by day")
        ready(page)
        asked = []
        page.on("dialog", lambda dialog: (asked.append(dialog.type), dialog.accept()))
        page.reload()
        ready(page)
        assert not asked and len(fake.seen) == 1
        assert page.locator(".aiMe", has_text="Sales by day").count() == 1


def test_a_sentence_keeps_its_step_after_a_reload(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(block("transform:\n  daily: {from: paid, group_by: order_date, metrics: {sales: MAX(amount)}}\n"))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator("#cv .n[data-k=daily]").click()
        talk(page)
        page.locator("#aiText").fill("The largest instead")
        opened(page)
        line, chip = page.locator("#aiText"), page.locator(".aiScope")
        assert line.input_value() == "The largest instead"
        assert "daily" in chip.inner_text() and "job" not in (chip.get_attribute("class") or "")
        line.press("Enter")
        ready(page)
        assert "Reply only with transform:" in str(fake.seen[-1]) or "one entry" in str(fake.seen[-1])


def test_a_source_step_says_what_can_be_done_and_sends_nothing(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator("#cv .n[data-k=orders]").click()
        talk(page)
        line = page.locator("#aiText")
        line.fill("Only paid orders")
        said = page.locator(".aiHeld")
        assert "what a step reads" in said.inner_text()
        assert page.locator(".aiSend").is_disabled()
        line.press("Enter")
        page.wait_for_timeout(500)
        assert not fake.seen
        said.get_by_role("button", name="Ask for the whole job").click()
        assert line.input_value() == "Only paid orders"
        line.press("Enter")
        until(lambda: fake.seen)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_column_which_is_gone_offers_ways_without_asking_again(tmp_path, browser, fake, lang):
    project(tmp_path)
    fake.say("MISSING: the amount of each order")
    with editor(tmp_path, browser, lang) as page:
        opened(page)
        page.locator("#go").click()
        until(lambda: page.locator("#st").inner_text() in ("Succeeded", "성공"))
        orders = tmp_path / "orders.csv"
        orders.write_text(orders.read_text().replace("status,amount", "status,total"))
        page.locator("#go").click()
        until(lambda: page.locator("#st").inner_text() in ("Failed", "실패"))
        talk(page)
        page.locator(".aiSend").click()
        ways = page.locator(".aiGoneWays button")
        ways.first.wait_for()
        assert "amount" in page.locator(".aiEnded").inner_text()
        assert page.get_by_role("button", name="Ask again" if lang == "en" else "다시 요청").count() == 0
        assert ways.count() >= 2
        asked = len(fake.seen)
        ways.first.click()
        page.locator("#aiDraft").wait_for()
        assert len(fake.seen) == asked


def test_the_keyboard_starts_at_the_first_file_and_stays_after_apply(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        until(lambda: page.evaluate("!!document.activeElement.closest('.aiSources')"))
        page.keyboard.press("Enter")
        send(page, "Sales by day")
        ready(page)
        page.locator("#aiApply").press("Enter")
        page.locator("#aiDraft").wait_for(state="detached")
        until(lambda: page.evaluate("document.activeElement.id") == "aiText")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_values_are_left_out_where_the_text_is_shown(tmp_path, browser, fake, lang):
    project(tmp_path)
    (tmp_path / "codes.csv").write_text(
        "id,code,region\n" + "".join(f"{i},mark-{'ab'[i % 2]},r{i % 2}\n" for i in range(1, 9))
    )
    words = dict(
        en=("See what is sent", "code: Leave values out", "Send no values, only names", "The first row is data"),
        ko=("보낼 내용 보기", "code: 값 빼기", "값은 보내지 않고 이름만 보내기", "첫 줄은 데이터예요"),
    )[lang]
    with editor(tmp_path, browser, lang) as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="codes.csv").click()
        page.locator("#aiText").fill("by region")
        page.get_by_role("button", name=words[0]).first.click()
        dialog = page.locator("dialog.aiDialog")
        text = dialog.locator("pre")
        text.wait_for()
        assert "mark-a" in text.inner_text()
        dialog.get_by_role("button", name=words[1]).click()
        until(lambda: "mark-a" not in text.inner_text())
        assert '"r0"' in text.inner_text()
        dialog.get_by_label(words[2]).click()
        until(lambda: '"r0"' not in text.inner_text())
        dialog.get_by_label(words[2]).click()
        until(lambda: '"r0"' in text.inner_text())
        dialog.get_by_role("button", name=words[3]).click()
        until(lambda: "codes_column_2" in text.inner_text())
        shown = text.inner_text()
        page.screenshot(path=f"/tmp/aib/new/kept-{lang}.png")
        page.keyboard.press("Escape")
        # While the dialog is still there the line behind it takes no key.
        until(lambda: not dialog.count())
        page.locator("#aiText").press("Enter")
        until(lambda: fake.seen)
        sent = fake.seen[0]["messages"]
        assert "mark-a" not in sent[1]["content"] and sent[1]["content"] in shown
