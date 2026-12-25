import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from previews import previewed

from icebrewer import cli, engine, jobs, lineage, pipeline
from icebrewer.i18n import strings

EXAMPLES = Path("examples")


def register(root, path):
    with jobs.database(root) as db:
        db.execute(
            "INSERT INTO jobs VALUES (?,?,?)",
            (path.stem, str(path.resolve()), path.read_text()),
        )


def test_examples(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "execute", lambda *_, **kw: pytest.fail("ran pipeline"))
    for job in ("raw", "summaries", "daily", "orders"):
        register(tmp_path, EXAMPLES / (job + ".yaml"))
        report = lineage.run(tmp_path, job)
        assert not [
            (key, c)
            for key, cols in report["steps"].items()
            for c, v in cols.items()
            if v["unknown"]
        ]
    daily = lineage.run(tmp_path, EXAMPLES / "daily.yaml")["tables"]["sales.by_grade"][
        "total"
    ]
    assert daily["value"] == ["orders.amount"]
    assert daily["influence"] == [
        "customers.customer_id",
        "customers.grade",
        "orders.amount",
        "orders.customer_id",
    ]
    assert "sum(amount)" in daily["calculations"]["totals"]
    report = lineage.run(tmp_path, "summaries")["tables"]["reports.by_grade"]
    assert report["total"]["value"] == ["raw:orders.amount"]
    assert report["orders"]["value"] == []
    assert "raw:orders.amount" in report["orders"]["influence"]


def test_applied_and_cycle(tmp_path):
    for name, src, dst in [("a", "db.b", "db.a"), ("b", "db.a", "db.b")]:
        path = tmp_path / (name + ".yaml")
        path.write_text(
            f"collect:\n  x: {{table: {src}}}\nserve:\n  {dst}: {{from: x, mode: overwrite}}\n"
        )
        register(tmp_path, path)
        path.unlink()
    assert lineage.run(tmp_path, "a")["tables"]["db.a"]["*"]["unknown"]


def test_explicit(tmp_path):
    (tmp_path / "a.csv").write_bytes(b"id,amt\n" + b"x" * 20000 + b"\xff")
    graph = pipeline.compile_graph(
        pipeline.parse("""
collect:
  a: a.csv
  b: a.csv
  doc: memo.txt
transform:
  j: {join: [a, b], by: id}
  u: {union: [a, b]}
  d: {from: u, dedupe: id}
  p: {from: doc, split: 20}
  v: {from: p, embed: text}
  n: {from: d, sql: "select count(*) as n from d"}
  q: {from: [a,b], sql: "select (select max(amt) from b) x from a"}
""")
    )["steps"]
    cols = lineage.run(tmp_path, tmp_path / "demo.yaml", steps=graph)["steps"]
    assert cols["j"]["b_amt"]["value"] == ["b.amt"]
    assert cols["j"]["b_amt"]["influence"] == ["a.id", "b.id"]
    assert cols["d"]["amt"]["value"] == ["a.amt", "b.amt"]
    assert cols["n"]["n"]["influence"] == ["a.id", "b.id"]
    assert cols["p"]["piece_id"]["value"] == ["doc.document_id", "doc.text"]
    assert cols["v"]["vector"]["value"] == ["doc.text"]
    assert cols["q"]["x"]["unknown"]
    assert cols["q"]["x"]["candidates"] == ["a.amt", "a.id", "b.amt", "b.id"]


def test_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "icebrewer",
            "lineage",
            "examples/orders.yaml",
            "sales.orders.id",
            "--json",
            "--root",
            str(tmp_path),
        ],
    )
    cli.main()
    assert json.loads(capsys.readouterr().out)["selected"]["sales.orders.id"][
        "value"
    ] == ["orders.id"]


def test_missing_and_ambiguous(tmp_path):
    path = tmp_path / "reader.yaml"
    path.write_text("collect:\n  x: {table: sales.orders}\n")
    assert lineage.run(tmp_path, path, "x.id")["selected"]["x.id"]["unknown"]
    assert not (tmp_path / ".icebrewer").exists()
    for name in ("one", "two"):
        job = tmp_path / (name + ".yaml")
        job.write_text(
            "collect:\n  src: input.csv\nserve:\n  sales.orders: {from: src, mode: overwrite}\n"
        )
        register(tmp_path, job)
        job.unlink()
    (tmp_path / "input.csv").write_text("id,total\n")
    col = lineage.run(tmp_path, path)["steps"]["x"]["id"]
    assert col["unknown"] and not col["value"]
    assert col["candidates"] == [
        "one:src.id",
        "one:src.total",
        "two:src.id",
        "two:src.total",
    ]


