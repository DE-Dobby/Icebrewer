"""Parsing, the step action, errors and limits of the new transform step keys."""

import json
import threading
from datetime import datetime
from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import (
    catalog_browse,
    drafts,
    engine,
    lineage,
    memory,
    pipeline,
    resume,
    server,
    step_action,
    step_input,
)
from icebrewer.cli import main
from icebrewer.i18n import translate_error

ORDERS = """order_id,line,customer_id,amt,order_date,memo,Region
1,1,10,12.50,2024-03-01,a,n
1,1,10,13.00,2024-04-01,b,s
2,1,11,7,2024-03-05,c,n
3,1,99,1,2024-05-01,d,s
"""
CUSTOMERS = """customer_id,grade,region,Region
10,A,n,x
11,B,s,y
12,C,s,z
"""
JOB = """collect:
  orders: orders.csv
  customers: customers.csv
transform:
  tidy:
    from: orders
    columns:
      amount: {from: amt, type: "decimal(18,2)"}
      month: {sql: "date_trunc('month', order_date)"}
    skip: [memo]
  joined:
    join: [tidy, customers]
    by: customer_id
    how: left
    take: [grade, Region]
  latest:
    from: joined
    dedupe: [order_id, line]
    keep: {latest: order_date}
  daily:
    from: latest
    group_by:
      "월": month
      "grade name": grade
    metrics: {"합계": sum(amount), orders: count(*)}
serve:
  shop.daily:
    from: daily
    mode: overwrite
    check:
      not_null: ["월"]
      min_rows: 2
"""


@pytest.fixture
def project(tmp_path):
    (tmp_path / "orders.csv").write_text(ORDERS)
    (tmp_path / "customers.csv").write_text(CUSTOMERS)
    (tmp_path / "job.yaml").write_text(JOB)
    return tmp_path


def editor(text):
    return pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]


def ask(root, steps, key, want, **body):
    result = step_action.request(
        root, root, dict(steps=steps, key=key, want=want, **body)
    )
    return json.loads(json.dumps(server.clean(result)))


# YAML


def test_editor_round_trip_keeps_text():
    steps = editor(JOB)
    assert pipeline.render(JOB, steps) == JOB
    written = pipeline.render("{}", steps)
    assert editor(written) == steps
    for text in (
        "columns:\n      amount: {from: amt, type: 'decimal(18,2)'}",
        "skip: [memo]",
        "take: [grade, Region]",
        "dedupe: [order_id, line]",
        "keep: {latest: order_date}",
    ):
        assert text in written


def test_editor_forms():
    steps = editor(JOB)
    assert steps["daily"]["group_by"] == {"월": "month", "grade name": "grade"}
    # Names which are not plain identifiers come as a mapping.
    assert steps["daily"]["metrics"] == {"합계": "sum(amount)", "orders": "count(*)"}
    plain = JOB.replace('"합계": sum(amount)', "total: sum(amount)")
    assert editor(plain)["daily"]["metrics"] == "total: sum(amount)\norders: count(*)"
    # Either form is accepted on the way back.
    steps = editor(plain)
    steps["daily"]["metrics"] = {"total": "sum(amount)", "orders": "count(*)"}
    assert pipeline.render(plain, steps) == plain


@pytest.mark.parametrize(
    "path",
    [("tidy", "columns"), ("daily", "group_by"), ("daily", "metrics")],
)
def test_reordering_columns_is_written(path):
    key, field = path
    steps = editor(JOB)
    steps[key][field] = dict(reversed(steps[key][field].items()))
    text = pipeline.render(JOB, steps)
    assert list(editor(text)[key][field]) == list(steps[key][field])


def test_skip_alone_is_a_tidy_step_and_stays_written_that_way():
    text = (
        "version: 1\ncollect: {a: a.csv}\n"
        "transform:\n  t:\n    from: a\n    skip: [memo]\n"
        "serve:\n  s.t: {from: t, mode: overwrite}\n"
    )
    steps = editor(text)
    assert steps["t"]["type"] == "tidy"
    assert steps["t"]["skip"] == ["memo"]
    again = pipeline.render(text, steps)
    assert "columns" not in again
    assert editor(again)["t"] == steps["t"]


