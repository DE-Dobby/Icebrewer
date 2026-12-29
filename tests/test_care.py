"""Table care: what stays, what goes, and that no row is ever lost by it."""

import os
import shutil
import threading
import time
import unicodedata
from datetime import datetime, timezone

import pyarrow as pa
import pytest
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.table.update import SetPropertiesUpdate

from icebrewer import care, care_guard, care_lock, engine, files, jobs, pipeline
from icebrewer import preview, run_date, storage
from icebrewer.care_guard import Refused

NAME = "shop.orders"


def job(mode="append", *, only_new=False, raw=False, table=NAME, extra=""):
    return pipeline.compile_graph(
        pipeline.parse(f"""
collect:
  orders:
    path: 'data/*.csv'
    only_new: {str(only_new).lower()}
{"    save_raw: raw.orders" if raw else ""}
serve:
  {table}:
    from: orders
    mode: {mode}
{"    key: id" if mode == "upsert" else ""}
{extra}
""")
    )


def put(root, filename, *rows):
    (root / "data").mkdir(exist_ok=True)
    (root / "data" / filename).write_text(
        "id,v,day\n" + "".join(f"{i},{v},2026-01-0{d}\n" for i, v, d in rows)
    )


def load_many(root, count=8, mode="append", **options):
    """One run for each of ``count`` rows, a snapshot and a file each."""
    doc = job(mode, **options)
    for i in range(count):
        if not options.get("only_new"):
            for old in (root / "data").glob("*.csv"):
                old.unlink()
        put(root, f"n{i:03}.csv", (i, count - i, 1 + i % 3))
        engine.execute(doc, root, f"run{i}")
    return doc


def table(root, name=NAME):
    return storage.catalog(root).load_table(name)


def rows(root, name=NAME, snapshot=None):
    found = table(root, name).scan(**({"snapshot_id": snapshot} if snapshot else {}))
    return sorted(found.to_arrow().to_pylist(), key=repr)


def opened(root, name=NAME):
    return care.Table(root, care.open_catalog(root), name)


def folder(root, name=NAME):
    return root / ".icebrewer" / name.replace(".", os.sep)


def disk(root):
    """Every file of the project with its bytes."""
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and "locks" not in p.parts
    }


def age(path, days=10):
    then = time.time() - days * 86400
    for found in [path, *path.rglob("*")]:
        if found.is_file():
            os.utime(found, (then, then))


def tidy(root, *parts, name=NAME, keep=1, days=0, **options):
    return care.run(
        root, name, parts or care.PARTS, keep_days=days, keep=keep, **options
    )


def done(result):
    assert not result.get("failed"), result
    assert all("refused" not in d and "error" not in d for d in result["done"]), result
    return {d["part"]: d for d in result["done"]}


def snapshots(root, name=NAME):
    return [s.snapshot_id for s in table(root, name).metadata.snapshots]


def every_file_is_there(root, name=NAME):
    """All that any snapshot of the table reads can be read."""
    for snapshot in storage.published(table(root, name)):
        table(root, name).scan(snapshot_id=snapshot.snapshot_id).to_arrow()


# Preview


def test_preview_reads_and_writes_nothing(tmp_path):
    load_many(tmp_path, 6)
    age(folder(tmp_path))
    (folder(tmp_path) / "data" / "left.parquet").write_bytes(b"x")
    age(folder(tmp_path))
    before = disk(tmp_path)
    found = care.preview(opened(tmp_path), keep_days=0, keep=1)
    assert disk(tmp_path) == before
    assert found["refused"] is None
    assert found["expire"]["count"] == 5
    assert found["compact"] == dict(count=6, into=1)
    assert found["orphans"] == dict(count=1, bytes=1)
    assert found["rows"] == 6 and found["files"] == 6 and found["small"] == 6


def test_the_defaults_keep_everything_new(tmp_path):
    load_many(tmp_path, 12)
    assert care.preview(opened(tmp_path))["expire"]["count"] == 0
    # Older than the days, yet among the newest ten.
    assert care.preview(opened(tmp_path), keep_days=0)["expire"]["count"] == 2


# Every load mode


@pytest.mark.parametrize("mode", ["append", "overwrite", "upsert", "create"])
def test_rows_stay_and_the_next_load_works(tmp_path, mode):
    if mode == "create":
        put(tmp_path, "a.csv", (1, 1, 1))
        doc = job("create")
        engine.execute(doc, tmp_path, "run0")
    else:
        doc = load_many(tmp_path, 6, mode)
    age(folder(tmp_path))
    before = rows(tmp_path)
    result = tidy(tmp_path)
    done(result)
    assert rows(tmp_path) == before
    assert result["before"]["rows"] == result["after"]["rows"] == len(before)
    every_file_is_there(tmp_path)
    # A rerun of a run whose snapshot is gone adds nothing.
    engine.execute(doc, tmp_path, "run0")
    assert rows(tmp_path) == before
    if mode != "create":
        put(tmp_path, "z.csv", (100, 7, 2))
        engine.execute(doc, tmp_path, "later")
        if mode == "overwrite":
            assert [r["id"] for r in rows(tmp_path)] != [r["id"] for r in before]
        else:
            assert {r["id"] for r in rows(tmp_path)} >= {r["id"] for r in before} | {100}


