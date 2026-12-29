import json
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

import pyarrow as pa
import pytest
from pyiceberg.expressions import And, GreaterThanOrEqual, LessThanOrEqual, visitors
from pyiceberg.manifest import ManifestFile, PartitionFieldSummary
from pyiceberg.partitioning import PartitionField, PartitionSpec
from pyiceberg.schema import Schema
from pyiceberg.transforms import IdentityTransform
from pyiceberg.types import IntegerType, NestedField

from icebrewer import engine, pipeline, preview, storage

NAME = "shop.customers"
STEP = {"table": NAME, "mode": "upsert", "key": "id"}


def doc(tracked=False):
    return pipeline.compile_graph(
        pipeline.parse(f"""
collect:
  customers:
    path: '*.csv'
    only_new: {str(tracked).lower()}
serve:
  {NAME}:
    from: customers
    mode: upsert
    key: id
    check:
      unique: id
      min_rows: 2
""")
    )


def table(root):
    return storage.catalog(root).load_table(NAME)


def rows(root):
    return table(root).scan().to_arrow().sort_by("id").to_pylist()


def put(root, content, filename="a.csv"):
    (root / filename).write_text("id,points\n" + content)


def load(root, data, run="first", **extra):
    report = {}
    storage.load(
        storage.catalog(root),
        STEP | extra,
        data,
        run,
        {"customers": 123},
        lambda *_: None,
        report=report,
    )
    return report


def test_preview_account_and_rollback(tmp_path):
    graph = doc()
    put(tmp_path, "1,10\n2,20\n3,30\n")
    assert preview.verify(graph, tmp_path, tmp_path)["targets"][NAME]["inserted"] == 3
    assert not (tmp_path / ".icebrewer").exists()
    engine.execute(graph, tmp_path, "base")
    first = table(tmp_path).current_snapshot().snapshot_id
    put(tmp_path, "1,10\n2,25\n4,40\n")
    before = set(tmp_path.rglob("*"))
    report = preview.verify(graph, tmp_path, tmp_path)["targets"][NAME]
    assert report["after"] == 4 and report["current"] == 3
    assert report["changes"] == [
        {"before": {"id": 2, "points": 20}, "after": {"id": 2, "points": 25}},
        {"before": None, "after": {"id": 4, "points": 40}},
    ]
    assert set(tmp_path.rglob("*")) == before
    result = engine.execute(graph, tmp_path, "batch")["steps"]["publish"]
    for k in ("inserted", "updated", "unchanged"):
        assert result[k] == result["account"][k] == report["account"][k] == 1
    assert [r["points"] for r in rows(tmp_path)] == [10, 25, 30, 40]
    assert result["committed"] == 4
    assert engine.execute(graph, tmp_path, "noop")["steps"]["publish"]["unchanged"] == 3
    assert len(table(tmp_path).snapshots()) == 2
    storage.rollback(storage.catalog(tmp_path), NAME, first)
    for run in ("batch", "noop"):
        engine.execute(graph, tmp_path, run)
        assert len(rows(tmp_path)) == 3
    engine.execute(graph, tmp_path, "fresh")
    assert len(rows(tmp_path)) == 4


def test_only_new_noop_and_rollback(tmp_path):
    graph = doc(True)
    put(tmp_path, "1,10\n2,20\n")
    engine.execute(graph, tmp_path)
    first = table(tmp_path).current_snapshot().snapshot_id
    put(tmp_path, "1,10\n", "b.csv")
    engine.execute(graph, tmp_path, "noop")
    assert len(table(tmp_path).snapshots()) == 1
    assert (
        engine.execute(graph, tmp_path)["steps"]["publish"]["outcome"] == "no_new_files"
    )
    put(tmp_path, "2,22\n", "c.csv")
    engine.execute(graph, tmp_path)
    assert rows(tmp_path)[1]["points"] == 22
    storage.rollback(storage.catalog(tmp_path), NAME, first)
    assert preview.verify(graph, tmp_path, tmp_path)["targets"][NAME]["files"] == {
        "customers": [str(tmp_path / "c.csv")]
    }
    engine.execute(graph, tmp_path)
    assert rows(tmp_path)[1]["points"] == 22


