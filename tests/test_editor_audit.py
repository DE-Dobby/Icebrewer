"""What the React editor had lost of the old one, held against both."""

# The browser fixture is imported, so each test which asks for it "redefines" it.
# ruff: noqa: F811

import os
import shutil
import subprocess
import sys
from pathlib import Path

from editor_core import details
from test_editor_menus import browser, editor  # noqa: F401


def job(tmp_path, serve):
    (tmp_path / "orders.csv").write_text("id,amount\n1,5\n2,7\n", encoding="utf-8")
    (tmp_path / "orders.yaml").write_text(
        "name: Orders\ncollect:\n  orders: orders.csv\n" + serve, encoding="utf-8"
    )


def test_save_and_leave_saves(tmp_path, browser):  # noqa: F811
    job(tmp_path, "serve:\n  sales.orders:\n    from: orders\n    mode: append\n")
    with editor(tmp_path, browser, "en") as page:
        page.locator('.n[data-k="orders"]').click()
        page.locator("#nm").fill("renamed orders")
        page.locator(".top .home").click()
        page.locator("#saveLeave").click()
        page.wait_for_url("**/jobs")
    assert "renamed orders" in (tmp_path / "orders.yaml").read_text(encoding="utf-8")


def test_the_append_question_is_answered(tmp_path, browser):  # noqa: F811
    job(tmp_path, "serve:\n  sales.orders:\n    from: orders\n    mode: append\n")
    with editor(tmp_path, browser, "en") as page:
        page.locator("#go").click()
        page.locator("#st", has_text="Completed").wait_for()
        page.locator("#go").click()
        page.locator("#appendConfirm[open]").wait_for()
        with page.expect_request("**/run", timeout=10000):
            page.locator("#confirmRestart").click()


def test_a_held_key_previews_once(tmp_path, browser):  # noqa: F811
    job(tmp_path, "serve:\n  sales.orders:\n    from: orders\n    mode: append\n")
    with editor(tmp_path, browser, "en") as page:
        sent = []
        page.on("request", lambda r: sent.append(r.url.rsplit("/", 1)[1]))
        for button in ("#verify", "#flowDetails"):
            page.locator(button).focus()
            for _ in range(8):
                page.keyboard.down("Enter")
                page.wait_for_timeout(500)
            page.keyboard.up("Enter")
            page.wait_for_timeout(500)
    assert sent.count("flow") == 1 and "flow_stop" not in sent
    assert sent.count("verify") == 1


def test_the_bar_of_the_step_holds_focus_clear(tmp_path, browser):  # noqa: F811
    job(tmp_path, "serve:\n  sales.orders:\n    from: orders\n    mode: append\n")
    with editor(tmp_path, browser, "en") as page:
        page.locator('.n[data-k="orders"]').click()
        page.wait_for_function(
            "() => parseFloat(document.getElementById('ins').style.scrollPaddingTop) > 40"
        )


def test_a_removal_offers_its_undo_for_a_moment(tmp_path, browser):  # noqa: F811
    job(tmp_path, "serve:\n  sales.orders:\n    from: orders\n    mode: append\n")
    with editor(tmp_path, browser, "en") as page:
        page.locator('.n[data-k="orders"]').click()
        page.locator("#del").click()
        page.locator("#undoEdit").click()
        page.locator('.n[data-k="orders"]').wait_for()
        assert page.locator("#removedEdit").is_hidden()
        page.locator('.n[data-k="orders"]').click()
        page.locator("#del").click()
        page.locator("#removedEdit").wait_for()
        page.locator("#removedEdit").wait_for(state="hidden", timeout=9000)


def test_an_edit_outdates_the_preview_and_keeps_the_full_name(  # noqa: F811
    tmp_path, browser
):
    job(tmp_path, "serve:\n  sales.orders:\n    from: orders\n    mode: append\n")
    long = "orders with a very long name which does not fit in the box at all"
    with editor(tmp_path, browser, "en") as page:
        details(page)
        page.locator("#closeReport").click()
        page.locator('.n[data-k="orders"]').click()
        page.locator("#nm").fill(long)
        page.locator("#notice", has_text="Outdated preview").wait_for()
        assert page.locator("#fullName").inner_text() == long


def test_the_step_is_left_as_the_old_page_left_it(tmp_path, browser):  # noqa: F811
    job(tmp_path, "transform:\n  paid:\n    from: orders\n    sql: SELECT * FROM orders\n")
    with editor(tmp_path, browser, "en") as page:
        card = page.locator('.n[data-k="paid"]')

        def settings():
            card.click()
            page.locator("#ins [role=tab][data-b=cfg]").click()

        settings()
        page.locator("#nm").fill("paid changed")
        box = page.locator("#vw").bounding_box()
        page.mouse.click(box["x"] + box["width"] - 40, box["y"] + box["height"] - 120)
        page.locator("#nm").wait_for(state="detached")
        settings()
        page.locator("#ins textarea").first.fill("")
        page.locator("#addLoad").click()
        page.locator('#stepLeave [data-choice="keep"]').click()
        assert page.locator("#cv .n").count() == 2


