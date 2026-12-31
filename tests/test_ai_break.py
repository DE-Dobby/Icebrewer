"""Faults found by trying to break the drafts of AI jobs."""

# ruff: noqa: F811

import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest
from test_ai_job import (  # noqa: F401  (fixtures)
    JOB,
    ORDERS,
    SERVE,
    TRANSFORM,
    block,
    call,
    create,
    fake,
    finish,
    job_body,
    run_job,
    free,
    shop,
    tree,
    until,
)

from icebrewer import ai_bounded, ai_calc, ai_draft, ai_job, ai_keep, ai_sources, pipeline, preview
from icebrewer import browse, project_files
from icebrewer.integrity import RULES


def draft_of(shop, fake, transform, serve=None, request="do it", files=("orders.csv",)):
    serve = serve or "serve:\n  s.t: {from: x, mode: overwrite}\n"
    fake.say(block("name: j\ntransform:\n", transform, "\n", serve))
    found = finish(shop, create(request, *files, only_chosen=True))
    assert found["state"] == "ready", found
    return found["draft"]


@pytest.mark.parametrize(
    "load, columns",
    [
        ("skip: [amount]", ["order_date", "n"]),
        ("columns: {total: {from: amount}}", ["order_date", "total", "n"]),
    ],
)
def test_a_target_shows_the_columns_the_table_gets(shop, fake, load, columns):
    draft = draft_of(
        shop, fake,
        "  x: {from: orders, group_by: order_date, "
        "metrics: {amount: SUM(amount), n: COUNT(*)}}",
        f"serve:\n  s.t: {{from: x, mode: overwrite, {load}}}\n",
    )
    (target,) = draft["targets"]
    assert [c["name"] for c in target["columns"]] == columns
    assert set(target["totals"]) == set(columns) - {"order_date"}
    assert len(target["sample"][0]) == len(columns)


@pytest.mark.parametrize(
    "operation",
    [
        "sql: 'SELECT * FROM range(0, 100000000000)'",
        "sql: 'SELECT unnest(generate_series(1, 2000000000)) AS a FROM orders'",
        "sql: 'SELECT repeat(''x'', 2000000000) AS a FROM orders'",
        "sql: 'SELECT repeat(repeat(''x'', 9999), 9999) AS a FROM orders'",
        "sql: 'SELECT array_repeat(amount, 500000000) AS a FROM orders'",
        "sql: 'SELECT lpad(''a'', amount * 100000000) AS a FROM orders'",
        "sql: 'WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n FROM r) "
        "SELECT count(*) AS c FROM r'",
        "filter: 'length(repeat(''x'', 1000000000)) > amount'",
    ],
)
def test_sql_which_has_no_end_is_not_calculated(shop, fake, operation):
    fake.say(block(
        f"name: j\ntransform:\n  x: {{from: orders, {operation}}}\n",
        "serve:\n  s.t: {from: x, mode: overwrite}\n",
    ))
    found = finish(shop, create(only_chosen=True))
    assert found["state"] == "refused", found


def test_a_small_padding_is_allowed(shop, fake):
    draft_of(
        shop, fake,
        "  x: {from: orders, sql: \"SELECT lpad(CAST(order_id AS VARCHAR), 5, '0') AS code FROM orders\"}",
    )


def test_a_fault_inside_the_engine_is_an_error(shop, monkeypatch):
    class PanicException(BaseException):
        pass

    def panic(*args, **kwargs):
        raise PanicException("offset overflow")

    monkeypatch.setattr(preview, "verify", panic)
    with pytest.raises(ai_draft.Rejected):
        ai_calc.calculate_here(
            {"x": {"type": "file", "path": "orders.csv"}}, shop, shop
        )


def test_a_calculating_process_which_dies_ends_the_request(shop, fake, monkeypatch):
    monkeypatch.setattr(ai_bounded, "_START", "import os; os._exit(3)")
    found = finish(shop, create())
    assert found["state"] == "failed", found


@pytest.mark.parametrize(
    "transform, question",
    [
        ("  x: {from: orders, filter: \"status != 'refunded' AND amount > 0\"}", "filter:x"),
        ("  x: {from: orders, filter: \"order_date >= '2025-03-01'\"}", "filter:x"),
        ("  x: {from: orders, filter: \"amount > 10\"}", "filter:x"),
        ("  x: {from: orders, dedupe: customer_id}", "dedupe:x"),
        ("  x: {join: [orders, customers], by: customer_id, how: right}", "partner:x"),
    ],
)
def test_rows_left_out_by_a_guess_are_asked(shop, fake, transform, question):
    draft = draft_of(shop, fake, transform, files=("orders.csv", "customers.csv"))
    assert question in [q["id"] for q in draft["questions"]], draft["questions"]


def test_a_query_which_leaves_rows_out_is_said(shop, fake):
    draft = draft_of(
        shop, fake,
        "  x: {from: orders, sql: \"SELECT * FROM orders WHERE status = 'paid' LIMIT 2\"}",
    )
    assert any("LIMIT 2" in note for note in draft["notes"]), draft["notes"]


@pytest.mark.parametrize("request_", ["Change the report", "update the sales report"])
def test_a_mode_nobody_said_is_asked(shop, fake, request_):
    draft = draft_of(
        shop, fake, "  x: {from: orders, filter: \"status = 'paid'\"}",
        "serve:\n  s.t: {from: x, mode: append}\n", request=request_,
    )
    assert "mode:publish" in [q["id"] for q in draft["questions"]]


def test_a_rule_is_judged_over_what_the_table_already_holds(shop, fake, monkeypatch):
    job = (
        "name: j\ncollect:\n  orders: orders.csv\nserve:\n  s.t: {from: orders, "
        "mode: append, check: {unique: order_id}}\n"
    )
    (shop / "daily.yaml").write_text(job)
    run_job(shop, monkeypatch)
    fake.say(block(
        "name: j\nserve:\n  s.t: {from: orders, mode: append, check: {unique: order_id}}\n"
    ))
    body = create("again", only_chosen=True)
    body["job"] = dict(filename="other.yaml", fresh=True)
    found = finish(shop, body)
    assert found["state"] == "ready", found
    # The table is there and is not this job's: left alone until chosen.
    (held,) = [q for q in found["draft"]["questions"] if q["id"].startswith("held:")]
    assert found["draft"]["targets"][0]["table"] == "s.t_2", found["draft"]["targets"]
    found = call(shop, "choose", dict(id=found["id"], question=held["id"], choice="new"))
    (check,) = found["draft"]["targets"][0]["checks"]
    assert not check["ok"], check


def repair(shop, fake, old, new, use):
    (shop / "orders_old.csv").write_text(old)
    (shop / "orders.csv").write_text(new)
    fake.say(block(TRANSFORM.replace("SUM(amount)", f"SUM({use})"), SERVE))
    found = finish(shop, job_body(shop, "repair"))
    assert found["state"] == "ready", found
    return found["draft"]["evidence"]


def table_of(header, *columns):
    lines = [header]
    for i in range(1, 9):
        values = ",".join(str(column(i)) for column in columns)
        lines.append(f"{i},1,2026-03-0{1 + i % 3},paid,{values}")
    return "\n".join(lines) + "\n"


HEADER = "order_id,customer_id,order_date,status,"


@pytest.mark.parametrize(
    "net, use, said",
    [
        (lambda i: i * 10, "gross", "net agrees just as often"),
        (lambda i: i * 10, "net", "gross agrees just as often"),
        (lambda i: i * 10 + (i < 3), "net", "gross agrees more often, in 8 of 8"),
    ],
)
def test_evidence_says_what_it_does_not_prove(shop, fake, net, use, said):
    evidence = repair(
        shop, fake,
        table_of(HEADER + "amount", lambda i: i * 10),
        table_of(HEADER + "net,gross", net, lambda i: i * 10),
        use,
    )
    assert said in evidence["message"], evidence["message"]
    assert set(evidence["pairs"][0]) == {
        "old", "new", "key", "source", "compared", "equal", "sample"
    }


