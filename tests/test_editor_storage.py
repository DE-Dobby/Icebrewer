"""The pages work where the browser blocks or has filled its storage."""
# ruff: noqa: F811

from pathlib import Path

import pytest

from editor_core import browser, editor, until  # noqa: F401  (browser is a fixture)

BLOCKED = """for (const name of ["localStorage", "sessionStorage"])
  Object.defineProperty(window, name, { get() { throw new DOMException("", "SecurityError") } });"""
FULL = 'Storage.prototype.setItem = () => { throw new DOMException("", "QuotaExceededError") };'


@pytest.mark.parametrize("storage", [BLOCKED, FULL], ids=["blocked", "full"])
def test_without_storage(tmp_path, browser, storage):
    source = Path(__file__).resolve().parents[1] / "examples/orders.csv"
    (tmp_path / "orders.csv").write_bytes(source.read_bytes())
    with editor(tmp_path, browser, "en") as page:
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script(storage)
        page.reload()
        page.locator('.n[data-k="paid"]').click()
        page.locator('[data-b="cfg"]').click()
        page.fill("#nm", "Kept")
        page.press("#nm", "Tab")
        page.locator("#draftKept", has_text="Draft saved").wait_for(state="attached")
        page.reload()
        page.locator(".n", has_text="Kept").wait_for()
        page.click("#gear")
        page.locator(".mn #lang").click()
        page.locator('html[lang="ko"]').wait_for()
        page.locator(".n", has_text="Kept").wait_for()
        page.click("#save")
        job = tmp_path / "orders.yaml"
        until(page, lambda: "Kept" in job.read_text(encoding="utf-8"))
        assert not errors
