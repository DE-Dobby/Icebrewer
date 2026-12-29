"""Read only the changed rows. No row may be passed over or doubled: what the
table holds is compared with what a full read of the source would give."""

import random
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pyarrow as pa
import pytest
from pyiceberg.expressions import EqualTo

from icebrewer import budget, cli, jobs, preview, server, storage, turns

from incremental_source import (
    MINUTE,
    NOON,
    Source,
    doc,
    loaded,
    mark,
    run,
    table,
    write,
)

TS = pa.timestamp("us")


def timed(monkeypatch, root):
    return Source(monkeypatch, root, id=pa.int64(), updated_at=TS, v=pa.string())


def everything(source):
    return [source.rows[i] for i in sorted(source.rows)]


class Killed(BaseException):
    """Not an Exception, so that nothing handles it, as with a killed process."""


def kill_at_commit(monkeypatch, *, after):
    """The next publication is the last thing the process does, or does not."""
    real = storage.commit_main, storage.create_commit
    patch = monkeypatch.context()
    context = patch.__enter__()

    def dying(commit):
        def wrapped(*args, **kwargs):
            if after:
                commit(*args, **kwargs)
            raise KeyboardInterrupt

        return wrapped

    context.setattr(storage, "commit_main", dying(real[0]))
    context.setattr(storage, "create_commit", dying(real[1]))
    return lambda: patch.__exit__(None, None, None)


@pytest.mark.parametrize("seed", range(8))
def test_random_upsert_equals_a_full_read(tmp_path, monkeypatch, seed):
    """Updates, equal values, late commits inside the overlap, kills around the
    commit, rollbacks and reading from the start, in any order."""
    chance = random.Random(seed)
    overlap = ["0", "10m", "1h"][seed % 3]
    minutes = {"0": 0, "10m": 10, "1h": 60}[overlap]
    source = timed(monkeypatch, tmp_path)
    path = write(tmp_path, doc(f"    overlap: {overlap}\n"))
    now, ids = NOON, 0

    def change():
        nonlocal now, ids
        what = chance.choice(["new", "new", "update", "late", "tie"])
        # A step of 0 gives several rows one value, also across two runs.
        now += chance.choice([0, 0, 1, 5, 30]) * MINUTE
        stamp = now
        if what == "late":  # Committed after rows which are later than it.
            stamp = now - chance.randint(0, minutes) * MINUTE
        if what == "update" and ids:
            source.put(chance.randint(1, ids), updated_at=now, v=f"u{chance.random()}")
        else:
            ids += 1
            source.put(ids, updated_at=stamp, v=f"n{ids}")

    for _ in range(3):
        change()
    run(tmp_path, path)
    assert loaded(tmp_path) == everything(source)
    for _ in range(18):
        for _ in range(chance.randint(0, 4)):
            change()
        event = chance.choice(
            ["run"] * 5 + ["killed_before", "killed_after", "rollback", "from_start"]
        )
        if event.startswith("killed"):
            restore = kill_at_commit(monkeypatch, after=event == "killed_after")
            before = mark(tmp_path)
            try:
                run(tmp_path, path)
            except KeyboardInterrupt:
                pass
            finally:
                restore()
            if event == "killed_before":
                assert mark(tmp_path) == before
        elif event == "rollback":
            earlier = storage.published(table(tmp_path))
            storage.rollback(
                storage.catalog(tmp_path),
                "shop.orders",
                chance.choice(earlier).snapshot_id,
            )
        run(tmp_path, path, from_start=event == "from_start")
        assert loaded(tmp_path) == everything(source), (seed, event)
    assert mark(tmp_path) == max(
        r["updated_at"] for r in source.rows.values()
    ).isoformat(timespec="microseconds")


@pytest.mark.parametrize("seed", range(6))
def test_random_append_has_every_id_once(tmp_path, monkeypatch, seed):
    chance = random.Random(100 + seed)
    source = Source(monkeypatch, tmp_path, id=pa.int64(), v=pa.string())
    path = write(tmp_path, doc(mode="append", column="id"))
    ids = 0

    def grow():
        nonlocal ids
        ids += chance.choice([1, 1, 2, 7])
        source.put(ids, v=f"n{ids}")

    grow()
    run(tmp_path, path)
    for _ in range(18):
        for _ in range(chance.choice([0, 0, 1, 3])):
            grow()
        event = chance.choice(
            ["run"] * 5 + ["killed_before", "killed_after", "rollback", "resume"]
        )
        if event == "rollback":
            earlier = storage.published(table(tmp_path))
            storage.rollback(
                storage.catalog(tmp_path),
                "shop.orders",
                chance.choice(earlier).snapshot_id,
            )
        if event in ("killed_before", "killed_after", "resume"):
            restore = kill_at_commit(monkeypatch, after=event != "killed_before")
            try:
                run(tmp_path, path)
            except KeyboardInterrupt:
                pass
            finally:
                restore()
            last = jobs.logs(tmp_path, "orders", latest=True)
            if event == "resume" and last[0]["status"] != "success":
                grow()
                jobs.run(tmp_path, path, resume=True)
        run(tmp_path, path)
        assert loaded(tmp_path) == everything(source), (seed, event)


