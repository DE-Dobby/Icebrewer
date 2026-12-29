"""Whole numbers never wrap round: the engine agrees with Python or stops."""

import itertools
from contextlib import nullcontext
from datetime import date
from decimal import Decimal

import pyarrow as pa
import pytest

from icebrewer import engine, memory, run_date, storage
from icebrewer.i18n import translate_error

TYPES = {"int32": pa.int32(), "int64": pa.int64()}


def limits(kind):
    top = 2 ** (TYPES[kind].bit_width - 1)
    return -top, top - 1


def borders(kind):
    low, high = limits(kind)
    root = int(high**0.5)
    return [low, low + 1, -root - 2, -2, -1, 0, 1, 2, root, root + 2, high - 1, high]


def table(kind, **columns):
    return pa.table({k: pa.array(v, TYPES[kind]) for k, v in columns.items()})


def run(step, data):
    return engine.transform(dict(step, inputs=["a"]), {"a": data})


def tidy(expr):
    return dict(type="tidy", columns={"r": {"sql": expr}})


def sql(query):
    return dict(type="sql", query=query)


# The first two read the columns directly; in the last their range is unknown.
FORMS = [
    lambda op: tidy(f"x {op} y"),
    lambda op: sql(f"SELECT x {op} y AS r FROM a"),
    lambda op: sql(f"WITH t AS (SELECT x, y FROM a) SELECT x {op} y AS r FROM t"),
]


@pytest.mark.parametrize("kind", TYPES)
@pytest.mark.parametrize("op", ["+", "-", "*"])
def test_arithmetic_at_the_borders(kind, op):
    low, high = limits(kind)
    python = {"+": int.__add__, "-": int.__sub__, "*": int.__mul__}[op]
    fitting = []
    for x, y in itertools.product(borders(kind), repeat=2):
        expected = python(x, y)
        if low <= expected <= high:
            fitting.append((x, y, expected))
            continue
        for form in FORMS:
            with pytest.raises(ValueError, match="overflow") as error:
                run(form(op), table(kind, x=[x], y=[y]))
            assert f"{x} {op} {y} does not fit" in str(error.value)
            assert "column r" in str(error.value)
    # Extremes in different rows are fine: no row overflows.
    xs, ys, results = zip(*fitting)
    data = table(kind, x=xs, y=ys)
    for form in FORMS:
        assert run(form(op), data)["r"].to_pylist() == list(results)


GROUPED = dict(type="aggregate", group_by="g", metrics="sum(x) AS r")


@pytest.mark.parametrize("kind", TYPES)
def test_sums_at_the_borders(kind):
    low, high = limits("int64")
    edges = [limits(kind)[0], -1, 0, 1, limits(kind)[1]]
    for values in itertools.product(edges, repeat=3):
        data = table(kind, g=[1, 1, 1], x=values)
        total = sum(values)
        for step in (
            GROUPED,
            sql("SELECT sum(x) AS r FROM a"),
            sql("WITH t AS (SELECT x FROM a) SELECT sum(x) AS r FROM t"),
            sql("SELECT (SELECT sum(x) FROM a) AS r"),
        ):
            if low <= total <= high:
                assert run(step, data)["r"].to_pylist() == [total], (step, values)
            else:
                with pytest.raises(ValueError, match="overflow") as error:
                    run(step, data)
                assert f"sum(x) = {total} does not fit" in str(error.value)


def test_each_group_has_its_own_total():
    high = limits("int64")[1]
    data = table("int64", g=[1, 2], x=[high, high])
    assert run(GROUPED, data)["r"].to_pylist() == [high, high]


BIG = limits("int64")[1]


@pytest.mark.parametrize(
    "step",
    [
        tidy("nullif(x, 0) + y"),
        tidy("CASE WHEN x > 0 THEN x + y ELSE 0 END"),
        tidy("-(0 - x - y)"),
        sql("SELECT p.x + q.x AS r FROM a p, a q"),
        sql("WITH t AS (SELECT x + 0 AS v FROM a) SELECT v + v AS r FROM t"),
        sql("SELECT sum(x) OVER (ORDER BY y) AS r FROM a"),
        sql("SELECT sum(v) AS r FROM (SELECT x AS v FROM a UNION ALL SELECT x FROM a)"),
        sql("SELECT x FROM a WHERE x IN (SELECT x + y FROM a)"),
        dict(type="filter", condition="x + y > 0"),
        dict(type="aggregate", group_by={"k": "x + y"}, metrics="count(*) AS n"),
    ],
)
def test_no_way_round(step):
    with pytest.raises(ValueError, match="(?i)overflow"):
        run(step, table("int64", x=[BIG, 1], y=[1, 1]))


