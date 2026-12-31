"""What the editor says and does about files, databases and code."""

from editor_core import add_step, browser, editor, open_step, saved, until  # noqa: F401

import pytest

from icebrewer import i18n

FILES = """collect:
  sales: {path: sales.csv, only_new: true}
serve:
  shop.sales: {from: sales, mode: append}
"""
ROWS = "id,item\n1,cup\n2,candle\n"

# A stand-in for PostgreSQL in the server: none runs where the tests do.
FAKE_DATABASE = """
import os
os.environ["ICEBREWER_CONNECTION_SHOP_DB"] = "postgresql://reader:pw@localhost/shop"
os.environ["ICEBREWER_CONNECTION_SHOP_KEY"] = "sample-only-key"
import pg8000.native

class Fake:
    def __init__(self, **options):
        self._usock, self.columns, self.left = None, [], 2
    def register_in_adapter(self, *args):
        pass
    def close(self):
        pass
    def run(self, sql, **params):
        sql = sql.lstrip()
        if sql.startswith("SELECT n.nspname"):
            return [("public", "orders", "r", 1248000, 2), ("public", "items", "r", 40, 2)]
        if sql.startswith("SELECT a.attname"):
            return [("order_id", "bigint", "int8", True),
                    ("updated_at", "timestamp without time zone", "timestamp", False)]
        if sql.startswith("SELECT pg_backend_pid"):
            return [[1]]
        if sql.startswith("FETCH 0"):
            self.columns = [{"name": "order_id", "type_oid": 20},
                            {"name": "updated_at", "type_oid": 1114}]
            return []
        if sql.startswith("FETCH"):
            from datetime import datetime
            count, self.left = self.left, 0
            return [[i, datetime(2026, 12, 1)] for i in range(count)]
        return []

pg8000.native.Connection = Fake
"""


def new_job(page):
    page.goto(page.url.split("?")[0] + "?file=refunds.yaml&new")
    page.locator("#lbs [data-kind]").first.wait_for()


