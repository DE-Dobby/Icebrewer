import json
import signal
import subprocess
import sys
from decimal import Decimal

import pyarrow as pa
import pytest

from icebrewer import database, jobs, resume, storage

DOC = """collect:
  src: {connection: local, table: a}
serve:
  db.one: {from: src, mode: append}
  db.two: {from: src, mode: append, check: {min_rows: 3}}
"""


def failed(root, monkeypatch, source=None):
    path = root / "daily.yaml"
    path.write_text(
        DOC if not source else DOC.replace("{connection: local, table: a}", source)
    )
    monkeypatch.setattr(database, "read", lambda s, *args: pa.table({"id": [1, 2]}))
    with pytest.raises(ValueError, match="at least"):
        jobs.run(root, path, "first")
    log = jobs.logs(root, "daily", "first")
    assert (log["status"], log["tables_loaded"], log["tables_total"]) == (
        "partial",
        1,
        2,
    )
    assert log["steps"]["publish_2"]["blocked_by"] == "verify"
    path.write_text(path.read_text().replace("min_rows: 3", "min_rows: 2"))
    return path


def test_resume(tmp_path, monkeypatch):
    path = failed(tmp_path, monkeypatch)
    monkeypatch.setattr(database, "read", lambda s: pytest.fail("reread"))
    path.write_text(path.read_text().replace("db.one", "db.other"))
    with pytest.raises(ValueError, match="upstream_changed"):
        jobs.run(tmp_path, path, resume=True)
    path.write_text(path.read_text().replace("db.other", "db.one"))
    result = jobs.run(tmp_path, path, resume=True)
    assert result["run_id"] == "first"
    assert result["steps"]["publish"]["status"] == "skipped"
    assert not list((tmp_path / ".icebrewer/resume").iterdir())
    assert len(jobs.logs(tmp_path, "daily")) == 1
    for name in ("db.one", "db.two"):
        assert storage.catalog(tmp_path).load_table(name).scan().count() == 2


READ = [
    ("a.csv", b"id;name\n1;tea\n", "", ", delimiter: ';'"),
    ("a.csv", b"id,name\n1,\x80\n", ", encoding: latin-1", ", encoding: cp1252"),
    ("a.csv", b"id,name\n1,1.10\n", "", ", types: {name: text}"),
    ("a.md", b"# A\n\nfirst\n\n# B\n\nsecond\n", "", ", parts: {a.md: {parts: [{heading: B}]}}"),
]


def stopped_after_raw(root, name, data, more):
    """A run which saved its raw copy and then failed a check, and its job."""
    (root / name).write_bytes(data)
    path = root / "daily.yaml"

    def use(more, least=1):
        path.write_text(
            f"collect:\n  src: {{path: {name}, save_raw: raw.src{more}}}\n"
            f"serve:\n  db.one: {{from: src, mode: append, check: {{min_rows: {least}}}}}\n"
        )

    use(more, 9)
    with pytest.raises(ValueError, match="at least"):
        jobs.run(root, path)
    assert jobs.logs(root, "daily")[0]["resume"]["available"]
    return path, use


@pytest.mark.parametrize("name, data, old, new", READ)
def test_a_run_does_not_go_on_from_a_raw_copy_read_another_way(
    tmp_path, name, data, old, new
):
    path, use = stopped_after_raw(tmp_path, name, data, old)
    use(new)
    with pytest.raises(ValueError, match="source_changed"):
        jobs.run(tmp_path, path, resume=True)
    assert not storage.catalog(tmp_path).table_exists("db.one")
    use(old)
    assert jobs.run(tmp_path, path, resume=True)["status"] == "success"


@pytest.mark.parametrize("change", ["written out", "earlier version"])
def test_a_raw_copy_which_may_be_read_the_same_way_goes_on(tmp_path, change):
    name, data, old, new = READ[0]
    path, use = stopped_after_raw(tmp_path, name, data, old)
    if change == "written out":
        use(", delimiter: ',', encoding: UTF8, header: true")
    else:
        # Its record does not say how the file was read.
        with jobs.database(tmp_path) as db:
            sources = json.loads(db.execute("SELECT sources FROM runs").fetchone()[0])
            for receipt in sources[resume.KEY]["receipts"]:
                del receipt["request"]["reading"]
            db.execute("UPDATE runs SET sources=?", (json.dumps(sources),))
        use(new)
    assert jobs.run(tmp_path, path, resume=True)["status"] == "success"