def test_a_branch_which_is_not_reached_is_not_checked():
    data = table("int64", x=[BIG, 1], y=[1, 1])
    step = tidy("CASE WHEN x < 10 THEN x + y ELSE 0 END")
    assert run(step, data)["r"].to_pylist() == [0, 2]


def test_korean_message():
    with pytest.raises(ValueError) as error:
        run(tidy("x * y"), table("int64", x=[BIG], y=[2]))
    korean = translate_error(f"a: {error.value}", "ko")
    assert "r 열의 값이 너무 커서" in korean and f"{BIG} * 2" in korean
    with pytest.raises(ValueError) as error:
        run(GROUPED, table("int64", g=[1, 1], x=[BIG, 1]))
    assert "sum(x) = " in translate_error(f"a: {error.value}", "ko")


def test_a_join_condition_over_both_sides_is_not_passed_unchecked():
    data = table("int64", x=[BIG], y=[1])
    step = dict(
        type="sql",
        inputs=["a", "b"],
        query="SELECT a.x FROM a JOIN b ON a.y = b.y AND a.x + b.x > 0",
    )
    with pytest.raises(ValueError, match="(?i)overflow"):
        engine.transform(step, {"a": data, "b": data})


def test_a_memory_limit_in_the_row_check_is_not_swallowed(monkeypatch):
    from icebrewer import memory, safe_sql

    def refuse(frame):
        raise memory.LimitExceeded("Memory limit")

    monkeypatch.setattr(safe_sql.datafusion_session, "collect", refuse)
    with pytest.raises(memory.LimitExceeded):
        run(tidy("x + y"), table("int64", x=[BIG], y=[1]))


HIGH = BIG - 807
# id, k, n, m
ROWS = [(1, 1, HIGH, 1), (2, 2, 1, HIGH), (3, 3, -HIGH, -5), (4, 9, 5, 7)]


def rows(picked):
    return pa.table(
        {
            name: pa.array([r[i] for r in picked], pa.int64())
            for i, name in enumerate(("id", "k", "n", "m"))
        }
    )


def joined(condition, data, how="JOIN"):
    query = f"SELECT a.id AS x, b.id AS y FROM t a {how} u b ON {condition}"
    step = dict(type="sql", inputs=["t", "u"], query=query)
    result = engine.transform(step, {"t": data[0], "u": data[1]})
    return sorted(result.to_pylist(), key=str)


# The text of ON, and the same in Python: the values it calculates and its truth.
CONDITIONS = [
    ("a.n + b.m > 0", lambda a, b: [a[2] + b[3]]),
    ("a.n - b.m > 0", lambda a, b: [a[2] - b[3]]),
    ("a.n + b.m / 1000000 > 0", lambda a, b: [a[2] + int(b[3] / 1000000)]),
    ("(a.n + b.m) * 2 > 0", lambda a, b: [a[2] + b[3], (a[2] + b[3]) * 2]),
]


@pytest.mark.parametrize("condition,python", CONDITIONS)
@pytest.mark.parametrize("key", ["a.k = b.k", "b.k = a.k", "a.k < b.k + 1"])
def test_join_conditions_agree_with_python(condition, python, key):
    low, high = limits("int64")
    matches = (lambda a, b: a[1] <= b[1]) if "<" in key else lambda a, b: a[1] == b[1]
    for left, right in itertools.product(
        [ROWS, ROWS[:1], ROWS[1:2], ROWS[2:], []], repeat=2
    ):
        pairs = [(a, b) for a in left for b in right if matches(a, b)]
        fits = all(low <= v <= high for a, b in pairs for v in python(a, b))
        expected = [
            {"x": a[0], "y": b[0]} for a, b in pairs if fits and python(a, b)[-1] > 0
        ]
        data = rows(left), rows(right)
        try:
            result = joined(f"{key} AND {condition}", data)
        except ValueError as exc:
            assert "overflow" in str(exc).lower()
            # Without an equality the refusal may come from the extremes alone.
            assert not fits or "<" in key, (left, right, str(exc))
            continue
        assert fits, (left, right, result)
        assert result == sorted(expected, key=str), (left, right)


