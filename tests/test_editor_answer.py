"""The answer above the found pieces, and the choice of the AI which writes it."""

import json
import threading

import pytest
from editor_panels import open_search
from test_answers import Standin
from test_editor_menus import browser, editor  # noqa: F401 - shared fixture

from icebrewer import i18n

JOB = """collect:
  docs: docs/*.md
transform:
  pieces: {from: docs, split: 500}
  vectors: {from: pieces, embed: text}
serve:
  help.documents:
    from: vectors
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
"""
FOUND = (
    "from icebrewer import retrieval\n"
    "retrieval.search=lambda *args: ["
    "{'distance': 0.1, 'path': 'a.md', 'piece_id': '1', 'text': 'first piece'},"
    "{'distance': 0.2, 'path': 'b.md', 'piece_id': '2', 'text': 'second piece'}]"
)


@pytest.fixture
def standin(monkeypatch):
    for name in ("URL", "MODEL", "KEY", "TLS"):
        monkeypatch.delenv("ICEBREWER_AI_" + name, raising=False)
    running = Standin()
    threading.Thread(target=running.serve_forever, daemon=True).start()
    yield running
    running.release.set()
    running.shutdown()
    running.server_close()


def ask(page, question="what?"):
    page.fill("#searchForm input", question)
    page.click("#searchForm button")


def test_an_answer_with_its_sources(tmp_path, browser, standin):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    standin.says("<b>bold</b> says the second. [2]")
    # Opening the choice asks the preset of this computer: the stand-in here.
    setup = FOUND + (
        "\nfrom icebrewer import answers\n"
        f"answers.PRESETS.update(dict.fromkeys(answers.PRESETS, {standin.url!r}))"
    )
    with editor(tmp_path, browser, "ko", setup) as page:
        open_search(page)
        text_only = page.locator('[data-mode="text"]')
        assert text_only.get_attribute("aria-pressed") == "true"
        ask(page)
        page.locator("#hits .hit").nth(1).wait_for()
        assert page.locator(".ansBox").count() == 0

        # Without an AI, asking for answers opens the choice.
        page.click('[data-mode="answer"]')
        page.check('#aiPick input[value="own"]')
        page.fill("#aiAddress", standin.url)
        page.click("#aiList")
        expect(page.locator("#aiModel")).to_have_value("a-model")
        page.click("#aiPick footer .bt.p")
        expect(page.locator("#aiPick")).to_be_hidden()
        line = page.locator(".ansAt span")
        line.wait_for()
        assert "a-model" in line.inner_text()
        saved = json.loads((tmp_path / ".icebrewer/connections.json").read_text())
        assert saved["ai"] == "ai" and saved["items"]["ai"]["model"] == "a-model"

        ask(page)
        page.locator(".ansBox .ansMark").wait_for()
        # What the AI wrote stays text.
        assert "<b>bold</b> says" in page.inner_text(".ansBox p")
        assert page.locator(".ansBox b").count() == 0
        assert (
            page.evaluate("document.querySelector('.ansBox').nextElementSibling.id")
            == "hitsHint"  # The line which calls the pieces its sources.
        )
        page.focus(".ansMark")
        page.keyboard.press("Enter")
        assert page.evaluate(
            "document.activeElement===document.getElementById('hits').children[1]"
        )

        standin.says("NOT FOUND")
        ask(page)
        page.locator(".ansBox[data-none]").wait_for()
        assert "문서에서 답을 찾지 못했어요." in page.inner_text(".ansBox")


def test_markup_is_shown_and_does_no_harm(tmp_path, browser, standin):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    (tmp_path / ".icebrewer").mkdir()
    item = dict(name="ai", kind="ai", endpoint=standin.url, model="m")
    (tmp_path / ".icebrewer/connections.json").write_text(
        json.dumps(dict(items={"ai": item}, catalog="local", ai="ai"))
    )
    standin.says(
        "**Bold [1]** and `<i>x[0]</i>`, see [the guide](javascript:void).\n"
        "- one [2]\n- <img src=x onerror=window.harmed=1>\n\n"
        "3. three\n```\n<script>window.harmed=1</script>\n```"
    )
    long = FOUND.replace("'second piece'", "'long ' * 2000")
    with editor(tmp_path, browser, "en", long) as page:
        open_search(page)
        page.locator(".ansAt span").wait_for()
        ask(page)
        box = page.locator(".ansBox")
        expect(box.locator("strong")).to_have_text("Bold 1")
        expect(box.locator("p code")).to_have_text("<i>x[0]</i>")
        expect(box.locator("ul li")).to_have_count(2)
        expect(box.locator("ol li")).to_have_attribute("value", "3")
        expect(box.locator("pre code")).to_contain_text("<script>")
        expect(box).to_contain_text("see the guide.")
        assert "javascript:" not in box.inner_text()
        assert box.locator("a, img, script, i").count() == 0
        assert page.evaluate("window.harmed") is None
        # The second piece did not fit, so its number is not a source.
        expect(box.locator(".ansMark")).to_have_count(1)
        expect(box).to_contain_text("Only the first 1 of the 2 found pieces")


