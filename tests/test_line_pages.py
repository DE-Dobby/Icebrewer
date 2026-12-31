"""The line and the choice of the memory, as the pages show them."""

import json
import subprocess
import sys
from contextlib import contextmanager

import psutil
import pytest
from editor_core import LANGS, browser, editor, open_step, until  # noqa: F401  (a fixture)

from icebrewer import budget, i18n, jobs, storage, turns

GIB = 1 << 30
# A job runs until its file is there.
HELD = """
import time
from pathlib import Path
from icebrewer import engine, turns
# Whatever else runs on this computer.
turns.spare = lambda: 64 << 30
transform = engine.transform
def held(step, inputs, *args, **kwargs):
    name = next(iter(inputs))
    Path(name + ".going").touch()
    while not Path(name + ".go").exists():
        time.sleep(.05)
        engine.memory.check()
    return transform(step, inputs, *args, **kwargs)
engine.transform = held
"""
# Only a run is held, and not what counts for the page.
APART = HELD.replace(
    "    name = next",
    "    if turns.active.get() is None:\n"
    "        return transform(step, inputs, *args, **kwargs)\n    name = next",
)


@pytest.fixture
def project(tmp_path, monkeypatch):
    line = tmp_path / "line"
    line.mkdir(mode=0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(line))
    for name in ("orders", "stock", "users"):
        (tmp_path / f"{name}.csv").write_text("id\n1\n2\n")
        (tmp_path / f"{name}.yaml").write_text(
            f"name: Load {name}\ncollect:\n  {name}: {name}.csv\n"
            f"transform:\n  valid_{name}: {{from: {name}, filter: id > 0}}\n"
            f"serve:\n  shop.{name}: {{from: valid_{name}, mode: append}}\n"
        )
        jobs.apply(tmp_path, tmp_path / f"{name}.yaml")
    budget.choose("custom", 4 * GIB, 1)
    return tmp_path


def rows(root, name):
    cat = storage.catalog(root)
    table = "shop." + name
    return cat.load_table(table).scan().count() if cat.table_exists(table) else None


def in_line(state):
    """The jobs which run or wait. A page gets a few seconds to follow this, and
    not the time which a busy computer takes to start their processes."""
    return [e["job"] for e in turns.look()[state]]


def ended(root, name):
    """How the last run of a job ended, once no process runs a job any more."""
    if in_line("running") or in_line("waiting") or children(root):
        return None
    runs = jobs.logs(root, name)
    return runs[0]["status"] if runs else None


