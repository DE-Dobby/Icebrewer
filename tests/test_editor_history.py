"""What undo compares: drawing a step must not change it."""

import pytest

from test_editor_menus import browser, editor  # noqa: F401  (fixture)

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


def settle(page):
    page.evaluate("draw()")
    page.wait_for_load_state("networkidle")
    # A second draw shows what the answers to the first one brought.
    page.evaluate("draw()")
    page.wait_for_load_state("networkidle")


def show(page, key):
    page.evaluate("key => { sel = key; es = null; tab = 'cfg' }", key)
    settle(page)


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
            source = None if kind in ("file", "db", "ice") else parent
            before = page.evaluate(
                """([kind, parent]) => {
                  add(kind, 300, 200, parent, true);
                  positionRows();
                  return configuration();
                }""",
                [kind, source],
            )
            settle(page)
            after = page.evaluate("configuration()")
            if after != before:
                changed.append(kind)
    assert changed == []


def test_drawing_a_job_from_a_file_changes_nothing(tmp_path, browser):  # noqa: F811
    files(tmp_path)
    (tmp_path / "orders.yaml").write_text(JOB)
    changed = []
    with editor(tmp_path, browser, "en") as page:
        for key in page.evaluate("Object.keys(N)"):
            before = page.evaluate("configuration()")
            show(page, key)
            if page.evaluate("configuration()") != before:
                changed.append(key)
        assert changed == []
        assert page.evaluate("previousEdits.length") == 0
        assert not page.evaluate("dirty()")


@pytest.mark.parametrize("parent", [None, "a"])
def test_undo_and_redo_of_a_new_tidy_step(tmp_path, browser, parent):  # noqa: F811
    (tmp_path / "orders.csv").write_text("order_id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\n"
        "serve:\n  qa.out: {from: a, mode: overwrite}\n"
    )

    def press(page, keys):
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press(keys)

    with editor(tmp_path, browser, "en") as page:
        start = page.evaluate("configuration()")
        page.evaluate("parent => { sel = parent; draw() }", parent)
        page.locator(".lb").nth(1).click()
        page.click("[role=menu] [data-t=cols]")
        added = page.evaluate("configuration()")
        page.click("#del")
        page.wait_for_function("() => !N.tidy")
        press(page, "ControlOrMeta+z")
        page.wait_for_function("() => N.tidy")
        press(page, "ControlOrMeta+Shift+z")
        page.wait_for_function("() => !N.tidy")
        press(page, "ControlOrMeta+z")
        press(page, "ControlOrMeta+z")
        page.wait_for_function("() => !N.tidy")
        assert page.evaluate("configuration()") == start
        press(page, "ControlOrMeta+Shift+z")
        assert page.evaluate("configuration()") == added


def test_undo_of_a_table_name_keeps_the_step_open(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.csv").write_text("order_id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\n"
        "serve:\n  qa.out: {from: a, mode: overwrite}\n"
    )

    def press(page, keys):
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press(keys)

    with editor(tmp_path, browser, "en") as page:
        page.locator(".lb").nth(0).click()
        page.click("[role=menu] [data-t=db]")
        table = page.locator('#ins [data-c="1"]')
        for name in ("public.orders", "public.items"):
            table.fill(name)
            page.evaluate("document.activeElement.blur()")
        for keys, name in (
            ("ControlOrMeta+z", "orders"),
            ("ControlOrMeta+z", "database"),
            ("ControlOrMeta+Shift+z", "orders"),
            ("ControlOrMeta+Shift+z", "items"),
        ):
            press(page, keys)
            assert page.evaluate("sel") == name
            expected = "" if name == "database" else "public." + name
            assert table.input_value() == expected
        assert page.locator("#nm").input_value() == "items"
