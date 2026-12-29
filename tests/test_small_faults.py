"""A table page, the language of answers, and a folder which is not there."""
# ruff: noqa: F811

import json
import subprocess
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import pytest

from editor_core import browser  # noqa: F401  (a fixture)
from icebrewer import day_history, history_remote, i18n, jobs
from test_table_page import define, site

LONG = "demo.orders_of_every_region_and_every_channel_since_the_very_first_day_of_the_shop_kept_for_ever_and_a_day"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    define(
        tmp_path,
        "long",
        "collect: {o: orders.csv}\nserve:\n  " + LONG + ": {from: o, mode: overwrite}\n",
        {"orders.csv": "order_id,amount\n1234567,7654321\n"},
    )
    jobs.run(tmp_path, "long")
    return tmp_path


@contextmanager
def table(root, browser, lang="en"):
    with site(root, browser, lang) as opened:
        page = opened("/care?table=" + LONG)
        page.set_viewport_size({"width": 1440, "height": 900})
        page.locator("#data tbody tr").first.wait_for()
        yield page


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("width", [1440, 1024])
def test_a_long_name_leaves_the_buttons_on_the_first_line(root, browser, lang, width):
    with table(root, browser, lang) as page:
        page.set_viewport_size({"width": width, "height": 900})
        title, state, button = (
            page.locator(s).bounding_box() for s in ("#pageTitle", "#tableState", "#loadNow"))
        assert abs(title["y"] - button["y"]) < 40
        # The state stands directly behind the name, which is cut off before it.
        words = page.locator("#pageTitle + p").evaluate("""e => {
            const range = document.createRange(); range.selectNodeContents(e);
            return range.getBoundingClientRect().right }""")
        end = max(title["x"] + title["width"], words)
        assert 0 <= state["x"] - end <= 16


def test_numbers_of_the_first_rows_are_marked_as_in_results(root, browser):
    from playwright.sync_api import expect

    with table(root, browser) as page:
        expect(page.locator("#data tbody td").nth(1).locator(".grp")).to_have_count(2)
        # Not those which name a thing.
        expect(page.locator("#data tbody td").nth(0).locator(".grp")).to_have_count(0)
        assert page.locator("#data .grp").first.evaluate(
            "e => getComputedStyle(e, '::before').content") == '","'


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_sentence_of_a_silent_server_goes_when_it_answers_again(root, browser, lang):
    from playwright.sync_api import expect

    with table(root, browser, lang) as page:
        page.route("**/*", lambda route: route.abort())
        page.click("#loadNow")
        expect(page.locator(".loadSaid")).to_have_text(i18n.strings(lang)["serverDown"])
        page.unroute("**/*")
        expect(page.locator(".loadSaid")).to_have_count(0, timeout=15000)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_care_tab_says_what_its_count_of_snapshots_counts(root, browser, lang):
    from playwright.sync_api import expect

    words = {"en": "unpublished too", "ko": "게시 안 된 것 포함"}[lang]
    with table(root, browser, lang) as page:
        page.goto(page.url + "&tab=care")
        expect(page.locator("main")).to_contain_text(words)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_an_answer_which_cannot_be_read_is_said_in_words(root, browser, lang):
    from playwright.sync_api import expect

    with table(root, browser, lang) as page:
        page.route("**/care_table", lambda route: route.fulfill(status=500, body="boom"))
        page.reload()
        expect(page.locator("#error")).to_have_text(i18n.strings(lang)["answerUnreadable"])


def test_the_answers_are_in_the_language_of_the_page(root, browser):
    with site(root, browser, "en") as opened:
        page = opened("/jobs")
        with page.expect_request("**/list") as asked:
            pass
        assert asked.value.headers["x-icebrewer-lang"] == "en"
        # Another tab has since chosen Korean: the cookie says so.
        asking = urllib.request.Request(
            page.url, headers={"Cookie": "lang=ko", "X-Icebrewer-Lang": "en"})
        assert 'lang="en"' in urllib.request.urlopen(asking).read().decode()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_page_of_connections_is_named_as_the_rail_names_it(root, browser, lang):
    t = i18n.strings(lang)
    with site(root, browser, lang) as opened:
        page = opened("/connections")
        assert page.title().startswith(t["connectionsTab"] + " ·")
        assert page.locator("h1.outside").inner_text() == t["connectionsTab"]