@pytest.mark.parametrize(
    "problem", ["damaged", "missing", "size", "disk", "expired", "newer"]
)
def test_refuse(tmp_path, monkeypatch, problem):
    if problem == "size":
        monkeypatch.setenv("ICEBREWER_KEEP_BYTES", "1")
    if problem == "disk":

        def full(*a, **kw):
            raise OSError(28, "disk full")

        monkeypatch.setattr(resume.pq, "write_table", full)
    path = failed(tmp_path, monkeypatch)
    expected = "not_kept"
    if problem in ("damaged", "missing"):
        p = next(tmp_path.rglob(".icebrewer/resume/*.parquet"))
        assert p.stat().st_mode & 0o777 == 0o600
        if problem == "missing":
            p.unlink()
        else:
            p.write_bytes(b"!")
        expected = "kept_data_missing"
    if problem == "expired":
        monkeypatch.setattr(resume, "TTL", -1)
        expected = "expired"
    if problem == "newer":
        jobs.run(tmp_path, path)
        expected = "newer_run"
    assert jobs.logs(tmp_path, "daily", "first")["resume"] == dict(
        available=False, reason=expected
    )
    if problem != "newer":
        with pytest.raises(ValueError, match=expected):
            jobs.run(tmp_path, path, resume=True)


def test_changed(tmp_path, monkeypatch):
    csv = tmp_path / "a.csv"
    csv.write_text("id\n1\n2\n")
    path = failed(tmp_path, monkeypatch, "a.csv")
    csv.write_text("id\n3\n4\n")
    with pytest.raises(ValueError, match="source_changed"):
        jobs.run(tmp_path, path, resume=True)


@pytest.mark.parametrize("empty", [True, False])
def test_types(tmp_path, empty):
    value = pa.table(
        dict(
            amount=pa.array([Decimal("1.20"), None]),
            day=pa.array([0, None], pa.date32()),
            t=pa.array([123456789, None], pa.timestamp("ns")),
            z=pa.array([123456789, None], pa.timestamp("ns", "Asia/Seoul")),
            raw=[b"x", None],
            nested=[{"a": [1]}, None],
            cat=pa.array(["a", None]).dictionary_encode(),
            vector=pa.array([[1, 2], [3, 4]], pa.list_(pa.float32(), 2)),
            missing=[None, None],
        )
    )
    if empty:
        value = value.slice(0, 0)
    state = {"inputs": {}}
    j = resume.Journal(tmp_path, tmp_path, state, lambda: None, {})
    j.keep("x", value)
    assert resume.verify(tmp_path, state["inputs"]["x"]).equals(
        value, check_metadata=True
    )


KILL = """
from pathlib import Path
import sys,os,signal
import pyarrow as pa
from icebrewer import database,jobs,resume,storage,memory
root=Path(sys.argv[1])
def kill(where):
    if sys.argv[2]==where:
        os.kill(os.getpid(),signal.SIGKILL)
def read(s):
    kill("collect")
    return pa.table({"id":[1,2]})
database.read=read
def hook(obj,name,label):
    fn=getattr(obj,name)
    def wrapped(*a,**kw):
        if label=="link" and not str(a[0]).endswith(".tmp"): return fn(*a,**kw)
        point=label
        if label=="publish":point+=a[0]
        if label!="record" or "checksum" in kw:kill(point)
        result=fn(*a,**kw)
        if label!="record" or "checksum" in kw:kill(point+"-after")
        return result
    setattr(obj,name,wrapped)
hook(os,"link","link")
hook(resume.pq,"write_table","keep")
hook(resume.Journal,"pin","record")
hook(storage,"load","stage")
hook(memory,"publish","publish")
hook(resume,"discard","cleanup")
jobs.run(root,root/"daily.yaml","first")
"""


