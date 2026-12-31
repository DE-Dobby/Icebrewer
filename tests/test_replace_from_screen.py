"""A collect step which replaces from a value on, set up by the screens."""

import json
import subprocess
import sys
from urllib.parse import urljoin

import yaml
from editor_core import idle, until
from test_editor_menus import browser, editor  # noqa: F401

from icebrewer import storage

def icebrewer(root, *args, ok=True):
    done = subprocess.run(
        [sys.executable, "-c", "from icebrewer.entry import main; main()", *args,
         "--root", str(root), "--json"],
        cwd=root, capture_output=True, text=True, timeout=240,
    )
    assert (done.returncode == 0) is ok, done.stdout + done.stderr
    return json.loads(done.stdout)


CODE = """import pyarrow as pa
from icebrewer import Position, ReplaceFrom


def collect(position=None):
    top = position or 0
    if top < 3:
        start = max(top - 1, 0)
        yield ReplaceFrom(start)
        yield pa.table({"height": range(start, 3), "name": ["x"] * (3 - start)})
        yield Position(3)
"""


def new_step(page, code):
    page.goto(urljoin(page.url, "/?file=new.yaml&new"))
    page.locator('#lbs [data-kind="collect"]').click()
    page.locator('[data-f="pyStep:size"]').click()
    page.locator('[data-f="pyStep:enable"]').click()
    page.locator('[data-f="pyStep:code"]').fill(code)
    page.wait_for_timeout(1000)


def rows(tmp_path, name):
    return storage.catalog(tmp_path).load_table(name).scan().to_arrow()


def add_table(page, name):
    page.locator(".codeBack").click()
    page.locator('#lbs [data-kind="load"]').click()
    page.locator('#tableStep [data-kind="existing"]').click()
    page.locator('#ins [data-c="0"]').first.fill(name)
    page.keyboard.press("Tab")


def test_the_result_stands_and_its_button_sets_the_mode(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        new_step(page, CODE)
        add_table(page, "demo.blocks")
        expect(page.locator('[data-load="append"]')).to_be_checked()
        page.locator(".n.code, .n").first.click()
        page.locator('[data-f="pyStep:size"]').click()
        page.locator('[data-f="pyStep:run"]').click()
        page.wait_for_timeout(2500)
        allow = page.locator('[data-f="pyStep:allow"], [data-f="pyStep:allowFailed"]')
        if allow.count():
            allow.first.click()
            page.wait_for_timeout(1000)
            page.locator('[data-f="pyStep:run"]').click()
        expect(page.locator(".colNeeds")).to_be_visible()
        expect(page.locator(".sqlTable th").first).to_contain_text("height")
        page.screenshot(path="/tmp/ibai/from-notice.png")
        page.locator('[data-f="colStep:setMode"]').click()
        expect(page.locator(".colNeeds")).to_have_count(0)
        page.locator(".codeBack").click()
        page.locator(".n").last.click()
        expect(page.locator('[data-load="replace_from"]')).to_be_checked()
        expect(page.locator("#tsFrom")).to_have_value("height")
        expect(page.locator('[data-load="overwrite"]')).to_be_disabled()
        page.locator("#tsFrom").scroll_into_view_if_needed()
        page.screenshot(path="/tmp/ibai/from-panel.png")
        page.locator("#tsMaxBack").evaluate("e => e.closest('details').open = true")
        page.locator("#tsMaxBack").fill("5")
        page.locator("#go").click()
        until(page, lambda: storage.catalog(tmp_path).table_exists("demo.blocks"))
        idle(page)
        assert rows(tmp_path, "demo.blocks")["height"].to_pylist() == [0, 1, 2]
        page.screenshot(path="/tmp/ibai/from-ran.png")
        load = yaml.safe_load((tmp_path / "new.yaml").read_text())["serve"]["demo.blocks"]
        assert (load["mode"], load["column"], load["max_back"]) == ("replace_from", "height", 5)


def test_a_new_table_after_a_try_starts_in_the_mode(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        new_step(page, CODE)
        page.locator('[data-f="pyStep:run"]').click()
        page.wait_for_timeout(2500)
        allow = page.locator('[data-f="pyStep:allow"], [data-f="pyStep:allowFailed"]')
        if allow.count():
            allow.first.click()
            page.wait_for_timeout(1000)
            page.locator('[data-f="pyStep:run"]').click()
        expect(page.locator(".colNeeds")).to_be_visible()
        add_table(page, "demo.blocks")
        expect(page.locator('[data-load="replace_from"]')).to_be_checked()
        expect(page.locator("#tsFrom")).to_have_value("height")
        page.screenshot(path="/tmp/ibai/from-preset.png")


def test_a_run_stays_strict_where_a_preview_shows_the_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    root = tmp_path / "project"
    (root / "code").mkdir(parents=True)
    (root / "code" / "new.py").write_text(CODE)
    (root / "job.yaml").write_text(
        "collect:\n  new: {python: code/new.py}\n"
        "serve:\n  demo.blocks: {from: new, mode: append}\n"
    )
    said = icebrewer(root, "verify", "job.yaml")
    assert "uses replace_from" not in json.dumps(said)
    refused = icebrewer(root, "run", "job.yaml", ok=False)
    assert "no table of" in json.dumps(refused)
    assert not storage.catalog(root).table_exists("demo.blocks")


HAND = """name: hand
collect:
  new:
    python: code/new.py
    time_limit: 90
serve:
  demo.blocks:
    from: new
    mode: replace_from
    column: height
    max_back: 2d
retry: {times: 3, wait: 30s}
"""


def test_what_was_written_by_hand_stays_after_a_save(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "new.py").write_text(CODE)
    (tmp_path / "hand.yaml").write_text(HAND)
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=hand.yaml"))
        page.locator(".n").last.click()
        expect(page.locator('[data-load="replace_from"]')).to_be_checked()
        page.locator("#tsMaxBack").fill("12h")
        page.locator("#save").click()
        until(page, lambda: "12h" in (tmp_path / "hand.yaml").read_text())
        saved = yaml.safe_load((tmp_path / "hand.yaml").read_text())
        assert saved["retry"] == {"times": 3, "wait": "30s"}
        assert saved["collect"]["new"]["time_limit"] == 90
        assert saved["serve"]["demo.blocks"] == {
            "from": "new", "mode": "replace_from", "column": "height", "max_back": "12h",
        }
