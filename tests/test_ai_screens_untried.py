"""The AI screens where nobody had been: other sources, several tables, code
which is not saved, the menu, files read once, and the keyboard alone."""

# ruff: noqa: F811

from editor_core import browser, editor, steps  # noqa: F401
from test_ai_job import SERVE, TRANSFORM, block
from test_ai_screens import ORDERS, fake, opened, project, ready, send, talk, until  # noqa: F401

DATABASE = """
import pyarrow as pa
from icebrewer import database, source_schema
database.connections = lambda: ["warehouse"]
database.read = lambda step, sample=None, testing=False: pa.table(
    {"region": ["a", "b", "a"], "amount": [10, 20, 30]}
)
source_schema.remembered = lambda *a: None
"""


def card(name, source, column="region", about="About", value="amount"):
    return block(
        f"name: {name}\ntransform:\n  x: {{from: {source}, group_by: {column}, "
        f"metrics: {{total: SUM({value})}}}}\n",
        f"serve:\n  s.{name}: {{from: x, mode: overwrite}}\n",
        about=about,
    )


def test_a_database_table_starts_a_new_job(tmp_path, browser, fake):
    fake.say(card("by_region", "orders"))
    with editor(tmp_path, browser, "en", setup=DATABASE) as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiStart").get_by_role("button", name="Database").click()
        page.locator(".aiDbPick input").fill("public.orders")
        page.locator(".aiDbPick input").press("Enter")
        page.locator(".aiSource.on", has_text="public.orders").wait_for()
        page.locator(".aiGo .bt.p").click()
        page.locator(".aiCard").first.wait_for()
        assert "region" in page.locator(".aiCard").first.inner_text()
        page.locator(".aiCard footer .bt").first.click()
        ready(page)
        assert page.locator(".aiTable").first.inner_text().count("40") == 1
        page.locator("#aiApply").click()
        until(lambda: any(s.get("t") == "db" or s.get("type") == "database" for s in steps(page).values()))


def test_a_saved_table_starts_a_new_job(tmp_path, browser, fake):
    project(tmp_path, "name: j\ncollect:\n  orders: orders.csv\n" + TRANSFORM + SERVE)
    fake.say(card("again", "daily", "order_date", value="sales"))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator("#go").click()
        until(lambda: page.locator("#st").inner_text() == "Succeeded")
        opened(page, "new.yaml", new=True)
        saved = page.locator(".aiSource", has_text="sales.daily")
        saved.click()
        assert "existing table" in saved.inner_text()
        page.locator(".aiGo .bt.p").click()
        page.locator(".aiCard, .aiEnded").first.wait_for()
        assert page.locator(".aiCard").count() == 1


TWO = block(
    "name: j\ntransform:\n",
    "  by_date: {from: orders, group_by: order_date, metrics: {total: SUM(amount)}}\n",
    "  by_status: {from: orders, group_by: status, metrics: {n: COUNT(*)}}\n",
    "serve:\n  s.days: {from: by_date, mode: overwrite}\n  s.states: {from: by_status, mode: overwrite}\n",
)


def test_a_draft_of_two_tables_shows_each_and_asks_of_each(tmp_path, browser, fake):
    (tmp_path / "orders.csv").write_text(ORDERS)
    fake.say(TWO)
    with editor(tmp_path, browser, "en") as page:
        opened(page, "new.yaml", new=True)
        page.locator(".aiSource", has_text="orders.csv").click()
        send(page, "Days and states")
        ready(page)
        tabs = page.locator(".aiTargets button")
        assert tabs.all_inner_texts() == ["s.days", "s.states"]
        tabs.nth(1).click()
        assert "refunded" in page.locator(".aiTable").first.inner_text()
        asked = page.locator(".aiQ").all_inner_texts()
        assert any("s.days" in q for q in asked) and any("s.states" in q for q in asked), asked
        assert [f.input_value() for f in page.locator(".aiQ.text input").all()] == ["s.days", "s.states"]
        page.locator("#aiApply").click()
        until(lambda: sum(1 for s in steps(page).values() if "table" in s) == 2)


def test_the_menu_beside_a_draft_does_not_spoil_it(tmp_path, browser, fake):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only 100 and over")
        ready(page)
        assert page.locator("#go").is_disabled()
        page.locator("#more").click()
        page.get_by_role("menuitem", name="Arrange").click()
        page.locator("#aiApply").click()
        until(lambda: not page.locator("#aiDraft").count())
        assert "amount >= 100" in str(steps(page))


