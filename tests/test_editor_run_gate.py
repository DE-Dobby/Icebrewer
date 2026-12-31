"""One question before a run which replaces a table otherwise than the last
successful run did, for every way of running."""
# ruff: noqa: F811

import datetime
import json
import os
import subprocess
import sys

import pytest

from editor_core import browser, editor, open_step, until  # noqa: F401

from icebrewer import preview

ROWS = "id,amount\n1,10\n2,20\n3,30\n"
RAW = "{path: orders.csv, save_raw: raw.orders}"
CODE = (
    "import pyarrow.compute as pc\n\n"
    "def run(table):\n"
    '    return table.filter(pc.greater(table["amount"], 0))\n'
)
LATER = CODE.replace("], 0)", "], 25)")


def job(source="orders.csv", step="sql: SELECT * FROM orders", extra=""):
    return (
        f"{extra}name: daily\ncollect:\n  orders: {source}\ntransform:\n  paid:\n"
        f"    from: orders\n    {step}\nserve:\n  sales.daily:\n    from: paid\n"
        "    mode: overwrite\n"
    )


def command(tmp_path, *args):
    env = dict(os.environ, HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / ".config"))
    subprocess.run(
        [sys.executable, "-c", "from icebrewer.entry import main; main()", *args],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
    )


def make(tmp_path, text, rows=ROWS, **files):
    command(tmp_path, "memory", "normal")
    (tmp_path / "orders.yaml").write_text(text)
    (tmp_path / "orders.csv").write_text(rows)
    for name, body in files.items():
        (tmp_path / name.replace("__", ".")).write_text(body)


def ran(tmp_path, text, **files):
    """A job which has loaded its table once."""
    make(tmp_path, text, **files)
    command(tmp_path, "run", "orders.yaml")


def rows(tmp_path):
    table = preview.readonly(tmp_path).load_table("sales.daily")
    return table.scan().to_arrow().num_rows


def change_sql(page, sql):
    open_step(page, "paid")
    area = page.locator("#ins textarea").first
    area.fill(sql)
    area.blur()
    until(page, lambda: page.locator("#go").inner_text().strip() == "Save & run")


def asked(page):
    """What the question says once its rows are filled in."""
    page.locator("#saveRun[open]").wait_for()
    until(page, lambda: "counting" not in page.locator("#saveRun").inner_text())
    return page.locator("#saveRun").inner_text()


def done(page):
    page.locator("#st", has_text="Succeeded").wait_for()


def test_an_unchanged_job_runs_at_once_and_a_saved_change_is_still_asked(tmp_path, browser):
    ran(tmp_path, job())
    with editor(tmp_path, browser, "en") as page:
        page.click("#go")
        done(page)
        assert not page.locator("#saveRun[open]").count()
        change_sql(page, "SELECT * FROM orders WHERE amount > 15")
        page.click("#go")
        said = asked(page)
        assert "3 rows → 2 rows" in said and "amount > 15" in said
        page.click("#saveOnly")
        until(page, lambda: page.locator("#go").inner_text().strip() == "Run")
        # The file is saved; the table is still of the old job.
        page.click("#go")
        said = asked(page)
        assert "3 rows → 2 rows" in said and "Run now?" in said
        page.click("#saveAndRun")
        done(page)
    assert rows(tmp_path) == 2


def test_transform_only_counts_the_raw_table(tmp_path, browser):
    ran(tmp_path, job(RAW), rows="id,amount\n1,10\n2,20\n")
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n2,20\n3,30\n4,40\n5,50\n")
    with editor(tmp_path, browser, "en") as page:
        change_sql(page, "SELECT * FROM orders WHERE amount > 15")
        page.click("#transformOnly")
        assert "2 rows → 1 row" in asked(page)
        page.click("#saveAndRun")
        done(page)
    assert rows(tmp_path) == 1


