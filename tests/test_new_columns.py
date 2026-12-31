"""new_columns: add. Each test compares the rows of the table, not the message."""

import json
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from threading import Barrier

import pyarrow as pa
import pyarrow.parquet as parquet
import pytest

from icebrewer import (
    engine,
    i18n,
    jobs,
    notify,
    pipeline,
    preview,
    run_date,
    server,
    storage,
)

from test_table_step import rest  # noqa: F401  An in-process REST catalog.
from test_vectors import calls  # noqa: F401  A stand-in embedding model.

NAME = "shop.orders"
BEFORE = "id,amt\n1,10\n2,20\n"
AFTER = "id,amt,coupon\n2,25,W\n3,30,\n"
OLD = [{"id": 1, "amt": 10}, {"id": 2, "amt": 20}]


def job(mode="append", *, path="o.csv", source="", target="", add=True, check=""):
    lines = [
        "collect:",
        "  orders:",
        f"    path: '{path}'",
        *("    " + line for line in source.splitlines()),
        "serve:",
        f"  {NAME}:",
        "    from: orders",
        f"    mode: {mode}",
        *("    " + line for line in target.splitlines()),
    ]
    if add:
        lines.append("    new_columns: add")
    if check:
        lines.append(f"    check: {check}")
    return "\n".join(lines) + "\n"


def graph(*args, **kwargs):
    return pipeline.compile_graph(pipeline.parse(job(*args, **kwargs)))


def put(root, text, name="o.csv"):
    (root / name).write_text(text, encoding="utf-8")


def table(root, name=NAME):
    return storage.catalog(root).load_table(name)


def rows(root, name=NAME, order="id"):
    found = table(root, name).scan().to_arrow()
    return found.sort_by([(order, "ascending"), ("amt", "ascending")]).to_pylist()


def types(root, name=NAME):
    return {f.name: str(f.field_type) for f in table(root, name).schema().fields}


def empty(found, *names):
    return [dict(row, **dict.fromkeys(names)) for row in found]


def first(root, doc=None, text=BEFORE):
    put(root, text)
    engine.execute(doc or graph(), root)


def target(report):
    return next(v for v in report["steps"].values() if v.get("table") == NAME)


def verified(root, doc):
    report = preview.verify(doc, root, root)
    return report, report["targets"][NAME]


def refused(root, doc, match):
    """The preview and the run both refuse, and nothing changes."""
    before = table(root).metadata_location
    report, _ = verified(root, doc)
    assert not report["ok"] and match in report["errors"][0]
    with pytest.raises(ValueError, match=match):
        engine.execute(doc, root)
    assert table(root).metadata_location == before


EXPECTED = {
    "append": empty(OLD, "coupon")
    + [
        {"id": 2, "amt": 25, "coupon": "W"},
        {"id": 3, "amt": 30, "coupon": None},
    ],
    "overwrite": [
        {"id": 2, "amt": 25, "coupon": "W"},
        {"id": 3, "amt": 30, "coupon": None},
    ],
    "upsert": [
        {"id": 1, "amt": 10, "coupon": None},
        {"id": 2, "amt": 25, "coupon": "W"},
        {"id": 3, "amt": 30, "coupon": None},
    ],
}


@pytest.mark.parametrize(
    "mode,extra,left_empty",
    [("append", "", 2), ("overwrite", "", 0), ("upsert", "key: id", 1)],
)
def test_modes(tmp_path, mode, extra, left_empty):
    doc = graph(mode, target=extra)
    first(tmp_path, doc)
    put(tmp_path, AFTER)
    before = table(tmp_path).metadata_location
    report, told = verified(tmp_path, doc)
    assert report["ok"], report["errors"]
    assert told["new_columns"] == [{"name": "coupon", "type": "string"}]
    assert told["empty_rows"] == left_empty
    assert table(tmp_path).metadata_location == before
    out = target(engine.execute(doc, tmp_path, "second"))
    assert out["added_columns"] == ["coupon"]
    assert [w["kind"] for w in out["account"]["warnings"]] == ["addedColumns"]
    order = lambda r: (r["id"], r["amt"])
    assert rows(tmp_path) == sorted(EXPECTED[mode], key=order)
    current = table(tmp_path).current_snapshot()
    assert json.loads(current.summary["icebrewer.new-columns"]) == ["coupon"]
    assert list(table(tmp_path).refs()) == ["main"]
    # The same run again changes nothing.
    engine.execute(doc, tmp_path, "second")
    assert rows(tmp_path) == sorted(EXPECTED[mode], key=order)