def test_replace_date_after_care(tmp_path):
    text = """
run_date: {days_ago: 0, timezone: UTC}
collect:
  orders: {path: 'data/*.csv'}
serve:
  shop.orders:
    from: orders
    mode: replace_date
    date_column: day
"""
    doc = pipeline.compile_graph(pipeline.parse(text))

    def day(date, run, *found):
        shutil.rmtree(tmp_path / "data", ignore_errors=True)
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "a.csv").write_text(
            "id,day\n" + "".join(f"{i},{date}\n" for i in found)
        )
        with run_date.bound(doc["run_date"], date):
            engine.execute(doc, tmp_path, run)

    for n, date in enumerate(["2026-01-01", "2026-01-02", "2026-01-03"]):
        day(date, f"run{n}", n)
    before = rows(tmp_path)
    done(tidy(tmp_path))
    assert rows(tmp_path) == before
    day("2026-01-02", "again", 9)
    assert [r["id"] for r in rows(tmp_path)].count(9) == 1 and len(rows(tmp_path)) == 3


# What only_new and the repeated append check read from old snapshots


@pytest.mark.parametrize("parts", [("expire",), ("compact",), care.PARTS])
def test_only_new_loads_no_file_twice(tmp_path, parts):
    doc = load_many(tmp_path, 8, only_new=True)
    age(folder(tmp_path))
    before = rows(tmp_path)
    done(tidy(tmp_path, *parts))
    if "compact" in parts:
        done(tidy(tmp_path, "expire"))
    engine.execute(doc, tmp_path, "after")
    assert rows(tmp_path) == before
    put(tmp_path, "new.csv", (50, 1, 1))
    engine.execute(doc, tmp_path, "more")
    assert len(rows(tmp_path)) == len(before) + 1
    # A second round, over what the first one carried.
    age(folder(tmp_path))
    done(tidy(tmp_path))
    engine.execute(doc, tmp_path, "last")
    assert len(rows(tmp_path)) == len(before) + 1


def test_only_new_after_a_rollback_to_a_kept_snapshot(tmp_path):
    doc = load_many(tmp_path, 8, only_new=True)
    done(tidy(tmp_path, "expire", keep=4))
    kept = storage.published(table(tmp_path))[1].snapshot_id
    storage.rollback(storage.catalog(tmp_path), NAME, kept)
    assert len(rows(tmp_path)) == 6
    engine.execute(doc, tmp_path, "back")
    assert sorted(r["id"] for r in rows(tmp_path)) == list(range(8))


@pytest.mark.parametrize("parts", [("expire",), care.PARTS])
def test_a_repeated_append_is_still_noticed(tmp_path, parts):
    load_many(tmp_path, 6)
    done(tidy(tmp_path, *parts))
    (tmp_path / "data" / "n005.csv").unlink()
    put(tmp_path, "n000.csv", (0, 6, 1))
    told = []
    engine.execute(job(), tmp_path, "again", on_repeat=told.append)
    assert told == [NAME]


# Raw tables and resume


def test_a_raw_table_keeps_its_source(tmp_path):
    doc = load_many(tmp_path, 6, "upsert", only_new=True, raw=True)
    saved = rows(tmp_path, "raw.orders")
    age(folder(tmp_path, "raw.orders"))
    done(tidy(tmp_path, name="raw.orders"))
    assert rows(tmp_path, "raw.orders") == saved
    engine.execute(doc, tmp_path, "nothing-new")
    put(tmp_path, "z.csv", (100, 1, 1))
    engine.execute(doc, tmp_path, "more")
    assert len(rows(tmp_path, "raw.orders")) == len(saved) + 1
    assert 100 in {r["id"] for r in rows(tmp_path)}
    engine.execute(doc, tmp_path, "again", transform_only=True)


def test_an_expired_raw_run_is_refused(tmp_path):
    doc = load_many(tmp_path, 4, "overwrite", raw=True)
    done(tidy(tmp_path, "expire", name="raw.orders"))
    before = rows(tmp_path, "raw.orders"), rows(tmp_path)
    with pytest.raises(ValueError, match="table care removed"):
        engine.execute(doc, tmp_path, "run0")
    assert (rows(tmp_path, "raw.orders"), rows(tmp_path)) == before


def apply(root, text):
    (root / "orders.yaml").write_text(text)
    jobs.apply(root, root / "orders.yaml")


JOB = """
collect:
  orders:
    path: 'data/*.csv'
    save_raw: raw.orders
serve:
  shop.orders:
    from: orders
    mode: overwrite
    check:
      min_rows: 2
"""


@pytest.mark.parametrize("parts", [("expire",), care.PARTS])
def test_resume_reads_what_the_failed_run_read(tmp_path, parts):
    put(tmp_path, "a.csv", (1, 1, 1), (2, 2, 1))
    apply(tmp_path, JOB)
    jobs.run(tmp_path, "orders")
    put(tmp_path, "a.csv", (3, 3, 1))
    with pytest.raises(ValueError):
        jobs.run(tmp_path, "orders")
    pinned = table(tmp_path, "raw.orders").current_snapshot().snapshot_id
    # Later runs of another file move the raw table on.
    raw_doc = pipeline.compile_graph(pipeline.parse(JOB.replace("shop.orders", "shop.other")))
    put(tmp_path, "a.csv", (4, 4, 1), (5, 5, 1))
    engine.execute(raw_doc, tmp_path, "other1")
    put(tmp_path, "a.csv", (6, 6, 1), (7, 7, 1))
    engine.execute(raw_doc, tmp_path, "other2")
    age(folder(tmp_path, "raw.orders"))
    done(tidy(tmp_path, *parts, name="raw.orders"))
    assert pinned in snapshots(tmp_path, "raw.orders")
    assert rows(tmp_path, "raw.orders", pinned)[0]["id"] == 3
    # Still refused by its check, and not for a snapshot which is gone.
    with pytest.raises(ValueError) as failure:
        jobs.run(tmp_path, "orders", resume=True)
    assert "min_rows" in str(failure.value) or "at least 2" in str(failure.value)


