"""Table care and new_columns: add on one table. Each test compares rows."""

import threading

import pyarrow as pa
import pyarrow.parquet as parquet
import pytest

from icebrewer import care, care_guard, care_lock, engine, jobs, pipeline
from icebrewer import server, storage

NAME = "shop.orders"


def job(mode="append", *, path="o*.csv", only_new=False, raw=False, extra=""):
    return f"""
collect:
  orders:
    path: '{path}'
    only_new: {str(only_new).lower()}
{"    save_raw: raw.orders" if raw else ""}
serve:
  {NAME}:
    from: orders
    mode: {mode}
    new_columns: add
{"    key: id" if mode == "upsert" else ""}
{extra}
"""


def graph(*args, **kwargs):
    return pipeline.compile_graph(pipeline.parse(job(*args, **kwargs)))


def put(root, name, text):
    (root / name).write_text(text)


def table(root, name=NAME):
    return storage.catalog(root).load_table(name)


def rows(root, name=NAME, snapshot=None):
    options = {"snapshot_id": snapshot} if snapshot else {}
    found = table(root, name).scan(**options).to_arrow().to_pylist()
    return sorted(found, key=lambda row: row["id"])


def types(root, name=NAME):
    return {f.name: str(f.field_type) for f in table(root, name).schema().fields}


def files(root, name=NAME):
    return len(list(table(root, name).scan().plan_files()))


def tidy(root, *parts, name=NAME):
    result = care.run(root, name, parts or care.PARTS, keep_days=0, keep=1)
    assert not result.get("failed"), result
    assert all("refused" not in d and "error" not in d for d in result["done"]), result
    return {d["part"]: d for d in result["done"]}


def every_snapshot_reads(root, name=NAME):
    for snapshot in storage.published(table(root, name)):
        table(root, name).scan(snapshot_id=snapshot.snapshot_id).to_arrow()


@pytest.mark.parametrize(
    "layout",
    [
        "",
        "    table: {partition: [qty], sort: [id]}",
        "    table: {sort: [qty desc, ratio]}",
    ],
)
def test_merge_over_files_from_before_a_column_and_a_wider_type(tmp_path, layout):
    doc = graph(path="o.parquet", extra=layout)

    def load(run_id, ids, qty, ratio, label, **more):
        data = {
            "id": pa.array(ids, pa.int64()),
            "qty": pa.array([1] * len(ids), qty),
            "ratio": pa.array([0.5] * len(ids), ratio),
            "label": label,
            **more,
        }
        parquet.write_table(pa.table(data), tmp_path / "o.parquet")
        engine.execute(doc, tmp_path, run_id)

    coded = pa.array(["a"]).dictionary_encode()
    load("one", [1], pa.int32(), pa.float32(), pa.array(["a"]))
    load("two", [2], pa.int32(), pa.float32(), coded)
    # A value which int cannot hold, and one which float cannot.
    parquet.write_table(
        pa.table(
            {
                "id": [3],
                "qty": [3_000_000_000],
                "ratio": [0.1],
                "label": ["c"],
                "note": ["new"],
            }
        ),
        tmp_path / "o.parquet",
    )
    engine.execute(doc, tmp_path, "three")
    load("four", [4], pa.int64(), pa.float64(), coded, note=pa.array(["more"]))
    assert types(tmp_path)["qty"] == "long" and types(tmp_path)["ratio"] == "double"
    before = rows(tmp_path)
    assert [r["note"] for r in before] == [None, None, "new", "more"]
    assert [r["qty"] for r in before] == [1, 1, 3_000_000_000, 1]
    count = files(tmp_path)
    tidy(tmp_path, "compact")
    assert rows(tmp_path) == before
    if "partition" not in layout:
        assert files(tmp_path) == 1
    else:
        assert files(tmp_path) <= count
    every_snapshot_reads(tmp_path)
    tidy(tmp_path)
    assert rows(tmp_path) == before
    every_snapshot_reads(tmp_path)
    load("five", [5], pa.int32(), pa.float32(), pa.array(["e"]))
    assert rows(tmp_path)[:4] == before and rows(tmp_path)[4]["note"] is None