def test_stop_is_the_default(tmp_path):
    for doc in (graph(add=False), graph(add=False, target="new_columns: stop")):
        root = tmp_path / str(len(list(tmp_path.iterdir())))
        root.mkdir()
        first(root, doc)
        put(root, AFTER)
        with pytest.raises(ValueError, match="Source columns differ"):
            engine.execute(doc, root)
        assert rows(root) == OLD
    with pytest.raises(ValueError, match="stop or add"):
        graph(add=False, target="new_columns: always")


def test_replace_date(tmp_path):
    doc = pipeline.compile_graph(
        pipeline.parse(
            "run_date: {days_ago: 1, timezone: UTC}\n"
            + job("replace_date", target="date_column: day")
        )
    )
    head = "id,amt,day\n"
    put(tmp_path, head + "1,10,2026-01-01\n")
    with run_date.bound(doc["run_date"], "2026-01-01"):
        engine.execute(doc, tmp_path)
    put(tmp_path, head + "2,20,2026-01-02\n")
    with run_date.bound(doc["run_date"], "2026-01-02"):
        engine.execute(doc, tmp_path)
    put(tmp_path, "id,amt,day,coupon\n3,30,2026-01-02,Z\n")
    report = preview.verify(doc, tmp_path, tmp_path, date="2026-01-02")
    told = report["targets"][NAME]
    assert report["ok"], report["errors"]
    assert (told["empty_rows"], told["after"]) == (1, 2)
    with run_date.bound(doc["run_date"], "2026-01-02"):
        engine.execute(doc, tmp_path)
    assert rows(tmp_path) == [
        {"id": 1, "amt": 10, "day": date(2026, 1, 1), "coupon": None},
        {"id": 3, "amt": 30, "day": date(2026, 1, 2), "coupon": "Z"},
    ]


@pytest.mark.parametrize(
    "text,match",
    [
        ("id,amount\n3,30\n", "column amount is new"),
        # A new column without a value still tells of a rename.
        ("id,amount\n3,\n", "column amount is new"),
        ("id,amt,AMT\n3,30,1\n", "almost the same name"),
        ("id,amt, amt \n3,30,1\n", "almost the same name"),
        ("id,amt,coupon,Coupon\n3,30,a,b\n", "almost the same name"),
        ("id,amt,coupon\n3,abc,a\n", "Column amt has text"),
    ],
)
@pytest.mark.parametrize("mode,extra", [("append", ""), ("upsert", "key: id")])
def test_brakes(tmp_path, text, match, mode, extra):
    doc = graph(mode, target=extra)
    first(tmp_path, doc)
    put(tmp_path, text)
    refused(tmp_path, doc, match)
    assert rows(tmp_path) == OLD


def test_skipped_column_is_no_rename(tmp_path):
    first(tmp_path)
    put(tmp_path, "id,amt,coupon\n3,30,a\n")
    doc = graph(target="skip: [amt]")
    report, _ = verified(tmp_path, doc)
    assert report["ok"], report["errors"]
    engine.execute(doc, tmp_path)
    assert rows(tmp_path, order="id")[-1] == {"id": 3, "amt": None, "coupon": "a"}