def test_reads_only_the_changed_rows(tmp_path, monkeypatch):
    source = timed(monkeypatch, tmp_path)
    for i in range(1, 6):
        source.put(i, updated_at=NOON + i * MINUTE, v="a")
    path = write(tmp_path, doc("    overlap: 0\n"))
    first = run(tmp_path, path)
    assert source.reads[-1] == [1, 2, 3, 4, 5] and first["inserted"] == 5
    snapshots = len(table(tmp_path).history())
    # Nothing new: the row at the mark is read again and nothing is written.
    again = run(tmp_path, path)
    assert source.reads[-1] == [5] and again["unchanged"] == 1
    assert len(table(tmp_path).history()) == snapshots
    source.put(2, updated_at=NOON + 9 * MINUTE, v="b")
    third = run(tmp_path, path)
    assert source.reads[-1] == [2, 5] and third["updated"] == 1
    assert loaded(tmp_path) == everything(source)
    properties = table(tmp_path).current_snapshot().summary.additional_properties
    assert properties["icebrewer.incremental.column"] == "updated_at"
    assert properties["icebrewer.incremental.type"] == "naive"
    assert properties["icebrewer.incremental.value"].startswith("2025-03-01T12:09")
    assert len(properties["icebrewer.incremental.source"]) == 64


@pytest.mark.parametrize(
    "overlap,late,read",
    [
        (None, 10, True),
        (None, 11, False),
        ("0", 0, True),
        ("0", 1, False),
        ("1h", 60, True),
        ("1h", 61, False),
    ],
)
def test_late_commit_at_the_edge_of_the_overlap(
    tmp_path, monkeypatch, overlap, late, read
):
    source = timed(monkeypatch, tmp_path)
    source.put(1, updated_at=NOON, v="a")
    path = write(tmp_path, doc(f"    overlap: {overlap}\n" if overlap else ""))
    run(tmp_path, path)
    source.put(2, updated_at=NOON - late * MINUTE, v="late")
    run(tmp_path, path)
    assert (len(loaded(tmp_path)) == 2) == read
    # Reading from the start repairs it.
    run(tmp_path, path, from_start=True)
    assert loaded(tmp_path) == everything(source)


def test_date_column_reads_the_day_of_the_mark_and_the_overlap(tmp_path, monkeypatch):
    source = Source(monkeypatch, tmp_path, id=pa.int64(), day=pa.date32())
    for i in range(1, 6):
        source.put(i, day=date(2025, 1, i))
    path = write(tmp_path, doc(column="day"))
    run(tmp_path, path)
    source.put(6, day=date(2025, 1, 4))  # The day before the mark, committed late.
    source.put(7, day=date(2025, 1, 5))
    run(tmp_path, path)
    assert source.reads[-1] == [4, 5, 6, 7] and loaded(tmp_path) == everything(source)


def test_zoned_times_are_kept_in_utc(tmp_path, monkeypatch):
    zoned = pa.timestamp("us", "UTC")
    source = Source(monkeypatch, tmp_path, id=pa.int64(), updated_at=zoned)
    source.put(1, updated_at=datetime(2025, 3, 1, 12, tzinfo=timezone.utc))
    path = write(tmp_path, doc())
    run(tmp_path, path)
    assert mark(tmp_path) == "2025-03-01T12:00:00.000000+00:00"


def refused(tmp_path, path, match, **options):
    """A refused run changes no row and no mark."""
    try:
        before = loaded(tmp_path), mark(tmp_path), len(table(tmp_path).history())
    except Exception:
        before = None
    with pytest.raises(ValueError, match=match):
        run(tmp_path, path, **options)
    if before:
        assert (
            loaded(tmp_path),
            mark(tmp_path),
            len(table(tmp_path).history()),
        ) == before


def started(tmp_path, monkeypatch, text=None):
    source = timed(monkeypatch, tmp_path)
    for i in range(1, 4):
        source.put(i, updated_at=NOON + i * MINUTE, v="a")
    path = write(tmp_path, text or doc())
    run(tmp_path, path)
    return source, path


def test_refuses_rows_without_the_value(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch)
    source.put(4, updated_at=None, v="?")
    source.put(5, updated_at=None, v="?")
    refused(tmp_path, path, "Rows without updated_at: 2")
    refused(tmp_path, path, "Rows without updated_at: 2", from_start=True)
    report = preview.run(tmp_path, path, None)
    assert "Rows without updated_at: 2" in report["errors"][0]


def test_refuses_a_value_far_ahead(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch)
    source.put(4, updated_at=datetime.now() + timedelta(days=3), v="?")
    refused(tmp_path, path, "value in the future")


