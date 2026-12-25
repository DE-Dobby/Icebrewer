"""The screen of the documents which went in, and the setting which skips one."""

import os
from pathlib import Path

import pytest
from editor_core import idle
from editor_panels import press_save
from test_editor_menus import browser, editor  # noqa: F401 - shared fixture

from icebrewer import i18n, jobs

JOB = """collect:
  docs:
    path: docs/*
    unreadable: skip
transform:
  pieces: {from: docs, split: 500}
serve:
  help.documents:
    from: pieces
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    remove_missing: true
"""


def project(root):
    docs = root / "docs"
    docs.mkdir()
    for i in range(10):
        (docs / f"same-{i}.md").write_text(f"Notice {i} stays.")
    (docs / "contract.txt").write_text("The contract.")
    (docs / "refund.md").write_text("Refunds take seven days.")
    (docs / "old.md").write_text("Old notice.")
    (root / "orders.yaml").write_text(JOB)
    jobs.run(root, root / "orders.yaml")
    (docs / "contract.txt").write_bytes(b"caf\xe9")
    (docs / "refund.md").write_text("Refunds take five days.")
    (docs / "coupon.md").write_text("Coupons end in May.")
    (docs / "old.md").unlink()


def picture(page, name):
    if folder := os.environ.get("ICEBREWER_SCREENSHOTS"):
        page.wait_for_timeout(300)  # for the eye only: let it finish painting
        page.screenshot(path=Path(folder) / f"{name}.png")


@pytest.mark.parametrize("lang,width", [("ko", 900), ("en", 1280)])
def test_the_documents_of_a_table(tmp_path, browser, lang, width):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    jobs.run(tmp_path, tmp_path / "orders.yaml")
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": width, "height": 800})
        page.locator(".n", has_text="help.documents").click()
        card = page.locator("#documents")
        card.wait_for()
        assert card.locator("h3").inner_text() == t["docTitle"].format(total=14)
        counts = card.locator(".docCounts button")
        assert counts.all_inner_texts() == [
            f"{t['docNew']} 1",
            f"{t['docChanged']} 1",
            f"{t['docSame']} 10",
            f"{t['docRemoved']} 1",
            f"{t['docUnreadable']} 1",
        ]
        rows = card.locator("li")
        assert rows.count() == 4
        assert "contract.txt" in rows.first.inner_text()
        assert "UTF-8" in rows.first.inner_text()
        assert t["docKept"].format(count=1) in rows.first.inner_text()
        card.scroll_into_view_if_needed()
        picture(page, f"{lang}-{width}-run")

        # A count filters the list, from the keyboard too.
        button = card.locator('.docCounts [data-state="same"]')
        button.focus()
        page.keyboard.press("Enter")
        assert rows.count() == 10
        assert button.get_attribute("aria-pressed") == "true"
        assert page.locator('.docCounts [data-state="same"]:focus').count()
        page.keyboard.press("Space")
        assert rows.count() == 4
        card.locator("[data-fold]").focus()
        page.keyboard.press("Enter")
        assert rows.count() == 14
        picture(page, f"{lang}-{width}-open")
        card.locator("[data-fold]").click()

        # A preview says what the next run would do.
        (tmp_path / "docs/later.md").write_text("Added after the run.")
        page.locator("#verify").click()
        page.locator("#flowAll").click()
        page.locator("#report [data-view=documents]").click()
        preview = page.locator("#report .docCard")
        preview.wait_for()
        assert preview.locator("h3").inner_text() == t["docTitle"].format(total=14)
        preview.locator('[data-state="unreadable"]').first.click()
        assert preview.locator("li").count() == 1
        picture(page, f"{lang}-{width}-preview")
        page.locator("#closeReport").click()
        page.locator("#documents .docCounts button", has_text=t["docNew"]).wait_for()
        picture(page, f"{lang}-{width}-previewed-step")

        page.locator(".n", has_text="docs").first.click()
        page.locator('[data-b="cfg"]').click()
        switch = page.locator("#docSkip")
        assert switch.is_checked()
        switch.scroll_into_view_if_needed()
        picture(page, f"{lang}-{width}-setting")
        path = page.locator('.fs [data-c="0"]')
        path.fill("data/*.csv")
        assert switch.is_checked()
        path.fill("data/orders.csv")
        assert not switch.is_visible()
        path.fill("docs/*")
        assert switch.is_visible()
        switch.focus()
        page.keyboard.press("Space")
        assert not switch.is_checked()
        # A job which stops cannot be saved while a document is damaged.
        (tmp_path / "docs/contract.txt").write_text("The contract.")
        press_save(page)
        idle(page)
        assert "unreadable: stop" in (tmp_path / "orders.yaml").read_text()
        switch.check()
        press_save(page)
        idle(page)
        assert "unreadable: skip" in (tmp_path / "orders.yaml").read_text()