def test_failed_check_publishes_neither(tmp_path):
    first(tmp_path)
    put(tmp_path, AFTER)
    before = table(tmp_path).metadata_location
    with pytest.raises(ValueError, match="at least"):
        engine.execute(graph(check="{min_rows: 9}"), tmp_path)
    assert table(tmp_path).metadata_location == before
    with pytest.raises(ValueError):
        engine.execute(graph(check="{not_null: [coupon]}"), tmp_path)
    assert table(tmp_path).metadata_location == before
    assert rows(tmp_path) == OLD


@pytest.mark.parametrize("mode,extra", [("append", ""), ("upsert", "key: id")])
def test_a_column_without_a_value_waits(tmp_path, mode, extra):
    doc = graph(mode, target=extra)
    first(tmp_path, doc)
    put(tmp_path, "id,amt,coupon\n3,30,\n")
    report, told = verified(tmp_path, doc)
    assert report["ok"] and told["empty_columns"] == ["coupon"]
    assert "new_columns" not in told
    out = target(engine.execute(doc, tmp_path))
    assert [w["kind"] for w in out["account"]["warnings"]] == ["emptyColumns"]
    assert "added_columns" not in out
    assert types(tmp_path) == {"id": "long", "amt": "long"}
    assert rows(tmp_path) == OLD + [{"id": 3, "amt": 30}]
    put(tmp_path, "id,amt,coupon\n4,40,x\n")
    engine.execute(doc, tmp_path)
    assert rows(tmp_path)[-1] == {"id": 4, "amt": 40, "coupon": "x"}


def narrow(root, data, doc):
    parquet.write_table(data, root / "o.parquet")
    engine.execute(doc, root)


def numbers(ids, amounts, rates, id_type, amount_type, rate_type, **more):
    return pa.table(
        {
            "id": pa.array(ids, id_type),
            "amt": pa.array(amounts, amount_type),
            "rate": pa.array(rates, rate_type),
            **more,
        }
    )


@pytest.mark.parametrize(
    "mode,extra",
    [
        ("append", ""),
        ("upsert", "key: id"),
        ("append", "table: {partition: [id]}"),
        ("upsert", "key: id\ntable: {partition: [amt], sort: [id]}"),
    ],
)
def test_widening(tmp_path, mode, extra):
    doc = graph(mode, path="o.parquet", target=extra)
    narrow(
        tmp_path,
        numbers([1, 2], [5, 6], [0.5, 0.25], pa.int32(), pa.int32(), pa.float32()),
        doc,
    )
    assert types(tmp_path) == {"id": "int", "amt": "int", "rate": "float"}
    # Values which fit keep the narrow types.
    narrow(
        tmp_path,
        numbers([3], [7], [1.5], pa.int64(), pa.int64(), pa.float64()),
        doc,
    )
    assert types(tmp_path) == {"id": "int", "amt": "int", "rate": "float"}
    big = numbers(
        [3_000_000_000, 4],
        [-3_000_000_000, 8],
        [0.1, 2.0],
        pa.int64(),
        pa.int64(),
        pa.float64(),
    )
    parquet.write_table(big, tmp_path / "o.parquet")
    report, told = verified(tmp_path, doc)
    assert report["ok"], report["errors"]
    assert [c["column"] for c in told["widened_columns"]] == ["id", "amt", "rate"]
    out = target(engine.execute(doc, tmp_path))
    assert [c["after"] for c in out["widened_columns"]] == ["long", "long", "double"]
    assert types(tmp_path) == {"id": "long", "amt": "long", "rate": "double"}
    assert [(r["id"], r["amt"], r["rate"]) for r in rows(tmp_path)] == [
        (1, 5, 0.5),
        (2, 6, 0.25),
        (3, 7, 1.5),
        (4, 8, 2.0),
        (3_000_000_000, -3_000_000_000, 0.1),
    ]
    # Filters on the old files of the widened columns still find their rows.
    scan = table(tmp_path).scan(row_filter="id == 1 or amt == 6")
    assert sorted(scan.to_arrow()["id"].to_pylist()) == [1, 2]


