from datetime import date
from decimal import Decimal

import pyarrow as pa
import pytest

from icebrewer import engine, jobs, pipeline, preview, server
from icebrewer.i18n import translate_error


def union(*tables, fill=False):
    inputs = {f"a{i}": table for i, table in enumerate(tables)}
    return engine.transform(
        {"type": "union", "inputs": list(inputs), "fill_missing": fill}, inputs
    )


def test_align_nested_and_empty():
    first = pa.table(
        {
            "a": [Decimal("1.20"), None],
            "day": [date(2025, 1, 1), None],
            "nested": [{"items": [1, None]}, None],
        }
    )
    second = first.select(["nested", "day", "a"])
    assert union(first, second.slice(0, 0), second).equals(
        pa.concat_tables([first, first])
    )
    assert union(first.slice(0, 0), second.slice(0, 0)).schema == first.schema
    with pytest.raises(ValueError, match="a1 column nested"):
        union(first, second.set_column(0, "nested", pa.array([{"items": ["a"]}, None])))


def test_lossless_only():
    small = pa.table({"a": pa.array([1], pa.int16()), "b": [Decimal("2.10")]})
    large = pa.table({"a": [2**60 + 1], "b": [Decimal("125.36")]})
    result = union(small, large)
    assert result["a"].to_pylist() == [1, 2**60 + 1]
    assert result["b"].to_pylist() == [Decimal("2.10"), Decimal("125.36")]
    with pytest.raises(ValueError, match="a1 column a"):
        union(large, pa.table({"a": [1.0], "b": [None]}))
    assert union(large, pa.table({"a": [None], "b": [None]}))["a"].null_count == 1


@pytest.mark.parametrize("how", ["left", "inner", "right", "full"])
def test_shared_columns(how):
    left = pa.table({"id": [1, 2, None], "amt": [1, 2, 3], "store_amt": [4, 5, 6]})
    right = pa.table(
        {"id": [2, 3, None], "amt": [7, 8, 9], "store_amt_2": [10, 11, 12]}
    )
    step = {"type": "join", "inputs": ["online", "store"], "key": "id", "how": how}
    stats = {}
    result = engine.transform(step, {"online": left, "store": right}, stats)
    assert result.column_names == [
        "id",
        "amt",
        "store_amt",
        "store_amt_3",
        "store_amt_2",
    ]
    assert stats["renamed"] == {"amt": "store_amt_3"}
    rows = result.to_pylist()
    assert next(r for r in rows if r["id"] == 2)["store_amt_3"] == 7
    if how in ("full", "right"):
        assert next(r for r in rows if r["id"] == 3)["amt"] is None
    assert (
        sum(r["id"] is None for r in rows)
        == {"left": 1, "inner": 0, "right": 1, "full": 2}[how]
    )
    empty = engine.transform(
        step, {"online": left.slice(0, 0), "store": right.slice(0, 0)}
    )
    assert empty.column_names == result.column_names and not len(empty)


@pytest.fixture
def flow(tmp_path):
    (tmp_path / "online.csv").write_text("id,amt\n1,10\n2,20\n")
    (tmp_path / "store.csv").write_text("amt,id\n30,2\n40,3\n")
    path = tmp_path / "flow.yaml"
    path.write_text("""collect:
  online: online.csv
  store: store.csv
transform:
  combined: {union: [online, store, online]}
  paired: {join: [online, store], by: id, how: full}
serve:
  sales.combined: {from: combined, mode: overwrite}
  sales.paired: {from: paired, mode: overwrite}
""")
    return path


def test_pipeline(flow, tmp_path):
    jobs.apply(tmp_path, flow)
    sample = preview.run(tmp_path, "flow", 1)
    assert sample["ok"] and sample["partial"]
    assert sample["steps"]["combined"]["rows"] == 3
    assert sample["steps"]["paired"]["account"]["renamed"] == {"amt": "store_amt"}
    result = jobs.run(tmp_path, "flow")
    history = jobs.logs(tmp_path, "flow", result["run_id"])["steps"]
    assert history["combined"]["account"] == {
        "inputs": {"online": 4, "store": 2},
        "output": 6,
    }
    assert history["paired"]["account"]["renamed"] == {"amt": "store_amt"}
    assert result["steps"]["combined"]["preview"][2] == {"id": 2, "amt": 30}
    assert history["paired"]["rows"] == 3


