"""A load belongs to a job and a run ID together."""

import pytest

from icebrewer import engine, jobs, pipeline, storage


def job(root, name, data, *, after=None, mode="append", options="", target="t.sales"):
    (root / f"{name}.csv").write_text(data)
    path = root / f"{name}.yaml"
    path.write_text(
        (f"after: [{after}]\n" if after else "")
        + f"collect: {{s: {{path: {name}.csv{options}}}}}\n"
        + f"serve:\n  {target}: {{from: s, mode: {mode}}}\n"
    )
    jobs.apply(root, path)


def ids(root, target="t.sales"):
    table = storage.catalog(root).load_table(target)
    return sorted(table.scan().to_arrow()["id"].to_pylist())


def statuses(root, name):
    return [r["status"] for r in jobs.logs(root, name)]


@pytest.mark.parametrize("target", ["t.sales", "raw.sales"])
def test_two_jobs_started_with_one_run_id(tmp_path, target):
    job(tmp_path, "online", "id\n1\n2\n", target=target)
    job(tmp_path, "store", "id\n3\n4\n", target=target)
    for name in ("online", "store"):
        jobs.run(tmp_path, name, run_id="2026-12-24")
        assert statuses(tmp_path, name) == ["success"]
    assert ids(tmp_path, target) == [1, 2, 3, 4]
    # Each job still knows its own load.
    for name in ("online", "store"):
        jobs.run(tmp_path, name, run_id="2026-12-24")
    assert ids(tmp_path, target) == [1, 2, 3, 4]


@pytest.mark.parametrize(
    "options, mode",
    [("", "append"), (", only_new: true", "append"), ("", "upsert, key: [id]")],
)
def test_chain_child_writes_the_parents_table(tmp_path, options, mode):
    job(tmp_path, "online", "id\n1\n2\n", mode=mode, options=options)
    job(tmp_path, "store", "id\n3\n4\n", after="online", mode=mode, options=options)
    jobs.run(tmp_path, "online")
    assert ids(tmp_path) == [1, 2, 3, 4]
    assert statuses(tmp_path, "store") == ["success"]


def test_child_which_changes_nothing_records_its_own_run(tmp_path):
    job(tmp_path, "online", "id\n1\n", mode="upsert, key: [id]")
    job(tmp_path, "store", "id\n1\n", after="online", mode="upsert, key: [id]")
    jobs.run(tmp_path, "online", run_id="day")
    jobs.run(tmp_path, "online", run_id="day")
    assert statuses(tmp_path, "store") == ["success", "success"]
    assert statuses(tmp_path, "online") == ["success", "success"]


def test_snapshot_without_a_job_counts_by_the_run_id(tmp_path):
    job(tmp_path, "online", "id\n1\n2\n")
    # As 0.1.0 wrote it: a run ID and no job.
    text = (tmp_path / "online.yaml").read_text()
    doc = pipeline.compile_graph(pipeline.parse(text))
    engine.execute(doc, tmp_path, run_id="day")
    jobs.run(tmp_path, "online", run_id="day")
    assert ids(tmp_path) == [1, 2]
    assert statuses(tmp_path, "online") == ["success"]


def test_a_retry_from_a_second_clone_adds_nothing(tmp_path, monkeypatch):
    shared = tmp_path / "catalog"
    shared.mkdir()
    cat = storage.catalog(shared)
    monkeypatch.setattr(storage, "catalog", lambda root: cat)
    for clone in ("first", "second"):
        root = tmp_path / clone
        root.mkdir()
        job(root, "online", "id\n1\n2\n")
        jobs.run(root, "online", run_id="day")
        assert statuses(root, "online") == ["success"]
        assert ids(root) == [1, 2]


def test_renamed_file_is_another_job(tmp_path):
    job(tmp_path, "online", "id\n1\n2\n")
    jobs.run(tmp_path, "online", run_id="day")
    (tmp_path / "online.yaml").rename(tmp_path / "moved.yaml")
    jobs.apply(tmp_path, tmp_path / "moved.yaml")
    jobs.run(tmp_path, "moved", run_id="day")
    assert ids(tmp_path) == [1, 1, 2, 2]


def test_resume_does_not_take_another_jobs_load_for_its_own(tmp_path, monkeypatch):
    job(tmp_path, "online", "id\n1\n2\n")
    job(tmp_path, "store", "id\n3\n4\n", after="online")
    load = storage.load

    def fail(cat, step, data, *args, **kwargs):
        if 3 in data["id"].to_pylist():
            raise RuntimeError("disk full")
        return load(cat, step, data, *args, **kwargs)

    monkeypatch.setattr(storage, "load", fail)
    with pytest.raises(Exception, match="disk full"):
        jobs.run(tmp_path, "online")
    monkeypatch.undo()
    failed = jobs.logs(tmp_path, "store")[0]
    jobs.run(tmp_path, "store", run_id=failed["run_id"], resume=True)
    assert ids(tmp_path) == [1, 2, 3, 4]


def test_stored_dates_of_two_jobs_with_one_run_id(tmp_path):
    for name in ("online", "store"):
        job(tmp_path, name, "id\n1\n")
        path = tmp_path / f"{name}.yaml"
        path.write_text("run_date: {days_ago: 0}\n" + path.read_text())
        jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "online", run_id="load", date="2026-01-01")
    jobs.run(tmp_path, "store", run_id="load", date="2026-02-02")
    days = jobs.run_days(tmp_path, {"load"})
    table = storage.catalog(tmp_path).load_table("t.sales")
    found = [
        days["load", snap.summary.get("icebrewer.job")]
        for snap in storage.published(table)
    ]
    assert found == ["2026-01-01", "2026-02-02"]


def test_retry_with_the_same_id_still_counts_the_loaded_table(tmp_path):
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    path = tmp_path / "j.yaml"
    path.write_text(
        "collect: {a: a.csv}\nserve:\n"
        "  t.x: {from: a, mode: append}\n"
        "  t.y: {from: a, mode: append, check: {min_rows: 5}}\n"
    )
    jobs.apply(tmp_path, path)
    for _ in range(2):
        with pytest.raises(ValueError, match="at least") as failed:
            jobs.run(tmp_path, "j", run_id="one")
        assert failed.value.status == "partial"
        assert failed.value.loaded == failed.value.appended == ["t.x"]
    first, second = jobs.logs(tmp_path, "j")
    for run in (first, second):
        assert (run["status"], run["tables_loaded"]) == ("partial", 1)
    assert ids(tmp_path, "t.x") == [1, 2]


def test_retry_counts_a_table_with_no_file_left_to_read(tmp_path):
    job(tmp_path, "j", "id\n1\n", options=", only_new: true")
    jobs.run(tmp_path, "j", run_id="one")
    jobs.run(tmp_path, "j", run_id="one")
    assert [r["tables_loaded"] for r in jobs.logs(tmp_path, "j")] == [1, 1]