def test_widening_under_stop_and_declared_types(tmp_path):
    doc = graph(path="o.parquet", add=False)
    narrow(tmp_path, pa.table({"id": pa.array([1], pa.int32())}), doc)
    parquet.write_table(pa.table({"id": [3_000_000_000]}), tmp_path / "o.parquet")
    with pytest.raises(ValueError, match="Cannot convert"):
        engine.execute(doc, tmp_path)
    assert types(tmp_path) == {"id": "int"}
    # A type the job declares is kept, a wider one it declares is taken.
    with pytest.raises(ValueError):
        engine.execute(
            graph(path="o.parquet", target="columns: {id: {type: int}}"), tmp_path
        )
    parquet.write_table(pa.table({"id": [2]}), tmp_path / "o.parquet")
    doc = graph(path="o.parquet", target="columns: {id: {type: long}}")
    report, _ = verified(tmp_path, doc)
    assert report["ok"], report["errors"]
    engine.execute(doc, tmp_path)
    assert types(tmp_path) == {"id": "long"}
    assert sorted(table(tmp_path).scan().to_arrow()["id"].to_pylist()) == [1, 2]


def test_nested_dotted_and_declared_new_columns(tmp_path):
    doc = graph(path="o.parquet")
    narrow(tmp_path, pa.table({"id": [1]}), doc)
    narrow(
        tmp_path,
        pa.table(
            {
                "id": [2],
                "a.b": ["x"],
                "tags": [["p", "q"]],
                "who": [{"name": "n", "age": 3}],
                "typed": pa.array([None], pa.string()),
                "kind": pa.array(["k"]).dictionary_encode(),
            }
        ),
        doc,
    )
    assert table(tmp_path).scan().to_arrow().sort_by("id").to_pylist() == [
        {"id": 1, "a.b": None, "tags": None, "who": None, "typed": None, "kind": None},
        {
            "id": 2,
            "a.b": "x",
            "tags": ["p", "q"],
            "who": {"name": "n", "age": 3},
            "typed": None,
            "kind": "k",
        },
    ]
    narrow(
        tmp_path,
        pa.table({"id": [4], "kind": pa.array(["m"]).dictionary_encode()}),
        graph(path="o.parquet"),
    )
    narrow(tmp_path, pa.table({"id": [5], "kind": ["s"]}), graph(path="o.parquet"))
    found = table(tmp_path).scan().to_arrow().sort_by("id")["kind"].to_pylist()
    assert found == [None, "k", "m", "s"]
    put(tmp_path, "id,n\n3,007\n")
    doc = graph(target="columns: {n: {type: string}}\nskip: [x]")
    put(tmp_path, "id,n,x\n3,007,1\n")
    with pytest.raises(ValueError, match="looks like a rename"):
        engine.execute(doc, tmp_path)
    assert "n" not in types(tmp_path)


def test_rollback_keeps_the_column(tmp_path):
    first(tmp_path)
    old = table(tmp_path).current_snapshot().snapshot_id
    put(tmp_path, AFTER)
    engine.execute(graph(), tmp_path)
    storage.rollback(storage.catalog(tmp_path), NAME, old)
    assert rows(tmp_path) == empty(OLD, "coupon")
    engine.execute(graph(), tmp_path)
    assert rows(tmp_path) == sorted(EXPECTED["append"], key=lambda r: r["id"])
    # And under stop, a source without the column goes on as before.
    put(tmp_path, "id,amt\n4,40\n")
    engine.execute(graph(add=False), tmp_path)
    assert rows(tmp_path)[-1] == {"id": 4, "amt": 40, "coupon": None}


