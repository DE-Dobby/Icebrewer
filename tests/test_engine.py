import json
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from ruamel.yaml import YAML

from icebrewer import documents, storage
from icebrewer.engine import execute, transform
from icebrewer.pipeline import read_pipeline


@pytest.fixture
def pipeline(tmp_path):
    example = Path(__file__).parents[1] / "examples"
    (tmp_path / "orders.csv").write_bytes((example / "orders.csv").read_bytes())
    doc = read_pipeline(example / "orders.yaml")
    # Exercise append and its whole-table checks independently of the demo default.
    doc["steps"]["publish"].update(mode="append")
    del doc["steps"]["publish"]["key"]
    return doc


def table(root):
    return storage.catalog(root).load_table("sales.orders")


def test_publish(pipeline, tmp_path):
    execute(pipeline, tmp_path, "one")
    first = table(tmp_path).current_snapshot()
    assert first.summary.get("run-id") == "one"
    execute(pipeline, tmp_path, "one")
    assert table(tmp_path).current_snapshot() == first
    with pytest.raises(ValueError, match="Duplicate"):
        execute(pipeline, tmp_path, "two")
    assert table(tmp_path).current_snapshot() == first
    assert list(table(tmp_path).refs()) == ["main"]
    (tmp_path / "orders.csv").write_text("id,amount\n4,50\n")
    execute(pipeline, tmp_path, "two")
    assert len(table(tmp_path).scan().to_arrow()) == 3
    pipeline["steps"]["publish"]["mode"] = "overwrite"
    second = table(tmp_path).current_snapshot()
    with pytest.raises(ValueError, match="at least"):
        execute(pipeline, tmp_path)
    assert table(tmp_path).current_snapshot() == second
    pipeline["steps"]["verify"]["min_rows"] = 1
    execute(pipeline, tmp_path)
    assert len(table(tmp_path).scan().to_arrow()) == 1
    pipeline["steps"]["orders"] = dict(
        type="iceberg", table="sales.orders", snapshot=first.snapshot_id
    )
    pipeline["steps"]["publish"].update(table="sales.copy", mode="create")
    execute(pipeline, tmp_path)
    cat = storage.catalog(tmp_path)
    copied = cat.load_table("sales.copy").current_snapshot()
    assert json.loads(copied.summary.get("source-snapshots")) == {
        "orders": first.snapshot_id
    }
    storage.rollback(cat, "sales.orders", first.snapshot_id)
    assert table(tmp_path).current_snapshot() == first


def test_new_failed(pipeline, tmp_path):
    pipeline["steps"]["verify"]["min_rows"] = 10
    with pytest.raises(ValueError, match="at least"):
        execute(pipeline, tmp_path)
    assert not storage.catalog(tmp_path).table_exists("sales.orders")


def test_conflict(pipeline, tmp_path, monkeypatch):
    execute(pipeline, tmp_path)
    pipeline["steps"]["publish"]["mode"] = "overwrite"
    publish = storage.publish

    def race(*args):
        other = table(tmp_path)
        other.append(other.scan().to_arrow())
        publish(*args)

    monkeypatch.setattr(storage, "publish", race)
    with pytest.raises(ValueError, match="main .*moved"):
        execute(pipeline, tmp_path)
    assert len(table(tmp_path).scan().to_arrow()) == 4


def test_transform(tmp_path):
    (tmp_path / "a.json").write_text('[{"id":1},{"id":1},{"id":2}]')
    pq.write_table(pa.table({"id": [1, 2], "value": [5, 0]}), tmp_path / "b.parquet")
    steps = dict(
        a=dict(type="file", path="a.json"),
        b=dict(type="file", path="b.parquet"),
        d=dict(type="dedupe", inputs=["a"], key="id"),
        j=dict(type="join", inputs=["d", "b"], key="id"),
        f=dict(type="filter", inputs=["j"], condition="value > 0"),
        g=dict(
            type="aggregate", inputs=["f"], group_by="id", metrics="sum(value) as total"
        ),
    )
    assert execute(dict(steps=steps), tmp_path)["steps"]["g"]["preview"] == [
        dict(id=1, total=5)
    ]