def test_unsaved_step(tmp_path):
    from icebrewer import server

    path = EXAMPLES / "orders.yaml"
    submitted = pipeline.compile_graph(pipeline.parse(path.read_text()), editor=True)[
        "steps"
    ]
    submitted["paid"]["query"] = "SELECT id, amount * 2 AS doubled FROM orders"
    submitted["new_target"] = submitted.pop("publish")
    report = server.request(
        path,
        "lineage",
        {"steps": submitted, **server.request(path, "revision", {}, tmp_path)},
        tmp_path,
    )
    assert report["steps"]["new_target"]["doubled"]["value"] == ["orders.amount"]
    assert not (tmp_path / ".icebrewer").exists()


def test_recorded_and_preview_schema(tmp_path, monkeypatch):
    import gzip

    from icebrewer import server

    path = tmp_path / "feed.yaml"
    path.write_text("""collect:
  web: {path: web.csv, encoding: cp949, delimiter: ";"}
  store: shop.jsonl.gz
transform:
  combined: {union: [web, store]}
serve:
  db.sales: {from: combined, mode: overwrite}
""")
    (tmp_path / "web.csv").write_text("id;product\n1;상품\n", encoding="cp949")
    (tmp_path / "shop.jsonl.gz").write_bytes(
        gzip.compress(b'{"id": 2,"product":"private-value"}\n')
    )
    assert lineage.run(tmp_path, path)["missing"] == ["store"]
    body = {
        "steps": pipeline.compile_graph(pipeline.parse(path.read_text()), editor=True)[
            "steps"
        ]
    }
    body.update(server.request(path, "revision", {}, tmp_path))
    observed = {}
    assert previewed(path, body, tmp_path, observed=observed)["ok"]
    draft = server.request(path, "lineage", body, tmp_path, observed=observed)
    assert draft["recorded"]["store"] is None
    assert draft["tables"]["db.sales"]["product"]["value"] == [
        "store.product",
        "web.product",
    ]
    assert not (tmp_path / ".icebrewer").exists()
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "feed")
    reader = tmp_path / "reader.yaml"
    reader.write_text("collect: {sales: {table: db.sales}}\n")
    log = jobs.logs(tmp_path, "feed")[0]
    record = jobs.logs(tmp_path, "feed", log["run_id"])["steps"]["store"][
        "source_schema"
    ]
    assert record["columns"]["id"] == "int64"
    assert "private-value" not in json.dumps(record)
    monkeypatch.setattr(engine, "read_file", lambda *a, **kw: pytest.fail("read rows"))

    def state():
        return {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}

    before = state()
    report = lineage.run(tmp_path, reader)
    assert state() == before
    assert report["recorded"]["feed:store"] == log["started"]
    assert report["steps"]["sales"]["id"]["value"] == ["feed:store.id", "feed:web.id"]
    path.write_text(path.read_text().replace("shop.jsonl.gz", "different.jsonl.gz"))
    assert lineage.run(tmp_path, path)["missing"] == ["store"]


def test_no_writable_catalog_for_lineage(tmp_path, monkeypatch):
    from icebrewer import storage

    path = tmp_path / "read.yaml"
    path.write_text("collect: {x: {table: db.items}}")
    folder = tmp_path / ".icebrewer"
    folder.mkdir()
    db = folder / "catalog.db"
    db.touch()
    monkeypatch.setattr(storage, "catalog", lambda *_: pytest.fail("writable catalog"))
    assert lineage.run(tmp_path, path)["steps"]["x"]["*"]["unknown"]
    assert not db.read_bytes()


@pytest.mark.parametrize(
    "spec",
    [
        "{connection: local, table: events}",
        "{path: 's3://example/events.json'}",
        "{path: feed.csv, header: false}",
    ],
)
def test_observed_source_without_reader(tmp_path, spec, monkeypatch):
    import pyarrow as pa

    from icebrewer import files, source_schema

    path = tmp_path / "input.yaml"
    path.write_text("collect: {feed: " + spec + "}")
    step = pipeline.read_pipeline(path)["steps"]["feed"]
    seen = {}
    source_schema.observe(seen, "feed", step, tmp_path, pa.schema([("id", pa.int64())]))
    monkeypatch.setattr(files, "matches", lambda *_: pytest.fail("opened source"))
    assert lineage.run(tmp_path, path, observed=seen)["steps"]["feed"]["id"][
        "value"
    ] == ["feed.id"]


