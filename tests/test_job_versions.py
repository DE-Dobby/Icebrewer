"""The contents of a job are kept with every run, and a run never fails for it."""

import errno
import json
import os
import sqlite3
import subprocess
import sys
import threading
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from previews import previewed

from icebrewer import job_versions, jobs, server
from test_resume import failed

JOB = """# preserve this comment
collect: {a: a.csv}
serve:
  qa.out: {from: a, mode: overwrite}
"""


@pytest.fixture
def path(tmp_path):
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    p = tmp_path / "q.yaml"
    p.write_text(JOB)
    return p


def runs(root, job="q"):
    with jobs.database(root) as db:
        found = db.execute(
            "SELECT revision, sources FROM runs WHERE job=? ORDER BY rowid", (job,)
        ).fetchall()
    return [(r["revision"], json.loads(r["sources"])["icebrewer:resume"]) for r in found]


def files(root):
    folder = root / ".icebrewer/versions"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_a_run_of_a_file_a_job_and_its_follower(path):
    root = path.parent
    jobs.run(root, path)
    jobs.apply(root, path)
    after = root / "later.yaml"
    after.write_text(JOB.replace("qa.out", "qa.later") + "after: [q]\n")
    jobs.apply(root, after)
    assert len(files(root)) == 1  # Only a run keeps what it ran.
    jobs.run(root, "q")
    assert len(files(root)) == 2
    for name, text in (("q", JOB), ("later", after.read_text())):
        for revision, state in runs(root, name):
            assert job_versions.read(root, revision) == text
            assert state["definition"] == "kept"
    folder = root / ".icebrewer/versions"
    assert folder.stat().st_mode & 0o777 == 0o700
    assert {p.stat().st_mode & 0o777 for p in folder.iterdir()} == {0o600}


def test_the_editor_and_the_jobs_page(path):
    root = path.parent
    opened = server.request(path, "open", {})
    opened["steps"]["publish"]["mode"] = "create"
    answer = server.request(path, "run", opened)
    assert "error" not in answer and "version_kept" not in answer
    revision, state = runs(root)[-1]
    assert job_versions.read(root, revision) == path.read_text() != JOB
    listed = server.request(None, "list", {}, root)["jobs"][0]
    path.write_text("changed: outside")
    (root / "a.csv").write_text("id\n1\n")
    with pytest.raises(ValueError):  # The table is there: create refuses.
        server.request(None, "start", {"job": "q", "revision": listed["revision"]}, root)
    assert runs(root)[-1][0] == revision


def test_a_preview_keeps_nothing(path):
    opened = server.request(path, "open", {})
    previewed(path, opened)
    assert not files(path.parent)


def test_resume_keeps_what_the_row_said_before(tmp_path, monkeypatch):
    path = failed(tmp_path, monkeypatch)
    ((first, _),) = runs(tmp_path, "daily")
    jobs.run(tmp_path, path, resume=True)
    ((last, state),) = runs(tmp_path, "daily")
    assert first != last == job_versions.revision(path.read_text())
    assert state["revisions"] == [first]
    assert "min_rows: 3" in job_versions.read(tmp_path, first)
    assert "min_rows: 2" in job_versions.read(tmp_path, last)


def test_line_ends_make_no_other_version(path):
    root = path.parent
    jobs.run(root, path)
    path.write_bytes(JOB.replace("\n", "\r\n").encode())
    opened = server.request(path, "open", {})
    server.request(path, "run", dict(opened, unchanged=True))
    assert len({revision for revision, _ in runs(root)}) == 1
    assert len(files(root)) == 1
    body = {"job": {"filename": path.name}, "steps": opened["steps"], "unchanged": True}
    assert server.request(path, "progress", body)["same_version"]