def test_a_snapshot_named_in_a_job_file_stays(tmp_path):
    load_many(tmp_path, 6)
    named = snapshots(tmp_path)[1]
    text = f"collect:\n  a:\n    table: {NAME}\n    snapshot: '{named}'\n"
    (tmp_path / "later.yaml").write_text(
        text + "serve:\n  shop.copy:\n    from: a\n    mode: overwrite\n"
    )
    done(tidy(tmp_path, "expire"))
    assert named in snapshots(tmp_path) and len(snapshots(tmp_path)) == 2
    assert len(rows(tmp_path, snapshot=named)) == 2


def test_an_unreadable_job_file_stops_expiry_only(tmp_path):
    load_many(tmp_path, 4)
    hidden = tmp_path / "hidden.yaml"
    hidden.write_text("x")
    hidden.chmod(0)
    try:
        result = tidy(tmp_path)
        assert result["done"][0]["refused"]["key"] == "careUnreadable"
        assert len(snapshots(tmp_path)) == 4
    finally:
        hidden.chmod(0o600)


# Marks of incremental loads


def marked_append(root, value=None):
    props = {"load-mode": "append"}
    if value is not None:
        props["icebrewer.incremental.orders"] = str(value)
    found = table(root)
    found.append(pa.table({"id": [100]}), snapshot_properties=props)
    return table(root).current_snapshot().snapshot_id


def newest_mark(root):
    found = table(root)
    snapshot = found.current_snapshot()
    while snapshot:
        if value := snapshot.summary.get("icebrewer.incremental.orders"):
            return value
        snapshot = found.snapshot_by_id(snapshot.parent_snapshot_id)


def seeded(root):
    found = storage.catalog(root)
    found.create_namespace_if_not_exists("shop")
    found.create_table(NAME, pa.schema([("id", pa.int64())]))


def test_expiry_keeps_the_way_back_to_a_mark(tmp_path):
    seeded(tmp_path)
    marked_append(tmp_path, 1)
    marked = marked_append(tmp_path, 2)
    for _ in range(3):
        marked_append(tmp_path)
    done(tidy(tmp_path, "expire"))
    assert marked in snapshots(tmp_path) and len(snapshots(tmp_path)) == 4
    assert newest_mark(tmp_path) == "2"


def test_a_merge_never_carries_a_mark_over_replaced_rows(tmp_path):
    seeded(tmp_path)
    marked_append(tmp_path, 1)
    table(tmp_path).overwrite(
        pa.table({"id": [1]}), snapshot_properties={"load-mode": "overwrite"}
    )
    marked_append(tmp_path)
    marked_append(tmp_path)
    done(tidy(tmp_path, "compact"))
    summary = table(tmp_path).current_snapshot().summary
    assert not [k for k in summary.additional_properties if "incremental" in k]


def test_a_compaction_carries_the_incremental_mark(tmp_path):
    seeded(tmp_path)
    marked_append(tmp_path, 1)
    marked_append(tmp_path, 2)
    marked_append(tmp_path)
    before_merge = marked_append(tmp_path)
    done(tidy(tmp_path, "compact"))
    merged = table(tmp_path).current_snapshot()
    assert merged.summary.get("load-mode") == "compact"
    assert merged.summary.get("icebrewer.incremental.orders") == "2"
    done(tidy(tmp_path, "expire"))
    assert newest_mark(tmp_path) == "2"
    # The merge holds the mark now, so the ones it copied may go.
    assert before_merge not in snapshots(tmp_path)


def test_after_a_rollback_the_older_mark_is_found(tmp_path):
    seeded(tmp_path)
    marked_append(tmp_path, 1)
    marked_append(tmp_path)
    before_merge = marked_append(tmp_path)
    done(tidy(tmp_path, "compact"))
    marked_append(tmp_path, 9)
    done(tidy(tmp_path, "expire", keep=3))
    storage.rollback(storage.catalog(tmp_path), NAME, before_merge)
    assert newest_mark(tmp_path) == "1"


# Merging


def test_merge_keeps_partitions_and_the_sort_order(tmp_path):
    doc = job(extra="    table:\n      partition: [day]\n      sort: [v]")
    for i in range(12):
        put(tmp_path, f"n{i:03}.csv", (i, 12 - i, 1 + i % 3))
        engine.execute(doc, tmp_path, f"run{i}")
        (tmp_path / "data" / f"n{i:03}.csv").unlink()
    before = rows(tmp_path)
    old = table(tmp_path).current_snapshot().snapshot_id
    counts = done(tidy(tmp_path, "compact"))["compact"]
    assert counts["count"] == 12 and counts["into"] == 3
    assert rows(tmp_path) == before
    found = table(tmp_path)
    for task in found.scan().plan_files():
        with found.io.new_input(task.file.file_path).open() as stream:
            values = pa.parquet.read_table(stream)["v"].to_pylist()
        assert values == sorted(values)
    assert rows(tmp_path, snapshot=old) == before
    storage.rollback(storage.catalog(tmp_path), NAME, old)
    assert rows(tmp_path) == before
    put(tmp_path, "again.csv", (90, 1, 1))
    engine.execute(doc, tmp_path, "run3")
    assert rows(tmp_path) == before