def test_evidence_of_rows_without_values_is_not_proof(shop, fake):
    amount = lambda i: 5 * i if i == 1 else ""
    evidence = repair(
        shop, fake,
        table_of(HEADER + "amount", amount),
        table_of(HEADER + "total", amount),
        "total",
    )
    assert "too few" in evidence["message"], evidence["message"]


def test_evidence_of_a_result_counts_groups_which_read_the_column(
    shop, fake, monkeypatch
):
    (shop / "daily.yaml").write_text(COUNTED)
    run_job(shop, monkeypatch)
    (shop / "orders.csv").write_text(ORDERS.replace("status,amount", "status,total"))
    fake.say(block(
        TRANSFORM.replace("SUM(amount)", "SUM(total)"), SERVE))
    found = finish(shop, job_body(shop, "repair", text=COUNTED))
    evidence = found["draft"]["evidence"]
    assert evidence["kind"] == "result", evidence
    assert [p["new"] for p in evidence["pairs"]] == ["sales"]
    assert "compared with the result of the draft: 3" in evidence["message"]


COUNTED = JOB.replace("{sales: SUM(amount)}", "{sales: SUM(amount), orders_count: COUNT(*)}")


@pytest.mark.parametrize(
    "header, values",
    [
        ("memo", ["김민수", "이영희"]),
        ("memo", ["남궁민수", "선우진희"]),
        ("memo", ["김민수 님", "이영희 님"]),
        ("memo", ["Kim, Minsu", "Lee, Younghee", "Park, Cheolsu"]),
        ("memo", ["서울특별시 강남구 테헤란로 12", "경기 성남시 분당구 판교로 3"]),
        ("memo", ["123 Main Street", "9 Oak Ave"]),
        ("memo", ["+1 415 555 1234", "+44 20 7946 0958"]),
        ("memo", ["010.1234.5678", "(02) 123-4567"]),
        ("memo", ["9001011234567", "900101 1234567"]),
        ("recipient", ["qzal", "qzbo"]),
        ("cust_nm", ["qzal", "qzbo"]),
        ("우편번호", ["06236", "48099"]),
    ],
)
def test_personal_values_of_any_column_stay_here(shop, fake, header, values):
    rows = "".join(f'{i},"{values[i % len(values)]}"\n' for i in range(12))
    (shop / "people.csv").write_text(f'id,"{header}"\n' + rows)
    shown = call(shop, "preview", create("x", "people.csv", only_chosen=True))
    assert not [v for v in values if v in shown["text"]], shown["text"]


def test_words_of_a_state_are_still_told(shop, fake):
    values = ["배송중", "주문중", "결제완료"]
    rows = "".join(f"{i},{values[i % 3]}\n" for i in range(12))
    (shop / "states.csv").write_text("id,상태\n" + rows)
    shown = call(shop, "preview", create("x", "states.csv", only_chosen=True))
    assert all(v in shown["text"] for v in values)


def test_another_source_is_offered_only_where_it_can_be_read(shop, fake):
    (shop / "clients.csv").write_text("customer_id,city\n1,Ulsan\n2,Jeju\n")
    (shop / "codes.csv").write_text("customer_id,city\n1,5\n2,6\n")
    draft = draft_of_offered(
        shop, fake,
        "  j: {join: [orders, customers], by: customer_id}\n"
        "  x: {from: j, sql: \"SELECT city, amount FROM j WHERE city <> 'zz'\"}",
    )
    (asked,) = [q for q in draft["questions"] if q["id"] == "source:customers"]
    offered = [o["id"] for o in asked["options"]]
    assert "other:clients" in offered and "other:codes" not in offered, offered


def draft_of_offered(shop, fake, transform):
    fake.say(block(
        "name: j\ntransform:\n", transform, "\n",
        "serve:\n  s.t: {from: x, mode: overwrite}\n",
    ))
    found = finish(shop, create("by city"))
    assert found["state"] == "ready", found
    return found["draft"]


def test_subtracting_refunds_changes_the_amounts_only(shop, fake):
    draft_of_offered(
        shop, fake,
        "  p: {from: orders, filter: \"status = 'paid'\"}\n"
        "  x:\n    from: p\n    group_by: customer_id\n"
        "    metrics: {s: SUM(amount), n: COUNT(*), top: MAX(amount)}",
    )
    found = finish(shop, create("by customer", only_chosen=True))
    drafted = sample(found["draft"])
    asked = next(q for q in found["draft"]["questions"] if q["id"] == "filter:p")
    assert "net" in [o["id"] for o in asked["options"]]
    net = call(shop, "choose", dict(id=found["id"], question="filter:p", choice="net"))
    after = sample(net["draft"])
    for key, row in drafted.items():
        assert after[key][1:] == row[1:]
    assert after["2"][0] == str(int(drafted["2"][0]) - 40)


def sample(draft):
    return {row[0]: row[1:] for row in draft["targets"][0]["sample"]}


def test_refunds_are_not_offered_where_a_sum_would_add_them(shop, fake):
    draft = draft_of_offered(
        shop, fake,
        "  p: {from: orders, filter: \"status = 'paid'\"}\n"
        "  x: {from: p, group_by: customer_id, "
        "metrics: {s: SUM(amount), t: SUM(amount * 2)}}",
    )
    asked = next(q for q in draft["questions"] if q["id"] == "filter:p")
    assert "net" not in [o["id"] for o in asked["options"]]


@pytest.mark.parametrize(
    "request_, condition, asked",
    [
        ("paid orders", "status = 'paid'", False),
        ("over 10", "amount > 10", False),
        ("over 100", "amount > 10", True),
        ("exclude paid orders", "status = 'paid'", True),
        ("paid orders", "status != 'paid'", True),
        ("exclude paid orders", "status != 'paid'", False),
    ],
)
def test_a_value_which_was_named_the_other_way_round_is_asked(
    shop, fake, request_, condition, asked
):
    draft = draft_of(
        shop, fake, f"  x: {{from: orders, filter: \"{condition}\"}}", request=request_
    )
    assert ("filter:x" in [q["id"] for q in draft["questions"]]) is asked


@pytest.mark.parametrize(
    "sql, said",
    [
        ("SELECT o.order_id FROM orders o JOIN customers c USING (customer_id)", True),
        ("SELECT o.order_id FROM orders o LEFT JOIN customers c USING (customer_id)", False),
        ("SELECT order_id FROM orders UNION SELECT customer_id FROM customers", True),
        ("SELECT order_id FROM orders UNION ALL SELECT customer_id FROM customers", False),
    ],
)
def test_rows_a_join_of_sql_drops_are_said(shop, fake, sql, said):
    draft = draft_of(
        shop, fake,
        f"  x: {{from: [orders, customers], sql: \"{sql}\"}}",
        files=("orders.csv", "customers.csv"),
    )
    assert any(sql[:40] in note for note in draft["notes"]) is said, draft["notes"]


@pytest.mark.parametrize("name", ["o.csv", "missing.csv"])
@pytest.mark.parametrize("relative", [False, True])
def test_where_a_file_outside_the_project_lies_is_not_told(
    shop, fake, tmp_path, name, relative
):
    outside = tmp_path / "private-folder"
    outside.mkdir()
    (outside / "o.csv").write_text(ORDERS)
    path = f"../private-folder/{name}" if relative else str(outside / name)
    text = (
        f"name: j\ncollect:\n  orders: '{path}'\n"
        "serve:\n  s.t: {from: orders, mode: overwrite}\n"
    )
    fake.say(block("name: j\nserve:\n  s.t: {from: orders, mode: append}\n"))
    finish(shop, job_body(shop, "change_job", "add below", text=text))
    assert fake.seen
    for body in fake.seen:
        said = "".join(m["content"] for m in body["messages"])
        assert "private-folder" not in said and str(tmp_path) not in said


