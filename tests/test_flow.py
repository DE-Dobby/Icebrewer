"""What the preview window shows before a run."""

import json
import threading
import time
from pathlib import Path

import pytest

from icebrewer import (
    database, engine, files, flow, formats, head, jobs, memory, pipeline, preview,
    server, step_input, vectors,
)

ORDERS = (
    "id,member,status,amount\n1,a,paid,10\n2,b,cancelled,20\n3,x,paid,30\n"
    "4,,paid,40\n4,a,,50\n"
)
JOB = """
collect:
  orders: orders.csv
  members: members.csv
transform:
  paid: {from: orders, filter: status = 'paid'}
  once: {from: orders, dedupe: [id]}
  named: {join: [paid, members], by: member, how: left}
  sums: {from: named, group_by: grade, metrics: {total: sum(amount)}}
  told: {from: named, sql: 'SELECT id, amount * 2 AS twice FROM named'}
serve:
  qa.sums: {from: sums, mode: overwrite, check: {unique: grade}}
  qa.told: {from: told, mode: append}
"""


@pytest.fixture(autouse=True)
def fresh():
    flow._tabs.clear()


def project(root, text=JOB):
    (root / "orders.csv").write_text(ORDERS)
    (root / "members.csv").write_text("member,grade\na,gold\nb,silver\nc,gold\n")
    return pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]


def ask(root, steps, read="auto", seq=1, tab="t", **more):
    return flow.request(
        root, root, dict(tab=tab, seq=seq, read=read, steps=steps, **more)
    )


def rows(root, answer, key, view="rows", tab="t", **more):
    return flow.rows(
        root, dict(tab=tab, seen=answer["seen"], key=key, view=view, **more)
    )


def small(monkeypatch, size=60):
    """Files of more than this are large."""
    monkeypatch.setattr(step_input, "SMALL", size)
    monkeypatch.setattr(flow, "ROWS", 3)
    monkeypatch.setattr(head, "SAMPLE", 20)
    monkeypatch.setattr(head, "BLOCK", 20)
    monkeypatch.setattr(head.parse, "__kwdefaults__", dict(block=20))


def test_everything_small_is_what_verify_says(tmp_path):
    steps = project(tmp_path)
    answer = ask(tmp_path, steps)
    assert answer["scope"] == "all" and answer["seq"] == answer["seen"] == 1
    report = preview.verify(
        pipeline.compile_graph(pipeline.parse(JOB)), tmp_path, tmp_path
    )
    found = answer["results"]
    assert set(found) == set(steps)
    # The check fails, which keeps its table from the run.
    states = {"verify": "error", "publish": "blocked"}
    for key, step in found.items():
        assert step["state"] == states.get(key, "ok") and step["whole"]
        if steps[key]["type"] == "load":
            table = report["targets"][steps[key]["table"]]
            assert step["comparison"] == table["comparison"]
            assert step["after"] == table["after"]
            continue
        assert step["rows"] == report["steps"][key]["rows"]
        assert step["account"] == report["steps"][key]["account"]
    assert found["paid"]["account"]["removed"] == 2
    assert found["paid"]["views"] == dict(rows=3, removed=2)
    assert found["named"]["views"] == dict(rows=3, unmatched_left=2)
    assert found["verify"]["checks"] == report["targets"]["qa.sums"]["checks"]
    assert not (tmp_path / ".icebrewer").exists()

    # A null condition drops a row too, and an empty key finds no match.
    left = rows(tmp_path, answer, "paid", "removed")
    assert [r[0] for r in left["rows"]] == ["2", "4"]
    assert [r[0] for r in rows(tmp_path, answer, "named", "unmatched_left")["rows"]] == ["3", "4"]
    once = rows(tmp_path, answer, "once")
    again = rows(tmp_path, answer, "once", "removed")
    assert (once["total"], again["total"]) == (4, 1)
    assert again["rows"][0] not in once["rows"]
    facts = dict(empty=0, range=["2", "4"])
    assert left["columns"][0] == dict(name="id", type="int64", facts=facts)
    page = rows(tmp_path, answer, "once", offset=1, limit=2)
    assert page["rows"] == once["rows"][1:3] and page["kept"] == 4
    assert rows(tmp_path, answer, "sums", "removed") == {"gone": True}
    assert rows(tmp_path, dict(seen=9), "once") == {"gone": True}
    assert flow.rows(tmp_path, dict(tab="other", seen=1, key="once")) == {"gone": True}


