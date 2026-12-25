"""The screens which start a document search: the folder, the pieces, AI tools."""

import json
import shlex

from editor_core import keys, undo
from editor_panels import Drafts
from test_editor_menus import browser, editor  # noqa: F401 - shared fixture
from test_parts import para, word

from icebrewer import searchstart, step_action


def documents(tmp_path):
    folder = tmp_path / "my docs"
    (folder / "old").mkdir(parents=True)
    (folder / "a.md").write_text("# Title\n\nFirst one. Second one. Third one.\n")
    (folder / "b.txt").write_text("Plain words here.\n")
    word(folder / "c.docx", para("Words of a Word file."))
    for name in ("d.hwp", "e.png", "f.doc", ".hidden.md"):
        (folder / name).write_bytes(b"x")
    return folder


def test_a_folder_is_counted_and_nothing_is_created(tmp_path):
    documents(tmp_path)
    found = searchstart.folder(tmp_path, tmp_path, "my docs", "help.documents")
    assert [(f["kind"], f["count"]) for f in found["files"]] == [
        ("docx", 1),
        ("md", 1),
        ("txt", 1),
    ]
    assert found["path"] == "my docs/*.{md,markdown,txt,pdf,docx,pptx}"
    assert found["skipped"] == {"doc": 1, "hwp": 1, "image": 1}
    assert found["folders"] == 1 and not found["taken"]
    assert not (tmp_path / ".icebrewer").exists()
    assert searchstart.folder(tmp_path, tmp_path, "gone")["problem"] == "missing"


def test_the_command_is_quoted(tmp_path):
    root = tmp_path / "내 문서 it's"
    root.mkdir()
    made = searchstart.ai_tools(root, "help.documents")
    words = shlex.split(made["code"])
    assert words[:5] == ["claude", "mcp", "add", "docs", "--"]
    assert words[-4:] == ["mcp", "help.documents", "--root", str(root.resolve())]
    server = json.loads(made["settings"])["mcpServers"]["docs"]
    assert [server["command"], *server["args"]] == words[5:]


def test_pieces_say_what_they_repeat():
    import pyarrow as pa

    table = pa.table(
        dict(
            path=["a", "a", "b"],
            position=[0, 1, 0],
            char_start=[0, 4, 0],
            char_end=[8, 12, 3],
            text=["abcdefgh", "efghijkl", "xyz"],
        )
    )
    answer = step_action.pieces(table, None, 2)
    assert (answer["total"], answer["longest"], answer["matching"]) == (3, 8, 3)
    assert [(c["repeated"], c["text"]) for c in answer["cards"]] == [
        ("", "abcdefgh"),
        ("efgh", "ijkl"),
    ]
    one = step_action.pieces(table, "b", 50)
    assert one["matching"] == 1 and one["documents"] == [["a", 2], ["b", 1]]


def test_one_dialog_makes_the_steps_and_one_undo_takes_them(tmp_path, browser):  # noqa: F811
    documents(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        before = keys(page)
        page.locator('.lb[data-g="Transform"]').click()
        page.locator('[data-t="docsearch"]').click()
        page.locator("#dsFolder").fill("my docs")
        page.locator("#dsMake:enabled").wait_for()
        said = page.locator("#dsDialog").inner_text()
        assert "3 documents" in said and "docx: 1" in said and "images: 1" in said
        page.locator("#dsMake").click()
        page.locator(".pcCard").first.wait_for()
        made = [s for k, s in drafts.steps().items() if k not in before]
        assert [s["type"] for s in made] == [
            "file", "split", "embed", "load",
        ]  # fmt: skip
        assert [made[1][k] for k in ("split", "overlap", "cite")] == [500, 1, True]
        assert made[3]["replace_by"] == "document_id"
        assert made[3]["remove_missing"] == "20%"
        assert made[3]["key"] == ["document_id", "piece_id"]
        assert "Pieces: 3" in page.locator("#pieces").inner_text()
        assert "Press Run" in page.locator("#pieces").inner_text()
        # Also once the page knows of no state of the new steps: an undo and a
        # redo drop what it knew.
        chosen_card = page.locator("#cv .n.s")
        shown = chosen_card.get_attribute("data-k")
        undo(page)
        assert keys(page) == before
        undo(page, redo=True)
        page.locator(f'#cv .n[data-k="{shown}"]').click()
        page.locator(".pcCard").first.wait_for()
        assert "Press Run" in page.locator("#pieces").inner_text()
        # The switch of an unreadable document is there for a Word file too.
        source = page.locator("#cv .n", has_text="File documents")
        assert "documents" in source.inner_text()
        assert "*.{" not in source.inner_text()
        source.click()
        page.click('#ins [data-b="cfg"]')
        assert page.locator("#docSkip").is_checked()
        assert page.locator("#docSkip").is_visible()
        undo(page)
        assert keys(page) == before
