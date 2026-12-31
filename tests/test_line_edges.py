"""What the pages say around a run which something else happened beside."""

from urllib.parse import urljoin

import pytest
from editor_core import LANGS, browser, calculated, editor, open_step, until  # noqa: F401  (a fixture)
from test_line_pages import APART, HELD, project, rows, terminal, until_there  # noqa: F401  (a fixture)
from test_line_register import listed, register, row

from icebrewer import i18n, jobs, project_files


def loose(root, name="loose"):
    """A job of its own which nobody has registered."""
    text = (root / "orders.yaml").read_text().replace("orders", name)
    (root / f"{name}.yaml").write_text(text)
    (root / f"{name}.csv").write_text("id\n1\n2\n")


def pressed(page, name, only=False):
    """Press it, and wait until the server has it."""
    with page.expect_response(lambda r: r.url.endswith(("/start", "/register"))):
        register(page, name) if only else row(page, name).locator(".run").click()


def shows(page, query):
    page.goto(page.url.split("?")[0].removesuffix("jobs") + query)
    page.wait_for_selector(".n")


@pytest.mark.parametrize("only", [False, True])
@pytest.mark.parametrize("lang", LANGS)
def test_edits_stay_good_while_the_list_registers_the_file(project, browser, lang, only):  # noqa: F811
    from playwright.sync_api import expect

    loose(project)
    with editor(project, browser, lang, HELD) as page, terminal(project, "run", "stock") as other:
        until_there(page, project / "stock.going")
        listed(page)
        pressed(page, "loose", only)
        expect(row(page, "loose")).to_have_attribute("data-state", "waiting")
        shows(page, "?file=loose.yaml")
        expect(page.locator("#line")).to_have_class("waits")
        open_step(page, "loose")
        with page.expect_response("**/draft_put"):
            page.locator('#ins [data-c="0"]').fill("loose*.csv")
        for name in ("stock", "loose"):
            (project / f"{name}.go").touch()
        assert other.wait(30) == 0
        expect(page.locator("#line")).to_be_hidden(timeout=60_000)
        assert "loose" in {j["id"] for j in jobs.listing(project)}
        with page.expect_response("**/revision"):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        with page.expect_response("**/save"):
            page.click("#save")
        expect(page.locator("#save")).to_be_disabled()
        expect(page.locator("dialog[open]")).to_have_count(0)
    assert "loose*.csv" in (project / "loose.yaml").read_text()
    assert rows(project, "loose") == (None if only else 2)


def test_a_change_from_outside_is_still_said_after_a_run_of_the_list(project, browser):  # noqa: F811
    from playwright.sync_api import expect

    loose(project)
    with editor(project, browser, "en", HELD) as page:
        listed(page)
        pressed(page, "loose")
        until_there(page, project / "loose.going")
        shows(page, "?file=loose.yaml")
        page.locator("#lineEdit").click()
        open_step(page, "loose")
        page.locator('#ins [data-c="0"]').fill("loose*.csv")
        file = project / "loose.yaml"
        file.write_text(file.read_text() + "# another hand\n")
        (project / "loose.go").touch()
        expect(page.locator("#line")).to_be_hidden(timeout=60_000)
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(page.locator("#conflict[open]")).to_have_count(1)