@pytest.mark.parametrize("mode,extra", [("append", ""), ("upsert", "key: id")])
@pytest.mark.parametrize("after", [0, 1])
def test_killed_run_and_resume(tmp_path, after, mode, extra):
    path = tmp_path / "daily.yaml"
    path.write_text(job(mode, target=extra))
    put(tmp_path, BEFORE)
    jobs.run(tmp_path, path, "one")
    put(tmp_path, AFTER)
    code = """
import os,signal,sys
from pathlib import Path
from icebrewer import jobs,storage
original=storage.publish
def kill(*args):
    if int(sys.argv[2]):
        original(*args)
    os.kill(os.getpid(),signal.SIGKILL)
storage.publish=kill
root=Path(sys.argv[1])
jobs.run(root,root/'daily.yaml','two')
"""
    done = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path), str(after)],
        timeout=60,
        check=False,
    )
    assert done.returncode == -signal.SIGKILL
    expected = sorted(EXPECTED[mode], key=lambda r: (r["id"], r["amt"]))
    if after:
        assert rows(tmp_path) == expected
    else:
        assert types(tmp_path) == {"id": "long", "amt": "long"}
        assert rows(tmp_path) == OLD
    jobs.run(tmp_path, path, resume=True)
    assert rows(tmp_path) == expected
    assert len(table(tmp_path).snapshots()) == 2
    assert len(table(tmp_path).schemas()) == 2


def test_two_writers(tmp_path, monkeypatch):
    first(tmp_path)
    put(tmp_path, AFTER)
    barrier = Barrier(2)
    publish = storage.publish

    def race(*args):
        barrier.wait(timeout=60)
        publish(*args)

    monkeypatch.setattr(storage, "publish", race)
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(engine.execute, graph(), tmp_path) for _ in range(2)]
    errors = [f.exception() for f in futures if f.exception()]
    assert len(errors) == 1 and "conflict" in str(errors[0])
    assert rows(tmp_path) == sorted(EXPECTED["append"], key=lambda r: r["id"])
    assert len(table(tmp_path).schemas()) == 2


def test_upsert_without_new_rows_adds_a_typed_column(tmp_path):
    doc = graph("upsert", path="o.parquet", target="key: id")
    narrow(tmp_path, pa.table({"id": [1]}), doc)
    data = pa.table({"id": [1], "note": pa.array([None], pa.string())})
    narrow(tmp_path, data, doc)
    assert table(tmp_path).scan().to_arrow().to_pylist() == [{"id": 1, "note": None}]
    assert len(table(tmp_path).snapshots()) == 1


ONLY_NEW = dict(path="o*.csv", source="only_new: true")


def test_only_new_with_old_and_new_files(tmp_path):
    doc = graph(**ONLY_NEW)
    put(tmp_path, BEFORE, "o1.csv")
    engine.execute(doc, tmp_path)
    # Two new files, the older of them still without the column.
    put(tmp_path, "id,amt\n3,30\n", "o2.csv")
    put(tmp_path, "coupon,id,amt\nC,4,40\n", "o3.csv")
    report, told = verified(tmp_path, doc)
    assert report["ok"], report["errors"]
    assert told["empty_rows"] == 2
    engine.execute(doc, tmp_path)
    expected = empty(OLD, "coupon") + [
        {"id": 3, "amt": 30, "coupon": None},
        {"id": 4, "amt": 40, "coupon": "C"},
    ]
    assert rows(tmp_path) == expected
    # A file which lacks what earlier ones had is still refused.
    put(tmp_path, "id,amt\n5,50\n", "o4.csv")
    refused(tmp_path, doc, "differ from previously loaded")
    assert rows(tmp_path) == expected


@pytest.mark.parametrize(
    "files,match",
    [
        ({"o2.csv": "id,amount\n3,30\n"}, "looks like a rename"),
        (
            {"o2.csv": "id,amt,a\n3,30,1\n", "o3.csv": "id,amt,b\n4,40,2\n"},
            "looks like a rename",
        ),
        (
            {"o2.csv": "id,amt,a\n3,30,1\n", "o3.csv": "id,amt,A\n4,40,2\n"},
            "looks like a rename",
        ),
    ],
)
def test_only_new_refuses_renames(tmp_path, files, match):
    doc = graph(**ONLY_NEW)
    put(tmp_path, BEFORE, "o1.csv")
    engine.execute(doc, tmp_path)
    for name, text in files.items():
        put(tmp_path, text, name)
    refused(tmp_path, doc, match)
    assert rows(tmp_path) == OLD