CROSS = "  x: {from: orders, sql: 'SELECT a.order_id FROM orders a, orders b, orders c'}"
GROWN = (
    "  x: {from: orders, sql: \"WITH a0 AS (SELECT concat(status, 'xxxxxxxxxxxxxxxx') "
    "AS c FROM orders)"
    + "".join(f", a{i} AS (SELECT concat(c, c) AS c FROM a{i - 1})" for i in range(1, 22))
    + " SELECT c FROM a21\"}"
)


@pytest.mark.parametrize("reason, transform", [("time", CROSS), ("memory", GROWN)])
def test_a_draft_too_large_to_calculate_is_shown_unchecked(
    shop, fake, monkeypatch, tmp_path, reason, transform
):
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    rows = "".join(f"{i},1,2026-03-01,paid,{i}\n" for i in range(2000))
    (shop / "orders.csv").write_text(ORDERS.splitlines()[0] + "\n" + rows)
    monkeypatch.setattr(ai_bounded, "SECONDS", 6 if reason == "time" else 60)
    if reason == "memory":
        monkeypatch.setattr(ai_bounded, "limit", lambda root: ai_bounded.LEAST)
    before = tree(shop)
    draft = draft_of(shop, fake, transform, (
        "serve:\n  s.t: {from: x, mode: overwrite, check: {not_null: [c]}}\n"
    ))
    assert draft["not_calculated"] == reason
    assert {n["state"] for n in draft["nodes"].values()} == {"not_calculated"}
    (target,) = draft["targets"]
    assert (target["rows"], target["sample"], target["checks"]) == (None, [], [])
    assert draft["notes"] and tree(shop) == before
    assert not list(temporary.iterdir())


def test_cancel_ends_the_calculating_process(shop, fake, monkeypatch):
    rows = "".join(f"{i},1,2026-03-01,paid,{i}\n" for i in range(3000))
    (shop / "orders.csv").write_text(ORDERS.splitlines()[0] + "\n" + rows)
    fake.say(block("name: j\ntransform:\n", CROSS, "\nserve:\n  s.t: {from: x, mode: overwrite}\n"))
    found = call(shop, "start", create(only_chosen=True))
    until(lambda: call(shop, "poll", dict(id=found["id"]))["step"] == "calculating")
    time.sleep(1)
    call(shop, "cancel", dict(id=found["id"]))
    until(free, 5)


GUARDED = """name: j

collect:
  orders: orders.csv

transform:
  paid: {from: orders, filter: "status = 'paid'"}
  once: {from: paid, dedupe: order_id}

serve:
  s.t:
    from: once
    mode: upsert
    key: order_id
    check: {unique: order_id, not_null: [amount]}
"""
BARE = "name: j\nserve:\n  s.t: {from: orders, mode: append}\n"


def changed(shop, fake, answer, request="change it", text=GUARDED):
    fake.say(block(answer))
    body = job_body(shop, "change_job", request, text=text)
    found = finish(shop, body)
    assert found["state"] == "ready", found
    return found


def test_what_a_change_removes_unasked_is_asked_and_kept(shop, fake):
    found = changed(shop, fake, BARE)
    draft = found["draft"]
    asked = {q["id"]: q for q in draft["questions"] if q["id"].startswith("keep:")}
    assert set(asked) == {
        "keep:paid", "keep:once", "keep:publish:unique", "keep:publish:not_null",
    }, draft
    # The mode and its key are one question, of how the table is written.
    (held,) = [q for q in draft["questions"] if q["id"].startswith("held:")]
    # Keeping all would leave the job as it is: nothing is preselected.
    assert held["selected"] is None, held
    assert all(q["selected"] is None for q in asked.values()), asked
    for name in asked:
        kept = call(shop, "choose", dict(id=found["id"], question=name, choice="keep"))
    kept = call(shop, "choose", dict(id=found["id"], question=held["id"], choice="old"))
    draft = kept["draft"]
    steps = draft["steps"]
    assert steps["paid"]["condition"] == "status = 'paid'" and "once" in steps
    assert steps["publish"]["key"] == "order_id"
    assert draft["targets"][0]["rows"] == 4
    for name in asked:
        dropped = call(shop, "choose", dict(id=found["id"], question=name, choice="drop"))
        assert dropped["state"] == "ready", (name, dropped)
    dropped = call(shop, "choose", dict(
        id=found["id"], question=held["id"], choice="new"
    ))
    assert dropped["state"] == "ready", dropped
    last = dropped["draft"]
    assert "paid" not in last["steps"] and "once" not in last["steps"]
    assert last["targets"][0]["rows"] == 6
    assert last["steps"]["publish"]["mode"] == "append"


def test_what_the_request_spoke_of_is_not_asked(shop, fake):
    found = changed(
        shop, fake, BARE,
        "append every row: no filter, no duplicate removal and no check",
    )
    assert not [q for q in found["draft"]["questions"] if q["id"].startswith("keep:")]


def test_what_cannot_be_kept_is_said(shop, fake):
    answer = (
        "name: j\ntransform:\n  x: {from: orders, sql: 'SELECT order_id FROM orders'}\n"
        "serve:\n  s.t: {from: x, mode: overwrite}\n"
    )
    draft = changed(shop, fake, answer)["draft"]
    # It is asked like everything else, kept, and said why it cannot be had.
    (kept,) = [q for q in draft["questions"] if q["id"] == "keep:paid"]
    assert kept["selected"] == "keep" and "status = 'paid'" in kept["text"]
    assert draft["careful"], draft


AMOUNTS = (
    "order_id,day,amount,total_amount\n"
    "1,2026-03-01,10,11\n2,2026-03-01,20,22\n3,2026-03-02,30,33\n"
)


def amounts(shop, fake, request, column="amount"):
    (shop / "sales.csv").write_text(AMOUNTS)
    fake.say(block(
        f"name: j\ntransform:\n  x: {{from: sales, group_by: day, metrics: {{s: SUM({column})}}}}\n",
        "serve:\n  s.t: {from: x, mode: overwrite}\n",
    ))
    found = finish(shop, create(request, "sales.csv", only_chosen=True))
    assert found["state"] == "ready", found
    return found


@pytest.mark.parametrize(
    "request_, column, asked",
    [
        ("sum of amount by day", "amount", True),
        ("sum of amounts by day", "total_amount", True),
        ("total amount by day", "total_amount", False),
        ("total_amount by day", "total_amount", False),
        ("sales by day", "amount", False),
    ],
)
def test_two_columns_of_one_measure_are_asked(shop, fake, request_, column, asked):
    found = amounts(shop, fake, request_, column)
    ids = [q["id"] for q in found["draft"]["questions"]]
    assert (f"which:{column}" in ids) is asked, ids


def test_the_other_column_can_be_chosen(shop, fake):
    found = amounts(shop, fake, "amount by day")
    other = call(shop, "choose", dict(
        id=found["id"], question="which:amount", choice="total_amount"
    ))
    assert other["draft"]["targets"][0]["totals"]["s"] == "66", other


def test_a_choice_which_cannot_be_calculated_is_not_offered(shop, fake):
    rows = "".join(f"{i},1,2026-03-01,paid,{i}\n" for i in range(1, 4))
    (shop / "orders.csv").write_text(
        ORDERS.splitlines()[0] + "\n" + rows + "9,1,2026-03-01,paid,x\n"
    )
    draft = draft_of(
        shop, fake,
        "  p: {from: orders, filter: \"amount != 'x'\"}\n"
        "  x: {from: p, sql: 'SELECT CAST(amount AS BIGINT) AS a FROM p'}",
    )
    (asked,) = [q for q in draft["questions"] if q["id"] == "filter:p"]
    assert [o["id"] for o in asked["options"]] == ["drafted"], asked