def test_merge_keeps_nested_values_nulls_and_nan(tmp_path):
    found = storage.catalog(tmp_path)
    found.create_namespace_if_not_exists("shop")
    schema = pa.schema(
        [
            ("id", pa.int64()),
            ("vector", pa.list_(pa.float32())),
            ("tags", pa.list_(pa.struct([("a", pa.string())]))),
            ("number", pa.float64()),
            ("at", pa.timestamp("us", tz="UTC")),
        ]
    )
    made = found.create_table(NAME, schema)
    for i in range(3):
        made.append(
            pa.table(
                {
                    "id": [i, i + 10],
                    "vector": [[1.5, float(i)], None],
                    "tags": [None, [{"a": "x"}, {"a": None}]],
                    "number": [float("nan"), None],
                    "at": [datetime(2026, 1, 1, tzinfo=timezone.utc), None],
                },
                schema=schema,
            ),
            snapshot_properties={"load-mode": "append"},
        )
    before = repr(rows(tmp_path))
    done(tidy(tmp_path, "compact"))
    assert repr(rows(tmp_path)) == before
    assert len(list(table(tmp_path).scan().plan_files())) == 1


def test_merge_groups_stay_under_the_group_size(tmp_path, monkeypatch):
    load_many(tmp_path, 9)
    size = max(t.file.file_size_in_bytes for t in table(tmp_path).scan().plan_files())
    monkeypatch.setattr(care, "GROUP", size * 3)
    counts = done(tidy(tmp_path, "compact"))["compact"]
    assert counts["into"] >= 3 and len(rows(tmp_path)) == 9


def test_a_load_which_commits_during_a_merge_wins(tmp_path, monkeypatch):
    load_many(tmp_path, 6)
    publish = storage.publish

    def late(*args):
        monkeypatch.setattr(storage, "publish", publish)
        table(tmp_path).append(
            pa.table({"id": [77], "v": [1], "day": [datetime(2026, 1, 1).date()]}),
            snapshot_properties={"load-mode": "append"},
        )
        publish(*args)

    monkeypatch.setattr(storage, "publish", late)
    files_before = set(folder(tmp_path).glob("data/**/*.parquet"))
    result = tidy(tmp_path, "compact")
    assert result["done"][0]["refused"]["key"] == "careMoved"
    assert len(rows(tmp_path)) == 7
    # The files it wrote are gone, and the load's file is there.
    assert len(set(folder(tmp_path).glob("data/**/*.parquet")) - files_before) == 1
    every_file_is_there(tmp_path)


@pytest.mark.parametrize("after", [0, 1, 2])
def test_stop_leaves_the_table_as_it_was(tmp_path, monkeypatch, after):
    load_many(tmp_path, 9)
    monkeypatch.setattr(care, "GROUP", 1)
    size = max(t.file.file_size_in_bytes for t in table(tmp_path).scan().plan_files())
    monkeypatch.setattr(care, "GROUP", size * 3)
    files_before = set(folder(tmp_path).glob("data/**/*.parquet"))
    before, current = rows(tmp_path), table(tmp_path).current_snapshot()
    seen = []

    def stop():
        seen.append(1)
        return len(seen) > after

    result = tidy(tmp_path, "compact", stop=stop)
    assert result["stopped"] and not result["done"]
    assert table(tmp_path).current_snapshot() == current and rows(tmp_path) == before
    assert set(folder(tmp_path).glob("data/**/*.parquet")) == files_before


def test_merge_respects_the_memory_limit(tmp_path, monkeypatch):
    load_many(tmp_path, 6)
    before, current = rows(tmp_path), table(tmp_path).current_snapshot()
    monkeypatch.setenv("ICEBREWER_MEMORY", "64MB")
    result = tidy(tmp_path, "compact")
    assert result["failed"] and "memory" in result["done"][0]["error"].lower()
    assert table(tmp_path).current_snapshot() == current and rows(tmp_path) == before


# Unused files


def test_only_old_unused_files_of_known_names_go(tmp_path):
    load_many(tmp_path, 4)
    place = folder(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "theirs.parquet").write_bytes(b"x")
    (place / "data" / "link").symlink_to(outside)
    (place / "data" / "link.parquet").symlink_to(outside / "theirs.parquet")
    stray = ["data/a.parquet", "data/day=1/b.parquet", "metadata/c.avro"]
    stray += ["metadata/00000-x.metadata.json", "metadata/icebrewer-" + "0" * 32 + ".json"]
    kept = ["data/notes.txt", "metadata/.DS_Store", "metadata/other.json", "readme.parquet"]
    for name in stray + kept:
        (place / name).parent.mkdir(exist_ok=True)
        (place / name).write_bytes(b"x")
    age(place)
    age(outside)
    (place / "data" / "fresh.parquet").write_bytes(b"x")
    before = rows(tmp_path)
    counts = done(tidy(tmp_path, "orphans"))["orphans"]
    assert counts["count"] == len(stray)
    assert not any((place / n).exists() for n in stray)
    assert all((place / n).exists() for n in kept + ["data/fresh.parquet"])
    assert (outside / "theirs.parquet").exists() and (place / "data" / "link.parquet").is_symlink()
    assert rows(tmp_path) == before
    every_file_is_there(tmp_path)


def test_unused_files_spare_the_only_new_list(tmp_path):
    doc = load_many(tmp_path, 4, only_new=True)
    age(folder(tmp_path))
    done(tidy(tmp_path, "orphans"))
    before = rows(tmp_path)
    engine.execute(doc, tmp_path, "after")
    assert rows(tmp_path) == before


def test_a_missing_file_stops_all_removal(tmp_path):
    load_many(tmp_path, 4)
    next(folder(tmp_path).glob("data/*.parquet")).unlink()
    (folder(tmp_path) / "data" / "left.parquet").write_bytes(b"x")
    age(folder(tmp_path))
    result = tidy(tmp_path, "orphans")
    assert result["done"][0]["refused"]["key"] == "careMissing"
    assert (folder(tmp_path) / "data" / "left.parquet").exists()


