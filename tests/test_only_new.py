import sys
from pathlib import Path

import pytest

from previews import previewed

from icebrewer import engine, pipeline, preview, storage


def graph(pattern="*.csv", only=True, targets=("orders",), mode="append"):
    loads = "".join(
        f"  sales.{name}: {{from: paid, mode: {mode}}}\n" for name in targets
    )
    return pipeline.compile_graph(
        pipeline.parse(f"""
collect:
  orders:
    path: '{pattern}'
    only_new: {str(only).lower()}
transform:
  paid:
    from: orders
    sql: SELECT * FROM orders WHERE amount > 0
serve:
{loads}
""")
    )


def put(root, name="a.csv", key=1):
    (root / name).write_text(f"id,amount\n{key},10\n")


def table(root, name="orders"):
    return storage.catalog(root).load_table("sales." + name)


def ids(root, name="orders"):
    return sorted(table(root, name).scan().to_arrow()["id"].to_pylist())


def test_glob(tmp_path):
    put(tmp_path, "b.csv", 2)
    put(tmp_path)
    doc = graph(only=False)
    result = engine.execute(doc, tmp_path)
    assert [r["id"] for r in result["steps"]["orders"]["preview"]] == [1, 2]
    engine.execute(doc, tmp_path)
    assert ids(tmp_path) == [1, 1, 2, 2]
    (tmp_path / "b.csv").write_text("id,cost\n2,20\n")
    with pytest.raises(ValueError, match="b.csv.*Columns"):
        engine.execute(doc, tmp_path)


def test_incremental(tmp_path):
    doc = graph()
    put(tmp_path)
    before = preview.verify(doc, tmp_path, tmp_path)
    assert before["targets"]["sales.orders"]["files"] == {
        "orders": [str(tmp_path / "a.csv")]
    }
    assert not (tmp_path / ".icebrewer").exists()
    engine.execute(doc, tmp_path, "first")
    first = table(tmp_path).current_snapshot().snapshot_id
    assert (
        engine.execute(doc, tmp_path)["steps"]["publish"]["outcome"] == "no_new_files"
    )
    assert len(table(tmp_path).snapshots()) == 1
    put(tmp_path, "b.csv", 2)
    result = preview.verify(doc, tmp_path, tmp_path)
    assert result["targets"]["sales.orders"]["incoming"] == 1
    assert result["targets"]["sales.orders"]["after"] == 2
    engine.execute(doc, tmp_path, "second")
    assert ids(tmp_path) == [1, 2]
    storage.rollback(storage.catalog(tmp_path), "sales.orders", first)
    engine.execute(doc, tmp_path, "second")
    assert ids(tmp_path) == [1]
    engine.execute(doc, tmp_path)
    assert ids(tmp_path) == [1, 2]
    (tmp_path / "a.csv").unlink()
    engine.execute(doc, tmp_path)
    put(tmp_path, key=3)
    with pytest.raises(ValueError, match="changed.*a.csv"):
        engine.execute(doc, tmp_path)


def test_overwrite():
    with pytest.raises(ValueError, match="only_new"):
        graph(mode="overwrite")


def test_partial(tmp_path, monkeypatch):
    doc = graph(targets=("orders", "copy"))
    put(tmp_path)
    publish = storage.publish

    def fail(table, *args):
        if table.name()[-1] == "copy":
            raise ValueError("stopped")
        publish(table, *args)

    with monkeypatch.context() as m:
        m.setattr(storage, "publish", fail)
        with pytest.raises(ValueError, match="stopped"):
            engine.execute(doc, tmp_path)
    put(tmp_path, "b.csv", 2)
    result = preview.verify(doc, tmp_path, tmp_path)
    assert [t["incoming"] for t in result["targets"].values()] == [1, 2]
    engine.execute(doc, tmp_path)
    assert ids(tmp_path) == ids(tmp_path, "copy") == [1, 2]


def test_large_inventory_and_expiry(tmp_path):
    from icebrewer.files import PROPERTY

    for i in range(3000):
        put(tmp_path, f"orders-{i:04}.csv", i)
    doc = graph()
    engine.execute(doc, tmp_path)
    first = table(tmp_path).current_snapshot()
    assert len(first.summary.get(PROPERTY)) < 512
    assert ids(tmp_path) == list(range(3000))
    put(tmp_path, key=3000)
    engine.execute(doc, tmp_path)
    target = table(tmp_path)
    target.maintenance.expire_snapshots().by_id(first.snapshot_id).commit()
    assert table(tmp_path).snapshot_by_id(first.snapshot_id) is None
    engine.execute(doc, tmp_path)
    assert ids(tmp_path) == list(range(3001))
    ref = table(tmp_path).current_snapshot().summary.get(PROPERTY)
    import urllib.parse

    Path(urllib.parse.urlparse(ref.split(" ", 1)[1]).path).write_bytes(b"{}")
    with pytest.raises(ValueError, match="checksum"):
        engine.execute(doc, tmp_path)


