"""The search box of a job too large to fit is on its cards again after the
icon view, also when something was chosen there."""
# ruff: noqa: F811

from editor_core import browser, editor  # noqa: F401  (browser is a fixture)


def large_job(root):
    lines = ["collect: {orders: orders.csv}", "transform:"]
    last = "orders"
    for i in range(30):
        lines.append(f'  s{i}: {{from: {last}, filter: "amount > 0"}}')
        last = f"s{i}"
    lines += ["serve:", f"  qa.big: {{from: {last}, mode: overwrite}}", ""]
    (root / "orders.yaml").write_text("\n".join(lines))
    (root / "orders.csv").write_text("id,amount\n1,10\n")


def test_find_after_the_icons(tmp_path, browser):
    large_job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.locator(".vb > #finder #findStep").wait_for()
        page.click("#switchView")
        page.locator("#overview .cells [data-step='s2']").click()
        page.locator("#ins #nm").wait_for()
        page.click("#switchView")
        page.locator(".vb > #finder #findStep").wait_for()