def test_files_which_another_tool_added_to_its_table_stay(tmp_path):
    load_many(tmp_path, 4)
    place = folder(tmp_path) / "data" / "theirs.parquet"
    pa.parquet.write_table(pa.table({"id": pa.array([1], pa.int64())}), place)
    cat = storage.catalog(tmp_path)
    other = cat.create_table("shop.other", pa.schema([("id", pa.int64())]))
    other.add_files([str(place.as_uri())])
    age(folder(tmp_path))
    done(tidy(tmp_path, "orphans"))
    assert place.exists()


# Refusals


def nothing_happens(root, key, name=NAME):
    before = disk(root)
    found = care.preview(opened(root, name), keep_days=0, keep=1)
    assert found["refused"]["key"] == key and found["status"] == "skip"
    with pytest.raises(Refused) as refused:
        tidy(root, name=name)
    assert refused.value.key == key
    assert disk(root) == before


def foreign_append(root):
    table(root).append(
        pa.table({"id": [1], "v": [1], "day": [datetime(2026, 1, 1).date()]})
    )


@pytest.mark.parametrize(
    "write",
    [
        foreign_append,
        lambda root: table(root).manage_snapshots()
        .create_tag(table(root).current_snapshot().snapshot_id, "theirs")
        .commit(),
        lambda root: table(root).manage_snapshots()
        .create_branch(table(root).current_snapshot().snapshot_id, "theirs")
        .commit(),
        lambda root: table(root).transaction()
        .set_properties({"gc.enabled": "false"})
        .commit_transaction(),
    ],
    ids=["append", "tag", "branch", "gc"],
)
def test_a_table_of_another_tool_is_left_alone(tmp_path, write):
    load_many(tmp_path, 8)
    write(tmp_path)
    age(folder(tmp_path))
    nothing_happens(tmp_path, "careForeign")


def test_a_copied_project_is_not_tidied(tmp_path):
    first = tmp_path / "first"
    first.mkdir()
    load_many(first, 4)
    second = tmp_path / "second"
    shutil.copytree(first, second)
    age(folder(first))
    before = disk(first)
    nothing_happens(second, "careOutside")
    assert disk(first) == before


def test_tables_which_share_a_folder_lose_nothing(tmp_path):
    load_many(tmp_path, 4)
    cat = storage.catalog(tmp_path)
    cat.create_table(
        "shop.inside",
        pa.schema([("id", pa.int64())]),
        location=table(tmp_path).location() + "/data/inside",
    )
    age(folder(tmp_path))
    found = care.preview(opened(tmp_path), keep_days=0, keep=1)
    assert found["expire"]["refused"]["key"] == "careShared"
    assert found["orphans"]["refused"]["key"] == "careShared"
    files_before = set(folder(tmp_path).rglob("*.avro"))
    result = tidy(tmp_path)
    assert {d["part"]: "refused" in d for d in result["done"]} == dict(
        expire=True, compact=False, orphans=True
    )
    assert set(folder(tmp_path).rglob("*.avro")) >= files_before
    assert len(rows(tmp_path)) == 4


def test_a_rest_catalog_is_refused(tmp_path, monkeypatch):
    load_many(tmp_path, 3)
    cat = care.open_catalog(tmp_path)
    monkeypatch.setattr(cat, "lock_folder", None)
    found = care.preview(care.Table(tmp_path, cat, NAME), keep_days=0, keep=1)
    assert found["refused"]["key"] == "careRest"
    assert found["snapshots"] == 3 and found["size"] > 0 and found["small"] is None


# Old metadata files


def metadata_files(root, name=NAME):
    return sorted((folder(root, name) / "metadata").glob("*.metadata.json"))


def test_the_last_five_metadata_files_are_kept(tmp_path):
    doc = load_many(tmp_path, 12, only_new=True)
    assert len(metadata_files(tmp_path)) == 6  # The current one and five before.
    history = storage.published(table(tmp_path))
    assert len(history) == 12
    storage.rollback(storage.catalog(tmp_path), NAME, history[0].snapshot_id)
    assert len(rows(tmp_path)) == 1
    storage.rollback(storage.catalog(tmp_path), NAME, history[-1].snapshot_id)
    assert len(rows(tmp_path)) == 12
    engine.execute(doc, tmp_path, "run3")
    engine.execute(doc, tmp_path, "after")
    assert len(rows(tmp_path)) == 12
    assert len(metadata_files(tmp_path)) <= 6


def test_a_table_made_by_0_3_0_loses_its_old_files_at_the_next_commit(tmp_path, monkeypatch):
    from icebrewer import care_trim

    with monkeypatch.context() as before:
        before.setattr(care_trim, "updates", lambda *_: ())
        before.setattr(care_trim, "sweep", lambda table, after: None)
        doc = load_many(tmp_path, 9)
    assert len(metadata_files(tmp_path)) == 9
    put(tmp_path, "z.csv", (100, 1, 1))
    engine.execute(doc, tmp_path, "next")
    assert len(metadata_files(tmp_path)) == 6
    assert len(storage.published(table(tmp_path))) == 10


