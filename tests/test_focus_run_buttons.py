"""A run button keeps the keyboard's place while its run goes, on every page."""

import pytest

from icebrewer import budget, chains, jobs
from editor_core import until
from test_editor_menus import browser, editor  # noqa: F401  (fixture)
from test_editor_run import JOB

FOCUSED = "document.activeElement && document.activeElement.id"


def pressed(page, button, then=None):
    """Press with the keyboard, see the run through, and ask where the focus is."""
    page.locator(f"{button}:enabled").focus()
    with page.expect_response(lambda r: r.url.rsplit("/", 1)[-1] in ("run", "start", "resume_run", "resume_all")):
        page.keyboard.press("Enter")
    then = then or button
    # A button may be switched off a second time, once its run has started.
    page.wait_for_timeout(2000)
    until(page, lambda: page.locator(f"{then}:enabled").count() and page.evaluate(FOCUSED) == then[1:])


def test_run_load_now_and_resume_keep_the_focus(tmp_path, browser, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ICEBREWER_SHARED", str(tmp_path / "line"))
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    (tmp_path / "line").mkdir(mode=0o700)
    budget.choose("custom", 4 << 30, 1)  # or the pages ask about memory
    (tmp_path / "orders.yaml").write_text(JOB)
    data = tmp_path / "orders.csv"
    data.write_text("id\n1\n")
    with editor(tmp_path, browser, "en") as page:
        base = page.url.split("/?")[0].rstrip("/")
        pressed(page, "#go")
        # A run which fails puts "Start over" in the place of "Run".
        data.write_text("id\n1\n1\n")
        pressed(page, "#go", "#resumeRun")

        jobs.apply(tmp_path, tmp_path / "orders.yaml")
        with pytest.raises(Exception):
            jobs.run(tmp_path, "orders")
        failed = jobs.logs(tmp_path, "orders")[0]["run_id"]
        page.goto(f"{base}/history?job=orders&run={failed}")
        pressed(page, "#resumeRun")

        chains.run_all(tmp_path)
        with jobs.database(tmp_path) as db:
            night = chains.read_night(db)["run_id"]
        page.goto(f"{base}/history?job=orders&run={night}")
        pressed(page, "#resumeNight")

        data.write_text("id\n1\n")
        jobs.run(tmp_path, "orders")
        page.goto(f"{base}/care?table=qa.out")
        pressed(page, "#loadNow")