def test_a_swapped_source_with_repeated_keys_is_asked_again(shop, fake):
    (shop / "twice.csv").write_text(
        "customer_id,city,seen\n1,Ulsan,2026-01-01\n1,Jeju,2026-02-01\n2,Jeju,2026-01-01\n"
    )
    fake.say(block(
        "name: j\ntransform:\n  j: {join: [orders, customers], by: customer_id}\n",
        "  x: {from: j, sql: 'SELECT order_id, city FROM j'}\n",
        "serve:\n  s.t: {from: x, mode: overwrite}\n",
    ))
    (shop / "customers.csv").write_text(
        "customer_id,city,seen\n1,Seoul,2026-01-01\n2,Busan,2026-01-01\n"
    )
    found = finish(shop, create("orders with city"))
    before = [q["id"] for q in found["draft"]["questions"]]
    assert "repeat:j" not in before
    swap = lambda o: call(shop, "choose", dict(
        id=found["id"], question="source:customers", choice=o
    ))["draft"]
    other = swap("other:twice")
    assert "repeat:j" in [q["id"] for q in other["questions"]], other["questions"]
    every = call(shop, "choose", dict(id=found["id"], question="repeat:j", choice="all"))
    assert every["state"] == "ready", every
    assert [q["id"] for q in swap("use")["questions"]] == before


HEADLESS = "1001,kim@example.com,Kim Minsu,2026-03-01,70\n1002,lee@example.com,Lee Sora,2026-03-02,30\n"


def test_the_first_row_of_a_file_without_header_is_not_sent(shop, fake):
    (shop / "bare.csv").write_text(HEADLESS)
    body = create("sum by day", "bare.csv", only_chosen=True)
    shown = call(shop, "preview", body)
    for value in ("kim@example.com", "Kim Minsu", "1001", "2026-03-01", '"70"'):
        assert value not in shown["text"], shown["text"]
    assert "bare_column_4" in shown["text"] and "no header row" in shown["text"]
    fake.say(block(
        "name: j\ntransform:\n  x: {from: bare, group_by: bare_column_4, "
        "metrics: {s: SUM(bare_column_5)}}\n",
        "serve:\n  s.t: {from: x, mode: overwrite}\n",
    ))
    found = finish(shop, body)
    assert found["state"] == "ready", found
    # The first row is read as the header, as the note says.
    assert found["draft"]["targets"][0]["totals"]["s"] == "30", found["draft"]
    assert any("bare.csv" in n for n in found["draft"]["notes"])


@pytest.mark.parametrize(
    "header, neutral",
    [
        ("id,day,amount", False),
        ("product,2025,2026", False),
        (",name,city", False),
        ("17,day,amount", True),
        ("a,2026-03-01,b", True),
        ("a,b@example.com,c", True),
        (",,c", True),
        ("paid,paid,c", True),
    ],
)
def test_which_names_look_like_data(header, neutral):
    step = dict(type="file", path="a.csv")
    assert ai_sources.headerless(step, header.split(",")) is neutral


def test_what_would_be_sent_says_that_hiding_is_a_guess(shop, fake):
    shown = call(shop, "preview", create("rows", "orders.csv"))
    assert "guess" in shown["note"] and "exactly" in shown["note"]


def test_what_is_icebrewers_own_is_no_data(shop, fake, monkeypatch):
    shared = shop / "shared"
    shared.mkdir(mode=0o700)
    (shared / "memory.json").write_text('[{"choice": "normal"}]')
    (shop / "other").mkdir()
    (shop / "other" / "memory.json").write_text('[{"gib": 8}]')  # A person's own.
    monkeypatch.setenv("ICEBREWER_SHARED", str(shared))
    body = create("rows", "orders.csv")
    shown = call(shop, "preview", body)
    assert "shared/memory.json" not in shown["text"], shown["text"]
    assert not any("shared/" in str(a) for a in shown["also"])
    assert "other/memory.json" in shown["text"]
    listed = [f["path"] for f in call(shop, "sources", body)["files"]]
    assert "shared/memory.json" not in listed and "other/memory.json" in listed
    refused = call(shop, "preview", create("rows", "shared/memory.json"))
    assert refused.get("error") or refused.get("state") == "failed", refused


def test_the_model_says_whether_its_address_is_private(shop, fake):
    body = create("rows", "orders.csv")
    assert call(shop, "preview", body)["model"]["private"] is True
    listed = call(shop, "sources", body)
    assert all(c["private"] for c in listed["connections"]), listed


def repeating(shop, fake, how):
    (shop / "tiers.csv").write_text(
        "customer_id,tier,seen\n1,a,2026-01-01\n2,a,2026-01-01\n2,b,2026-02-01\n"
    )
    fake.say(block(
        "name: j\ntransform:\n"
        f"  j: {{join: [orders, tiers], by: {how}}}\n"
        "  g: {from: j, group_by: order_date, metrics: {total: SUM(amount)}}\n",
        "serve:\n  s.t: {from: g, mode: overwrite}\n",
    ))
    found = finish(shop, create("sum by day", "orders.csv", "tiers.csv", only_chosen=True))
    assert found["state"] == "ready", found
    return found["draft"]


def test_a_total_which_grows_by_repeated_keys_is_marked_with_both_totals(shop, fake):
    draft = repeating(shop, fake, "customer_id")
    first = draft["questions"][0]
    assert first["id"] == "repeat:j" and first["important"], draft["questions"]
    grown = int(draft["targets"][0]["totals"]["total"])
    once = 100 + 40 + 5 + 30 + 90  # customers 1 and 2
    assert f"{once:,}" in first["note"] and f"{grown:,}" in first["note"]
    assert grown > once
    assert not any(q["important"] for q in draft["questions"][1:])


def test_a_join_which_names_the_key_of_each_side_alike_is_read(shop, fake):
    draft = repeating(shop, fake, "{left: customer_id, right: customer_id}")
    assert draft["steps"]["j"]["key"] == "customer_id"


def test_an_option_of_the_columns_which_cannot_be_calculated_is_not_offered(
    shop, fake, monkeypatch
):
    text = (
        "name: j\ncollect:\n  orders: orders.csv\n"
        "serve:\n  s.t: {from: orders, mode: upsert, key: order_id}\n"
    )
    (shop / "daily.yaml").write_text(text)
    run_job(shop, monkeypatch)
    answer = (
        "name: j\ntransform:\n"
        "  g: {from: orders, group_by: order_date, metrics: {total: SUM(amount)}}\n"
        "serve:\n  s.t: {from: g, mode: create}\n"
    )
    found = changed(shop, fake, answer, text=text)
    for item in found["draft"]["questions"]:
        if item["id"].startswith("columns:"):
            for option in item["options"]:
                got = call(shop, "choose", dict(
                    id=found["id"], question=item["id"], choice=option["id"]
                ))
                assert "error" not in got, (option, got)


def test_numbers_in_sentences_have_commas():
    assert "1,248" in ai_job.word("ko", "aiEvidenceRows", count=1248)


@pytest.mark.parametrize(
    "missing, other, offered",
    [("amount", "price", True), ("amount", "order_id", False),
     ("amount", "customer_id", False), ("amount", "note", False),
     ("amount", "shop", False)],
)
def test_only_a_fitting_column_can_stand_for_the_one_gone(missing, other, offered):
    new = pa.table(dict(
        total=[1], price=[2], order_id=[3], customer_id=[4], note=["x"], shop=[5]
    )).schema
    setup = SimpleNamespace(
        before=SimpleNamespace(data=dict(a=SimpleNamespace(schema=new))),
        now=dict(g=dict(type="aggregate", group_by="shop", inputs=["a"])),
    )
    source = dict(old=pa.schema([(missing, pa.int64())]))
    assert ai_job.could_be(setup, "a", source, missing, "total", other, {}) is offered


def chosen_of(shop, found, question, choice=None, **more):
    body = dict(id=found["id"], question=question, **more)
    if choice is not None:
        body["choice"] = choice
    done = call(shop, "choose", body)
    assert done["state"] == "ready" and "error" not in done, done
    return {q["id"]: q for q in done["draft"]["questions"]}


