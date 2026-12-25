"""What undo compares: drawing a step must not change it."""

import pytest

from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, chosen, click_line, drafts, editor, frames, keys, open_step, page_job, redraw, undo,
)

KINDS = "file db ice split embed filt cols union join agg dd sql chk load".split()
JOB = """collect:
  orders: orders.csv
  docs: {path: "*.txt"}
  remote: {connection: sales, table: public.orders}
  old: {table: shop.old}
transform:
  pieces: {from: docs, split: 100}
  vectors: {from: pieces, embed: text}
  paid: {from: orders, filter: order_id > 0}
  tidy: {from: paid, columns: {twice: {sql: order_id * 2}}}
  both: {union: [orders, tidy], missing: null}
  joined: {join: [orders, tidy], by: order_id}
  totals: {from: joined, group_by: order_id, metrics: {n: count(*)}}
  one: {from: totals, dedupe: order_id}
  written: {from: one, sql: SELECT * FROM one}
serve:
  qa.out:
    from: written
    mode: overwrite
    check: {min_rows: 1}
"""


def files(tmp_path):
    (tmp_path / "orders.csv").write_text("order_id,day\n1,2026-01-01\n")
    (tmp_path / "a.txt").write_text("hello")


# What each new step holds, apart from its place and what it follows. A panel
# which fills in a value as it is drawn would add to this.
NEW = {
    "file": {"type": "file", "name": "File"},
    "db": {"type": "database", "name": "Database"},
    "ice": {"type": "iceberg", "name": "Iceberg"},
    "split": {"type": "split", "name": "Split text",
              "split": 500, "overlap": 1, "cite": True},
    "embed": {"type": "embed", "name": "Embed text",
              "embed": "text", "model": "accurate"},
    "filt": {"type": "filter", "name": "Filter"},
    "cols": {"type": "tidy", "name": "Tidy columns", "columns": {}},
    "union": {"type": "union", "name": "Union", "fill_missing": False},
    "join": {"type": "join", "name": "Join", "how": "inner"},
    "agg": {"type": "aggregate", "name": "Aggregate",
            "group_by": "", "metrics": "total: count(*)"},
    "dd": {"type": "dedupe", "name": "Remove duplicates"},
    "sql": {"type": "sql", "name": "SQL"},
    "chk": {"type": "check"},
    "load": {"type": "load", "mode": "overwrite"},
}


@pytest.mark.parametrize("parent", [None, "orders"])
def test_drawing_a_new_step_changes_nothing(tmp_path, browser, parent):  # noqa: F811
    files(tmp_path)
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "serve:\n  qa.out: {from: orders, mode: overwrite}\n"
    )
    changed = []
    with editor(tmp_path, browser, "en") as page:
        for kind in KINDS:
            # A check stands only in front of a table, so it follows a source.
            source = None if kind in ("file", "db", "ice") else parent
            start = page_job(page)
            if not source:
                # From its band, with no step chosen to follow.
                click_line(page, 0)
                assert chosen(page) is None
            key = add_step(page, kind, source, between=True)
            frames(page)
            added = page_job(page)
            made = [v for k, v in added["steps"].items() if k not in start["steps"]]
            # With no step chosen it goes into the only line, except a source
            # or a table, which stand at an end of one.
            into = source or (None if kind in ("file", "db", "ice", "load") else "orders")
            expected = NEW[kind] | {"inputs": [into] if into else []}
            if kind == "sql":
                expected["query"] = f"SELECT * FROM {into}"
            held = [{k: v for k, v in s.items() if k not in ("x", "y")} for s in made]
            redraw(page)
            drawn = page_job(page)
            # Drawing left no edit of its own: one undo takes the step away.
            undo(page)
            if held != [expected] or drawn != added or page_job(page) != start \
                    or key in keys(page):
                changed.append((kind, held))
    assert changed == []


def test_drawing_a_job_from_a_file_changes_nothing(tmp_path, browser):  # noqa: F811
    files(tmp_path)
    (tmp_path / "orders.yaml").write_text(JOB)
    changed = []
    with editor(tmp_path, browser, "en") as page:
        opened = page_job(page)
        for key in keys(page):
            open_step(page, key, leave=True)
            redraw(page)
            if page_job(page) != opened:
                changed.append(key)
        assert changed == []
        page.locator("#saveState.clean").wait_for()
        assert not drafts(tmp_path)
        # Nothing to undo either.
        undo(page)
        assert page_job(page) == opened
        page.locator("#saveState.clean").wait_for()


@pytest.mark.parametrize("parent", [None, "a"])
def test_undo_and_redo_of_a_new_tidy_step(tmp_path, browser, parent):  # noqa: F811
    (tmp_path / "orders.csv").write_text("order_id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\n"
        "serve:\n  qa.out: {from: a, mode: overwrite}\n"
    )

    with editor(tmp_path, browser, "en") as page:
        start = page_job(page)
        if parent:
            page.click(f".n[data-k={parent}]")
        else:
            click_line(page, 0)
            assert chosen(page) is None
        page.locator(".lb").nth(1).click()
        page.click("[role=menu] [data-t=cols]")
        tidy = page.locator(".n[data-k=tidy]")
        tidy.wait_for()
        added = page_job(page)
        page.click("#del")
        tidy.wait_for(state="detached")
        undo(page)
        tidy.wait_for()
        undo(page, redo=True)
        tidy.wait_for(state="detached")
        undo(page)
        undo(page)
        tidy.wait_for(state="detached")
        assert page_job(page) == start
        undo(page, redo=True)
        assert page_job(page) == added


def test_undo_of_a_table_name_keeps_the_step_open(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.csv").write_text("order_id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\n"
        "serve:\n  qa.out: {from: a, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        add_step(page, "db")
        table = page.locator('#ins [data-c="1"]')
        for name in ("public.orders", "public.items"):
            table.fill(name)
            table.blur()
        for redo, name in (
            (False, "orders"),
            (False, "database"),
            (True, "orders"),
            (True, "items"),
        ):
            undo(page, redo=redo)
            assert chosen(page) == name
            expected = "" if name == "database" else "public." + name
            assert table.input_value() == expected
        assert page.locator("#nm").input_value() == "items"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_undo_takes_away_the_tidy_step_whose_settings_are_open(tmp_path, browser, lang):  # noqa: F811
    files(tmp_path)
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "serve:\n  qa.out: {from: orders, mode: overwrite}\n"
    )
    errors = []
    with editor(tmp_path, browser, lang) as page:
        page.on("pageerror", lambda e: errors.append(str(e)))
        key = add_step(page, "cols", "orders", between=True)
        open_step(page, key)
        page.locator("#tidy").wait_for()
        undo(page)
        frames(page)
        assert key not in keys(page)
    assert errors == []