def test_only_the_large_input_is_cut(tmp_path, monkeypatch):
    steps = project(tmp_path)
    small(monkeypatch)
    answer = ask(tmp_path, steps)
    found = answer["results"]
    assert answer["scope"] == "head"
    assert found["members"] == dict(
        state="ok", whole=True, rows=3, columns=2, account=found["members"]["account"],
        views=dict(rows=3),
    )
    assert found["orders"]["taken"] == 3
    assert found["orders"]["bytes"] == len(ORDERS)
    waits = dict(state="deferred", why="part")
    assert [found.pop(k) for k in ("verify", "publish", "publish_2")] == [waits] * 3
    for key, step in found.items():
        if key != "members":
            assert not step["whole"] and "rows" not in step and "account" not in step
    assert found["paid"]["taken"] == 2
    # The other input was read whole, so a missing match is certain.
    assert (found["named"]["partner"], found["named"]["unmatched"]) == ("whole", 1)
    assert rows(tmp_path, answer, "named", "unmatched_left")["total"] is None
    assert found["sums"]["columns_only"] and "columns_only" not in found["told"]
    sums = rows(tmp_path, answer, "sums")
    assert sums["rows"] == [] and [c["name"] for c in sums["columns"]] == ["grade", "total"]
    whole = ask(tmp_path, steps, "all", 2)
    assert whole["scope"] == "all" and whole["results"]["orders"]["rows"] == 5


@pytest.mark.parametrize("how, cut, partner, shown", [
    ("left", "right", "cut", []),
    ("inner", "right", "cut", []),
    ("right", "left", "cut", []),
    ("right", "right", "whole", ["unmatched_right"]),
    ("full", "left", "whole", ["unmatched_left"]),
    ("full", "both", "cut", []),
])
def test_no_match_is_missed_while_an_input_is_cut(
    tmp_path, monkeypatch, how, cut, partner, shown
):
    small(monkeypatch, 40)
    text = {
        "left": "k,a\n" + "".join(f"{i},l\n" for i in range(20 if cut != "right" else 4)),
        "right": "k,b\n" + "".join(f"{i},r\n" for i in range(9, -1, -1))
        if cut != "left" else "k,b\n1,r\n",
    }
    for name, value in text.items():
        (tmp_path / f"{name}.csv").write_text(value)
    steps = pipeline.compile_graph(pipeline.parse(f"""
collect: {{l: left.csv, r: right.csv}}
transform: {{j: {{join: [l, r], by: k, how: {how}}}}}
serve: {{qa.j: {{from: j, mode: overwrite}}}}
"""), editor=True)["steps"]
    answer = ask(tmp_path, steps)
    step = answer["results"]["j"]
    assert step["partner"] == partner and ("unmatched" in step) == (partner == "whole")
    assert list(step["views"]) == ["rows", *shown]
    if partner == "cut":
        # No row filled up with nulls stands for a match further down.
        assert all(None not in r for r in rows(tmp_path, answer, "j")["rows"])


@pytest.mark.parametrize("query, columns", [
    ("SELECT count(*) AS n FROM orders", True),
    ("SELECT id, row_number() OVER (ORDER BY id) AS n FROM orders", True),
    ("SELECT DISTINCT member FROM orders", True),
    ("SELECT id, 'count(x) group by' AS n FROM orders", False),
])
def test_sql_which_needs_every_row_shows_its_columns(
    tmp_path, monkeypatch, query, columns
):
    steps = project(tmp_path)
    steps["told"].update(query=query, inputs=["orders"])
    small(monkeypatch)
    assert ask(tmp_path, steps)["results"]["told"].get("columns_only", False) == columns


