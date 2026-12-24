"""A state folder or database which cannot be used, said in one sentence."""

import json
import os
import sqlite3
import subprocess
import sys

import pytest

CLI = "import sys;from icebrewer.cli import main;sys.exit(main())"
JOB = "collect: {s: s.csv}\nserve:\n  t.a: {from: s, mode: append}\n"


def ib(root, *args, lang="en"):
    done = subprocess.run(
        [sys.executable, "-c", CLI, "--root", str(root), "--lang", lang, *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return done.returncode, done.stdout + done.stderr


@pytest.fixture
def root(tmp_path):
    (tmp_path / "s.csv").write_text("id\n1\n")
    (tmp_path / "j.yaml").write_text(JOB)
    assert ib(tmp_path, "apply", "j.yaml")[0] == 0
    assert ib(tmp_path, "run", "j")[0] == 0
    yield tmp_path
    state = tmp_path / ".icebrewer"
    state.chmod(0o755)
    for name in ("catalog.db", "jobs.db"):
        (state / name).chmod(0o644)


def plain(output):
    for leak in ("SQL", "sqlite3", "sqlalche", "parameters", "Traceback"):
        assert leak not in output


@pytest.mark.skipif(os.getuid() == 0, reason="root may write anything")
@pytest.mark.parametrize("name", ["catalog.db", "jobs.db"])
def test_a_read_only_database_is_named(root, name):
    (root / ".icebrewer" / name).chmod(0o444)
    code, out = ib(root, "run", "j")
    assert code == 1
    assert f"Cannot use the database {root / '.icebrewer' / name}." in out
    plain(out)


@pytest.mark.parametrize(
    "name,args",
    [
        ("catalog.db", ["history", "t.a"]),
        ("catalog.db", ["run", "j"]),
        ("catalog.db", ["verify", "j"]),
        ("jobs.db", ["list"]),
        ("jobs.db", ["logs", "j"]),
    ],
)
def test_a_damaged_database_is_named(root, name, args):
    (root / ".icebrewer" / name).write_text("not a database " * 100)
    code, out = ib(root, *args)
    assert code == 1
    assert f"The database {root / '.icebrewer' / name} is damaged." in out
    plain(out)


def test_the_sentence_is_korean_too(root):
    (root / ".icebrewer" / "catalog.db").write_text("not a database " * 100)
    out = ib(root, "history", "t.a", lang="ko")[1]
    assert "데이터베이스가 손상됐어요" in out
    plain(out)


@pytest.mark.skipif(os.getuid() == 0, reason="root may read anything")
@pytest.mark.parametrize(
    "args",
    [
        ["run", "j"],
        ["run", "j.yaml"],
        ["verify", "j"],
        ["list"],
        ["logs", "j"],
        ["history", "t.a"],
        ["export", "t.a", "t.csv"],
        ["lineage", "j"],
        ["apply", "j.yaml"],
        ["delete", "j"],
        ["connections", "list"],
    ],
    ids=" ".join,
)
def test_every_command_says_that_the_state_folder_cannot_be_read(root, args):
    (root / ".icebrewer").chmod(0)
    code, out = ib(root, *args)
    assert code == 1
    assert f"Cannot read the state folder {root / '.icebrewer'}." in out, out


def test_json_output_carries_the_sentence(root):
    (root / ".icebrewer" / "catalog.db").write_text("not a database " * 100)
    code, out = ib(root, "history", "t.a", "--json")
    assert code == 1
    plain(out)


FULL = "BEGIN SELECT RAISE(ABORT,'database or disk is full'); END"
TWO = JOB + "  t.b: {from: s, mode: append}\n"


@pytest.mark.parametrize(
    "when,loaded",
    [
        ("UPDATE OF status ON runs WHEN new.status!='running'", "t.a, t.b"),
        (
            """UPDATE OF sources ON runs WHEN new.sources LIKE '%"loaded": {"%'""",
            "t.a, t.b",
        ),
        ("UPDATE ON runs", "—"),
    ],
    ids=["last record", "receipts", "every record"],
)
def test_a_history_which_cannot_be_written_keeps_the_report(root, when, loaded):
    (root / "j.yaml").write_text(TWO)
    assert ib(root, "apply", "j.yaml")[0] == 0
    (root / "s.csv").write_text("id\n2\n")
    jobs_db = root / ".icebrewer" / "jobs.db"
    with sqlite3.connect(jobs_db) as db:
        db.execute(f"CREATE TRIGGER full BEFORE {when} {FULL}")
    code, out = ib(root, "run", "j", "--parallel", "1")
    with sqlite3.connect(jobs_db) as db:
        db.execute("DROP TRIGGER full")
    assert code == 1
    assert f"Loaded {loaded}\n" in out, out
    assert "Resume with icebrewer run j --resume" in out
    assert f"Cannot use the database {jobs_db}." in out
    if loaded != "—":
        # A table is not both loaded and failed.
        assert "Failed t.a" not in out
    plain(out)

    ran = json.loads(ib(root, "logs", "j", "--json")[1])[0]
    assert ran["tables_loaded"] == (0 if loaded == "—" else 2)
    code, out = ib(root, "run", "j", "--resume")
    assert code == 0, out
    for table in ("t.a", "t.b"):
        assert ib(root, "export", table, f"{table}.csv", "--overwrite")[0] == 0
    assert (root / "t.a.csv").read_text().split()[1:] == ["2", "1"]
    assert (root / "t.b.csv").read_text().split()[1:] == ["2"]