@pytest.mark.parametrize("trouble", ["symlink", "file", "locked", "full"])
def test_a_run_goes_on_where_nothing_can_be_kept(path, monkeypatch, trouble):
    root, folder = path.parent, path.parent / ".icebrewer/versions"
    folder.parent.mkdir()
    if trouble == "symlink":
        (root / "elsewhere").mkdir()
        folder.symlink_to(root / "elsewhere")
    elif trouble == "file":
        folder.write_text("")
    elif trouble == "locked":
        if os.geteuid() == 0:
            pytest.skip("root writes anywhere")
        folder.mkdir(mode=0o500)
    else:

        def full(_):
            raise OSError(errno.ENOSPC, "No space left on device")

        # Only for the kept files: the same disk also holds the table.
        monkeypatch.setattr(
            job_versions,
            "os",
            SimpleNamespace(
                fsync=full, fdopen=os.fdopen, replace=os.replace, unlink=os.unlink
            ),
        )
    answer = server.request(path, "run", server.request(path, "open", {}))
    assert "error" not in answer
    assert answer["version_kept"] is False
    assert answer["status"] == "success"
    assert runs(root)[-1][1]["definition"] == "failed"
    if trouble == "full":
        assert files(root) == []


def test_the_command_says_it_once_and_succeeds(path):
    root = path.parent
    (root / ".icebrewer").mkdir()
    (root / ".icebrewer/versions").write_text("")
    ran = subprocess.run(
        [
            sys.executable, "-c", "from icebrewer.cli import main; main()",
            "run", path.name, "--json",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        env=dict(
            os.environ,
            ICEBREWER_CATALOG="local",
            PYTHONPATH=str(Path(__file__).resolve().parents[1]),
        ),
    )
    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout)
    assert ran.stderr.count("could not be kept") == 1


def test_secrets_are_not_kept(path):
    root = path.parent
    path.write_text(JOB + "# password: hunter2\n")
    jobs.run(root, path)
    assert runs(root)[-1][1]["definition"] == "secret"
    assert not files(root)


def test_a_damaged_file_is_none_and_written_again(tmp_path):
    assert job_versions.keep(tmp_path, JOB) == "kept"
    name = sha256(JOB.encode()).hexdigest()
    file = tmp_path / ".icebrewer/versions" / f"{name}.yaml"
    file.write_text("half")
    assert job_versions.read(tmp_path, name) is None
    assert job_versions.keep(tmp_path, JOB) == "kept"
    assert job_versions.read(tmp_path, name) == JOB
    for bad in (None, "", "../jobs", name.upper(), name + "0"):
        assert job_versions.read(tmp_path, bad) is None


def test_what_a_stopped_write_left_goes_after_a_day(tmp_path):
    folder = tmp_path / ".icebrewer/versions"
    folder.mkdir(parents=True)
    old, new = folder / ".write-old", folder / ".write-new"
    old.write_text("")
    new.write_text("")
    os.utime(old, (1, 1))
    job_versions.keep(tmp_path, JOB)
    assert not old.exists() and new.exists()


def test_many_at_once(tmp_path):
    said = []
    threads = [
        threading.Thread(target=lambda: said.append(job_versions.keep(tmp_path, JOB)))
        for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert said == ["kept"] * 8
    assert len(files(tmp_path)) == 1


@pytest.mark.parametrize("how", ["apply", "editor"])
def test_a_run_from_before_is_kept_when_its_job_is_replaced(path, how):
    root = path.parent
    jobs.apply(root, path)
    jobs.run(root, "q")
    # As 0.3.0 left it: the row and the registered job, and nothing kept.
    for file in (root / ".icebrewer/versions").iterdir():
        file.unlink()
    with sqlite3.connect(root / ".icebrewer/jobs.db") as db:
        assert db.execute("PRAGMA user_version").fetchone() == (3,)
        tables = db.execute("SELECT name FROM sqlite_master ORDER BY name").fetchall()
        db.execute("UPDATE runs SET sources='{}'")
    ran = job_versions.revision(JOB)
    text = JOB.replace("overwrite", "append")
    if how == "apply":
        path.write_text(text)
        jobs.apply(root, path)
    else:
        opened = server.request(path, "open", {})
        opened["steps"]["publish"]["mode"] = "append"
        assert "error" not in server.request(path, "run", opened)
    assert job_versions.read(root, ran) == JOB
    with sqlite3.connect(root / ".icebrewer/jobs.db") as db:
        assert db.execute("PRAGMA user_version").fetchone() == (3,)
        assert tables == db.execute(
            "SELECT name FROM sqlite_master ORDER BY name"
        ).fetchall()


def test_a_job_which_never_ran_is_not_kept_when_replaced(path):
    jobs.apply(path.parent, path)
    path.write_text(JOB.replace("overwrite", "append"))
    jobs.apply(path.parent, path)
    assert not files(path.parent)