@pytest.mark.parametrize(
    "mode",
    [
        "append",
        "overwrite",
        "create",
        "upsert, key: id",
        "upsert, key: id, replace_by: id",
    ],
)
@pytest.mark.parametrize(
    "point",
    [
        "collect",
        "keep",
        "record",
        "record-after",
        "stage-after",
        "publishdb.one",
        "publishdb.one-after",
        "publishdb.two",
        "publishdb.two-after",
        "cleanup",
    ],
)
def test_kill(tmp_path, monkeypatch, mode, point):
    path = tmp_path / "daily.yaml"
    if mode != "create":
        path.write_text(DOC.replace("min_rows: 3", "min_rows: 1"))
        monkeypatch.setattr(database, "read", lambda s: pa.table({"id": [0]}))
        jobs.run(tmp_path, path)
    path.write_text(DOC.replace("append", mode).replace("min_rows: 3", "min_rows: 2"))
    proc = subprocess.run(
        [sys.executable, "-c", KILL, str(tmp_path), point], timeout=30
    )
    assert proc.returncode == -signal.SIGKILL
    if point.endswith("-after") and "publish" in point:
        interrupted = jobs.logs(tmp_path, "daily", "first")
        assert interrupted["status"] == "partial"
        assert interrupted["tables_loaded"] >= 1
        assert interrupted["resume"]["available"]
    monkeypatch.setattr(database, "read", lambda s, *args: pa.table({"id": [1, 2]}))
    assert jobs.run(tmp_path, path, resume=True)["run_id"] == "first"
    for table in ("db.one", "db.two"):
        assert sorted(
            storage.catalog(tmp_path)
            .load_table(table)
            .scan()
            .to_arrow()["id"]
            .to_pylist()
        ) == ([1, 2] if mode in ("overwrite", "create") else [0, 1, 2])
    assert not list(tmp_path.glob(".icebrewer/resume/*"))


@pytest.mark.parametrize("raw", [True, False])
def test_snapshot_pin(tmp_path, monkeypatch, raw):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("input")
    table = cat.create_table("input.src", pa.schema([("id", pa.int64())]))
    table.append(pa.table({"id": [1, 2]}))
    path = failed(
        tmp_path,
        monkeypatch,
        "{table: input.src}"
        if not raw
        else "{connection: local, table: a, save_raw: input.saved}",
    )
    table = cat.load_table("input.saved" if raw else "input.src")
    table.append(pa.table({"id": [3]}))
    monkeypatch.setattr(database, "read", lambda s: pytest.fail("reread"))
    jobs.run(tmp_path, path, resume=True)
    assert cat.load_table("db.two").scan().count() == 2


def test_rollback_preserves_receipt(tmp_path, monkeypatch):
    path = tmp_path / "daily.yaml"
    path.write_text(DOC.replace("min_rows: 3", "min_rows: 1"))
    monkeypatch.setattr(database, "read", lambda s: pa.table({"id": [0]}))
    jobs.run(tmp_path, path)
    cat = storage.catalog(tmp_path)
    original = cat.load_table("db.one").current_snapshot().snapshot_id
    path.write_text(DOC.replace("min_rows: 3", "min_rows: 4"))
    monkeypatch.setattr(database, "read", lambda s: pa.table({"id": [1, 2]}))
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path)
    storage.rollback(cat, "db.one", original)
    path.write_text(DOC)
    jobs.run(tmp_path, path, resume=True)
    assert cat.load_table("db.one").scan().count() == 1
    assert cat.load_table("db.two").scan().count() == 3


def test_editor_resume(tmp_path):
    from icebrewer import server

    path = tmp_path / "daily.yaml"
    path.write_text(DOC.replace("{connection: local, table: a}", "a.csv"))
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    opened = server.request(path, "open", {})
    result = server.request(path, "run", dict(opened, unchanged=True, run_id="a" * 32))
    assert result["status"] == "partial"
    assert result["resume"]["available"]
    result["steps"]["verify"]["min_rows"] = 2
    resumed = server.request(path, "run", dict(result, resume=True, run_id="a" * 32))
    assert resumed["status"] == "success", resumed.get("error")
    assert resumed["tables_loaded"] == 2
    assert resumed["results"]["publish"]["status"] == "skipped"


