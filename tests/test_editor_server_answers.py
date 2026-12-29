"""What the server answers, or that it does not, is on the page."""

import json
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from history_core import history

from icebrewer import i18n
from test_editor_checks import add, pick, project, settings
from editor_core import (  # noqa: F401  (browser is a fixture)
    until,
    draft_state,
    frames,
    kept,
    add_step, browser, command, drafts, editor,
)

REASON = "The server's own reason"


def choose_step(page):
    """A job opens with no step chosen, and so without the box of its name."""
    page.locator("#cv .n").first.click()


def refuse(route):
    route.fulfill(body=json.dumps({"error": REASON}), content_type="application/json")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_jobs_and_connections_say_once_that_the_server_stopped(
    tmp_path, browser, lang  # noqa: F811
):
    project(tmp_path, "{min_rows: 1}")
    sentence = i18n.strings(lang)["serverDown"]
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/run"):
            page.click("#go")
        home = page.url.split("?")[0].rstrip("/")

        page.goto(home + "/jobs")
        page.wait_for_load_state("networkidle")
        page.route("**/*", lambda route: route.abort())
        page.locator('#items [data-op="start"]').first.click()
        page.locator("#error").filter(has_text=sentence).wait_for()
        # The action and the list of jobs have both failed by now.
        page.wait_for_timeout(4500)
        assert page.inner_text("#error") == sentence
        assert page.inner_text("body").count(sentence) == 1
        page.unroute("**/*")

        page.goto(home + "/connections")
        page.wait_for_load_state("networkidle")
        page.route("**/*", lambda route: route.abort())
        page.click("#saveParallel")
        page.locator("#parallelStatus").filter(has_text=sentence).wait_for()
        assert page.inner_text("body").count(sentence) == 1
        assert "fetch" not in page.inner_text("body")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_past_run_and_an_old_snapshot_say_why(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, lang) as page:
        for _ in range(2):
            with page.expect_response("**/run"):
                page.click("#go")
            page.locator("#go:enabled").wait_for()
        page.locator(".n[data-k=publish]").click()
        page.route("**/snapshot_rows", refuse)
        page.click(".sn[data-s='0']")
        page.locator("#snapshotRows").filter(has_text=REASON).wait_for()

        page.route("**/history_run", refuse)
        history(page)
        page.locator("#runs tbody th a").first.click()
        page.locator("#error").filter(has_text=REASON).wait_for()
        # The list is still there to choose from.
        page.go_back()
        page.locator("#runs tbody tr").nth(1).wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_tables_of_a_reference_rule_say_why(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, lang) as page:
        page.route("**/tables", refuse)
        settings(page)
        add(page, "exists_in")
        pick(page, "customer")
        page.locator(".checks .checksError").filter(has_text=REASON).wait_for()
        none = i18n.strings(lang)["checksNoTables"]
        # The hint to type the name stays under the reason.
        assert none in page.inner_text(".checks")
        page.set_viewport_size({"width": 860, "height": 700})
        assert page.locator(".checks .checksError").is_visible()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_preview_names_the_card_of_a_failed_step(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\n"
        "transform:\n  paid: {from: a, filter: nope > 0, title: Paid ones}\n"
        "serve:\n  qa.out: {from: paid, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        page.click("#verify")
        said = page.locator("#previewErrors")
        said.wait_for()
        assert " · Paid ones · " in said.inner_text(), said.inner_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_draft_which_could_not_be_read_is_asked_again(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{not_null: [region]}")
    with editor(tmp_path, browser, lang) as page:
        choose_step(page)
        page.fill("#nm", "Never saved")
        kept(page)
        lost = []

        def lose_once(route):
            if lost:
                return route.continue_()
            lost.append(route)
            route.abort("connectionreset")

        page.route("**/draft_get", lose_once)
        page.reload()
        choose_step(page)
        expect(page.locator("#nm")).to_have_value("Never saved")

        # An edit made before the draft could be read must not take its place.
        page.unroute("**/draft_get")
        page.route("**/draft_get", lambda route: route.abort("connectionreset"))
        page.reload()
        down = i18n.strings(lang)["draftUnavailable"]
        page.get_by_text(down).first.wait_for()
        choose_step(page)
        page.fill("#nm", "Typed meanwhile")
        # Longer than the page waits before it writes a draft.
        page.wait_for_timeout(1500)
        assert "Never saved" in json.dumps(draft_state(tmp_path))


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_typing_after_a_failed_draft_read_is_kept_where_there_is_no_draft(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{not_null: [region]}")
    with editor(tmp_path, browser, lang) as page:
        lost = []

        def lose_once(route):
            if lost:
                return route.continue_()
            lost.append(route)
            route.abort("connectionreset")

        page.route("**/draft_get", lose_once)
        page.reload()
        page.get_by_text(i18n.strings(lang)["draftUnavailable"]).first.wait_for()
        # The box keeps the focus and the job has the edit, as while someone types.
        choose_step(page)
        page.fill("#nm", "Typed at once")
        kept(page)
        assert "Typed at once" in json.dumps(draft_state(tmp_path))


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_redo_is_drafted_where_the_answer_to_removing_the_draft_was_lost(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{not_null: [region]}")
    with editor(tmp_path, browser, lang) as page:
        choose_step(page)
        page.fill("#nm", "Typed name")
        kept(page)
        page.locator("#nm").press("Tab")
        page.evaluate("document.activeElement.blur()")
        lost = []

        def lose_answer(route):
            if lost:
                return route.continue_()
            route.fetch()
            lost.append(route)
            route.abort("connectionreset")

        page.route("**/draft_drop", lose_answer)
        # The lost request is waited for by name: a poll can fail as well.
        with page.expect_event("requestfailed", lambda r: r.url.endswith("/draft_drop")):
            page.keyboard.press("ControlOrMeta+z")
        page.keyboard.press("ControlOrMeta+Shift+z")
        # Longer than the page waits before it writes a draft, or tries again.
        page.wait_for_timeout(7000)
        assert drafts(tmp_path), "the redone edit is on no disk"
        assert "Typed name" in json.dumps(draft_state(tmp_path))


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_first_key_after_a_refusal_is_kept_in_the_connection_form(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{not_null: [region]}")
    with editor(tmp_path, browser, lang) as page:
        add_step(page, "db")
        new = i18n.strings(lang)["connAdd"]
        chooser = page.locator("#ins select").filter(has=page.locator("option", has_text=new))
        label = chooser.locator("option", has_text=new).inner_text()
        chooser.select_option(label=label)
        refused = i18n.strings(lang)["connAddress"]

        def refuse():
            page.fill("#address", "nonsense")
            page.press("#address", "Tab")
            page.locator("#feedback").get_by_text(refused).wait_for()

        for box in ("#name", "#secret"):
            refuse()
            page.click(box)
            page.keyboard.type("a")
            assert page.input_value(box) == "a", box
        refuse()
        page.click("#manual")
        page.locator("#kind").select_option("mysql")
        assert page.input_value("#kind") == "mysql"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_new_jobs_draft_is_asked_again_after_a_lost_request(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, lang) as page:
        page.click('a[href="/jobs"]')
        page.click("#newJob")
        page.fill("#jobName", "fresh")
        page.click("#submitJob")
        page.locator(".wf").filter(has_text="fresh").wait_for(state="attached")
        page.locator(".lb").first.click()
        page.locator("[data-t]").first.click()
        kept(page)
        lost = []

        def lose_once(route):
            if lost:
                return route.continue_()
            lost.append(route)
            route.abort("connectionreset")

        cards = page.locator(".n").count()
        page.route("**/draft_get", lose_once)
        page.reload()
        expect(page.locator(".n")).to_have_count(cards)
        expect(page.get_by_text(i18n.strings(lang)["draftIgnored"])).to_have_count(0)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_button_whose_request_was_lost_keeps_saying_so(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{not_null: [region]}")
    down = i18n.strings(lang)["serverDown"]
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n").first.wait_for()
        lost = []

        def lose_once(route):
            if lost:
                return route.continue_()
            lost.append(route)
            route.abort("connectionreset")

        page.route("**/revision", lose_once)
        page.click("#verify")
        expect(page.locator("#alert")).to_contain_text(down)
        # The next read of the progress gets through, and the sentence stays.
        with page.expect_response("**/progress") as read:
            pass
        read.value.finished()
        frames(page)
        expect(page.locator("#alert")).to_contain_text(down)
        page.click("#verify")
        page.locator("#report[open]").wait_for()
        expect(page.locator("#alert")).not_to_contain_text(down)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_lost_example_keeps_saying_so(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    project = tmp_path / "project"
    project.mkdir()
    setup = f"import sys; sys.argv[1:1] = ['--root', {str(project)!r}]"
    down = i18n.strings(lang)["serverDown"]
    with editor(tmp_path, browser, lang, setup) as page:
        page.goto(page.url.split("?")[0].removesuffix("jobs") + "jobs")
        page.route("**/example", lambda route: route.abort("connectionreset"))
        page.click("#startExample")
        expect(page.locator("#error")).to_contain_text(down)
        # The next refreshes of the list get through, and the sentence stays.
        for _ in range(2):
            with page.expect_response("**/list") as listed:
                pass
            listed.value.finished()
        frames(page)
        expect(page.locator("#error")).to_contain_text(down)


@pytest.mark.parametrize("lost_read", ["revision", "append-risk"])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_run_of_an_appending_job_whose_request_was_lost_keeps_saying_so(
    tmp_path, browser, lang, lost_read  # noqa: F811
):
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("id,amount\n1,5\n2,7\n", encoding="utf-8")
    (tmp_path / "orders.yaml").write_text(
        "name: Orders\ncollect:\n  orders: orders.csv\n"
        "serve:\n  sales.orders:\n    from: orders\n    mode: append\n",
        encoding="utf-8",
    )
    down = i18n.strings(lang)["serverDown"]
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n").first.wait_for()
        lost = []

        def lose_once(route):
            if lost:
                return route.continue_()
            lost.append(route)
            route.abort("connectionreset")

        page.route(f"**/{lost_read}", lose_once)
        page.click("#go")
        expect(page.locator("#alert")).to_contain_text(down)
        # The next read of the progress gets through, and the sentence stays.
        with page.expect_response("**/progress") as read:
            pass
        read.value.finished()
        frames(page)
        expect(page.locator("#alert")).to_contain_text(down)
        page.click("#go")
        page.locator("#st", has_text=i18n.strings(lang)["success"]).wait_for()
        expect(page.locator("#alert")).not_to_contain_text(down)


@pytest.mark.parametrize("where", ["editor", "jobs"])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_lost_note_of_an_earlier_load_is_asked_again(
    tmp_path, browser, lang, where  # noqa: F811
):
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("id,amount\n1,5\n", encoding="utf-8")
    (tmp_path / "orders.yaml").write_text(
        "name: Orders\nrun_date: {days_ago: 1, timezone: Asia/Seoul}\n"
        "collect:\n  orders: orders.csv\n"
        "serve:\n  sales.orders:\n    from: orders\n    mode: append\n",
        encoding="utf-8",
    )
    loaded = {"status": "success", "at": "2026-01-01T00:00:00Z"}
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n").first.wait_for()
        lost = []

        def revision(route):
            if "date" not in route.request.post_data_json:
                return route.continue_()
            if not lost:
                lost.append(route)
                return route.abort("connectionreset")
            route.fulfill(json={"run_date": {"previous": loaded}})

        page.route("**/revision", revision)
        if where == "jobs":
            page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
            page.locator("#items tr button.run").click()
        else:
            page.click("#go")
        page.locator("#rdRun[open]").wait_for()
        # Without the note a date could be appended twice unknowingly.
        expect(page.locator("#rdRunNote")).not_to_be_empty()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_lost_check_of_an_inserted_step_says_that_the_server_stopped(
    tmp_path, browser, lang  # noqa: F811
):
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.a: {from: a, mode: overwrite}}\n"
    )
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        before = t["beforeStep"].format(name="qa.a")
        page.get_by_role("button", name=before).press("Enter")
        page.click("[data-t=sql]")
        page.fill('#ins [data-c="0"]', "SELECT * FROM a")
        lost = []

        def lose_once(route):
            if lost:
                return route.continue_()
            lost.append(route)
            route.abort("connectionreset")

        page.route("**/validate-insert", lose_once)
        page.click("#applyInsertion")
        expect(page.locator("#alert")).to_contain_text(t["serverDown"])
        with page.expect_response("**/progress") as read:
            pass
        read.value.finished()
        frames(page)
        expect(page.locator("#alert")).to_contain_text(t["serverDown"])
        page.click("#applyInsertion")
        page.wait_for_selector("#applyInsertion", state="detached")
        expect(page.locator("#alert")).not_to_contain_text(t["serverDown"])


def lose_columns_once(page):
    """The next read of a step's columns is lost, and the fallback with it."""
    lost = []

    def lose(route):
        kind = route.request.url.rsplit("/", 1)[1]
        body = route.request.post_data_json
        if kind == "step" and body.get("want") != "inputs":
            return route.continue_()
        if kind == "step_input" and body.get("mode") != "columns":
            return route.continue_()
        if kind in lost:
            return route.continue_()
        lost.append(kind)
        route.abort("connectionreset")

    for route in ("step", "step_input", "schema"):
        page.route(f"**/{route}", lose)


@pytest.mark.parametrize("panel", ["join", "agg", "tidy"])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_column_list_offers_to_read_again_after_a_failed_read(
    tmp_path, browser, lang, panel  # noqa: F811
):
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text(
        "id,amount,day\n1,5,2026-01-02\n2,7,2026-01-03\n", encoding="utf-8"
    )
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv, other: orders.csv}\n"
        + ("transform: {tidy: {from: orders, columns: {amount: {from: amount, type: long}}}}\n" if panel == "tidy" else "")
        + "serve: {qa.out: {from: %s, mode: overwrite}}\n" % ("tidy" if panel == "tidy" else "orders")
    )
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n").first.wait_for()
        if panel == "join":
            add_step(page, "join", "orders")
            lose_columns_once(page)
            page.select_option("#parentStep", "other")
            picker = '#ins [data-f="k0:0"]'
        else:
            if panel == "tidy":
                page.locator(".n[data-k=tidy]").click()
                page.click('#tidy [data-f="new"]')
                picker = '#tidy [data-f="form:col"]'
            else:
                add_step(page, "agg", "orders")
                page.click('#ins [data-f="c0:remove"]')
                page.locator('#ins [data-f="addCalc"]').press("Enter")
                picker = '#ins [data-f="c0:col"]'
            expect(page.locator(picker)).to_be_visible()
            lose_columns_once(page)
            # Coming back to the window reads the columns again.
            page.evaluate("dispatchEvent(new Event('focus'))")
        expect(page.locator("#ins")).to_contain_text(t["serverDown"])
        page.locator(picker).press("Enter")
        opened = page.locator("#ins .sfPop")
        expect(opened).to_contain_text(t["fieldColumnsUnknown"])
        expect(opened).not_to_contain_text(t["fieldReading"])
        opened.get_by_role("button", name=t["fieldLoadColumns"]).click()
        # The list of the new column offers dates only.
        column = "day" if panel == "tidy" else "amount"
        expect(opened.locator(".sfOption", has_text=column)).to_be_visible()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_lost_memory_limit_is_asked_again(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, lang) as page:
        page.goto(page.url.split("?")[0].rstrip("/") + "/connections")
        label = page.locator("#setMemory")
        expect(label).to_contain_text("GB")
        limit = label.inner_text()
        lost = []

        def lose_once(route):
            if lost:
                return route.continue_()
            lost.append(route)
            route.abort("connectionreset")

        page.route("**/budget", lose_once)
        page.reload()
        expect(label).to_have_text(limit)
        assert lost


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_lost_open_is_asked_again(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n").first.wait_for()
        cards = page.locator(".n").count()
        lost = []

        def lose_once(route):
            if lost:
                return route.continue_()
            lost.append(route)
            route.abort("connectionreset")

        page.route("**/open", lose_once)
        page.reload()
        down = i18n.strings(lang)["serverDown"]
        expect(page.locator("#alert")).to_contain_text(down)
        expect(page.locator(".n")).to_have_count(cards)
        expect(page.locator("#alert")).not_to_contain_text(down)
        expect(page.locator("#go")).to_be_enabled()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_lost_open_is_said_until_the_job_is_open(
    tmp_path, browser, lang  # noqa: F811
):
    from playwright.sync_api import expect

    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n").first.wait_for()
        cards = page.locator(".n").count()
        asked = []

        def lose_then_hold(route):
            asked.append(route)
            if len(asked) == 1:
                route.abort("connectionreset")

        page.route("**/open", lose_then_hold)
        page.reload()
        # The open is asked again and not answered yet. Other requests of the
        # page were answered long ago, and the page still holds nothing.
        until(page, lambda: len(asked) == 2)
        assert not page.locator(".n").count()
        down = i18n.strings(lang)["serverDown"]
        assert down in page.inner_text("#alert")
        asked[1].continue_()
        expect(page.locator(".n")).to_have_count(cards)
        expect(page.locator("#alert")).not_to_contain_text(down)
        expect(page.locator("#go")).to_be_enabled()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_draft_asked_again_says_that_it_cannot_be_read(
    tmp_path, browser, lang  # noqa: F811
):
    from playwright.sync_api import expect

    project(tmp_path, "{not_null: [region]}")
    with editor(tmp_path, browser, lang) as page:
        choose_step(page)
        page.fill("#nm", "Typed name")
        kept(page)
    file = drafts(tmp_path)[-1]
    file.chmod(0)
    t = i18n.strings(lang)
    try:
        with editor(tmp_path, browser, lang) as page:
            page.locator(".n").first.wait_for()
            lost = []

            def lose_once(route):
                if lost:
                    return route.continue_()
                lost.append(route)
                route.abort("connectionreset")

            page.route("**/draft_get", lose_once)
            page.reload()
            message = page.locator("#draftMessage")
            expect(message).to_contain_text(t["draftUnavailable"])
            # The next answer is about the draft itself, and says what helps.
            expect(message).to_contain_text(t["draftIgnored"])
    finally:
        file.chmod(0o600)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_link_to_a_run_still_shows_it_after_a_lost_open(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{min_rows: 1}")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.locator("#st", has_text=i18n.strings(lang)["success"]).wait_for()
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        link = page.locator("#items .history a").first.get_attribute("href")
        lost = []

        def lose_once(route):
            if lost:
                return route.continue_()
            lost.append(route)
            route.abort("connectionreset")

        page.route("**/open", lose_once)
        # An older link to a run in the editor still ends at that run, also
        # where the first open was lost.
        query = parse_qs(urlsplit(link).query)
        editor_link = urlencode(dict(job=query["job"][0], run=query["run"][0]))
        page.goto(f"{page.url.removesuffix('jobs')}?{editor_link}")
        page.locator("#runView").wait_for()
        assert lost

@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_sentence_goes_when_the_draft_has_been_asked_again(
    tmp_path, browser, lang  # noqa: F811
):
    from playwright.sync_api import expect

    project(tmp_path, "{min_rows: 1}")
    down = i18n.strings(lang)["serverDown"]
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n").first.wait_for()
        lost, held, seen = [], [], []

        def lose_once(route):
            # Any later request which got through would take the sentence away,
            # rightly, so all of them wait until it has been seen.
            if seen:
                return route.fallback()
            if lost:
                return held.append(route)
            if not route.request.url.endswith("/draft_get"):
                return route.fallback()
            lost.append(route)
            route.abort("connectionreset")

        page.route("**/*", lose_once)
        page.reload()
        alert = page.locator("#alert")
        expect(alert).to_contain_text(down)
        seen.append(True)
        for route in held:
            route.fallback()
        expect(alert).not_to_contain_text(down)
        expect(page.locator("#draftMessage")).to_be_hidden()


def held(page):
    """Every open from now on waits here for the test to answer it."""
    routes = []
    page.route("**/open", routes.append)
    return routes


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_held_open_is_called_slow_and_its_late_answer_opens_the_job(
    tmp_path, browser, lang  # noqa: F811
):
    from playwright.sync_api import expect

    project(tmp_path, "{not_null: [region]}")
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        page.clock.install()
        routes = held(page)
        page.reload()
        until(page, lambda: routes)
        box = page.locator("#openSlow")
        expect(box).to_have_count(0)
        page.clock.fast_forward(5000)
        expect(box).to_contain_text(words["filesSlow"])
        expect(box.get_by_role("button", name=words["filesRetry"])).to_be_enabled()
        expect(box.get_by_role("link", name=words["jobs"])).to_have_attribute("href", "/jobs")
        # A large job may take very long: its request is not given up.
        page.clock.fast_forward(600000)
        expect(box).to_be_visible()
        assert len(routes) == 1
        routes[0].continue_()
        page.locator(".n").first.wait_for()
        expect(box).to_have_count(0)
        expect(page.locator("#go")).to_be_enabled()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_an_earlier_open_never_replaces_the_one_asked_again(
    tmp_path, browser, lang  # noqa: F811
):
    from playwright.sync_api import expect

    project(tmp_path, "{not_null: [region]}")
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        page.clock.install()
        routes = held(page)
        page.reload()
        box = page.locator("#openSlow")
        # Twice asked again, so that two earlier requests are still to be answered.
        for tries in (1, 2):
            until(page, lambda: len(routes) == tries)
            page.clock.fast_forward(5000)
            box.get_by_role("button", name=words["filesRetry"]).click()
        until(page, lambda: len(routes) == 3)
        page.clock.fast_forward(5000)
        expect(box).to_be_visible()

        routes[0].fulfill(json={"error": REASON})
        page.wait_for_timeout(500)
        expect(box).to_be_visible()
        assert page.locator(".n").count() == 0 and REASON not in page.inner_text("body")

        routes[2].continue_()
        page.locator(".n").first.wait_for()
        cards = page.locator("#cv").inner_text()
        routes[1].fulfill(json={"error": REASON})
        page.wait_for_timeout(500)
        assert page.locator("#cv").inner_text() == cards
        assert REASON not in page.inner_text("body")
        expect(box).to_have_count(0)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_job_list_can_be_reached_from_a_held_open(
    tmp_path, browser, lang  # noqa: F811
):
    project(tmp_path, "{not_null: [region]}")
    with editor(tmp_path, browser, lang) as page:
        page.clock.install()
        routes = held(page)
        page.reload()
        until(page, lambda: routes)
        page.clock.fast_forward(5000)
        page.locator("#openSlow a").click()
        page.wait_for_url("**/jobs")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_read_of_the_page_keeps_the_sentence_of_a_lost_run(
    tmp_path, browser, lang  # noqa: F811
):
    from playwright.sync_api import expect

    project(tmp_path, "{min_rows: 1}")
    down = i18n.strings(lang)["serverDown"]
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=publish]").click()
        page.wait_for_load_state("networkidle")
        runs, reads = [], []
        page.route("**/run", runs.append)
        page.click("#go")
        until(page, lambda: runs)
        page.on("request", lambda r: r.method == "POST" and reads.append(r.url))
        # A step is opened while the Run is out: its panel reads by itself.
        held = []
        page.route("**/paths", held.append)
        page.route("**/header", held.append)
        page.locator("#cv .n").first.click()
        until(page, lambda: {r.request.url.rsplit("/", 1)[1] for r in held} == {"paths", "header"})
        runs[0].abort("connectionreset")
        alert = page.locator("#alert")
        expect(alert).to_contain_text(down)
        for route in held:
            with page.expect_response(lambda r: r.request == route.request):
                route.continue_()
        frames(page)
        expect(alert).to_contain_text(down)
        # What the person does next takes it away.
        page.unroute("**/run")
        page.unroute("**/paths")
        page.unroute("**/header")
        with page.expect_response("**/run"):
            page.click("#go")
        expect(alert).not_to_contain_text(down)