@pytest.mark.parametrize(
    "dep,error",
    [("paid", "Cycle"), ("absent", "missing input"), ("orders", "unknown_field")],
)
def test_validate(pipeline, tmp_path, dep, error):
    pipeline["steps"]["paid"].update(
        inputs=[dep], query="select unknown_field from orders"
    )
    with pytest.raises(ValueError, match=error):
        execute(pipeline, tmp_path, validate=True)


@pytest.mark.parametrize("how", ["right", "full"])
def test_outer_keys(how):
    result = transform(
        dict(type="join", inputs=["a", "b"], how=how, key="id"),
        dict(
            a=pa.table({"id": pa.array([1], type=pa.int32())}),
            b=pa.table({"id": [2**40]}),
        ),
    )
    assert 2**40 in result["id"].to_pylist()


def test_duplicate_names(tmp_path):
    (tmp_path / "a.csv").write_text("id,id\n1,2\n")
    with pytest.raises(ValueError, match="Duplicate column"):
        execute(dict(steps=dict(a=dict(type="file", path="a.csv"))), tmp_path)


def test_json_fields(tmp_path):
    (tmp_path / "a.json").write_text('[{"id":1},{"id":2,"amount":3}]')
    rows = execute(dict(steps=dict(a=dict(type="file", path="a.json"))), tmp_path)
    assert rows["steps"]["a"]["preview"][1]["amount"] == 3


@pytest.mark.parametrize("keys", [[-0.0, 0.0], [None, 1], [float("nan"), float("nan")]])
def test_bad_keys(keys, tmp_path, pipeline):
    pq.write_table(pa.table(dict(id=keys, amount=[1, 2])), tmp_path / "a.parquet")
    pipeline["steps"]["orders"]["path"] = "a.parquet"
    with pytest.raises(ValueError, match="key"):
        execute(pipeline, tmp_path)


def test_bad_check(pipeline, tmp_path):
    pipeline["steps"]["verify"]["unique"] = False
    with pytest.raises(ValueError, match="unique"):
        execute(pipeline, tmp_path)


def test_validate_append(pipeline, tmp_path):
    execute(pipeline, tmp_path)
    pipeline["steps"]["paid"]["query"] = (
        "select cast(id as varchar) id, amount from orders"
    )
    with pytest.raises(ValueError, match="schema|[Mm]ismatch"):
        execute(pipeline, tmp_path, validate=True)


def test_unpinned_empty(pipeline, tmp_path):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("sales")
    cat.create_table("sales.empty", pa.schema([("id", pa.int64())]))
    doc = dict(steps=dict(a=dict(type="iceberg", table="sales.empty")))
    assert execute(doc, tmp_path)["steps"]["a"]["rows"] == 0


def test_bad_pin(pipeline, tmp_path):
    execute(pipeline, tmp_path)
    with pytest.raises(ValueError, match="snapshot"):
        execute(
            dict(steps=dict(a=dict(type="iceberg", table="sales.orders", snapshot=0))),
            tmp_path,
        )


def test_publish_independent_of_failed_check(pipeline, tmp_path):
    steps = pipeline["steps"]
    steps["bad"] = dict(type="check", inputs=["paid"], min_rows=99)
    steps["second"] = dict(steps["publish"], inputs=["bad"], table="sales.second")
    with pytest.raises(ValueError, match="at least"):
        execute(pipeline, tmp_path)
    assert table(tmp_path).scan().count() == 2


