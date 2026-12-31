"""The table of the schedule tab keeps its words whole, and a job stands in it once."""

# ruff: noqa: F811

import pytest
from test_airflow_page import picture, timers  # noqa: F401
from test_editor_menus import browser, editor  # noqa: F401
from test_schedule_edit import tab
from test_schedule_screen import JOB, cli, project

LONG = "warehouse_inventory_reconciliation_by_region_daily"
# Every word of the table which stands on more lines than one. A word cut with
# dots is on one line.
SPLIT = """() => {
  const found = [];
  const walk = document.createTreeWalker(document.querySelector(".scTable"), NodeFilter.SHOW_TEXT);
  for (let node; (node = walk.nextNode());) {
    if (node.parentElement.closest(".sr")) continue;
    for (const word of node.data.matchAll(/[^\\s·,()]+/g)) {
      const range = document.createRange();
      range.setStart(node, word.index);
      range.setEnd(node, word.index + word[0].length);
      const tops = new Set([...range.getClientRects()].map((r) => Math.round(r.top)));
      // A path or a name of a table may break after a mark in it.
      if (tops.size > 1 && !/[_./-]/.test(word[0])) found.push(word[0]);
    }
  }
  return found;
}"""
ONE_LINE = """() => {
  const tall = (e) => e.getBoundingClientRect().height > 2 * parseFloat(getComputedStyle(e).fontSize) * 1.3;
  const bar = document.querySelector(".scHead").getBoundingClientRect();
  return [
    ...[...document.querySelectorAll(".scTable td:first-child > span")].filter(tall).map((e) => e.textContent),
    ...[...document.querySelectorAll(".scHead .bt")]
      .filter((e) => Math.abs((e.getBoundingClientRect().top + e.getBoundingClientRect().bottom) - (bar.top + bar.bottom)) > 12)
      .map((e) => e.textContent),
  ];
}"""
# What sticks out of its card.
WIDE = """() => {
  const table = document.querySelector(".scTable");
  return table.getBoundingClientRect().right - table.parentElement.getBoundingClientRect().right;
}"""


def scheduled(tmp_path):
    project(tmp_path)
    for name, mode in ((LONG, "overwrite"), ("sales_log", "append")):
        (tmp_path / f"{name}.yaml").write_text(
            JOB.replace("shop.out", "shop." + name[:12]).replace("overwrite", mode))
        cli(tmp_path, "apply", f"{name}.yaml")
    (tmp_path / "icebrewer-schedule.yaml").write_text(
        'timezone: Asia/Seoul\njobs:\n  nightly: {every: "15m"}\n'
        f'  {LONG}: {{weekdays: "03:00"}}\n  sales_log: {{daily: "03:00"}}\n')


@pytest.mark.parametrize("place", ["here", "airflow"])
@pytest.mark.parametrize("lang", ["ko", "en"])
def test_no_word_of_the_table_is_split(tmp_path, browser, lang, place):
    from playwright.sync_api import expect

    scheduled(tmp_path)
    if place == "airflow":
        path = tmp_path / "icebrewer-schedule.yaml"
        path.write_text("runs_on: airflow\n" + path.read_text())
    with editor(tmp_path, browser, lang) as page:
        tab(page)
        expect(page.locator('.scTable tr[data-job="sales_log"]')).to_be_visible()
        picture(page, f"table-{place}-{lang}")
        assert page.evaluate(SPLIT) == [] and page.evaluate(WIDE) <= 1
        page.locator('[data-f="sched:edit:nightly"]').click()
        page.locator(".scSide .scTabs").wait_for()
        # The buttons of the bar and each state stand on one line.
        assert page.evaluate(ONE_LINE) == []
        picture(page, f"table-{place}-panel-{lang}")
        assert page.evaluate(SPLIT) == [] and page.evaluate(WIDE) <= 1
        # A reason takes two lines at most.
        tall = page.evaluate("""() => [...document.querySelectorAll('.scTable small')]
            .filter((e) => e.offsetHeight > 2.6 * parseFloat(getComputedStyle(e).fontSize) * 1.3).length""")
        assert not tall