def test_refuses_a_source_which_went_back(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch)
    del source.rows[3]  # Restored from a backup.
    refused(tmp_path, path, "gone back")
    source.rows.clear()
    refused(tmp_path, path, "gone back")
    source.put(9, updated_at=NOON, v="new")
    run(tmp_path, path, from_start=True)
    assert [r["id"] for r in loaded(tmp_path)] == [1, 2, 3, 9]
    assert mark(tmp_path).startswith("2025-03-01T12:00")
    run(tmp_path, path)


def test_history_keeps_why_changed_rows_were_refused(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch)
    source.put(4, updated_at=None, v="?")

    def kept():
        with pytest.raises(ValueError):
            run(tmp_path, path)
        steps = jobs.logs(tmp_path, path.stem, latest=True)[0]["steps"]
        return [s["error"] for s in steps.values() if s.get("error")][0]

    said = "Rows without updated_at: 1. They would never be read"
    assert kept() == said
    # The list adds what to do about it.
    assert server.list_failure(said, "en").startswith(said)
    assert "updated_at" in server.list_failure(said, "ko")
    del source.rows[4], source.rows[3]
    said = "The source has gone back since the last read. Read it again from the start"
    assert kept() == said
    assert server.list_failure(said, "en") == said


@pytest.mark.parametrize(
    "old,new",
    [
        ("table: public.orders", "table: public.other"),
        ("connection: shop", "connection: other"),
        ("incremental: updated_at", "incremental: created_at"),
    ],
)
def test_refuses_a_changed_source(tmp_path, monkeypatch, old, new):
    source, path = started(tmp_path, monkeypatch)
    source.schema = source.schema.append(pa.field("created_at", TS))
    for i in source.rows:
        source.put(i, created_at=NOON)
    path.write_text(doc().replace(old, new))
    # The table has no created_at, so an upsert of it would not fit either way.
    refused(tmp_path, path, "What is read has changed")


def test_saving_a_changed_source_is_not_refused(tmp_path, monkeypatch):
    """Or no one could save the change and then read from the start."""
    source, path = started(tmp_path, monkeypatch)
    jobs.apply(tmp_path, path)
    path.write_text(doc().replace("public.orders", "public.copy"))
    jobs.apply(tmp_path, path)
    refused(tmp_path, path, "What is read has changed")
    run(tmp_path, path, from_start=True)
    run(tmp_path, path)


def test_refuses_a_changed_type(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch)
    source.schema = pa.schema(
        [("id", pa.int64()), ("updated_at", pa.int64()), ("v", pa.string())]
    )
    for i in source.rows:
        source.put(i, updated_at=i)
    refused(tmp_path, path, "What is read has changed")


@pytest.mark.parametrize("change", ["overwrite", "delete"])
def test_stops_where_another_writer_removed_rows(tmp_path, monkeypatch, change):
    source, path = started(tmp_path, monkeypatch)
    other = table(tmp_path)
    if change == "overwrite":
        other.overwrite(other.scan().to_arrow().slice(0, 1))
    else:
        other.delete(EqualTo("id", 2))
    refused(tmp_path, path, "was rewritten")
    run(tmp_path, path, from_start=True)
    assert loaded(tmp_path) == everything(source)
    run(tmp_path, path)


def test_passes_what_keeps_every_row(tmp_path, monkeypatch):
    """Another writer's append, and a merge of files by the care of tables."""
    source, path = started(tmp_path, monkeypatch)
    kept = mark(tmp_path)
    other = table(tmp_path)
    other.append(
        pa.Table.from_pylist(
            [{"id": 100, "updated_at": NOON, "v": "theirs"}], other.scan().to_arrow().schema
        )
    )
    assert mark(tmp_path) == kept
    other = table(tmp_path)
    with other.transaction() as tx:
        with tx.update_snapshot(
            snapshot_properties={"load-mode": "compact"}
        ).overwrite() as merge:
            for task in other.scan().plan_files():
                merge.delete_data_file(task.file)
            from pyiceberg.io.pyarrow import _dataframe_to_data_files

            for file in _dataframe_to_data_files(
                table_metadata=tx.table_metadata,
                io=other.io,
                df=other.scan().to_arrow(),
                write_uuid=merge.commit_uuid,
            ):
                merge.append_data_file(file)
    assert str(table(tmp_path).current_snapshot().summary.operation).endswith(
        "OVERWRITE"
    )
    assert mark(tmp_path) == kept
    source.put(4, updated_at=NOON + 20 * MINUTE, v="d")
    run(tmp_path, path)
    assert [r["id"] for r in loaded(tmp_path)] == [1, 2, 3, 4, 100]


def test_a_snapshot_expired_between_is_not_guessed_across(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch)
    for i in (100, 101):
        other = table(tmp_path)
        other.append(
            pa.Table.from_pylist(
                [{"id": i, "updated_at": NOON, "v": "x"}],
                other.scan().to_arrow().schema,
            )
        )
    between = table(tmp_path).history()[-2].snapshot_id
    table(tmp_path).maintenance.expire_snapshots().by_id(between).commit()
    refused(tmp_path, path, "was rewritten")