def test_names_which_need_quoting():
    names = ["yes", "null", "1", "a: b", "- x", "#", "'", '"', " 공백 ", "A", "a"]
    steps = editor(JOB)
    steps["daily"]["group_by"] = {n: "grade" for n in names[:-2]}
    steps["daily"]["metrics"] = {"A": "count(*)", "a": "count(*)", "[x]": "count(*)"}
    steps["daily"]["group_by"] = {n: "grade" for n in names[:-2]}
    again = editor(pipeline.render(JOB, steps))
    assert again["daily"]["group_by"] == steps["daily"]["group_by"]
    assert again["daily"]["metrics"] == steps["daily"]["metrics"]


def transform_yaml(body):
    return (
        "collect: {a: a.csv, b: b.csv}\ntransform:\n  t:\n    "
        + body.replace("\n", "\n    ")
        + "\n"
    )


@pytest.mark.parametrize(
    "body, message",
    [
        ("from: a\ncolumns: {}", "columns or skip"),
        ("from: a\ncolumns: [x]", "columns as a mapping"),
        ("from: a\ncolumns: {x: {sql: a, from: b}}", "both from and sql"),
        ("from: a\ncolumns: {x: {typ: int}}", "accepts from, type and sql"),
        ("from: a\ncolumns: {x: {type: varchar}}", "Unknown type varchar"),
        ("from: a\ncolumns: {x: {from: y}, X: {from: z}}", "Duplicate column X"),
        ("from: a\ncolumns: {x: {from: y}, z: {from: y}}", "source y"),
        ("from: a\ncolumns: {x: {from: y}}\nskip: [y]", "used and skipped"),
        ("from: a\ncolumns: {}\nskip: [y, y]", "Duplicate column y"),
        ("from: a\ncolumns: {' ': {}}", "column name"),
        ('from: a\ncolumns: {"a\\nb": {}}', "column name"),
        ("join: [a, b]\nby: k\ntake: [k]", "join key"),
        ("join: [a, b]\nby: {k: j}\ntake: [j]", "join key"),
        ("join: [a, b]\nby: k\ntake: [x, x]", "Duplicate column x"),
        ("join: [a, b]\nby: k\ntake: x", "list of column names"),
        ("from: a\ndedupe: []", "list of column names"),
        ("from: a\ndedupe: [x, x]", "Duplicate column x"),
        ("from: a\ndedupe: x\nkeep: x", "keep as"),
        ("from: a\ndedupe: x\nkeep: {newest: y}", "keep as"),
        ("from: a\ndedupe: x\nkeep: {latest: y, oldest: y}", "keep as"),
        ("from: a\nfilter: x\nkeep: {latest: y}", "Unexpected field 'keep'"),
        ("from: a\ngroup_by: {x: y}\nmetrics: {x: count(*)}", "Duplicate column"),
        ("from: a\ngroup_by: {x: 1}\nmetrics: {n: count(*)}", "Expected text"),
        ("from: a\ngroup_by: [x]\nmetrics: {n: count(*)}", 'as text such as "name, d", or as a mapping'),
        ("union: [a, b]\ntake: []", "Unexpected field 'take'"),
    ],
)
def test_parse_errors(body, message):
    with pytest.raises(ValueError, match=message):
        pipeline.compile_graph(pipeline.parse(transform_yaml(body)))


# Engine limits


def tidy(sql, data=None, **spec):
    data = data if data is not None else pa.table({"a": [1, 2], "s": ["x", "y"]})
    step = dict(type="tidy", columns={"c": dict(sql=sql, **spec)}, inputs=["src"])
    return engine.transform(step, {"src": data})


@pytest.mark.parametrize(
    "sql",
    [
        "sum(a)",
        "count(*)",
        "max(a) + 1",
        "sum(a) over ()",
        "row_number() over (order by a)",
        "unnest(make_array(1, 2))",
        "(select 1)",
        "a in (select a from src)",
        "exists (select 1)",
        "random()",
        '"random"()',
        "a + random()",
        "uuid()",
        "a, s",
        "a as b",
        "distinct a",
        "a from src",
        "a from src where a > 1",
        "a; drop table src",
        "1 as x, 2",
        "1 union select 2",
        "*",
        "nope",
        "a /* open",
    ],
)
def test_column_expressions_are_single_row_values(sql):
    with pytest.raises(ValueError):
        tidy(sql)


@pytest.mark.parametrize(
    "sql",
    ["'random()'", "a -- uuid()", "coalesce(a, 0) + 1", "now() is not null", "A"],
)
def test_allowed_expressions(sql):
    data = pa.table({"A": [5, 6], "a": [1, 2]})
    assert len(tidy(sql, data)) == 2


def test_integer_overflow_is_refused():
    data = pa.table({"a": [2**62, 1]})
    with pytest.raises(ValueError, match="overflow"):
        tidy('"a" * 4', data)