@pytest.mark.parametrize("lang", LANGS)
def test_the_header_box_says_no_table_is_as_before_after_a_part_was_loaded(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    (project / "extra.csv").write_text("id,price\n1,2\n")
    (project / "orders.go").touch()
    both = (
        "collect:\n  orders: orders.csv\n"
        "  extra: {path: extra.csv, header: [id, amount]}\nserve:\n"
        "  shop.orders: {from: orders, mode: append}\n"
        "  shop.extra: {from: extra, mode: append}\n"
    )
    alone = both.replace("  orders: orders.csv\n", "").replace(
        "  shop.orders: {from: orders, mode: append}\n", ""
    )
    (project / "both.yaml").write_text(both)
    (project / "alone.yaml").write_text(alone)
    with editor(project, browser, lang, HELD) as page:
        for name, loaded in (("alone", 0), ("both", 1)):
            shows(page, f"?file={name}.yaml")
            page.click("#go")
            summary = t["loadedSummary"].format(loaded=loaded, total=loaded + 1)
            expect(page.locator("#loadSummary")).to_have_text(summary, timeout=60_000)
            open_step(page, "extra")
            note = page.locator("#csvHeader [data-stopped]")
            expect(note).to_contain_text(t["headerStopped"].format(columns="amount"))
            if loaded:
                expect(note).not_to_contain_text(t["headerTableKept"])
            else:
                expect(note).to_contain_text(t["headerTableKept"])


@pytest.mark.parametrize("lang", LANGS)
def test_an_open_preview_follows_the_run_which_ends(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    held = HELD.replace(
        "    name = next",
        "    if turns.active.get() is None:\n"
        "        return transform(step, inputs, *args, **kwargs)\n    name = next",
    )
    with editor(project, browser, lang, held) as page:
        shows(page, "?job=orders")
        page.click("#go")
        until_there(page, project / "orders.going")
        page.click("#lineEdit")
        page.click("#verify")
        calculated(page)
        # The table is not there yet, and then it holds the two rows of the run.
        same = page.locator("#report [data-view=same]")
        expect(same).to_have_count(0)
        (project / "orders.go").touch()
        expect(page.locator("#loadNow")).to_be_enabled(timeout=60_000)
        expect(same).to_have_text(f"{t['flowSame']} 2")
    assert rows(project, "orders") == 2


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("lost", ["gone", "broken"])
def test_a_run_whose_file_was_lost_leaves_the_line(project, browser, lang, lost):  # noqa: F811
    from playwright.sync_api import expect

    loose(project)
    with editor(project, browser, lang, HELD) as page, terminal(project, "run", "stock") as other:
        until_there(page, project / "stock.going")
        listed(page)
        pressed(page, "loose")
        expect(row(page, "loose")).to_have_attribute("data-state", "waiting")
        shows(page, "?file=loose.yaml")
        expect(page.locator("#line")).to_have_class("waits")
        file = project / "loose.yaml"
        file.unlink() if lost == "gone" else file.write_text("collect: [\n")
        for name in ("stock", "loose"):
            (project / f"{name}.go").touch()
        assert other.wait(30) == 0
        expect(page.locator("#line")).to_be_hidden(timeout=60_000)
    assert rows(project, "loose") == 2


@pytest.mark.parametrize("lang", LANGS)
def test_a_first_run_is_no_empty_history_and_says_what_save_waits_for(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    users = project / "users.yaml"
    users.write_text("after: [orders]\n" + users.read_text())
    jobs.apply(project, users)
    with editor(project, browser, lang, HELD) as page:
        shows(page, "?job=orders")
        page.click("#go")
        until_there(page, project / "orders.going")
        page.click("#lineEdit")
        # The history in a second tab, so that this one goes on following.
        other = page.context.new_page()
        other.goto(urljoin(page.url, "/history?job=orders"))
        expect(other.locator("#runs tbody tr")).to_contain_text(t["running"])
        other.close()
        (project / "orders.go").touch()
        until_there(page, project / "users.going")
        expect(page.locator("#line")).to_contain_text(t["lineAfterThis"])
        # Away to the history in this tab and back: the note is there again.
        page.click("#railLogs")
        page.locator("#runs tbody tr").first.wait_for()
        page.go_back()
        expect(page.locator("#line")).to_contain_text(t["lineAfterThis"])
        open_step(page, "orders")
        page.locator('#ins [data-c="0"]').fill("orders*.csv")
        expect(page.locator("#line .kept")).to_have_text(t["lineAfterSave"])
        expect(page.locator("#save")).to_have_attribute("title", t["lineAfterSave"])
        (project / "users.go").touch()
        expect(page.locator("#line")).to_be_hidden(timeout=60_000)
        expect(page.locator("#save")).to_be_enabled()


def test_a_failed_file_is_listed_among_many(project, browser):  # noqa: F811
    from playwright.sync_api import expect

    for i in range(32):
        loose(project, f"file{i:02}")
    loose(project, "zlast")
    wrong = project / "zlast.yaml"
    wrong.write_text(wrong.read_text().replace("id > 0", "nope > 0"))
    (project / "zlast.go").touch()
    with editor(project, browser, "en", HELD) as page:
        listed(page)
        expect(row(page, "zlast")).to_have_count(0)
        page.fill("#jobSearch", "zlast")
        pressed(page, "zlast")
        expect(row(page, "zlast")).to_have_attribute("data-state", "failed", timeout=60_000)
        page.fill("#jobSearch", "")
        expect(row(page, "file00")).to_have_count(1)
        expect(row(page, "zlast")).to_have_attribute("data-state", "failed")


@pytest.mark.parametrize("lang", LANGS)
def test_the_result_opens_from_a_table_as_soon_as_the_job_is_done(project, browser, lang):  # noqa: F811
    """The answer of a run comes a moment after its record. No job runs after this one."""
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    held = HELD + (
        "from icebrewer import worker\nrun = worker.Runs.run\n"
        "def late(*args, **kwargs):\n    result = run(*args, **kwargs)\n"
        "    while not Path('answer.go').exists():\n        time.sleep(0.02)\n"
        "    return result\nworker.Runs.run = late\n"
    )
    (project / "orders.go").touch()
    with editor(project, browser, lang, held) as page:
        shows(page, "?job=orders")
        done = []
        page.on(
            "response",
            lambda r: r.url.endswith("/progress")
            and done.append((r.json()["run"] or {}).get("status") == "success"),
        )
        page.click("#go")
        while not any(done):
            page.wait_for_timeout(100)
        page.wait_for_timeout(500)
        expect(page.locator("#line")).not_to_contain_text(t["lineAfterThis"])
        page.locator("#cv .n").last.click()
        (project / "answer.go").touch()
        expect(page.locator("#st")).to_have_text(t["success"], timeout=60_000)
        expect(page.locator("#exportTable")).to_be_visible()


@pytest.mark.parametrize("refused", [False, True])
@pytest.mark.parametrize("lang", LANGS)
def test_a_pressed_run_is_not_lost_where_the_page_is_left(project, browser, lang, refused):  # noqa: F811
    """The list says that it runs while the server still reads the files."""
    from playwright.sync_api import expect

    (project / "stock.go").touch()
    held = HELD + (
        "from icebrewer import server\nrisk = server.files.append_risk\n"
        "def slow(*args, **kwargs):\n    time.sleep(2)\n"
        "    return risk(*args, **kwargs)\nserver.files.append_risk = slow\n"
    )
    with editor(project, browser, lang, held) as page:
        listed(page)
        stock = row(page, "stock")
        with page.expect_request("**/append-risk"):
            stock.locator(".run").click()
        if refused:
            file = project / "stock.yaml"
            file.write_text(file.read_text() + "# another hand\n")
            jobs.apply(project, file)
        stock.locator("a.title").click()
        if refused:
            expect(page.locator("#error")).not_to_be_empty(timeout=60_000)
            assert page.url.endswith("/jobs")
            return
        page.wait_for_url("**/?job=stock")
        expect(page.locator("#st")).to_have_text(
            i18n.strings(lang)["success"], timeout=60_000
        )
    assert rows(project, "stock") == 2


@pytest.mark.parametrize("end", ["taken", "refused", "failed"])
def test_the_browser_asks_before_a_pressed_run_is_lost(project, browser, end):  # noqa: F811
    """Reloading, going back and closing the tab wait for nobody. Once the server
    has answered there is nothing to lose."""
    from playwright.sync_api import expect

    (project / "stock.go").touch()
    held = HELD + (
        "from icebrewer import server\nrisk = server.files.append_risk\n"
        "def slow(*args, **kwargs):\n"
        "    while not Path('risk.go').exists():\n        time.sleep(0.02)\n"
        "    return risk(*args, **kwargs)\nserver.files.append_risk = slow\n"
    )
    with editor(project, browser, "en", held) as page:
        listed(page)
        asked = []

        def stay(dialog):
            asked.append(dialog.type)
            dialog.dismiss()

        page.on("dialog", stay)
        if end == "failed":
            page.route("**/start", lambda route: route.abort())
        stock = row(page, "stock")
        with page.expect_request("**/append-risk"):
            stock.locator(".run").click()
        for number, op in enumerate(("location.reload()", "history.back()"), 1):
            page.evaluate("setTimeout(()=>" + op + ",0)")
            until(page, lambda: len(asked) == number)
        page.close(run_before_unload=True)
        until(page, lambda: len(asked) == 3)
        assert asked == ["beforeunload"] * 3
        if end == "refused":
            file = project / "stock.yaml"
            file.write_text(file.read_text() + "# another hand\n")
            jobs.apply(project, file)
        # A link waits by itself, and nobody is asked.
        stock.locator("a.title").click()
        (project / "risk.go").touch()
        if end == "taken":
            page.wait_for_url("**/?job=stock")
            expect(page.locator("#st")).to_have_text(
                i18n.strings("en")["success"], timeout=60_000
            )
        else:
            expect(page.locator("#error")).not_to_be_empty(timeout=60_000)
            expect(stock.locator(".run")).to_be_enabled()
            page.reload()
            page.locator("#items tr[data-id]").first.wait_for()
        assert len(asked) == 3
    assert rows(project, "stock") == (2 if end == "taken" else None)


@pytest.mark.parametrize("lang", LANGS)
def test_what_is_open_in_a_step_stays_when_the_run_ends(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    with editor(project, browser, lang, HELD) as page:
        page.goto(page.url.split("?")[0] + "?job=orders")
        page.wait_for_selector(".n")
        page.click("#go")
        until_there(page, project / "orders.going")
        page.click("#lineEdit")
        open_step(page, "valid_orders")
        page.click('#ins [data-f="0:col"]')
        search = page.locator('#ins [data-f="0:col:search"]')
        search.fill("i")
        (project / "orders.go").touch()
        completed = i18n.strings(lang)["success"]
        expect(page.locator("#st")).to_have_text(completed, timeout=60_000)
        expect(page.locator("#line")).to_be_hidden()
        expect(search).to_have_value("i")
        expect(search).to_be_focused()


@pytest.mark.parametrize("lang", LANGS)
def test_an_open_job_which_the_list_runs_is_no_change_from_outside(project, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    loose(project)
    with editor(project, browser, lang) as page:
        shows(page, "?file=loose.yaml")
        open_step(page, "loose")
        other = page.context.new_page()
        other.goto(page.url)
        listed(other)
        pressed(other, "loose")
        expect(row(other, "loose")).to_have_attribute("data-state", "success", timeout=60_000)
        with page.expect_response("**/revision"):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(page.locator(".n[data-k=loose]")).to_contain_text("2")
        expect(page.locator("#review")).to_be_hidden()
        expect(page.locator(".n.s")).to_have_attribute("data-k", "loose")
        expect(page.locator("#go")).to_be_enabled()
    assert rows(project, "loose") == 2


@pytest.mark.parametrize("lang", LANGS)
def test_edits_made_while_the_draft_of_a_run_goes_are_kept(project, browser, lang):  # noqa: F811
    """The run took the draft. Its removal is slow, and the next draft may not overtake it."""
    from playwright.sync_api import expect

    t, slow = i18n.strings(lang), []
    with editor(project, browser, lang, APART) as page:
        page.goto(page.url.split("?")[0] + "?job=orders")
        page.wait_for_selector(".n")
        expect(page.locator("#go")).to_be_enabled()
        open_step(page, "valid_orders")
        with page.expect_response("**/draft_put"):
            page.fill("#nm", "one")
        page.route("**/draft_drop", lambda r: r.continue_() if slow else slow.append(r))
        page.click("#go")
        until(page, lambda: slow)
        page.click("#lineEdit", timeout=60_000)
        page.fill("#nm", "two")
        page.wait_for_timeout(2000)
        slow[0].continue_()
        page.wait_for_timeout(1500)
        expect(page.locator("#draftMessage")).not_to_contain_text(t["draftChanged"])
        (project / "orders.go").touch()
        expect(page.locator("#st")).to_have_text(t["success"], timeout=60_000)
        expect(page.locator("#save")).to_be_enabled()
        page.click("#save")
        expect(page.locator("#saveState")).to_have_text(t["savedToFile"], timeout=60_000)
        expect(page.locator("#nm")).to_have_value("two")
    assert "two" in (project / "orders.yaml").read_text()


# Holds the run while the file "pause" is there.
_HELD_RUN = """
import time
from pathlib import Path
from icebrewer import engine, turns
transform = engine.transform
def pause(*args, **kwargs):
    for _ in range(1200):
        # Only a run waits: the check before it calculates, too.
        if turns.active.get() is None or not Path("pause").exists():
            break
        time.sleep(.05)
    return transform(*args, **kwargs)
engine.transform = pause
"""


def test_the_history_entry_stays_during_a_run_and_loses_nothing(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n2,20\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "transform:\n  paid: {from: orders, filter: amount > 0}\n"
        "serve:\n  qa.out: {from: paid, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en", _HELD_RUN) as page:
        history, gear = page.locator("#railLogs"), page.locator("#gear")
        history.wait_for()
        places = history.bounding_box(), gear.bounding_box()
        (tmp_path / "pause").touch()
        # The server has the run, and its answer is still on the way.
        held = []

        def keep(route):
            held.append((route, route.fetch()))

        page.route("**/run", keep)
        # Its progress would say the same, so that is held back too.
        asked = []
        page.route("**/progress", asked.append)
        open_step(page, "orders")
        page.locator('#ins [data-c="0"]').fill("orders*.csv")
        page.click("#go")
        until(page, lambda: held)
        page.wait_for_selector(".app.executing")
        assert (history.bounding_box(), gear.bounding_box()) == places
        expect(gear).to_be_disabled()
        history.click()
        page.locator("#leave[open]").wait_for()
        assert page.locator("#saveLeave").is_hidden()
        page.click("#stay")
        expect(page.locator(".app.executing")).to_be_attached()
        history.click()
        page.click("#keepLeave")
        page.wait_for_url("**/history**")
        page.locator("#runs tbody tr", has_text=i18n.strings("en")["running"]).wait_for()
        page.unroute("**/run")
        page.unroute("**/progress")
        page.go_back()
        # The run is still shown as going on, and the edit is still here.
        page.wait_for_selector(".app.executing")
        expect(history).to_be_visible()
        history.click()
        page.wait_for_url("**/history**")
        (tmp_path / "pause").unlink()
        page.locator("#runs tbody tr", has_text=i18n.strings("en")["success"]).wait_for(timeout=60_000)
    assert "orders*.csv" in (tmp_path / "orders.yaml").read_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_run_of_a_file_never_registered_is_gone_on_from_the_editor(tmp_path, browser, lang):  # noqa: F811
    file = tmp_path / "empty.yaml"
    file.write_text("collect: {a: a.csv}\nserve:\n  d.t: {from: a, mode: append}\n")
    with pytest.raises(ValueError):
        jobs.run(tmp_path, file)
    key = project_files.job_id(file)
    run = jobs.logs(tmp_path, key)[0]["run_id"]
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        (tmp_path / "a.csv").write_text("id\n1\n")
        page.goto(page.url.split("?")[0].rstrip("/") + f"/history?job={key}&run={run}")
        page.get_by_text(words["historyGone"]).wait_for()
        # What is asked of a job is not offered; the editor goes on with the file.
        assert not page.locator("#resumeRun").count()
        page.click("#openJob")
        page.wait_for_url("**/?file=empty.yaml")
        page.locator("#resumeRun:visible, #goResume:visible").first.click()
        until(page, lambda: jobs.logs(tmp_path, key)[0]["status"] == "success", 90)