@pytest.mark.parametrize(
    "properties",
    [
        {"write.metadata.previous-versions-max": "50"},
        {"write.metadata.delete-after-commit.enabled": "false"},
    ],
    ids=["own-number", "delete-off"],
)
def test_the_users_own_metadata_settings_stay(tmp_path, properties):
    doc = load_many(tmp_path, 1)
    storage.commit_main(table(tmp_path), None, (SetPropertiesUpdate(updates=properties),))
    count = len(metadata_files(tmp_path))
    for i in range(8):
        put(tmp_path, f"z{i}.csv", (100 + i, 1, 1))
        engine.execute(doc, tmp_path, f"later{i}")
    assert len(metadata_files(tmp_path)) == count + 8


def test_metadata_of_a_table_of_another_tool_stays(tmp_path):
    doc = load_many(tmp_path, 9)
    for _ in range(3):
        foreign_append(tmp_path)
    before = set(metadata_files(tmp_path))
    for i in range(4):
        put(tmp_path, f"z{i}.csv", (100 + i, 1, 1))
        engine.execute(doc, tmp_path, f"later{i}")
    assert before <= set(metadata_files(tmp_path))
    assert care_guard.foreign(table(tmp_path))
    assert "write.metadata.previous-versions-max" not in table(tmp_path).properties


# Loads and care at the same time


def test_care_refuses_while_a_job_loads(tmp_path):
    load_many(tmp_path, 4)
    before = disk(tmp_path)
    with care_lock.named("orders"), care_lock.writing(tmp_path, [NAME]):
        with pytest.raises(Refused) as refused:
            tidy(tmp_path)
    assert refused.value.key == "careBusy" and refused.value.values == dict(job="orders")
    assert disk(tmp_path) == before


def test_loads_share_a_table_and_two_cares_do_not(tmp_path):
    load_many(tmp_path, 2)
    with care_lock.writing(tmp_path, [NAME]), care_lock.writing(tmp_path, [NAME]):
        pass
    with care_lock.tidying(tmp_path, NAME):
        with pytest.raises(Refused) as refused:
            tidy(tmp_path)
        assert refused.value.key == "careTaken"
        with pytest.raises(Refused):
            with care_lock.writing(tmp_path, [NAME], wait=False):
                pass


def test_a_load_waits_for_care_to_end(tmp_path, capsys):
    from threading import Thread

    doc = load_many(tmp_path, 4)
    put(tmp_path, "z.csv", (100, 1, 1))
    loading = Thread(target=engine.execute, args=(doc, tmp_path, "waits"))
    with care_lock.tidying(tmp_path, NAME):
        loading.start()
        loading.join(1)
        assert loading.is_alive() and len(rows(tmp_path)) == 4
    loading.join(30)
    assert not loading.is_alive() and len(rows(tmp_path)) == 6
    assert NAME in capsys.readouterr().err


def test_preview_of_a_load_needs_no_lock(tmp_path):
    doc = load_many(tmp_path, 2)
    with care_lock.tidying(tmp_path, NAME):
        preview.verify(doc, tmp_path, tmp_path)


# Killed processes

KILL = """
import os, sys
from pathlib import Path
from icebrewer import care, care_store, care_trim, storage

root, part, point = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
commit, delete, seen = storage.commit_main, care_store.LocalStore.delete, []

def committing(*args, **kwargs):
    if point == "before":
        os._exit(9)
    commit(*args, **kwargs)
    if point == "after":
        os._exit(9)

def deleting(*args):
    if point == "deleting" and seen:
        os._exit(9)
    seen.append(1)
    return delete(*args)

storage.commit_main = committing
care_store.LocalStore.delete = deleting
care.run(root, "shop.orders", [part], keep_days=0, keep=1)
"""


@pytest.mark.parametrize(
    "part,point",
    [
        ("expire", "before"),
        ("expire", "after"),
        ("expire", "deleting"),
        ("compact", "before"),
        ("compact", "after"),
        ("orphans", "deleting"),
    ],
)
def test_a_killed_care_loses_no_row(tmp_path, part, point):
    import subprocess
    import sys

    doc = load_many(tmp_path, 6, only_new=True)
    done(tidy(tmp_path, "compact"))
    put(tmp_path, "m.csv", (20, 1, 1))
    engine.execute(doc, tmp_path, "m")
    put(tmp_path, "o.csv", (21, 1, 1))
    engine.execute(doc, tmp_path, "o")
    for name in ("a", "b", "c"):
        (folder(tmp_path) / "data" / f"{name}.parquet").write_bytes(b"x")
    age(folder(tmp_path))
    before = rows(tmp_path)
    ran = subprocess.run(
        [sys.executable, "-c", KILL, str(tmp_path), part, point], capture_output=True
    )
    assert ran.returncode == 9, ran.stderr.decode()
    assert rows(tmp_path) == before
    every_file_is_there(tmp_path)
    # The next care finishes what was left, and loads go on.
    age(folder(tmp_path))
    done(tidy(tmp_path))
    assert rows(tmp_path) == before
    every_file_is_there(tmp_path)
    engine.execute(doc, tmp_path, "after")
    assert rows(tmp_path) == before


# Numbers of history and the care's own history


def test_snapshots_keep_their_numbers(tmp_path):
    from icebrewer import server

    doc = load_many(tmp_path, 6)
    old = {
        s["id"]: s["number"]
        for s in server.history(tmp_path, doc["steps"])[next(iter(load_steps(doc)))]
    }
    done(tidy(tmp_path, "expire", keep=3))
    put(tmp_path, "z.csv", (100, 1, 1))
    engine.execute(doc, tmp_path, "next")
    found = server.history(tmp_path, doc["steps"])[next(iter(load_steps(doc)))]
    assert [s["number"] for s in found] == [4, 5, 6, 7]
    assert all(old[s["id"]] == s["number"] for s in found if s["id"] in old)


def load_steps(doc):
    return [k for k, s in doc["steps"].items() if s["type"] == "load"]