def test_the_limit_of_a_small_input(tmp_path, monkeypatch):
    steps = project(tmp_path)
    size = sum((tmp_path / f"{n}.csv").stat().st_size for n in ("orders", "members"))
    monkeypatch.setattr(step_input, "SMALL", size)
    assert ask(tmp_path, steps)["scope"] == "all"
    monkeypatch.setattr(step_input, "SMALL", size - 1)
    assert ask(tmp_path, steps, seq=2)["scope"] == "head"


def test_nothing_remote_is_read_unasked(tmp_path, monkeypatch):
    steps = project(tmp_path)
    steps["db"] = dict(type="database", name="db", connection="shop", query="SELECT 1")
    steps["far"] = dict(type="file", name="far", path="s3://bucket/a.csv")
    steps["doc"] = dict(type="file", name="doc", path="a.md")
    (tmp_path / "a.md").write_text("# hello\n\nworld\n")
    steps["cut"] = dict(type="split", name="cut", inputs=["doc"], split=100, overlap=1)
    steps["vec"] = dict(type="embed", name="vec", inputs=["cut"], embed="text", model="accurate")
    steps["after"] = dict(type="filter", name="after", inputs=["db"], condition="TRUE")
    called = []

    def refuse(*args, **options):
        called.append(args)
        raise AssertionError("read")

    monkeypatch.setattr(database, "read", refuse)
    monkeypatch.setattr(files, "matches", lambda pattern, root=None, of=files.matches: (
        refuse() if isinstance(pattern, str) else of(pattern, root)))
    monkeypatch.setattr(vectors, "embed", refuse)
    found = ask(tmp_path, steps)["results"]
    assert called == []
    waits = {k: s["why"] for k, s in found.items() if s["state"] == "deferred"}
    assert waits == dict(
        db="database", after="database", far="remote", doc="document",
        cut="document", vec="document",
    )
    assert found["sums"]["state"] == "ok"

    import pyarrow as pa

    asked = []
    monkeypatch.setattr(database, "read", lambda step, sample=None: (
        asked.append(sample), pa.table({"n": range(sample or 5000)}))[1])
    del steps["far"]
    found = ask(tmp_path, steps, "head", 2)["results"]
    assert asked == [flow.ROWS]
    assert found["db"]["taken"] == found["after"]["taken"] == flow.ROWS
    assert found["orders"]["whole"] and found["doc"]["whole"]
    assert found["vec"] == dict(state="deferred", why="embed")


def test_a_step_which_is_not_finished_or_fails(tmp_path):
    steps = project(tmp_path)
    steps["paid"]["condition"] = ""
    found = ask(tmp_path, steps)["results"]
    assert found["paid"]["state"] == "unfinished"
    assert found["named"] == found["told"] == dict(state="blocked", by="paid")
    assert found["orders"]["rows"] == 5 and found["once"]["rows"] == 4

    steps["paid"]["condition"] = "missing > 1"
    found = ask(tmp_path, steps, seq=2)["results"]
    assert found["paid"]["state"] == "error" and "missing" in found["paid"]["error"]
    assert not found["paid"]["error"].startswith("transform")
    assert found["sums"] == dict(state="blocked", by="paid")
    assert found["orders"]["rows"] == 5

    steps["paid"]["condition"] = "amount > 1000"
    steps["orders"]["path"] = "gone.csv"
    found = ask(tmp_path, steps, seq=3)["results"]
    assert found["orders"]["state"] == "error" and found["members"]["rows"] == 3
    steps["orders"]["path"] = "orders.csv"
    found = ask(tmp_path, steps, seq=4)["results"]
    assert found["paid"]["rows"] == 0 and found["paid"]["account"]["removed"] == 5
    # The input of a join was removed, and a table has no name yet.
    steps["named"]["inputs"] = ["paid"]
    steps["publish"] = dict(type="load", inputs=["paid"], table="", mode="append")
    found = ask(tmp_path, steps, seq=5)["results"]
    assert found["named"]["state"] == "unfinished" and found["paid"]["rows"] == 0


