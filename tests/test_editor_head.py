"""The editor's header where it is full: the name of the job stays readable."""
# ruff: noqa: F811  (fixtures of another test file)

import pytest

from editor_core import editor
from icebrewer import i18n, jobs
from test_editor_menus import browser  # noqa: F401

JOB = """name: {name}
{run_date}collect:
  orders: orders.csv
transform:
  paid:
    from: orders
    filter: amount > 0
serve:
  shop.orders:
    from: paid
    mode: overwrite
"""
CUT = """() => {
  const top = document.querySelector('.top'), name = top.querySelector('.wf');
  const right = top.getBoundingClientRect().right;
  return {
    name: name.scrollWidth > name.clientWidth,
    out: [...top.querySelectorAll('button')].filter(b => b.getClientRects().length
      && b.getBoundingClientRect().right > right + 1).map(b => b.id),
    height: top.getBoundingClientRect().height,
  };
}"""


def whole(page, state):
    for width in (1280, 1440, 1920):
        page.set_viewport_size(dict(width=width, height=800))
        found = page.evaluate(CUT)
        assert found == {"name": False, "out": [], "height": found["height"]}, (state, width)
        assert found["height"] < 60, (state, width)  # One line.


@pytest.mark.parametrize("dated", (True, False))
@pytest.mark.parametrize("lang, name", (("en", "Daily sales"), ("ko", "일별 매출")))
def test_the_name_of_a_job_stays_readable(tmp_path, browser, lang, name, dated):
    run_date = "run_date: {days_ago: 1, timezone: Asia/Seoul}\n" if dated else ""
    (tmp_path / "orders.csv").write_text("id,amount\n1,100\n")
    (tmp_path / "orders.yaml").write_text(JOB.format(name=name, run_date=run_date))
    jobs.apply(tmp_path, tmp_path / "orders.yaml", validate=False)
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n").first.wait_for()
        whole(page, "saved")
        page.locator(".lb").nth(1).click()
        page.get_by_role("menuitem", name=words["join"]).click()
        page.locator("#saveState:not(.clean)").wait_for()
        whole(page, "changed")
        # A failed run which can go on adds one more button.
        page.evaluate("document.getElementById('goResume').hidden = false")
        whole(page, "resume")
        page.on("dialog", lambda d: d.accept())
        page.goto(page.url.split("/?")[0].rstrip("/") + "/jobs")
        page.locator("#newJob").click()
        page.locator("#jobName").fill(name + " 2")
        page.locator("#submitJob:enabled").click()
        page.locator(".top .wf", has_text=name + " 2").wait_for()
        whole(page, "new")