def test_history_says_what_was_done_and_only_that(tmp_path):
    load_many(tmp_path, 6)
    done(tidy(tmp_path))
    done(tidy(tmp_path))
    found = care.history(tmp_path, NAME)
    assert [f["action"] for f in found] == ["expire", "compact", "expire"]
    assert care.history(tmp_path).keys() == {NAME}
    assert care.history(tmp_path, "shop.none") == []


def test_jobs_db_of_0_3_0_stays_as_it_is(tmp_path):
    put(tmp_path, "a.csv", (1, 1, 1))
    apply(tmp_path, JOB.replace("    check:\n      min_rows: 2\n", ""))
    jobs.run(tmp_path, "orders")
    done(tidy(tmp_path))
    with jobs.database(tmp_path) as db:
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert names == {"jobs", "runs"}
    jobs.run(tmp_path, "orders")


@pytest.fixture
def embedded(monkeypatch):
    """Vectors made without a model."""
    from types import SimpleNamespace

    from icebrewer import vectors

    def encode(model, batch):
        return [
            [float("refund" in t), float("refund" not in t), len(t) / 100]
            + [0.0] * (model.dimension - 3)
            for t in batch
        ]

    monkeypatch.setattr(vectors, "NEW", vectors.E5)
    monkeypatch.setattr(vectors, "encode", encode)
    monkeypatch.setattr(
        vectors,
        "tokenizer",
        lambda model, preview=False: SimpleNamespace(
            encode=lambda t: SimpleNamespace(ids=t)
        ),
    )


def test_a_vector_table_answers_the_same_after_care(tmp_path, embedded):
    from icebrewer.retrieval import search

    doc = pipeline.compile_graph(
        pipeline.parse("""
collect:
  docs: docs/*.md
transform:
  pieces: {from: docs, split: 7, overlap: 0}
  vectors: {from: pieces, embed: text}
serve:
  help.documents: {from: vectors, mode: upsert, key: [document_id, piece_id], replace_by: document_id}
""")
    )
    (tmp_path / "docs").mkdir()
    for i in range(5):
        (tmp_path / "docs" / f"{i}.md").write_text(f"refund {i} and more words here")
        engine.execute(doc, tmp_path, f"run{i}")
    name = "help.documents"

    def answers():
        found = search(storage.catalog(tmp_path), name, "refund 3", limit=50)
        return sorted(repr(r) for r in found)

    before, expected = rows(tmp_path, name), answers()
    properties = dict(table(tmp_path, name).properties)
    done(tidy(tmp_path, name=name))
    # Expiry runs first, then the merge adds its own.
    assert len(table(tmp_path, name).metadata.snapshots) <= 3
    assert rows(tmp_path, name) == before
    assert answers() == expected
    after = table(tmp_path, name).properties
    assert {k: after[k] for k in properties} == properties
    # The next load replaces one document and leaves the merged rest.
    (tmp_path / "docs" / "0.md").write_text("changed")
    engine.execute(doc, tmp_path, "later")
    found = rows(tmp_path, name)
    assert [r for r in found if not r["path"].endswith("0.md")] == [
        r for r in before if not r["path"].endswith("0.md")
    ]
    # Vectors made anew from the merged rows, under the same lock.
    from icebrewer import vectors

    again = vectors.reembed(tmp_path, name, "accurate", yes=True)
    assert again["done"] and again["rows"] == len(found)
    # It waits while care holds the table.
    waited = threading.Thread(
        target=vectors.reembed, args=(tmp_path, name, "fast"), kwargs=dict(yes=True)
    )
    with care_lock.tidying(tmp_path, name):
        waited.start()
        waited.join(1)
        assert waited.is_alive()
    waited.join(60)
    assert not waited.is_alive()


def test_names_which_a_mac_takes_for_one_folder_lose_nothing(tmp_path):
    # Two Unicode forms of one Korean name: two tables to the catalog.
    one, two = (
        "shop." + unicodedata.normalize(form, "t_매출") for form in ("NFC", "NFD")
    )
    for i, name in enumerate((one, two)):
        for old in (tmp_path / "data").glob("*.csv"):
            old.unlink()
        put(tmp_path, f"n{i}.csv", (i, i, 1))
        engine.execute(job(table=name), tmp_path, f"run{i}")
    if not os.path.samefile(table_folder(tmp_path, one), table_folder(tmp_path, two)):
        pytest.skip("This disk keeps the two names apart")
    age(tmp_path / ".icebrewer" / "shop")
    before = rows(tmp_path, two)
    result = tidy(tmp_path, "orphans", name=one)
    assert result["done"][0]["refused"]["key"] == "careShared"
    assert rows(tmp_path, two) == before


def table_folder(root, name):
    return table(root, name).location().removeprefix("file://")


@pytest.mark.parametrize("part", ["data", "metadata"])
def test_a_table_which_writes_into_this_folder_loses_nothing(tmp_path, part):
    load_many(tmp_path, 3)
    other = storage.catalog(tmp_path).create_table(
        "shop.other",
        pa.schema([("x", pa.int64())]),
        location=(tmp_path / "elsewhere").as_uri(),
        properties={f"write.{part}.path": (folder(tmp_path) / part).as_uri()},
    )
    other.append(pa.table({"x": [1, 2, 3]}))
    age(folder(tmp_path))
    result = tidy(tmp_path, "orphans")
    assert result["done"][0]["refused"]["key"] == "careShared"
    assert len(rows(tmp_path, "shop.other")) == 3
    # And where it has gone elsewhere since, its earlier files stay.
    found = table(tmp_path, "shop.other")
    with found.transaction() as change:
        change.remove_properties(f"write.{part}.path")
    age(folder(tmp_path))
    tidy(tmp_path, "orphans")
    assert len(rows(tmp_path, "shop.other")) == 3


