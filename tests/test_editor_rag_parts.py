"""The screen which chooses the part of a document to read.

The program's answers are given by the test, so only the page is exercised here."""

import json

import pytest

from editor_core import refocus, steps
from test_editor_menus import browser, editor  # noqa: F401 - shared fixture
from test_parts import CONTRACT, para, word

from icebrewer import i18n

JOB = """collect:
  docs: docs/*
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
# One white pixel: the box is placed by shares of the page, whatever the picture.
PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8/5+hHgAHggJ/PchI7wAAAABJRU5ErkJggg=="
)
FILES = ["docs/a.pdf", "docs/b.docx"]
# Long enough for a busy machine: nothing here is about speed.
WAIT = 60000
OUTLINES = {
    "docs/a.pdf": {"kind": "pdf", "pages": 300, "size": [600, 800]},
    "docs/b.docx": {
        "kind": "docx",
        "blocks": [
            {"id": "h", "type": "heading", "level": 1, "text": "Cancel"},
            {"id": "p", "type": "text", "level": 0, "text": "Write a month ahead."},
        ],
    },
}


def answers(page, asked):
    def reply(route):
        action = route.request.url.rsplit("/", 1)[1]
        body = route.request.post_data_json
        asked.append((action, body))
        answer = {
            "part-files": lambda: {"files": FILES},
            "outline": lambda: OUTLINES[body["path"]],
            "page-image": lambda: {"png": PNG},
            "read-parts": lambda: {"text": "read by the program", "missing": []},
        }[action]()
        route.fulfill(json=answer)

    for action in ("part-files", "outline", "page-image", "read-parts"):
        page.route(f"**/{action}", reply)


def chosen(page):
    """The parts as the job would be saved now."""
    return steps(page)["docs"].get("parts")


def drawn_box(page):
    """The first box on the sheet, in shares of the page."""
    left, top, width, height = page.locator(".ptBox").first.evaluate(
        "e=>['left','top','width','height'].map(n=>parseFloat(e.style[n])/100)"
    )
    return [left, top, left + width, top + height]


def read_for(page, act):
    """What the program is asked to read after an act on the sheet."""
    with page.expect_request("**/read-parts") as asked:
        act()
    return asked.value.post_data_json["choice"]


def open_step(page):
    page.locator('.n[data-k="docs"]').click()
    page.locator(".ptRow").first.wait_for()


def choose(page, name):
    word = i18n.strings("en")["ptChoose"]
    page.get_by_role("button", name=f"{word} {name}").click()


def test_box_by_mouse_touch_and_keyboard(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB)
    words = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        page.set_default_timeout(WAIT)
        asked = []
        answers(page, asked)
        open_step(page)
        choose(page, "a.pdf")
        sheet = page.locator(".ptPage")
        sheet.locator("canvas").wait_for()
        # The text of the whole file is read first. It makes the panel longer,
        # and a scrollbar which takes room then moves the sheet.
        page.locator("#ptDialog pre").wait_for()
        sheet.scroll_into_view_if_needed()
        frame = sheet.bounding_box()

        def at(x, y):
            return frame["x"] + frame["width"] * x, frame["y"] + frame["height"] * y

        def draw():
            page.mouse.move(*at(0.2, 0.2))
            page.mouse.down()
            page.mouse.move(*at(0.6, 0.5), steps=4)
            page.mouse.up()

        asked_box = read_for(page, draw)["box"]
        drawn = drawn_box(page)
        # What is asked for is what is drawn.
        assert all(abs(a - b) < 0.0002 for a, b in zip(asked_box, drawn))
        assert all(abs(a - b) < 0.01 for a, b in zip(drawn, [0.2, 0.2, 0.6, 0.5]))
        page.keyboard.press("ArrowRight")
        page.keyboard.press("Shift+ArrowDown")
        moved = drawn_box(page)
        assert abs(moved[0] - drawn[0] - 0.01) < 0.001
        assert abs(moved[3] - drawn[3] - 0.01) < 0.001
        # A finger pulls the corner.
        touch = page.context.new_cdp_session(page)
        corner = at(moved[2], moved[3])
        for kind, point in (
            ("touchStart", corner),
            ("touchMove", at(0.8, 0.7)),
            ("touchEnd", None),
        ):
            touch.send(
                "Input.dispatchTouchEvent",
                {
                    "type": kind,
                    "touchPoints": [{"x": point[0], "y": point[1]}] if point else [],
                },
            )
        assert drawn_box(page)[2] > 0.75
        # Boxes of one page stand beside the box of every page.
        page.get_by_role("button", name=words["ptThisPage"]).click()
        remove = page.get_by_role("button", name=words["ptRemoveBox"])
        removed = read_for(page, remove.click)
        assert removed["pages"]["1"] == []
        assert removed["box"]
        follow = page.get_by_role("button", name=words["ptFollow"])
        assert not read_for(page, follow.click).get("pages")
        page.get_by_role("button", name=words["ptEveryPage"]).click()
        page.locator(".ptBox").focus()
        # No request follows Delete, so the reading below is not looked at here.
        page.keyboard.press("Delete")
        assert not page.locator(".ptBox").count()
        assert remove.is_disabled()
        # The box stays within the page in a narrow window, as at a large zoom.
        add = page.get_by_role("button", name=words["ptAddBox"])
        # Nothing of what was drawn before stays beside the new box.
        assert read_for(page, add.click) == {"box": [0.1, 0.1, 0.9, 0.9]}
        page.set_viewport_size({"width": 420, "height": 500})
        inside = page.locator(".ptBox").bounding_box()
        outer = sheet.bounding_box()
        assert outer["width"] <= 420
        assert outer["x"] <= inside["x"]
        assert inside["x"] + inside["width"] <= outer["x"] + outer["width"] + 1
        # Of 300 pages only the one in sight was asked for.
        assert [b["page"] for a, b in asked if a == "page-image"] == [1]
        page.locator("#ptDialog pre").wait_for()
        assert page.locator("#ptDialog pre").inner_text() == "read by the program"


def test_choice_is_kept_undone_and_named_after_a_stop(tmp_path, browser):  # noqa: F811
    # A choice for a file which is no longer there, as an older job may hold.
    gone = {"docs/gone.pdf": {"box": [0, 0, 1, 1]}}
    (tmp_path / "orders.yaml").write_text(
        JOB.replace("docs: docs/*", f"docs: {{path: docs/*, parts: {json.dumps(gone)}}}")
    )
    words = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        page.set_default_timeout(WAIT)
        answers(page, [])
        open_step(page)
        choose(page, "b.docx")
        page.get_by_role("checkbox", name="Cancel").check()
        under = page.get_by_role("checkbox", name="Write a month ahead.")
        assert under.is_checked() and under.is_disabled()
        page.get_by_role("button", name=words["ptUse"], exact=True).click()
        both = {**gone, "docs/b.docx": {"blocks": ["h"]}}
        assert chosen(page) == both
        page.keyboard.press("ControlOrMeta+z")
        assert chosen(page) == gone
        page.keyboard.press("ControlOrMeta+Shift+z")
        assert chosen(page) == both
        # A file which is gone keeps its choice until the user removes it.
        open_step(page)
        page.get_by_text(words["ptGone"]).wait_for()
        page.get_by_role("button", name=words["ptForget"]).click()
        assert chosen(page) == {"docs/b.docx": {"blocks": ["h"]}}
        page.route(
            "**/run",
            lambda route: route.fulfill(
                json={
                    "error": "A chosen part is not there",
                    "missing_parts": {"file": "docs/b.docx", "parts": ["3. End"]},
                }
            ),
        )
        page.click("#go")
        stop = page.locator(".ptStop")
        stop.wait_for()
        said = words["ptStopped"].format(file="b.docx", part="3. End")
        assert said in stop.inner_text()
        stop.get_by_role("button", name=words["ptAgain"]).click()
        page.get_by_role("checkbox", name="Cancel").wait_for()


REAL = """collect:
  docs: docs/*
transform:
  pieces: {from: docs, split: 500}
serve:
  help.documents:
    from: pieces
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
"""


def test_the_program_reads_keeps_and_misses_a_part(tmp_path, browser):  # noqa: F811
    """With the program's own answers, from the choice to a run which stops."""
    words = i18n.strings("en")
    (tmp_path / "orders.yaml").write_text(REAL)
    (tmp_path / "docs").mkdir()
    contract = tmp_path / "docs" / "b.docx"
    word(contract, CONTRACT)
    with editor(tmp_path, browser, "en") as page:
        page.set_default_timeout(WAIT)
        open_step(page)
        choose(page, "b.docx")
        page.get_by_role("checkbox", name="3. 해지").check()
        said = page.locator("#ptDialog pre")
        said.wait_for()
        read = said.inner_text()
        assert "3. 해지" in read and "2. 기간" not in read
        # A table is shown as its cells, not as the Markdown it is read as.
        assert page.locator(".ptBlock td").count() == 4
        assert "|" not in page.locator(".ptBlocks .ptBlocks").inner_text()
        page.get_by_role("button", name=words["ptUse"], exact=True).click()
        with page.expect_response("**/save") as saved:
            page.click("#save")
        assert not saved.value.json().get("error"), saved.value.json()
        assert "parts:" in (tmp_path / "orders.yaml").read_text()
        page.reload()
        open_step(page)
        assert list(chosen(page)) == ["docs/b.docx"]
        with page.expect_response("**/run") as ran:
            page.click("#go")
        assert "missing_parts" not in ran.value.json()
        page.locator("#go:enabled").wait_for()
        assert not page.locator(".ptStop").count()
        word(contract, para("계약서", "H1") + para("Nothing else."))
        page.click("#go")
        stop = page.locator(".ptStop")
        stop.wait_for()
        assert words["ptStopped"].format(file="b.docx", part="계약서 > 3. 해지") in (
            stop.inner_text()
        )
        stop.get_by_role("button", name=words["ptAgain"]).click()
        page.locator("#ptDialog .ptWarn").first.wait_for()


