"""The answer above the found pieces, and the choice of the AI which writes it."""

import json
import threading

import pytest
from test_answers import Standin
from test_editor_menus import browser, editor  # noqa: F401 - shared fixture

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


def open_search(page):
    page.evaluate("selectStep(Object.keys(N).find(k=>N[k].t==='load'))")
    page.click('#ins [data-b="search"]')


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
        row = page.locator("#items section")
        row.wait_for()
        assert f"AI · {standin.url}" in row.inner_text()
        assert row.locator("button").count() == 2  # No form for it here.