def test_expiry_removes_what_the_preview_said(tmp_path):
    doc = load_many(tmp_path, 12)
    shown = care.preview(opened(tmp_path), keep_days=0, keep=10)
    assert shown["expire"]["count"] == 2
    time.sleep(0.01)
    for i in range(3):
        put(tmp_path, f"later{i}.csv", (100 + i, 1, 1))
        engine.execute(doc, tmp_path, f"later{i}")
    result = tidy(tmp_path, "expire", keep=10, as_of=shown["as_of"])
    assert done(result)["expire"]["count"] == 2


def test_a_file_which_grew_old_after_the_preview_stays(tmp_path):
    load_many(tmp_path, 3)
    young = folder(tmp_path) / "data" / "young.parquet"
    young.write_bytes(b"x")
    nearly = time.time() - care.ORPHAN_DAYS * 86400 + 1
    os.utime(young, (nearly, nearly))
    shown = care.preview(opened(tmp_path))
    assert shown["orphans"]["count"] == 0
    time.sleep(1.2)
    result = tidy(tmp_path, "orphans", as_of=shown["as_of"])
    assert done(result)["orphans"]["count"] == 0 and young.exists()


@pytest.mark.parametrize("named", [None, "daily"])
def test_an_expired_run_is_recorded_as_0_3_0_reads_it(tmp_path, named):
    doc = job("append")
    for i in range(3):
        put(tmp_path, f"n{i}.csv", (i, i, 1))
        engine.execute(doc, tmp_path, f"run{i}", job=named)
    done(tidy(tmp_path, "expire"))
    properties = table(tmp_path).properties
    for run in ("run0", "run1"):
        # All that 0.3.0 asks before it loads a run.
        assert files.noop_key(run, named) in properties


def test_a_load_after_the_preview_takes_no_current_snapshot_with_it(tmp_path):
    doc = load_many(tmp_path, 4)
    first = storage.published(table(tmp_path))[0].snapshot_id
    storage.rollback(storage.catalog(tmp_path), NAME, first)
    shown = care.preview(opened(tmp_path), keep_days=0, keep=1)
    time.sleep(0.01)
    put(tmp_path, "later.csv", (100, 1, 1))
    engine.execute(doc, tmp_path, "later")
    result = tidy(tmp_path, "expire", as_of=shown["as_of"])
    assert done(result)["expire"]["count"] == shown["expire"]["count"]
    assert first in snapshots(tmp_path)


def test_care_leaves_a_table_which_a_run_reads(tmp_path, monkeypatch):
    load_many(tmp_path, 3)
    copy = pipeline.compile_graph(
        pipeline.parse(f"""
collect:
  orders: {{table: {NAME}}}
serve:
  shop.copy: {{from: orders, mode: overwrite}}
""")
    )
    load, seen = storage.load, []

    def beside(*args, **kwargs):
        with pytest.raises(Refused) as refused:
            tidy(tmp_path, "expire")
        seen.append(refused.value.key)
        return load(*args, **kwargs)

    monkeypatch.setattr(storage, "load", beside)
    engine.execute(copy, tmp_path, "copy")
    assert seen and set(seen) <= {"careBusy", "careBusyUnnamed"}


def test_a_metadata_file_which_another_entry_points_at_stays(tmp_path):
    doc = load_many(tmp_path, 3)
    # A second name on the table as it is now, as a restore point.
    storage.catalog(tmp_path).register_table(
        "shop.then", table(tmp_path).metadata_location
    )
    for i in range(8):
        put(tmp_path, f"later{i}.csv", (100 + i, 1, 1))
        engine.execute(doc, tmp_path, f"later{i}")
    assert len(rows(tmp_path, "shop.then")) == 3


@pytest.mark.parametrize("name", ["shop.my-copy", "shop.old.copy", "shop.elsewhere"])
def test_files_stay_which_a_table_of_any_name_added(tmp_path, name):
    load_many(tmp_path, 4)
    cat = storage.catalog(tmp_path)
    if name == "shop.elsewhere":  # The same file under another catalog name.
        cat = SqlCatalog(
            "default",
            uri=f"sqlite:///{tmp_path}/.icebrewer/catalog.db",
            warehouse=tmp_path.as_uri(),
        )
    *spaces, _ = name.split(".")
    for end in range(1, len(spaces) + 1):
        cat.create_namespace_if_not_exists(tuple(spaces[:end]))
    ours = table(tmp_path)
    other = cat.create_table(
        name, ours.schema().as_arrow(), location=(tmp_path / "elsewhere").as_uri()
    )
    other.add_files([t.file.file_path for t in ours.scan().plan_files()])
    # The merge leaves them to older snapshots, which the next care expires.
    done(tidy(tmp_path))
    done(tidy(tmp_path))
    assert len(cat.load_table(name).scan().to_arrow()) == 4


def test_a_snapshot_named_in_a_linked_job_folder_stays(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    load_many(root, 4)
    first = snapshots(root)[0]
    shared = tmp_path / "jobs"
    shared.mkdir()
    (shared / "back.yaml").write_text(
        f"collect:\n  old: {{table: {NAME}, snapshot: {first}}}\n"
    )
    (root / "jobs").symlink_to(shared)
    # A link back to the project does not make the search go round.
    (shared / "again").symlink_to(root)
    done(tidy(root, "expire"))
    assert first in snapshots(root)
