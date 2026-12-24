import random
from collections import Counter
from decimal import Decimal

import pyarrow as pa
import pytest

from icebrewer import engine, integrity, preview, storage
from icebrewer.pipeline import compile_graph, parse


@pytest.mark.parametrize("how", ["inner", "left", "right", "full"])
def test_join_oracle(how):
    rng = random.Random(41)

    def data(n):
        return [rng.choice([None, 1, 1, 2, 4, 7]) for _ in range(n)]

    for left, right in [([], []), ([], [1]), ([1], []), ([1, 2], [1, 1])] + [
        (data(i), data(21 - i)) for i in range(22)
    ]:
        a, b = Counter(left), Counter(right)
        lm = sum(k is None or k not in b for k in left)
        rm = sum(k is None or k not in a for k in right)
        pairs = sum(a[k] * b[k] for k in a if k is not None)
        out = (
            pairs
            + (lm if how in ("left", "full") else 0)
            + (rm if how in ("right", "full") else 0)
        )
        inputs = {
            k: pa.table({"id": pa.array(v, type=pa.int64())})
            for k, v in zip(("l", "r"), (left, right))
        }
        s = dict(type="join", inputs=["l", "r"], how=how, key="id")
        actual = engine.transform(s, inputs)
        assert len(actual) == out
        stats = {}
        integrity.account(s, inputs, actual, stats)
        assert stats["unmatched_left"] == lm and stats["unmatched_right"] == rm
        assert stats["added_left"] == (pairs - len(left) + lm if how != "right" else 0)
        assert stats["added_right"] == (
            pairs - len(right) + rm if how in ("right", "full") else 0
        )
        assert stats["dropped"] == (lm if how in ("inner", "right") else 0) + (
            rm if how in ("inner", "left") else 0
        )
        if how == "inner" and left == [1, 2]:
            assert {w["kind"] for w in stats["warnings"]} == {"dropped", "multiplied"}


def test_filter():
    stats = {}
    out = engine.transform(
        dict(type="filter", condition="id > 0"),
        {"x": pa.table({"id": [1, None, 0]})},
        stats,
    )
    assert len(out) == 1 and stats["null_removed"] == 1


@pytest.mark.parametrize("mode", ["append", "overwrite"])
def test_rules(tmp_path, mode):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("sales")
    ref = pa.table({"id": [1, 2]})
    table = cat.create_table("sales.customers", ref.schema)
    table.append(ref)
    path = tmp_path / "a.csv"
    path.write_text("id,amount,status\n1,5,paid\n2,8,open\n")
    doc = compile_graph(
        parse(
            """collect:
  a: a.csv
serve:
  sales.orders:
    from: a
    mode: MODE
    check:
      unique: [id, status]
      min_rows: 2
      not_null: [id, amount]
      values: {status: [paid, open]}
      range: {amount: [0, 10]}
      exists_in: {id: sales.customers.id}
""".replace("MODE", mode)
        )
    )
    assert preview.verify(doc, tmp_path, tmp_path)["ok"]
    result = engine.execute(doc, tmp_path)
    assert (
        result["sources"]["exists_in:sales.customers"]
        == table.current_snapshot().snapshot_id
    )
    assert result["steps"]["publish"]["committed"] == 2
    snap = cat.load_table("sales.orders").current_snapshot()
    path.write_text("id,amount,status\n1,99,paid\n1,1,paid\n3,,bad\n")
    report = preview.verify(doc, tmp_path, tmp_path)
    checks = report["targets"]["sales.orders"]["checks"]
    assert {c["rule"] for c in checks if not c["ok"]} == {
        "unique",
        "not_null",
        "values",
        "range",
        "exists_in",
    }
    assert checks[0]["existing"] == (1 if mode == "append" else 0)
    assert checks[0]["new"] == 2
    recorded = {}
    with pytest.raises(ValueError, match="Duplicate"):
        engine.execute(doc, tmp_path, results=recorded)
    assert recorded["verify"]["checks"] == [
        {k: v for k, v in c.items() if k != "partial"} for c in checks
    ]
    assert cat.load_table("sales.orders").current_snapshot() == snap


