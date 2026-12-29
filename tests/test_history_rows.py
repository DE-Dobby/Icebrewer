"""The rows of one step in two versions of a job."""

import pytest

from history_fake import changed, isolate, project
from icebrewer import history_rows, job_history as history
from icebrewer.history_api import request

JOB = """name: Daily sales
collect:
  orders: orders.csv
transform:
  paid:
    from: orders
    filter: status = 'paid'
  one:
    from: paid
    dedupe: id
serve:
  demo.sales:
    from: one
    mode: overwrite
"""
ORDERS = "id,status,amount\n1,paid,3\n2,sent,4\n3,paid,5\n"


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")


@pytest.fixture
def root(tmp_path):
    folder = project(tmp_path / "shop")
    (folder / "daily.yaml").write_text(JOB)
    (folder / "orders.csv").write_text(ORDERS)
    history.record(folder)
    return folder


def rows(root, step="paid", before=None, after="now", **more):
    record = before or history.listing(root, "daily")["records"][-1]["id"]
    body = dict(job="daily", before=record, after=after, step=step, before_step=step)
    return request(root, "changes_rows", dict(body, **more))


def test_rows_which_came_and_went_are_told_apart_by_a_key(root):
    (root / "daily.yaml").write_text(changed(JOB, "'paid'", "'sent'"))
    found = rows(root)
    assert found["before"]["total"] == 2 and found["after"]["total"] == 1
    assert found["match"]["key"] == ["id"]
    assert found["match"]["counts"] == dict(added=1, removed=2, changed=0)
    marks = [(r["mark"], (r["before"] or r["after"])[0]) for r in found["match"]["rows"]]
    assert sorted(marks) == [("added", "2"), ("removed", "1"), ("removed", "3")]


def test_without_a_key_no_row_is_said_to_have_gone(root):
    (root / "daily.yaml").write_text(
        changed(JOB.replace("dedupe: id", "filter: id > 0"), "'paid'", "'sent'")
    )
    history.record(root)
    newest, oldest = history.listing(root, "daily")["records"]
    found = rows(root, before=newest["id"])
    assert found["match"] is None
    assert found["before"]["total"] == 1 and len(found["before"]["rows"]) == 1


def test_a_version_which_cannot_be_worked_out_says_why(root):
    (root / "daily.yaml").write_text(changed(JOB, "status = 'paid'", "amount > 3"))
    (root / "orders.csv").write_text("id,amount\n1,3\n2,4\n")
    found = rows(root)
    assert found["before"]["state"] == "error"
    assert found["before"]["step"] == "paid" and "status" in found["before"]["error"]
    assert found["after"]["state"] == "ok" and found["match"] is None
    (root / "orders.csv").unlink()
    found = rows(root)
    assert found["before"]["state"] == found["after"]["state"] == "error"
    assert found["before"]["step"] == "orders"


def test_a_table_shows_the_rows_which_go_into_it_and_nothing_is_loaded(root):
    before = sorted(p.name for p in root.iterdir())
    found = rows(root, step="serve.demo.sales")
    assert found["after"]["total"] == 2
    assert not (root / ".icebrewer" / "warehouse").exists()
    assert sorted(p.name for p in root.iterdir()) == before


def test_a_step_which_a_version_did_not_have_has_no_rows(root):
    found = rows(root, before=None, step="gone")
    assert found["before"] == found["after"] == dict(state="none")


def test_the_job_as_it_is_now_needs_no_record(tmp_path):
    folder = project(tmp_path / "new")
    (folder / "daily.yaml").write_text(JOB)
    (folder / "orders.csv").write_text(ORDERS)
    body = dict(job="daily", after="now", step="paid")
    found = request(folder, "changes_rows", body)
    assert found["before"] == dict(state="none") and found["after"]["total"] == 2


def test_a_file_outside_the_project_is_not_read_as_now(root, tmp_path):
    other = tmp_path / "other.yaml"
    other.write_text(JOB)
    record = history.listing(root, "daily")["records"][0]["id"]
    (root / "daily.yaml").unlink()
    (root / "daily.yaml").symlink_to(other)
    found = rows(root, before=record)
    assert found["after"]["state"] == "error" and "rows" not in found["after"]


def test_a_changed_helper_keeps_old_step_code_from_running(root):
    # No step names the helper: the record holds it because step code imports it.
    recorded = {"kind.py": "from helpers import LIMIT\n", "helpers.py": "LIMIT = 1\n"}
    for name, text in recorded.items():
        (root / name).write_text(text)
    steps = dict(one=dict(python="kind.py"))

    def found():
        return history_rows.changed_code(root, root / "daily.yaml", recorded, steps)

    assert found() is None
    (root / "helpers.py").write_text("LIMIT = 2\n")
    assert found() == "helpers.py"
    (root / "helpers.py").unlink()
    assert found() == "helpers.py"


def test_a_step_is_not_refused_for_a_file_which_it_does_not_use(root):
    (root / "code").mkdir()
    (root / "code/helper.py").write_text("LIMIT = 1\n")
    (root / "code/keep.py").write_text(
        "from helper import LIMIT\n\n\ndef run(table):\n    return table\n"
    )
    job = JOB.replace("    dedupe: id\n", "    python: code/keep.py\n")
    (root / "daily.yaml").write_text(job)
    history.record(root)
    record = history.listing(root, "daily")["records"][0]["id"]
    (root / "code/helper.py").write_text("LIMIT = 2\n")
    # The filter in front of the Python step uses no code file.
    assert rows(root, before=record)["before"]["state"] == "ok"
    found = rows(root, step="one", before=record)["before"]
    assert (found["why"], found["file"]) == ("code", "code/helper.py")