def test_reserved_step_and_column_names():
    data = pa.table({"select": [3], "from": [4]})
    step = dict(
        type="tidy",
        columns={"order": {"sql": '"select" + "from"'}},
        inputs=["order"],
    )
    assert engine.transform(step, {"order": data})["order"].to_pylist() == [7]


def test_case_only_names():
    data = pa.table({"a": [1], "A": [2], "b": [3]})
    step = dict(type="tidy", inputs=["src"], columns={"b": {"type": "string"}})
    assert engine.transform(step, {"src": data}).column_names == ["a", "A", "b"]
    for columns in ({"B": {"sql": "1"}}, {"a": {"from": "b"}}):
        with pytest.raises(ValueError, match="Duplicate column name"):
            engine.transform(
                dict(type="tidy", inputs=["src"], columns=columns), {"src": data}
            )
    step = dict(type="tidy", inputs=["src"], columns={"c": {"from": "a"}})
    assert engine.transform(step, {"src": data}).column_names == ["c", "A", "b"]


def test_tidy_keeps_order_on_large_input():
    data = pa.Table.from_batches(
        pa.table({"a": pa.array(range(500_000))}).to_batches(1000)
    )
    out = tidy('"a" * 2', data)
    assert out["c"].equals(pa.chunked_array([range(0, 1_000_000, 2)], pa.int64()))


def test_timestamps_are_stored_in_microseconds():
    data = pa.table({"d": pa.array([0], pa.date32())})
    assert tidy("date_trunc('month', d)", data)["c"].type == pa.timestamp("us")


@pytest.mark.parametrize(
    "step, message",
    [
        (dict(type="tidy", columns={"x": {"from": "nope"}}), "Unknown column nope"),
        (dict(type="tidy", columns={}, skip=["nope"]), "Unknown column nope"),
        (dict(type="tidy", columns={}, skip=["a", "s", "n"]), "Every column is skipped"),
        (
            dict(type="tidy", columns={"s": {"type": "int"}}),
            "Cannot convert value in column s to int",
        ),
        (dict(type="dedupe", key=["nope"]), "Unknown key nope"),
        (dict(type="dedupe", key="a", keep={"latest": "nope"}), "nope"),
        (dict(type="dedupe", key=["nope"], keep={"latest": "a"}), "nope"),
        (dict(type="dedupe", key=["n"], keep={"latest": "a"}), "single values"),
        (dict(type="dedupe", key="a", keep={"latest": "n"}), "cannot be ordered"),
    ],
)
def test_engine_errors(step, message):
    data = pa.table({"a": [1, 1], "s": ["1", "x"], "n": [[1], [2]]})
    with pytest.raises(ValueError, match=message):
        engine.transform(dict(step, inputs=["src"]), {"src": data})


def test_keep_ties_with_nested_and_empty_values():
    data = pa.table({"k": [1, 1, 1], "v": [None, None, None], "n": [[3], [1], [2]]})
    step = dict(type="dedupe", key="k", keep={"latest": "v"}, inputs=["src"])
    first = engine.transform(step, {"src": data})["n"].to_pylist()
    assert engine.transform(step, {"src": data.take([2, 1, 0])})["n"].to_pylist() == (
        first
    )
    assert len(engine.transform(step, {"src": data.slice(0, 0)})) == 0


def test_keep_stops_at_the_memory_limit(tmp_path):
    n = 3_000_000
    data = pa.table({"k": pa.array(range(n)), "v": pa.array(range(n))})
    step = dict(type="dedupe", key="k", keep={"latest": "v"}, inputs=["src"])
    used = memory.psutil.Process().memory_info().rss
    limit = f"{used // 2**20 + 150}MiB"
    with memory.override(limit), memory.monitor(tmp_path):
        with pytest.raises(memory.LimitExceeded):
            engine.transform(step, {"src": data})
    assert len(engine.transform(step, {"src": data})) == n


# The step action


def test_inputs(project):
    result = ask(project, editor(JOB), "joined", "inputs")
    left, right = result["inputs"]
    assert (left["step"], left["rows"], right["step"], right["rows"]) == (
        "tidy",
        4,
        "customers",
        3,
    )
    assert left["columns"][0] == dict(name="order_id", type="int64", example="1")
    side = ask(project, editor(JOB), "joined", "inputs", side=1, search="REG")
    assert [c["name"] for c in side["inputs"][0]["columns"]] == ["region", "Region"]


