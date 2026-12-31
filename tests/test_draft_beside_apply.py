"""An unfinished row stays when a command only registers the job."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from editor_core import browser, editor  # noqa: F401  (browser is a fixture)
from test_editor_filter import pick_column, project, settings


def apply(tmp_path):
    env = dict(
        os.environ,
        HOME=str(tmp_path),
        PYTHONPATH=str(Path(__file__).resolve().parents[1]),
        ICEBREWER_CATALOG="local",
        PYICEBERG_HOME=str(tmp_path),
    )
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from icebrewer.cli import main; main()",
            "apply",
            "orders.yaml",
        ],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
    )


@pytest.mark.parametrize("when", ["open", "reopened"])
def test_an_unfinished_row_beside_apply(tmp_path, browser, when):  # noqa: F811
    project(tmp_path, '"id" > 0')
    before = (tmp_path / "orders.yaml").read_text()
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        page.click('[data-f="add"]')
        with page.expect_response("**/draft_put"):
            pick_column(page, 1, "region")
        page.wait_for_timeout(1500)  # the draft of the chosen column
        if when == "reopened":
            url = page.url
            other = page.context.new_page()
            page.close()
            apply(tmp_path)
            page = other
            page.goto(url)
            page.locator(".n[data-k=paid]").wait_for()
        else:
            page.evaluate("document.activeElement.blur()")
            apply(tmp_path)
        page.wait_for_timeout(8000)
        assert (tmp_path / "orders.yaml").read_text() == before  # nothing was saved
        said = [
            l for l in page.locator("body").inner_text().splitlines() if "Saved" in l
        ]
        if not page.locator('[data-f="0:col"]').count():
            settings(page)
        assert page.locator('[data-f="1:col"]').count(), f"row gone; page says {said}"


def test_the_same_edit_in_the_file_beside_an_unfinished_row(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, '"id" > 0')
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        page.click('[data-f="add"]')
        with page.expect_response("**/draft_put"):
            pick_column(page, 1, "region")
        page.wait_for_timeout(1500)
        page.evaluate("document.activeElement.blur()")
        # The file comes to write what the page would, without the second row.
        path = tmp_path / "orders.yaml"
        path.write_text(path.read_text() + "\n# same steps\n")
        dialog = page.locator("#conflict[open]")
        page.click("#compareChanged", timeout=60_000)
        expect(dialog).to_contain_text("only your draft holds")
        expect(page.locator('[data-f="1:col"]')).to_have_count(1)