@pytest.mark.parametrize("run_id", ["bad1", "a b", "../x", "매일", "r" * 300])
def test_editor_resumes_an_id_of_the_command_line(tmp_path, run_id):
    from icebrewer import server

    path = tmp_path / "daily.yaml"
    path.write_text(DOC.replace("{connection: local, table: a}", "a.csv"))
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path, run_id)
    opened = server.request(path, "open", {})
    opened["steps"]["verify"]["min_rows"] = 2
    with pytest.raises(ValueError, match="Invalid run ID"):
        server.request(path, "run", dict(opened, unchanged=False, run_id=run_id))
    resumed = server.request(path, "run", dict(opened, resume=True, run_id=run_id))
    assert resumed["status"] == "success", resumed.get("error")
    assert jobs.logs(tmp_path, "daily", run_id)["status"] == "success"
    assert resumed["tables_loaded"] == 2


def test_validation_without_state(tmp_path):
    from icebrewer import engine, pipeline

    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    graph = pipeline.compile_graph(
        pipeline.parse(DOC.replace("{connection: local, table: a}", "a.csv"))
    )
    engine.execute(graph, tmp_path, validate=True)
    assert not (tmp_path / ".icebrewer").exists()


def test_resume_leaves_unrelated_temporary_file(tmp_path, monkeypatch):
    path = failed(tmp_path, monkeypatch)
    kept = next(tmp_path.glob(".icebrewer/resume/*.parquet"))
    other = kept.with_suffix(".tmp")
    other.write_bytes(b"mine")
    jobs.run(tmp_path, path, resume=True)
    assert other.read_bytes() == b"mine"
    assert not kept.exists()


def test_fresh_run_forgets_retired_file(tmp_path, monkeypatch):
    import json

    path = failed(tmp_path, monkeypatch)
    kept = next(tmp_path.glob(".icebrewer/resume/*.parquet"))
    jobs.run(tmp_path, path)
    assert not kept.exists()
    with jobs.database(tmp_path) as db:
        sources = db.execute(
            "SELECT sources FROM runs WHERE run_id='first'"
        ).fetchone()[0]
    assert "src" not in json.loads(sources)[resume.KEY]["inputs"]
    kept.write_bytes(b"mine")
    jobs.run(tmp_path, path)
    assert kept.read_bytes() == b"mine"


@pytest.mark.parametrize("cleanup", ["sweep", "expire", "prune", "symlink", "legacy"])
def test_cleanup_preserves_replacements(tmp_path, monkeypatch, cleanup):
    path = failed(tmp_path, monkeypatch)
    kept = next(tmp_path.glob(".icebrewer/resume/*.parquet"))
    data = kept.read_bytes()
    if cleanup == "legacy":
        resume.discard(tmp_path, dict(file=kept.name))
    else:
        kept.unlink()
        if cleanup == "symlink":
            other = tmp_path / "other"
            other.write_bytes(data)
            kept.symlink_to(other)
        else:
            kept.write_bytes(data)
        if cleanup == "expire":
            monkeypatch.setattr(resume, "TTL", -1)
            with jobs.database(tmp_path) as db:
                resume.sweep(tmp_path, db, "another")
        else:
            jobs.run(tmp_path, path, resume=cleanup == "prune")
    assert kept.read_bytes() == data


@pytest.mark.parametrize("suffix", [".tmp", ".parquet"])
def test_keep_collision(tmp_path, monkeypatch, suffix):
    from uuid import uuid4

    token = uuid4()
    monkeypatch.setattr(resume, "uuid4", lambda: token)
    folder = tmp_path / ".icebrewer/resume"
    folder.mkdir(parents=True)
    other = folder / (token.hex + suffix)
    other.write_bytes(b"mine")
    state = {"inputs": {}}
    journal = resume.Journal(tmp_path, tmp_path, state, lambda: None, {})
    journal.keep("src", pa.table({"id": [1]}))
    assert state["inputs"]["src"] == {"lost": True}
    assert list(folder.iterdir()) == [other]
    assert other.read_bytes() == b"mine"


