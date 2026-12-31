"""A lost answer, a server which is away, and a check still under way."""

import sqlite3
from contextlib import closing

import pytest
from editor_core import (  # noqa: F401  (browser is a fixture)
    LANGS,
    add_step,
    browser,
    chosen,
    draft_state,
    drafts,
    editor,
    keys,
    kept,
    open_step,
    saved,
    until,
)
from test_editor_draft_two import lose
from test_editor_menus import failed_append, held

from icebrewer import i18n, server


def new_job(page, name="fresh.yaml"):
    page.goto(page.url.split("?")[0] + f"?file={name}&new")
    page.locator("#emptySteps, #cv .n").first.wait_for()


def file_step(page):
    add_step(page, "file")
    page.locator("#ins [data-c='0']").first.fill("a.csv")
    kept(page)


def sent():
    steps = {"a": {"type": "file", "path": "a.csv", "x": 0, "y": 0, "inputs": []}}
    return {"steps": steps}


def revision(root, filename, what):
    job = {"filename": filename, "fresh": True}
    return server.request(
        root / filename, "revision", {"job": job, "sent": what}, root
    )


def test_a_new_job_is_told_its_own_save_from_another_file(tmp_path):
    (tmp_path / "a.csv").write_text("id\n1\n")
    job = {"filename": "fresh.yaml", "fresh": True}
    path = tmp_path / "fresh.yaml"
    seen = server.request(path, "revision", {"job": job}, tmp_path)["revision"]
    body = {"job": job, "revision": seen, **sent()}
    server.request(path, "save", body, tmp_path)
    own = revision(tmp_path, "fresh.yaml", sent())
    assert own["saved"] and own["revision"] and "suggestion" not in own
    other = sent()
    other["steps"]["a"]["path"] = "b.csv"
    for what in (other, None, {"steps": "no"}):
        assert revision(tmp_path, "fresh.yaml", what) == {"suggestion": "fresh-2.yaml"}


def test_the_first_draft_of_a_new_job_takes_the_name_the_page_gave(tmp_path):
    body = {"path": None, "mint": "a" * 64, "state": {}, "name": "fresh"}
    first = server.request(None, "draft_put", body, tmp_path)
    assert first["id"] == "a" * 64
    refused = server.request(None, "draft_put", {**body, "mint": "../x"}, tmp_path)
    assert "error" in refused
    assert len(drafts(tmp_path)) == 1


def test_a_lost_first_draft_answer_leaves_one_draft(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "en") as page:
        new_job(page)
        lost = lose(page, "**/draft_put", answered=True)
        add_step(page, "load")
        until(page, lambda: lost)
        kept(page)
        assert len(drafts(tmp_path)) == 1


@pytest.mark.parametrize("lang", LANGS)
def test_a_lost_save_answer_of_a_new_job(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "a.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, lang) as page:
        new_job(page)
        file_step(page)
        lost = lose(page, "**/save", answered=True)
        page.click("#save")
        until(page, lambda: lost)
        # The page finds its file by itself, and is that job's page.
        page.wait_for_function("() => location.search === '?file=fresh.yaml'")
        saved(page)
        assert page.locator("#alert").inner_text() == ""
        assert not drafts(tmp_path)
        page.reload()
        saved(page)
        assert i18n.strings(lang)["draftIgnored"] not in page.locator("body").inner_text()
        assert not list(tmp_path.glob("fresh-2.yaml"))


def test_edits_after_a_lost_save_answer_are_kept(tmp_path, browser):  # noqa: F811
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "b.csv").write_text("id\n2\n")
    with editor(tmp_path, browser, "en") as page:
        new_job(page)
        file_step(page)
        # Nothing is heard from the server until the edit is made.
        lost = []

        def cut(route):
            lost.append(1)
            route.fetch()
            page.route("**/revision", lambda other: other.abort())
            route.abort()

        page.route("**/save", cut, times=1)
        page.click("#save")
        until(page, lambda: lost)
        page.locator("#ins:not([inert])").wait_for(state="attached")
        open_step(page, keys(page)[0])
        page.locator("#ins [data-c='0']").first.fill("b.csv")
        kept(page)
        page.unroute("**/revision")
        page.wait_for_function("() => location.search === '?file=fresh.yaml'")
        kept(page)
        assert "b.csv" in str(draft_state(tmp_path))
        assert page.locator("#ins [data-c='0']").first.input_value() == "b.csv"
        page.click("#save")
        saved(page)
        assert "b.csv" in (tmp_path / "fresh.yaml").read_text()
        assert len(list(tmp_path.glob("fresh*.yaml"))) == 1
        assert not drafts(tmp_path)


def test_a_draft_is_kept_once_the_server_is_back(tmp_path, browser):  # noqa: F811
    with editor(tmp_path, browser, "en") as page:
        page.locator(".n").first.wait_for()
        page.route("**/*", lambda route: route.abort())
        add_step(page, "load")
        # The tab is put away while the server is out of reach, and comes back.
        page.evaluate("""() => { for (const hidden of [true, false]) {
          Object.defineProperty(document, "hidden", {value: hidden, configurable: true});
          document.dispatchEvent(new Event("visibilitychange")); } }""")
        page.wait_for_timeout(500)
        assert not drafts(tmp_path)
        page.unroute("**/*")
        until(page, lambda: drafts(tmp_path))