def test_the_note_of_a_filter_counts_for_the_choice_in_force(shop, fake):
    fake.say(block(
        "name: j\ntransform:\n  p: {from: orders, filter: \"status = 'paid'\"}\n"
        "  g: {from: p, group_by: order_date, metrics: {total: SUM(amount)}}\n",
        "serve:\n  s.t: {from: g, mode: overwrite}\n",
    ))
    found = finish(shop, create("sum by day", "orders.csv", only_chosen=True))
    assert "2" in {q["id"]: q for q in found["draft"]["questions"]}["filter:p"]["note"]
    assert chosen_of(shop, found, "filter:p", "all")["filter:p"]["note"] is None
    assert "1" in chosen_of(shop, found, "filter:p", "net")["filter:p"]["note"]
    assert "2" in chosen_of(shop, found, "filter:p", "drafted")["filter:p"]["note"]


def test_the_counts_of_questions_follow_the_choices_in_others(shop, fake):
    (shop / "tiers.csv").write_text(
        "customer_id,tier,seen\n1,a,2026-01-01\n2,a,2026-01-01\n2,b,2026-02-01\n"
    )
    fake.say(block(
        "name: j\ntransform:\n  p: {from: orders, filter: \"status = 'paid'\"}\n"
        "  j: {join: [p, tiers], by: customer_id, how: left}\n",
        "serve:\n  s.t: {from: j, mode: overwrite}\n",
    ))
    found = finish(shop, create("orders with tiers", "orders.csv", "tiers.csv", only_chosen=True))
    before = {q["id"]: q for q in found["draft"]["questions"]}
    assert "partner:j" in before and "empty:publish:tier" not in before, before
    assert "1" in before["partner:j"]["text"]
    every = chosen_of(shop, found, "filter:p", "all")
    # Customer 9 is in the paid rows already: still one row without partner.
    assert every["partner:j"]["text"] == before["partner:j"]["text"]
    assert every["filter:p"]["note"] is None
    grown, again = before["repeat:j"]["note"], every["repeat:j"]["note"]
    assert grown != again and "300" not in again, (grown, again)
    latest = chosen_of(shop, found, "repeat:j", "latest")
    assert latest["repeat:j"]["note"] != again and "1" in latest["repeat:j"]["note"]
    assert chosen_of(shop, found, "repeat:j", "all")["repeat:j"]["note"] == again


def test_a_partner_question_with_no_rows_left_is_not_asked(shop, fake):
    fake.say(block(
        "name: j\ntransform:\n  p: {from: orders, filter: \"amount != 70\"}\n"
        "  j: {join: [p, customers], by: customer_id, how: left}\n",
        "serve:\n  s.t: {from: j, mode: overwrite}\n",
    ))
    (shop / "customers.csv").write_text("customer_id,city\n1,Seoul\n2,Busan\n")
    found = finish(shop, create("orders with city", "orders.csv", "customers.csv", only_chosen=True))
    assert "partner:j" not in {q["id"] for q in found["draft"]["questions"]}
    every = chosen_of(shop, found, "filter:p", "all")
    assert every["filter:p"]["note"] is None


def test_the_note_of_a_table_follows_the_typed_name(shop, fake):
    (shop / "daily.yaml").write_text(
        "name: j\ncollect:\n  orders: orders.csv\n"
        "serve:\n  s.there: {from: orders, mode: overwrite}\n"
    )
    assert subprocess.run(
        [sys.executable, "-c", "from icebrewer.cli import main; main()",
         "run", "daily.yaml"], cwd=shop, capture_output=True,
    ).returncode == 0
    fake.say(block("name: j\n", "serve:\n  s.t: {from: orders, mode: overwrite}\n"))
    found = finish(shop, create("rows", "orders.csv", only_chosen=True))
    assert {q["id"]: q for q in found["draft"]["questions"]}["table:publish"]["note"] is None
    taken = chosen_of(shop, found, "table:publish", value="s.there")
    assert "s.there" in taken["table:publish"]["note"]
    assert chosen_of(shop, found, "table:publish", value="s.new")["table:publish"]["note"] is None


def test_every_key_of_the_job_reference_is_one_the_keeping_knows():
    """A key added to the product has to be said here and in ai_keep."""
    unknown = ai_keep.known() - set(ai_keep.SPOKEN) - set(ai_keep.KIND)
    assert not unknown - set(ai_keep.ASKED), unknown
    reference = (Path(__file__).parents[1] / "docs" / "reference.md").read_text("utf-8")
    written = set(re.findall(r"(?m)^\s+(?:- )?([a-z_]+):", "\n".join(
        re.findall(r"```ya?ml\n(.*?)```", reference, re.S)
    )))
    of_the_job = set(pipeline.SECTIONS) | set(RULES)
    for key in ai_keep.known() & written:
        assert key in ai_keep.SPOKEN or key in ai_keep.KIND or key in ai_keep.ASKED
    assert {"new_columns", "retry", "max_back"} <= ai_keep.known() | of_the_job


def test_a_key_nobody_listed_is_kept_too():
    old = dict(mode="overwrite", later_key=3, **{"from": "a"})
    new, put = ai_keep.keep(old, {"mode": "overwrite", "from": "a"}, "x", "serve.t", True)
    assert new["later_key"] == 3 and put == [("serve.t", "later_key")]


KEPT_LINES = """name: j
retry: {times: 3, wait: 5m}
collect:
  orders: orders.csv
  tiers: tiers.csv
transform:
  j: {join: [orders, tiers], by: customer_id, how: left, take: [tier]}
serve:
  s.t:
    from: j
    mode: overwrite
    new_columns: add
    columns: {amount: {type: "decimal(18,2)"}}
    skip: [status]
"""


@pytest.mark.parametrize("mode", ["change_job", "change_step"])
def test_a_line_the_answer_left_out_stays(shop, fake, mode):
    (shop / "tiers.csv").write_text("customer_id,tier\n1,a\n2,b\n")
    if mode == "change_job":
        answer = (
            "name: j\ntransform:\n  j: {join: [orders, tiers], by: customer_id, take: [tier]}\n"
            "  k: {from: j, filter: \"amount > 1\"}\n"
            "serve:\n  s.t: {from: k, mode: overwrite}\n"
        )
        found = changed(shop, fake, answer, text=KEPT_LINES)
    else:
        fake.say(block("serve:\n  s.t: {from: j, mode: overwrite}\n"))
        body = job_body(shop, "change_step", "change it", text=KEPT_LINES)
        body["step"] = "publish"
        body["request"] = "save to s.t"
        found = finish(shop, body)
        if found.get("kind") == "same":  # Nothing is left to change.
            return
    draft = found["draft"]
    load = draft["steps"]["publish"]
    assert load["new_columns"] == "add" and load["skip"] == ["status"], load
    assert load["columns"] == {"amount": {"type": "decimal(18,2)"}}, load
    assert draft["steps"]["j"]["how"] == "left"


def test_a_setting_the_request_speaks_of_may_go(shop, fake):
    (shop / "tiers.csv").write_text("customer_id,tier\n1,a\n2,b\n")
    answer = (
        "name: j\ntransform:\n  j: {join: [orders, tiers], by: customer_id, how: left, take: [tier]}\n"
        "serve:\n  s.t: {from: j, mode: overwrite, skip: [status]}\n"
    )
    draft = changed(
        shop, fake, answer, request="stop the new columns and remove the type of amount column",
        text=KEPT_LINES,
    )["draft"]
    load = draft["steps"]["publish"]
    assert "new_columns" not in load and "columns" not in load, load
    said = {s["setting"] for s in draft["changes"]["settings"]["publish"]}
    assert {"new_columns", "columns"} <= said, said


def test_every_difference_of_the_two_files_is_among_the_changes():
    before = (
        "name: a\nretry: {times: 3, wait: 5m}\ncollect:\n  o: orders.csv\n"
        "serve:\n  s.t: {from: o, mode: overwrite, new_columns: add}\n"
    )
    after = "name: b\ncollect:\n  o: orders.csv\nserve:\n  s.t: {from: o, mode: overwrite}\n"
    graph = pipeline.compile_graph(pipeline.parse(after), editor=True)["steps"]
    now = pipeline.compile_graph(pipeline.parse(before), editor=True)["steps"]
    found = ai_draft.differences(before, after, graph, now)
    assert {s["setting"] for s in found["job"]} >= {"name", "retry"}, found
    assert "new_columns" in {s["setting"] for s in found["settings"]["publish"]}, found