def test_missing_and_editor(flow, tmp_path):
    (tmp_path / "store.csv").write_text("cost,id\n30,2\n")
    error = preview.run(tmp_path, flow, None)["errors"][0]
    for expected in ["transform.combined", "store", "amt", "cost"]:
        assert expected in error
    assert "합칠" in translate_error(error, "ko")
    text = flow.read_text().replace("store, online]}", "store, online], missing: null}")
    flow.write_text(text)
    steps = server.request(flow, "open", {}, tmp_path)["steps"]
    assert steps["combined"]["fill_missing"]
    steps["combined"]["name"] = "All"
    server.request(
        flow,
        "save",
        {"steps": steps, **server.request(flow, "revision", {}, tmp_path)},
        tmp_path,
    )
    raw = pipeline.parse(flow.read_text())
    assert raw["transform"]["combined"]["missing"] is None
    result = preview.run(tmp_path, flow, None)
    assert result["ok"], result["errors"]
    assert result["steps"]["combined"]["preview"][2] == {
        "id": 2,
        "amt": None,
        "cost": 30,
    }


@pytest.mark.parametrize(
    "spec", ["union: [online]", "union: [online, store], missing: ignore"]
)
def test_invalid(flow, spec):
    with pytest.raises(ValueError, match="combined"):
        pipeline.compile_graph(
            pipeline.parse(
                flow.read_text().replace("union: [online, store, online]", spec)
            )
        )


def test_three_distinct_inputs_first_seen_order():
    a = pa.table({"a": ["one"], "id": [1]})
    b = pa.table({"id": [2], "b": [["two"]]})
    c = pa.table({"c": [date(2025, 1, 3)], "id": [3]})
    combined = union(a, b, c, fill=True)
    assert combined.column_names == ["a", "id", "b", "c"]
    assert combined["b"].to_pylist() == [None, ["two"], None]
    assert combined["c"].to_pylist() == [None, None, date(2025, 1, 3)]


def test_shared_complex_columns():
    columns = {
        'amt"local': Decimal("1.23"),
        "day": date(2025, 1, 1),
        "items": [{"qty": 1}, None],
    }
    table = pa.Table.from_pylist([{"id": 1, **columns}])
    result = engine.transform(
        {"type": "join", "inputs": ["a", "b"], "key": "id"}, {"a": table, "b": table}
    )
    (row,) = result.to_pylist()
    for name, value in columns.items():
        assert row["b_" + name] == row[name] == value


def test_type_error_names_step_and_input(flow, tmp_path):
    (tmp_path / "store.csv").write_text("id,amt\n1,unknown\n")
    error = preview.run(tmp_path, flow, None)["errors"][0]
    for expected in ("transform.combined", "store", "amt", "int64", "string"):
        assert expected in error
    assert "형식" in translate_error(error, "ko")


def test_editor_can_enable_missing_on_existing_union(flow):
    text = flow.read_text()
    steps = pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]
    steps["combined"]["fill_missing"] = True
    rendered = pipeline.render(text, steps)
    assert "missing: null" in rendered
    assert pipeline.compile_graph(pipeline.parse(rendered))["steps"]["combined"][
        "fill_missing"
    ]


