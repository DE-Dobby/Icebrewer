from pathlib import Path
from shutil import copy

import pyarrow as pa
import pytest

from icebrewer import engine, jobs, preview, storage
from icebrewer.compare import compare
from icebrewer.comparison_view import display_types


def test_nested_composite_and_tolerance():
    nan = float("nan")
    old = pa.table(
        dict(
            id=[1, 1, 2],
            part=["x", "y", "x"],
            amount=[nan, None, 1.0],
            items=[[dict(v=nan)], None, [dict(v=1.0)]],
        )
    )
    new = pa.table(
        dict(
            id=[2, 1, 1],
            part=["x", "y", "x"],
            amount=[1.01, 2.0, nan],
            items=[[dict(v=1.01)], None, [dict(v=nan)]],
        )
    )
    key = ["id", "part"]
    d = compare(old, new, "overwrite", key)
    assert d["columns"] == {"items": 1, "amount": 2}
    assert d["changed"] == 2 and d["unchanged"] == 1
    d = compare(old, new, "overwrite", key, 0.02)
    assert d["samples"] == [
        dict(key=dict(id=1, part="y"), cells=dict(amount=dict(before=None, after=2.0)))
    ]
    with pytest.raises(ValueError):
        compare(old, new, "overwrite", key, nan)


@pytest.mark.parametrize("values,reason", [([1, 1], "Duplicate"), ([None, 1], "Null")])
def test_bad_key(values, reason):
    d = compare(None, pa.table(dict(id=values)), "overwrite", "id")
    assert reason in d["warning"] and "changed" not in d


def test_schema_and_totals():
    a = pa.table(dict(id=[1], old=["x"], amount=[1]))
    b = pa.table(dict(id=[1], new=["y"], amount=[2.0]))
    d = compare(a, b, "overwrite")
    assert d["schema"] == dict(
        old=dict(before="string", after=None),
        new=dict(before=None, after="string"),
        amount=dict(before="int64", after="double"),
    )
    assert d["totals"]["incoming"]["amount"] == dict(sum=2.0, non_null=1)
    assert "samples" not in d and "changed" not in d
    assert compare(a.slice(0, 0), b, "overwrite", "id")["added"] == 1


def test_modes():
    a = pa.table(dict(id=[1, 1, 2], part=[1, 2, 1], value=[1, 1, 1]))
    b = pa.table(dict(id=[1, 3], part=[1, 1], value=[2, 3]))
    key = ["id", "part"]
    for mode, group, removed in [
        ("overwrite", None, 2),
        ("upsert", None, 0),
        ("upsert", "id", 1),
    ]:
        d = compare(a, b, mode, key, group=group)
        assert d["removed"] == removed and d["added"] == d["changed"] == 1
    assert "Duplicate" in compare(a, b, "append", key)["warning"]
    assert compare(a, b.slice(1), "append", key)["added"] == 1
    assert compare(None, a, "create", key)["added"] == 3


def test_applied_filter_join_and_metrics(tmp_path):
    for name in ["daily.yaml", "customers.csv", "daily_orders.csv"]:
        copy(Path(__file__).parents[1] / "examples" / name, tmp_path)
    path = tmp_path / "daily.yaml"
    jobs.apply(tmp_path, path)
    path.write_text(
        path.read_text()
        .replace("amount > 0", "amount > 6000")
        .replace("how: left", "how: inner")
        .replace("sum(amount)", "max(amount)")
    )
    customers = tmp_path / "customers.csv"
    customers.write_text(customers.read_text().replace("1004,bronze", "1005,bronze"))
    report = preview.run(tmp_path, path, None, against="daily")
    assert report["ok"], report["errors"]
    detail = report["targets"]["sales.daily_orders"]
    assert detail["edit"]["removed"] == 2
    assert detail["comparison"]["added"] == 3
    assert (
        report["targets"]["sales.by_grade"]["edit"]["totals"]["incoming"]["total"][
            "sum"
        ]
        == 40500
    )


def test_pending_files_and_mutation(tmp_path, monkeypatch):
    path = tmp_path / "input.yaml"
    path.write_text("""collect:
  source: {path: '*.csv', only_new: true}
transform:
  paid: {from: source, filter: amount > 0}
serve:
  db.sales: {from: paid, mode: append}
""")
    (tmp_path / "a.csv").write_text("id,amount\n1,5\n")
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, path)
    path.write_text(path.read_text().replace("> 0", "> 10"))
    batch = tmp_path / "b.csv"
    batch.write_text("id,amount\n2,5\n3,12\n")
    real = engine.read_file
    reads = []

    def read(p, *args, **kwargs):
        reads.append(p)
        return real(p, *args, **kwargs)

    monkeypatch.setattr(engine, "read_file", read)
    result = preview.run(tmp_path, path, None, key="id", against="input")
    assert result["ok"], result["errors"]
    assert reads == [batch]
    d = result["targets"]["db.sales"]
    assert d["comparison"]["added"] == 1 and d["comparison"]["removed"] == 0
    assert d["edit"]["removed"] == 1 and d["edit"]["before"] == 2
    transform = engine.transform

    def mutate(*args, **kwargs):
        batch.write_text("id,amount\n2,15\n")
        return transform(*args, **kwargs)

    monkeypatch.setattr(engine, "transform", mutate)
    result = preview.run(tmp_path, path, None, key="id", against="input")
    assert not result["ok"] and "File changed while reading" in result["errors"][-1]


