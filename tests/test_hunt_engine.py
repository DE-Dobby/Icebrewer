import json
from decimal import Decimal

import pyarrow as pa
import pytest
from pyiceberg.table import DataScan, Transaction

from icebrewer import compare, database, jobs, resume, server, storage


def job(root, name="a", source="x.csv", mode="append", check=1, extra=""):
    root.mkdir(exist_ok=True)
    path = root / f"{name}.yaml"
    path.write_text(
        f"collect: {{x: {source}}}\nserve:\n  d.{name}: {{from: x, mode: {mode}, check: {{min_rows: {check}}}}}\n"
        + extra
    )
    (root / "x.csv").write_text("id\n1\n")
    return path


def rows(root, name="a"):
    return storage.catalog(root).load_table("d." + name).scan().to_arrow().to_pylist()


def test_source_base(tmp_path):
    for folder in ["one", "two"]:
        path = job(tmp_path / folder, extra="  d.b: {from: y, mode: append}\n")
        path.write_text(path.read_text().replace("x.csv", "x.csv, y: y.csv"))
    with pytest.raises(ValueError):
        jobs.run(tmp_path, tmp_path / "one/a.yaml")
    (path.parent / "y.csv").write_text("id\n2\n")
    with pytest.raises(ValueError, match="source_changed"):
        jobs.run(tmp_path, path, resume=True)
    assert not storage.catalog(tmp_path).table_exists("d.b")


def test_legacy(tmp_path):
    path = job(tmp_path, check=2)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path)
    with jobs.database(tmp_path) as db:
        state = json.loads(db.execute("select sources from runs").fetchone()[0])
        state[resume.KEY].pop("job_file", None)
        db.execute("update runs set sources=?", (json.dumps(state),))
    with pytest.raises(ValueError, match="original job file"):
        jobs.run(tmp_path, job(tmp_path), resume=True)


def test_empty(tmp_path):
    with pytest.raises(ValueError):
        jobs.run(tmp_path, job(tmp_path, check=2))
    # A failed first load leaves no table. Make an empty input, as another
    # tool or an earlier version could.
    storage.catalog(tmp_path).create_table("d.a", pa.schema([("id", pa.int64())]))
    b = job(tmp_path, "b", "{table: d.a}")
    with pytest.raises(ValueError):
        jobs.run(tmp_path, b)
    jobs.run(tmp_path, job(tmp_path))
    with pytest.raises(ValueError, match="at least|source_changed"):
        jobs.run(tmp_path, b, resume=True)
    assert not storage.catalog(tmp_path).table_exists("d.b")


@pytest.mark.parametrize(
    "mode", ["create", "overwrite", "append", "upsert, key: id", "only_new"]
)
@pytest.mark.parametrize("point", ["readback", "response", "journal"])
def test_commit(tmp_path, monkeypatch, mode, point):
    path = (
        job(tmp_path, mode=mode)
        if mode != "only_new"
        else job(tmp_path, source="{path: x.csv, only_new: true}")
    )

    def fail(*a, **kw):
        raise OSError("readback failure")

    with monkeypatch.context() as m:
        if point == "readback":
            m.setattr(DataScan, "count", fail)
        elif point == "journal":
            m.setattr(resume.Journal, "loaded", fail)
        else:
            actual = storage.publish

            def lost(*a, **kw):
                actual(*a, **kw)
                fail()

            m.setattr(storage, "publish", lost)
        with pytest.raises(ValueError) as error:
            jobs.run(tmp_path, path)
    assert error.value.loaded == ["d.a"]
    assert error.value.status == "partial"
    assert error.value.appended == (["d.a"] if mode in ("append", "only_new") else [])
    assert jobs.logs(tmp_path, "a", error.value.run_id)["tables_loaded"] == 1
    past = server.request(path, "past", {"run_id": error.value.run_id})
    assert past["published_tables"] == ["d.a"]
    jobs.run(tmp_path, path, resume=True)
    assert rows(tmp_path) == [{"id": 1}]


