"""What the record adds to its entries from what the project keeps."""

import re
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

from icebrewer import access, git_run, job_history, record_view, signin


def icebrewer(root, *args, ok=True):
    program = "from icebrewer.entry import main; main()"
    done = subprocess.run(
        [sys.executable, "-c", program, "--root", str(root), *args],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert (done.returncode == 0) is ok, done.stdout + done.stderr


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("shop")
    icebrewer(root, "init")
    text = (root / "shop_sales.yaml").read_text()
    (root / "shop_sales.yaml").unlink()
    (root / "orders.yaml").write_text(re.sub(r"(?m)^name:.*$", "name: 가게 주문", text, count=1))
    icebrewer(root, "apply", "orders.yaml")
    icebrewer(root, "run", "orders")
    return root


def row(**more):
    found = dict(
        action="start", kind="run", job="orders", detail=None, outcome="ok",
        run_id=None, version=None,
    )
    return found | more


def run_id(root):
    with sqlite3.connect(root / ".icebrewer" / "jobs.db") as db:
        return db.execute("SELECT run_id FROM runs WHERE job='orders'").fetchone()[0]


def test_a_job_has_its_name_and_a_gone_one_only_its_id(project):
    found = record_view.describe(project, [row(), row(job="gone")], "en")
    assert found["jobs"] == {"orders": {"name": "가게 주문", "file": "orders.yaml"}}


def test_a_run_says_its_rows(project):
    rows = [row(run_id=run_id(project)), row(run_id="no-such-run")]
    record_view.describe(project, rows, "en")
    assert rows[0]["ran"]["rows"] > 0 and "ran" not in rows[1]
    assert "run_id" not in rows[0] and "version" not in rows[0]


def test_a_failed_run_says_why(project):
    ident = run_id(project)
    with sqlite3.connect(project / ".icebrewer" / "jobs.db") as db:
        kept = db.execute("SELECT steps FROM runs WHERE run_id=?", (ident,)).fetchone()[0]
        db.execute(
            "UPDATE runs SET steps=json_set(steps, '$.broke.error', ?) WHERE run_id=?",
            ("Every column is skipped. Keep at least one column", ident),
        )
    rows = [row(action="run_failed", kind="fail", run_id=ident, outcome="failed")]
    record_view.describe(project, rows, "ko")
    with sqlite3.connect(project / ".icebrewer" / "jobs.db") as db:
        db.execute("UPDATE runs SET steps=? WHERE run_id=?", (kept, ident))
    assert rows[0]["ran"]["error"] and "Every column" not in rows[0]["ran"]["error"]


@pytest.mark.skipif(not git_run.available(), reason="the history needs Git")
def test_a_save_says_its_version_and_record(project):
    path = project / "orders.yaml"
    with access.acting(SimpleNamespace(id="t1", name="taeho", display=None)):
        for wrote in ("first", "second"):
            path.write_text(path.read_text() + "\n# " + wrote + "\n")
            job_history.saved(project, "orders", path, wrote=wrote).join()
    rows = [
        row(action="save", kind="change", version=v) for v in ("second", "first", "none")
    ]
    record_view.describe(project, rows, "en")
    second, first = int(rows[0]["detail"][1:]), int(rows[1]["detail"][1:])
    assert second == first + 1
    assert rows[0]["change"]["record"] != rows[1]["change"]["record"]
    assert rows[2]["detail"] is None and "change" not in rows[2]


@pytest.mark.skipif(not git_run.available(), reason="the history needs Git")
def test_the_list_can_start_at_one_record(project):
    path = project / "orders.yaml"
    with access.acting(SimpleNamespace(id="t1", name="taeho", display=None)):
        for n in range(6):
            path.write_text(path.read_text() + f"\n# again {n}\n")
            job_history.saved(project, "orders", path, wrote=f"again{n}").join()
    every = job_history.listing(project, "orders")["records"]
    there = job_history.listing(project, "orders", 2, record=every[2]["id"])
    assert there["records"] == every[2:4] and there["start"] == 2
    assert there["total"] == len(every)
    # On through the record in front of the first of several saves.
    joined = job_history.listing(
        project, "orders", 2, record=every[1]["id"], since=every[4]["id"]
    )
    assert joined["records"] == every[1:6]
    unknown = job_history.listing(project, "orders", 2, record="0" * 40)
    assert unknown["records"] == every[:2] and unknown["start"] == 0
    assert job_history.read(project, "orders", every[3]["id"])["yaml"].count("again") == 3


@pytest.mark.parametrize(
    "permissions, told", [(["audit.view"], False), (["audit.view", "jobs.view"], True)]
)
def test_a_reason_and_a_change_are_for_those_who_may_see_jobs(
    project, monkeypatch, permissions, told
):
    def rows(*given, **more):
        found = [
            row(action="run_failed", ran=dict(error="value 'x' is no number")),
            row(action="save", change=dict(record="abc"), ran=dict(rows=3)),
        ]
        return dict(rows=found, more=False)

    server = signin.SignIn(project, signin.settings(url="https://a.example"))
    monkeypatch.setattr(server.store, "audit_list", rows)
    monkeypatch.setattr(record_view, "describe", lambda root, found, lang: {})
    who = SimpleNamespace(permissions=frozenset(permissions))
    handler = SimpleNamespace(language=lambda: "en")
    failed, saved = server.do_audit_list(handler, who, {}, [])["rows"]
    assert ("ran" in failed) is told and ("change" in saved) is told
    assert failed["action"] == "run_failed" and saved["ran"] == dict(rows=3)
