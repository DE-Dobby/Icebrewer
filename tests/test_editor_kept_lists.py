"""An open list of a step is open again when its card is chosen again."""
# ruff: noqa: F811

import pytest

from editor_core import browser, editor, frames, open_step  # noqa: F401  (browser is a fixture)

JOB = """collect: {orders: orders.csv}
transform:
  paid: {from: orders, filter: "region IN ('Seoul')"}
  tidy: {from: paid, columns: {twice: {sql: amount * 2}}}
serve:
  qa.out: {from: tidy, mode: upsert, key: id}
"""


def project(tmp_path):
    (tmp_path / "orders.csv").write_text("id,amount,region\n1,10,Seoul\n2,20,Busan\n")
    (tmp_path / "orders.yaml").write_text(JOB)


def away_and_back(page, step):
    page.click("#cv .n[data-k=orders]")
    frames(page)
    open_step(page, step)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize(
    "step, opener, listed",
    [
        ("paid", "[data-f='0:col']", "[data-f='0:col:search']"),
        ("paid", "[data-f='0:values']", "[data-f='0:find']"),
        ("qa.out", "[data-f='pick2']", "[data-f='pick2:search']"),
    ],
)
def test_the_open_list_is_there_again(tmp_path, browser, lang, step, opener, listed):
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        if step == "qa.out":
            step = page.locator("#cv .n").last.get_attribute("data-k")
        open_step(page, step)
        page.click(f"#ins {opener}")
        page.locator(f"#ins {listed}").wait_for()
        away_and_back(page, step)
        page.locator(f"#ins {listed}").wait_for()
        # One closed by the user stays closed.
        page.locator(f"#ins {listed}").press("Escape")
        page.locator(f"#ins {listed}").wait_for(state="detached")
        away_and_back(page, step)
        frames(page)
        assert not page.locator(f"#ins {listed}").count()