def test_files_which_were_loaded_before(tmp_path, monkeypatch):
    text = """
collect: {orders: {path: '*.csv', only_new: true}}
serve: {qa.orders: {from: orders, mode: append}}
"""
    (tmp_path / "1.csv").write_text("id\n" + "1\n" * 30)
    engine.execute(pipeline.compile_graph(pipeline.parse(text)), tmp_path)
    steps = pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]
    assert ask(tmp_path, steps)["results"]["orders"] == dict(
        state="deferred", why="nothing_new"
    )
    (tmp_path / "2.csv").write_text("id\n" + "2\n" * 7)
    answer = ask(tmp_path, steps, seq=2)
    assert answer["results"]["orders"]["rows"] == 7
    # Telling them apart would take reading them all.
    small(monkeypatch, 10)
    answer = ask(tmp_path, steps, seq=3)
    assert answer["results"]["orders"]["taken"] == 3
    assert rows(tmp_path, answer, "orders")["rows"][0] == ["1"]


def test_an_iceberg_table_and_the_types_of_a_past_run(tmp_path, monkeypatch):
    (tmp_path / "a.csv").write_text("code\n" + "7\n" * 500 + "007\n")
    first = """
collect: {a: a.csv}
serve: {qa.a: {from: a, mode: overwrite}}
"""
    (tmp_path / "a.yaml").write_text(first)
    jobs.apply(tmp_path, tmp_path / "a.yaml")
    jobs.run(tmp_path, "a")
    steps = pipeline.compile_graph(pipeline.parse(first), editor=True)["steps"]
    steps["t"] = dict(type="iceberg", name="t", table="qa.a")
    small(monkeypatch, 10)
    answer = ask(tmp_path, steps)
    assert answer["results"]["t"]["taken"] == answer["results"]["a"]["taken"] == 3
    for key in ("a", "t"):
        assert rows(tmp_path, answer, key)["columns"][0]["type"] in ("string", "large_string")
    steps["t"]["table"] = "qa.gone"
    assert ask(tmp_path, steps, seq=2)["results"]["t"]["state"] == "error"


def slow(monkeypatch, started, go):
    """The calculation holds at the filter until it is let go."""
    real = engine.transform

    def transform(step, inputs, stats=None):
        if step["type"] == "filter" and stats is not None:
            started.set()
            for _ in range(400):
                memory.check()
                if go.wait(0.01):
                    break
        return real(step, inputs, stats)

    monkeypatch.setattr(engine, "transform", transform)


def test_progress_and_stopping(tmp_path, monkeypatch):
    steps = project(tmp_path)
    assert flow.state(tmp_path, dict(tab="t")) == dict(unknown=True)
    before = ask(tmp_path, steps)
    started, go = threading.Event(), threading.Event()
    slow(monkeypatch, started, go)
    answers = {}

    def run(seq, tab="t"):
        answers[seq] = ask(tmp_path, steps, "all", seq, tab)

    worker = threading.Thread(target=run, args=(2,))
    worker.start()
    assert started.wait(10)
    now = flow.state(tmp_path, dict(tab="t"))
    assert now["running"] and now["seq"] == 2 and not now["stopping"]
    assert now["step"] == "paid" and now["total"] == 10
    assert 1 < now["index"] < 7 and now["done"]["orders"]["rows"] == 5
    json.dumps(now, default=str)
    flow.stop(tmp_path, dict(tab="t", seq=1))  # This one ended long ago.
    flow.stop(tmp_path, dict(tab="other", seq=9))
    assert not flow.state(tmp_path, dict(tab="t"))["stopping"]
    flow.stop(tmp_path, dict(tab="t", seq=2))
    worker.join(10)
    assert answers[2] == dict(seq=2, stopped=True)
    assert flow.state(tmp_path, dict(tab="t")) == dict(seq=2, running=False)
    # What was shown before the calculation is still there.
    assert rows(tmp_path, before, "paid")["total"] == 3

    started.clear()
    worker = threading.Thread(target=run, args=(3,))
    worker.start()
    assert started.wait(10)
    later = [threading.Thread(target=run, args=(4,)), threading.Thread(target=run, args=(1, "u"))]
    for thread in later:
        thread.start()
    worker.join(10)
    assert answers[3] == dict(seq=3, superseded=True)
    go.set()
    for thread in later:
        thread.join(10)
    assert answers[4]["scope"] == answers[1]["scope"] == "all"
    assert ask(tmp_path, steps, seq=4) == dict(seq=4, superseded=True)