def test_keys_and_schema(tmp_path):
    original = pa.table({"id": [1, 2], "points": [10, 20]})
    load(tmp_path, original)
    for data, message in [
        (pa.table({"id": [1, None], "points": [10, 20]}), "Null key.*column id"),
        (pa.table({"id": [5, 5], "points": [10, 20]}), "Duplicate key.*5"),
        (original.drop(["points"]), "missing.*points"),
        (original.append_column("extra", pa.array([0, 1])), "new.*extra"),
    ]:
        with pytest.raises(ValueError, match=message):
            load(tmp_path, data, "bad")
    table(tmp_path).append(original)
    with pytest.raises(ValueError, match="Duplicate key.*existing.*1"):
        load(tmp_path, original, "bad_target")


def test_nested_values_and_decimal(tmp_path):
    data = pa.table(
        {
            "id": [1, 2],
            "amount": pa.array([Decimal("1.20"), None], type=pa.decimal128(8, 2)),
            "details": [{"items": [float("nan"), None]}, {"items": None}],
        }
    )
    load(tmp_path, data)
    assert load(tmp_path, data, "same")["unchanged"] == 2
    assert len(table(tmp_path).snapshots()) == 1
    changed = data.set_column(
        1, "amount", pa.array([None, Decimal("2.00")], type=pa.decimal128(8, 2))
    )
    assert load(tmp_path, changed, "changed")["updated"] == 2
    assert json.loads(
        table(tmp_path).current_snapshot().summary["source-snapshots"]
    ) == {"customers": 123}


def test_partition_and_replace_by(tmp_path):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("shop")
    data = pa.table(
        {"doc": [1, 1, 2, 3], "piece": [1, 2, 1, 1], "text": ["a", "b", "c", "d"]}
    )
    target = cat.create_table(NAME, data.schema)
    target.update_spec().add_identity("doc").commit()
    for i in range(len(data)):
        target.append(data.slice(i, 1))
    paths = lambda: {t.file.file_path for t in table(tmp_path).scan().plan_files()}
    before = paths()
    changes = pa.table(
        {"doc": [1, 2, 2], "piece": [1, 1, 2], "text": ["new", "c", "e"]}
    )
    report = load(tmp_path, changes, key=["doc", "piece"], replace_by="doc")
    assert report == {"inserted": 1, "updated": 1, "deleted": 1, "unchanged": 1}
    assert len(paths() & before) >= 1
    assert len(table(tmp_path).snapshots()) == 5
    assert sorted(table(tmp_path).scan().to_arrow()["text"].to_pylist()) == [
        "c",
        "d",
        "e",
        "new",
    ]
    assert (
        load(tmp_path, changes, "noop", key=["doc", "piece"], replace_by="doc")[
            "unchanged"
        ]
        == 3
    )
    assert len(table(tmp_path).snapshots()) == 5


def test_failed_check_and_conflict(tmp_path, monkeypatch):
    graph = doc()
    put(tmp_path, "1,10\n2,20\n")
    engine.execute(graph, tmp_path)
    put(tmp_path, "1,11\n")
    graph["steps"]["verify"]["min_rows"] = 3
    with pytest.raises(ValueError, match="at least"):
        engine.execute(graph, tmp_path)
    assert rows(tmp_path)[0]["points"] == 10
    graph["steps"]["verify"]["min_rows"] = 2
    barrier = Barrier(2)
    publish = storage.publish

    def race(*args):
        barrier.wait(timeout=60)
        publish(*args)

    monkeypatch.setattr(storage, "publish", race)
    with ThreadPoolExecutor(2) as pool:
        futures = [
            pool.submit(engine.execute, graph, tmp_path, "same") for _ in range(2)
        ]
    errors = [f.exception() for f in futures if f.exception()]
    assert len(errors) == 1 and "conflict" in str(errors[0])
    assert rows(tmp_path)[0]["points"] == 11
    assert len(table(tmp_path).snapshots()) == 2