def test_turning_it_on(tmp_path, monkeypatch):
    """An upsert table loaded before reads everything once and gets its mark,
    though no row changes. An append table with rows is refused."""
    source = timed(monkeypatch, tmp_path)
    source.put(1, updated_at=NOON, v="a")
    path = write(tmp_path, doc().replace("    incremental: updated_at\n", ""))
    run(tmp_path, path)
    path.write_text(doc())
    result = run(tmp_path, path)
    assert result["unchanged"] == 1 and mark(tmp_path)
    assert loaded(tmp_path) == everything(source)

    other = tmp_path / "appended"
    other.mkdir()
    source = Source(monkeypatch, other, id=pa.int64())
    source.put(1)
    plain = doc(mode="append", column="id").replace("    incremental: id\n", "")
    path = write(other, plain)
    run(other, path)
    path.write_text(doc(mode="append", column="id"))
    with pytest.raises(ValueError, match="append would add them again"):
        run(other, path)
    assert preview.run(other, path, None)["errors"][0].count("Load into a new table")
    assert loaded(other) == [{"id": 1}] and source.reads[-1] == [1]


def test_an_empty_source_then_rows(tmp_path, monkeypatch):
    for mode, column in (("upsert", "updated_at"), ("append", "id")):
        root = tmp_path / mode
        root.mkdir()
        source = timed(monkeypatch, root)
        path = write(root, doc(mode=mode, column=column))
        run(root, path)
        run(root, path)
        assert loaded(root) == [] and mark(root) is None
        source.put(1, updated_at=NOON, v="a")
        run(root, path)
        run(root, path)
        assert loaded(root) == everything(source)


def test_from_start(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch, doc(mode="append", column="id"))
    refused(tmp_path, path, "a second time with append", from_start=True)
    plain = write(tmp_path, doc().replace("    incremental: updated_at\n", ""), "p.yaml")
    with pytest.raises(ValueError, match="needs a source with incremental"):
        jobs.run(tmp_path, plain, from_start=True)


def test_command_line(tmp_path, monkeypatch, capsys):
    source, path = started(tmp_path, monkeypatch)
    source.put(0, updated_at=NOON - timedelta(days=1), v="old")
    monkeypatch.setattr(
        sys,
        "argv",
        ["icebrewer", "--root", str(tmp_path), "run", str(path), "--from-start"],
    )
    cli.main()
    capsys.readouterr()
    assert loaded(tmp_path) == everything(source)


def test_resume_reads_from_the_start_again(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch)
    source.put(0, updated_at=NOON - timedelta(days=1), v="old")
    restore = kill_at_commit(monkeypatch, after=False)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, path, from_start=True)
    restore()
    jobs.run(tmp_path, path, resume=True)
    assert loaded(tmp_path) == everything(source)


def test_resume_reads_the_changed_rows_again_and_skips_loaded(tmp_path, monkeypatch):
    source = timed(monkeypatch, tmp_path)
    source.put(1, updated_at=NOON, v="a")
    text = doc().replace(
        "serve:\n",
        "  other:\n    connection: shop\n    table: public.orders\n"
        "    incremental: updated_at\nserve:\n"
        "  shop.second: {from: other, mode: upsert, key: id, check: {min_rows: 1}}\n",
    )
    path = write(tmp_path, text)
    run(tmp_path, path)
    source.put(2, updated_at=NOON + MINUTE, v="b")
    failing = [True]
    real = storage.commit_main

    def commit(table_, *args, **kwargs):
        if failing and table_.name()[-1] == "second":
            failing.clear()
            raise ValueError("Publication conflict: made to fail")
        return real(table_, *args, **kwargs)

    monkeypatch.setattr(storage, "commit_main", commit)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path)
    reads = len(source.reads)
    source.put(3, updated_at=NOON + 2 * MINUTE, v="c")
    jobs.run(tmp_path, path, resume=True)
    # One source read again: the one whose table was not loaded.
    assert source.reads[reads:] == [[1, 2, 3]]
    assert loaded(tmp_path, "shop.second") == everything(source)
    jobs.run(tmp_path, path)
    assert loaded(tmp_path) == everything(source)


@pytest.mark.parametrize("mode,column", [("upsert", "updated_at"), ("append", "id")])
def test_another_load_while_the_source_is_read(tmp_path, monkeypatch, mode, column):
    """Two jobs on one table: the second is stopped and nothing doubles."""
    # The second runs from inside the first, so the line needs room for both.
    # By default a computer with few processors runs one job at a time.
    (tmp_path / "line").mkdir(mode=0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(tmp_path / "line"))
    budget.choose("custom", 4 << 30, 2)
    source = timed(monkeypatch, tmp_path)
    source.put(1, updated_at=NOON, v="a")
    first = write(tmp_path, doc(mode=mode, column=column))
    second = write(tmp_path, doc(mode=mode, column=column), "again.yaml")
    run(tmp_path, first)
    source.put(2, updated_at=NOON + MINUTE, v="b")
    jobs.apply(tmp_path, first)
    jobs.apply(tmp_path, second)
    source.after_read = lambda: jobs.run(tmp_path, "again")
    with pytest.raises(ValueError, match="Publication conflict"):
        jobs.run(tmp_path, "orders")
    assert loaded(tmp_path) == everything(source)
    jobs.run(tmp_path, "orders")
    assert loaded(tmp_path) == everything(source)