def test_expiry_then_rollback_then_a_new_column(tmp_path):
    doc = graph()
    for number in (1, 2, 3):
        put(tmp_path, "o.csv", f"id,amt\n{number},{number}0\n")
        engine.execute(doc, tmp_path, f"run{number}")
    tidy(tmp_path, "expire")
    older = table(tmp_path).current_snapshot().snapshot_id
    put(tmp_path, "o.csv", "id,amt\n4,40\n")
    engine.execute(doc, tmp_path, "run4")
    storage.rollback(storage.catalog(tmp_path), NAME, older)
    before = rows(tmp_path)
    assert [r["id"] for r in before] == [1, 2, 3]
    put(tmp_path, "o.csv", "id,amt,coupon\n5,50,W\n")
    engine.execute(doc, tmp_path, "run5")
    expected = [dict(r, coupon=None) for r in before]
    expected.append({"id": 5, "amt": 50, "coupon": "W"})
    assert rows(tmp_path) == expected
    tidy(tmp_path)
    assert rows(tmp_path) == expected
    every_snapshot_reads(tmp_path)
    # History keeps its numbers and still says which load added the column.
    steps = graph()["steps"]
    shown = server.history(tmp_path, steps)["publish"]
    assert [(s["number"], s.get("new_columns")) for s in shown] == [
        (5, ["coupon"]),
        (6, None),
    ]


def test_only_new_across_expiry_merging_and_a_new_column(tmp_path):
    doc = graph(only_new=True)
    put(tmp_path, "o1.csv", "id,amt\n1,10\n")
    engine.execute(doc, tmp_path, "one")
    put(tmp_path, "o2.csv", "id,amt\n2,20\n")
    engine.execute(doc, tmp_path, "two")
    tidy(tmp_path)
    put(tmp_path, "o3.csv", "id,amt,coupon\n3,30,W\n")
    engine.execute(doc, tmp_path, "three")
    tidy(tmp_path)
    expected = [
        {"id": 1, "amt": 10, "coupon": None},
        {"id": 2, "amt": 20, "coupon": None},
        {"id": 3, "amt": 30, "coupon": "W"},
    ]
    assert rows(tmp_path) == expected
    engine.execute(doc, tmp_path, "nothing")
    assert rows(tmp_path) == expected
    # Once a file with the column is loaded, one without it is refused.
    put(tmp_path, "o4.csv", "id,amt\n4,40\n")
    with pytest.raises(ValueError):
        engine.execute(doc, tmp_path, "older")
    assert rows(tmp_path) == expected
    put(tmp_path, "o4.csv", "id,amt,coupon,memo\n4,40,X,hi\n")
    engine.execute(doc, tmp_path, "four")
    tidy(tmp_path)
    assert rows(tmp_path) == [dict(r, memo=None) for r in expected] + [
        {"id": 4, "amt": 40, "coupon": "X", "memo": "hi"}
    ]


@pytest.mark.parametrize("only_new", [False, True])
def test_resume_with_raw_tables_after_care(tmp_path, only_new):
    mode = "upsert" if only_new else "overwrite"
    path = tmp_path / "daily.yaml"

    def text(least):
        return job(
            mode, only_new=only_new, raw=True, extra=f"    check: {{min_rows: {least}}}"
        )

    path.write_text(text(1))
    put(tmp_path, "o1.csv", "id,amt\n1,10\n")
    jobs.run(tmp_path, path, "one")
    if not only_new:
        (tmp_path / "o1.csv").unlink()
    put(tmp_path, "o2.csv", "id,amt,coupon\n2,20,W\n")
    path.write_text(text(99))
    with pytest.raises(ValueError, match="at least"):
        jobs.run(tmp_path, path, "two")
    assert [r["id"] for r in rows(tmp_path)] == [1]
    raw = rows(tmp_path, "raw.orders")
    for name in ("raw.orders", NAME):
        tidy(tmp_path, name=name)
    assert rows(tmp_path, "raw.orders") == raw
    path.write_text(text(1))
    jobs.run(tmp_path, path, resume=True)
    expected = [{"id": 2, "amt": 20, "coupon": "W"}]
    if only_new:
        expected.insert(0, {"id": 1, "amt": 10, "coupon": None})
    assert rows(tmp_path) == expected
    for name in ("raw.orders", NAME):
        tidy(tmp_path, name=name)
        every_snapshot_reads(tmp_path, name)
    assert rows(tmp_path) == expected


