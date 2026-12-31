"""What a table page says: rows now, what a load changed, how the last try
went, and rows filtered and ordered over the whole table."""

import json

import pytest

from icebrewer import i18n, job_history, jobs, storage, table_rows, table_view
from test_jobs_table import record

TABLE = "c.sales"


def apply(root, mode="overwrite", extra=""):
    # Applying reads the file which the job collects.
    if not (root / "a.csv").exists():
        (root / "a.csv").write_text("id,name\n1,n1\n")
    (root / "sales.yaml").write_text(
        "collect: {a: a.csv}\n"
        f"serve:\n  {TABLE}: {{from: a, mode: {mode}{extra}}}\n"
    )
    jobs.apply(root, root / "sales.yaml", "sales")


def load(root, numbers):
    (root / "a.csv").write_text(
        "id,name\n" + "".join(f"{i},n{i}\n" for i in numbers)
    )
    jobs.run(root, "sales")


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    monkeypatch.setenv("HOME", str(tmp_path))
    apply(tmp_path)
    load(tmp_path, range(200))
    return tmp_path


def view(root):
    return table_view.view(root, TABLE, "en")


def first_snapshot(root):
    return view(root)["snapshots"][-1]["id"]


def test_a_full_replace_says_what_it_added_and_removed(root):
    load(root, range(200, 400))
    newest = view(root)["snapshots"][0]
    assert (newest["change"], newest["added"], newest["deleted"]) == (0, 200, 200)


def test_the_head_counts_the_present_rows_after_going_back(root):
    load(root, range(300))
    table_view.rollback(root, TABLE, first_snapshot(root), None)
    found = view(root)
    assert found["rows"] == 200
    assert [s["current"] for s in found["snapshots"]] == [False, True]


def test_snapshots_lead_to_the_run_which_made_them(root):
    newest = view(root)["snapshots"][0]
    assert newest["job"] == "sales"
    assert jobs.logs(root, "sales")[0]["run_id"] == newest["run_id"]


def test_a_failed_try_is_told_apart_from_the_last_success(root):
    apply(root, extra=", check: {min_rows: 30}")
    with pytest.raises(Exception):
        load(root, range(5))
    writer = view(root)["writer"]
    assert writer["last"]["status"] == "failed"
    assert "30" in writer["last"]["reason"] and "5" in writer["last"]["reason"]
    assert writer["good"]["run_id"] != writer["last"]["run_id"]
    assert table_view.tree(root)["tables"][0]["good"] == writer["good"]["started"]


@pytest.mark.parametrize(
    "status,stopped,said",
    [
        ("failed", False, "failed"),
        ("failed", True, "stopped"),
        ("partial", True, "stopped"),
        ("held", False, "held"),
        ("not_run", False, "not_run"),
    ],
)
def test_stopped_and_held_are_not_failed(root, status, stopped, said):
    record(root, "sales", status, tables=(TABLE,))
    if stopped:
        with jobs.database(root) as db:
            row = db.execute(
                "SELECT rowid, sources FROM runs ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            sources = json.loads(row["sources"] or "{}")
            sources.setdefault("icebrewer:resume", {})["stopped"] = True
            db.execute(
                "UPDATE runs SET sources=? WHERE rowid=?",
                (json.dumps(sources), row["rowid"]),
            )
    assert view(root)["writer"]["last"]["status"] == said
    assert table_view.tree(root)["tables"][0]["status"] == said
    assert table_view.state(root, TABLE)["newest"][1] == said


def rows(root, **body):
    return table_view.rows(root, TABLE, dict(request="r", **body), "en")


def test_filter_and_order_reach_past_the_first_rows(root):
    found = rows(
        root,
        filters=[dict(column="id", op="ge", value="150")],
        sort=dict(column="id", desc=True),
    )
    assert found["values"][0] == ["199", "n199"]
    assert (found["read"], found["matched"], found["complete"]) == (200, 50, True)
    found = rows(root, filters=[dict(column="name", op="contains", value="N19")])
    assert found["matched"] == 11


def test_an_older_snapshot_is_read_as_it_was(root):
    first = first_snapshot(root)
    load(root, range(1000, 1003))
    assert rows(root)["total"] == 3
    assert rows(root, snapshot=first)["values"][0] == ["0", "n0"]


def test_what_was_not_read_is_said(root, monkeypatch):
    monkeypatch.setattr(table_rows, "MAX_ROWS", 60)
    found = rows(root, sort=dict(column="id", desc=True))
    assert (found["read"], found["total"]) == (60, 200)
    assert (found["complete"], found["stopped"]) == (False, "rows")
    monkeypatch.setattr(table_rows, "MAX_ROWS", 10_000)
    monkeypatch.setattr(table_rows, "SECONDS", -1)
    found = rows(root, sort=dict(column="id", desc=True))
    assert (found["read"], found["complete"], found["stopped"]) == (0, False, "time")


def test_a_read_which_the_person_stops(root, monkeypatch):
    mask = table_rows._mask

    def stopped(batch, one):
        table_rows.stop(root, "r")
        return mask(batch, one)

    monkeypatch.setattr(table_rows, "_mask", stopped)
    # Two files: the stop is looked at between them.
    apply(root, mode="append")
    load(root, range(200, 210))
    found = rows(root, filters=[dict(column="id", op="ge", value="0")])
    assert (found["complete"], found["stopped"]) == (False, "person")
    assert found["read"] < found["total"] == 210


@pytest.mark.parametrize(
    "body",
    [
        dict(filters=[dict(column="id", op="eq", value="abc")]),
        dict(filters=[dict(column="nothing", op="eq", value="1")]),
        dict(sort=dict(column="nothing", desc=False)),
    ],
)
def test_a_filter_which_does_not_fit_is_said(root, body):
    said = i18n.strings("en")["tablesUnfit"].split("{")[0]
    assert rows(root, **body)["error"].startswith(said)


def test_the_rows_which_would_leave(root):
    first = first_snapshot(root)
    load(root, range(150, 260))
    table = storage.catalog(root).load_table(TABLE)
    found = table_rows.dropped(table, first)
    assert found["count"] == 60
    assert found["values"][0] == ["200", "n200"]


def test_the_version_which_made_the_stored_values(root):
    assert view(root)["version"] is None
    # The change history numbers the versions, as it does for the job list.
    job_history.record(root)
    apply(root, mode="append")
    job_history.record(root)
    version = view(root)["version"]
    assert version == dict(registered=2, loaded=1, known=True)
