# ruff: noqa: F811
"""Small points of a check of the screens."""

import os
import time

from editor_core import browser, editor  # noqa: F401
from test_ai_job import SERVE, TRANSFORM, block
from test_ai_screens import fake, opened, project, ready, send, until  # noqa: F401


def test_an_emptied_name_is_not_replaced_by_the_earlier_one(tmp_path, browser, fake):
    project(tmp_path, "collect:\n  orders: orders.csv\n")
    fake.say(block(TRANSFORM, SERVE.replace("sales.daily", "new.one")))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        send(page, "Sales by day")
        ready(page)
        page.locator(".aiQ.text input").fill("")
        page.locator("#aiApply").click()
        page.locator(".aiWarn", has_text="needs a name").wait_for()
        assert page.locator("#aiDraft").count()
        page.locator(".aiQ.text input").fill("new.two")
        page.locator(".aiQ.text input").press("Enter")
        until(lambda: not page.locator(".aiWarn", has_text="needs a name").count())


def test_with_no_new_file_every_step_says_so(tmp_path, browser, fake):
    (tmp_path / "in").mkdir()
    (tmp_path / "in/a.csv").write_text("order_id,amount\n1,100\n")
    old = time.time() - 3600
    os.utime(tmp_path / "in/a.csv", (old, old))
    job = (
        "collect:\n  orders: {path: in/*.csv, only_new: true}\n"
        'transform:\n  paid: {from: orders, filter: "amount > 0"}\n'
        "serve:\n  s.out: {from: paid, mode: append}\n"
    )
    (tmp_path / "daily.yaml").write_text(job)
    fake.say(block(
        'transform:\n  paid: {from: orders, filter: "amount > 1"}\n',
        "serve:\n  s.out: {from: paid, mode: append}\n",
    ))
    with editor(tmp_path, browser, "en") as page:
        opened(page)
        page.locator("#go").click()
        until(lambda: "Succeeded" in page.locator("#st").inner_text())
        send(page, "Only over 1")
        ready(page)
        said = page.locator(".aiFlow .aiNode[data-k=paid]").inner_text()
        assert "No new files" in said, said