def test_effects(project):
    steps = editor(JOB)
    tidied = ask(project, steps, "tidy", "effect")
    assert (tidied["rows_in"], tidied["rows_out"]) == ([4], 4)
    assert [c["name"] for c in tidied["columns"]][-1] == "month"
    assert tidied["sample"][0][3] == "12.50"
    joined = ask(project, steps, "joined", "effect")
    assert joined["account"]["unmatched_left"] == 1
    assert joined["account"]["unmatched_right"] == 1
    latest = ask(project, steps, "latest", "effect")
    account = latest["account"]
    assert (account["removed"], account["duplicate_keys"], account["ties"]) == (1, 1, 0)
    example = account["example"]
    assert len(example["rows"]) == 2 and not example["tie"]
    assert example["rows"][example["kept"]][4] == "2024-04-01"
    daily = ask(project, steps, "daily", "effect")
    assert daily["account"] == {"groups": 3}


def test_effect_without_keep_and_with_many_rows(project):
    (project / "orders.csv").write_text(
        "order_id,v\n" + "".join(f"1,{i}\n" for i in range(40)) + "2,0\n"
    )
    steps = editor(
        "collect: {orders: orders.csv}\n"
        "transform: {t: {from: orders, dedupe: order_id}}\n"
    )
    result = ask(project, steps, "t", "effect")
    account = result["account"]
    assert (account["removed"], account["duplicate_keys"]) == (39, 1)
    example = account["example"]
    assert len(example["rows"]) == 5
    assert example["rows"][example["kept"]] in result["sample"]
    steps["t"] = dict(steps["t"], keep={"latest": "order_id"})
    account = ask(project, steps, "t", "effect")["account"]
    assert account["ties"] == 1 and account["example"]["tie"]
    steps["t"]["key"] = "v"
    steps["t"]["keep"] = {"oldest": "v"}
    assert ask(project, steps, "t", "effect")["account"]["example"] is not None


def test_rules_and_suggestions(project):
    steps = editor(JOB)
    check = next(k for k, s in steps.items() if s["type"] == "check")
    result = ask(project, steps, check, "rules")
    assert [(r["kind"], r["column"], r["ok"]) for r in result["rules"]] == [
        ("min_rows", None, True),
        ("not_null", "월", True),
    ]
    steps[check].update(min_rows=30, unique=["orders"], values={"grade name": ["A"]})
    rules = ask(project, steps, check, "rules")["rules"]
    assert [r["ok"] for r in rules] == [False, False, True, False]
    assert rules[1]["bad"] == 27
    assert rules[3]["example"] == "B"
    found = ask(project, steps, check, "suggest")["rules"]
    assert 0 < len(found) <= 8
    assert not any(r["kind"] == "min_rows" for r in found)
    assert all(r["reason"] for r in found)


def test_step_errors_are_answers(project):
    steps = editor(JOB)
    steps["joined"]["take"] = ["nope"]
    result = ask(project, steps, "joined", "effect")
    assert result["column"] == "nope"
    assert result["error"].startswith("Unknown column nope")
    steps = editor(JOB)
    steps["tidy"]["columns"]["month"] = {"sql": "sum(amt)"}
    result = ask(project, steps, "tidy", "effect")
    assert result["column"] == "month"
    steps["tidy"]["columns"]["month"] = {"sql": "1 +"}
    assert "error" in ask(project, steps, "tidy", "effect")


@pytest.mark.parametrize(
    "columns, name, bad",
    [
        ({"Region": {"type": "int"}}, "Region", 4),
        # Of 12.5, 13, 7 and 1 only the first is not a whole number.
        ({"new": {"sql": "amt * 1.0", "type": "int"}}, "new", 1),
        ({"new": {"sql": "order_date", "type": "int"}}, "new", 4),
    ],
)
def test_a_failed_type_says_how_many_values(project, columns, name, bad):
    steps = editor(JOB)
    steps["tidy"]["columns"] = columns
    result = ask(project, steps, "tidy", "effect")
    assert (result["column"], result["bad"]) == (name, bad)


def test_unfinished_downstream_and_step_do_not_block_inputs(project):
    steps = editor(JOB)
    steps["latest"] = dict(type="dedupe", inputs=["joined"], key=[])
    steps["daily"] = dict(type="aggregate", inputs=["latest"], metrics="")
    assert ask(project, steps, "latest", "inputs")["inputs"][0]["rows"] == 4
    assert ask(project, steps, "joined", "effect")["rows_out"] == 4


