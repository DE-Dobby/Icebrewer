"""The servers which the browser tests start end with their test."""

import subprocess
from contextlib import closing, nullcontext

import pytest

pytest.importorskip("playwright")

from editor_core import browser, editor, until  # noqa: E402,F401


class Gone:
    """A browser which has ended: it opens no page, and closes none."""

    def __init__(self, at):
        self.at = at

    def new_context(self, **_options):
        if self.at == "open":
            raise RuntimeError("Browser has been closed")
        return self

    def new_page(self):
        raise RuntimeError("Browser has been closed")

    def close(self):
        raise RuntimeError("Browser has been closed")


@pytest.mark.parametrize("at", ["open", "page"])
def test_no_server_stays_where_the_browser_is_gone(tmp_path, monkeypatch, at):
    started, popen = [], subprocess.Popen

    def kept(*args, **kwargs):
        started.append(popen(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(subprocess, "Popen", kept)
    try:
        with pytest.raises(RuntimeError, match="closed"):
            with editor(tmp_path, Gone(at), "en"):
                pass
        assert [server.poll() is not None for server in started] == [True]
    finally:
        for server in started:
            server.kill()
            server.wait()


# Some tests open a browser of their own and close it after the page.
@pytest.mark.parametrize("own", [False, True], ids=["shared", "own"])
def test_a_request_still_held_does_not_fail_the_next_test(tmp_path, browser, own):  # noqa: F811
    slow = """
import time
from icebrewer import server
original = server.project_listing
def late(*args, **kwargs):
    time.sleep(2)
    return original(*args, **kwargs)
server.project_listing = late
"""
    held = []

    def answer(route):
        held.append(route)
        route.fulfill(json=route.fetch().json())

    other = browser.browser_type.launch() if own else None
    with closing(other) if other else nullcontext():
        with editor(tmp_path, other or browser, "en", slow) as page:
            page.route("**/list", answer)
            page.goto(page.url.split("?")[0].removesuffix("jobs") + "jobs")
            until(page, lambda: held)
    # The next test opens its page: the error of the closed one must not come here.
    browser.new_context().close()
