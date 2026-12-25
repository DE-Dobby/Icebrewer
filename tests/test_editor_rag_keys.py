"""The editor keeps cite and remove_missing, for which it has no control yet."""

from editor_core import undo
from editor_panels import press_save as save
from test_editor_menus import browser, editor  # noqa: F401 - shared fixture
from test_editor_table import settings

from icebrewer.pipeline import parse

JOB = """collect:
  docs: docs/*.md
transform:
  pieces: {from: docs, split: 500, overlap: 1, cite: true}
serve:
  help.documents:
    from: pieces
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    remove_missing: 20%
"""


def test_saved_again(tmp_path, browser):  # noqa: F811
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n\ntext.")
    (tmp_path / "orders.yaml").write_text(JOB)
    path = tmp_path / "orders.yaml"
    with editor(tmp_path, browser, "en") as page:
        settings(page, "pieces")
        page.fill('[data-c="0"]', "300")
        save(page)
        assert path.read_text() == JOB.replace("split: 500", "split: 300")
        # Another load type chosen for a moment loses nothing.
        settings(page)
        page.click("[data-load=overwrite]")
        page.click("[data-load=incremental]")
        settings(page, "pieces")
        page.fill('[data-c="0"]', "250")
        save(page)
        steps = parse(path.read_text())
        assert steps["serve"]["help.documents"]["remove_missing"] == "20%"
        assert steps["transform"]["pieces"]["cite"] is True
        # Undo and redo keep both.
        settings(page, "pieces")
        page.fill('[data-c="0"]', "200")
        # Undo and redo, by the keys.
        undo(page)
        settings(page, "pieces")
        assert page.input_value('[data-c="0"]') == "250"
        undo(page, redo=True)
        save(page)
        steps["transform"]["pieces"]["split"] = 200
        assert parse(path.read_text()) == steps
        # Saved as another load type, it goes with the key.
        settings(page)
        page.click("[data-load=overwrite]")
        save(page)
        assert "remove_missing" not in path.read_text()