def test_large_input_waits_for_count(project, monkeypatch):
    monkeypatch.setattr(step_action.step_input, "SMALL", 1)
    steps = editor(JOB)
    assert ask(project, steps, "tidy", "effect") == {"deferred": True}
    assert ask(project, steps, "tidy", "effect", load=True)["rows_out"] == 4


def test_nothing_is_published(project):
    ask(project, editor(JOB), "daily", "effect", load=True)
    assert not (project / ".icebrewer" / "catalog.db").exists()


# A run


def test_run_lineage_and_resume_identity(project, capsys, monkeypatch):
    monkeypatch.chdir(project)
    main_args = ["--root", str(project)]
    monkeypatch.setattr("sys.argv", ["icebrewer", "verify", "job.yaml", *main_args])
    main()
    shown = capsys.readouterr().out
    assert "Keys with duplicates 1" in shown
    monkeypatch.setattr(
        "sys.argv", ["icebrewer", "run", "job.yaml", "--json", *main_args]
    )
    main()
    run = json.loads(capsys.readouterr().out)
    assert run["steps"]["latest"]["account"]["ties"] == 0
    assert run["steps"]["publish"]["committed"] == 3
    report = lineage.run(project, project / "job.yaml")
    daily = report["tables"]["shop.daily"]
    assert daily["월"]["value"] == ["orders.order_date"]
    assert daily["grade name"]["value"] == ["customers.grade"]
    assert daily["합계"]["value"] == ["orders.amt"]
    assert "orders.order_id" in daily["합계"]["influence"]
    assert not daily["합계"]["unknown"]

    steps = pipeline.compile_graph(pipeline.parse(JOB))["steps"]
    before = resume.signature(steps, "publish")
    for key, field in (("tidy", "columns"), ("daily", "group_by")):
        changed = dict(steps)
        changed[key] = dict(steps[key])
        changed[key][field] = dict(reversed(steps[key][field].items()))
        assert resume.signature(changed, "publish") != before


def test_text_spelling_survives_a_tidy_text_column(tmp_path):
    (tmp_path / "a.csv").write_text("zip,n\n00123,1\n")
    steps = editor(
        "collect: {a: a.csv}\n"
        "transform: {t: {from: a, columns: {code: {from: zip, type: string}}}}\n"
    )
    result = ask(tmp_path, steps, "t", "effect")
    assert result["sample"] == [["00123", "1"]]