def test_a_new_code_step_leaves_the_file_of_another_job_alone(tmp_path, browser):  # noqa: F811
    (tmp_path / "code").mkdir()
    for name in ("collect.py", "refunds_collect.py"):
        (tmp_path / "code" / name).write_text("# another job's\n", encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        new_job(page)
        page.locator('#lbs [data-kind="collect"]').click()
        field = page.locator('#ins [data-c="0"]')
        field.wait_for()
        assert field.input_value() == "code/refunds_collect_2.py"
        assert "another job" not in page.locator("#ins").inner_text()


def test_the_database_step_and_its_form(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    with editor(tmp_path, browser, "en", setup=FAKE_DATABASE) as page:
        new_job(page)
        page.locator('#lbs [data-kind="db"]').click()
        choices = page.locator('#ins select[data-c="0"] option')
        choices.nth(1).wait_for(state="attached")
        listed = choices.all_inner_texts()
        assert "shop_db" in listed and "shop_key" not in listed
        page.locator('#ins select[data-c="0"]').select_option("+")
        page.locator("#ins #manual").click()
        # The form reads as one column, as its style says.
        wide = [page.locator(f"#ins #{name}").bounding_box() for name in ("host", "user")]
        assert wide[0]["width"] > 250 and wide[0]["x"] == wide[1]["x"]
        page.locator("#ins #cancel").click()
        page.locator('#ins select[data-c="0"]').select_option("shop_db")
        page.click("#dbFindOpen")
        page.locator('[data-f="dbFind:check:public.items"]').check()
        page.locator('[data-f="dbFind:check:public.orders"]').check()
        page.locator('[data-f="dbFind:new"]').click()
        take = page.locator('[data-f="dbFind:take"]')
        assert take.inner_text() == t["dbFindTake"].format(n=2)
        take.click()
        page.locator('#lbs [data-kind="db"]').wait_for()
        until(page, lambda: page.locator("#cv .n").count() == 2)
        assert page.locator('#ins [data-c="1"]').input_value() == "public.items"


def test_a_changed_file_says_why_in_place_of_no_new_files(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    (tmp_path / "orders.yaml").write_text(FILES, encoding="utf-8")
    (tmp_path / "sales.csv").write_text(ROWS, encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        for _ in range(2):
            page.click("#go")
            page.wait_for_timeout(500)
            until(page, lambda: page.locator("#go").is_enabled())
        until(page, lambda: t["noNewFiles"] in page.locator("#notice").inner_text())
        (tmp_path / "sales.csv").write_text(ROWS + "3,mug\n", encoding="utf-8")
        page.click("#go")
        page.locator("#alert", has_text="sales.csv").wait_for()
        assert t["noNewFiles"] not in page.locator("body").inner_text()
        assert t["nothingNewRead"] not in page.locator("body").inner_text()
        assert page.locator("#notice").inner_text() == t["runNotStarted"]


@pytest.mark.parametrize("press", ["#go", "#verify"])
def test_the_highlighted_header_line_is_read_before_the_step_is_finished(tmp_path, browser, press):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(FILES, encoding="utf-8")
    (tmp_path / "sales.csv").write_text("December sales\n\nid,item\n1,cup\n", encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "sales")
        page.locator(".hdLines [data-line='3'][aria-pressed=true]").wait_for()
        page.click(press)
        if press == "#go":
            until(page, lambda: "header: [id, item]" in (tmp_path / "orders.yaml").read_text(encoding="utf-8"))
        else:
            page.get_by_role("dialog").get_by_text("cup", exact=True).first.wait_for()


def test_a_new_job_is_saved_with_the_highlighted_header_line(tmp_path, browser):  # noqa: F811
    (tmp_path / "sales.csv").write_text("December sales\n\nid,item\n1,cup\n", encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        new_job(page)
        page.locator('#lbs [data-kind="file"]').click()
        page.locator('#ins [data-c="0"]').fill("sales.csv")
        page.locator('#ins [data-c="0"]').press("Tab")
        page.locator(".hdLines [data-line='3'][aria-pressed=true]").wait_for()
        page.click("#save")
        written = tmp_path / "refunds.yaml"
        until(page, written.exists)
        assert "header: [id, item]" in written.read_text(encoding="utf-8")


def test_code_without_a_position_says_it_reads_from_the_start(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    (tmp_path / "code").mkdir()
    (tmp_path / "code/all.py").write_text(
        "def collect():\n    return\n    yield\n", encoding="utf-8"
    )
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  c: {python: code/all.py}\nserve:\n  qa.c: {from: c, mode: overwrite}\n",
        encoding="utf-8",
    )
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "c")
        page.locator("#ins", has_text=t["posEvery"]).wait_for()
        assert t["posFirst"] not in page.locator("#ins").inner_text()
        # No other job uses the file, so none is named, the open one least of all.
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(500)
        assert page.locator(".pyUsers").count() == 0
        (tmp_path / "refunds.yaml").write_text(
            "collect:\n  c: {python: code/all.py}\nserve:\n  qa.r: {from: c, mode: overwrite}\n",
            encoding="utf-8",
        )
        page.reload()
        open_step(page, "c")
        page.locator(".pyUsers").wait_for()
        assert page.locator(".pyUsers").inner_text() == t["pyUsers"].format(jobs="refunds")


# The same stand-in with more tables than one answer holds; it writes down each
# list which is asked for.
MANY = FAKE_DATABASE + """
ALL = [("public", "orders_%04d" % i, "r", 1248000 if i == 1 else 40, 2) for i in range(1, 251)]
plain = Fake.run

def run(self, sql, **params):
    if sql.lstrip().startswith("SELECT n.nspname"):
        with open(os.path.join(os.path.dirname(__file__), "asked"), "a") as out:
            out.write(params["wanted"] + "\\n")
        return [x for x in ALL if params["wanted"] in "public." + x[1]][:201]
    return plain(self, sql, **params)

Fake.run = run
"""

SET_UP = """collect:
  src: {connection: shop_db, table: public.orders_0002}
serve:
  a.find: {from: src, mode: overwrite}
"""


def test_a_search_in_a_long_list_asks_once(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(SET_UP, encoding="utf-8")
    with editor(tmp_path, browser, "en", setup=MANY) as page:
        open_step(page, "src")
        page.click("#dbFindOpen")
        page.locator('[data-f="dbFind:check:public.orders_0001"]').wait_for()
        page.fill('[data-f="dbFind:search"]', "orders_001")
        page.wait_for_timeout(2500)
        asked = (tmp_path / ".patched/asked").read_text().splitlines()
        assert asked == ["", "orders_001"]


def test_ticked_tables_leave_a_set_step_alone_and_a_big_one_is_said(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(SET_UP, encoding="utf-8")
    with editor(tmp_path, browser, "en", setup=MANY) as page:
        open_step(page, "src")
        page.click("#dbFindOpen")
        page.locator('[data-f="dbFind:check:public.orders_0001"]').check()
        # A column which tells when a row changed is proposed.
        new = page.locator('[data-f="dbFind:new"][aria-pressed=true]')
        new.wait_for()
        assert "updated_at" in new.inner_text()
        assert "1,248,000" in page.locator(".dbFindBig").inner_text()
        limit = page.locator('[data-f="dbFind:limit:public.orders_0001"]')
        assert int(limit.input_value()) > 1248000
        limit.fill("2000000")
        page.click('[data-f="dbFind:take"]')
        until(page, lambda: page.locator("#cv .n.co").count() == 2)
        page.click("#save")
        until(page, lambda: "orders_0001" in (tmp_path / "orders.yaml").read_text(encoding="utf-8"))
        text = (tmp_path / "orders.yaml").read_text(encoding="utf-8")
        assert "public.orders_0002" in text and "public.orders_0001" in text
        assert "row_limit: 2000000" in text and "incremental: updated_at" in text
        assert page.locator(".dbFind").count() == 0


def test_the_finder_closes_by_its_cross(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(SET_UP, encoding="utf-8")
    with editor(tmp_path, browser, "en", setup=MANY) as page:
        open_step(page, "src")
        page.click("#dbFindOpen")
        page.click('[data-f="dbFind:close"]')
        assert page.locator(".dbFind").count() == 0


def test_two_tabs_get_two_code_files(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "en") as page:
        base = page.url.split("?")[0]
        other = page.context.new_page()
        for tab, job in ((page, "stock-api"), (other, "stock_api")):
            tab.goto(f"{base}?file={job}.yaml&new")
            tab.locator("#lbs [data-kind]").first.wait_for()
        names = []
        for tab in (page, other):
            tab.locator('#lbs [data-kind="collect"]').click()
            field = tab.locator('#ins [data-c="0"]')
            until(tab, lambda: field.count() and field.input_value().startswith("code/"))
            tab.wait_for_timeout(1000)
            names.append(field.input_value())
        assert names == ["code/stock_api_collect.py", "code/stock_api_collect_2.py"]


def test_a_highlighted_header_of_a_saved_job_can_be_saved(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(FILES, encoding="utf-8")
    (tmp_path / "sales.csv").write_text("December sales\n\nid,item\n1,cup\n", encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "sales")
        page.locator(".hdLines [data-line='3'][aria-pressed=true]").wait_for()
        page.locator("#save:enabled").click()
        until(page, lambda: "header: [" in (tmp_path / "orders.yaml").read_text(encoding="utf-8"))
        assert "header: [id, item]" in (tmp_path / "orders.yaml").read_text(encoding="utf-8")


def test_a_table_of_changed_rows_is_matched_by_a_key(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "en", setup=MANY) as page:
        new_job(page)
        page.locator('#lbs [data-kind="db"]').click()
        page.locator('#ins select[data-c="0"] option').nth(1).wait_for(state="attached")
        page.locator('#ins select[data-c="0"]').select_option("shop_db")
        page.click("#dbFindOpen")
        page.locator('[data-f="dbFind:check:public.orders_0003"]').check()
        page.click('[data-f="dbFind:take"]')
        page.locator(".dbFind").wait_for(state="detached")
        add_step(page, "load", source=page.locator("#cv .n.co").last.get_attribute("data-k"))
        by_key = page.locator("#ins label", has_text=i18n.strings("en")["upsert"])
        by_key.last.wait_for()
        assert by_key.last.locator("input[type=radio]").is_checked()


# A table with no column which tells of changes, and searches which take a while.
PEOPLE = MANY + """
ALL.insert(0, ("public", "people", "r", 3, 2))
last = []
before = Fake.run

def run(self, sql, **params):
    import time
    text = sql.lstrip()
    if text.startswith("SELECT n.nspname") and params["wanted"]:
        time.sleep(1.5)
    if text.startswith("SELECT a.attname"):
        last[:] = [params["name"]]
        if params["name"] == "people":
            return [("id", "bigint", "int8", True), ("name", "text", "text", False)]
    if last == ["people"] and text.startswith("FETCH"):
        if text.startswith("FETCH 0"):
            self.columns = [{"name": "id", "type_oid": 20}, {"name": "name", "type_oid": 25}]
            return []
        count, self.left = self.left, 0
        return [[i, "kim"] for i in range(count)]
    return before(self, sql, **params)

Fake.run = run
"""


def test_an_id_key_is_offered_as_new_rows_only_and_not_chosen(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    (tmp_path / "orders.yaml").write_text(SET_UP, encoding="utf-8")
    with editor(tmp_path, browser, "en", setup=PEOPLE) as page:
        open_step(page, "src")
        page.click("#dbFindOpen")
        page.locator('[data-f="dbFind:check:public.people"]').check()
        new = page.locator('[data-f="dbFind:new"]')
        new.wait_for()
        assert new.get_attribute("aria-pressed") == "false"
        assert new.inner_text() == t["dbFindNewRows"] + " · id"
        assert t["dbFindNewNote"] in page.locator(".dbFind").inner_text()
        page.click('[data-f="dbFind:take"]')
        page.click("#save")
        until(page, lambda: "public.people" in (tmp_path / "orders.yaml").read_text())
        assert "incremental" not in (tmp_path / "orders.yaml").read_text()


def people_with(*columns):
    """PEOPLE, whose table has these columns: a name and a type."""
    rows = [(name, shown, shown.split()[0], name == "id") for name, shown in columns]
    seen = [{"name": name, "type_oid": {"int8": 20, "timestamp": 1114}[shown]} for name, shown in columns]
    text = PEOPLE.replace('return [("id", "bigint", "int8", True), ("name", "text", "text", False)]', f"return {rows!r}")
    text = text.replace('[{"name": "id", "type_oid": 20}, {"name": "name", "type_oid": 25}]', repr(seen))
    # No rows: only the columns matter here.
    return text.replace('return [[i, "kim"] for i in range(count)]', "return []")


TIME = "timestamp"


@pytest.mark.parametrize("columns, column, chosen", [
    # A time of another change stands before the time of the row.
    ([("password_changed_at", TIME), ("updated_at", TIME)], "updated_at", True),
    ([("password_changed_at", TIME)], "id", False),
    # Two such names: the person chooses, and the name is in the choice.
    ([("modified_at", TIME), ("updated_at", TIME)], "modified_at", False),
    # The name says it, not the type: a time written as a number.
    ([("updated_at", "int8")], "updated_at", True),
])
def test_only_one_time_of_change_is_chosen_for_the_person(tmp_path, browser, columns, column, chosen):  # noqa: F811
    t = i18n.strings("en")
    (tmp_path / "orders.yaml").write_text(SET_UP, encoding="utf-8")
    setup = people_with(("id", "int8"), *columns)
    with editor(tmp_path, browser, "en", setup=setup) as page:
        open_step(page, "src")
        page.click("#dbFindOpen")
        page.locator('[data-f="dbFind:check:public.people"]').check()
        new = page.locator('[data-f="dbFind:new"]')
        new.wait_for()
        words = t["dbFindNewRows" if column == "id" else "chgSwitch"]
        assert new.inner_text() == f"{words} · {column}"
        assert new.get_attribute("aria-pressed") == str(chosen).lower()
        page.click('[data-f="dbFind:take"]')
        page.locator(".dbFind").wait_for(state="detached")
        if chosen:
            open_step(page, page.locator("#cv .n.co").last.get_attribute("data-k"))
            assert t["chgSwitch"] in page.locator(".incBox").inner_text()
            assert not page.locator("#incOnlyNew").count()
        page.click("#save")
        until(page, lambda: "public.people" in (tmp_path / "orders.yaml").read_text())
        saved_text = (tmp_path / "orders.yaml").read_text()
        assert (f"incremental: {column}" in saved_text) == chosen
        assert ("incremental" in saved_text) == chosen


def test_no_table_found_is_not_said_before_the_search_answers(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    (tmp_path / "orders.yaml").write_text(SET_UP, encoding="utf-8")
    with editor(tmp_path, browser, "en", setup=PEOPLE) as page:
        open_step(page, "src")
        page.click("#dbFindOpen")
        page.locator('[data-f="dbFind:check:public.people"]').wait_for()
        # Beyond the first 200.
        page.fill('[data-f="dbFind:search"]', "orders_0249")
        for _ in range(8):
            assert t["dbFindNone"] not in page.locator(".dbFind").inner_text()
            page.wait_for_timeout(150)
        page.locator('[data-f="dbFind:check:public.orders_0249"]').wait_for()


READS_ALL = """import pyarrow as pa


def collect():
    yield pa.table({"n": [1]})
"""


def test_a_table_after_code_without_a_position_is_replaced(tmp_path, browser):  # noqa: F811
    (tmp_path / "code").mkdir()
    (tmp_path / "code/all.py").write_text(READS_ALL, encoding="utf-8")
    (tmp_path / "orders.yaml").write_text("collect:\n  c: {python: code/all.py}\n", encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        # The code was not opened: the table reads what it takes.
        add_step(page, "load", source="c")
        choice = page.locator("#ins label", has_text=i18n.strings("en")["tbOverwrite"]).last
        choice.wait_for()
        until(page, lambda: choice.locator("input[type=radio]").is_checked())


def test_save_waits_for_the_name_of_a_new_code_file(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "en") as page:
        held = []
        page.route(
            "**/python",
            lambda route: held.append(route)
            if '"op":"name"' in (route.request.post_data or "")
            else route.continue_(),
        )
        new_job(page)
        page.locator('#lbs [data-kind="collect"]').click()
        until(page, lambda: held)
        page.click("#save")
        page.wait_for_timeout(1000)
        assert not (tmp_path / "refunds.yaml").exists()
        held.pop().continue_()
        until(page, (tmp_path / "refunds.yaml").exists)
        assert "code/refunds_collect.py" in (tmp_path / "refunds.yaml").read_text()
        assert (tmp_path / "code/refunds_collect.py").exists()


def test_the_chosen_way_of_loading_follows_the_code_as_it_changes(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        new_job(page)
        page.locator('#lbs [data-kind="collect"]').click()
        area = page.locator('[data-f="pyStep:code"]')
        # The code a new step starts with remembers a position.
        until(page, lambda: area.count() and "Position(" in area.input_value())
        source = page.locator("#cv .n.co").get_attribute("data-k")
        add_step(page, "load", source=source)
        append = page.locator("#ins label", has_text=t["tbAppendOnly"]).last
        append.wait_for()
        assert append.locator("input[type=radio]").is_checked()
        open_step(page, source)
        if not area.is_visible():
            page.locator('[data-f="pyStep:size"]').first.click()
        area.fill(READS_ALL)
        page.wait_for_timeout(1500)
        page.locator(".sqlBig .codeBack").click()
        open_step(page, page.locator("#cv .n").last.get_attribute("data-k"))
        replace = page.locator("#ins label", has_text=t["tbOverwrite"]).last
        replace.wait_for()
        assert replace.locator("input[type=radio]").is_checked()