def test_a_setting_which_cannot_be_kept_is_said(shop, fake):
    (shop / "tiers.csv").write_text("customer_id,tier\n1,a\n2,b\n")
    answer = (
        "name: j\ntransform:\n  g: {from: orders, group_by: order_date, "
        "metrics: {amount: SUM(amount)}}\n"
        "serve:\n  s.t: {from: g, mode: overwrite}\n"
    )
    draft = changed(
        shop, fake, answer, request="total by day",
        text=KEPT_LINES.replace("    new_columns: add\n", ""),
    )["draft"]
    assert "skip" not in draft["steps"]["publish"], draft["steps"]
    assert any("serve.s.t.skip" in note for note in draft["notes"]), draft["notes"]


OWN = (
    "icebrewer-settings.json",
    "icebrewer-schedule.yaml",
    "icebrewer-notes.csv",
    ".icebrewer/history/settings.json",
    ".icebrewer/drafts/a.json",
    ".icebrewer/search/questions.json",
    "shared/memory.json",
    "shared/line.json",
    "config/icebrewer/memory.json",
    "config/icebrewer/schedule.json",
    "config/icebrewer/python.json",
)


def test_no_file_of_icebrewer_is_listed_offered_or_sent(shop, fake, monkeypatch):
    for name in OWN:
        (shop / name).parent.mkdir(parents=True, exist_ok=True)
        (shop / name).write_text(
            '{"items": {}, "x": "KEEPOUT"}'
            if name.endswith("connections.json") else '[{"api_key": "KEEPOUT"}]\n'
        )
    (shop / "shared").chmod(0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(shop / "shared"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(shop / "config"))
    body = create("rows", "orders.csv")
    shown = call(shop, "preview", body)
    lists = [
        shown["text"],
        str(shown["also"]),
        str(call(shop, "sources", body)["files"]),
        str(browse.listing(shop)["entries"]),
        str(browse.listing(shop, str(shop / "shared"))["entries"]),
        str(project_files.suggestions(shop, seconds=5)),
        str(project_files.folder_listing(shop, query="json")),
        str(project_files.folder_listing(shop, "shared")),
    ]
    for said in lists:
        for name in OWN:
            assert name.split("/")[-1] not in said, (name, said)
        assert "KEEPOUT" not in said
    for name in OWN:
        refused = call(shop, "preview", create("rows", name))
        assert refused.get("error") or refused.get("state") == "failed", name


def test_a_file_added_by_the_page_which_cannot_be_read_is_left_out(shop, fake):
    (shop / "broken.json").write_text('{"a": ')
    body = create("rows", "orders.csv")
    listed = call(shop, "sources", body)["files"]
    assert [f["path"] for f in listed][-1] == "broken.json"
    assert listed[-1]["unreadable"] is True
    body["sources"].append(dict(kind="file", path="broken.json", auto=True))
    assert call(shop, "preview", body)["left_out"] == ["broken.json"]
    fake.say(block("name: j\n", "serve:\n  s.t: {from: orders, mode: overwrite}\n"))
    found = finish(shop, body)
    assert found["state"] == "ready", found
    assert any("broken.json" in n for n in found["draft"]["notes"])
    # One which the person chose stops the request.
    chosen = finish(shop, create("rows", "orders.csv", "broken.json"))
    assert chosen["state"] == "failed", chosen


def checked_answer(check):
    return block(
        "name: j\n", f"serve:\n  s.t: {{from: orders, mode: overwrite, check: {check}}}\n"
    )


def test_a_single_name_where_a_list_is_expected_is_a_list_of_it(shop, fake):
    fake.say(checked_answer("{not_null: status, unique: order_id}"))
    found = finish(shop, create("rows", "orders.csv", only_chosen=True))
    assert found["state"] == "ready", found
    assert found["draft"]["steps"]["verify"]["not_null"] == ["status"]


@pytest.mark.parametrize(
    "check, place",
    [
        ("{not_null: 5}", "serve.s.t.check.not_null"),
        ("{not_null: []}", "serve.s.t.check.not_null"),
        ("{unique: {a: b}}", "serve.s.t.check.unique"),
        ("{min_rows: '5'}", "serve.s.t.check.min_rows"),
        ("{values: [paid]}", "serve.s.t.check.values"),
        ("{range: {amount: 5}}", "serve.s.t.check.range.amount"),
        ("{exists_in: {amount: 5}}", "serve.s.t.check.exists_in.amount"),
        ("city", "serve.s.t.check"),
    ],
)
def test_a_wrong_shape_goes_back_to_the_model_with_its_place(shop, fake, check, place):
    fake.say(checked_answer(check), checked_answer("{not_null: [status]}"))
    found = finish(shop, create("rows", "orders.csv", only_chosen=True))
    assert found["state"] == "ready", found
    assert place in found["sent"][0], found["sent"]


def test_no_fault_of_an_answer_ends_as_a_failure(shop, fake, monkeypatch):
    def broken(self, text):
        raise AttributeError("no such thing")

    monkeypatch.setattr(ai_job.Job, "take", broken)
    fake.say(checked_answer("{not_null: [status]}"))
    found = finish(shop, create("rows", "orders.csv", only_chosen=True))
    assert found["state"] == "refused", found


def test_added_sources_leave_the_blank_lines_where_they_were():
    text = (
        "name: j\n\ncollect:\n  orders: orders.csv\n\n"
        "serve:\n  s.t: {from: orders, mode: overwrite}\n"
    )
    steps = pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]
    for name in ("more", "other"):
        steps[name] = dict(type="file", path=f"{name}.csv")
    assert pipeline.render(text, steps) == text.replace(
        "orders.csv\n", "orders.csv\n  more: more.csv\n  other: other.csv\n"
    )


def test_a_long_title_is_cut_at_a_word():
    title = "Daily sales of every branch with the refunds taken off and a report with totals"
    cut = ai_draft.clean_title(title, 60)
    assert cut.endswith("…") and len(cut) <= 60
    assert title.startswith(cut[:-1] + " "), cut


def test_a_file_which_cannot_be_read_is_named_once(shop, fake):
    (shop / "broken.json").write_text('{"a": ')
    found = finish(shop, create("rows", "broken.json", only_chosen=True))
    assert found["message"].count("broken.json") == 1, found


def test_with_two_tables_a_question_says_which(shop, fake):
    fake.say(block(
        "name: j\n",
        "serve:\n  s.one: {from: orders, mode: overwrite}\n"
        "  s.two: {from: orders, mode: append}\n",
    ))
    found = finish(shop, create("two tables", "orders.csv", only_chosen=True))
    asked = [q for q in found["draft"]["questions"] if q["id"].startswith(("mode:", "table:"))]
    assert asked and all("s.one" in q["text"] or "s.two" in q["text"] for q in asked), asked


def test_a_step_named_like_data_is_renamed(shop, fake):
    (shop / "daily.csv").write_text("day,n\n2026-03-01,1\n")
    fake.say(block(
        "name: j\ntransform:\n  daily: {from: orders, group_by: order_date, "
        "metrics: {total: SUM(amount)}}\n",
        "serve:\n  s.t: {from: daily, mode: overwrite}\n",
    ))
    found = finish(shop, create("sum by day", "orders.csv"))
    assert found["state"] == "ready" and found["attempts"] == 1, found
    steps = found["draft"]["steps"]
    assert steps["daily_2"]["type"] == "aggregate", steps
    assert steps["publish"]["inputs"] == ["daily_2"]