@pytest.mark.parametrize("after", [0, 1])
def test_kill(tmp_path, after):
    graph = doc(True)
    put(tmp_path, "1,10\n2,20\n")
    engine.execute(graph, tmp_path)
    put(tmp_path, "1,99\n3,30\n", "b.csv")
    code = """
import json,os,signal,sys
from pathlib import Path
from icebrewer import storage,engine
original=storage.publish
def kill(*args):
    if int(sys.argv[3]):
        original(*args)
    os.kill(os.getpid(),signal.SIGKILL)
storage.publish=kill
engine.execute(json.loads(sys.argv[1]),Path(sys.argv[2]),'retry')
"""
    p = subprocess.run(
        [sys.executable, "-c", code, json.dumps(graph), str(tmp_path), str(after)],
        timeout=30,
        check=False,
    )
    assert p.returncode == -signal.SIGKILL
    assert len(rows(tmp_path)) == 2 + after
    assert list(table(tmp_path).refs()) == ["main"]
    engine.execute(graph, tmp_path, "retry")
    assert [r["points"] for r in rows(tmp_path)] == [99, 20, 30]
    assert len(table(tmp_path).snapshots()) == 2


def test_noop_conflict(tmp_path):
    data = pa.table({"id": [1, 2], "points": [10, 20]})
    load(tmp_path, data)
    pending = []
    cat = storage.catalog(tmp_path)
    storage.load(cat, STEP, data, "late", {}, lambda *_: None, defer=pending.append)
    load(tmp_path, data, "other")
    with pytest.raises(ValueError, match="conflict"):
        pending[0]()
    assert len(table(tmp_path).snapshots()) == 1


def test_target_specific_manifests(tmp_path):
    graph = doc(True)
    graph["steps"]["copy"] = {
        **STEP,
        "type": "load",
        "table": "shop.copy",
        "inputs": ["customers"],
    }
    put(tmp_path, "1,10\n2,20\n")
    engine.execute(graph, tmp_path, "both")
    put(tmp_path, "1,15\n", "b.csv")
    engine.execute(doc(True), tmp_path, "one")
    report = preview.verify(graph, tmp_path, tmp_path)
    assert report["targets"][NAME]["status"] == "no_new_files"
    assert report["targets"]["shop.copy"]["updated"] == 1
    engine.execute(graph, tmp_path, "catchup")
    assert storage.catalog(tmp_path).load_table("shop.copy").scan().to_arrow().sort_by(
        "id"
    ).to_pylist() == rows(tmp_path)


def test_yaml_and_errors(tmp_path):
    text = """collect:
  customers: a.csv
serve:
  shop.customers:
    from: customers
    mode: upsert
    key: [region, id]
    replace_by: region
"""
    steps = pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]
    assert pipeline.render(text, steps) == text
    for broken in ["[]", "[id, id]", "id"]:
        with pytest.raises(ValueError, match="key"):
            pipeline.compile_graph(pipeline.parse(text.replace("[region, id]", broken)))
    with pytest.raises(ValueError, match="Null key.*column id"):
        load(tmp_path, pa.table({"id": [None]}))


def test_no_changes_in_other_files(tmp_path):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("shop")
    data = pa.table({"id": [1, 2, 3, 4], "points": [10, 20, 30, 40]})
    target = cat.create_table(NAME, data.schema)
    target.append(data.slice(0, 2))
    target.append(data.slice(2))
    files = {t.file.file_path for t in target.scan().plan_files()}
    changed = pa.table({"id": [1, 3, 5], "points": [11, 30, 50]})
    report = load(tmp_path, changed)
    assert report["updated"] == report["inserted"] == report["unchanged"] == 1
    assert (
        len(
            files.intersection(
                t.file.file_path for t in table(tmp_path).scan().plan_files()
            )
        )
        == 1
    )
    assert [r["points"] for r in rows(tmp_path)] == [11, 20, 30, 40, 50]