def test_transform_only_runs_when_the_source_lost_a_column(tmp_path, browser):
    ran(tmp_path, job(RAW))
    (tmp_path / "orders.csv").write_text("id\n7\n")
    with editor(tmp_path, browser, "en") as page:
        change_sql(page, "SELECT id, amount * 2 AS amount FROM orders")
        page.click("#transformOnly")
        asked(page)
        page.click("#saveAndRun")
        done(page)
    assert rows(tmp_path) == 3


def test_the_preview_window_asks_too(tmp_path, browser):
    ran(tmp_path, job())
    with editor(tmp_path, browser, "en") as page:
        change_sql(page, "SELECT * FROM orders WHERE amount > 25")
        page.click("#previewStep")
        page.locator("#loadNow:not([disabled])").click()
        assert "3 rows → 1 row" in asked(page)
        page.click("#cancelSaveRun")
    assert rows(tmp_path) == 3 and "25" not in (tmp_path / "orders.yaml").read_text()


def test_the_date_comes_before_the_numbers_and_its_rule_is_said(tmp_path, browser):
    rule = "run_date: {days_ago: 1, timezone: UTC}\n"
    today = datetime.datetime.now(datetime.timezone.utc).date()
    for ago in (1, 2):
        (tmp_path / f"orders_{today - datetime.timedelta(ago)}.csv").write_text(
            ROWS if ago == 1 else "id,amount\n1,10\n"
        )
    ran(tmp_path, job('"orders_{run_date}.csv"', extra=rule))
    path = tmp_path / "orders.yaml"
    path.write_text(path.read_text().replace("days_ago: 1", "days_ago: 2"))
    with editor(tmp_path, browser, "en") as page:
        page.click("#go")
        page.locator("#rdRun[open]").wait_for()
        assert not page.locator("#saveRun[open]").count()
        page.locator("#rdRun button.rdGo").click()
        said = asked(page)
        assert "Run date rule: 1 day ago → 2 days ago" in said and "3 rows → 1 row" in said


def python_job(tmp_path):
    make(tmp_path, job(step="python: c.py"), c__py=CODE)
    command(tmp_path, "python", "on")
    command(tmp_path, "run", "orders.yaml")


@pytest.mark.parametrize("saved", [False, True])
def test_changed_python_code_is_asked_before_a_full_replace(tmp_path, browser, saved):
    python_job(tmp_path)
    if saved:  # Changed in the file, by whoever.
        (tmp_path / "c.py").write_text(LATER)
    with editor(tmp_path, browser, "en") as page:
        if not saved:
            open_step(page, "paid")
            page.locator('[data-f="pyStep:code"]').fill(LATER)
        page.click("#go")
        if saved:  # The leave for changed code comes first.
            page.click("#pyAskYes")
        said = asked(page)
        assert "code changed" in said
        assert ("only the run can tell") in said


def test_rows_of_old_code_are_not_shown(tmp_path, browser):
    python_job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "paid")
        page.click("#readRows")
        page.get_by_role("button", name="Calculate all rows").click()
        page.locator(".stepRows", has_text="All 3").wait_for()
        page.locator('[data-f="pyStep:code"]').fill(LATER)
        page.get_by_role("button", name="Save file").click()
        page.locator(".stepRows", has_text="All 3").wait_for(state="detached")


def test_the_check_does_not_call_collect_code(tmp_path, browser):
    code = (
        "import pyarrow as pa\n\ndef collect():\n"
        '    with open("calls.txt", "a") as file:\n        file.write("x\\n")\n'
        '    yield pa.table({"id": [1, 2], "amount": [10, 20]})\n'
    )
    make(tmp_path, job("{python: c.py}"), c__py=code)
    command(tmp_path, "python", "on")
    command(tmp_path, "run", "orders.yaml")
    calls = lambda: len((tmp_path / "calls.txt").read_text().split())
    with editor(tmp_path, browser, "en") as page:
        change_sql(page, "SELECT * FROM orders WHERE amount > 15")
        # What the panel of the step asks for after a change may still be on its way.
        page.wait_for_timeout(2000)
        before = calls()
        page.click("#go")
        assert "only the run can tell" in asked(page)
        page.wait_for_timeout(1000)
        assert calls() == before


