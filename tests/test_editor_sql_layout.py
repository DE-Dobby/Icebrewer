"""SQL which differs only in blank space which cannot change its rows runs at
once. Anything else, or anything not certain, is asked."""

import json
import subprocess
import sys

import pytest

from icebrewer import connections, project_files, run_numbers


def same(a, b):
    return run_numbers.same_sql(a) == run_numbers.same_sql(b)


ONE = "SELECT * FROM orders WHERE amount > 0"


@pytest.mark.parametrize(
    "a, b",
    [
        (ONE, ONE + "\n"),
        (ONE, "\n  " + ONE + "  \r\n\n"),
        ("SELECT *\nFROM orders", "SELECT *\r\nFROM orders"),
        ("SELECT *\nFROM orders", "SELECT *  \t\nFROM orders"),
        ("SELECT 'a'\nFROM t", "SELECT 'a'  \nFROM t"),
        ("SELECT 1 -- it's one\nFROM t", "SELECT 1 -- it's one   \nFROM t"),
    ],
)
def test_layout_which_gives_the_same_rows(a, b):
    assert same(a, b)


@pytest.mark.parametrize(
    "a, b",
    [
        ("SELECT * FROM orders", "SELECT *\nFROM orders"),
        ("SELECT  1", "SELECT 1"),
        ("SELECT 'a  \nb'", "SELECT 'a\nb'"),
        ("SELECT 'a\r\nb'", "SELECT 'a\nb'"),
        ('SELECT 1 AS "a \nb"', 'SELECT 1 AS "a\nb"'),
        ("SELECT 'it''s  \n'", "SELECT 'it''s\n'"),
        ("SELECT 1 -- x\n+ 1", "SELECT 1 -- x + 1"),
        ("SELECT /* ' */ 'a  \nb'", "SELECT /* ' */ 'a\nb'"),
        ("SELECT $$a  \nb$$", "SELECT $$a\nb$$"),
        ("SELECT E'\\'  \n'", "SELECT E'\\'\n'"),
        ("SELECT 1 # it's\n, 'a  \nb'", "SELECT 1 # it's\n, 'a\nb'"),
        ("SELECT [it's], 'a  \nb'", "SELECT [it's], 'a\nb'"),
        ("/* /* */ ' */ SELECT 'a  \nb'", "/* /* */ ' */ SELECT 'a\nb'"),
    ],
)
def test_anything_else_or_uncertain_counts(a, b):
    assert not same(a, b)


ROWS = "id,amount\n1,10\n2,20\n3,30\n"


def job(written):
    return (
        "transform:\n  paid:\n    from: orders\n"
        f"    sql: {written}\n"
        "collect:\n  orders: {path: orders.csv}\n"
        "serve:\n  sales.paid: {from: paid, mode: overwrite}\n"
    )


@pytest.mark.parametrize(
    "written",
    [f"|\n      {ONE}", ">\n      SELECT * FROM orders\n      WHERE amount > 0"],
    ids=["block", "folded"],
)
def test_the_same_sql_written_as_a_block_is_not_asked(tmp_path, monkeypatch, written):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    path = tmp_path / "orders.yaml"
    path.write_text(job(json.dumps(ONE)))
    (tmp_path / "orders.csv").write_text(ROWS)
    done = subprocess.run(
        [sys.executable, "-c", "from icebrewer.entry import main; main()",
         "--root", str(tmp_path), "run", "orders.yaml"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert done.returncode == 0, done.stderr

    def asked():
        with connections.project(tmp_path):
            said = run_numbers.check(
                tmp_path,
                tmp_path,
                dict(
                    job=project_files.job_id(path),
                    file=str(path),
                    text=path.read_text(),
                ),
            )
        return [x["table"] for x in said["tables"]]

    assert asked() == []
    path.write_text(job(written))
    assert asked() == []
    path.write_text(job(json.dumps(ONE.replace("0", "15"))))
    assert asked() == ["sales.paid"]