def test_the_server_answers_without_the_operation_lock(project):
    """``step`` must not wait for a run or a save."""
    source = server.__file__
    with open(source) as stream:
        routes = stream.read().split("def operation_for")[1].split("yield")[0]
    assert '"/step"' in routes and '"/step_input"' in routes
    threads = [
        threading.Thread(target=ask, args=(project, editor(JOB), "daily", "effect"))
        for _ in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert Decimal(ask(project, editor(JOB), "daily", "effect")["sample"][0][2]) > 0


def test_results_do_not_depend_on_the_thread_count():
    size = 200_000
    data = pa.table(
        dict(
            id=[i % 7001 for i in range(size)],
            at=[i % 5 for i in range(size)],
            v=[(i * 7919) % 100_003 for i in range(size)],
        )
    )
    step = dict(type="dedupe", inputs=["a"], key=["id"], keep=dict(latest="at"))
    before, results = pa.cpu_count(), []
    try:
        for count in (1, 8):
            pa.set_cpu_count(count)
            stats = {}
            out = engine.transform(step, dict(a=data.combine_chunks()), stats)
            results.append((out, stats["ties"], stats["duplicate_keys"]))
    finally:
        pa.set_cpu_count(before)
    assert results[0][0].equals(results[1][0])
    assert results[0][1:] == results[1][1:]
    assert results[0][1] == 7001


def test_drafts_keep_column_names_which_look_like_settings(tmp_path):
    steps = editor(
        "collect: {a: a.csv}\n"
        "transform:\n"
        "  t: {from: a, columns: {token: {from: password}}}\n"
        "  g: {from: t, group_by: {secret: token}, metrics: {password_count: count(*)}}\n"
    )
    body = dict(path="job.yaml", name="x", revision=None, state=dict(steps=steps))
    saved = drafts.request(tmp_path, "draft_put", body)
    assert "token" in saved and "error" not in saved
    kept = drafts.request(tmp_path, "draft_get", dict(path="job.yaml"))["draft"]
    assert kept["state"]["steps"] == json.loads(json.dumps(steps))


def test_export_and_compare_the_new_columns(project, capsys, monkeypatch):
    monkeypatch.chdir(project)
    root = ["--root", str(project)]

    def command(*args):
        monkeypatch.setattr("sys.argv", ["icebrewer", *args, *root])
        main()
        return capsys.readouterr().out

    command("run", "job.yaml")
    command("export", "shop.daily", "before.parquet")
    (project / "base.yaml").write_text(JOB.replace("keep: {latest", "keep: {oldest"))
    columns = pq.read_table("before.parquet").column_names
    assert columns == ["월", "grade name", "합계", "orders"]
    out = command(
        "verify",
        "job.yaml",
        "--against",
        "base.yaml",
        "--key",
        "월,grade name",
        "--json",
    )
    assert json.loads(out)


@pytest.mark.parametrize(
    "middle",
    [
        "paid: {from: orders, filter: order_id > 0}",
        "paid: {from: orders, dedupe: order_id}",
        "paid: {from: orders, sql: select * from orders where order_id > 0}",
        "paid: {from: orders, columns: {n: {sql: order_id + 1}}}",
    ],
)
@pytest.mark.parametrize("where", ["tidy", "serve"])
def test_a_later_text_type_leaves_earlier_steps_alone(
    tmp_path, capsys, monkeypatch, middle, where
):
    (tmp_path / "o.csv").write_text("order_id,amount\n1,2\n")
    retype = "{order_id: {type: string}}"
    tidy = retype if where == "tidy" else "{amount: {type: long}}"
    serve = f", columns: {retype}" if where == "serve" else ""
    (tmp_path / "job.yaml").write_text(
        "collect: {orders: o.csv}\n"
        f"transform:\n  {middle}\n  t: {{from: paid, columns: {tidy}}}\n"
        f"serve: {{shop.t: {{from: t, mode: overwrite{serve}}}}}\n"
    )
    monkeypatch.chdir(tmp_path)
    for _ in range(2):
        monkeypatch.setattr(
            "sys.argv",
            ["icebrewer", "run", "job.yaml", "--json", "--root", str(tmp_path)],
        )
        main()
        assert json.loads(capsys.readouterr().out)["steps"]["publish"]["committed"] == 1


def test_a_sibling_reader_keeps_its_number(tmp_path):
    (tmp_path / "o.csv").write_text("code,n\n1.50,1\n")
    steps = editor(
        "collect: {a: o.csv}\n"
        "transform:\n"
        "  big: {from: a, filter: code > 1}\n"
        "  t: {from: a, columns: {code: {type: string}}}\n"
        "  u: {union: [big, t], missing: null}\n"
    )
    assert ask(tmp_path, steps, "big", "effect")["sample"] == [["1.5", "1"]]


@pytest.mark.parametrize(
    "middle",
    [
        "m: {from: a, filter: n > 0}",
        "m: {from: a, sql: 'select code, n from a where n > 0'}",
        "m: {from: a, dedupe: n}",
    ],
)
def test_text_spelling_passes_steps_which_only_carry_the_column(tmp_path, middle):
    (tmp_path / "o.csv").write_text("code,n\n1.50,1\n")
    steps = editor(
        "collect: {a: o.csv}\n"
        f"transform:\n  {middle}\n  t: {{from: m, columns: {{code: {{type: string}}}}}}\n"
    )
    assert ask(tmp_path, steps, "t", "effect")["sample"] == [["1.50", "1"]]


def test_every_column_may_be_skipped_only_for_new_ones():
    data = pa.table(dict(a=[1, 2]))
    step = dict(type="tidy", inputs=["s"], columns={}, skip=["a"])
    with pytest.raises(ValueError, match="Every column is skipped") as error:
        engine.transform(step, dict(s=data))
    assert "모든 열" in translate_error(str(error.value), "ko")
    step["columns"] = dict(b=dict(sql="1"))
    out = engine.transform(step, dict(s=data))
    assert out.column_names == ["b"] and len(out) == 2


def test_every_panel_shows_a_value_the_same_way():
    table = pa.table(
        {
            "d": pa.array([Decimal("0.0000000100")], pa.decimal128(20, 10)),
            "b": [True],
            "t": [datetime(2026, 1, 2, 3, 4, 5)],
        }
    )
    shown = ["0.0000000100", "true", "2026-01-02T03:04:05"]
    assert step_action.cells(table) == [shown]
    assert [catalog_browse.example(c) for c in table.columns] == shown
    assert list(step_input.examples(table).values()) == shown