def test_second_job_from_another_source_is_refused(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch)
    other = write(tmp_path, doc().replace("public.orders", "public.other"), "o2.yaml")
    refused(tmp_path, other, "What is read has changed")


def test_preview_writes_nothing_and_says_what_it_reads(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch)
    source.put(4, updated_at=NOON + 4 * MINUTE, v="d")
    before = len(table(tmp_path).history()), mark(tmp_path)
    report = preview.run(tmp_path, path, None)
    target = report["targets"]["shop.orders"]
    assert report["ok"], report["errors"]
    assert target["incremental"] == {
        "column": "updated_at",
        "type": "naive",
        "since": "2025-03-01T12:03:00.000000",
        "overlap": 600,
        "from_start": False,
        "read": 4,
        "joined": False,
    }
    assert (target["inserted"], target["updated"], target["unchanged"]) == (1, 0, 3)
    assert (len(table(tmp_path).history()), mark(tmp_path)) == before


def test_rows_filtered_out_move_the_mark_without_a_row(tmp_path, monkeypatch):
    transform = "transform:\n  kept: {from: orders, filter: \"v <> 'skip'\"}\n"
    source, path = started(tmp_path, monkeypatch, doc(transform=transform))
    for i in range(4, 8):
        source.put(i, updated_at=NOON + i * MINUTE * 30, v="skip")
    run(tmp_path, path)
    assert mark(tmp_path).startswith("2025-03-01T15:30")
    assert [r["id"] for r in loaded(tmp_path)] == [1, 2, 3]


def test_a_row_which_stops_passing_a_filter_stays_as_with_a_full_read(
    tmp_path, monkeypatch
):
    transform = "transform:\n  kept: {from: orders, filter: \"v <> 'skip'\"}\n"
    text = doc(transform=transform)
    full = text.replace("    incremental: updated_at\n", "")
    tables = []
    for name, document in (("changed", text), ("full", full)):
        root = tmp_path / name
        root.mkdir()
        source = timed(monkeypatch, root)
        source.put(1, updated_at=NOON, v="a")
        source.put(2, updated_at=NOON, v="b")
        path = write(root, document)
        run(root, path)
        source.put(2, updated_at=NOON + MINUTE, v="skip")
        run(root, path)
        tables.append(loaded(root))
    assert tables[0] == tables[1] and [r["v"] for r in tables[0]] == ["a", "b"]


SOURCE = """collect:
  orders:
    connection: shop
    table: public.orders
    incremental: updated_at
"""
PEOPLE = """  people:
    connection: shop
    table: public.people
"""
UPSERT = "serve:\n  shop.orders: {from: LAST, mode: upsert, key: id}\n"
APPEND = "serve:\n  shop.orders: {from: LAST, mode: append}\n"


def pipeline(body, serve=UPSERT, last="kept", extra=""):
    return SOURCE + extra + body + serve.replace("LAST", last)


def compiled(text):
    from ruamel.yaml import YAML

    from icebrewer.pipeline import compile_graph

    return compile_graph(YAML().load(text))


def step(spec):
    return f"transform:\n  kept: {spec}\n"


@pytest.mark.parametrize(
    "text",
    [
        pipeline("", last="orders"),
        pipeline("", APPEND, "orders"),
        pipeline(step('{from: orders, filter: "id > 3 AND lower(v) LIKE \'a%\'"}')),
        pipeline(step("{sql: \"SELECT *, upper(v) AS u FROM orders\", from: orders}")),
        pipeline(step("{from: orders, columns: {name: {from: v}}}")),
        pipeline(step("{join: [orders, people], by: id, how: left}"), extra=PEOPLE),
        pipeline(step("{join: [people, orders], by: id, how: right}"), extra=PEOPLE),
        pipeline(step("{union: [orders, people]}"), extra=PEOPLE),
        pipeline(step("{from: orders, dedupe: [id], keep: {latest: updated_at}}")),
        pipeline(
            "transform:\n  named: {from: orders, columns: {ref: {from: id}, at:"
            " {from: updated_at}}}\n  kept: {from: named, dedupe: [ref], keep:"
            " {latest: at}}\n",
            "serve:\n  shop.orders:\n    {from: LAST, mode: upsert, key: id,"
            " columns: {id: {from: ref}}}\n",
        ),
    ],
)
def test_allowed(text):
    compiled(text)