def test_only_new_under_stop_is_unchanged(tmp_path):
    doc = graph(add=False, **ONLY_NEW)
    put(tmp_path, BEFORE, "o1.csv")
    engine.execute(doc, tmp_path)
    put(tmp_path, "id,amt,coupon\n3,30,a\n", "o2.csv")
    with pytest.raises(ValueError, match="differ from previously loaded"):
        engine.execute(doc, tmp_path)
    assert rows(tmp_path) == OLD


def test_all_files_of_a_pattern(tmp_path):
    doc = graph("overwrite", path="o*.csv")
    put(tmp_path, BEFORE, "o1.csv")
    engine.execute(doc, tmp_path)
    put(tmp_path, "id,amt,coupon\n3,30,a\n", "o2.csv")
    with pytest.raises(ValueError, match="Columns differ"):
        engine.execute(graph("overwrite", path="o*.csv", add=False), tmp_path)
    engine.execute(doc, tmp_path)
    assert rows(tmp_path) == empty(OLD, "coupon") + [
        {"id": 3, "amt": 30, "coupon": "a"}
    ]


@pytest.mark.parametrize("tracked", [False, True])
def test_raw_table(tmp_path, tracked):
    source = "save_raw: raw.orders" + ("\nonly_new: true" if tracked else "")
    args = dict(path="o*.csv", source=source)
    doc = graph("upsert", target="key: id", **args)
    stop = graph("upsert", target="key: id", add=False, **args)
    put(tmp_path, BEFORE, "o1.csv")
    engine.execute(doc, tmp_path)
    if tracked:
        put(tmp_path, "id,amt,coupon\n3,30,a\n", "o2.csv")
    else:
        put(tmp_path, "id,amt,coupon\n1,10,\n2,20,\n3,30,a\n", "o1.csv")
    before = table(tmp_path, "raw.orders").metadata_location
    with pytest.raises(ValueError, match="differ"):
        engine.execute(stop, tmp_path)
    assert table(tmp_path, "raw.orders").metadata_location == before
    report, _ = verified(tmp_path, doc)
    assert report["ok"], report["errors"]
    out = engine.execute(doc, tmp_path)
    assert out["steps"]["orders"]["account"]["warnings"][0]["kind"] == "addedColumns"
    expected = empty(OLD, "coupon") + [{"id": 3, "amt": 30, "coupon": "a"}]
    assert rows(tmp_path, "raw.orders") == expected
    assert rows(tmp_path) == expected
    assert not tracked or len(table(tmp_path, "raw.orders").snapshots()) == 2
    # The saved table is read again without the source.
    engine.execute(doc, tmp_path, transform_only=True)
    assert rows(tmp_path) == expected


def test_raw_table_refuses_a_rename(tmp_path):
    doc = graph("overwrite", source="save_raw: raw.orders")
    first(tmp_path, doc)
    put(tmp_path, "id,amount\n3,30\n")
    before = table(tmp_path, "raw.orders").metadata_location
    with pytest.raises(ValueError, match="looks like a rename"):
        engine.execute(doc, tmp_path)
    assert table(tmp_path, "raw.orders").metadata_location == before


def test_two_tables_of_one_source(tmp_path):
    text = job(path="o*.csv", source="only_new: true") + (
        "  shop.strict: {from: orders, mode: append}\n"
    )
    doc = pipeline.compile_graph(pipeline.parse(text))
    put(tmp_path, BEFORE, "o1.csv")
    engine.execute(doc, tmp_path)
    put(tmp_path, "id,amt,coupon\n3,30,a\n", "o2.csv")
    with pytest.raises(ValueError, match="differ"):
        engine.execute(doc, tmp_path)
    assert rows(tmp_path) == OLD
    assert rows(tmp_path, "shop.strict") == OLD


