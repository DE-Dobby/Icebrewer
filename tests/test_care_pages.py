"""The page "Table care" in a real browser, with answers which are late or lost."""

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from editor_core import browser  # noqa: F401  (a fixture)
from icebrewer import care_lock, engine, i18n
from test_care import NAME, job, load_many, rows

# The first action waits while the file "hold" is there.
HOLD = """
import time
from pathlib import Path
from icebrewer import care
def held(act):
    def run(*args):
        while Path("hold").exists():
            time.sleep(0.05)
        return act(*args)
    return run
care.ACTIONS["expire"] = held(care.ACTIONS["expire"])
"""


def serve(root, lang, port=0):
    repo = Path(__file__).resolve().parents[1]
    env = dict(
        os.environ, HOME=str(root), PYTHONPATH=str(repo), ICEBREWER_CATALOG="local"
    )
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", HOLD + "\nfrom icebrewer.cli import main; main()"]
        + ["ui", "--port", str(port), "--lang", lang],
        cwd=root,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    return proc, proc.stdout.readline().strip().rstrip("/")


@contextmanager
def site(root, browser, lang="en"):  # noqa: F811
    proc, url = serve(root, lang)
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    errors = []

    def opened(path="/care?table=" + NAME + "&tab=care"):
        page = context.new_page()
        page.set_default_timeout(60_000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url + path)
        return page

    try:
        yield opened, url, proc
        assert not errors
    finally:
        context.close()
        proc.kill()
        proc.wait(timeout=60)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    load_many(tmp_path, 6)
    return tmp_path


def words(key, lang="en", **values):
    return i18n.strings(lang)[key].format(**values)


def history(root):
    from icebrewer import care

    return [h["action"] for h in care.history(root, NAME)]


def sent(page):
    """The starts which the page asked for."""
    found = []
    page.on(
        "request",
        lambda r: r.url.endswith("/care_start") and found.append(r.post_data_json),
    )
    return found


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_double_click_tidies_once(root, browser, lang):  # noqa: F811
    before = rows(root)
    with site(root, browser, lang) as (opened, url, _):
        page = opened("/care?view=tidy")
        page.locator(f"tr[data-table='{NAME}'] a.primary").click()
        starts = sent(page)
        page.locator("#allAtOnce").dblclick()
        page.locator("#outcome").wait_for()
        assert page.locator("#outcome").inner_text() == words(
            "careFinished", lang, rows="6"
        )
        assert len(starts) == 1
        # A reload shows the same result, and leaving it the table as it is now.
        page.reload()
        page.locator("#outcome").wait_for()
        page.locator("#again").click()
        page.locator("tr[data-part]").first.wait_for()
        assert page.locator("button[data-act]").count() == 0
        assert page.locator("#allAtOnce").is_disabled()
    assert rows(root) == before
    assert history(root) == ["compact"]


def test_reload_and_a_second_tab_follow_the_action(root, browser):  # noqa: F811
    before = rows(root)
    (root / "hold").touch()
    with site(root, browser) as (opened, url, _):
        page = opened()
        page.locator("#allAtOnce").click()
        page.locator("button[data-act=stop]").wait_for()
        page.reload()
        page.locator("button[data-act=stop]").wait_for()
        other = opened()
        other.locator("button[data-act=stop]").wait_for()
        assert other.locator("#allAtOnce").count() == 0
        (root / "hold").unlink()
        page.locator("#outcome").wait_for()
        other.locator("#outcome").wait_for()
    assert rows(root) == before
    assert history(root) == ["compact"]


def test_stop(root, browser):  # noqa: F811
    before = rows(root)
    (root / "hold").touch()
    with site(root, browser) as (opened, url, _):
        page = opened()
        page.locator("#allAtOnce").click()
        with page.expect_response("**/care_stop"):
            page.locator("button[data-act=stop]").click()
        (root / "hold").unlink()
        page.locator("#notice:not(:empty)").wait_for()
        assert page.locator("#notice").inner_text() == words("careStopped")
        page.locator("button[data-act=compact]").wait_for()
    assert rows(root) == before
    assert history(root) == []


def test_an_answer_which_is_lost_shows_what_happened(root, browser):  # noqa: F811
    before = rows(root)
    with site(root, browser) as (opened, url, _):
        page = opened()

        def lose(route):
            route.fetch()  # The server has it, the page never hears.
            route.abort()

        page.route("**/care_start", lose)
        page.locator("#allAtOnce").click()
        page.locator("#outcome").wait_for()
        assert page.locator("#error").inner_text() == ""
    assert rows(root) == before
    assert history(root) == ["compact"]