def test_a_run_goes_first(tmp_path, monkeypatch):
    steps = project(tmp_path)
    started, go = threading.Event(), threading.Event()
    slow(monkeypatch, started, go)
    answers = []
    worker = threading.Thread(target=lambda: answers.append(ask(tmp_path, steps, "all")))
    worker.start()
    assert started.wait(10)
    with memory.running():
        worker.join(10)
        assert answers == [dict(seq=1, busy=True)]
        go.set()
        # Little is still calculated beside it. More waits.
        assert ask(tmp_path, steps, seq=2)["scope"] == "all"
        monkeypatch.setattr(step_input, "TINY", 1)
        assert ask(tmp_path, steps, seq=3) == dict(seq=3, busy=True)
    assert ask(tmp_path, steps, seq=4)["scope"] == "all"


def test_the_memory_limit(tmp_path):
    steps = project(tmp_path)
    with memory.override("1 MB"):
        assert ask(tmp_path, steps) == dict(seq=1, seen=1, memory=True)


def test_a_tab_is_forgotten(tmp_path, monkeypatch):
    steps = project(tmp_path)
    answer = ask(tmp_path, steps)
    monkeypatch.setattr(flow, "IDLE", -1)
    assert rows(tmp_path, answer, "paid") == {"gone": True}
    monkeypatch.setattr(flow, "IDLE", 600)
    monkeypatch.setattr(flow, "KEPT", 0)
    answer = ask(tmp_path, steps)
    assert rows(tmp_path, answer, "paid") == {"gone": True}


def test_the_requests_of_the_editor(tmp_path):
    steps = project(tmp_path)
    path = tmp_path / "job.yaml"
    path.write_text(JOB)
    token = server.request(path, "open", {}, tmp_path)["revision"]
    body = dict(tab="t", seq=time.time_ns(), read="auto", steps=steps, revision=token)
    answer = server.request(path, "flow", body, tmp_path, observed={})
    assert answer["results"]["paid"]["rows"] == 3
    shown = server.request(
        path, "flow_rows", dict(tab="t", seen=answer["seen"], key="paid"), tmp_path
    )
    assert shown["total"] == 3
    assert server.request(path, "flow_state", dict(tab="t"), tmp_path)["running"] is False
    assert server.request(path, "flow_stop", dict(tab="t", seq=1), tmp_path) == dict(ok=True)
    with pytest.raises(server.Changed):
        server.request(path, "flow", dict(body, revision="x"), tmp_path)


def test_the_reader_of_a_sample_is_unchanged(tmp_path, monkeypatch):
    """The command line goes on reading whole files."""
    project(tmp_path)
    monkeypatch.setattr(head, "parse", None)
    report = preview.verify(
        pipeline.compile_graph(pipeline.parse(JOB)), tmp_path, tmp_path, 2
    )
    assert report["steps"]["orders"]["rows"] == 2
    assert formats.read_file(Path(tmp_path / "orders.csv"), 2).num_rows == 2


def loaded(root, first, then, load="{from: a, mode: upsert, key: id}"):
    """A table of the first rows, and the steps which would load the next."""
    text = f"collect: {{a: a.csv}}\nserve: {{qa.a: {load}}}\n"
    (root / "job.yaml").write_text(text)
    (root / "a.csv").write_text(first)
    jobs.run(root, root / "job.yaml")
    (root / "a.csv").write_text(then)
    return pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]


FIRST = "id,amount,region\n1,10,n\n2,20,s\n3,30,\n"
THEN = "id,amount,region\n1,10,n\n2,25,s\n4,40,e\n"


def test_which_rows_of_a_table_change(tmp_path):
    steps = loaded(tmp_path, FIRST, THEN)
    answer = ask(tmp_path, steps)
    table = answer["results"]["publish"]
    assert table["views"] == dict(changes=2, same=2)
    assert (table["current"], table["after"]) == (3, 4)
    seen = rows(tmp_path, answer, "publish", "changes")
    assert seen["marks"] == ["changed", "added"]
    assert seen["rows"] == [["2", "25", "s"], ["4", "40", "e"]]
    assert seen["was"] == [{1: "20"}, None]
    assert all("was" not in c for c in seen["columns"])
    # A row which the file no longer has stays too.
    same = rows(tmp_path, answer, "publish", "same")
    assert sorted(r[0] for r in same["rows"]) == ["1", "3"]
    # Nothing was written, and the next answer has rows of its own.
    assert ask(tmp_path, steps, seq=2)["results"]["publish"]["current"] == 3
    assert rows(tmp_path, answer, "publish", "changes") == {"gone": True}