@pytest.mark.parametrize(
    "point", ["cleanup-after", "keep", "keep-after", "link-after", "record"]
)
def test_crash_cleanup(tmp_path, monkeypatch, point):
    import json

    path = tmp_path / "daily.yaml"
    path.write_text(DOC.replace("min_rows: 3", "min_rows: 2"))
    proc = subprocess.run(
        [sys.executable, "-c", KILL, str(tmp_path), point], timeout=30
    )
    assert proc.returncode == -signal.SIGKILL
    with jobs.database(tmp_path) as db:
        raw = db.execute("SELECT sources FROM runs WHERE run_id='first'").fetchone()[0]
    entry = json.loads(raw)[resume.KEY]["inputs"]["src"]
    kept = resume.path(tmp_path, entry["file"])
    tmp = kept.with_suffix(".tmp")
    if point == "cleanup-after":
        assert not kept.exists()
        kept.write_bytes(b"mine")
    elif point == "link-after":
        assert tmp.samefile(kept)
    elif point == "record":
        assert kept.is_file()
        tmp.write_bytes(b"mine")
    else:
        assert tmp.is_file()
        kept.write_bytes(b"mine")
    monkeypatch.setattr(database, "read", lambda s: pa.table({"id": [1, 2]}))
    # Nothing received the read whose copy was interrupted, so it is made again.
    jobs.run(tmp_path, path, resume=True)
    remaining = list(kept.parent.iterdir())
    if point == "link-after":
        assert remaining == []
    else:
        assert remaining == [tmp if point == "record" else kept]
        assert remaining[0].read_bytes() == b"mine"


def test_reorder_targets_and_checks(tmp_path):
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    path = tmp_path / "daily.yaml"
    doc = "collect: {src: a.csv}\nserve:\n"
    first = "  db.one: {from: src, mode: append, check: {min_rows: 1}}\n"
    second = "  db.two: {from: src, mode: append, check: {min_rows: 9}}\n"
    third = "  db.three: {from: src, mode: append, check: {min_rows: 1}}\n"
    path.write_text(doc + first + second + third)
    with pytest.raises(ValueError, match="Expected at least 9 rows, found 2"):
        jobs.run(tmp_path, path, "once")
    path.write_text(doc + third + first + second.replace("9", "1"))
    history = jobs.logs(tmp_path, "daily", "once")
    assert history["resume"]["available"]
    path.write_text(
        path.read_text().replace(
            "db.one: {from: src, mode: append", "db.one: {from: src, mode: overwrite"
        )
    )
    with pytest.raises(ValueError, match="upstream_changed"):
        jobs.run(tmp_path, path, resume=True)
    path.write_text(doc + third + first + second.replace("9", "1"))
    result = jobs.run(tmp_path, path, resume=True)
    assert result["steps"]["publish"]["status"] == "skipped"
    assert result["steps"]["publish_2"]["status"] == "skipped"
    assert result["steps"]["publish_3"]["status"] == "done"
    for name in ("one", "two", "three"):
        assert storage.catalog(tmp_path).load_table("db." + name).scan().count() == 2


def test_minimum_history(tmp_path, monkeypatch):
    from icebrewer import server

    path = failed(tmp_path, monkeypatch)
    detail = jobs.logs(tmp_path, "daily", "first")
    assert detail["steps"]["verify"]["error"] == "Expected at least 3 rows, found 2"
    assert server.request(path, "past", {"run_id": "first"}) == detail


@pytest.mark.parametrize(
    "text",
    [
        "Expected at least 5 rows, found 2 private",
        "private Expected at least 5 rows, found 2",
        "Expected at least private rows, found 2",
    ],
)
def test_safe_count_message_rejects_other_text(text):
    assert jobs.safe_error(text) == "Expected at least"
