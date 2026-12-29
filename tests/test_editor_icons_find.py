"""The search box of a job too large to fit is on its cards again after the
icon view, also when something was chosen there."""
# ruff: noqa: F811

import pytest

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
        page.locator(".vb > .topLeft > #finder #findStep").wait_for()
        page.click("#switchView")
        page.locator("#overview .cells [data-step='s2']").click()
        page.locator("#ins #nm").wait_for()
        page.click("#switchView")
        page.locator(".vb > .topLeft > #finder #findStep").wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_each_icon_of_the_narrow_icon_view_has_a_name(tmp_path, browser, lang):
    large_job(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.locator(".vb > .topLeft > #finder #findStep").wait_for()
        page.evaluate("document.querySelector('#memory')?.close()")
        page.click("#switchView")
        page.locator("#overview .cells [data-step='s2']").wait_for()
        page.set_viewport_size({"width": 390, "height": 800})
        # A button or a link which shows no word says what it is, to a pointer too.
        unnamed = page.evaluate("""() => [...document.querySelectorAll('button, a')]
            .filter(e => e.getClientRects().length && !/\\p{L}{2}/u.test(e.innerText))
            // Without another name the title is the accessible name, too.
            .filter(e => !e.title)
            .map(e => e.outerHTML.slice(0, 80))""")
        assert not unnamed
