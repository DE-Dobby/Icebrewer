"""A step which reads a collect step with several tables says which one it takes."""

# ruff: noqa: F811

import yaml
from editor_core import browser, editor, steps  # noqa: F401

CODE = """import pyarrow as pa


def collect():
    yield "blocks", pa.table({"id": pa.array([1], pa.int64())})
    yield "txs", pa.table({"id": pa.array([1, 2], pa.int64())})
"""
JOB = """collect:
  chain: {python: code/c.py, tables: [blocks, txs]}
transform:
  big: {from: chain.blocks, filter: id > 0}
serve:
  a.blocks: {from: big, mode: overwrite}
"""


def test_the_table_is_chosen_and_no_run_starts_without_it(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "code").mkdir()
    (tmp_path / "code/c.py").write_text(CODE)
    (tmp_path / "orders.yaml").write_text(JOB)
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        chip = page.locator("#sv .takes")
        expect(chip).to_have_text("blocks")
        # The only table which nothing reads yet is taken, and the line says it.
        page.locator('#cv [data-k="chain"]').click()
        page.keyboard.press("Escape")
        page.locator('#cv [data-k="big"]').click()
        expect(page.locator("#takenTable")).to_have_value("blocks")
        page.locator("#takenTable").select_option("")
        expect(chip).to_have_text("Choose a table")
        expect(chip).to_have_class("tools takes none")
        page.locator("#save").click()
        page.wait_for_timeout(500)
        assert yaml.safe_load((tmp_path / "orders.yaml").read_text()) == yaml.safe_load(JOB)
        chip.focus()
        page.keyboard.press("Enter")
        expect(page.locator("#takenTable")).to_be_focused()
        # Two steps may take the same table where that is said.
        page.locator("#takenTable").select_option("txs")
        expect(chip).to_have_text("txs")
        page.locator("#save").click()
        page.wait_for_timeout(3000)
        saved = yaml.safe_load((tmp_path / "orders.yaml").read_text())
        assert saved["transform"]["big"]["from"] == "chain.txs"
