"""A new table whose name another job loads is said in the step before anything
is written, and the step goes on once the person takes the existing table."""
# ruff: noqa: F811


from editor_core import add_step, browser, editor  # noqa: F401

from icebrewer import engine
from icebrewer.pipeline import compile_graph, parse

OTHER = """name: daily
collect:
  orders: orders.csv
serve:
  sales.daily: {from: orders, mode: overwrite}
"""


def test_a_taken_name_is_said_until_the_existing_table_is_chosen(tmp_path, browser):
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n")
    (tmp_path / "daily.yaml").write_text(OTHER)
    engine.execute(compile_graph(parse(OTHER)), tmp_path, catalog_root=tmp_path)
    with editor(tmp_path, browser, "en") as page:
        add_step(page, "load")
        page.fill("#newSchema", "sales")
        page.fill("#newName", "daily")
        page.locator("#tableTaken", has_text="daily").wait_for()
        page.click("#switchExisting")
        page.locator("#tableTaken").wait_for(state="detached")


def test_a_new_name_which_cannot_be_checked_does_not_run(tmp_path, browser):
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n")
    (tmp_path / "orders.yaml").write_text("name: daily\ncollect:\n  orders: orders.csv\n")
    with editor(tmp_path, browser, "en") as page:
        add_step(page, "load", "orders")
        page.fill("#newSchema", "sales")
        page.fill("#newName", "daily")
        page.route("**/owners", lambda route: route.fulfill(body='{"error": "no"}'))
        page.click("#go")
        page.get_by_text("Not run: could not check").first.wait_for()