@pytest.mark.parametrize("answer", ["restart", "resume"])
def test_preview_waits_for_the_risk_check(tmp_path, browser, answer):  # noqa: F811
    failed_append(tmp_path)
    with editor(tmp_path, browser, "en", held("append-risk")) as page:
        with page.expect_response("**/run"):
            page.click("#go")
        page.locator("#restartRun").wait_for()
        (tmp_path / "hold").touch()
        with page.expect_request("**/append-risk"):
            page.click("#restartRun")
        page.click("#verify")
        page.locator("#alert", has_text=i18n.strings("en")["actionBusy"]).wait_for()
        (tmp_path / "release").touch()
        page.locator("#appendConfirm[open]").wait_for()
        text = i18n.strings("en")["startOver" if answer == "restart" else "resumeJob"]
        with page.expect_request("**/run"):
            page.locator("#appendConfirm button", has_text=text).click()


def test_a_column_named_for_an_embed_step_takes_the_place(tmp_path, browser):  # noqa: F811
    (tmp_path / "a.csv").write_text("body,path\nhello,p\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  a: a.csv\nserve:\n  s.o: {from: a, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        add_step(page, "embed", "a")
        open_step(page, chosen(page))
        page.locator("#columnPicker button").first.wait_for(state="attached")
        page.click("#columnPicker summary")
        page.locator("#columnPicker button", has_text="path").click()
        assert page.locator("#ins input[data-c='0']").input_value() == "path"


def test_both_boxes_of_a_new_table_are_marked_required(tmp_path, browser):  # noqa: F811
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  a: a.csv\nserve:\n  s.o: {from: a, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "publish")
        page.fill("#newSchema", "")
        for box in ("#newSchema", "#newName"):
            page.locator(f"{box}[aria-required=true]").wait_for()
            assert page.locator(f"label:has({box}) .req").count() == 1


def lose_save_and_the_way_back(page):
    """The Save arrives, and the page hears nothing from then on until the
    reads of the revision are let through."""
    lost = []

    def cut(route):
        lost.append(1)
        route.fetch()
        page.route("**/revision", lambda other: other.abort())
        route.abort()

    page.route("**/save", cut, times=1)
    page.click("#save")
    until(page, lambda: lost)
    page.locator("#ins:not([inert])").wait_for(state="attached")


def reload(page):
    page.unroute("**/revision")
    page.on("dialog", lambda dialog: dialog.accept())
    page.reload()


@pytest.mark.parametrize("edited", [False, True], ids=["as saved", "edited"])
@pytest.mark.parametrize("lang", LANGS)
def test_reload_before_the_page_found_its_file(tmp_path, browser, lang, edited):  # noqa: F811
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "b.csv").write_text("id\n2\n")
    with editor(tmp_path, browser, lang) as page:
        new_job(page)
        file_step(page)
        lose_save_and_the_way_back(page)
        if edited:
            open_step(page, keys(page)[0])
            page.locator("#ins [data-c='0']").first.fill("b.csv")
            kept(page)
        reload(page)
        page.wait_for_function("() => location.search === '?file=fresh.yaml'")
        page.locator("#cv .n").first.wait_for()
        assert i18n.strings(lang)["draftIgnored"] not in page.locator("body").inner_text()
        open_step(page, keys(page)[0])
        box = page.locator("#ins [data-c='0']").first
        assert box.input_value() == ("b.csv" if edited else "a.csv")
        box.fill("a.csv" if edited else "b.csv")
        page.click("#save")
        saved(page)
        expected = "a.csv" if edited else "b.csv"
        assert expected in (tmp_path / "fresh.yaml").read_text()
        assert [p.name for p in tmp_path.glob("fresh*.yaml")] == ["fresh.yaml"]
        assert not drafts(tmp_path)


def test_reload_does_not_take_another_file_for_its_own(tmp_path, browser):  # noqa: F811
    (tmp_path / "a.csv").write_text("id\n1\n")
    other = "collect:\n  z: a.csv\n"
    with editor(tmp_path, browser, "en") as page:
        new_job(page)
        file_step(page)
        lose_save_and_the_way_back(page)
        (tmp_path / "fresh.yaml").write_text(other)
        reload(page)
        page.wait_for_function("() => location.search === '?file=fresh-2.yaml&new='")
        page.locator("#alert", has_text="fresh-2.yaml").wait_for()
        file_step(page)
        page.click("#save")
        saved(page)
        assert (tmp_path / "fresh.yaml").read_text() == other
        assert "a.csv" in (tmp_path / "fresh-2.yaml").read_text()


GREEN, RED = "rgb(35, 121, 74)", "rgb(194, 26, 71)"


@pytest.mark.parametrize("lang", LANGS)
def test_the_head_colours_how_the_last_run_ended(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    words = i18n.strings(lang)
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  a: a.csv\nserve:\n  s.o: {from: a, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        head = page.locator("#st")
        page.click("#go")
        expect(head).to_have_text(words["success"], timeout=60_000)  # the run
        expect(head).to_have_css("color", GREEN)
        # An interrupted run has no failed step, so there is no repair card,
        # which would colour the head itself.
        with closing(sqlite3.connect(tmp_path / ".icebrewer/jobs.db")) as db, db:
            db.execute("UPDATE runs SET status='interrupted'")
        page.reload()
        expect(head).to_have_text(words["interrupted"])
        assert not page.locator("#repair").count()
        expect(head).to_have_css("color", RED)