def test_history_and_json(tmp_path):
    path = tmp_path / "daily.yaml"
    path.write_text(job())
    put(tmp_path, BEFORE)
    jobs.run(tmp_path, path, "one")
    put(tmp_path, AFTER)
    out = jobs.run(tmp_path, path, "two")
    assert target(out)["added_columns"] == ["coupon"]
    log = jobs.logs(tmp_path, "daily", "two")
    kept = next(s for s in log["steps"].values() if s.get("table") == NAME)
    assert kept["added_columns"] == ["coupon"]
    assert kept["account"]["warnings"] == [
        {"kind": "addedColumns", "columns": ["coupon"], "table": NAME}
    ]
    found = server.history(tmp_path, graph()["steps"])
    assert [s.get("new_columns") for s in found["publish"]] == [None, ["coupon"]]
    # A value which no digest of the log can hold by chance, as "abc" could.
    put(tmp_path, "id,amt,coupon\n3,zq7,a\n")
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path, "three")
    log = jobs.logs(tmp_path, "daily", "three")
    said = [s["error"] for s in log["steps"].values() if s.get("error")]
    assert said == ["Column amt has text, but it is a whole number in the table"]
    assert "zq7" not in json.dumps(log)


@pytest.mark.parametrize(
    "lang,said",
    [
        ("en", "New column coupon (Text); 2 earlier rows are empty"),
        ("ko", "새 열을 추가해요: coupon(글자); 전에 적재한 2행은 비어 있어요"),
    ],
)
def test_words(tmp_path, lang, said):
    first(tmp_path)
    put(tmp_path, AFTER)
    report = preview.verify(graph(), tmp_path, tmp_path)
    out = StringIO()
    with redirect_stdout(out):
        i18n.display(report, "verify", lang)
    said = said.replace("(글자)", f" ({i18n.strings(lang)['typeText']})")
    assert said in out.getvalue()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_notification_names_the_column(tmp_path, monkeypatch, lang):
    sent = []
    monkeypatch.setattr(notify, "deliver", lambda name, summary: sent.append(summary))
    path = tmp_path / "daily.yaml"
    path.write_text("notify: {on: [warning], to: team}\n" + job())
    put(tmp_path, BEFORE)
    jobs.run(tmp_path, path)
    put(tmp_path, "id,amt,coupon\n3,30,\n")
    jobs.run(tmp_path, path)
    assert sent == []  # A column which still waits is no reason to write.
    put(tmp_path, AFTER)
    jobs.run(tmp_path, path)
    [summary] = sent
    assert summary["result"] == "warning"
    assert summary["added_columns"] == [{"table": NAME, "columns": ["coupon"]}]
    with notify.localized(lang):
        said = notify.payload("hooks.slack.com", summary)["blocks"][0]["text"]["text"]
    words = i18n.strings(lang)
    assert words["notifyNewColumns"].format(table=NAME, columns="coupon") in said
    assert words["notifyIntegrity"] not in said
    put(tmp_path, AFTER)
    jobs.run(tmp_path, path)
    assert len(sent) == 1  # Said once, when the column was added.


def test_rest(rest):  # noqa: F811
    root = rest.root
    put(root, BEFORE)
    engine.execute(graph("upsert", target="key: id"), root)
    put(root, AFTER)
    commits = len(rest.commits)
    engine.execute(graph("upsert", target="key: id"), root)
    assert rows(root) == sorted(EXPECTED["upsert"], key=lambda r: r["id"])
    [commit] = rest.commits[commits:]
    actions = [u["action"] for u in commit["updates"]]
    assert "add-schema" in actions and "set-current-schema" in actions
    # The guard goes in the same commit.
    assert any(
        u.get("ref-name", "").startswith("icebrewer_guard_") for u in commit["updates"]
    )