def test_columns_after_a_python_step_are_said_to_be_unknown(shop, fake, monkeypatch):
    (shop / "daily.yaml").write_text(JOB)
    run_job(shop, monkeypatch)
    (shop / "clean.py").write_text("raise SystemExit('a draft must not run this')\n")
    text = JOB.replace(
        'paid: {from: orders, filter: "status = \'paid\'"}',
        "paid: {from: orders, python: clean.py}",
    )
    answer = text[text.index("transform:"):].replace("SUM(amount)", "MAX(amount)")
    fake.say(block("name: j\n" + answer))
    found = finish(shop, job_body(shop, "change_job", "The largest amount", text))
    assert found["state"] == "ready", found
    assert any("Python" in n and "sales.daily" in n for n in found["draft"]["notes"])


ONE = block(
    "name: j\ntransform:\n  d: {from: orders, group_by: order_date, "
    "metrics: {total: SUM(amount)}}\n",
    "serve:\n  s.one: {from: d, mode: overwrite}\n",
    about="One",
)


def card(name, transform, table, about="About"):
    return block(
        f"name: {name}\ntransform:\n", transform,
        f"\nserve:\n  s.{table}: {{from: x, mode: overwrite}}\n", about=about,
    )


def suggest(shop, *replies, lang="en", fake=None):
    fake.say(*replies)
    body = dict(create(""), mode="suggest")
    found = finish(shop, body, lang)
    assert found["state"] == "ready", found
    return found


def test_quotes_escaped_for_yaml_are_read(shop, fake):
    (shop / "visits.csv").write_text("방문일,방문자수\n2026-03-01,3\n2026-04-02,4\n")
    fake.say(block(
        'name: j\ntransform:\n  x:\n    from: visits\n    group_by: \'date_trunc("month", "방문일")\'\n'
        '    metrics: {n: SUM(\\"방문자수\\")}\n',
        "serve:\n  s.t: {from: x, mode: overwrite}\n",
    ))
    found = finish(shop, create("by month", "visits.csv"))
    assert found["state"] == "ready" and found["attempts"] == 1, found
    step = next(s for s in found["draft"]["steps"].values() if s["type"] == "aggregate")
    assert step["group_by"] == {"month": 'date_trunc(\'month\', "방문일")'}
    assert step["metrics"] == 'n: SUM("방문자수")'


def test_a_quoted_text_keeps_its_backslash():
    sql = "note = 'say \\\"hi\\\"' and \\\"a\\\" = 1"
    assert ai_draft.read_sql(sql) == "note = 'say \\\"hi\\\"' and \"a\" = 1"


def test_a_step_which_only_reads_is_taken_out(shop, fake):
    draft = draft_of(
        shop, fake,
        "  o: {from: orders, title: Orders}\n"
        "  x: {from: o, group_by: order_date, metrics: {n: COUNT(*)}}",
    )
    assert "o" not in draft["steps"]
    assert draft["steps"]["x"]["inputs"] == ["orders"]


def test_a_from_beside_a_union_is_said_twice(shop, fake):
    draft = draft_of(
        shop, fake,
        "  a: {from: orders, filter: amount > 50}\n"
        "  b: {from: orders, filter: amount <= 50}\n"
        "  x: {from: [a, b], union: [a, b]}",
    )
    assert draft["steps"]["x"]["inputs"] == ["a", "b"]


def test_the_example_and_the_titles_are_of_the_page(shop, fake):
    cards = card("Daily totals", "  x: {from: orders, group_by: order_date, "
                 "metrics: {t: SUM(amount)}}", "a", about="날짜마다의 매출")
    found = suggest(shop, cards, lang="ko", fake=fake)
    assert found["suggestions"][0]["title"] == "날짜마다의 매출"
    system = fake.seen[0]["messages"][0]["content"]
    assert "name: 날짜별 매출" in system and "Sales by day" not in system


def test_refused_suggestions_are_asked_again_alone(shop, fake):
    good = card("A", "  x: {from: orders, group_by: order_date, "
                "metrics: {t: SUM(amount)}}", "a")
    bad = card("B", "  x: {from: orders, group_by: nothing, "
               "metrics: {t: SUM(amount)}}", "b")
    fixed = card("B", "  x: {from: orders, group_by: status, "
                 "metrics: {t: SUM(amount)}}", "b")
    found = suggest(shop, good + "\n" + bad, fixed, fake=fake)
    assert [c["title"] for c in found["suggestions"]] == ["A", "B"]
    assert len(fake.seen) == 2
    said = fake.seen[1]["messages"][-1]["content"]
    assert "only the refused ones" in said and "Block 2" in said


def test_good_suggestions_stay_when_asking_again_fails(shop, fake):
    good = card("A", "  x: {from: orders, group_by: order_date, "
                "metrics: {t: SUM(amount)}}", "a")
    found = suggest(shop, good + "\n```yaml\nnonsense\n```", "no block at all", fake=fake)
    assert [c["title"] for c in found["suggestions"]] == ["A"]
    assert len(fake.seen) == 2


BY_STATUS = JOB.replace("group_by: order_date", "group_by: status")


def changed_to_status(shop, monkeypatch, fake, text, lang="en"):
    (shop / "daily.yaml").write_text(text)
    answer = text[text.index("transform:"):].replace(
        "group_by: order_date", "group_by: status"
    )
    fake.say(block(answer))
    found = finish(shop, job_body(shop, "change_job", "By status, not by date", text), lang)
    assert found["state"] == "ready", found
    return found


def test_a_grouping_which_a_filter_holds_to_one_value_is_asked(shop, fake, monkeypatch):
    found = changed_to_status(shop, monkeypatch, fake, JOB, "ko")
    (asked,) = [q for q in found["draft"]["questions"] if q["id"] == "onegroup:paid"]
    assert "status = 'paid'" in asked["text"] and asked["selected"] == "drafted"
    after = call(shop, "choose", dict(id=found["id"], question=asked["id"], choice="all"))
    assert "paid" not in after["draft"]["steps"], after
    assert after["draft"]["steps"]["daily"]["inputs"] == ["orders"]


@pytest.mark.parametrize("condition", ["status != 'refunded'", "status in ('paid', 'pending')"])
def test_a_grouping_with_more_values_is_not_asked(shop, fake, monkeypatch, condition):
    text = JOB.replace("status = 'paid'", condition)
    found = changed_to_status(shop, monkeypatch, fake, text)
    assert not [q for q in found["draft"]["questions"] if q["id"].startswith("onegroup")]


def test_a_list_of_names_groups_by_them(shop, fake):
    draft = draft_of(
        shop, fake,
        "  x: {from: orders, group_by: [order_date, status], metrics: {n: COUNT(*)}}",
    )
    assert draft["steps"]["x"]["group_by"] == "order_date, status"


def test_several_inputs_and_nothing_else_are_a_union(shop, fake):
    draft = draft_of(
        shop, fake,
        "  a: {from: orders, filter: amount > 50}\n"
        "  b: {from: orders, filter: amount <= 50}\n"
        "  x: {from: [a, b], title: All}",
    )
    assert draft["steps"]["x"]["type"] == "union"


def test_an_idle_step_read_by_a_query_of_its_source_is_taken_out(shop, fake):
    draft = draft_of(
        shop, fake,
        "  open: {from: orders, title: Open}\n"
        "  x: {from: open, sql: \"SELECT status, COUNT(*) AS n FROM orders GROUP BY status\"}",
    )
    assert "open" not in draft["steps"]
    assert draft["steps"]["x"]["inputs"] == ["orders"]


def test_a_step_of_the_job_which_nothing_reads_any_more_stays_and_is_said(shop, fake):
    answer = (
        "name: j\ntransform:\n  paid: {from: orders, filter: \"status = 'paid'\"}\n"
        "  status: {from: orders, group_by: status, metrics: {total: SUM(amount)}}\n"
        "serve:\n  s.t: {from: status, mode: overwrite}\n"
    )
    job = (
        "name: j\ncollect:\n  orders: orders.csv\ntransform:\n"
        "  paid: {from: orders, filter: \"status = 'paid'\"}\n"
        "  daily: {from: paid, group_by: order_date, metrics: {total: SUM(amount)}}\n"
        "serve:\n  s.t: {from: daily, mode: overwrite}\n"
    )
    draft = changed(shop, fake, answer, "by status, every status", text=job)["draft"]
    assert "paid" in draft["steps"]
    assert any(n.startswith("No longer read") and n.endswith("paid") for n in draft["notes"]), draft["notes"]