def test_without_an_answer_the_question_comes_without_numbers(tmp_path, browser):
    ran(tmp_path, job())
    with editor(tmp_path, browser, "en") as page:
        change_sql(page, "SELECT * FROM orders WHERE amount > 15")
        page.route(
            "**/flow",
            lambda route: route.fulfill(body=json.dumps({"error": "no"}), status=200),
        )
        page.click("#go")
        said = asked(page)
        assert "sales.daily" in said and "only the run can tell" in said
    assert rows(tmp_path) == 3


def test_a_check_can_be_stopped_and_nothing_opens_meanwhile(tmp_path, browser):
    ran(tmp_path, job())
    with editor(tmp_path, browser, "en") as page:
        change_sql(page, "SELECT * FROM orders WHERE amount > 15")
        held = []
        page.route("**/flow", lambda route: held.append(route))
        page.click("#go")
        until(page, lambda: page.locator("#go").inner_text().strip() == "Stop checking")
        assert page.locator("#verify").is_disabled()
        assert page.locator("#transformOnly").is_hidden()
        page.click("#go")
        until(page, lambda: page.locator("#go").inner_text().strip() == "Save & run")
        assert not page.locator("#saveRun[open]").count()
        assert not page.locator("#report[open]").count()
    assert rows(tmp_path) == 3 and "15" not in (tmp_path / "orders.yaml").read_text()


def test_a_sample_gives_numbers_of_its_time_and_never_silences(tmp_path, browser):
    code = (
        "import json\nimport pyarrow as pa\n\ndef collect():\n"
        '    yield pa.Table.from_pylist(json.loads(open("service.json").read()))\n'
    )
    three = [{"id": i, "amount": i * 10} for i in (1, 2, 3)]
    make(tmp_path, job("{python: c.py}"), c__py=code, service__json=json.dumps(three))
    command(tmp_path, "python", "on")
    command(tmp_path, "run", "orders.yaml")
    with editor(tmp_path, browser, "en") as page:
        change_sql(page, "SELECT * FROM orders WHERE amount > 0")
        page.click("#readRows")
        page.wait_for_timeout(3000)
        more = page.get_by_role("button", name="Calculate all rows")
        if more.count():
            more.click()
        page.locator(".stepRows", has_text="All 3").wait_for()
        (tmp_path / "service.json").write_text(json.dumps(three[:1]))
        page.click("#go")
        said = asked(page)
        assert "sales.daily" in said and "as of the rows read at" in said
        page.click("#cancelSaveRun")
        # The code changed on disk: the sample says nothing of it.
        (tmp_path / "c.py").write_text(code + "# changed\n")
        page.click("#go")
        page.click("#pyAskYes")
        said = asked(page)
        assert "only the run can tell" in said and "read at" not in said
    assert rows(tmp_path) == 3


def dated(tmp_path):
    today = datetime.datetime.now(datetime.timezone.utc).date()
    days = [today - datetime.timedelta(i) for i in (1, 2, 3)]
    for day in days:
        text = ROWS if day == days[0] else "id,amount\n9,99\n"
        (tmp_path / f"orders_{day}.csv").write_text(text)
    rule = "run_date: {days_ago: 1, timezone: UTC}\n"
    command(tmp_path, "memory", "normal")
    (tmp_path / "orders.yaml").write_text(job('"orders_{run_date}.csv"', extra=rule))
    command(tmp_path, "run", "orders.yaml")
    return days