def test_pinned_snapshot(tmp_path, monkeypatch):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("db")
    rows = pa.table(dict(id=[1, 2]))
    table = cat.create_table("db.source", rows.schema)
    table.append(rows)
    snap = table.current_snapshot().snapshot_id
    path = tmp_path / "read.yaml"
    path.write_text("""collect:
  source: {table: db.source}
transform:
  paid: {from: source, filter: id > 0}
serve:
  db.copy: {from: paid, mode: overwrite}
""")
    jobs.apply(tmp_path, path)
    path.write_text(path.read_text().replace("> 0", "> 1"))
    real = engine.transform

    def advance(*args, **kwargs):
        if table.current_snapshot().snapshot_id == snap:
            table.append(pa.table(dict(id=[3])))
        return real(*args, **kwargs)

    monkeypatch.setattr(engine, "transform", advance)
    report = preview.run(tmp_path, path, None, against="read", key="id")
    assert report["ok"], report["errors"]
    assert report["sources"]["source"] == snap
    assert table.current_snapshot().snapshot_id != snap
    edit = report["targets"]["db.copy"]["edit"]
    assert edit["removed"] == 1 and edit["before"] == 2 and edit["incoming"] == 1


def test_yaml_baseline_cli_json(tmp_path, monkeypatch, capsys):
    import json
    import sys

    from icebrewer import cli

    path = tmp_path / "edited.yaml"
    baseline = tmp_path / "previous.yaml"
    baseline.write_text("""collect: {src: data.csv}
transform:
  amounts: {from: src, sql: 'SELECT id, amount FROM src'}
serve: {db.items: {from: amounts, mode: overwrite}}
""")
    (tmp_path / "data.csv").write_text("id,amount\n1,1.25\n2,2.25\n")
    jobs.run(tmp_path, baseline)
    path.write_text(
        baseline.read_text().replace(
            "amount FROM", "amount + 0.01 AS amount, id AS extra FROM"
        )
    )
    args = [
        "icebrewer",
        "verify",
        str(path),
        "--root",
        str(tmp_path),
        "--key",
        "id",
        "--against",
        str(baseline),
        "--tolerance",
        "0.1",
        "--json",
    ]
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit):
        cli.main()
    result = json.loads(capsys.readouterr().out)
    target = result["targets"]["db.items"]
    assert not result["ok"] and "extra" in target["error"]
    for name in ("edit", "comparison"):
        assert target[name]["changed"] == 0
        assert target[name]["schema"]["extra"]["before"] is None
        assert target[name]["tolerance"] == 0.1


def test_unknown_ui_job_creates_no_registry(tmp_path):
    from icebrewer import server

    with pytest.raises(ValueError, match="Unknown job"):
        server.request(None, "verify", {"job": "missing"}, tmp_path)
    assert not list(tmp_path.iterdir())


def test_cli_overwrite_against_compact(tmp_path, monkeypatch, capsys):
    import json
    import sys

    from icebrewer import cli

    path = tmp_path / "daily.yaml"
    (tmp_path / "data.csv").write_text("order_date,sales\n2026-12-22,40\n")
    path.write_text("""collect: {src: data.csv}
transform:
  totals: {from: src, sql: 'SELECT order_date, sales FROM src'}
serve: {db.daily: {from: totals, mode: overwrite}}
""")
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "daily")
    path.write_text(path.read_text().replace("sales FROM", "sales * 1.01 AS sales FROM"))
    args = [
        "icebrewer",
        "verify",
        str(path),
        "--root",
        str(tmp_path),
        "--against",
        "daily",
        "--key",
        "order_date",
        "--lang",
        "en",
    ]
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit):
        cli.main()
    output = capsys.readouterr().out
    assert output.startswith("db.daily: Cannot convert value in column sales")
    assert "Changed 1" not in output and "order_date=2026-12-22" not in output
    assert "comparisons agree" not in output and "After load" not in output

    args.append("--json")
    with pytest.raises(SystemExit):
        cli.main()
    item = json.loads(capsys.readouterr().out)["targets"]["db.daily"]
    assert item["comparison"]["changed"] == item["edit"]["changed"] == 1

    args.pop()
    # A valid comparison still combines matching edit and table changes.
    path.write_text(path.read_text().replace("sales * 1.01", "sales + 20"))
    cli.main()
    output = capsys.readouterr().out
    assert output.count("order_date=2026-12-22") == 1
    assert "comparisons agree" in output and "Changed 1" in output
    assert "Table field" not in output and "After load" not in output


def test_nested_offset_widths_are_not_a_difference():
    table = pa.list_(pa.large_string())
    record = dict(
        comparison=compare(
            pa.table({"a": pa.array([["x"]], pa.large_list(pa.large_string()))}),
            pa.table({"a": pa.array([["x"]], pa.list_(pa.string()))}),
            "overwrite",
        ),
        schema={"a": str(table)},
    )
    shown = display_types(record)
    assert shown["comparison"]["schema"] == {}
    assert shown["schema"] == {"a": "list<item: string>"}