def test_types_and_nulls():
    data = pa.table({"x": [None, float("nan"), 5.0], "s": ["a", None, "b"]})
    checks = integrity.evaluate(
        dict(
            range={"x": [None, 5], "s": [0, 1]},
            values={"s": [1], "x": [5.0]},
            not_null=["x"],
            unique=["s", "x"],
        ),
        data,
        data,
        None,
    )
    assert all(not c["ok"] for c in checks)
    assert (
        next(c for c in checks if c["rule"] == "range" and c["columns"] == ["x"])["new"]
        == 1
    )
    with pytest.raises(ValueError, match="target"):
        compile_graph(
            parse(
                "collect: {a: a.csv}\nserve: {db.out: {mode: create, from: a, check: {exists_in: {id: db.out.id}}}}"
            )
        )


def test_rule_type_matrix_and_null_policy():
    class Refs:
        def get(self, ref):
            return pa.array(["valid"])

    data = pa.table({"i": [1, None], "s": ["valid", None], "f": [0.5, None]})
    report = integrity.evaluate(
        {
            "values": {"i": [1], "s": ["valid"], "f": [0.5]},
            "exists_in": {"s": "db.t.s"},
            "range": {"i": [1, 1], "f": [0.5, None]},
            "not_null": ["s"],
            "unique": ["s", "i"],
        },
        data,
        data,
        Refs(),
    )
    assert [x["rule"] for x in report if not x["ok"]] == ["unique", "not_null"]
    for rule in [
        {"values": {"i": [True]}},
        {"values": {"s": [1]}},
        {"range": {"s": [1, 2]}},
        {"range": {"i": [True, None]}},
        {"exists_in": {"i": "db.t.s"}},
        {"unique": [1]},
        {"not_null": [1]},
    ]:
        assert not integrity.evaluate(rule, data, data, Refs())[0]["ok"]


def test_no_key_samples_in_logs(tmp_path):
    from icebrewer import jobs

    (tmp_path / "a.csv").write_text("id\nprivate_key_1\nprivate_key_1\n")
    path = tmp_path / "a.yaml"
    path.write_text(
        "collect: {a: a.csv}\nserve: {db.t: {mode: append, from: a, check: {unique: id}}}"
    )
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path, run_id="first")
    log = jobs.logs(tmp_path, "a", "first")
    assert "private_key_1" not in str(log)
    assert log["steps"]["verify"]["checks"][0]["new"] == 2


@pytest.mark.parametrize("how", ["inner", "left", "right", "full"])
@pytest.mark.parametrize("n,m", [(1, 3), (3, 1), (3, 2)])
def test_join_growth_by_driving_side(how, n, m):
    inputs = {"orders": pa.table({"id": [7] * n}), "lookup": pa.table({"id": [7] * m})}
    step = dict(type="join", inputs=list(inputs), how=how, key="id")
    out = engine.transform(step, inputs)
    stats = {}
    integrity.account(step, inputs, out, stats)
    assert stats["delta"] == n * m - (m if how == "right" else n)
    assert stats["added_left"] == (n * (m - 1) if how != "right" else 0)
    assert stats["added_right"] == (m * (n - 1) if how in ("right", "full") else 0)
    grow = n > 1 if how == "right" else (n > 1 or m > 1) if how == "full" else m > 1
    assert stats["warnings"] == ([{"kind": "multiplied", "keys": [7]}] if grow else [])


def test_lookup_does_not_multiply_orders():
    left = pa.array([1000 + i % 200 for i in range(1658)])
    stats = integrity.join_stats(left, pa.array(range(1000, 1200)), "left", 1658)
    assert stats["added_left"] == stats["added_right"] == 0
    assert stats["warnings"] == []


@pytest.mark.parametrize("zero,listed", [(-0.0, 0.0), (0.0, -0.0)])
def test_minus_zero_is_zero_in_allowed_values(zero, listed):
    column = pa.chunked_array([[zero, 1.5]])
    values = integrity.bad_mask("values", column, [listed, 1.5], {})
    refs = {"r": pa.chunked_array([[listed, 1.5]])}
    exists = integrity.bad_mask("exists_in", column, "r", refs)
    assert values.to_pylist() == exists.to_pylist() == [False, False]


@pytest.mark.parametrize(
    "kind,arg", [("range", [0, 1]), ("values", ["a"]), ("exists_in", "r")]
)
def test_an_empty_column_breaks_no_rule_about_values(kind, arg):
    column = pa.chunked_array([pa.nulls(2)])
    refs = {"r": pa.chunked_array([["a"]])}
    assert integrity.bad_mask(kind, column, arg, refs).to_pylist() == [False, False]