def test_a_list_which_could_not_be_read_is_read_again(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/a.md").write_text("# T\n\nOne sentence.\n")
    with editor(tmp_path, browser, "en") as page:
        page.route("**/part-files", lambda sent: sent.abort(), times=1)
        page.locator('.n[data-k="docs"]').click()
        page.locator(".ptWarn").wait_for()
        refocus(page)
        page.locator(".ptRow").first.wait_for()
        assert not page.locator(".ptWarn").count()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_files_listed_follow_a_path_put_back_by_undo(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "docs").mkdir()
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")

    def reply(route):
        path = json.dumps(route.request.post_data_json)
        name = "other/c.docx" if "other/" in path else "docs/a.pdf"
        route.fulfill(json={"files": [name]})

    with editor(tmp_path, browser, lang) as page:
        page.route("**/part-files", reply)
        page.locator(".n[data-k=docs]").click()
        page.click('[data-b="cfg"]')
        listed = page.locator("#ins")
        listed.get_by_text("a.pdf").wait_for()
        page.locator('#ins [data-c="0"]').fill("other/*")
        page.locator('#ins [data-c="0"]').press("Tab")
        listed.get_by_text("c.docx").wait_for()
        page.locator("#ins").click(position={"x": 2, "y": 2})
        page.keyboard.press("ControlOrMeta+z")
        listed.get_by_text("a.pdf").wait_for()
        assert page.locator('#ins [data-c="0"]').input_value() == "docs/*"
