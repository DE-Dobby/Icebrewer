"""A step which collects and finds nothing new, after a run which succeeded."""

# ruff: noqa: F811

import re

import pytest
from editor_core import browser, editor  # noqa: F401

CODE = """import pyarrow as pa

from icebrewer import Position


def collect(position=None):
    if position:
        return
    yield pa.table({"n": pa.array([1, 2], pa.int64())})
    yield Position(2)
"""
JOB = """collect:
  numbers: {python: code/numbers.py}
serve:
  raw.numbers: {from: numbers, mode: append}
"""


@pytest.mark.parametrize("lang, said", [("en", "Nothing new"), ("ko", "새로 온 것 없음")])
def test_it_is_said_on_the_cards_and_on_the_run_page(tmp_path, browser, lang, said):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "code").mkdir()
    (tmp_path / "code/numbers.py").write_text(CODE)
    (tmp_path / "orders.yaml").write_text(JOB)
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        base = page.url.split("?")[0].rstrip("/")
        page.locator("#go").click()
        # The code is trusted from the first run on. The request which is answered
        # with this question starts nothing, so it is the rows which are waited for.
        page.locator("dialog[open] .bt.p").click(timeout=60_000)
        # A run is its own process, which takes long on a busy computer.
        rows = re.compile("2 rows" if lang == "en" else "2행")
        expect(page.get_by_role("button", name=rows).first).to_be_visible(timeout=60_000)
        expect(page.locator("#go")).to_be_enabled(timeout=60_000)
        page.locator("#go").click()
        expect(page.get_by_text(said).first).to_be_visible(timeout=60_000)
        assert page.get_by_text("Not started" if lang == "en" else "시작 안 함").count() == 0
        # What the tables hold is not said to be nothing.
        assert not page.get_by_text("0 rows" if lang == "en" else "0행", exact=True).count()
        page.goto(base + "/history")
        page.locator("table tbody tr").first.click()
        run = page.locator("#collectRun")
        expect(run.locator('.colTarget[data-table="raw.numbers"]')).to_contain_text(said)