CODE = "def run(orders):\n    return orders\n"


def test_code_which_is_not_saved_is_not_lost_at_apply(tmp_path, browser, fake, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    (tmp_path / "orders.csv").write_text(ORDERS)
    (tmp_path / "code").mkdir()
    (tmp_path / "code/kinds.py").write_text(CODE)
    job = (
        "collect:\n  orders: orders.csv\ntransform:\n"
        "  kinds: {python: code/kinds.py, from: [orders]}\n"
        "serve:\n  s.out: {from: kinds, mode: overwrite}\n"
    )
    (tmp_path / "daily.yaml").write_text(job)
    fake.say(block(
        "transform:\n  kinds: {python: code/kinds.py, from: [orders]}\n",
        "serve:\n  s.out: {from: kinds, mode: append}\n",
    ))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator("#cv .n[data-k=kinds]").click()
        area = page.locator('[data-f="pyStep:code"]')
        area.wait_for()
        area.fill(CODE + "# more\n")
        page.locator(".pyUnsaved").first.wait_for()
        talk(page)
        page.locator("select.aiScope").select_option("job")
        send(page, "Add the rows below")
        ready(page)
        # Adding rows was asked for in words: chosen already, and shown.
        page.locator(".aiQ .aiOption[aria-pressed=true]", has_text="append").wait_for()
        page.locator("#aiApply").click()
        until(lambda: not page.locator("#aiDraft").count())
        # The text is still there, and Save writes it with the job.
        assert (tmp_path / "code/kinds.py").read_text() == CODE
        page.locator("#save").click()
        until(lambda: "# more" in (tmp_path / "code/kinds.py").read_text())
        until(lambda: "mode: append" in (tmp_path / "daily.yaml").read_text())


def test_files_read_once_stay_read_once(tmp_path, browser, fake):
    (tmp_path / "in").mkdir()
    (tmp_path / "in/a.csv").write_text(ORDERS)
    job = (
        "collect:\n  orders: {path: in/*.csv, only_new: true}\ntransform:\n"
        "  paid: {from: orders, filter: \"status = 'paid'\"}\n"
        "serve:\n  s.out: {from: paid, mode: append}\n"
    )
    (tmp_path / "daily.yaml").write_text(job)
    fake.say(block(
        "transform:\n  paid: {from: orders, filter: \"status = 'paid' AND amount > 50\"}\n",
        "serve:\n  s.out: {from: paid, mode: append}\n",
    ))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Only over 50")
        ready(page)
        page.locator("#aiApply").click()
        until(lambda: not page.locator("#aiDraft").count())
        page.locator("#save").click()
        until(lambda: "amount > 50" in (tmp_path / "daily.yaml").read_text())
        text = (tmp_path / "daily.yaml").read_text()
        assert "only_new: true" in text and "in/*.csv" in text, text


def test_a_repair_with_the_keyboard_alone(tmp_path, browser, fake):
    project(tmp_path)
    fake.say(block(TRANSFORM.replace("SUM(amount)", "SUM(total_amount)"), SERVE))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator("#go").click()
        until(lambda: page.locator("#st").inner_text() == "Succeeded")
        (tmp_path / "orders.csv").write_text(ORDERS.replace("amount\n", "total_amount\n", 1))
        page.locator("#go").click()
        until(lambda: page.locator("#st").inner_text() == "Failed")
        talk(page)
        page.locator("#aiText").press("Enter")
        ready(page)
        focus = lambda: page.evaluate("() => document.activeElement.id")
        # Enter alone applies and runs nothing; the button is reached with the keyboard.
        page.locator("#aiText").focus()
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        assert page.locator("#aiDraft").count()
        for _ in range(40):
            if focus() == "aiApply":
                break
            page.keyboard.press("Shift+Tab")
        assert focus() == "aiApply"
        page.keyboard.press("Enter")
        until(lambda: not page.locator("#aiDraft").count())
        # A guessed column is not run by that press: a run is pressed for it, in
        # the result of the failed one. The repaired job is not what loaded the
        # table, so it is asked once.
        page.locator("#restartRun").press("Enter")
        page.locator("#saveRun[open]").wait_for()
        assert focus() == "cancelSaveRun"
        for _ in range(4):
            if focus() == "saveAndRun":
                break
            page.keyboard.press("Tab")
        assert focus() == "saveAndRun"
        page.keyboard.press("Enter")
        until(lambda: page.locator("#st").inner_text() == "Succeeded")