@pytest.mark.parametrize(
    "text,match",
    [
        (pipeline("", "serve:\n  shop.orders: {from: LAST, mode: overwrite}\n", "orders"), "upsert and append only"),
        (pipeline("", "serve:\n  shop.orders: {from: LAST, mode: create}\n", "orders"), "upsert and append only"),
        (pipeline("", "serve:\n  shop.orders: {from: LAST, mode: replace_date, date_column: updated_at}\n", "orders"), "upsert and append only"),
        (pipeline("", "serve:\n  shop.orders: {from: LAST, mode: upsert, key: id, remove_missing: true}\n", "orders"), "remove_missing would"),
        (pipeline("", "serve:\n  shop.orders: {from: LAST, mode: upsert, key: [id, v], replace_by: id}\n", "orders"), "replace_by would"),
        (pipeline("", UPSERT + "  shop.second: {from: orders, mode: upsert, key: id}\n", "orders"), "can fill one table"),
        (pipeline("    overlap: 5m\n", APPEND, "orders"), "overlap does not work with append"),
        (pipeline("    overlap: soon\n", UPSERT, "orders"), "Write overlap"),
        (pipeline("    date_column: updated_at\n", UPSERT, "orders"), "date_column"),
        (pipeline("    save_raw: raw.orders\n", UPSERT, "orders"), "save_raw"),
        (pipeline(step("{from: orders, group_by: id, metrics: {n: count(*)}}")), "aggregate"),
        (pipeline(step("{sql: \"SELECT id, count(*) AS n FROM orders GROUP BY id\", from: orders}")), "not row by row"),
        (pipeline(step("{sql: \"SELECT DISTINCT * FROM orders\", from: orders}")), "not row by row"),
        (pipeline(step("{sql: \"SELECT * FROM orders LIMIT 5\", from: orders}")), "not row by row"),
        (pipeline(step("{sql: \"SELECT *, row_number() OVER () AS n FROM orders\", from: orders}")), "not row by row"),
        (pipeline(step("{sql: \"SELECT * FROM orders EXCEPT SELECT * FROM orders\", from: orders}")), "not row by row"),
        (pipeline(step("{sql: \"SELECT * FROM orders UNION SELECT * FROM orders\", from: orders}")), "not row by row"),
        (pipeline(step("{sql: \"SELECT *, now() AS seen FROM orders\", from: orders}")), "not row by row"),
        (pipeline(step("{sql: \"SELECT * FROM orders WHERE id IN (SELECT id FROM orders)\", from: orders}")), "not row by row"),
        (pipeline(step("{sql: \"SELECT *, my_total(id) AS t FROM orders\", from: orders}")), "not row by row"),
        (pipeline(step("{sql: \"SELECT * FROM orders o JOIN people p ON o.id = p.id\", from: [orders, people]}"), extra=PEOPLE), "two inputs"),
        (pipeline(step('{from: orders, filter: "updated_at > now()"}')), "not row by row"),
        (pipeline(step("{join: [orders, people], by: id}"), extra=PEOPLE), "join would lose"),
        (pipeline(step("{join: [orders, people], by: id, how: inner}"), extra=PEOPLE), "join would lose"),
        (pipeline(step("{join: [orders, people], by: id, how: full}"), extra=PEOPLE), "join would lose"),
        (pipeline(step("{join: [orders, people], by: id, how: right}"), extra=PEOPLE), "join would lose"),
        (pipeline(step("{join: [people, orders], by: id, how: left}"), extra=PEOPLE), "join would lose"),
        (pipeline(step("{union: [orders, people]}"), APPEND, extra=PEOPLE), "add the rows of the other input"),
        (pipeline(step("{union: [orders, more]}"), extra=SOURCE.split("orders:\n", 1)[1].join(["  more:\n", ""])), "one source only"),
        (pipeline(step("{from: orders, dedupe: [id], keep: {latest: updated_at}}"), APPEND), "append cannot see"),
        (pipeline(step("{from: orders, dedupe: id}")), "keep one row"),
        (pipeline(step("{from: orders, dedupe: [v], keep: {latest: updated_at}}")), "keep one row"),
        (pipeline(step("{from: orders, dedupe: [id], keep: {oldest: updated_at}}")), "keep one row"),
        (pipeline(step("{from: orders, dedupe: [id], keep: {latest: id}}")), "keep one row"),
        (pipeline("transform:\n  made: {from: orders, sql: \"SELECT id, v AS updated_at FROM orders\"}\n  kept: {from: made, dedupe: [id], keep: {latest: updated_at}}\n"), "keep one row"),
    ],
)
def test_refused_from_the_file(text, match):
    with pytest.raises(ValueError, match=match):
        compiled(text)


def test_the_overlap_of_a_split_step_is_not_that_of_a_source():
    compiled(
        "collect:\n  docs: docs/*.md\n"
        "transform:\n  pieces: {from: docs, split: 500, overlap: 50}\n"
        "serve:\n  qa.pieces: {from: pieces, mode: upsert, "
        "key: [document_id, piece_id]}\n"
    )