def test_a_start_which_never_arrives_is_said(root, browser):  # noqa: F811
    with site(root, browser) as (opened, url, _):
        page = opened()
        page.route("**/care_start", lambda route: route.abort())
        page.locator("#allAtOnce").click()
        page.locator("#error:not(:empty)").wait_for()
        page.locator("#allAtOnce:enabled").wait_for()
        assert page.locator("#outcome").count() == 0
    assert history(root) == []


def test_a_server_killed_in_the_middle(root, browser):  # noqa: F811
    before = rows(root)
    (root / "hold").touch()
    with site(root, browser) as (opened, url, proc):
        page = opened()
        page.locator("#allAtOnce").click()
        page.locator("button[data-act=stop]").wait_for()
        proc.kill()
        proc.wait(timeout=60)
        page.locator("#error:not(:empty)").wait_for()
        (root / "hold").unlink()
        again, _url = serve(root, "en", int(url.rsplit(":", 1)[1]))
        try:
            page.locator("#notice:not(:empty)").wait_for()
            assert page.locator("#notice").inner_text() == words("careLost")
            page.locator("button[data-act=compact]").wait_for()
        finally:
            again.kill()
            again.wait(timeout=60)
    assert rows(root) == before


def test_a_running_load_is_said_and_nothing_goes(root, browser):  # noqa: F811
    with site(root, browser) as (opened, url, _):
        page = opened()
        page.locator("#allAtOnce").wait_for()
        with care_lock.named("orders"), care_lock.writing(root, [NAME]):
            page.locator("#allAtOnce").click()
            page.locator("#notice:not(:empty)").wait_for()
        assert page.locator("#notice").inner_text() == words("careBusy", job="orders")
    assert history(root) == []


def test_a_table_another_tool_writes_has_no_button(root, browser):  # noqa: F811
    from test_care import table

    table(root).append(table(root).scan().to_arrow().slice(0, 1))
    with site(root, browser) as (opened, url, _):
        page = opened()
        page.locator("#refused").wait_for()
        assert page.locator("#refused").inner_text() == words("careForeign")
        assert page.locator("main button").count() == 0


def test_every_answer_passes_the_server(root):
    """The server reworks the job lists of its answers: none of these is one."""
    from urllib.request import Request, urlopen

    proc, url = serve(root, "en")
    try:
        (root / "orders.yaml").write_text(
            "collect:\n  a: {path: 'data/*.csv'}\nserve:\n  shop.orders:\n"
            "    from: a\n    mode: append\n"
        )
        from icebrewer import jobs

        jobs.apply(root, root / "orders.yaml")
        for action in ("care_list", "care_table", "care_stop"):
            request = Request(
                f"{url}/{action}",
                json.dumps({"table": NAME}).encode(),
                {"Origin": url, "Content-Type": "application/json"},
            )
            with urlopen(request, timeout=30) as answer:
                got = json.load(answer)
            assert "error" not in got
            if action == "care_table":
                assert got["writers"] == ["orders"]
    finally:
        proc.kill()
        proc.wait(timeout=60)


@pytest.mark.parametrize("width", [1200, 1920, 720])
def test_each_name_of_the_list_opens_its_own_table(root, browser, width):  # noqa: F811
    names = [NAME, "shop.weekly", "shop.zones"]
    for name in names[1:]:
        engine.execute(job(table=name), root, "run-" + name)
    with site(root, browser) as (opened, _, _):
        page = opened("/care")
        page.set_viewport_size({"width": width, "height": 800})
        for name in names:
            page.locator(f"#items tr[data-table='{name}'] th a").click(timeout=60_000)
            page.wait_for_url("**/care?table=" + name)
            page.go_back()
            page.locator("#items tr[data-table]").nth(2).wait_for()


@pytest.mark.parametrize(
    "path,lost",
    [("/care?table=" + NAME, "**/table_tree"), ("/connections", "**/connections")],
)
def test_the_server_is_no_longer_called_silent_once_it_answers(root, browser, path, lost):  # noqa: F811
    said = i18n.strings("en")["serverDown"]
    with site(root, browser) as (opened, _, _):
        page = opened("/care")
        page.route(lost, lambda route: route.abort() if route.request.method == "POST" else route.continue_())
        page.goto(page.url.split("/care")[0] + path)
        page.get_by_text(said).first.wait_for()
        page.unroute(lost)
        page.get_by_text(said).first.wait_for(state="hidden", timeout=60_000)
        if lost == "**/table_tree":
            page.locator(".tree li a").first.wait_for()