@pytest.mark.parametrize(
    "kind,arg,bad",
    [
        ("values", [1.5, 3.0], [True, False, True]),
        ("range", [1.5, 3.5], [True, False, True]),
        ("range", [2.5, 2.7], [True, True, True]),
        ("range", [None, 3.5], [False, False, True]),
    ],
)
def test_a_day_of_whole_numbers_takes_rules_written_with_fractions(kind, arg, bad):
    column = pa.chunked_array([[1, 3, 5]])
    assert integrity.bad_mask(kind, column, arg, {}).to_pylist() == bad


def test_a_reversed_range_of_fractions_is_refused_for_whole_numbers():
    with pytest.raises(ValueError, match="Reversed range"):
        integrity.bad_mask("range", pa.chunked_array([[1]]), [2.7, 2.5], {})


@pytest.mark.parametrize(
    "kind,arg,bad",
    [
        ("values", [1.25, 3], [True, False]),
        ("range", [1.25, 3.25], [False, False]),
        ("range", [1.55, 2.99], [True, True]),
    ],
)
def test_a_day_with_fewer_decimals_takes_rules_with_more(kind, arg, bad):
    numbers = pa.array([Decimal("1.5"), Decimal("3")], pa.decimal128(38, 1))
    column = pa.chunked_array([numbers])
    assert integrity.bad_mask(kind, column, arg, {}).to_pylist() == bad


def test_rules_written_in_a_job_take_a_day_of_whole_numbers(tmp_path):
    (tmp_path / "a.csv").write_text("n\n3\n4\n")
    path = tmp_path / "j.yaml"
    path.write_text(
        "version: 1\ncollect:\n  a: a.csv\nserve:\n  d.t:\n"
        "    from: a\n    mode: overwrite\n"
        "    check: {values: {n: [1.5, 3.0, 4.0]}, range: {n: [2.5, 4.5]}}\n"
    )
    assert preview.run(tmp_path, path, None)["ok"]


DEC = pa.decimal128(5, 2)
HUNDREDS = [Decimal("1.00"), Decimal("999.99"), None]


@pytest.mark.parametrize(
    "values,dtype,kind,arg,bad",
    [
        (HUNDREDS, DEC, "range", [0, 1000000], [False, False, False]),
        (HUNDREDS, DEC, "range", [-1000000, 10], [False, True, False]),
        (HUNDREDS, DEC, "range", [1000000, None], [True, True, False]),
        (HUNDREDS, DEC, "range", [None, -1000000], [True, True, False]),
        (HUNDREDS, DEC, "values", [1, 100000], [False, True, False]),
        ([1, 5], pa.decimal128(38, 0), "range", [0, 1e40], [False, False]),
        ([1, -5], pa.int32(), "range", [0, 5000000000], [False, True]),
        ([1, -5], pa.int32(), "range", [-5000000000, 0], [True, False]),
        ([1, 5], pa.int32(), "range", [5000000000, None], [True, True]),
        ([1, 5], pa.int32(), "range", [None, -5000000000], [True, True]),
        ([1, 100], pa.int8(), "range", [0, 1000], [False, False]),
        ([1, 100], pa.int8(), "range", [0, float("inf")], [False, False]),
        ([0, 5], pa.uint8(), "range", [-1, 3], [False, True]),
        ([0, 5], pa.int64(), "range", [0, 1e19], [False, False]),
        ([1, 2], pa.int32(), "values", [1, 5000000000], [False, True]),
        ([1, 2], pa.int32(), "values", [5000000000], [True, True]),
        ([1.0, 2.5], pa.float64(), "range", [0, 10**19], [False, False]),
        ([1.0, 2.5], pa.float64(), "range", [-(10**400), 10**400], [False, False]),
        ([1.0, 2.5], pa.float64(), "values", [1, 10**400], [False, True]),
    ],
)
def test_a_number_the_column_cannot_hold_is_compared(values, dtype, kind, arg, bad):
    column = pa.chunked_array([pa.array(values, dtype)])
    assert integrity.bad_mask(kind, column, arg, {}).to_pylist() == bad


@pytest.mark.parametrize("dtype", [pa.int8(), DEC, pa.float64()])
def test_bounds_past_the_type_can_still_be_reversed(dtype):
    column = pa.chunked_array([pa.array([1], pa.int8()).cast(dtype)])
    with pytest.raises(ValueError, match="Reversed range"):
        integrity.bad_mask("range", column, [10**30, 0], {})
