"""Two signed-in people, each in a browser of their own, on one job."""

import json

import pytest

from icebrewer import i18n
from editor_core import browser, until  # noqa: F401  (fixture)
from test_editor_draft_two import drafts, value
from test_editor_late import project
from test_signin import PASSWORD, serving, signed_in


@pytest.fixture
def server(tmp_path, request):
    project(tmp_path, "{from: orders, filter: amount > 100}")
    # Chosen already, or the page asks how much memory runs may take.
    choice = tmp_path / ".config" / "icebrewer"
    choice.mkdir(parents=True)
    (choice / "memory.json").write_text('{"choice": "light"}')
    lang = getattr(request, "param", "en")
    flags = "--url", "http://127.0.0.1:{port}", "--lang", lang
    env = dict(ICEBREWER_ADMIN_PASSWORD=PASSWORD)
    with serving(tmp_path, *flags, **env) as found:
        yield found


def open_as(browser, server, token, lang="en"):  # noqa: F811
    context = browser.new_context(
        extra_http_headers={"Accept-Language": lang}, locale=lang
    )
    context.add_cookies(
        [dict(name=server.cookie, value=token, url=f"http://{server.host}")]
    )
    page = context.new_page()
    page.goto(f"http://{server.host}/?file=orders.yaml")
    page.locator("#cv .n").first.wait_for()
    page.locator("#cv .n[data-k='step']").click()
    return page


def kept(tmp_path):
    (draft,) = drafts(tmp_path)
    return json.loads(draft)


def type_in(page, amount):
    with page.expect_response("**/draft_put"):
        value(page).fill(str(amount))


def job(tmp_path):
    return (tmp_path / "orders.yaml").read_text()


@pytest.fixture
def two(tmp_path, server, browser):  # noqa: F811
    tokens = [signed_in(tmp_path, name, "editor") for name in ("Sora", "Nari")]

    def pages(lang="en"):
        sora = open_as(browser, server, tokens[0], lang)
        type_in(sora, 111)
        nari = open_as(browser, server, tokens[1], lang)
        return sora, nari

    pages.tokens = tokens
    yield pages
    for context in list(browser.contexts):
        context.close()


@pytest.mark.parametrize("server", ["en", "ko"], indirect=True, ids=["en", "ko"])
def test_another_persons_draft_is_shown_and_left_alone(
    tmp_path, two, server, request
):
    from playwright.sync_api import expect

    lang = request.node.callspec.params["server"]
    t = i18n.strings(lang)
    sora, nari = two(lang)
    said = t["draftPerson"].replace("{name}", "Sora")
    expect(nari.locator("#draftMessage")).to_have_text(said)
    expect(nari.locator("#takeDraft")).to_be_visible()
    expect(value(nari)).to_have_value("100")  # The saved file, not the draft.
    before = kept(tmp_path)
    assert before["by"]["name"] == "Sora"

    # What Nari types stays on the page and replaces nothing.
    value(nari).fill("222")
    nari.wait_for_timeout(2000)
    assert kept(tmp_path) == before
    _, listed = server.post("/list", token=two.tokens[1])
    (row,) = [j for j in listed["jobs"] if j.get("draft_only")]
    assert row["by"] == dict(name="Sora", other=True)

    # Saving asks first, naming whose the draft is, and leaves it.
    nari.click("#save")
    dialog = nari.locator("#conflict[open]")
    expect(dialog.locator("#changedBy")).to_contain_text("Sora")
    assert '"amount" > 100' in job(tmp_path) or "amount > 100" in job(tmp_path)
    with nari.expect_response("**/save"):
        nari.click("#keepEdits")
    until(nari, lambda: "222" in job(tmp_path))
    assert kept(tmp_path) == before

    # Sora learns who saved, and a Save is refused with the typed value kept.
    banner = sora.locator("#changedElsewhere")
    expect(banner).to_contain_text("Nari", timeout=60_000)
    sora.click("#save")
    dialog = sora.locator("#conflict[open]")
    expect(dialog.locator("#changedBy")).to_contain_text("Nari")
    expect(dialog.locator("#differs li")).to_contain_text("222")
    expect(dialog.locator("#differs li")).to_contain_text("111")
    expect(sora.locator('[data-f="0:a"]')).to_have_value("111")
    assert "222" in job(tmp_path)

    # The answer of a refused Save says who and when, too.
    stale = dict(job={"filename": "orders.yaml"}, revision="0" * 64, steps={})
    _, answer = server.post("/save", stale, token=two.tokens[0])
    assert answer["conflict"] and answer["by"]["name"] == "Nari", answer
    assert answer["by"]["at"] and "222" in job(tmp_path)
    _, answer = server.post("/save", stale, token=two.tokens[1])
    assert answer["conflict"] and "name" not in answer["by"]  # One's own save.