def test_changed_during_read(tmp_path, monkeypatch):
    put(tmp_path)
    read = engine.read_file

    def changing(path):
        result = read(path)
        with path.open("a") as out:
            out.write("2,10\n")
        return result

    with monkeypatch.context() as m:
        m.setattr(engine, "read_file", changing)
        with pytest.raises(ValueError, match="changed"):
            engine.execute(graph(), tmp_path)
    engine.execute(graph(), tmp_path)
    assert ids(tmp_path) == [1, 2]


def test_no_matches_and_sample(tmp_path):
    doc = graph()
    engine.execute(doc, tmp_path)
    assert not storage.catalog(tmp_path).table_exists("sales.orders")
    for key in range(3):
        put(tmp_path, f"{key}.csv", key)
    report = preview.verify(doc, tmp_path, tmp_path, sample=1)
    assert report["targets"]["sales.orders"]["incoming"] == 1
    assert report["partial"]
    assert len(report["targets"]["sales.orders"]["files"]["orders"]) == 3


def test_concurrent(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    doc = graph()
    put(tmp_path)
    engine.execute(doc, tmp_path)
    put(tmp_path, "b.csv", 2)
    barrier = Barrier(2)
    publish = storage.publish

    def race(*args):
        barrier.wait(timeout=60)
        publish(*args)

    monkeypatch.setattr(storage, "publish", race)
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(engine.execute, doc, tmp_path) for _ in range(2)]
    errors = [f.exception() for f in futures if f.exception()]
    assert len(errors) == 1 and "conflict" in str(errors[0])
    assert ids(tmp_path) == [1, 2]
    engine.execute(doc, tmp_path)
    assert len(table(tmp_path).snapshots()) == 2