def test_a_folder_which_is_not_there_is_not_connected(tmp_path):
    with pytest.raises(ValueError, match="no such folder"):
        history_remote.connect(tmp_path, str(tmp_path / "nowhere"))
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "there")], check=True)
    assert history_remote.connect(tmp_path, str(tmp_path / "there"))["remote"]
    assert json.dumps(i18n.strings("ko")["changesNoFolder"])


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_folder_without_git_is_said_to_be_one_at_once(tmp_path, lang):
    (tmp_path / "plain").mkdir()
    with pytest.raises(ValueError) as said:
        history_remote.connect(tmp_path, str(tmp_path / "plain"))
    assert str(said.value) == i18n.strings("en")["changesNotRepository"]
    assert "git init --bare" in i18n.strings(lang)["changesNotRepository"]
    # A working repository is as good as a bare one.
    subprocess.run(["git", "init", "-q", str(tmp_path / "plain")], check=True)
    assert history_remote.connect(tmp_path, str(tmp_path / "plain"))["remote"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_long_name_is_not_squeezed_into_one_word(root, browser, lang):
    with table(root, browser, lang) as page:
        page.set_viewport_size({"width": 1024, "height": 900})
        title, loaded = page.locator("#pageTitle"), page.locator("#pageTitle + p")
        lines = "e => Math.round(e.clientHeight / parseFloat(getComputedStyle(e).lineHeight))"
        assert title.evaluate(lines) == 2 and loaded.evaluate(lines) <= 2
        assert loaded.get_attribute("title") == loaded.inner_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_run_date_of_a_snapshot_stays_on_one_line(tmp_path, browser, monkeypatch, lang):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    define(tmp_path, "daily", "run_date: {days_ago: 1}\ncollect: {o: orders.csv}\nserve:\n  demo.o: {from: o, mode: overwrite}\n",
           {"orders.csv": "order_id,amount\n1,2\n"})
    jobs.run(tmp_path, "daily", date="2026-12-28")
    with site(tmp_path, browser, lang) as opened:
        page = opened("/care?table=demo.o")
        page.set_viewport_size({"width": 1280, "height": 900})
        page.locator("#snapshots tbody tr").first.wait_for()
        # A narrow card, as beside the care of the overview.
        page.add_style_tag(content=".snapshots { width: 340px }")
        day = page.locator("#snapshots tbody td", has_text="2026-12-28")
        assert day.evaluate("""e => {
            const range = document.createRange(); range.selectNodeContents(e);
            return range.getClientRects().length }""") == 1


def test_the_state_of_a_table_stands_behind_a_short_name(root, browser):
    define(root, "short", "collect: {o: orders.csv}\nserve:\n  demo.o: {from: o, mode: overwrite}\n", {})
    jobs.run(root, "short")
    with site(root, browser) as opened:
        page = opened("/care?table=demo.o")
        page.set_viewport_size({"width": 1440, "height": 900})
        state = page.locator("#tableState").bounding_box()
        end = page.evaluate("""() => Math.max(...['#pageTitle', '#pageTitle + p'].map(s => {
            const range = document.createRange(); range.selectNodeContents(document.querySelector(s));
            return range.getBoundingClientRect().right }))""")
        assert 0 <= state["x"] - end <= 16


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_list_counts_snapshots_as_the_page_of_the_table_does(tmp_path, browser, monkeypatch, lang):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    define(tmp_path, "twice", "collect: {o: orders.csv}\nserve:\n  demo.o: {from: o, mode: overwrite}\n",
           {"orders.csv": "order_id,amount\n1,2\n"})
    # Each overwrite after the first stores one snapshot which is not published.
    jobs.run(tmp_path, "twice")
    (tmp_path / "orders.csv").write_text("order_id,amount\n1,3\n")
    jobs.run(tmp_path, "twice")
    with site(tmp_path, browser, lang) as opened:
        page = opened("/care?table=demo.o")
        tab = page.locator('.tabs a[data-tab="snapshots"]')
        page.locator("#snapshots tbody tr").first.wait_for()
        count = tab.inner_text().split()[-1]
        page = opened("/care")
        assert page.locator('tr[data-table="demo.o"] td').nth(2).inner_text().rstrip("개") == count


def test_the_python_step_has_its_drawing_on_a_table_page(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    define(tmp_path, "py", """collect: {o: orders.csv}
transform:
  p: {python: p.py, from: o}
serve:
  demo.o: {from: p, mode: overwrite}
""", {"orders.csv": "order_id,amount\n1,2\n", "p.py": "def run(o):\n    return o\n"})
    kinds = [step["kind"] for step in day_history.graph((tmp_path / "py.yaml").read_text())]
    drawings = (Path(day_history.__file__).parent / "stations.svg").read_text()
    assert all(f'id="kind-{kind}"' in drawings for kind in kinds), kinds