def test_a_replaced_table_needs_a_key_to_say_which_rows_change(tmp_path):
    steps = loaded(tmp_path, FIRST, THEN, "{from: a, mode: overwrite}")
    answer = ask(tmp_path, steps)
    assert answer["results"]["publish"]["views"] == dict(incoming=3)
    assert rows(tmp_path, answer, "publish", "incoming")["rows"][1] == ["2", "25", "s"]

    answer = ask(tmp_path, steps, seq=2, key="id")
    assert answer["results"]["publish"]["views"] == dict(changes=3, same=1)
    seen = rows(tmp_path, answer, "publish", "changes")
    assert seen["marks"] == ["changed", "added", "removed"]
    assert seen["rows"][2] == ["3", "30", None]


@pytest.mark.parametrize("tolerance, changed", [("0", 1), ("0.5", 0)])
def test_values_within_the_tolerance_are_the_same(tmp_path, tolerance, changed):
    steps = loaded(
        tmp_path, "id,amount\n1,10.5\n2,20.5\n", "id,amount\n1,10.5\n2,20.7\n",
        "{from: a, mode: overwrite}",
    )
    answer = ask(tmp_path, steps, key="id", tolerance=tolerance)
    assert answer["results"]["publish"]["comparison"]["changed"] == changed
    seen = rows(tmp_path, answer, "publish", "changes")
    assert len(seen["rows"]) == seen["total"] == changed


def test_columns_which_a_table_gets_and_loses(tmp_path):
    steps = loaded(
        tmp_path, FIRST, 'id,amount,note\n1,10,new\n', "{from: a, mode: overwrite}"
    )
    answer = ask(tmp_path, steps, key="id")
    seen = rows(tmp_path, answer, "publish", "changes")
    columns = {c["name"]: c for c in seen["columns"]}
    assert columns["note"]["was"] is None and "gone" not in columns["note"]
    assert columns["region"]["gone"] and "was" not in columns["amount"]


def test_the_rows_which_break_a_rule(tmp_path):
    steps = loaded(tmp_path, FIRST, THEN)
    steps["verify"] = dict(type="check", inputs=["a"], not_null=["region"], min_rows=9)
    steps["publish"]["inputs"] = ["verify"]
    (tmp_path / "a.csv").write_text(FIRST)
    answer = ask(tmp_path, steps)
    found = answer["results"]
    assert found["verify"]["state"] == "error"
    assert found["publish"] == found["publish"] | dict(state="blocked", by="verify")
    seen = rows(tmp_path, answer, "verify", "failed")
    # A number of rows is no rule which a row can break.
    assert (seen["marks"], seen["rows"]) == (["not_null"], [["3", "30", None]])
    assert found["a"]["state"] == "ok"


def test_a_large_table_waits_until_it_is_asked_for(tmp_path, monkeypatch):
    steps = loaded(tmp_path, FIRST, THEN)
    monkeypatch.setattr(flow, "table_size", lambda *_: step_input.SMALL + 1)
    found = ask(tmp_path, steps)["results"]
    assert found["publish"] == dict(state="deferred", why="large_table")
    assert found["a"]["rows"] == 3
    whole = ask(tmp_path, steps, "all", seq=2)
    assert whole["results"]["publish"]["views"] == dict(changes=2, same=2)


def test_a_nested_value_is_the_json_it_was(tmp_path):
    text = "collect: {a: a.jsonl}\nserve: {qa.a: {from: a, mode: overwrite}}\n"
    (tmp_path / "a.jsonl").write_text('{"id": 1, "tags": [{"n": "가"}], "none": null}\n')
    steps = pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]
    answer = ask(tmp_path, steps)
    assert rows(tmp_path, answer, "a")["rows"][0][1] == '[{"n":"가"}]'