@pytest.mark.parametrize("how", ["LEFT JOIN", "RIGHT JOIN", "FULL JOIN"])
def test_outer_joins_check_the_pairs_they_compare(how):
    data = rows(ROWS[:2]), rows(ROWS[:2])
    assert len(joined("a.k = b.k AND a.n + b.m > 0", data, how)) == 2
    with pytest.raises(ValueError, match="(?i)overflow"):
        joined("a.k = b.k AND a.n + b.n > 0", data, how)
    # Nothing on one side: nothing is calculated.
    assert len(joined("a.k = b.k AND a.n + b.n > 0", (data[0], rows([])), how)) == (
        0 if how == "RIGHT JOIN" else 2
    )


@pytest.mark.parametrize(
    "query",
    [
        "SELECT a.id FROM t a JOIN t b ON a.id = b.id AND a.n + b.n / 1000000 > 0",
        "SELECT a.id FROM (SELECT * FROM t WHERE id < 0) a JOIN t b "
        "ON a.id = b.id AND a.n + b.n > 0",
        "SELECT a.id FROM t a JOIN t b ON a.id = b.id AND a.n + b.m > 0 "
        "WHERE a.id > (SELECT min(id) - 1 FROM t)",
    ],
)
def test_reported_join_refusals(query):
    data = pa.table(
        {"id": [1, 2], "n": [1700000000000000000, 1], "m": [1, 1700000000000000000]}
    )
    run(sql(query.replace(" t ", " a ").replace(" t)", " a)")), data)


def test_an_unprovable_join_condition_says_to_use_where():
    data = rows(ROWS[:2])
    with pytest.raises(ValueError, match="in WHERE instead of ON") as error:
        joined("a.k < b.k AND a.n + b.n > 0", (data, data))
    assert "WHERE" in translate_error(f"a: {error.value}", "ko")
    assert "조인 조건" in translate_error(f"a: {error.value}", "ko")


@pytest.mark.parametrize("metered", [True, False])
@pytest.mark.parametrize(
    "expression",
    [
        "rank() OVER (ORDER BY v) + 1",
        "row_number() OVER (ORDER BY v) * c",
        "dense_rank() OVER (ORDER BY v) * v",
        "ntile(2) OVER (ORDER BY v) + c",
        "count(*) OVER () + 1",
        "lag(v) OVER (ORDER BY v) + 1",
        "cume_dist() OVER (ORDER BY v) + c",
    ],
)
def test_arithmetic_on_window_results(metered, expression, tmp_path):
    data = pa.table({"v": [3, 1, 2], "c": pa.array([1, 2, 3], pa.int32())})
    with memory.monitor(tmp_path) if metered else nullcontext():
        assert len(run(sql(f"SELECT {expression} AS r FROM a"), data)) == 3


@pytest.mark.parametrize(
    "step",
    [
        sql("SELECT date_trunc('month', d) AS m FROM a"),
        dict(
            type="aggregate", group_by="date_trunc('month', d)", metrics="count(*) AS n"
        ),
        dict(
            type="aggregate",
            group_by={"m": "date_trunc('month', d)"},
            metrics="count(*) AS n",
        ),
    ],
)
def test_truncated_dates_can_be_published(step, tmp_path):
    data = pa.table({"d": [date(2026, 3, 5)]})
    result = run(step, data)
    assert result.schema.field(0).type == pa.timestamp("us")
    catalog = storage.catalog(tmp_path)
    catalog.create_namespace("qa")
    catalog.create_table("qa.out", schema=result.schema).append(result)


