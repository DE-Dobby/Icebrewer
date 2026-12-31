"""The editor's AI screens in a browser, against a model which a test plays."""

# ruff: noqa: F811

import time
from urllib.parse import urljoin

import pytest
from ai_fake import Fake
from editor_core import browser, editor, idle, steps  # noqa: F401
from test_ai_job import ANSWER, SERVE, TRANSFORM, block

CHANGE = block(TRANSFORM.replace("status = 'paid'", "status = 'paid' AND amount >= 100"), SERVE)
JOB = "collect:\n  orders: orders.csv\n" + TRANSFORM + SERVE
ORDERS = "order_id,customer_id,order_date,status,amount\n" + "".join(
    f"{i},{i % 3 + 1},2026-03-{i % 3 + 1:02d},{'paid' if i % 4 else 'refunded'},{i * 10}\n"
    for i in range(1, 25)
)


@pytest.fixture
def fake(monkeypatch, tmp_path):
    server = Fake()
    monkeypatch.setenv("ICEBREWER_AI_URL", server.url)
    monkeypatch.setenv("ICEBREWER_AI_MODEL", "local-model")
    monkeypatch.delenv("ICEBREWER_AI_KEY", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    server.say(CHANGE)
    yield server
    server.stop()


def until(true, seconds=60):
    end = time.monotonic() + seconds
    while not (found := true()):
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.05)
    return found


def talk(page):
    """The talk with the AI is open at the right."""
    page.locator("#railAi").wait_for()
    # A new job opens it by itself.
    try:
        page.locator("#aiTalk").wait_for(timeout=1500)
    except Exception:
        page.locator("#railAi").click()
        page.locator("#aiTalk").wait_for()


def opened(page, name="daily.yaml", new=False, base=None):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(urljoin(base or page.url, f"/?file={name}" + ("&new" if new else "")))
    talk(page)
    # The question about memory comes once, a moment after the job.
    start = page.locator("dialog[open] button", has_text="Start")
    try:
        start.click(timeout=2000)
    except Exception:
        pass


def project(root, job=JOB):
    (root / "orders.csv").write_text(ORDERS)
    (root / "daily.yaml").write_text(job)


def send(page, text):
    page.locator("#aiText").fill(text)
    page.locator("#aiText").press("Enter")


def ready(page):
    # A draft starts five or six processes one after another, each 2 to 3 s on a
    # busy machine: 5 to 8 s when calm, over 20 s when busy.
    page.locator("#aiDraft").wait_for(timeout=60000)