def test_incremental_union_and_database_aliases(tmp_path, monkeypatch):
    from icebrewer import database

    path = tmp_path / "combined.yaml"
    path.write_text("""collect:
  east: {path: 'e*.csv', only_new: true}
  west: {path: 'w*.csv', only_new: true}
  rates: {connection: sales, table: rates}
transform:
  orders: {union: [east, west]}
  all_rows: {union: [orders, rates]}
  paired: {join: [orders, rates], by: id, how: left}
serve:
  sales.paired: {from: paired, mode: append}
  sales.all_rows: {from: all_rows, mode: append}
""")
    rates = pa.table({"id": [1], "amt": [30]})
    monkeypatch.setattr(database, "read", lambda *args: rates)
    (tmp_path / "e.csv").write_text("id,amt\n1,10\n")
    (tmp_path / "w.csv").write_text("id,amt\n2,20\n")
    jobs.run(tmp_path, path)
    (tmp_path / "e2.csv").write_text("id,amt\n1,40\n")
    report = preview.run(tmp_path, path, None)
    assert report["ok"], report["errors"]
    run = jobs.run(tmp_path, path)
    history = jobs.logs(tmp_path, "combined", run["run_id"])["steps"]
    for key in ["orders", "paired", "all_rows"]:
        assert report["steps"][key]["account"] == history[key]["account"]
    assert history["orders"]["account"]["inputs"] == {"east": 1, "west": 0}
    assert history["paired"]["account"]["renamed"] == {"amt": "rates_amt"}
    assert history["all_rows"]["account"]["output"] == 2


@pytest.mark.parametrize(
    "how,count", [("inner", 1), ("left", 3), ("right", 4), ("full", 6)]
)
def test_paired_keys(how, count):
    from icebrewer import integrity

    left = pa.table({"id": [1, 2, None], "area": ["a", "b", "a"], "v": [1, 2, 3]})
    right = pa.table(
        {
            "code": pa.array([1, 2, None, 4], pa.int32()),
            "region": ["a", "c", "a", "d"],
            "id": [4, 5, 6, 7],
            "v": [4, 5, 6, 7],
        }
    )
    step = dict(
        type="join", inputs=["l", "r"], key={"id": "code", "area": "region"}, how=how
    )
    data = {"l": left, "r": right}
    stats = {}
    result = engine.transform(step, data, stats)
    integrity.account(step, data, result, stats)
    assert result.column_names == ["id", "area", "v", "r_id", "r_v"]
    assert len(result) == count
    assert stats["unmatched_left"] == 2 and stats["unmatched_right"] == 3
    if how in ("full", "right"):
        assert any(
            row["id"] == 4 and row["area"] == "d" and row["v"] is None
            for row in result.to_pylist()
        )
    with pytest.raises(ValueError, match="Incompatible join key"):
        engine.transform(
            step,
            dict(
                l=left, r=right.set_column(0, "code", right["code"].cast(pa.float64()))
            ),
        )


def test_pair_pipeline(tmp_path):
    from icebrewer import export, lineage

    (tmp_path / "a.csv").write_text("id,region\n1,x\n2,y\n")
    (tmp_path / "b.csv").write_text("code,area,other\n1,x,4\n3,z,5\n")
    path = tmp_path / "sales.yaml"
    path.write_text("""collect:
  a: a.csv
  b: b.csv
transform:
  joined: {join: [a,b], by: {id: code, region: area}, how: full}
serve:
  qa.joined: {from: joined, mode: overwrite}
  qa.retry: {from: joined, mode: append, check: {min_rows: 4}}
""")
    assert preview.run(tmp_path, path, 1)["steps"]["joined"]["rows"] == 1
    assert preview.run(tmp_path, path, None)["steps"]["joined"]["rows"] == 3
    assert lineage.run(tmp_path, path)["tables"]["qa.joined"]["id"]["value"] == [
        "a.id",
        "b.code",
    ]
    with pytest.raises(ValueError, match="Expected at least"):
        jobs.run(tmp_path, path, "one")
    edited = path.read_text().replace("min_rows: 4", "min_rows: 3")
    path.write_text(edited.replace("id: code", "id: other"))
    with pytest.raises(ValueError, match="upstream_changed"):
        jobs.run(tmp_path, path, resume=True)
    path.write_text(edited)
    assert jobs.run(tmp_path, path, resume=True)["run_id"] == "one"
    dest = tmp_path / "result.csv"
    export.export_file(tmp_path, "qa.retry", dest)
    assert sorted(engine.read_file(dest)["id"].to_pylist()) == [1, 2, 3]
    assert server.request(path, "open", {})["steps"]["joined"]["key"] == {
        "id": "code",
        "region": "area",
    }
