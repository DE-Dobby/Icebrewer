"""A run of all jobs whose job waits to be tried again is still going, and can
be stopped: it ends at once, quietly, and nothing is tried again."""
# ruff: noqa: F811  (fixtures of another test file)

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from icebrewer import chains, i18n, jobs, project_notify, schedule, turns
from editor_core import until
from test_editor_menus import browser, editor  # noqa: F401
from test_jobs_part import good, hook, listed  # noqa: F401
from test_retry import job, rest  # noqa: F401
from test_schedule_tick import minutes, plan, root  # noqa: F401


def flaky(root, rest):
    """Job ``a`` waits an hour to be tried again; ``b`` would have its turn after."""
    path = job(root, name="a", rule="retry: {times: 3, wait: 1h}")
    path.write_text(path.read_text() + "notify: {on: [failure], to: team}\n")
    jobs.apply(root, path, validate=False)
    good(root, "b")
    rest.fail("POST", "t", 503, times=10)


def waits():
    return next((e for e in turns.look()["waiting"] if e.get("retry")), None)


def ended(root, rest, hook):
    """What a stop during the wait leaves behind."""
    assert hook.calls == []
    assert turns.look()["waiting"] == turns.look()["running"] == []
    assert listed(root)["a"]["last"]["stopped"] is True
    assert "b" not in listed(root) or not listed(root)["b"].get("last")
    assert not chains.running(root)
    cut = chains.cut(root)
    assert (cut["stopped"], cut["failed"], list(cut["never"])) == (1, 0, ["b"])
    with jobs.database(root) as db:
        assert db.execute("SELECT count(*) FROM runs WHERE job='a'").fetchone()[0] == 1


@pytest.mark.parametrize("how", ("stop", "ctrl_c"))
def test_a_run_of_all_in_a_terminal_is_stopped_while_it_waits(
    root, rest, hook, monkeypatch, how
):
    monkeypatch.setenv(project_notify.VARIABLE, hook.url)
    monkeypatch.setenv("ICEBREWER_WEBHOOK_TEAM", hook.url)
    flaky(root, rest)
    process = subprocess.Popen(
        [sys.executable, "-c", "from icebrewer import entry; entry.main()",
         "--root", str(root), "run", "--all"],
        env=dict(os.environ, PYTHONPATH=str(Path(chains.__file__).parents[1])),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    try:
        limit = time.monotonic() + 60
        while not (entry := waits()):
            assert process.poll() is None and time.monotonic() < limit
            time.sleep(0.05)
        if how == "stop":
            assert turns.act("stop", entry["id"])
        else:
            process.send_signal(signal.SIGINT)
        process.wait(timeout=20)
    finally:
        process.kill()
    ended(root, rest, hook)


def one_line(page):
    """The buttons of the row of a run of all, and its menu, stand side by side."""
    middles = page.eval_on_selector_all(
        "#items tr:has([data-night]) td.actions > :is(button, a.view)",
        "all => all.map(b => b.getBoundingClientRect())"
        ".map(r => Math.round(r.top + r.height / 2))",
    )
    assert len(middles) > 1 and len(set(middles)) == 1, middles


@pytest.mark.parametrize("lang", ("en", "ko"))
def test_the_row_of_a_run_of_all_keeps_its_buttons_on_one_line(
    root, rest, hook, monkeypatch, browser, lang
):
    monkeypatch.setenv(project_notify.VARIABLE, hook.url)
    monkeypatch.setenv("ICEBREWER_WEBHOOK_TEAM", hook.url)
    flaky(root, rest)
    # Held at its write, the job runs for as long as the page is measured.
    gate, take = threading.Event(), rest.take

    def held(method, path):
        if method == "POST" and path and path[-1] == "t":
            gate.wait(60)
        return take(method, path)

    rest.take = held
    faked = "import os\nos.environ['ICEBREWER_CATALOG'] = 'faked'\n"
    with editor(root, browser, lang, setup=faked) as page:
        base = page.url.split("/?")[0].rstrip("/")
        page.goto(base + "/jobs")
        page.on("dialog", lambda d: d.accept())
        page.locator("#memory[open] button").last.click()
        page.locator("#runAll").click()

        def widths():
            # The second is a window of 1024 whose scrollbar takes room.
            for width in (1024, 1009):
                page.set_viewport_size(dict(width=width, height=800))
                one_line(page)

        try:
            page.locator("#items tr[data-state=running] [data-night]").wait_for()
            widths()
        finally:
            gate.set()
        page.locator('#items tr[data-state=waiting] [data-line="cancel"]').wait_for()
        widths()
        # "Run first" is offered where another job stands ahead in the line.
        page.evaluate(
            """word => {
              const cancel = document.querySelector('#items [data-line=cancel]');
              const first = cancel.cloneNode();
              first.dataset.line = 'first';
              first.textContent = word;
              cancel.before(first);
            }""",
            i18n.strings(lang)["lineFirst"],
        )
        widths()
        page.locator('#items [data-line="stop"][data-night]').click()
        until(page, lambda: not waits() and not chains.running(root))
    ended(root, rest, hook)


@pytest.mark.parametrize("where", ("heading", "row", "run page"))
def test_the_pages_stop_a_run_of_all_whose_job_waits(
    root, rest, hook, monkeypatch, browser, where
):
    monkeypatch.setenv(project_notify.VARIABLE, hook.url)
    monkeypatch.setenv("ICEBREWER_WEBHOOK_TEAM", hook.url)
    flaky(root, rest)
    # The editor keeps to the local catalog unless told here.
    faked = "import os\nos.environ['ICEBREWER_CATALOG'] = 'faked'\n"
    with editor(root, browser, "en", setup=faked) as page:
        base = page.url.split("/?")[0].rstrip("/")
        page.goto(base + "/jobs")
        page.on("dialog", lambda d: d.accept())
        # The first run of this computer is asked how much memory jobs share.
        page.locator("#memory[open] button").last.click()
        page.locator("#runAll").click()
        until(page, waits)
        if where == "heading":
            page.locator("#stopAll").click()
        elif where == "row":
            page.set_viewport_size(dict(width=1024, height=800))
            # The page asks once a second: wait until it draws the wait too.
            page.locator('#items tr[data-state=waiting] [data-line="cancel"]').wait_for()
            one_line(page)
            page.locator('#items [data-line="stop"][data-night]').click()
        else:
            run_id = jobs.logs(root, "a")[0]["run_id"]
            page.goto(f"{base}/history?job=a&run={run_id}")
            page.locator("#stopRun").click()
        until(page, lambda: not waits() and not chains.running(root))
    ended(root, rest, hook)


def test_a_scheduled_run_stopped_between_jobs_is_stopped_and_not_failed(
    root, monkeypatch
):
    good(root, "a")
    plan(root, "jobs:\n  a: {every: 1h}\n")

    def stopped(*args, **options):
        monkeypatch.setattr(turns, "asked_by_hand", True)
        raise InterruptedError("Interrupted")

    schedule.tick_one(root, "job.a", now=minutes(0))  # First seen.
    monkeypatch.setattr(jobs, "run", stopped)
    with pytest.raises(InterruptedError):
        schedule.tick_one(root, "job.a", now=minutes(70))
    line = schedule.status(root, now=minutes(71))["entries"][0]
    assert line["last"]["status"] == "stopped" and not line.get("streak")