def test_the_table_stays_in_its_card(tmp_path, browser):
    scheduled(tmp_path)
    # What sticks out, of the table or of anything in its rows.
    out = """() => {
      const table = document.querySelector(".scTable");
      const right = table.parentElement.getBoundingClientRect().right;
      return [table, ...table.querySelectorAll("tbody *")]
        .filter((e) => e.getBoundingClientRect().right > right + 1).length;
    }"""
    with editor(tmp_path, browser, "en") as page:
        tab(page)
        for width in (700, 1000, 1280):
            page.set_viewport_size({"width": width, "height": 720})
            assert page.evaluate(out) == 0, width
        page.locator('[data-f="sched:edit:nightly"]').click()
        page.locator(".scSide .scTabs").wait_for()
        for width in (800, 1160):
            page.set_viewport_size({"width": width, "height": 720})
            assert page.evaluate(out) == 0, width


def test_a_card_has_no_heading_over_nothing(tmp_path, browser):
    project(tmp_path)
    (tmp_path / "loose.yaml").write_text(JOB.replace("shop.out", "shop.loose"))
    with editor(tmp_path, browser, "en") as page:
        tab(page)
        page.set_viewport_size({"width": 900, "height": 720})
        page.locator('.scTable tr[data-job="loose"]').wait_for()
        assert page.evaluate("""() => [...document.querySelectorAll(".scTable td[data-label]")]
            .filter((e) => !e.childNodes.length && e.getClientRects().length)
            .map((e) => e.dataset.label)""") == []


def test_the_bar_of_the_schedule_keeps_its_words(tmp_path, browser):
    scheduled(tmp_path)
    path = tmp_path / "icebrewer-schedule.yaml"
    path.write_text(path.read_text().replace("Asia/Seoul", "America/Argentina/Buenos_Aires"))
    # Words of more than two lines, words under a button, and what sticks out.
    bad = """() => {
      const bar = document.querySelector(".scHead"), right = bar.getBoundingClientRect().right;
      const words = [bar.querySelector("b:not(.scPlace b)"), bar.querySelector(".mu")];
      const found = words.filter((e) => e.getClientRects().length > 2).map((e) => e.textContent);
      for (const button of bar.querySelectorAll(".bt")) {
        const b = button.getBoundingClientRect();
        if (b.right > right + 1) found.push("out: " + button.textContent);
        for (const e of words) for (const w of e.getClientRects())
          if (w.right > b.left + 1 && w.left < b.right && w.bottom > b.top + 1 && w.top < b.bottom - 1)
            found.push("under: " + e.textContent);
      }
      return found;
    }"""
    with editor(tmp_path, browser, "en") as page:
        tab(page)
        page.set_viewport_size({"width": 900, "height": 720})
        assert page.evaluate(bad) == []
        page.locator('[data-f="sched:edit:nightly"]').click()
        page.locator(".scSide .scTabs").wait_for()
        for width in (900, 1160):
            page.set_viewport_size({"width": width, "height": 720})
            assert page.evaluate(bad) == [], width


def test_a_job_which_was_run_and_not_applied_stands_once(tmp_path, browser):
    from playwright.sync_api import expect

    project(tmp_path)
    (tmp_path / "loose.yaml").write_text(JOB.replace("shop.out", "shop.loose"))
    cli(tmp_path, "run", "loose.yaml")
    (tmp_path / "icebrewer-schedule.yaml").write_text(
        'timezone: Asia/Seoul\njobs:\n  loose: {daily: "03:00"}\n')
    with editor(tmp_path, browser, "en") as page:
        tab(page)
        rows = page.locator(".scTable tbody tr", has_text="loose")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("left out")
        expect(rows).to_contain_text("Succeeded")