@pytest.mark.parametrize("when", ["before", "after"])
def test_sigkill(tmp_path, when):
    import json
    import signal
    import subprocess
    import sys

    put(tmp_path)
    doc = graph(targets=("orders", "copy"))
    code = """
import sys,signal,os,json
from pathlib import Path
from threading import Lock
from icebrewer import engine,storage
publish=storage.publish
first=Lock()
def crash(*args):
    # Either target may win. Stop the other until the signal is delivered.
    with first:
        if sys.argv[1]=="after":
            publish(*args)
        os.kill(os.getpid(),signal.SIGKILL)
storage.publish=crash
engine.execute(json.loads(sys.argv[2]),Path(sys.argv[3]))
"""
    result = subprocess.run(
        [sys.executable, "-c", code, when, json.dumps(doc), str(tmp_path)],
        timeout=30,
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    cat = storage.catalog(tmp_path)
    targets = ("orders", "copy")
    # The losing worker may not even have created its table yet.
    snapshots = sum(
        len(table(tmp_path, name).snapshots())
        for name in targets
        if cat.table_exists("sales." + name)
    )
    assert snapshots == int(when == "after")
    engine.execute(doc, tmp_path)
    for name in targets:
        assert ids(tmp_path, name) == [1]
        assert len(table(tmp_path, name).snapshots()) == 1


def test_later_column_drift(tmp_path):
    put(tmp_path)
    doc = graph()
    engine.execute(doc, tmp_path)
    (tmp_path / "b.csv").write_text("id,amount,note\n2,10,new\n")
    with pytest.raises(ValueError, match="b.csv.*Columns differ"):
        engine.execute(doc, tmp_path)
    assert ids(tmp_path) == [1]


def test_multiple_sources(tmp_path):
    doc = pipeline.compile_graph(
        pipeline.parse("""
collect:
  a: {path: 'a*.csv', only_new: true}
  b: {path: 'b*.csv', only_new: true}
transform:
  all_orders:
    from: [a,b]
    sql: SELECT * FROM a UNION ALL SELECT * FROM b
serve:
  sales.orders: {from: all_orders, mode: append}
""")
    )
    put(tmp_path)
    put(tmp_path, "b.csv", 2)
    engine.execute(doc, tmp_path)
    (tmp_path / "a.csv").unlink()
    put(tmp_path, "b2.csv", 3)
    engine.execute(doc, tmp_path)
    assert ids(tmp_path) == [1, 2, 3]


def test_editor_and_job(tmp_path):
    from icebrewer import jobs, server

    put(tmp_path)
    path = tmp_path / "orders.yaml"
    text = "collect:\n  orders: {path: '*.csv', only_new: true}\nserve:\n  sales.orders: {from: orders, mode: append}\n"
    path.write_text(text)
    payload = server.request(path, "open", {}, tmp_path)
    assert payload["steps"]["orders"]["only_new"] is True
    assert (
        previewed(path, payload, tmp_path)["targets"]["sales.orders"][
            "incoming"
        ]
        == 1
    )
    server.request(path, "save", payload, tmp_path)
    assert path.read_text() == text
    jobs.run(tmp_path, "orders")
    assert jobs.run(tmp_path, "orders")["steps"]["publish"]["outcome"] == "no_new_files"
    assert ids(tmp_path) == [1]


def test_failed_check_does_not_consume(tmp_path):
    put(tmp_path)
    doc = graph()
    doc["steps"]["check"] = dict(type="check", inputs=["paid"], min_rows=2)
    doc["steps"]["publish"]["inputs"] = ["check"]
    with pytest.raises(ValueError, match="at least"):
        engine.execute(doc, tmp_path)
    assert not storage.catalog(tmp_path).table_exists("sales.orders")
    put(tmp_path, "b.csv", 2)
    engine.execute(doc, tmp_path)
    assert ids(tmp_path) == [1, 2]


def test_concurrent_commit_during_read(tmp_path, monkeypatch):
    put(tmp_path)
    doc = graph()
    engine.execute(doc, tmp_path)
    put(tmp_path, "b.csv", 2)
    original = engine.read_file

    def race(path, **options):
        with monkeypatch.context() as inner:
            inner.setattr(engine, "read_file", original)
            engine.execute(doc, tmp_path)
        return original(path, **options)

    monkeypatch.setattr(engine, "read_file", race)
    with pytest.raises(ValueError, match="conflict"):
        engine.execute(doc, tmp_path)
    assert ids(tmp_path) == [1, 2]


def test_divergent_batches_with_checks_and_history(tmp_path):
    from icebrewer import jobs

    put(tmp_path)
    engine.execute(graph(), tmp_path)
    put(tmp_path, "b.csv", 2)
    path = tmp_path / "incoming.yaml"
    path.write_text("""
collect:
  orders: {path: '*.csv', only_new: true}
transform:
  paid: {from: orders, sql: SELECT * FROM orders}
serve:
  sales.orders: {from: paid, mode: append, check: {unique: id}}
  sales.copy: {from: paid, mode: append, check: {range: {amount: [0, 20]}}}
""")
    jobs.apply(tmp_path, path)
    report = preview.run(tmp_path, "incoming", None)
    assert report["ok"], report["errors"]
    assert [t["incoming"] for t in report["targets"].values()] == [1, 2]
    run = jobs.run(tmp_path, "incoming")
    history = jobs.logs(tmp_path, "incoming", run["run_id"])["steps"]
    assert set(history) == set(run["steps"])
    assert history["orders_batch"]["account"]["output"] == 2
    assert history["publish"]["file_counts"] == {"orders": 1}
    assert "b.csv" not in str(history)
    again = jobs.run(tmp_path, "incoming")
    logged = jobs.logs(tmp_path, "incoming", again["run_id"])
    assert logged["steps"]["publish"]["outcome"] == "no_new_files"


@pytest.mark.parametrize("renamed", ["folder", "file"])
def test_a_change_of_case_alone_is_the_same_file(tmp_path, renamed):
    (tmp_path / "Data").mkdir()
    put(tmp_path / "Data")
    insensitive = (tmp_path / "data").exists()
    if insensitive and sys.platform != "darwin":
        pytest.skip("Only macOS is asked whether two spellings are one file")
    doc = graph("*/*.csv")
    engine.execute(doc, tmp_path)
    if renamed == "folder":
        (tmp_path / "Data").rename(tmp_path / "data")
    else:
        (tmp_path / "Data/a.csv").rename(tmp_path / "Data/A.csv")
    engine.execute(doc, tmp_path)
    # Where case tells names apart, the new name is another file.
    assert ids(tmp_path) == ([1] if insensitive else [1, 1])