def test_a_draft_changes_nothing_until_it_is_applied_in_one_undo_step(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        before = steps(page)
        send(page, "Only 100 and over")
        ready(page)
        assert steps(page) == before
        assert page.locator(".aiTag.draft").inner_text() == "Draft 1 · not applied"
        for button in ("#save", "#verify", "#go"):
            assert page.locator(button).is_disabled()
        # Enter only sends. In the empty box it does nothing.
        assert page.evaluate("document.activeElement.id") == "aiText"
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        assert page.locator("#aiDraft").count() == 1 and steps(page) == before
        assert len(fake.seen) == 1
        page.locator("#aiApply").click()
        page.locator("#aiDraft").wait_for(state="detached")
        assert "amount >= 100" in str(steps(page))
        assert page.locator("#aiText").input_value() == ""
        page.locator("#save").focus()
        page.keyboard.press("Control+z")
        until(lambda: steps(page) == before)
        assert (tmp_path / "daily.yaml").read_text() == JOB


def test_enter_waits_for_a_korean_word_sends_and_never_applies(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        before = steps(page)
        page.locator("#aiText").fill("날짜별 매출")
        page.locator("#aiText").evaluate(
            "e => e.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', isComposing: true, keyCode: 229, bubbles: true}))"
        )
        page.wait_for_timeout(500)
        assert not fake.seen
        page.locator("#aiText").press("Enter")
        ready(page)
        page.locator("#aiText").focus()
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        assert len(fake.seen) == 1 and steps(page) == before
        # Escape closes the talk, and throws no draft away.
        page.keyboard.press("Escape")
        page.locator("#aiTalk").wait_for(state="detached")
        assert page.evaluate("document.activeElement.id") == "railAi"
        page.locator("#railAi").click()
        ready(page)
        # The next sentence goes on from the draft.
        send(page, "그중에서 1000원 이상")
        until(lambda: len(fake.seen) >= 2)
        ready(page)
        assert steps(page) == before


def test_waiting_shows_its_seconds_and_cancel_closes_the_line_to_the_model(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(("wait", CHANGE))
    with editor(tmp_path, browser, "en") as page:
        # The test moves the page's clock: a busy computer changes no number.
        page.clock.install()
        opened(page)
        page.clock.pause_at(page.evaluate("() => Date.now()") + 60_000)
        page.locator("#aiText").fill("Sales by day")
        # Two presses are one request.
        page.locator(".aiSend").dblclick()
        until(lambda: fake.seen)
        panel = page.locator("#aiTalk")
        panel.get_by_text("0 s", exact=True).wait_for()
        # The next poll says how far the request is.
        page.clock.run_for(1000)
        panel.get_by_text("1 s", exact=True).wait_for()
        panel.get_by_text("Asking the AI").first.wait_for()
        assert len(fake.seen) == 1
        page.get_by_role("button", name="Stop").click()
        assert fake.closed.wait(10)
        assert panel.locator(".aiWait").count() == 0
        fake.release.set()
        page.clock.run_for(3000)
        assert page.locator("#aiDraft").count() == 0
        assert page.locator("#aiText").input_value() == "Sales by day"


def test_leaving_the_page_cancels_and_a_second_window_is_told_it_is_busy(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(("wait", CHANGE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Sales by day")
        until(lambda: fake.seen)
        other = page.context.new_page()
        opened(other, base=page.url)
        send(other, "Other words")
        # It waits for the other request, which Cancel ends.
        other.locator("#aiTalk").get_by_text("Waiting for another AI request").first.wait_for()
        # The sent sentence stands in the talk, and the box is free to write.
        other.locator("#aiTalk").get_by_text("Other words").first.wait_for()
        assert other.locator("#aiText").input_value() == ""
        assert len(fake.seen) == 1
        page.goto(urljoin(page.url, "/jobs"))
        assert fake.closed.wait(10)


@pytest.mark.parametrize(
    "behaviour, heading",
    [
        (("status", 500), "returned status 500"),
        (("length", "```yaml\n"), "reached the length limit"),
        (("text", "no yaml here"), "was not written as a job"),
    ],
)
def test_a_bad_end_is_said_and_keeps_what_was_written(tmp_path, browser, fake, behaviour, heading):
    project(tmp_path)
    fake.say(behaviour)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Sales by day")
        page.locator("#aiTalk").get_by_role("alert").filter(has_text=heading).wait_for()
        assert page.locator("#aiText").input_value() == "Sales by day"
        assert "secret words" not in page.content()
        if heading == "was not written as a job":
            # The reason of each try is open; only the answers as written wait.
            assert page.locator(".aiEnded .aiTries li").count() == 2
            assert page.locator(".aiEnded .aiAnswer").first.get_attribute("open") is None
        page.keyboard.press("Escape")
        assert page.locator("#aiTalk").count() == 0
        # And after the page is opened again.
        opened(page)
        assert page.locator("#aiText").input_value() == "Sales by day"


def test_a_job_edited_meanwhile_is_not_overwritten(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Sales by day")
        ready(page)
        (tmp_path / "daily.yaml").write_text(JOB.replace("'paid'", "'refunded'"))
        page.locator("#aiApply").click()
        page.locator("#aiTalk").get_by_role("alert").filter(has_text="The job changed while the draft was made").wait_for()


def test_the_last_of_quick_choices_is_the_one_shown_and_applied(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(ANSWER)
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        send(page, "Sales by day")
        ready(page)
        group = page.locator(".aiQ", has_text="runs again").get_by_role("group")
        buttons = group.get_by_role("button")
        first, last = buttons.nth(0), buttons.nth(buttons.count() - 1)
        last.click()
        first.click()
        last.click()
        page.locator("#aiApply:enabled").wait_for()
        assert last.get_attribute("aria-pressed") == "true"
        page.wait_for_timeout(500)
        page.locator("#aiApply").click()
        page.locator("#aiDraft").wait_for(state="detached")
        applied = next(s for s in steps(page).values() if s["type"] == "load")
        assert applied["mode"] != "overwrite", applied


def test_text_of_the_model_is_never_markup(tmp_path, browser, fake):
    project(tmp_path)
    evil = "<img src=x onerror=window.bad=1>"
    fake.say(block(TRANSFORM.replace("Paid only", evil).replace("status = 'paid'", "status = 'paid' AND amount >= 100"), SERVE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Sales by day")
        ready(page)
        assert page.locator(".aiNode b", has_text=evil).count() == 1
        assert page.locator(".aiFlow img, #aiPanel img").count() == 0
        assert page.evaluate("window.bad") is None


def test_what_is_sent_is_shown_with_where_it_goes(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator("#aiText").fill("Sales by day")
        page.get_by_role("button", name="See what is sent").click()
        dialog = page.locator("dialog.aiDialog")
        dialog.wait_for()
        assert "Stays on this computer" in dialog.inner_text()
        assert "local-model" in dialog.inner_text()
        # That hiding is a guess is said with the text.
        assert dialog.locator(".aiNote").inner_text()
        assert "Sales by day" in dialog.locator("pre").inner_text()
        assert not fake.seen
        page.keyboard.press("Escape")
        dialog.wait_for(state="detached")
        assert page.evaluate("document.activeElement.textContent") == "See what is sent"


def test_without_an_ai_there_is_one_quiet_line(tmp_path, browser, monkeypatch):
    monkeypatch.delenv("ICEBREWER_AI_URL", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        opened(page)
        bar = page.locator("#aiTalk")
        assert "Connect an AI" in bar.inner_text()
        assert page.locator("#aiText, #aiPanel, .aiScreen").count() == 0
        opened(page, "new.yaml", new=True)
        assert page.locator(".aiScreen").count() == 0
        assert not errors


def test_a_new_job_starts_from_files_and_suggestions(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(block("name: Sales by day\n", TRANSFORM, SERVE, about="Money each day"))
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        page.get_by_role("button", name="Suggest from 1 →").click()
        card = page.locator(".aiCard")
        card.wait_for()
        assert card.count() == 1 and "Money each day" in card.inner_text()
        card.get_by_role("button", name="Make this").click()
        ready(page)
        page.locator("#aiDiscard").click()
        card.wait_for()
        assert steps(page) == {}


# The page writes a condition with its column in quotes once a row is added.
@pytest.mark.parametrize("condition", ['\\"status\\" = \'paid\'', "status = 'paid'"], ids=["kept", "rewritten"])
def test_unfinished_rows_of_an_open_step_are_not_lost(tmp_path, browser, fake, condition):
    project(tmp_path)
    fake.say(block(TRANSFORM.replace("status = 'paid'", condition).replace("SUM(amount)", "MAX(amount)"), SERVE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator('#cv .n[data-k="paid"]').click()
        rows = page.locator("#conditions [data-f$=':col']")
        rows.first.wait_for()
        page.locator("#conditions").get_by_role("button", name="Add condition").click()
        until(lambda: rows.count() == 2)
        talk(page)
        # Taking the step off the line leaves it, which is asked about as always.
        page.locator("select.aiScope").select_option("job")
        page.get_by_role("button", name="Keep editing").click()
        talk(page)
        # The missing box takes the keyboard a moment later.
        page.wait_for_timeout(500)
        send(page, "The largest amount instead")
        ready(page)
        page.locator("#aiApply").click()
        page.locator("#aiDraft").wait_for(state="detached")
        assert "MAX(amount)" in str(steps(page))
        if condition == "status = 'paid'":
            # A draft which writes the step anew replaces it: one undo brings the rows back.
            page.locator("#save").focus()
            page.keyboard.press("Control+z")
            until(lambda: "MAX(amount)" not in str(steps(page)))
            page.locator('#cv .n[data-k="paid"]').click()
        # A step which the draft keeps stays open, and nothing is asked about it.
        until(lambda: rows.count() == 2)
        assert page.locator("dialog[open]").count() == 0


def test_a_table_with_other_columns_is_asked_about_first_and_runs_as_chosen(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(block(TRANSFORM.replace("sales: SUM(amount)", "total: SUM(amount)"), SERVE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator("#go").click()
        idle(page)
        until(lambda: page.locator("#st").inner_text() == "Succeeded")
        send(page, "Call it total")
        ready(page)
        first = page.locator(".aiQ").first
        assert "stops" in first.get_attribute("class")
        assert first.locator("button.on").inner_text() == "Save to a new table: sales.daily_2"
        assert page.locator(".aiWarn").count() == 0
        assert page.locator(".aiQ").count() == 1


def test_a_repair_with_nothing_to_compare_is_shown_as_a_guess(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(block(TRANSFORM.replace("SUM(amount)", "SUM(total_amount)"), SERVE))
    with editor(tmp_path, browser, "en") as page:
        (tmp_path / "orders.csv").write_text(ORDERS.replace("status,amount", "status,total_amount"))
        opened(page)
        page.locator("#go").click()
        until(lambda: page.locator("#st").inner_text() == "Failed")
        # The failed step takes the side; the talk is opened again.
        talk(page)
        until(lambda: page.evaluate(
            "() => !!document.querySelector('select.aiScope')?.selectedOptions[0].textContent.includes('daily')"
        ))
        page.locator("#aiText").press("Enter")
        ready(page)
        panel = page.locator("#aiTalk")
        assert "Guess" in panel.inner_text()
        assert panel.locator(".aiCalculated").count() == 0
        assert panel.locator("table").count() == 0
        # A guess is applied only: running it is the person's own step.
        page.locator("#aiApply").click()
        page.locator("#aiDraft").wait_for(state="detached")
        page.get_by_role("button", name="Run from the start").click()
        until(lambda: page.locator("#st").inner_text() == "Succeeded")
        assert "total_amount" in str(steps(page))


def test_data_changed_after_looking_is_not_sent(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator("#aiText").fill("Sales by day")
        page.get_by_role("button", name="See what is sent").click()
        page.locator("dialog.aiDialog pre").wait_for()
        page.keyboard.press("Escape")
        (tmp_path / "orders.csv").write_text(ORDERS.replace("amount\n", "total\n", 1))
        page.locator("#aiText").press("Enter")
        page.locator("#aiTalk").get_by_role("alert").filter(has_text="The data changed after you looked").wait_for()
        assert not fake.seen


def test_data_the_server_suggests_is_added_and_asked_with(tmp_path, browser, fake):
    project(tmp_path)
    (tmp_path / "customers.csv").write_text("customer_id,city\n1,Seoul\n")
    asked = []

    def refused(route):
        asked.append(route.request.post_data_json)
        route.fulfill(json=dict(
            id="x", state="refused", message="Choose more data.",
            suggest_sources=[dict(kind="file", path="customers.csv")],
        ))

    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.route("**/ai_job_start", refused)
        send(page, "By city")
        page.get_by_role("button", name="+ customers.csv").click()
        page.get_by_role("button", name="Ask again").click()
        until(lambda: len(asked) == 2)
        assert "sources" not in asked[0]
        assert asked[1]["sources"] == [dict(kind="file", path="customers.csv")]


def test_other_suggestions_are_asked_for_without_those_seen(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(
        block("name: Sales by day\n", TRANSFORM, SERVE, about="Money each day"),
        block("name: Big orders\n", TRANSFORM, SERVE, about="Above"),
    )
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        page.get_by_role("button", name="Suggest from 1 →").click()
        page.locator(".aiCard", has_text="Sales by day").wait_for()
        with page.expect_request("**/ai_job_start") as request:
            page.get_by_role("button", name="Other suggestions").click()
        assert request.value.post_data_json["avoid"] == ["Sales by day"]
        page.locator(".aiCard", has_text="Big orders").wait_for()


def test_three_cards_say_the_grouping_and_cut_no_number(tmp_path, browser, fake):
    project(tmp_path)
    (tmp_path / "orders.csv").write_text(ORDERS.replace(",paid,", ",paid,98765432"))
    long = TRANSFORM.replace("status = 'paid'", "status = 'paid' AND amount > 0")
    named = long.replace("SUM(amount)", "SUM(amount) * 1000000").replace(
        "sales:", "total_sales_amount_of_paid_orders:"
    )
    fake.say("\n".join(
        block(f"name: Card {n}\n", named.replace("amount > 0", f"amount > {n}"), SERVE, about="Money each day")
        for n in range(3)
    ))
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        page.get_by_role("button", name="Suggest from 1 →").click()
        cards = page.locator(".aiCard")
        cards.nth(2).wait_for()
        assert "Grouped by: order_date" in cards.first.inner_text()
        page.screenshot(path=str(tmp_path / "cards.png"))
        cut = page.evaluate("""() => [...document.querySelectorAll('.aiCard')].flatMap(card =>
          [...card.querySelectorAll('td.num')].filter(td => td.scrollWidth > td.clientWidth
            || td.getBoundingClientRect().right > card.getBoundingClientRect().right + 1)
            .map(td => td.textContent))""")
        assert not cut
        first = cards.first.locator("tbody td").first
        assert first.evaluate("td => td.scrollWidth <= td.clientWidth")


def test_enter_which_ends_a_korean_word_sends_nothing(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator("#aiText").fill("날짜별")
        page.locator("#aiText").dispatch_event("keydown", dict(key="Enter", isComposing=True))
        page.wait_for_timeout(500)
        assert page.locator(".aiTurns").count() == 0 and not fake.seen


def test_choose_another_file_opens_the_file_chooser(tmp_path, browser, fake):
    project(tmp_path)
    (tmp_path / "customers.csv").write_text("customer_id,city\n1,Seoul\n2,Busan\n3,Seoul\n")
    fake.say(block(
        "transform:\n  both: {join: [orders, customers], by: customer_id}\n",
        "  by_city:\n    from: both\n    group_by: city\n    metrics: {sales: SUM(amount)}\n",
        "serve:\n  sales.city: {from: by_city, mode: overwrite}\n",
    ))
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        send(page, "Sales by city")
        ready(page)
        page.get_by_role("button", name="Choose another file").click()
        dialog = page.locator("dialog[open]")
        dialog.wait_for()
        assert "Choose a file" in dialog.inner_text()
        page.keyboard.press("Escape")
        dialog.wait_for(state="detached")
        # Closing the chooser leaves the draft.
        assert page.locator("#aiDraft").count() == 1


def test_a_question_which_is_important_stands_out(tmp_path, browser, fake):
    """The server says which, as where a repeated key makes a total grow."""
    project(tmp_path)

    def marked(route):
        answer = route.fetch()
        found = answer.json()
        for question in found.get("draft", {}).get("questions", [])[:1]:
            question.update(important=True, note="합계가 100에서 140으로 늘어요")
        route.fulfill(response=answer, json=found)

    with editor(tmp_path, browser, "ko") as page:
        opened(page)
        page.route("**/ai_job_poll", marked)
        send(page, "10만 이상만")
        ready(page)
        assert page.locator(".aiQ.stops").count() == 1
        page.screenshot(path="/tmp/ibai/important.png")


def test_an_ai_is_connected_from_the_job_and_the_job_stays(tmp_path, browser, monkeypatch):
    from playwright.sync_api import expect
    from test_api_connection import STORE

    monkeypatch.delenv("ICEBREWER_AI_URL", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    project(tmp_path)
    model = Fake()
    model.say(CHANGE)
    try:
        with editor(tmp_path, browser, "ko", setup=STORE) as page:
            opened(page)
            address = page.url
            page.locator("#aiTalk").get_by_role("button", name="AI 연결").click()
            dialog = page.locator("#aiPick")
            expect(dialog).to_be_visible()
            dialog.locator('input[value="own"]').check()
            dialog.locator("#aiAddress").fill(model.url)
            expect(dialog.locator("#aiKey")).to_have_attribute("type", "password")
            dialog.locator("#aiModel").fill("local-model")
            page.screenshot(path="/tmp/ibai/connect-ai.png")
            dialog.get_by_role("button", name="저장").click()
            # The stand-in does not answer a test: it is saved all the same.
            dialog.locator("#aiAnyway").click()
            # The same page, with a line to write in and the AI chosen.
            expect(page.locator("#aiText")).to_be_visible()
            expect(page.locator(".aiModel button").first).to_contain_text("local-model")
            assert page.url == address
            page.screenshot(path="/tmp/ibai/connected-ai.png")
            # The 연결 page has it too, and opens the same chooser.
            page.goto(urljoin(address, "/connections"))
            expect(page.locator("#ais section b")).to_have_text("ai")
            page.screenshot(path="/tmp/ibai/connections-ai.png")
            page.locator("#pickAi").click()
            expect(page.locator("#aiPick")).to_be_visible()
            expect(page.locator("#aiAddress")).to_have_value(model.url)
            page.screenshot(path="/tmp/ibai/connections-ai-pick.png")
    finally:
        model.stop()