@pytest.mark.parametrize("tracked", [True, False])
def test_resume_after_a_failed_check(tmp_path, tracked):
    path = tmp_path / "daily.yaml"
    source = "only_new: true" if tracked else ""
    mode = "append" if tracked else "overwrite"
    text = job(mode, path="o*.csv", source=source, check="{min_rows: 1}")
    path.write_text(text)
    put(tmp_path, BEFORE, "o1.csv")
    jobs.run(tmp_path, path, "one")
    put(tmp_path, "id,amt\n3,30\n", "o2.csv")
    put(tmp_path, "id,amt,coupon\n4,40,d\n", "o3.csv")
    path.write_text(text.replace("min_rows: 1", "min_rows: 99"))
    with pytest.raises(ValueError, match="at least"):
        jobs.run(tmp_path, path, "two")
    assert rows(tmp_path) == OLD
    path.write_text(text)
    jobs.run(tmp_path, path, resume=True)
    assert rows(tmp_path) == empty(OLD, "coupon") + [
        {"id": 3, "amt": 30, "coupon": None},
        {"id": 4, "amt": 40, "coupon": "d"},
    ]


def test_rest_widening(rest):  # noqa: F811
    root = rest.root
    doc = graph("upsert", path="o.parquet", target="key: id")
    narrow(root, pa.table({"id": pa.array([1], pa.int32())}), doc)
    narrow(root, pa.table({"id": [3_000_000_000], "note": ["x"]}), doc)
    assert types(root) == {"id": "long", "note": "string"}
    assert table(root).scan().to_arrow().sort_by("id").to_pylist() == [
        {"id": 1, "note": None},
        {"id": 3_000_000_000, "note": "x"},
    ]


def test_a_column_named_like_a_partition(tmp_path):
    path = tmp_path / "daily.yaml"
    text = job("append").replace(
        "mode: append", "mode: append\n    table: {partition: [day(at)]}"
    )
    path.write_text(text)
    put(tmp_path, "id,amt,at\n1,1,2026-01-01T00:00:00\n")
    jobs.run(tmp_path, path, "one")
    before = rows(tmp_path)
    put(tmp_path, "id,amt,at,at_day\n2,2,2026-01-02T00:00:00,x\n")
    with pytest.raises(ValueError, match="partitioned under that name") as error:
        jobs.run(tmp_path, path, "two")
    assert rows(tmp_path) == before
    said = i18n.translate_error(str(error.value), "ko")
    assert "파티션" in said and "partitioned" not in said


def test_a_vector_table_gains_a_column(tmp_path, calls):  # noqa: F811
    path = tmp_path / "daily.yaml"
    path.write_text(
        "collect:\n  docs: o.csv\n"
        "transform:\n  indexed: {from: docs, embed: text}\n"
        "serve:\n  shop.orders: {from: indexed, mode: upsert, key: [doc, piece],"
        " replace_by: doc, new_columns: add}\n"
    )
    put(tmp_path, "doc,piece,text\n1,1,old\n")
    jobs.run(tmp_path, path, "one")
    put(tmp_path, "doc,piece,text,coupon\n1,1,new,W\n")
    said = preview.run(tmp_path, path, None)
    assert said["ok"], said.get("errors")
    added = said["targets"]["shop.orders"]["new_columns"]
    assert [c["name"] for c in added] == ["coupon"]
    jobs.run(tmp_path, path, "two")
    found = table(tmp_path).scan().to_arrow().to_pylist()
    assert [(r["text"], r["coupon"]) for r in found] == [("new", "W")]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_stop_names_the_columns_and_the_setting(tmp_path, lang):
    doc = graph(add=False)
    first(tmp_path, doc)
    put(tmp_path, AFTER)
    with pytest.raises(ValueError) as failed:
        engine.execute(doc, tmp_path)
    said = i18n.translate_error(str(failed.value), lang)
    assert "coupon" in said and "['coupon'" not in said and "[" not in said
    assert i18n.strings(lang)["ncAdd"] in said and i18n.strings(lang)["ncTitle"] in said