@pytest.mark.parametrize("remove", [False, True])
def test_registration(tmp_path, remove):
    a = job(tmp_path)
    b = job(tmp_path, "b")
    b.write_text("after: [a]\n" + b.read_text())
    jobs.apply(tmp_path, a)
    jobs.apply(tmp_path, b)
    jobs.run(tmp_path, "a", only=True)

    def change(_):
        if remove:
            jobs.delete(tmp_path, "b")
        else:
            b.write_text(b.read_text().replace("d.b", "d.latest"))
            jobs.apply(tmp_path, b)

    result = jobs.run(tmp_path, "a", on_repeat=change)
    assert not storage.catalog(tmp_path).table_exists("d.b")
    if remove:
        assert result["skipped_downstream"]["b"] == "removed"
    else:
        assert rows(tmp_path, "latest") == [{"id": 1}]


@pytest.mark.parametrize("scale", [0, 8])
def test_large_sum(scale):
    col = pa.array(
        [Decimal("9" * 38 + "e-" + str(scale))] * 3, type=pa.decimal128(38, scale)
    )
    assert compare.totals(pa.table({"v": col}))["v"]["sum"] == Decimal(
        str(int("9" * 38) * 3) + "e-" + str(scale)
    )


def test_staging(tmp_path, monkeypatch):
    path = job(tmp_path, source="{path: x.csv, only_new: true}")
    append = Transaction.append

    def change(*a, **kw):
        (tmp_path / "x.csv").write_text("id\n2\n")
        return append(*a, **kw)

    monkeypatch.setattr(Transaction, "append", change)
    with pytest.raises(ValueError, match="changed"):
        jobs.run(tmp_path, path)
    assert not storage.catalog(tmp_path).table_exists("d.a")


def test_expiry_during_prepare(tmp_path, monkeypatch):
    path = job(tmp_path, source="{connection: local, table: a}", check=2)
    monkeypatch.setattr(database, "read", lambda *_: pa.table({"id": [1]}))
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path)
    kept = next(tmp_path.glob(".icebrewer/resume/*.parquet"))
    with jobs.lock(tmp_path, "a"), jobs.database(tmp_path) as db:
        monkeypatch.setattr(resume, "TTL", -1)
        resume.sweep(tmp_path, db, "b")
        assert kept.exists()
    with jobs.database(tmp_path) as db:
        resume.sweep(tmp_path, db, "b")
        assert not kept.exists()


def test_unconfirmed_append(tmp_path, monkeypatch):
    path = job(tmp_path)
    actual = storage.publish
    with monkeypatch.context() as m:

        def lost(*args, **kwargs):
            actual(*args, **kwargs)
            m.setattr(
                resume, "reconcile", lambda *a, **kw: (_ for _ in ()).throw(OSError())
            )
            raise OSError("missing reply")

        m.setattr(storage, "publish", lost)
        with pytest.raises(ValueError) as error:
            jobs.run(tmp_path, path)
    assert error.value.appended == ["d.a"]
    log = jobs.logs(tmp_path, "a", error.value.run_id)
    assert log["needs_reconciliation"] == log["loaded_appends"] == ["d.a"]
    jobs.run(tmp_path, path, resume=True)
    assert rows(tmp_path) == [{"id": 1}]


def test_moved_source_base(tmp_path):
    root = tmp_path / "old"
    path = job(root, extra="  d.b: {from: y, mode: append}\n")
    path.write_text(
        path.read_text()
        .replace("x.csv", "x.csv, y: y.csv")
        .replace("  d.a: {from: x, mode: append, check: {min_rows: 1}}\n", "")
    )
    with pytest.raises(ValueError):
        jobs.run(root, path)
    root = root.rename(tmp_path / "new")
    (root / "y.csv").write_text("id\n2\n")
    jobs.run(root, root / path.name, resume=True)
    assert rows(root, "b") == [{"id": 2}]
    source = {"path": "x.csv"}
    first = resume.fingerprint(root, source)
    assert first == resume.fingerprint(root.rename(tmp_path / "again"), source)


def test_crash_after_commit(tmp_path):
    import subprocess
    import sys

    jobs.apply(tmp_path, job(tmp_path))
    code = """import os,sys
from pathlib import Path
from icebrewer import jobs,resume
resume.Journal.loaded=lambda *args: os._exit(44)
jobs.run(Path(sys.argv[1]),'a',parallel=1)
"""
    assert (
        subprocess.run(
            [sys.executable, "-c", code, str(tmp_path)], timeout=30
        ).returncode
        == 44
    )
    jobs.listing(tmp_path)
    log = jobs.logs(tmp_path, "a", latest=True)[0]
    assert log["status"] == "partial" and log["tables_loaded"] == 1
    assert log["loaded_appends"] == ["d.a"]
    jobs.run(tmp_path, "a", resume=True)
    assert rows(tmp_path) == [{"id": 1}]