def test_a_waiting_run_does_not_stand_for_one_from_the_start():
    usual = turns.asks("", resume=False)
    again = turns.asks("", from_start=True)
    assert usual == turns.asks("", from_start=False) and usual != again


@pytest.mark.parametrize(
    "query,ok",
    [
        ("SELECT * FROM orders", True),
        ("SELECT id, lower(v) AS v, updated_at FROM shop.orders o WHERE v <> 'x' ORDER BY id", True),
        ("SELECT id::text, coalesce(a, b) AS updated_at FROM orders", True),
        ("SELECT `id`, updated_at FROM orders", True),
        ("SELECT * FROM orders LIMIT 10", False),
        ("SELECT * FROM orders ORDER BY id OFFSET 10", False),
        ("SELECT * FROM orders FETCH FIRST 5 ROWS ONLY", False),
        ("SELECT DISTINCT id FROM orders", False),
        ("SELECT count(*) FROM orders", False),
        ("SELECT * FROM orders JOIN people USING (id)", False),
        ("SELECT * FROM orders, people", False),
        ("SELECT * FROM (SELECT * FROM orders) AS o", False),
        ("WITH a AS (SELECT * FROM orders) SELECT * FROM a", False),
        ("SELECT * FROM orders UNION ALL SELECT * FROM old", False),
        ("SELECT * FROM orders INTERSECT SELECT * FROM old", False),
        ("SELECT * FROM orders WHERE updated_at > now() - interval '1 day'", False),
        ("SELECT id, current_timestamp AS updated_at FROM orders", False),
        ("SELECT * FROM orders WHERE random() < 0.5", False),
        ("SELECT * FROM orders WHERE EXISTS (SELECT 1 FROM p WHERE p.id = orders.id)", False),
        ("SELECT * FROM orders WHERE d = $run_date", False),
        ("SELECT unnest(tags), id FROM orders", False),
    ],
)
def test_source_query(query, ok):
    text = SOURCE.replace("table: public.orders", "query: |\n      " + query)
    text += UPSERT.replace("LAST", "orders")
    if ok:
        compiled(text)
    else:
        with pytest.raises(ValueError, match="incremental"):
            compiled(text)


def test_korean(tmp_path, monkeypatch):
    from icebrewer.i18n import translate_error

    source, path = started(tmp_path, monkeypatch)
    source.put(4, updated_at=None, v="?")
    report = preview.run(tmp_path, path, None)
    said = translate_error(report["errors"][0], "ko")
    assert "updated_at 열이 비어 있는 행이 1개 있어요" in said
    assert "원본에서 값을 채우거나" in said


def test_every_sentence_is_translated():
    """Each refusal in the code has its sentence in both languages."""
    from icebrewer.i18n import raised

    said = [v for k, v in raised("en").items() if k.startswith("inc")]
    assert len(said) > 30
    assert set(raised("en")) == set(raised("ko"))


def test_the_editor_keeps_the_keys(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch, doc("    overlap: 30m\n"))
    opened = server.request(path, "open", {})
    assert opened["steps"]["orders"]["incremental"] == "updated_at"
    assert opened["steps"]["orders"]["overlap"] == "30m"
    saved = server.request(path, "save", opened)
    assert not saved.get("error"), saved
    assert "incremental: updated_at" in path.read_text()
    assert "overlap: 30m" in path.read_text()


def test_editor_run_from_start(tmp_path, monkeypatch):
    source, path = started(tmp_path, monkeypatch)
    source.put(0, updated_at=NOON - timedelta(days=1), v="old")
    opened = server.request(path, "open", {})
    done = server.request(path, "run", {**opened, "from_start": True})
    assert not done.get("error"), done
    assert loaded(tmp_path) == everything(source)


CHILD = """
import os, sys
sys.path[:0] = [{tests!r}]
from datetime import datetime
from pathlib import Path
import pyarrow as pa
import pytest
from incremental_source import Source, NOON, MINUTE
from icebrewer import jobs, storage
root = Path({root!r})
with pytest.MonkeyPatch.context() as patch:
    source = Source(patch, root, id=pa.int64(), updated_at=pa.timestamp("us"), v=pa.string())
    for i in range(1, {rows} + 1):
        source.put(i, updated_at=NOON + i * MINUTE, v="a")
    real = storage.commit_main
    def commit(*args, **kwargs):
        if {when!r} == "after":
            real(*args, **kwargs)
        os._exit(9)
    if {when!r}:
        patch.setattr(storage, "commit_main", commit)
    jobs.run(root, root / "orders.yaml")
"""


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("mode,column", [("upsert", "updated_at"), ("append", "id")])
def test_killed_process(tmp_path, when, mode, column):
    write(tmp_path, doc(mode=mode, column=column))

    def child(rows, when=""):
        code = CHILD.format(
            tests=str(Path(__file__).parent), root=str(tmp_path), rows=rows, when=when
        )
        return subprocess.run([sys.executable, "-c", code], capture_output=True).returncode

    assert child(2) == 0
    assert child(5, when) == 9
    assert len(loaded(tmp_path)) == (5 if when == "after" else 2)
    assert child(6) == 0
    assert [r["id"] for r in loaded(tmp_path)] == [1, 2, 3, 4, 5, 6]