def test_aba(pipeline, tmp_path, monkeypatch):
    execute(pipeline, tmp_path)
    pipeline["steps"]["publish"]["mode"] = "overwrite"
    publish = storage.publish

    def race(*args):
        other = table(tmp_path)
        base = other.current_snapshot().snapshot_id
        other.append(other.scan().to_arrow(), snapshot_properties={"run-id": "same"})
        storage.rollback(other.catalog, "sales.orders", base)
        publish(*args)

    monkeypatch.setattr(storage, "publish", race)
    with pytest.raises(ValueError, match="conflict"):
        execute(pipeline, tmp_path, "same")


@pytest.mark.parametrize("after", [False, True])
def test_kill(pipeline, tmp_path, after):
    execute(pipeline, tmp_path, "base")
    (tmp_path / "orders.csv").write_text("id,amount\n4,1\n")
    code = """
import os, signal, sys, json
from pathlib import Path
from icebrewer import storage, engine
publish=storage.publish
def crash(*args):
    if int(sys.argv[3]):
        publish(*args)
    os.kill(os.getpid(),signal.SIGKILL)
storage.publish=crash
engine.execute(json.loads(sys.argv[1]),Path(sys.argv[2]),"retry")
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            code,
            json.dumps(pipeline),
            str(tmp_path),
            str(int(after)),
        ],
        check=False,
        timeout=30,
    )
    assert result.returncode == -signal.SIGKILL
    target = table(tmp_path)
    assert len(target.scan().to_arrow()) == 2 + after
    assert list(target.refs()) == ["main"]
    assert len(target.snapshots()) == 1 + after
    execute(pipeline, tmp_path, "retry")
    assert len(table(tmp_path).scan().to_arrow()) == 3


def test_concurrent(pipeline, tmp_path, monkeypatch):
    execute(pipeline, tmp_path)
    (tmp_path / "orders.csv").write_text("id,amount\n4,1\n")
    barrier = Barrier(2)
    publish = storage.publish

    def race(*args):
        barrier.wait(timeout=60)
        publish(*args)

    monkeypatch.setattr(storage, "publish", race)
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(execute, pipeline, tmp_path, "same") for _ in range(2)]
    errors = [f.exception() for f in futures if f.exception()]
    assert len(errors) == 1 and "conflict" in str(errors[0])
    assert len(table(tmp_path).scan().to_arrow()) == 3


@pytest.mark.parametrize("a,b", [([2**53 + 1], [float(2**53)]), ([1], ["01"])])
def test_join_lossy_coercion(a, b):
    with pytest.raises(ValueError, match="join key"):
        transform(
            dict(type="join", inputs=["a", "b"], key="id"),
            dict(a=pa.table(dict(id=a)), b=pa.table(dict(id=b))),
        )


@pytest.mark.parametrize(
    "doc",
    [
        "",
        "steps: {orders: null}",
        "steps: {orders: {}}",
        "steps: {orders: {type: []}}",
        "steps: {orders: {type: filter, inputs: [[]]}}",
    ],
)
def test_bad_yaml(doc, tmp_path):
    with pytest.raises(ValueError, match="steps|orders"):
        execute(YAML(typ="safe").load(doc), tmp_path)


@pytest.mark.parametrize(
    "query",
    [
        "drop table orders",
        "select * from orders;select 1",
        "insert into orders select * from orders",
    ],
)
def test_sql_statements(query, tmp_path, pipeline):
    pipeline["steps"]["paid"]["query"] = query
    with pytest.raises(ValueError, match="paid"):
        execute(pipeline, tmp_path)
    assert not storage.catalog(tmp_path).table_exists("sales.orders")


def test_run_id(pipeline, tmp_path):
    with pytest.raises(ValueError, match="run id"):
        execute(pipeline, tmp_path, "")


def test_partitioned_decimal_timestamp(tmp_path):
    from datetime import datetime, timezone
    from decimal import Decimal

    cat = storage.catalog(tmp_path)
    cat.create_namespace("sales")
    orders = pa.table(
        dict(
            id=[1, 2],
            amount=pa.array([Decimal("1.10"), None], type=pa.decimal128(12, 2)),
            ts=[datetime(2025, 1, 1, tzinfo=timezone.utc), None],
        )
    )
    target = cat.create_table("sales.orders", orders.schema)
    target.update_spec().add_identity("id").commit()
    load = dict(table="sales.orders", mode="append")

    def check(result, planning):
        assert len(result) == 2

    storage.load(cat, load, orders, "one", {}, check)
    first = table(tmp_path).current_snapshot()
    load["mode"] = "overwrite"
    storage.load(cat, load, orders.select(["ts", "id", "amount"]), "two", {}, check)
    assert (
        table(tmp_path).scan().to_arrow().sort_by("id").to_pylist()
        == orders.to_pylist()
    )
    storage.rollback(cat, "sales.orders", first.snapshot_id)
    storage.load(cat, load, orders, "two", {}, check)
    assert table(tmp_path).current_snapshot() == first


def test_empty_overwrite(tmp_path, pipeline):
    execute(pipeline, tmp_path)
    pipeline["steps"]["paid"]["query"] = "select * from orders where false"
    pipeline["steps"]["verify"]["min_rows"] = 0
    pipeline["steps"]["publish"]["mode"] = "overwrite"
    execute(pipeline, tmp_path, "empty")
    snap = table(tmp_path).current_snapshot()
    assert snap.summary.get("run-id") == "empty"
    assert len(table(tmp_path).scan().to_arrow()) == 0
    execute(pipeline, tmp_path, "empty")
    assert table(tmp_path).current_snapshot() == snap


def test_rollback_conflict(tmp_path, pipeline, monkeypatch):
    execute(pipeline, tmp_path)
    first = table(tmp_path).current_snapshot().snapshot_id
    pipeline["steps"]["publish"]["mode"] = "overwrite"
    execute(pipeline, tmp_path)
    cat = storage.catalog(tmp_path)
    commit = cat.commit_table

    def race(*args, **kwargs):
        other = table(tmp_path)
        other.append(other.scan().to_arrow())
        return commit(*args, **kwargs)

    monkeypatch.setattr(cat, "commit_table", race)
    with pytest.raises(ValueError, match="conflict"):
        storage.rollback(cat, "sales.orders", first)
    assert len(table(tmp_path).scan().to_arrow()) == 4


def test_schema_race(pipeline, tmp_path, monkeypatch):
    execute(pipeline, tmp_path)
    pipeline["steps"]["publish"]["mode"] = "overwrite"
    publish = storage.publish

    def race(*args):
        table(tmp_path).update_schema().delete_column("id").commit()
        publish(*args)

    monkeypatch.setattr(storage, "publish", race)
    with pytest.raises(ValueError, match="conflict"):
        execute(pipeline, tmp_path)


@pytest.mark.parametrize("action", ["publish", "rollback"])
def test_retention(pipeline, tmp_path, action):
    execute(pipeline, tmp_path)
    first = table(tmp_path).current_snapshot().snapshot_id
    pipeline["steps"]["publish"]["mode"] = "overwrite"
    execute(pipeline, tmp_path)
    target = table(tmp_path)
    target.manage_snapshots().create_branch(
        target.current_snapshot().snapshot_id, "main", min_snapshots_to_keep=5
    ).commit()
    assert target.refs()["main"].min_snapshots_to_keep == 5
    if action == "publish":
        execute(pipeline, tmp_path)
    else:
        storage.rollback(target.catalog, "sales.orders", first)
    assert table(tmp_path).refs()["main"].min_snapshots_to_keep == 5


def test_concurrent_processes(pipeline, tmp_path):
    execute(pipeline, tmp_path)
    (tmp_path / "orders.csv").write_text("id,amount\n4,1\n")
    code = """