def test_cleanup_failure_after_commit(tmp_path, monkeypatch):
    path = job(tmp_path)

    def fail(*args, **kwargs):
        raise OSError("retention cleanup unavailable")

    with monkeypatch.context() as m:
        m.setattr(resume.Journal, "prune", fail)
        with pytest.raises(ValueError) as error:
            jobs.run(tmp_path, path)
    assert error.value.appended == ["d.a"]
    assert jobs.logs(tmp_path, "a", error.value.run_id)["tables_loaded"] == 1
    jobs.run(tmp_path, path, resume=True)
    assert rows(tmp_path) == [{"id": 1}]


@pytest.mark.parametrize("gone", [False, True])
@pytest.mark.parametrize("changed", [False, True])
def test_incremental_empty_receipt(tmp_path, gone, changed):
    path = tmp_path / "a.yaml"
    text = """collect:
  a: {path: "a*.csv", only_new: true}
  b: {path: "b*.csv", only_new: true}
transform:
  both: {union: [a, b]}
serve:
  d.a: {from: both, mode: append, check: {min_rows: 1}}
  d.other: {from: both, mode: append}
"""
    path.write_text(text)
    first = tmp_path / "a1.csv"
    first.write_text("id\n1\n")
    (tmp_path / "b1.csv").write_text("id\n2\n")
    jobs.run(tmp_path, path)
    if gone:
        first.unlink()
    (tmp_path / "b2.csv").write_text("id\n3\n")
    path.write_text(text.replace("min_rows: 1", "min_rows: 4"))
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path)
    assert len(rows(tmp_path, "other")) == 3
    path.write_text(text)
    if changed:
        (tmp_path / "a2.csv").write_text("id\n4\n")
        with pytest.raises(ValueError, match="source_changed"):
            jobs.run(tmp_path, path, resume=True)
        assert len(rows(tmp_path)) == 2
    else:
        jobs.run(tmp_path, path, resume=True)
        assert len(rows(tmp_path)) == 3


def test_incremental_alias(tmp_path):
    path = job(tmp_path, source='{path: "*.csv", only_new: true}', check=2)
    (tmp_path / "alias.csv").symlink_to("x.csv")
    with pytest.raises(ValueError, match="at least"):
        jobs.run(tmp_path, path)
    path.write_text(path.read_text().replace("min_rows: 2", "min_rows: 1"))
    (tmp_path / "alias.csv").unlink()
    jobs.run(tmp_path, path, resume=True)
    assert rows(tmp_path) == [{"id": 1}]


def test_missing_source_receipt(tmp_path):
    path = job(tmp_path, check=2)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path)
    with jobs.database(tmp_path) as db:
        data = json.loads(db.execute("select sources from runs").fetchone()[0])
        del data[resume.KEY]["inputs"]["x"]
        db.execute("update runs set sources=?", (json.dumps(data),))
    with pytest.raises(ValueError, match="source_changed"):
        jobs.run(tmp_path, job(tmp_path), resume=True)


def test_repeated_id_history(tmp_path, monkeypatch):
    path = job(tmp_path)

    def fail(*args, **kwargs):
        raise OSError("failed")

    with monkeypatch.context() as patch:
        patch.setattr(storage, "publish", fail)
        with pytest.raises(ValueError):
            jobs.run(tmp_path, path, "retry")
    monkeypatch.setattr(DataScan, "count", fail)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path, "retry")
    detail = server.request(path, "past", {"run_id": "retry"}, tmp_path)
    assert detail["published_tables"] == ["d.a"]


def test_skipped_target_retains_inventory(tmp_path):
    path = job(tmp_path, source='{path: "x*.csv", only_new: true}')
    jobs.run(tmp_path, path)
    path.write_text(
        path.read_text().replace("collect: {", "collect: {y: y.csv, ")
        + "  d.b: {from: y, mode: append, check: {min_rows: 2}}\n"
    )
    (tmp_path / "y.csv").write_text("id\n2\n")
    with pytest.raises(ValueError, match="at least"):
        jobs.run(tmp_path, path)
    (tmp_path / "x2.csv").write_text("id\n3\n")
    with pytest.raises(ValueError, match="source_changed"):
        jobs.run(tmp_path, path, resume=True)
    assert rows(tmp_path) == [{"id": 1}]