def test_append_by_a_date_is_refused(tmp_path, monkeypatch):
    # A row added later on the day which was read last would be passed over.
    source = Source(monkeypatch, tmp_path, id=pa.int64(), day=pa.date32())
    path = write(tmp_path, doc(mode="append", column="day"))
    source.put(1, day=date(2025, 3, 1))
    with pytest.raises(ValueError, match="too coarse"):
        run(tmp_path, path)


def filtered(condition):
    return doc(transform=f'transform:\n  kept: {{from: orders, filter: "{condition}"}}\n')


@pytest.mark.parametrize("name", ["orders.yaml", "other.yaml"])
def test_other_steps_under_one_mark_are_refused(tmp_path, monkeypatch, name):
    """A widened filter, and a second job with a filter of its own: the rows
    which the first one left out lie below the mark and would never be read."""
    source = timed(monkeypatch, tmp_path)
    source.put(1, updated_at=NOON, v="a")
    source.put(2, updated_at=NOON + 100 * MINUTE, v="b")
    run(tmp_path, write(tmp_path, filtered("v = 'b'")))
    path = write(tmp_path, filtered("v <> 'z'"), name)
    refused(tmp_path, path, "What is read has changed")
    run(tmp_path, path, from_start=True)
    assert loaded(tmp_path) == everything(source)


def test_a_check_and_a_title_may_change_under_a_mark(tmp_path, monkeypatch):
    source = timed(monkeypatch, tmp_path)
    source.put(1, updated_at=NOON, v="a")
    path = write(tmp_path, filtered("v <> 'z'"))
    run(tmp_path, path)
    text = filtered("v <> 'z'").replace("filter:", "title: Kept, filter:")
    write(tmp_path, text.replace("key: id}", "key: id, check: {not_null: [id]}}"))
    source.put(2, updated_at=NOON + MINUTE, v="b")
    run(tmp_path, path)
    assert loaded(tmp_path) == everything(source)


def test_another_server_behind_the_same_name_is_refused(tmp_path, monkeypatch):
    source = timed(monkeypatch, tmp_path)
    name = "ICEBREWER_CONNECTION_SHOP"
    monkeypatch.setenv(name, "postgresql://u:p@one.example/shop")
    source.put(1, updated_at=NOON + 100 * MINUTE, v="a")
    path = write(tmp_path, doc())
    run(tmp_path, path)
    # Another user or password is the same source.
    monkeypatch.setenv(name, "postgresql://v:q@one.example:5432/shop")
    run(tmp_path, path)
    monkeypatch.setenv(name, "postgresql://u:p@two.example/shop")
    source.put(2, updated_at=NOON, v="b")
    source.put(3, updated_at=NOON + 200 * MINUTE, v="c")
    refused(tmp_path, path, "What is read has changed")


@pytest.mark.parametrize(
    "condition",
    [
        "d < 'now'",
        "d < 'today'",
        "d < CAST('yesterday' AS date)",
        "d >= DATE 'Tomorrow '",
        "d < 'today 00:00'",
        "d < '12:00 yesterday'",
        "d < 'Tomorrow  allballs'",
        "d < 'today 3 pm'",
        "d < 'today 03:00 PM'",
        "d < '3pm yesterday'",
    ],
)
def test_a_value_which_moves_is_not_row_by_row(tmp_path, monkeypatch, condition):
    from icebrewer import incremental

    for dialects in (("postgres",), ("postgres", "mysql")):
        with pytest.raises(ValueError, match="not row by row"):
            incremental.row_by_row("k", f"SELECT * FROM t WHERE {condition}", dialects)


def test_a_text_with_such_a_word_in_it_is_row_by_row():
    from icebrewer import incremental

    sql = "SELECT * FROM t WHERE title = 'see you tomorrow' OR v = 'now or never'"
    incremental.row_by_row("k", sql, ("postgres", "mysql"))


def test_split_is_refused(tmp_path, monkeypatch):
    # A shorter text would leave its old pieces in the table.
    with pytest.raises(ValueError, match="pieces"):
        compiled(pipeline(step("{from: orders, split: 100}")))


@pytest.mark.parametrize(
    "source,mode,kind,seconds",
    [
        ({}, "upsert", "naive", 600),
        ({}, "append", "naive", 0),
        ({"overlap": "2h"}, "upsert", "zoned", 7200),
        ({"overlap": "1h"}, "upsert", "date", 86400),
        ({"overlap": "1h"}, "upsert", "int", 0),
    ],
)
def test_how_far_back_the_step_says_it_reads(source, mode, kind, seconds):
    from icebrewer import incremental_view

    assert incremental_view.overlap(source, mode, kind) == seconds