def test_notification_counts(tmp_path):
    graph = doc()
    put(tmp_path, "1,10\n2,20\n")
    engine.execute(graph, tmp_path)
    put(tmp_path, "1,10\n2,25\n3,30\n")
    published = []
    for run in ("merge", "merge", "noop"):
        engine.execute(graph, tmp_path, run, published_rows=published)
    assert published == [2]


def test_noop_manifest_survives_external_append(tmp_path):
    graph = doc(True)
    put(tmp_path, "1,10\n2,20\n")
    engine.execute(graph, tmp_path)
    put(tmp_path, "1,10\n", "b.csv")
    engine.execute(graph, tmp_path, "noop")
    table(tmp_path).append(pa.table({"id": [3], "points": [30]}))
    assert (
        preview.verify(graph, tmp_path, tmp_path)["targets"][NAME]["status"]
        == "no_new_files"
    )


def test_replace_by_delete_only_and_manifest_rollback(tmp_path):
    graph = doc(True)
    graph["steps"]["publish"].update(key=["id", "points"], replace_by="id")
    graph["steps"]["verify"]["unique"] = ["id", "points"]
    put(tmp_path, "1,10\n1,20\n2,30\n")
    engine.execute(graph, tmp_path)
    first = table(tmp_path).current_snapshot().snapshot_id
    put(tmp_path, "1,10\n", "b.csv")
    published = []
    result = engine.execute(graph, tmp_path, "replace", published_rows=published)
    assert published == [0]
    assert result["steps"]["publish"]["deleted"] == 1
    assert len(rows(tmp_path)) == 2
    storage.rollback(storage.catalog(tmp_path), NAME, first)
    engine.execute(graph, tmp_path, "replace")
    assert len(rows(tmp_path)) == 3
    assert preview.verify(graph, tmp_path, tmp_path)["targets"][NAME]["deleted"] == 1
    engine.execute(graph, tmp_path, "fresh")
    assert len(rows(tmp_path)) == 2


def test_wrong_staged_count_does_not_publish(tmp_path, monkeypatch):
    from icebrewer import upsert

    load(tmp_path, pa.table({"id": [1], "points": [10]}))
    original = upsert.Plan.stage

    def wrong(self, *args):
        self.write = pa.concat_tables([self.write, self.write])
        original(self, *args)

    monkeypatch.setattr(upsert.Plan, "stage", wrong)
    with pytest.raises(ValueError, match="Staged upsert"):
        load(tmp_path, pa.table({"id": [1], "points": [20]}), "broken")
    assert rows(tmp_path) == [{"id": 1, "points": 10}]


def test_a_manifest_is_judged_by_its_own_partitions():
    """An overwrite asks one filter about several manifests at once."""
    schema = Schema(NestedField(1, "d", IntegerType(), required=False))
    spec = PartitionSpec(PartitionField(1, 1000, IdentityTransform(), "d"))
    # The filter lets in day 1 only.
    judge = visitors.manifest_evaluator(
        spec, schema, And(GreaterThanOrEqual("d", 1), LessThanOrEqual("d", 1))
    )
    assert type(getattr(judge, "__self__", None)).__name__ == "_ManifestEvalVisitor", (
        "PyIceberg builds its manifest filter in another way now. See whether "
        "threads still share one, and change or remove own_copy in storage.py"
    )

    def manifest(day, partitions=list):
        bound = day.to_bytes(4, "little")
        summary = PartitionFieldSummary.from_args(
            contains_null=False, lower_bound=bound, upper_bound=bound
        )
        return ManifestFile.from_args(
            manifest_path=str(day),
            manifest_length=1,
            partition_spec_id=0,
            partitions=partitions([summary]),
        )

    between = []

    class Interrupted(list):
        # Another thread's question arrives while this manifest is being read.
        def __getitem__(self, position):
            found = super().__getitem__(position)
            if not between:
                between.append(judge(manifest(2)))
            return found

    asked = manifest(1, Interrupted)
    assert isinstance(asked.partitions, Interrupted)
    assert judge(asked) is True
    assert between == [False]