def test_incremental_spelling(tmp_path):
    import unicodedata

    p = tmp_path / "한글.csv"
    p.write_text("id\n1\n")
    path = tmp_path / "a.yaml"
    for name in (
        p.name,
        "./한글.csv",
        "한글.CSV",
        unicodedata.normalize("NFD", p.name),
    ):
        if not (tmp_path / name).exists():
            # On a case-sensitive or normalization-sensitive volume, the same
            # alternate spelling is a separate name. Make it an explicit alias.
            (tmp_path / name).symlink_to(p)
        path.write_text(f"""collect:
  x: {{path: "{name}", only_new: true}}
serve:
  d.a: {{from: x, mode: append}}
""")
        jobs.run(tmp_path, path)
        assert rows(tmp_path) == [{"id": 1}]


@pytest.mark.parametrize("kind", ["database", "iceberg", "raw", "folder"])
def test_empty_input_receipt_required(tmp_path, monkeypatch, kind):
    import pyarrow.parquet as pq

    empty = pa.table({"id": pa.array([], type=pa.int64())})
    monkeypatch.setattr(database, "read", lambda *a: empty)
    pq.write_table(empty, tmp_path / "empty.parquet")
    if kind == "iceberg":
        jobs.run(tmp_path, job(tmp_path, name="input"))
    source = {
        "database": "{connection: local, table: a}",
        "iceberg": "{table: d.input}",
        "raw": "{path: x.csv, save_raw: d.raw}",
        "folder": "'*.parquet'",
    }[kind]
    path = job(tmp_path, source=source, check=2)
    with pytest.raises(ValueError, match="at least"):
        jobs.run(tmp_path, path)
    with jobs.database(tmp_path) as db:
        data = json.loads(
            db.execute("select sources from runs where job='a'").fetchone()[0]
        )
        entry = data[resume.KEY]["inputs"].pop("x")
        assert not entry.get("unread")
        db.execute("update runs set sources=? where job='a'", (json.dumps(data),))
    assert not jobs.logs(tmp_path, "a", latest=True)[0]["resume"]["available"]
    with pytest.raises(ValueError, match="source_changed"):
        jobs.run(tmp_path, path, resume=True)


def test_legacy_incremental_spelling(tmp_path, monkeypatch):
    from icebrewer import files

    path = job(tmp_path, source='{path: "x.csv", only_new: true}')
    jobs.run(tmp_path, path)
    upper = tmp_path / "X.csv"
    if not upper.exists():
        upper.write_text("id\n2\n")
    old = files.manifest(storage.catalog(tmp_path).load_table("d.a"))
    old["hashes"] = {str(upper): next(iter(old["hashes"].values()))}
    monkeypatch.setattr(files, "manifest", lambda table: old)
    jobs.run(tmp_path, path)
    # A case-sensitive filesystem can have distinct files under these names.
    assert len(rows(tmp_path)) == (1 if upper.samefile(tmp_path / "x.csv") else 2)


@pytest.mark.parametrize("physical", ["physical.tsv", "physical.data", "physical.gz"])
def test_matched_reader(tmp_path, physical):
    (tmp_path / physical).write_text("id,value\n1,ok\n")
    (tmp_path / "batch.csv").symlink_to(physical)
    jobs.run(tmp_path, job(tmp_path, source="{path: batch.csv, only_new: true}"))
    assert rows(tmp_path) == [{"id": 1, "value": "ok"}]


def test_matched_document_upsert(tmp_path):
    from icebrewer import files

    real = tmp_path / "real.txt"
    real.write_text("document")
    alias = tmp_path / "note.txt"
    alias.symlink_to(real)
    assert (
        files.representatives([real, alias])
        == files.representatives([alias, real])
        == {real: real}
    )
    for source in ("note.txt", "{path: note.txt, only_new: true}"):
        jobs.run(
            tmp_path, job(tmp_path, source=source, mode="upsert, key: document_id")
        )
        assert [row["path"] for row in rows(tmp_path)] == ["note.txt"]


