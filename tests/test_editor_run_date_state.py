"""The run date as an unsaved edit: drafts, undo, two tabs and leaving.
Then a date column chosen on a database step, through a real run."""

from datetime import date, timedelta

import pytest

from icebrewer import i18n, storage
from editor_core import browser, editor, until  # noqa: F401  (browser is a fixture)
from test_editor_run_date import run, yesterday

JOB = """collect:
  orders: orders.csv
serve:
  shop.daily: {from: orders, mode: overwrite}
"""
EN = i18n.strings("en")
OFF = EN["rdUse"]

pytestmark = pytest.mark.usefixtures("one_day")


def on():
    """What the chip says. Read in the test: the module may be loaded the day
    before. A date turned on here counts in the time zone of the browser, which
    is that of this computer."""
    day = date.today() - timedelta(1)
    return f"{EN['rdName']} {str(day)[5:]} ({EN['rdYesterday']})"


def job(tmp_path):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(JOB)


def turn_on(page):
    page.click("#rdChip")
    page.click("#rdOn")
    page.click("#rdClose")


def save(page):
    with page.expect_response("**/save"):
        page.click("#save")
    page.locator("#save:disabled").wait_for()


def chip(page):
    return page.locator("#rdChip").inner_text().strip()


def kept(response):
    return response.url.endswith("/draft_put") and "run_date" in (
        response.request.post_data or ""
    )


def test_a_draft_keeps_the_run_date(tmp_path, browser):  # noqa: F811
    job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        assert chip(page) == OFF
        with page.expect_response(kept):
            turn_on(page)
        page.reload()
        page.locator("#rdChip", has_text=on()).wait_for()
        assert page.locator("#save").is_enabled()
        assert "run_date" not in (tmp_path / "orders.yaml").read_text()
        save(page)
        page.reload()
        page.locator("#rdChip", has_text=on()).wait_for()
        assert page.locator("#save").is_disabled()
        assert "run_date" in (tmp_path / "orders.yaml").read_text()


def test_undo_and_redo_the_run_date(tmp_path, browser):  # noqa: F811
    job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        turn_on(page)
        assert chip(page) == on()
        page.keyboard.press("Control+z")
        assert chip(page) == OFF
        assert page.locator("#save").is_disabled()
        page.keyboard.press("Control+Shift+Z")
        assert chip(page) == on()
        assert page.locator("#save").is_enabled()


def test_a_second_tab_cannot_overwrite_the_run_date(tmp_path, browser):  # noqa: F811
    job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        other = page.context.new_page()
        other.set_default_timeout(60_000)
        other.goto(page.url)
        other.locator(".n").first.wait_for()
        turn_on(page)
        save(page)
        saved = (tmp_path / "orders.yaml").read_text()
        other.bring_to_front()
        # The other tab may already have noticed the file.
        if not other.locator("#conflict[open]").count():
            turn_on(other)
            other.click("#rdChip")
            other.select_option("#rdKind", "0")
            other.click("#rdClose")
            other.click("#save")
        other.locator("#conflict[open]").wait_for()
        assert (tmp_path / "orders.yaml").read_text() == saved


def test_leaving_at_once_asks_and_keeps_the_run_date(tmp_path, browser):  # noqa: F811
    job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        asked = []

        def stay(dialog):
            asked.append(dialog.type)
            dialog.dismiss()

        page.on("dialog", stay)
        # The draft is written a moment later; closing before then must ask.
        turn_on(page)
        with page.expect_event("dialog"):
            page.close(run_before_unload=True)
        assert asked == ["beforeunload"]
        assert chip(page) == on()
        page.remove_listener("dialog", stay)
        editor_url = page.url
        page.click('a[href="/jobs"]')
        page.locator("#leave[open]").wait_for()
        page.click("#stay")
        assert chip(page) == on()
        page.click('a[href="/jobs"]')
        page.click("#keepLeave")  # "Keep draft and leave"
        page.wait_for_url("**/jobs**")
        page.goto(editor_url)
        page.locator("#rdChip", has_text=on()).wait_for()
        assert "run_date" not in (tmp_path / "orders.yaml").read_text()


# SQLite holds the rows. The product reads PostgreSQL and MySQL only, so this
# stands where the PostgreSQL driver connects. The reader and the WHERE clause
# for the day are the product's own.
SQLITE = r"""
import re, sqlite3, datetime, pg8000.native

class Connection:
    def __init__(self, **options):
        self.db = sqlite3.connect("shop.db")

    def register_in_adapter(self, *args):
        pass

    def close(self):
        self.db.close()

    def run(self, sql, **params):
        if sql.split()[0] in ("BEGIN", "SET", "ROLLBACK"):
            return []
        if sql == "SELECT pg_backend_pid()":
            return [[1]]
        if sql.startswith("FETCH "):
            count = int(sql.split()[1])
            rows = self.cursor.fetchmany(count) if count else []
            return [[i, datetime.date.fromisoformat(d)] for i, d in rows]
        sql = sql.removeprefix("DECLARE icebrewer_source NO SCROLL CURSOR FOR ")
        sql = re.sub(r"CAST\((:\w+) AS \w+\)", r"\1", sql)
        self.cursor = self.db.execute(sql, {k: str(v) for k, v in params.items()})
        self.columns = [
            {"name": c[0], "type_oid": {"id": 20, "day": 1082}[c[0]], "type_modifier": -1}
            for c in self.cursor.description
        ]
        return []

pg8000.native.Connection = Connection
"""


def test_a_date_column_chosen_on_screen_loads_only_that_day(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    pytest.importorskip("pg8000")
    import sqlite3

    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    monkeypatch.setenv(
        "ICEBREWER_CONNECTION_SHOP", "postgresql://u:p@127.0.0.1:1/shop"
    )
    chosen = date(2024, 6, 2)
    with sqlite3.connect(tmp_path / "shop.db") as db:
        db.execute("CREATE TABLE orders (id INTEGER, day DATE)")
        db.executemany(
            "INSERT INTO orders VALUES (?, ?)",
            [
                (1, "2024-06-01"),
                (2, "2024-06-02"),
                (3, "2024-06-02"),
                (4, "2024-06-03"),
                (5, str(yesterday())),
            ],
        )
    (tmp_path / "orders.yaml").write_text(
        JOB.replace("orders.csv", "{connection: shop, table: orders}")
    )
    with editor(tmp_path, browser, "en", setup=SQLITE) as page:
        turn_on(page)
        page.locator(".n[data-k=orders]").click()
        # One press opens the list, which says that it reads and then fills.
        page.click('[data-f="rdColumn"]')
        page.locator('#rdRange .sfOption[data-name="day"]').click()
        page.click("#stepFinish")
        save(page)
        assert "date_column: day" in (tmp_path / "orders.yaml").read_text()
        run(page, chosen)
        loaded = storage.catalog(tmp_path).load_table("shop.daily").scan()
        assert sorted(loaded.to_arrow()["id"].to_pylist()) == [2, 3]


@pytest.mark.parametrize("width,height", [(1440, 900), (1280, 800)])
def test_the_settings_stay_in_the_window_when_switched_on(tmp_path, browser, width, height):  # noqa: F811
    job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": width, "height": height})
        page.click("#rdChip")
        page.click("#rdOn")
        page.locator("#rdBody").wait_for()
        box = page.locator("#rdPanel").bounding_box()
        assert box["y"] >= 0 and box["y"] + box["height"] <= height, box