def test_another_date_is_asked_and_both_are_named(tmp_path, browser):
    days = dated(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.click("#go")
        page.locator("#rdRun[open] input[type=date]").fill(str(days[1]))
        page.locator("#rdRun button.rdGo").click()
        said = asked(page)
        assert f"Run date: {days[0]} → {days[1]}" in said and "3 rows → 1 row" in said
        assert "has changed" not in said
        page.click("#cancelSaveRun")
        # The job's own day, which the table was loaded for, runs at once.
        page.click("#go")
        page.locator("#rdRun button.rdGo").click()
        done(page)
        assert not page.locator("#saveRun[open]").count()


def test_several_days_are_asked_once_before_the_first(tmp_path, browser):
    days = dated(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.click("#go")
        page.click("#rdRun #rgToggle")
        page.fill("#rdRunDate", str(days[2]))
        page.fill("#rgLast", str(days[1]))
        page.get_by_role("button", name="Run 2 days").click()
        said = asked(page)
        assert "Runs 2 days" in said and f"({days[1]})" in said
        assert "3 rows → 1 row" in said and rows(tmp_path) == 3
        page.click("#cancelSaveRun")
        page.wait_for_timeout(1000)
    assert rows(tmp_path) == 3


def test_python_code_does_not_run_before_the_answer(tmp_path, browser):
    code = (
        "def run(table):\n"
        '    with open("calls.txt", "a") as file:\n        file.write("x\\n")\n'
        "    return table.slice(0, 1)\n"
    )
    python = job(step="python: p.py")
    make(tmp_path, python, p__py=code)
    command(tmp_path, "python", "on")
    command(tmp_path, "run", "orders.yaml")
    (tmp_path / "p.py").write_text(code.replace("slice(0, 1)", "slice(1, 1)"))
    command(tmp_path, "python", "on")
    with editor(tmp_path, browser, "en") as page:
        page.click("#go")
        assert "only the run can tell" in asked(page)
        page.click("#cancelSaveRun")
    assert (tmp_path / "calls.txt").read_text() == "x\n"


def test_the_last_load_of_each_table_is_compared(tmp_path, browser):
    def two(floor, least):
        return (
            "name: daily\ncollect:\n  orders: orders.csv\ntransform:\n"
            f"  paid: {{from: orders, sql: 'SELECT * FROM orders WHERE amount > {floor}'}}\n"
            "  other: {from: orders, sql: SELECT * FROM orders}\nserve:\n"
            "  sales.daily: {from: paid, mode: overwrite}\n"
            "  sales.other:\n    from: other\n    mode: overwrite\n"
            f"    check: {{min_rows: {least}}}\n"
        )

    ran(tmp_path, two(25, 1))
    (tmp_path / "orders.yaml").write_text(two(0, 100))
    with pytest.raises(subprocess.CalledProcessError):
        command(tmp_path, "run", "orders.yaml")
    assert rows(tmp_path) == 3  # One table was loaded, the other failed.
    (tmp_path / "orders.yaml").write_text(two(25, 1))
    with editor(tmp_path, browser, "en") as page:
        page.click("#restartRun")
        said = asked(page)
        assert "sales.daily" in said and "3 rows → 1 row" in said
        assert "sales.other" not in said


def test_the_question_waits_for_no_calculation(tmp_path, browser):
    ran(tmp_path, job())
    with editor(tmp_path, browser, "en") as page:
        counting = []
        page.route(
            "**/flow",
            lambda route: counting.append(route)
            if '"numbers":true' in (route.request.post_data or "")
            else route.continue_(),
        )
        # Unchanged: no question and no count, one press.
        page.click("#go")
        done(page)
        assert not counting and not page.locator("#saveRun[open]").count()
        change_sql(page, "SELECT * FROM orders WHERE amount > 15")
        page.click("#go")
        page.locator("#saveRun[open]").wait_for(timeout=5000)
        assert "counting rows" in page.locator("#saveRun").inner_text()
        page.click("#saveAndRun")
        done(page)
    assert rows(tmp_path) == 2