def test_going_on_with_the_draft_of_another_is_asked(tmp_path, two):
    from playwright.sync_api import expect

    t = i18n.strings("en")
    sora, nari = two()
    with nari.expect_response("**/draft_get"):
        nari.click("#takeDraft")
    nari.locator("#cv .n[data-k='step']").click()
    expect(value(nari)).to_have_value("111")
    assert kept(tmp_path)["by"]["name"] == "Sora"  # Looking replaces nothing.
    type_in(nari, 333)
    assert kept(tmp_path)["by"]["name"] == "Nari"

    value(sora).fill("112")
    said = t["draftPerson"].replace("{name}", "Nari")
    expect(sora.locator("#draftMessage")).to_have_text(said, timeout=60_000)
    expect(value(sora)).to_have_value("112")
    assert "333" in json.dumps(kept(tmp_path)["state"])


def test_a_token_alone_changes_nothing_of_another(tmp_path, two, server):
    sora, nari = two()
    draft = kept(tmp_path)
    of_nari = two.tokens[1]
    _, found = server.post("/draft_get", dict(path="orders.yaml"), token=of_nari)
    assert found["draft"]["by"] == dict(name="Sora", other=True)
    reference = dict(id=draft["id"], token=draft["token"])
    for path, body in (
        ("/draft_drop", reference),
        ("/draft_put", dict(draft, **reference)),
    ):
        _, answer = server.post(path, body, token=of_nari)
        assert answer["error"] == "draft_changed" and answer["by"] == "Sora", answer
        assert kept(tmp_path) == draft
    _, answer = server.post("/draft_drop", dict(reference, over=True), token=of_nari)
    assert answer == {"ok": True} and not drafts(tmp_path)


def test_the_jobs_list_says_whose_a_draft_is(tmp_path, two, server):
    from playwright.sync_api import expect

    sora, nari = two()
    for page, others in ((sora, False), (nari, True)):
        page.goto(f"http://{server.host}/jobs")
        mark = page.locator("#jobs .draftMark")
        expect(mark).to_be_visible()
        if others:
            expect(mark).to_contain_text("Sora")
        else:
            expect(mark).not_to_contain_text("Sora")


def test_who_saved_is_still_known_after_a_restart(tmp_path, two, server):
    sora, _ = two()
    with sora.expect_response("**/save"):
        sora.click("#save")
    until(sora, lambda: "111" in job(tmp_path))
    stale = dict(job={"filename": "orders.yaml"}, revision="0" * 64, steps={})
    flags = "--url", "http://127.0.0.1:{port}"
    # A second server has seen no save, as one which was started again.
    with serving(tmp_path, *flags, ICEBREWER_ADMIN_PASSWORD=PASSWORD) as again:

        def refused(who):
            _, answer = again.post("/save", stale, token=two.tokens[who])
            assert answer["conflict"], answer
            return answer["by"]

        by = refused(1)
        assert by["name"] == "Sora" and by["at"] and not by["outside"], by
        assert "name" not in refused(0)  # One's own.

        # A change from outside is nobody's, also one back to an older version.
        saved = job(tmp_path)
        (tmp_path / "orders.yaml").write_text(saved.replace("111", "112"))
        assert "name" not in refused(1)
        (tmp_path / "orders.yaml").write_text(saved)
        assert "name" not in refused(1)
