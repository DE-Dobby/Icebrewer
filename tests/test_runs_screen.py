"""What the run screens say of a collect step's runs: rows written again, rounds
which are left, and a run with nothing new."""

# ruff: noqa: F811

import subprocess
import sys
from urllib.parse import urljoin

from editor_core import until
from test_editor_menus import browser, editor  # noqa: F401

from icebrewer import storage

# Two rounds only, so that rounds are left.
FEW = "import icebrewer.collect\nicebrewer.collect.ROUNDS = 2\n"

CODE = """import pyarrow as pa
from icebrewer import Position, ReplaceFrom


def collect(position=None):
    top = position or 0
    yield ReplaceFrom(max(top - 1, 0))
    yield pa.table({"height": [max(top - 1, 0), top]})
    yield Position(top + 1, more=True)
"""

JOB = """collect:
  feed: {python: code/feed.py}
serve:
  demo.blocks: {from: feed, mode: replace_from, column: height}
"""


def test_the_runs_say_what_was_written_again_and_that_rounds_are_left(
    tmp_path, browser, monkeypatch
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "feed.py").write_text(CODE)
    (tmp_path / "feed.yaml").write_text(JOB)
    with editor(tmp_path, browser, "en", setup=FEW) as page:
        for _ in range(2):
            subprocess.run(
                [sys.executable, "-c", FEW + "from icebrewer.entry import main; main()",
                 "run", "feed.yaml", "--root", str(tmp_path)],
                cwd=tmp_path, check=True, timeout=240,
            )
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/history"))
        page.screenshot(path="/tmp/ibai/runs-list.png")
        written = page.get_by_text("Put in again 1 · New 2")
        written.wait_for()
        page.get_by_role("link", name="feed").first.click()
        page.locator("#moreLeft").wait_for()
        page.screenshot(path="/tmp/ibai/runs-one.png")


OTHER = """import pyarrow as pa
from icebrewer import Position


def collect(node, position=None):
    top = position or 0
    yield pa.table({"height": [top]})
    yield Position(top + 1)
"""


def test_a_source_which_changed_is_read_on_from_the_screen(tmp_path, browser, monkeypatch):
    from playwright.sync_api import expect

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    monkeypatch.setenv("ICEBREWER_CONNECTION_NODE", "http://127.0.0.1:9/a")
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "feed.py").write_text(OTHER)
    (tmp_path / "feed.yaml").write_text(
        "collect:\n  feed: {python: code/feed.py, connections: [node]}\n"
        "serve:\n  demo.blocks: {from: feed, mode: append}\n"
    )
    subprocess.run(
        [sys.executable, "-c", "from icebrewer.entry import main; main()",
         "run", "feed.yaml", "--root", str(tmp_path)],
        cwd=tmp_path, check=True, timeout=240,
    )
    monkeypatch.setenv("ICEBREWER_CONNECTION_NODE", "http://localhost:9/a")
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=feed.yaml"))
        page.locator("#cv .n").first.click()
        button = page.locator('[data-f="colStep:same"]')
        button.wait_for()
        button.click()
        expect(page.locator(".colAsk")).to_contain_text("같은 데이터일 때만")
        page.screenshot(path="/tmp/ibai/same.png")
        page.locator('[data-f="colStep:sameYes"]').click()
        # The screen asks about the code first, and goes on with the same choice.
        page.get_by_role("button", name="코드를 읽었고, 켜기").click()
        page.wait_for_timeout(6000)
        page.screenshot(path="/tmp/ibai/same-after.png")
        until(
            page,
            lambda: len(storage.catalog(tmp_path).load_table("demo.blocks").scan().to_arrow()) == 2,
        )
        expect(button).to_have_count(0)