def test_a_slow_answer_can_be_stopped(tmp_path, browser, standin):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    (tmp_path / ".icebrewer").mkdir()
    item = dict(name="ai", kind="ai", endpoint=standin.url, model="m")
    (tmp_path / ".icebrewer/connections.json").write_text(
        json.dumps(dict(items={"ai": item}, catalog="local", ai="ai"))
    )
    standin.delay = 600
    with editor(tmp_path, browser, "en", FOUND) as page:
        open_search(page)
        page.locator(".ansAt span").wait_for()
        ask(page)
        # The pieces are there while the answer is still being written.
        page.locator("#hits .hit").nth(1).wait_for()
        assert standin.arrived.wait(60)
        assert "Writing the answer" in page.inner_text(".ansBox")
        page.click(".ansBox button")
        assert page.inner_text(".ansBox") == "The answer was stopped"

        page.goto(page.url.split("?")[0] + "connections")
        row = page.locator("#ais section")
        row.wait_for()
        assert f"AI · {standin.url}" in row.inner_text()
        assert row.locator("button").count() == 2  # No form for it here.


def test_a_late_model_list_is_not_for_another_choice(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        held = []
        page.route("**/ai_models", lambda route: held.append(route))
        open_search(page)
        with page.expect_request("**/ai_models"):
            page.click('[data-mode="answer"]')
        page.check('#aiPick input[value="own"]')
        with page.expect_event("requestfinished", lambda r: "ai_models" in r.url):
            held[0].fulfill(json={"models": ["of-this-computer"]})
        page.evaluate(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
        )
        assert page.input_value("#aiModel") == ""
        assert page.text_content("#aiSaid") == ""


def test_make_a_check_again_after_a_preview_came_between(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    listed = {"kept": [], "questions": 2, "file": "k.csv"}
    with editor(tmp_path, browser, "en") as page:
        made, previews = [], []
        page.route("**/kept_list", lambda route: route.fulfill(json=listed))
        page.route("**/eval", lambda route: made.append(route))
        page.route("**/flow", lambda route: previews.append(route))
        open_search(page)
        button = page.locator("#keptMake")
        with page.expect_request("**/eval"):
            button.click()
        with page.expect_request("**/flow"):
            page.click("#verify")
        made[0].fulfill(json={"found": 1})
        previews[0].fulfill(json={"error": "no"})
        page.locator("#report .error").wait_for()
        page.click("#closeReport")
        page.locator("#keptMake:not([aria-disabled])").wait_for(timeout=60_000)
        with page.expect_request("**/eval"):
            button.click()


def test_a_late_kept_list_does_not_mark_the_next_search(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")

    def hit(path):
        return {"path": path, "text": path, "page": None, "heading": None}

    def search(route):
        path = route.request.post_data_json["query"] + ".txt"
        route.fulfill(json={"hits": [hit(path)], "words": []})

    with editor(tmp_path, browser, "en") as page:
        held = []

        def listed(route):
            if route.request.post_data_json.get("question") == "first":
                return held.append(route)
            route.fulfill(json={"kept": [], "questions": 0, "file": "k.csv"})

        page.route("**/search", search)
        page.route("**/kept_list", listed)
        open_search(page)
        with page.expect_request(
            lambda r: "kept_list" in r.url and "question" in r.post_data_json
        ):
            ask(page, "first")
        ask(page, "second")
        page.locator('#hits [data-document="second.txt"]').wait_for()
        # The first question's list has a document of its own result kept.
        with page.expect_event("requestfinished", lambda r: r == held[0].request):
            held[0].fulfill(
                json={"kept": ["first.txt"], "questions": 1, "file": "k.csv"}
            )
        page.evaluate(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
        )
        button = page.locator('#hits [data-document="second.txt"]')
        assert button.get_attribute("aria-disabled") is None


def test_a_late_keep_does_not_mark_the_next_search(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")

    def search(route):
        path = route.request.post_data_json["query"] + ".txt"
        hit = {"path": path, "text": path, "page": None, "heading": None}
        route.fulfill(json={"hits": [hit], "words": []})

    def listed(route):
        kept = route.request.post_data_json.get("question") == "first"
        kept = ["first.txt"] if kept and held else []
        route.fulfill(json={"kept": kept, "questions": 0, "file": "k.csv"})

    with editor(tmp_path, browser, "en") as page:
        held = []
        page.route("**/search", search)
        page.route("**/kept_list", listed)
        page.route("**/keep", lambda route: held.append(route))
        open_search(page)
        ask(page, "first")
        with page.expect_request("**/keep"):
            page.locator('#hits [data-document="first.txt"]').click()
        ask(page, "second")
        page.locator('#hits [data-document="second.txt"]').wait_for()
        with page.expect_event("requestfinished", lambda r: r == held[0].request):
            held[0].fulfill(json={"state": "saved", "file": "k.csv"})
        page.wait_for_load_state("networkidle")
        page.evaluate(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
        )
        button = page.locator('#hits [data-document="second.txt"]')
        assert button.get_attribute("aria-disabled") is None


# A run which needs no model, and a search which says what the table holds now.
RUNS = """
from icebrewer import retrieval, vectors
vectors.make = lambda model, pending, root: (
    {text: [0.1] * model.dimension for text in pending}, 0)
retrieval.search = lambda cat, table, question: [
    {'distance': 0.1, 'path': 'a.md', 'piece_id': str(i), 'text': row['text']}
    for i, row in enumerate(cat.load_table(table).scan().to_arrow().to_pylist())]
"""


@pytest.mark.usefixtures("local_tokenizer")
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_run_elsewhere_takes_the_found_pieces_away(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text(
        JOB.replace("mode: upsert", "mode: overwrite").split("    key:")[0], encoding="utf-8"
    )
    (tmp_path / "docs").mkdir()
    source = tmp_path / "docs" / "a.md"
    source.write_text("# A\n\nold text.\n", encoding="utf-8")
    with editor(tmp_path, browser, lang, RUNS) as page:
        # A Run chooses no step: the copies are under the one the person pressed.
        page.locator("#cv .n").last.click()
        page.click("#go")
        expect(page.locator(".sn[data-s]")).to_have_count(1, timeout=60_000)
        open_search(page)
        ask(page)
        expect(page.locator("#hits")).to_contain_text("old text")
        source.write_text("# A\n\nnew text.\n", encoding="utf-8")
        other = page.context.new_page()
        other.goto(page.url)
        other.locator("#cv .n").last.click()
        other.click("#go")
        other.locator(".sn[data-s]").nth(1).wait_for(state="attached")
        expect(page.locator(".sn[data-s]")).to_have_count(0)
        expect(page.locator("#hits .hit")).to_have_count(0, timeout=60_000)
        ask(page)
        expect(page.locator("#hits")).to_contain_text("new text")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_an_undone_table_name_takes_the_found_pieces_away(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    with editor(tmp_path, browser, lang, FOUND) as page:
        page.locator(".n[data-k=publish]").click()
        page.fill("#newName", "renamed")
        page.keyboard.press("Tab")
        page.click('#ins [data-b="search"]')
        ask(page)
        expect(page.locator("#hits .hit")).to_have_count(2)
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press("ControlOrMeta+z")
        expect(page.locator("#nm")).to_have_value("help.documents")
        expect(page.locator("#hits .hit")).to_have_count(0)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_silent_server_is_named_and_can_be_asked_again(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    with editor(tmp_path, browser, lang, FOUND) as page:
        page.route(
            "**/ai",
            lambda route: route.fulfill(
                json={"ai": {"local": True, "model": "m", "host": "h"}, "presets": {}}
            ),
        )
        open_search(page)
        page.locator(".ansAt span").wait_for()
        said = i18n.strings(lang)["serverDown"]
        page.route("**/search", lambda route: route.abort())
        for _ in range(2):
            ask(page)
            expect(page.locator("#hits")).to_have_text(said)
        page.unroute("**/search")
        page.route("**/answer", lambda route: route.abort())
        for _ in range(2):
            ask(page)
            expect(page.locator(".ansBox")).to_have_text(said)
        assert page.locator("#hits .hit").count() == 2