def two_loads(root, mode="append"):
    doc = graph(mode)
    for number in (1, 2):
        put(root, "o.csv", f"id,amt\n{number},{number}0\n")
        engine.execute(doc, root, f"run{number}")
    put(root, "o.csv", "id,amt,coupon\n3,30,W\n")
    return doc


ADDED = [
    {"id": 1, "amt": 10, "coupon": None},
    {"id": 2, "amt": 20, "coupon": None},
    {"id": 3, "amt": 30, "coupon": "W"},
]


@pytest.mark.parametrize("mode", ["append", "upsert"])
def test_a_load_which_adds_a_column_waits_for_care(tmp_path, mode):
    doc = two_loads(tmp_path, mode)
    loading = threading.Thread(target=engine.execute, args=(doc, tmp_path, "waits"))
    with care_lock.tidying(tmp_path, NAME):
        loading.start()
        loading.join(1)
        assert loading.is_alive()
        assert types(tmp_path) == {"id": "long", "amt": "long"}
    loading.join(30)
    assert not loading.is_alive() and rows(tmp_path) == ADDED


@pytest.mark.parametrize("mode", ["append", "upsert"])
def test_care_started_while_a_new_column_is_staged(tmp_path, monkeypatch, mode):
    doc = two_loads(tmp_path, mode)
    publish, met = storage.publish, []
    log = len(table(tmp_path).metadata.metadata_log)

    def late(*args):
        before = rows(tmp_path)
        with pytest.raises(care_guard.Refused):
            care.run(tmp_path, NAME, keep_days=0, keep=1)
        met.append(rows(tmp_path) == before)
        publish(*args)

    monkeypatch.setattr(storage, "publish", late)
    engine.execute(doc, tmp_path, "third")
    assert met == [True] and rows(tmp_path) == ADDED
    # One commit holds the rows, the column and the table's properties.
    after = table(tmp_path)
    assert len(after.metadata.metadata_log) == log + 1
    assert after.current_snapshot().summary["icebrewer.new-columns"] == '["coupon"]'
    assert after.properties["icebrewer.metadata-kept"] == "5"


def test_the_first_commit_which_trims_metadata_also_adds_a_column(tmp_path):
    doc = two_loads(tmp_path)
    one = table(tmp_path)
    one.transaction().remove_properties(
        "icebrewer.metadata-kept", "write.metadata.previous-versions-max"
    ).commit_transaction()
    log = len(table(tmp_path).metadata.metadata_log)
    engine.execute(doc, tmp_path, "third")
    after = table(tmp_path)
    assert rows(tmp_path) == ADDED
    assert after.properties["icebrewer.metadata-kept"] == "5"
    assert len(after.metadata.metadata_log) == min(log + 1, 5)


def test_a_merge_loses_to_a_load_which_added_a_column(tmp_path, monkeypatch):
    """A load which care's lock did not reach, committing during a merge."""
    doc = two_loads(tmp_path)
    publish = storage.publish

    def late(*args):
        monkeypatch.setattr(storage, "publish", publish)
        engine._execute(doc, tmp_path, "sneaks")
        publish(*args)

    monkeypatch.setattr(storage, "publish", late)
    result = care.run(tmp_path, NAME, ("compact",), keep_days=0, keep=1)
    assert result["done"][0]["refused"]["key"] == "careMoved"
    assert rows(tmp_path) == ADDED
    every_snapshot_reads(tmp_path)