def test_a_card_says_what_it_is_grouped_by(shop, fake):
    cards = card("Monthly by customer", "  x: {from: orders, group_by: "
                 "\"date_trunc('month', order_date)\", metrics: {t: SUM(amount)}}", "a")
    cards += "\n" + card("Every row", "  x: {from: orders, filter: amount > 50}", "b")
    cards += "\n" + card("All", "  x: {from: orders, group_by: \"\", "
                         "metrics: {n: COUNT(*)}}", "c")
    found = suggest(shop, cards, fake=fake)
    assert [c["grouped"] for c in found["suggestions"]] == [
        "Grouped by: order_date by month", None, "One total over all rows",
    ]


@pytest.mark.parametrize("expression,said", [
    ("date_trunc('day', order_date)", "order_date by day"),
    ("date_trunc('week', order_date)", "order_date by week"),
    ("DATE_TRUNC('quarter', \"order_date\")", "order_date by quarter"),
    ("date_trunc('year', order_date)", "order_date by year"),
    ("to_char(order_date, '%Y-%m')", "order_date by month"),
    # Anything else stands as it is written.
    ("to_char(order_date, '%d')", "to_char(order_date, '%d')"),
    ("date_trunc('hour', order_date)", "date_trunc('hour', order_date)"),
    ("upper(status)", "upper(status)"),
])
def test_a_unit_of_time_is_said_in_words(expression, said):
    assert ai_job.said_group(expression, "en") == said


def test_a_card_names_every_grouping_column_and_shows_them(shop, fake):
    cards = card("Daily", "  x: {from: orders, group_by: \"order_date, status\", "
                 "metrics: {t: SUM(amount)}}", "a")
    found = suggest(shop, cards, fake=fake)["suggestions"][0]
    assert found["grouped"] == "Grouped by: order_date, status"
    assert found["keys"] == ["order_date", "status"]


BY_CODE = """name: j
collect:
  gen: {python: gen.py, tables: [blocks, txs]}
  orders: orders.csv
transform:
  x: {from: orders, filter: amount > 1}
serve:
  s.blocks: {from: gen.blocks, mode: replace_from, column: height, max_back: 5}
  s.o: {from: x, mode: overwrite}
"""


def change_of_code(shop, fake, old, new, mode="change_job", **more):
    (shop / "gen.py").write_text("raise SystemExit('a draft must not run this')\n")
    text = BY_CODE[BY_CODE.index("transform:"):]
    assert old in text
    fake.say(block(text.replace(old, new)))
    return finish(shop, job_body(shop, mode, "change it", BY_CODE, **more))


@pytest.mark.parametrize(
    "old, new",
    [
        ("amount > 1", "amount > 2"),
        ("max_back: 5}", "max_back: 5, check: {not_null: [height]}}"),
        ("column: height, max_back: 5}", "check: {not_null: [height]}}"),  # Left out: kept.
    ],
)
def test_a_job_which_collects_by_code_can_be_changed(shop, fake, old, new):
    found = change_of_code(shop, fake, old, new)
    assert found["state"] == "ready", found.get("reasons")
    yaml = found["draft"]["yaml_after"]
    assert "gen.py" in yaml and "replace_from" in yaml and "max_back: 5" in yaml
    steps = found["draft"]["steps"]
    assert steps["gen.blocks"]["type"] == "collect"


@pytest.mark.parametrize(
    "old, new",
    [
        ("mode: overwrite", "mode: replace_from, column: order_id"),
        ("column: height", "column: other"),
        ("transform:", "collect:\n  gen: {python: other.py}\ntransform:"),
    ],
)
def test_the_ai_never_writes_the_code_or_replace_from(shop, fake, old, new):
    found = change_of_code(shop, fake, old, new)
    assert found["state"] == "refused", found


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_card_says_that_rows_are_counted_twice(shop, fake, lang):
    """orders meet customer 2 twice: the sums of the card are not those of the
    orders, and the card says so before anything is made of it."""
    joined = card(
        "By city",
        "  p: {from: orders, filter: \"status = 'paid'\"}\n"
        "  j: {join: [p, customers], by: customer_id, how: left}\n"
        "  x: {from: j, group_by: city, metrics: {sales: SUM(amount)}}",
        "city",
    )
    fake.say("\n".join([joined, card("All", "  x: {from: orders, filter: \"status = 'paid'\"}", "all")]))
    body = dict(create("", "orders.csv", "customers.csv"), mode="suggest")
    found = finish(shop, body, lang)
    assert found["state"] == "ready", found
    doubled, plain = found["suggestions"]
    said = " ".join(doubled["warnings"])
    assert "290" in said and "380" in said, doubled["warnings"]
    assert plain["warnings"] == []
    # The draft of the card says the same.
    draft = call(shop, "pick", dict(id=found["id"], n=0), lang)["draft"]
    assert doubled["warnings"][0] in [q["note"] for q in draft["questions"]]


def test_a_draft_says_that_only_new_files_are_added_up(shop, fake, monkeypatch):
    (shop / "customers.csv").unlink()
    text = JOB.replace("orders: orders.csv", 'orders: {path: "*.csv", only_new: true}')
    text = text.replace("mode: overwrite", "mode: append")
    os.utime(shop / "orders.csv", (1e9, 1e9))
    (shop / "daily.yaml").write_text(text)
    run_job(shop, monkeypatch)
    answer = block(TRANSFORM.replace("SUM(amount)", "MAX(amount)"), SERVE.replace("overwrite", "append"))
    # No file is new: it is said why there is no result.
    fake.say(answer)
    draft = finish(shop, job_body(shop, "change_job", "the largest", text))["draft"]
    assert "no new file" in draft["no_result"] and draft["no_result"] in draft["notes"]
    (shop / "more.csv").write_text(ORDERS.replace("paid,100", "paid,500"))
    os.utime(shop / "more.csv", (1.1e9, 1.1e9))
    fake.say(answer)
    draft = finish(shop, job_body(shop, "change_job", "the largest", text))["draft"]
    assert "no_result" not in draft
    assert any(n.startswith("Only new files") for n in draft["notes"]), draft["notes"]


def test_a_column_which_is_gone_is_named_and_can_be_mended_without_the_model(shop, fake, monkeypatch):
    text = "name: Sales by day\n\ncollect:\n  orders: orders.csv\n\n" + TRANSFORM + "\n" + SERVE
    (shop / "daily.yaml").write_text(text)
    run_job(shop, monkeypatch)
    (shop / "orders.csv").write_text(ORDERS.replace("status,amount", "status,total"))
    fake.say("MISSING: the amount of each order")
    found = finish(shop, job_body(shop, "repair", text=text))
    assert found["state"] == "refused", found
    assert "amount" in found["message"] and "orders.csv" in found["message"], found
    gone = found["gone"]
    assert gone["options"] == [dict(how="use", column="total"), dict(how="drop", column="amount")], gone
    asked = len(fake.seen)
    for n, sales in ((0, "SUM(total)"), ):
        draft = call(shop, "mend", dict(id=found["id"], n=n))
        assert draft["state"] == "ready", draft
        assert sales in draft["draft"]["steps"]["daily"]["metrics"].__str__()
    assert len(fake.seen) == asked
    # Without the column: the sum of it goes, the count stays.
    fake.say("MISSING: the amount of each order")
    found = finish(shop, job_body(shop, "repair", text=text))
    draft = call(shop, "mend", dict(id=found["id"], n=1))["draft"]
    assert "sales" not in str(draft["steps"]["daily"]["metrics"])
    assert "orders_count" in str(draft["steps"]["daily"]["metrics"])