def test_the_arrows_of_the_days_box_apply_at_once(tmp_path, browser):  # noqa: F811
    job(tmp_path, "serve:\n  sales.orders:\n    from: orders\n    mode: append\n")
    with editor(tmp_path, browser, "en") as page:
        page.locator("#rdChip").click()
        page.locator("#rdOn").check()
        page.locator("#rdKind").select_option("n")
        page.locator("#rdAgo").focus()
        page.keyboard.press("ArrowUp")
        page.locator("#rdChip", has_text="D-3").wait_for()
        page.locator("#rdAgo").fill("40")
        assert "D-3" in page.locator("#rdChip").inner_text()


def test_focus_reads_the_columns_again(tmp_path, browser):  # noqa: F811
    job(tmp_path, "transform:\n  paid:\n    from: orders\n    filter: amount > 0\n")
    with editor(tmp_path, browser, "en") as page:
        with page.expect_request("**/step_input"):
            page.locator('.n[data-k="paid"]').click()
        page.locator("#ins [role=tab][data-b=cfg]").click()
        page.wait_for_timeout(1000)
        with page.expect_request("**/step_input", timeout=5000):
            page.evaluate("window.dispatchEvent(new Event('focus'))")


def test_an_error_of_the_export_is_said_and_not_saved(tmp_path, browser):  # noqa: F811
    job(tmp_path, "serve:\n  sales.orders:\n    from: orders\n    mode: append\n")
    with editor(tmp_path, browser, "en") as page:
        page.locator("#go").click()
        page.locator("#st", has_text="Completed").wait_for()
        page.locator("#cv .n").last.click()
        held, saved = [], []
        page.route("**/export", lambda sent: held.append(sent))
        page.on("download", lambda file: saved.append(file))
        page.locator("#exportTable").click()
        said = page.locator("#exportTable + span")
        said.filter(has_text="Preparing").wait_for()
        held[0].fulfill(
            status=200, content_type="application/json", body='{"error":"disk full"}'
        )
        said.filter(has_text="disk full").wait_for()
        assert not saved


def test_focus_goes_to_what_has_just_appeared(tmp_path, browser):  # noqa: F811
    job(tmp_path, "")
    with editor(tmp_path, browser, "en") as page:
        page.locator('.n[data-k="orders"]').click()
        page.locator("#ins [role=tab][data-b=cfg]").click()
        page.locator("#saveSource").click()
        page.locator("#rawTable:focus").wait_for()
        page.locator("#saveSource").click()
        page.locator("#addLoad").click()
        page.locator('#ins [data-c="0"]:focus').wait_for()


def test_fix_step_goes_to_the_setting(tmp_path, browser):  # noqa: F811
    job(
        tmp_path,
        "serve:\n  sales.orders:\n    from: orders\n    mode: overwrite\n"
        "    check: {min_rows: 1000}\n",
    )
    with editor(tmp_path, browser, "en") as page:
        page.locator("#go").click()
        page.locator("#repair").click()
        page.wait_for_function(
            "() => document.getElementById('ins').contains(document.activeElement)"
        )


def test_a_copied_project_says_its_reason_once(tmp_path, browser):  # noqa: F811
    first = tmp_path / "a"
    first.mkdir()
    job(first, "serve:\n  sales.orders:\n    from: orders\n    mode: append\n")
    with editor(first, browser, "en") as page:
        page.locator("#go").click()
        page.locator("#st", has_text="Completed").wait_for()
    second = tmp_path / "b"
    shutil.copytree(first, second)
    env = dict(os.environ, HOME=str(second), PYICEBERG_HOME=str(second))
    env["ICEBREWER_CATALOG"] = "local"
    env["AWS_CONFIG_FILE"] = str(second / "config")
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    command = "from icebrewer.cli import main; main()"
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", command, "ui", "orders.yaml", "--port", "0"],
        cwd=second,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    context = browser.new_context()
    try:
        page = context.new_page()
        page.goto(proc.stdout.readline().strip())
        alert = page.locator("#alert", has_text="Job ")
        alert.wait_for()
        said = page.locator("#copyNotice p").all_inner_texts()
        assert said and alert.inner_text() not in said
    finally:
        context.close()
        proc.terminate()
        proc.wait()