@pytest.mark.parametrize("edit", ["title", "path", "reuse"])
def test_resume_source_edit(tmp_path, edit):
    path = job(
        tmp_path,
        source="{path: x.csv, title: Orders}",
        extra="  d.b: {from: y, mode: append, check: {min_rows: 2}}\n",
    )
    text = path.read_text().replace(
        "collect: {", 'collect: {y: {path: "y*.csv", only_new: true, title: Orders}, '
    )
    path.write_text(text)
    (tmp_path / "y.csv").write_text("id\n2\n")
    with pytest.raises(ValueError, match="at least"):
        jobs.run(tmp_path, path)
    text = text.replace("min_rows: 2", "min_rows: 1").replace("Orders", "Sales")
    if edit == "reuse":
        path.write_text(text.replace("from: y", "from: x"))
        jobs.run(tmp_path, path, resume=True)
        assert rows(tmp_path, "b") == [{"id": 1}]
    else:
        (tmp_path / "y2.csv").write_text("id\n3\n")
        path.write_text(text.replace("y*.csv", "y2.csv") if edit == "path" else text)
        if edit == "path":
            jobs.run(tmp_path, path, resume=True)
            assert rows(tmp_path, "b") == [{"id": 3}]
        else:
            with pytest.raises(ValueError, match="source_changed"):
                jobs.run(tmp_path, path, resume=True)


@pytest.mark.parametrize("change", ["swap", "winner", "loser"])
def test_incremental_document_alias_mapping(tmp_path, change):
    for name in ["one", "two"]:
        (tmp_path / name).write_text(name)
    for link, target in [("a.txt", "one"), ("b.txt", "two")]:
        (tmp_path / link).symlink_to(target)
    path = job(
        tmp_path,
        source='{path: "*.txt", only_new: true}',
        check=3,
        extra="  d.b: {from: x, mode: append}\n",
    )
    with pytest.raises(ValueError, match="at least"):
        jobs.run(tmp_path, path)
    if change == "swap":
        for name, target in [("a.txt", "two"), ("b.txt", "one")]:
            (tmp_path / name).unlink()
            (tmp_path / name).symlink_to(target)
    else:
        (tmp_path / ("z.txt" if change == "winner" else "0.txt")).symlink_to("two")
    path.write_text(path.read_text().replace("min_rows: 3", "min_rows: 2"))
    if change == "loser":
        jobs.run(tmp_path, path, resume=True)
        assert rows(tmp_path) == rows(tmp_path, "b")
    else:
        with pytest.raises(ValueError, match="source_changed"):
            jobs.run(tmp_path, path, resume=True)


@pytest.mark.parametrize("case", ["typo", "rename", "rename_changed"])
def test_editor_repair_source(tmp_path, case):
    typo = case == "typo"
    path = job(tmp_path, source="typo.csv" if typo else "x.csv", check=1 if typo else 2)
    opened = server.request(path, "open", {})
    result = server.request(path, "run", dict(opened, unchanged=True, run_id="a" * 32))
    assert result["status"] == "failed"
    steps = result["steps"]
    if typo:
        steps["x"]["path"] = "x.csv"
    else:
        steps["y"] = steps.pop("x")
        steps["verify"]["inputs"] = ["y"]
        steps["verify"]["min_rows"] = 1
        if case == "rename_changed":
            (tmp_path / "x.csv").write_text("id\n1\n2\n")
    resumed = server.request(path, "run", dict(result, resume=True, run_id="a" * 32))
    if case == "rename_changed":
        assert resumed["resume_refusal"] == "source_changed"
    else:
        assert resumed["status"] == "success", resumed.get("error")
        assert rows(tmp_path) == [{"id": 1}]


@pytest.mark.parametrize("damage", ["old", "missing"])
def test_unmappable_receipt(tmp_path, damage):
    path = job(tmp_path, check=2)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path)
    with jobs.database(tmp_path) as db:
        data = json.loads(db.execute("select sources from runs").fetchone()[0])
        state = data[resume.KEY]
        if damage == "old":
            del state["receipts"]
        else:
            del state["inputs"]["x"]
        db.execute("update runs set sources=?", (json.dumps(data),))
    path.write_text(
        path.read_text()
        .replace("x: x.csv", "y: x.csv")
        .replace("from: x", "from: y")
        .replace("min_rows: 2", "min_rows: 1")
    )
    with pytest.raises(ValueError, match="source_changed"):
        jobs.run(tmp_path, path, resume=True)