@pytest.mark.parametrize("lang", LANGS)
def test_the_list_shows_the_line(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(project, browser, lang, HELD) as page:
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        row = lambda name: page.locator(f'tr[data-id="{name}"]')  # noqa: E731
        expect(page.locator("tr.part")).to_have_count(0)  # Nothing to group.
        row("orders").locator(".run").first.click()
        until(page, lambda: any(e["stoppable"] for e in turns.look()["running"]), 60)
        expect(row("orders").locator('[data-line="stop"]')).to_be_visible()
        for name in ("stock", "users"):
            row(name).locator(".run").first.click()
            # It says at once where the job is.
            expect(row(name)).to_have_attribute("data-state", "waiting", timeout=2000)
            until(page, lambda: name in in_line("waiting"), 60)
            expect(row(name).locator('[data-line="cancel"]')).to_be_visible()
        place = t["linePlace"].format(place=1)
        expect(row("stock").locator(".result")).to_contain_text(place)
        expect(row("stock")).to_contain_text(t["lineAfter"].format(job="Load orders"))
        expect(row("users")).to_contain_text(t["lineNext"].format(job="Load stock"))
        # The rows stay where they are for a moment after a press.
        expect(page.locator("tr.part")).to_have_count(2)
        # The cells beside a part's name are plain cells of the table, not bars.
        assert set(page.locator("tr.part td").evaluate_all(
            "cells => cells.map(c => getComputedStyle(c).display + ' ' + getComputedStyle(c).paddingTop)"
        )) <= {"table-cell 0px", "none 0px"}
        parts = [e.get_attribute("data-part") for e in page.locator("tr.part").all()]
        assert parts == ["running", "waiting"]
        # What a screen reader says of the buttons names the job.
        first = page.get_by_role(
            "button", name=t["lineFirstOf"].format(job="Load users"), exact=True
        )
        first.focus()
        page.keyboard.press("Enter")
        until(page, lambda: in_line("waiting") == ["users", "stock"], 60)
        expect(row("users").locator(".result")).to_contain_text(place)
        expect(row("stock")).to_contain_text(t["lineNext"].format(job="Load users"))
        page.get_by_role(
            "button", name=t["lineCancelOf"].format(job="Load stock"), exact=True
        ).click()
        # Its process leaves the line once it has started.
        until(page, lambda: in_line("waiting") == ["users"], 60)
        expect(row("stock")).not_to_have_attribute("data-state", "waiting")
        (project / "orders.go").touch()
        (project / "users.go").touch()
        for name in ("orders", "users"):
            until(page, lambda: ended(project, name) == "success", 60)
            expect(row(name).locator(".result")).to_contain_text(t["success"])
    assert (rows(project, "orders"), rows(project, "users")) == (2, 2)
    assert rows(project, "stock") is None and not jobs.logs(project, "stock")


@pytest.mark.parametrize("lang", LANGS)
def test_the_editor_shows_its_place_and_goes_on(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(project, browser, lang, HELD) as page:
        url = page.url.split("?")[0]
        # A run of a terminal is in the same line.
        with terminal(project, "run", "stock") as other:
            page.goto(url + "?job=orders")
            page.wait_for_selector(".n")
            until_there(page, project / "stock.going")
            page.click("#go")
            until(page, lambda: in_line("waiting") == ["orders"], 60)
            line = page.locator("#line")
            place = t["linePlace"].format(place=1)
            expect(line).to_contain_text(place, timeout=2000)
            expect(line).to_contain_text(t["lineAfter"].format(job="Load stock"))
            # The job can be looked at and changed meanwhile.
            page.click("#verify")
            expect(page.locator("#report")).to_be_visible()
            expect(page.locator("#report")).to_contain_text("orders", timeout=60_000)
            expect(page.locator("#loadNow")).to_be_disabled()  # It waits already.
            page.keyboard.press("Escape")
            page.click("#lineCancel")
            until(page, lambda: not in_line("waiting"), 60)
            expect(line).to_be_hidden()
            expect(page.locator("#go")).to_be_enabled()
            assert not jobs.logs(project, "orders") and rows(project, "orders") is None
            page.click("#go")
            until(page, lambda: in_line("waiting") == ["orders"], 60)
            expect(line).to_contain_text(place)
            (project / "stock.go").touch()
            assert other.wait(30) == 0
        expect(line).to_have_class("runs", timeout=60_000)
        expect(page.locator("#st")).to_contain_text(t["running"])
        page.locator("#lineEdit").click(timeout=60_000)
        page.click(".n[data-k=valid_orders]")
        expect(page.locator("#ins")).to_be_visible()
        # A run which is stopped leaves the table as it was.
        page.click("#lineStop")
        expect(line).to_be_hidden(timeout=60_000)
        assert rows(project, "orders") is None
        (project / "orders.go").touch()


@pytest.mark.parametrize("lang", LANGS)
def test_two_jobs_of_the_pages_run_together(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    budget.choose("custom", 4 * GIB, 2)
    with editor(project, browser, lang, HELD) as page:
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        for name in ("orders", "stock"):
            page.locator(f'tr[data-id="{name}"] .run').first.click()
        for _ in range(400):
            if all((project / f"{n}.going").exists() for n in ("orders", "stock")):
                break
            page.wait_for_timeout(50)
        assert len(turns.look()["running"]) == 2
        expect(page.locator('tr[data-state="running"]')).to_have_count(2)
        for name in ("orders", "stock"):
            (project / f"{name}.go").touch()
        expect(page.locator('tr[data-state="success"]')).to_have_count(2, timeout=60_000)


@pytest.mark.parametrize("lang", LANGS)
def test_the_memory_is_asked_for_until_it_is_chosen(
    project, browser, lang, monkeypatch, tmp_path  # noqa: F811
):
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    folder = tmp_path / "unchosen"
    folder.mkdir(mode=0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(folder))
    with jobs.database(project) as db, db:
        db.execute(
            "INSERT INTO runs(job,run_id,started,status,duration,steps,sources,memory)"
            " VALUES ('orders','a','2026-01-01T00:00:00+00:00','success',1,'{}','{}',?)",
            (json.dumps(dict(peak_bytes=GIB, limit_bytes=GIB)),),
        )
    with editor(project, browser, lang) as page:
        page.set_viewport_size({"width": 390, "height": 700})
        dialog = page.get_by_role("dialog", name=t["memAsk"])
        expect(dialog).to_be_visible()
        light = dialog.locator("input[value=light]")
        expect(light).to_be_checked()
        expect(light).to_be_focused()
        expect(dialog).to_contain_text(t["memFits"].format(size="1GB"))
        assert dialog.evaluate("e=>e.scrollWidth<=e.clientWidth")
        dialog.locator("input[value=light]").press("ArrowUp")
        dialog.locator("#memoryValue").select_option(str(GIB))
        dialog.locator("#memoryJobs").select_option("2")
        expect(dialog).to_contain_text(t["memTogether"].format(jobs=2))
        page.click("#saveMemory")
        expect(dialog).to_be_hidden()
        assert budget.current() == dict(
            choice="custom", chosen=True, memory=GIB, jobs=2
        )
        # It is not asked again, neither here nor on another page.
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        page.wait_for_selector('tr[data-id="orders"]')
        page.wait_for_timeout(500)
        expect(dialog).to_be_hidden()


@pytest.mark.parametrize("lang", LANGS)
def test_the_line_fits_a_narrow_page(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    with editor(project, browser, lang, HELD) as page, turns.Turn(project, "b") as other:
        other.start()
        url = page.url.split("?")[0]
        page.set_viewport_size({"width": 360, "height": 720})
        page.goto(url.rstrip("/") + "/jobs")
        page.locator('tr[data-id="orders"] .run').first.click()
        until(page, lambda: in_line("waiting") == ["orders"], 60)
        cancel = page.locator('tr[data-id="orders"] [data-line="cancel"]')
        expect(cancel).to_be_in_viewport(ratio=1)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.goto(url + "?job=orders")
        expect(page.locator("#lineCancel")).to_be_in_viewport(ratio=1)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.click("#lineCancel")
        until(page, lambda: not in_line("waiting"), 60)
        expect(page.locator("#line")).to_be_hidden()


# The page asks where the run is before the server has said what it resumes.
SLOW = """
from icebrewer import server
history = server.history
def slowly(*args, **kwargs):
    time.sleep(.6)
    return history(*args, **kwargs)
server.history = slowly
"""


def test_a_resumed_run_shows_the_file_it_was_given(project, browser):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings("en")
    # A run fails on a condition which saving accepts.
    apart = APART.replace(
        "    name = next",
        "    if \"abs(\" in str(step):\n"
        "        raise ValueError(\"held run fails\")\n    name = next",
    )

    def condition(value):
        open_step(page, "valid_orders")
        field = page.locator("#ins textarea[data-filter]")
        if value.startswith("abs"):  # It stays written as SQL.
            page.get_by_text(t["condWriteSql"]).click()
        field.fill(value)
        field.press("Tab")
        page.get_by_text(t["stepFinish"], exact=True).click()

    with editor(project, browser, "en", apart + SLOW) as page:
        page.goto(page.url.split("?")[0] + "?job=orders")
        page.wait_for_selector(".n")
        condition("abs(id) > 0")
        (project / "orders.go").touch()
        page.click("#go")
        expect(page.locator("#resumeRun")).to_be_visible(timeout=60_000)
        (project / "orders.go").unlink()
        (project / "orders.going").unlink(missing_ok=True)
        condition("id > 1")
        page.click("#resumeRun")
        page.locator("#lineEdit").click(timeout=60_000)
        open_step(page, "valid_orders")
        expect(page.locator("#ins textarea[data-filter]")).to_have_value("id > 1")
        (project / "orders.go").touch()
        expect(page.locator("#line")).to_be_hidden(timeout=60_000)
    assert rows(project, "orders") == 1


def ends_while_edited(root, page, step, button="#go"):
    """The job waits for another one, is edited there, and then runs."""
    from playwright.sync_api import expect

    for name in ("stock.going", "stock.go"):
        (root / name).unlink(missing_ok=True)
    with terminal(root, "run", "stock") as other:
        until_there(page, root / "stock.going")
        with page.expect_response("**/run", timeout=60000):
            page.click(button)
            until(page, lambda: in_line("waiting") == ["orders"], 60)
            expect(page.locator("#line")).to_have_class("waits")
            open_step(page, step)
            page.locator('#ins [data-c="0"]').fill(step[0] + "*.csv")
            (root / "stock.go").touch()
            assert other.wait(30) == 0
            until(page, lambda: ended(root, "orders"), 60)
    expect(page.locator("#line")).to_be_hidden()


@pytest.mark.parametrize("lang", LANGS)
def test_a_run_which_ends_under_later_edits_says_how_it_ended(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    orders, stopped = project / "orders.csv", "id,amount\n1,2\n"
    (project / "extra.csv").write_text(stopped)
    (project / "orders.yaml").write_text(
        "name: Load orders\ncollect:\n  orders: {path: orders.csv, header: [id, amount]}\n"
        "  extra: {path: extra.csv, header: [id, amount]}\nserve:\n"
        "  shop.orders: {from: orders, mode: append}\n"
        "  shop.extra: {from: extra, mode: append}\n"
    )
    orders.write_text("id,price\n1,2\n")
    (project / "extra.csv").write_text("id,price\n1,2\n")
    with editor(project, browser, lang, HELD) as page:
        page.goto(page.url.split("?")[0] + "?job=orders")
        page.wait_for_selector(".n")
        with page.expect_response("**/run", timeout=60000):
            page.click("#go")
        # A run of more than a few seconds is answered before it ends.
        until(page, lambda: ended(project, "orders") == "failed", 60)
        summary = page.locator("#loadSummary")
        none = t["loadedSummary"].format(loaded=0, total=2)
        expect(summary).to_have_text(none)
        # One of the two is loaded now. Nothing may say what the last run said.
        orders.write_text(stopped)
        ends_while_edited(project, page, "orders", "#restartRun")
        expect(summary).to_have_text(t["loadedSummary"].format(loaded=1, total=2))
        expect(page.locator("#st")).to_have_text(t["partialRun"])
        expect(page.locator("#failedStep")).to_contain_text("extra")
        expect(page.locator("#resumeRun")).to_be_enabled()
        # What it loaded is asked about before all of it is loaded again.
        page.click("#restartRun")
        expect(page.locator("dialog[open]")).to_contain_text("shop.orders")
        page.keyboard.press("Escape")
        # And a success takes the failure away.
        (project / "extra.csv").write_text(stopped)
        page.locator('#ins [data-c="0"]').fill("orders.csv")
        ends_while_edited(project, page, "orders", "#resumeRun")
        expect(page.locator("#st")).to_have_text(t["success"])
        expect(page.locator("#outcome")).to_be_hidden()
    assert rows(project, "orders") == rows(project, "extra") == 1


@pytest.mark.parametrize("lang", LANGS)
def test_a_later_job_which_fails_under_edits_is_named(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    users = project / "users.yaml"
    users.write_text(users.read_text() + "after: [orders]\n")
    jobs.apply(project, users)
    (project / "users.csv").write_text("other\n1\n")
    for name in ("orders", "users"):
        (project / f"{name}.go").touch()
    with editor(project, browser, lang, HELD) as page:
        page.goto(page.url.split("?")[0] + "?job=orders")
        page.wait_for_selector(".n")
        ends_while_edited(project, page, "orders")
        expect(page.locator("#st")).to_have_text(t["success"])
        said = t["downstreamFailed"].partition("{error}")[0].replace("{job}", "users")
        expect(page.locator("#alert")).to_contain_text(said.strip())
    assert rows(project, "orders") == 2


def test_a_job_whose_next_job_still_runs_says_so(project, browser):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings("en")
    stock = project / "stock.yaml"
    stock.write_text(stock.read_text() + "after: [orders]\n")
    jobs.apply(project, stock)
    (project / "orders.go").touch()
    with editor(project, browser, "en", HELD) as page:
        page.on("dialog", lambda dialog: dialog.accept())  # The same rows again.
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        run = page.locator('tr[data-id="orders"] .run').first
        run.click()
        expect(page.locator('tr[data-id="stock"] [data-line="stop"]')).to_be_visible(
            timeout=60_000
        )
        # Counts of the pages give way to it.
        with page.expect_request("**/list") as asked:
            pass
        kept = ("content-type", "origin", "x-")
        headers = {
            k: v for k, v in asked.value.all_headers().items() if k.startswith(kept)
        }
        answer = page.request.post(
            page.url.replace("/jobs", "/busy"), headers=headers, data="{}"
        )
        assert answer.json()["busy"] is True
        run.click()
        expect(page.locator("#error")).to_contain_text(t["jobRunning"])
        page.wait_for_timeout(2500)  # The list is read again meanwhile.
        expect(page.locator("#error")).to_contain_text(t["jobRunning"])
        (project / "stock.go").touch()
        expect(page.locator('tr[data-id="stock"] .result')).to_contain_text(
            t["success"], timeout=60_000
        )
    assert (rows(project, "orders"), rows(project, "stock")) == (2, 2)


def test_a_limit_which_cannot_be_used_is_removed_in_the_window(
    project, browser  # noqa: F811
):
    from playwright.sync_api import expect

    limit = project / ".icebrewer/memory.txt"
    limit.write_text("90000GB\n")
    with editor(project, browser, "en") as page:
        page.click("#gear")
        page.click("#memoryButton")
        page.click("#removeCap")
        expect(page.locator("#memoryCap")).to_have_count(0)
    assert not limit.exists() or limit.read_text().strip() == "auto"


@contextmanager
def terminal(root, *command):
    with subprocess.Popen(
        [sys.executable, "-c", HELD + "from icebrewer.cli import main; main()"]
        + list(command),
        cwd=root,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        try:
            yield process
        finally:
            process.kill()  # What failed before its end must not wait for it.


def children(root):
    """The processes which run a job of the project now."""
    found = []
    for process in psutil.process_iter():
        try:
            if process.cwd() == str(root.resolve()) and "ui" not in process.cmdline():
                found.append(process)
        except psutil.Error:
            pass
    return found


def until_there(page, path):
    for _ in range(400):
        if path.exists():
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"{path.name} did not come")


@pytest.mark.parametrize("lang", LANGS)
def test_a_later_job_which_is_stopped_is_named(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    users = project / "users.yaml"
    users.write_text(users.read_text() + "after: [orders]\n")
    jobs.apply(project, users)
    (project / "orders.go").touch()
    with editor(project, browser, lang, HELD) as page:
        url = page.url.split("?")[0]
        page.goto(url + "?job=orders")
        page.wait_for_selector(".n")
        page.click("#go")
        until_there(page, project / "users.going")
        # Its own steps are done, and the page does not stay in the middle of them.
        expect(page.locator("#line .said")).to_have_text(t["lineAfterThis"])
        expect(page.locator("#st")).to_have_text(t["success"])
        other = page.context.new_page()
        other.goto(url + "?job=users")
        other.click("#lineStop")
        expect(other.locator("#loadSummary")).to_be_visible(timeout=60_000)
        expect(other.locator("#resumeRun")).to_be_enabled()
        said = t["downstreamStopped"].replace("{job}", "users")
        expect(page.locator("#alert")).to_contain_text(said.strip(), timeout=60_000)
        again = t["downstreamResume"].replace("{job}", "users")
        expect(page.locator("#alert")).to_contain_text(again)
        expect(page.locator("#st")).to_have_text(t["success"])
        # Nothing has to be restored after a stop.
        expect(other.locator("#resumeReason")).to_have_text(t["runStoppedNone"])
    assert (rows(project, "orders"), rows(project, "users")) == (2, None)


@pytest.mark.parametrize("lang", LANGS)
def test_an_open_step_stays_when_the_run_ends(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(project, browser, lang, HELD) as page:
        page.goto(page.url.split("?")[0] + "?job=orders")
        page.wait_for_selector(".n")
        page.click("#go")
        until_there(page, project / "orders.going")
        page.click("#lineEdit")
        open_step(page, "orders")
        field = page.locator('#ins [data-c="0"]')
        field.focus()
        (project / "orders.go").touch()
        expect(page.locator("#st")).to_have_text(t["success"], timeout=60_000)
        expect(page.locator("#line")).to_be_hidden()
        expect(field).to_be_focused()


@pytest.mark.parametrize("lang", LANGS)
def test_the_own_run_of_a_page_is_no_change_from_outside(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    with editor(project, browser, lang, HELD) as page:
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(page.url.split("?")[0] + "?job=orders")
        page.wait_for_selector(".n")
        open_step(page, "orders")
        name = page.locator('#ins [data-c="0"]')
        name.fill("order*.csv")
        with terminal(project, "run", "stock") as other:
            until_there(page, project / "stock.going")
            page.click("#go")
            expect(page.locator("#line")).to_have_class("waits", timeout=60_000)
            open_step(page, "orders")
            with page.expect_response("**/draft_put"):
                name.fill("orders*.csv")
            page.wait_for_timeout(300)
            page.reload()
            page.wait_for_selector(".n")
            expect(page.locator("#line")).to_have_class("waits")
            for file in ("stock.go", "orders.go"):
                (project / file).touch()
            assert other.wait(30) == 0
        expect(page.locator("#line")).to_be_hidden(timeout=60_000)
        with page.expect_response("**/revision"):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        page.wait_for_timeout(500)
        expect(page.locator("dialog[open]")).to_have_count(0)
        # Opened again it is the same, and the edits are saved.
        page.reload()
        page.wait_for_selector(".n")
        page.wait_for_timeout(500)
        expect(page.locator("dialog[open]")).to_have_count(0)
        with page.expect_response("**/save"):
            page.click("#save")
        expect(page.locator("#save")).to_be_disabled()
        expect(page.locator("#alert")).to_be_empty()
    assert "orders*.csv" in (project / "orders.yaml").read_text()


def test_edits_made_while_a_changed_job_runs_can_be_saved(project, browser):  # noqa: F811
    from playwright.sync_api import expect

    with editor(project, browser, "en", HELD) as page:
        page.goto(page.url.split("?")[0] + "?job=orders")
        page.wait_for_selector(".n")
        open_step(page, "orders")
        name = page.locator('#ins [data-c="0"]')
        name.fill("order*.csv")
        page.click("#go")
        until_there(page, project / "orders.going")
        page.click("#lineEdit")
        open_step(page, "orders")
        with page.expect_response("**/draft_put"):
            name.fill("orders*.csv")
        (project / "orders.go").touch()
        expect(page.locator("#line")).to_be_hidden(timeout=60_000)
        expect(page.locator("#save")).to_be_enabled()
        with page.expect_response("**/save"):
            page.click("#save")
        expect(page.locator("#save")).to_be_disabled()
        expect(page.locator("dialog[open]")).to_have_count(0)
    assert "orders*.csv" in (project / "orders.yaml").read_text()


def test_a_change_from_outside_is_still_said_after_a_run(project, browser):  # noqa: F811
    from playwright.sync_api import expect

    (project / "orders.go").touch()
    with editor(project, browser, "en", HELD) as page:
        page.goto(page.url.split("?")[0] + "?job=orders")
        page.wait_for_selector(".n")
        open_step(page, "orders")
        page.locator('#ins [data-c="0"]').fill("order*.csv")
        page.click("#go")
        expect(page.locator("#st")).to_have_text(
            i18n.strings("en")["success"], timeout=60_000
        )
        open_step(page, "orders")
        page.locator('#ins [data-c="0"]').fill("orders*.csv")
        file = project / "orders.yaml"
        file.write_text(file.read_text() + "# another hand\n")
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(page.locator("dialog[open]")).to_have_count(1)


@pytest.mark.parametrize("lang", LANGS)
def test_a_lost_stop_or_cancel_is_said(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(project, browser, lang, HELD) as page:
        url = page.url.split("?")[0]
        page.goto(url + "?job=orders")
        page.wait_for_selector(".n")
        page.click("#go")
        until_there(page, project / "orders.going")
        expect(page.locator("#live")).to_be_visible()
        page.route("**/line", lambda route: route.abort())
        page.click("#lineStop")
        # The page asks about the run every second, and that does not take it away.
        page.wait_for_timeout(2500)
        expect(page.locator("#alert")).to_have_text(t["serverDown"])
        page.unroute("**/line")
        listing = page.context.new_page()
        listing.goto(url.rstrip("/") + "/jobs")
        listing.route("**/line", lambda route: route.abort())
        listing.click('tr[data-id="orders"] [data-line="stop"]')
        listing.wait_for_timeout(2500)
        expect(listing.locator("#error")).to_have_text(t["serverDown"])
        listing.unroute("**/line")
        listing.click('tr[data-id="orders"] [data-line="stop"]')
        # Stopped by hand is not a failure.
        expect(listing.locator('tr[data-id="orders"]')).to_have_attribute(
            "data-state", "stopped", timeout=60_000
        )


# The answer to Run is lost after the server has it, as when the server is
# started again. The run goes on.
LOST = """
const send = window.fetch;
window.fetch = async (url, options) => {
  if (url !== "/run") return send(url, options);
  send(url, options).catch(() => {});
  await new Promise((next) => setTimeout(next, 1500));
  throw new TypeError("Failed to fetch");
};
"""


@pytest.mark.parametrize("lang", LANGS)
def test_a_waiting_run_whose_answer_was_lost_is_not_a_failure(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(project, browser, lang, HELD) as page:
        page.add_init_script(LOST)
        page.goto(page.url.split("?")[0] + "?job=orders")
        page.wait_for_selector(".n")
        with terminal(project, "run", "stock") as other:
            until_there(page, project / "stock.going")
            page.click("#go")
            page.wait_for_timeout(3500)
            expect(page.locator("#line")).to_have_class("waits")
            expect(page.locator("#alert")).to_be_empty()
            expect(page.locator("#st")).not_to_contain_text(t["failed"])
            for file in ("stock.go", "orders.go"):
                (project / file).touch()
            assert other.wait(30) == 0
        expect(page.locator("#st")).to_have_text(t["success"], timeout=60_000)
        expect(page.locator("#alert")).to_be_empty()
    assert rows(project, "orders") == 2


@pytest.mark.parametrize("lang", LANGS)
def test_a_file_run_in_a_terminal_ends_in_the_list(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    text = (project / "orders.yaml").read_text().replace("orders", "loose")
    (project / "loose.yaml").write_text(text)
    (project / "loose.csv").write_text("id\n1\n2\n")
    with editor(project, browser, lang, HELD) as page:
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        row = page.locator("#items tr", has_text="Load loose")
        expect(row).to_have_attribute("data-state", "notrun")
        with terminal(project, "run", "loose.yaml") as other:
            expect(row).to_have_attribute("data-state", "running", timeout=60_000)
            until_there(page, project / "loose.going")
            (project / "loose.go").touch()
            assert other.wait(30) == 0
        expect(row.locator(".result")).to_contain_text(t["success"], timeout=60_000)


@pytest.mark.parametrize("lang", LANGS)
def test_a_choice_of_another_tab_closes_the_question(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    (project / "line/memory.json").unlink()
    with editor(project, browser, lang) as page:
        url = page.url.split("?")[0].rstrip("/") + "/jobs"
        page.goto(url)
        other = page.context.new_page()
        other.goto(url)
        for tab in (page, other):
            expect(tab.locator("#memory")).to_be_visible()
        # Where nobody has chosen, coming back keeps what is picked here.
        page.check('input[value="much"]')
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        page.wait_for_timeout(500)
        expect(page.locator('input[value="much"]')).to_be_checked()
        other.check('input[value="normal"]')
        other.click("#saveMemory")
        expect(other.locator("#memory")).to_be_hidden()
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(page.locator("#memory")).to_be_hidden()
    assert json.loads((project / "line/memory.json").read_text())["choice"] == "normal"


@pytest.mark.parametrize("lang", LANGS)
def test_first_and_cancel_fit_the_list(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    with editor(project, browser, lang, HELD) as page:
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        for name in ("orders", "stock", "users"):
            page.locator(f'tr[data-id="{name}"] .run').first.click()
            expect(page.locator(f'tr[data-id="{name}"] [data-line]').first).to_be_visible()
        expect(page.locator("[data-line=first]")).to_be_visible()
        for width in (390, 680, 700, 800, 860, 940, 1000, 1280):
            page.set_viewport_size({"width": width, "height": 800})
            wide = page.evaluate("document.documentElement.scrollWidth")
            assert wide <= width, (width, wide)
        page.set_viewport_size({"width": 1280, "height": 800})
        # A press right where Run was a moment ago is taken for its second click.
        page.wait_for_timeout(500)
        for name in ("users", "stock"):
            page.locator(f'tr[data-id="{name}"] [data-line=cancel]').click()
            expect(page.locator(f'tr[data-id="{name}"]')).to_have_attribute(
                "data-state", "notrun", timeout=60_000
            )
        (project / "orders.go").touch()
        expect(page.locator('tr[data-id="orders"]')).to_have_attribute(
            "data-state", "success", timeout=60_000
        )


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("ends", [False, True])
def test_a_run_of_the_list_whose_answer_was_lost_is_no_failure(project, browser, lang, ends):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(project, browser, lang, HELD) as page:
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        row = page.locator('tr[data-id="orders"]')
        row.wait_for()
        if ends:
            # It is over before the page hears of it.
            (project / "orders.go").touch()

        def lose(route):
            route.fetch()
            until_there(page, project / "orders.going")
            if ends:
                until(page, lambda: not turns.look()["running"])
            route.abort()

        page.route("**/start", lose)
        row.locator(".run").click()
        state = "success" if ends else "running"
        expect(row).to_have_attribute("data-state", state, timeout=60_000)
        expect(page.locator("#error")).to_be_empty()
        (project / "orders.go").touch()
        expect(row).to_have_attribute("data-state", "success", timeout=60_000)
        expect(page.locator("#error")).to_be_empty()
        # Where the server never got it, the sentence stays.
        page.unroute("**/start")
        page.route("**/start", lambda route: route.abort())
        page.locator('tr[data-id="stock"] .run').click()
        page.wait_for_timeout(2500)
        expect(page.locator("#error")).to_have_text(t["serverDown"])
    assert rows(project, "orders") == 2


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("place", ["list", "editor"])
def test_a_cancelled_job_shows_that_it_was_pressed(project, browser, lang, place):  # noqa: F811
    from playwright.sync_api import expect

    with (
        editor(project, browser, lang, HELD) as page,
        terminal(project, "run", "orders") as other,
    ):
        until_there(page, project / "orders.going")
        url = page.url.split("?")[0]
        if place == "list":
            page.goto(url.rstrip("/") + "/jobs")
            row = page.locator('tr[data-id="stock"]')
            row.locator(".run").click()
            cancel, off = row.locator('[data-line="cancel"]'), row.locator(".run")
        else:
            page.goto(url + "?job=stock")
            page.wait_for_selector(".n")
            page.click("#go")
            cancel, off = page.locator("#lineCancel"), page.locator("#go")
        expect(cancel).to_be_enabled(timeout=60_000)
        until(page, lambda: turns.look()["waiting"])
        # It is in the line a moment before it has a process.
        until(page, lambda: [p for p in children(project) if p.pid != other.pid])
        [run] = [p for p in children(project) if p.pid != other.pid]
        page.route("**/line", lambda route: route.abort())
        cancel.click()
        page.wait_for_timeout(1500)
        expect(cancel).to_be_enabled()
        page.unroute("**/line")
        # It cannot leave the line for now.
        run.suspend()
        try:
            cancel.focus()
            page.keyboard.press("Enter")
            expect(cancel).to_be_disabled()
            page.wait_for_timeout(2500)
            expect(cancel).to_be_disabled()
        finally:
            run.resume()
        expect(cancel).to_be_hidden(timeout=60_000)
        expect(off).to_be_enabled(timeout=60_000)
        if place == "list":
            expect(off).to_be_focused()
        (project / "orders.go").touch()
        assert other.wait(30) == 0
    assert rows(project, "stock") is None


@pytest.mark.parametrize("lang", LANGS)
def test_a_run_which_was_stopped_is_said_as_stopped_everywhere(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(project, browser, lang, HELD) as page:
        url = page.url.split("?")[0]
        page.goto(url + "?job=orders")
        page.wait_for_selector(".n")
        page.click("#go")
        until_there(page, project / "orders.going")
        page.click("#lineStop")
        said = t["runStoppedNone"]
        expect(page.locator("#st")).to_have_text(t["runStopped"], timeout=60_000)
        expect(page.locator("#resumeReason")).to_contain_text(said)
        for place in ("#outcome", "#alert", ".n[data-k=valid_orders]"):
            expect(page.locator(place)).not_to_contain_text(t["failed"])
        expect(page.locator("#repair")).to_have_count(0)
        expect(page.locator("#outcome")).not_to_contain_text(t["retryHint"])
        # The page which is opened again says the same.
        page.reload()
        expect(page.locator("#st")).to_have_text(t["runStopped"], timeout=60_000)
        expect(page.locator("#resumeReason")).to_contain_text(said)
        # No advice about the data: nothing is wrong with it.
        expect(page.locator(".n[data-k=valid_orders]")).to_contain_text(t["runStoppedStep"])
        expect(page.locator("body")).not_to_contain_text(t["badData"])
        node = page.locator(".n[data-k=valid_orders]")
        assert not node.get_attribute("aria-label").endswith(t["failed"])
        node.click()
        expect(page.locator(".resBody")).to_contain_text(t["runStoppedStep"])
        page.goto(url.rstrip("/") + "/jobs")
        row = page.locator('tr[data-id="orders"]')
        expect(row.locator(".result")).to_have_text(t["runStopped"])
        expect(row).to_contain_text(said)
        (run,) = jobs.logs(project, "orders")
        page.goto(url.rstrip("/") + f"/history?job=orders&run={run['run_id']}")
        expect(page.locator("#stoppedAt")).to_contain_text(t["runStopped"])
        expect(page.locator("#stoppedAt")).to_contain_text(said)
        expect(page.locator("#runView")).not_to_contain_text(t["failed"])
        expect(page.locator("#repair")).to_have_count(0)
    assert run["stopped"] and run["stopped_loaded"] == []


@pytest.mark.parametrize("lang", LANGS)
def test_a_step_opened_before_the_run_is_asked_for_stays_open(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(project, browser, lang, HELD) as page:
        page.goto(page.url.split("?")[0] + "?job=orders")
        page.wait_for_selector(".n")
        # The table appends, so Run first asks what was loaded already.
        held = []
        page.route("**/append-risk", held.append)
        page.click("#go")
        until(page, lambda: held)
        open_step(page, "orders")
        held[0].continue_()
        until_there(page, project / "orders.going")
        (project / "orders.go").touch()
        expect(page.locator("#st")).to_have_text(t["success"], timeout=60_000)
        expect(page.locator("#line")).to_be_hidden()
        expect(page.locator('#ins [data-c="0"]')).to_be_visible()
