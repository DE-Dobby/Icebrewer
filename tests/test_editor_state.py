"""What a panel shows goes with the step as it is now, not as it was."""
# ruff: noqa: F811

import json

import pytest
from editor_core import LANGS, browser, editor, open_step, undo  # noqa: F401


@pytest.mark.parametrize("lang", LANGS)
def test_undone_path_lists_its_own_documents(tmp_path, browser, lang):
    from playwright.sync_api import expect

    for folder, name in (("aaa", "one.md"), ("bbb", "three.md")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / name).write_text("# T\n\nbody\n")
    (tmp_path / "orders.yaml").write_text("collect:\n  docs: aaa/*.md\n")
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "docs")
        listed = page.locator("#ins .ptRow b")
        expect(listed).to_have_text(["one.md"])
        field = page.locator('#ins [data-c="0"]')
        field.fill("bbb/*.md")
        field.press("Tab")
        expect(listed).to_have_text(["three.md"])
        undo(page)
        expect(field).to_have_value("aaa/*.md")
        expect(listed).to_have_text(["one.md"])
        undo(page, redo=True)
        expect(listed).to_have_text(["three.md"])


@pytest.mark.parametrize("card, list_, lang", [(card, list_, lang) for card, list_ in (("flt", "0:col"), ("publish", "pick2")) for lang in LANGS])
def test_an_open_column_list_stays_through_tab_and_step(tmp_path, browser, card, list_, lang):
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("id,amount,city\n1,2,a\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  orders: orders.csv\ntransform:\n  flt: {from: orders, filter: amount > 1}\n"
        "serve:\n  sales.a: {from: flt, mode: upsert, key: id}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        open_step(page, card)
        search = page.locator(f'#ins [data-f="{list_}:search"]')
        page.locator(f'#ins button[data-f="{list_}"]').click()
        search.fill("amo")
        # The result's own tab leaves the settings and their open list as they are.
        page.locator('#ins [data-b="main"]').click()
        expect(search).to_have_value("amo")
        open_step(page, "orders")
        open_step(page, card)
        expect(search).to_have_value("amo")


@pytest.mark.parametrize("lang", LANGS)
def test_an_open_column_list_of_a_new_column_stays_through_tab_and_step(tmp_path, browser, lang):
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("id,amount,city\n1,2,a\n")
    (tmp_path / "orders.yaml").write_text("collect:\n  orders: orders.csv\ntransform:\n  tid: {from: orders, columns: {total: {from: amount}}}\n")
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "tid")
        search = page.locator('#ins [data-f="form:col:search"]')
        page.locator('#ins [data-f="new"]').click()
        page.locator('#ins [data-f="form:col"]').click()
        search.fill("amo")
        # The result's own tab leaves the settings and their open list as they are.
        page.locator('#ins [data-b="main"]').click()
        expect(search).to_have_value("amo")
        open_step(page, "orders", leave=True)
        open_step(page, "tid")
        expect(search).to_have_value("amo")


@pytest.mark.parametrize("lang", LANGS)
def test_an_ai_dialog_opened_again_during_a_save_shows_what_was_saved(tmp_path, browser, lang, monkeypatch):
    from playwright.sync_api import expect

    for name in ("URL", "MODEL", "KEY", "TLS"):
        monkeypatch.delenv("ICEBREWER_AI_" + name, raising=False)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.txt").write_text("hello")
    (tmp_path / "orders.yaml").write_text(
        "collect: {d: docs}\n"
        "transform:\n  p: {from: d, split: 500}\n  v: {from: p, embed: text}\n"
        "serve:\n  docs.out: {from: v, mode: upsert, key: [document_id, piece_id]}\n"
    )
    (tmp_path / ".icebrewer").mkdir()
    ai = dict(name="ai", kind="ai", endpoint="http://127.0.0.1:9/v1", model="first")
    (tmp_path / ".icebrewer/connections.json").write_text(json.dumps(dict(items={"ai": ai}, catalog="local", ai="ai")))
    with editor(tmp_path, browser, lang) as page:
        held = []

        def hold(route):
            if route.request.post_data_json["action"] == "edit":
                held.append(route)
            else:
                route.continue_()

        page.route("**/connections", hold)
        open_step(page, "publish", "search")
        model = page.locator("#aiModel")
        change = page.locator(".ansAt button")
        change.click()
        model.fill("second")
        with page.expect_request(lambda r: r.url.endswith("/connections") and r.post_data_json["action"] == "edit"):
            page.locator("#aiPick footer .bt.p").click()
        page.locator("#aiClose").click()
        change.click()
        expect(model).to_have_value("first")
        # The save tries the address first: here the test answers for it.
        held[0].continue_(post_data=json.dumps({**held[0].request.post_data_json, "anyway": True}))
        expect(model).to_have_value("second")
        expect(page.locator("#aiPick")).to_be_visible()


@pytest.mark.parametrize("lang", LANGS)
def test_every_step_waits_from_the_press_of_run(tmp_path, browser, lang):
    from playwright.sync_api import expect

    (tmp_path / "orders.csv").write_text("id,amount\n1,2\n")
    (tmp_path / "orders.yaml").write_text("collect:\n  orders: orders.csv\nserve:\n  sales.a: {from: orders, mode: overwrite}\n")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        done = page.locator("#cv .n.ok")
        expect(done).to_have_count(2, timeout=60_000)  # a run of the server
        page.wait_for_load_state("networkidle")
        held = []
        page.route("**/run", lambda route: held.append(route))
        with page.expect_request("**/run"):
            page.evaluate("document.querySelector('#go').click()")
        expect(page.locator("#cv .n.waiting")).to_have_count(2)
        expect(done).to_have_count(0)
        held[0].continue_()
        expect(done).to_have_count(2, timeout=60_000)  # a run of the server
        expect(page.locator("#cv .n.waiting")).to_have_count(0)