@pytest.mark.parametrize(
    "group_by,metrics",
    [
        ({"N": "g"}, "count(*) AS n"),
        ({"a": "g", "A": "g"}, "count(*) AS n"),
        ("g", {"G": "count(*)"}),
        ("g", {"n": "count(*)", "N": "sum(g)"}),
    ],
)
def test_group_names_differing_in_case_are_refused(group_by, metrics):
    text = metrics
    if isinstance(metrics, dict):
        text = ", ".join(f'{v} AS "{k}"' for k, v in metrics.items())
    step = dict(type="aggregate", group_by=group_by, metrics=text)
    with pytest.raises(
        ValueError, match="Duplicate column name .* in the step columns"
    ):
        run(step, pa.table({"g": [1]}))


def test_group_columns_which_already_differ_in_case_stay():
    step = dict(type="aggregate", group_by='"A", "a"', metrics="count(*) AS n")
    assert run(step, pa.table({"A": [1], "a": [2]})).column_names == ["A", "a", "n"]


@pytest.mark.parametrize(
    "query",
    [
        "SELECT a + a AS x FROM o WHERE d = $run_date",
        "SELECT sum(b) AS x FROM o WHERE d = $run_date",
        "SELECT sum(CASE WHEN d = $run_date THEN b ELSE 0 END) AS x FROM o",
        "SELECT o.d FROM o JOIN p ON o.d = p.d AND o.a + p.a > 0 AND o.d = $run_date",
    ],
)
def test_overflow_is_checked_with_a_bound_run_date(query):
    day = date(2026, 1, 2)
    orders = pa.table(
        {
            "d": pa.array([day, day]),
            "a": pa.array([2**31 - 1] * 2, pa.int32()),
            "b": pa.array([2**63 - 1] * 2),
        }
    )
    step = {"type": "sql", "query": query, "inputs": ["o", "p"]}
    with run_date.bound({"days_ago": 0, "timezone": "UTC"}, day):
        with pytest.raises(ValueError, match="Integer overflow"):
            engine.transform(step, {"o": orders, "p": orders})


DECIMAL = pa.decimal128(38, 2)
NINES = Decimal("999999999999999999999999999999999999.99")


@pytest.mark.parametrize(
    "value",
    [
        "x",
        "CASE WHEN g > 0 THEN x END",
        "CASE WHEN g > 0 THEN x ELSE 0 END",
        "coalesce(x, 0)",
        "nullif(x, 0)",
        "greatest(x, x)",
        "abs(x)",
        "TRY_CAST(x AS DECIMAL(38,2))",
        "make_array(x)[1]",
    ],
)
@pytest.mark.parametrize("window", ["", " OVER ()"])
def test_a_decimal_total_which_does_not_fit_is_refused(value, window):
    data = pa.table({"g": [1, 1, 1], "x": pa.array([NINES] * 3, DECIMAL)})
    step = sql(f"SELECT sum({value}){window} AS r FROM a")
    with pytest.raises(ValueError, match="(?i)overflow"):
        run(step, data)


def test_a_decimal_total_which_fits_is_exact():
    # Unary minus would round to the 28 digits of the default context.
    x = pa.array([NINES, NINES.copy_negate(), Decimal("0.01")], DECIMAL)
    result = run(sql("SELECT sum(x) AS r FROM a"), pa.table({"x": x}))
    assert result["r"].to_pylist() == [Decimal("0.01")]


def test_the_advice_keeps_the_decimals_of_the_column():
    data = pa.table({"x": pa.array([NINES] * 3, DECIMAL)})
    for query in ["SELECT x + x AS r FROM a", "SELECT sum(x) AS r FROM a"]:
        with pytest.raises(ValueError) as error:
            run(sql(query), data)
        assert "DECIMAL(38,0)" not in str(error.value)
        assert "CAST(x AS DOUBLE)" in str(error.value)


@pytest.mark.parametrize(
    "query",
    [
        "SELECT TRY_CAST(x - y AS DECIMAL(38,2)) AS r FROM a",
        "SELECT sum(TRY_CAST(x - y AS DECIMAL(38,2))) AS r FROM a",
        "SELECT TRY_CAST(-(x - y) AS VARCHAR) AS r FROM a",
    ],
)
def test_integers_inside_try_cast_are_checked(query):
    data = table("int32", x=[2**31 - 1], y=[-(2**31)])
    with pytest.raises(ValueError, match="(?i)overflow"):
        run(sql(query), data)