import time,sys,json
from pathlib import Path
from icebrewer import storage,engine
root=Path(sys.argv[2])
publish=storage.publish
def race(*args):
    (root/sys.argv[3]).touch()
    limit=time.monotonic()+90
    while not (root/sys.argv[4]).exists():
        if time.monotonic()>limit:
            raise TimeoutError("second writer did not reach publish")
        time.sleep(.01)
    publish(*args)
storage.publish=race
try:
    engine.execute(json.loads(sys.argv[1]),root,"same")
except ValueError as e:
    if "conflict" not in str(e):
        raise
    sys.exit(2)
"""
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", code, json.dumps(pipeline), str(tmp_path), a, b]
        )
        for a, b in [("one", "two"), ("two", "one")]
    ]
    assert sorted(w.wait(timeout=180) for w in writers) == [0, 2]
    execute(pipeline, tmp_path, "same")
    assert len(table(tmp_path).scan().to_arrow()) == 3


@pytest.mark.parametrize("planning", [True, False])
def test_nanosecond_precision(tmp_path, pipeline, planning, monkeypatch):
    monkeypatch.setenv("PYICEBERG_DOWNCAST_NS_TIMESTAMP_TO_US_ON_WRITE", "false")
    orders = pa.table(
        {
            "id": [1, 2],
            "amount": [1, 2],
            "ts": pa.array([1001, 2002], type=pa.timestamp("ns")),
        }
    )
    pq.write_table(orders, tmp_path / "orders.parquet")
    pipeline["steps"]["orders"]["path"] = "orders.parquet"
    with pytest.raises(ValueError, match="ts.*finer than a microsecond"):
        execute(pipeline, tmp_path, validate=planning)


def test_duplicate_json_column(tmp_path):
    (tmp_path / "a.json").write_text('[{"id":1,"id":2}]')
    with pytest.raises(ValueError, match="Duplicate column"):
        execute({"steps": {"a": {"type": "file", "path": "a.json"}}}, tmp_path)


def test_unknown_check_option(tmp_path, pipeline):
    check = pipeline["steps"]["verify"]
    check["unqiue"] = check.pop("unique")
    with pytest.raises(ValueError, match="unqiue"):
        execute(pipeline, tmp_path)


def test_join_duplicate_output(tmp_path, pipeline):
    pipeline["steps"]["paid"] = dict(type="join", inputs=["orders", "orders"], key="id")
    rows = execute(pipeline, tmp_path)["steps"]["paid"]["preview"]
    assert rows[0]["orders_amount"] == rows[0]["amount"]


def test_preview_nanoseconds(tmp_path):
    pq.write_table(
        pa.table({"ts": pa.array([1234], type=pa.timestamp("ns"))}),
        tmp_path / "a.parquet",
    )
    result = execute({"steps": {"a": {"type": "file", "path": "a.parquet"}}}, tmp_path)
    assert str(result["steps"]["a"]["preview"][0]["ts"]).endswith("000001234")


def test_default_root_tracks_working_directory(tmp_path, monkeypatch):
    from icebrewer import engine

    monkeypatch.chdir(tmp_path)

    def catalog(root):
        assert root == tmp_path

    monkeypatch.setattr(storage, "catalog", catalog)
    (tmp_path / "a.csv").write_text("id\n1\n")
    assert (
        engine.execute({"steps": {"a": {"type": "file", "path": "a.csv"}}})["steps"][
            "a"
        ]["rows"]
        == 1
    )


def test_memory_failure_before_publish(pipeline, tmp_path, monkeypatch):
    execute(pipeline, tmp_path)
    original = table(tmp_path)
    before = original.scan().to_arrow()
    pipeline["steps"]["publish"]["mode"] = "overwrite"
    (tmp_path / "orders.csv").write_text("id,amount\n7,23\n8,25\n")

    def fail(*args):
        raise MemoryError("allocation failed")

    monkeypatch.setattr(storage, "publish", fail)
    with pytest.raises(ValueError, match="allocation failed"):
        execute(pipeline, tmp_path)
    current = table(tmp_path)
    assert current.current_snapshot() == original.current_snapshot()
    assert current.scan().to_arrow().equals(before)


def test_a_column_may_have_the_name_the_filter_uses():
    data = pa.table({"__icebrewer_match": [1, 2], "__icebrewer_match_": [3, 4]})
    step = {"type": "filter", "condition": "__icebrewer_match > 1", "inputs": ["a"]}
    assert transform(step, {"a": data}).to_pylist() == [data.to_pylist()[1]]


EMPTY = pa.table(
    {"g": ["a", "a", "b"], "x": pa.nulls(3), "y": pa.nulls(3), "n": [1, 2, 3]}
)


@pytest.mark.parametrize(
    "value",
    [
        "sum(x)",
        "avg(x)",
        "median(x)",
        "stddev(x)",
        "sum(DISTINCT x)",
        "approx_percentile_cont(x, 0.5)",
        "sum(x) / count(*)",
        "sum(CASE WHEN n > 1 THEN x END)",
    ],
)
def test_an_aggregate_over_an_empty_column_is_null(value):
    step = {"type": "aggregate", "group_by": "g", "metrics": value + " AS r"}
    result = transform(dict(step, inputs=["a"]), {"a": EMPTY})
    assert result["r"].to_pylist() == [None, None]


@pytest.mark.parametrize(
    "value",
    [
        "trunc(x)",
        "x || y",
        "date_trunc('day', x)",
        "date_part('year', x)",
        "concat(date_part('year', x), upper(y))",
    ],
)
def test_an_expression_over_an_empty_column_runs(value):
    step = {"type": "sql", "query": f"SELECT {value} AS r FROM a"}
    result = transform(dict(step, inputs=["a"]), {"a": EMPTY})
    assert len(result) == 3
    tidy = {"type": "tidy", "columns": {"r": {"sql": value}}}
    assert len(transform(dict(tidy, inputs=["a"]), {"a": EMPTY})) == 3


def test_an_empty_true_or_false_column_filters_every_row():
    step = {"type": "filter", "condition": "x", "inputs": ["a"]}
    assert len(transform(step, {"a": EMPTY})) == 0


@pytest.mark.parametrize(
    "query,message",
    [
        ("SELECT sum(nope), x FROM a", "No field named nope"),
        ("SELECT x, upper(n) + 1 FROM a", "(?i)coerc|cannot|type"),
    ],
)
def test_a_mistake_beside_an_empty_column_keeps_its_message(query, message):
    with pytest.raises(ValueError, match=message):
        transform({"type": "sql", "query": query, "inputs": ["a"]}, {"a": EMPTY})


def test_a_date_of_an_empty_column_plus_an_interval_stays_empty():
    step = {"type": "sql", "query": "SELECT x + INTERVAL '1 day' AS r FROM a"}
    result = transform(dict(step, inputs=["a"]), {"a": EMPTY})
    assert result["r"].to_pylist() == [None] * 3
    assert result.schema.field("r").type != pa.month_day_nano_interval()


@pytest.mark.parametrize(
    "step",
    [
        {"type": "filter", "condition": "u <> 'q'"},
        {"type": "dedupe", "key": ["u"], "keep": {"latest": "id"}},
        {"type": "split", "split": 100, "overlap": 0},
    ],
)
def test_text_made_by_sql_goes_through_later_steps(step):
    query = (
        "SELECT id, upper(t) u, CAST(id AS VARCHAR) document_id, t AS text, "
        "make_array(t) l FROM a"
    )
    data = pa.table({"id": [1, 2], "t": ["x", "y"]})
    made = transform({"type": "sql", "query": query, "inputs": ["a"]}, {"a": data})
    if step["type"] == "split":
        result = documents.split(made, step)
    else:
        result = transform(dict(step, inputs=["b"]), {"b": made})
    assert result["u"].to_pylist() == ["X", "Y"]