def test_value_route_and_concise_output(tmp_path, capsys):
    from icebrewer.i18n import strings

    path = EXAMPLES / "daily.yaml"
    column = "sales.daily_orders.grade"
    report = lineage.run(tmp_path, path, column, present=True)
    info = report["selected"][column]
    assert info["value_path"] == ["customers", "enriched", "verify", "publish"]
    assert info["value_edges"] == [
        ["customers", "enriched"],
        ["enriched", "verify"],
        ["verify", "publish"],
    ]
    assert info["changes"] == ["enriched"]
    report["recorded"] = dict.fromkeys(info["path"], "2026-12-22T00:00:00+00:00")
    lineage.display(report, strings("en"))
    out = capsys.readouterr().out
    assert (
        out.index("customers.csv · grade")
        < out.index("Influenced by")
        < out.index("Customer grades (enriched)")
    )
    assert out.count("Schema from run") == 1
    assert "Positive amounts" not in out and "Check order IDs" not in out
    plain = lineage.run(tmp_path, path, column)
    assert "labels" not in plain and "changes" not in plain["selected"][column]


def test_projected_column_and_cross_job(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text("id,amount\n")
    raw = tmp_path / "raw.yaml"
    raw.write_text("""name: Sales feed
collect: {src: input.csv}
transform:
  adjusted: {from: src, sql: 'select id, amount * 2 as amount from src'}
serve: {db.sales: {from: adjusted, mode: overwrite}}
""")
    register(tmp_path, raw)
    reader = tmp_path / "report.yaml"
    reader.write_text("collect: {sales: {table: db.sales}}")
    report = lineage.run(tmp_path, reader, present=True)
    assert report["labels"]["raw:src"]["job"] == "Sales feed"
    assert report["steps"]["sales"]["id"]["changes"] == []
    assert report["steps"]["sales"]["amount"]["changes"] == ["raw:adjusted"]


def test_lineage_suggestions(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["icebrewer", "lineage", "--help"])
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 0
    assert (
        "icebrewer lineage orders.yaml sales.orders.amount" in capsys.readouterr().out
    )
    monkeypatch.setattr(
        sys, "argv", ["icebrewer", "lineage", "examples/orders.yaml", "amount"]
    )
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 1
    error = capsys.readouterr().err
    assert "sales.orders.amount" in error and "paid.amount" in error


def test_run_date_is_bound(tmp_path, one_day):
    today = datetime.now(timezone.utc).date().isoformat()
    (tmp_path / f"{today}.csv").write_text("id,n\n1,2\n", encoding="utf-8")
    path = tmp_path / "dated.yaml"
    path.write_text(
        """
run_date: {days_ago: 0}
collect:
  o: "{run_date}.csv"
transform:
  t: {from: o, sql: "select id, n + 1 as m from o where $run_date is not null"}
serve:
  s.t: {from: t, mode: overwrite}
""",
        encoding="utf-8",
    )
    cat = lineage.run(tmp_path, path)
    register(tmp_path, path)
    for report in (cat, lineage.run(tmp_path, "dated")):
        assert report["tables"]["s.t"]["m"]["value"] == ["o.n"]
        assert not report["tables"]["s.t"]["m"]["unknown"]


def test_text_shows_a_load_as_its_table_only(tmp_path, capsys):
    (tmp_path / "a.csv").write_text("id,n\n1,2\n", encoding="utf-8")
    path = tmp_path / "j.yaml"
    path.write_text(
        "collect: {o: a.csv}\nserve:\n  s.t: {from: o, mode: overwrite}\n",
        encoding="utf-8",
    )
    lineage.display(lineage.run(tmp_path, path, present=True), strings("en"))
    shown = capsys.readouterr().out
    assert "s.t.n" in shown and "publish" not in shown
    with pytest.raises(ValueError) as error:
        lineage.run(tmp_path, path, "n")
    assert str(error.value) == "Use a full column name for n: o.n, s.t.n"
