"""Condition rows mean the same thing in the page, the engine and the parser."""

import datetime as dt
import json
import math
import random
import shutil
import struct
import subprocess
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow as pa
import pytest

from icebrewer import conditions, engine, pipeline, step_input

SEOUL = ZoneInfo("Asia/Seoul")
UTC = dt.timezone.utc
TEXT = [
    "",
    " ",
    "Seoul",
    "seoul",
    "서울",
    "서울 특별시",
    "O'Brien",
    'say "hi"',
    "a\\b",
    "100%",
    "a_b",
    "line\nbreak",
    "tab\there",
    "'); DROP TABLE x; --",
    "é",
    "\U0001f9ca",
    "NULL",
    "(empty)",
]
DAYS = ["0001-01-01", "1969-12-31", "1970-01-01", "2026-12-01", "2026-12-02"]
WIDE_DAYS = DAYS + ["2262-04-12", "9999-12-31"]
NS_DAYS = ["1677-09-22", "1970-01-01", "2026-12-01", "2026-12-02", "2262-04-10"]
ZONED_DAYS = [
    "1965-01-01",
    "1969-12-31",
    "1970-01-01",
    "2026-11-30",
    "2026-12-01",
    "2026-12-02",
    "9999-12-31",
]


def numbers(*values):
    return [str(v) for v in values]


def integers(type_, low, high):
    near = [low, high, 0, 1, high - 1]
    if high > 2**53:
        near += [2**53, 2**53 + 1]
    if low < 0:
        near += [-1, low + 1]
    return type_, near, numbers(*near)


def decimals(precision, scale):
    top = "9" * (precision - scale) + "." + "9" * scale
    # A negative zero is not a distinct decimal.
    literals = [top, "-" + top, "0", "1", "-1", "0.1", "12.50", "999999.99"]
    if scale >= 9:
        literals += ["999999.999999999", "-0.000000001", "123456789012.345678901"]
    return (
        pa.decimal128(precision, scale),
        [Decimal(v) for v in literals],
        literals,
    )


def stamps(unit, days, zone=None):
    values = []
    for day in days:
        base = dt.datetime.fromisoformat(day)
        fraction = {"s": 0, "ms": 1000, "us": 1, "ns": 1}[unit]
        for moment in (
            base,
            base + dt.timedelta(microseconds=fraction) if fraction else base,
            # The last moment the unit can hold before the next midnight.
            base.replace(hour=23, minute=59, second=59),
            base.replace(
                hour=23,
                minute=59,
                second=59,
                microsecond=dict(s=0, ms=999000).get(unit, 999999),
            ),
        ):
            values.append(moment.replace(tzinfo=SEOUL) if zone else moment)
    return pa.timestamp(unit, tz=zone), values, days


FLOATS = [0.0, -0.0, 0.1, 1.5, -1.5, 16777216.0, 1e300, 5e-324, -1e300]
SPECIAL = [math.nan, math.inf, -math.inf]
COLUMNS = {
    "id_8": integers(pa.int8(), -128, 127),
    "select": integers(pa.int64(), -(2**63), 2**63 - 1),
    "from": integers(pa.uint64(), 0, 2**64 - 1),
    "금액 (원)": (
        pa.float64(),
        FLOATS + SPECIAL,
        numbers(*FLOATS, "1.7976931348623157e308", "16777217", ".5"),
    ),
    'a "quoted" name': (
        pa.float32(),
        [0.0, -0.0, 0.1, 1.5, 16777216.0, 3e38, -3e38] + SPECIAL,
        numbers(0.0, 0.1, 1.5, "16777217", "3e38", "-1.5", "0.2"),
    ),
    "Amount": decimals(38, 9),
    "amount": decimals(10, 2),
    "where": decimals(38, 18),
    "주문 날짜": (
        pa.date32(),
        [dt.date.fromisoformat(d) for d in WIDE_DAYS],
        WIDE_DAYS,
    ),
    "order": (pa.date64(), [dt.date.fromisoformat(d) for d in DAYS], DAYS),
    "ts.s": stamps("s", DAYS),
    "ts ms": stamps("ms", DAYS),
    "Time Stamp": stamps("us", WIDE_DAYS),
    "group": stamps("ns", NS_DAYS[1:-1]),
    "시각": stamps("us", ZONED_DAYS, "Asia/Seoul"),
    "지역": (pa.string(), TEXT, TEXT),
    "Region Name": (pa.large_string(), TEXT, TEXT),
    "dictionary": (pa.dictionary(pa.int32(), pa.string()), TEXT, TEXT),
    "true": (pa.bool_(), [True, False], []),
    "raw bytes": (pa.binary(), [b"", b"x"], []),
}


def data():
    rng = random.Random(7)
    size = max(len(values) for _, values, _ in COLUMNS.values()) + 8
    columns, python = {}, {}
    for name, (type_, values, _) in COLUMNS.items():
        # Every value at least once, with NULLs mixed in.
        cells = values + [None] * 4
        cells += rng.choices(cells, k=size - len(cells))
        rng.shuffle(cells)
        columns[name] = pa.array(cells, type_)
        # Compare what is stored: a float32 column narrows 0.1.
        stored = type_ == pa.float32()
        python[name] = columns[name].to_pylist() if stored else cells
    return pa.table(columns), python


def literal(rng, kind, name):
    values = COLUMNS[name][2]
    if kind == "text":
        value = rng.choice([v for v in values if v])
        if rng.random() < 0.3 and len(value) > 1:
            start = rng.randrange(len(value) - 1)
            value = value[start : start + rng.randrange(1, 4)]
        return value
    return rng.choice(values)


def state(rng, types, count):
    rows = []
    for _ in range(count):
        name = rng.choice(list(COLUMNS))
        kind = conditions.kind(types[name])
        ops = dict(
            int=["eq", "ne", "gt", "ge", "lt", "le", "between"],
            date=["on", "onafter", "onbefore", "after", "before", "between"],
            text=["is", "isnot", "contains", "starts", "ends", "oneof", "noneof"],
            bool=["true", "false"],
            other=[],
        )
        ops["float"] = ops["decimal"] = ops["int"]
        ops["time"] = ops["date"]
        op = rng.choice(ops[kind] * 3 + ["empty", "notempty"])
        row = dict(col=name, type=types[name], op=op, a="", b="")
        if op in ("oneof", "noneof"):
            row["list"] = rng.sample([v for v in TEXT if v], rng.randrange(0, 4))
            row["empty"] = rng.random() < 0.5 or not row["list"]
        elif op not in ("empty", "notempty", "true", "false"):
            row["a"] = literal(rng, kind, name)
            if op == "between":
                row["b"] = literal(rng, kind, name)
        rows.append(row)
    return dict(match=rng.choice(["all", "any"]), rows=rows)


def single(value):
    return struct.unpack("f", struct.pack("f", value))[0]


def ordered(value):
    # DataFusion orders NaN above every number. Signed zeros are equal.
    return (1, 0.0) if math.isnan(value) else (0, value)


def keeps(row, value):
    """The same condition in plain Python, one cell at a time."""
    kind, op = conditions.kind(row["type"]), row["op"]
    blank = value is None or kind == "text" and value == ""
    if op == "empty":
        return blank
    if op == "notempty":
        return not blank
    if kind == "text":
        if op == "isnot":
            return value is None or value != row["a"]
        if op == "oneof":
            return value in row["list"] or bool(row.get("empty")) and blank
        if op == "noneof":
            if row.get("empty"):
                return not blank and value not in row["list"]
            return value is None or value not in row["list"]
        if value is None:
            return False
        a = row["a"]
        return {
            "is": lambda: value == a,
            "contains": lambda: a in value,
            "starts": lambda: value.startswith(a),
            "ends": lambda: value.endswith(a),
        }[op]()
    if op == "ne" and value is None:
        return True
    if value is None:
        return False
    if kind == "bool":
        return value is (op == "true")
    if kind in ("date", "time"):
        value = value.date() if kind == "time" else value
        convert = dt.date.fromisoformat
    elif kind == "float":
        narrow = single if row["type"] == "float" else float
        value = ordered(value)

        def convert(text):
            return ordered(narrow(float(text)))

    else:
        convert = int if kind == "int" else Decimal
    a = convert(row["a"])
    if op == "between":
        return a <= value <= convert(row["b"])
    return {
        "eq": value == a,
        "on": value == a,
        "ne": value != a,
        "gt": value > a,
        "after": value > a,
        "onafter": value >= a,
        "onbefore": value <= a,
        "ge": value >= a,
        "lt": value < a,
        "before": value < a,
        "le": value <= a,
    }[op]


def expected(built, python, size):
    combine = any if built["match"] == "any" else all
    return [
        i
        for i in range(size)
        if combine(keeps(row, python[row["col"]][i]) for row in built["rows"])
    ]


@pytest.fixture(scope="module")
def build():
    """condSQL exactly as the editor ships it, run by Node from its source."""
    logic = Path(__file__).resolve().parents[1] / "web/src/steps/filter/logic.ts"
    if not (node := shutil.which("node")) or not logic.is_file():
        pytest.skip("needs Node and the sources of the editor")
    script = (
        f"const {{ condSQL }} = await import({json.dumps(logic.as_uri())});\n"
        "let text = ''; for await (const part of process.stdin) text += part;\n"
        "process.stdout.write(JSON.stringify(JSON.parse(text).map(condSQL)));"
    )
    args = [node, "--experimental-strip-types", "--input-type=module", "-e", script]

    def convert(states):
        done = subprocess.run(
            args, input=json.dumps(states), capture_output=True, text=True
        )
        assert not done.returncode, done.stderr
        return json.loads(done.stdout)

    yield convert


def run(table, sql):
    step = dict(type="filter", condition=sql, inputs=["t"])
    return engine.transform(step, {"t": table})["#"].to_pylist()


def test_built_conditions_match_python_and_parse_back(build):
    table, python = data()
    size = len(table)
    table = table.append_column("#", pa.array(range(size)))
    types = {f.name: str(f.type) for f in table.schema}
    rng = random.Random(2026)
    states = []
    # Every column with every operator, then mixtures of rows.
    for _ in range(2200):
        states.append(state(rng, types, 1))
    for _ in range(500):
        states.append(state(rng, types, rng.randrange(2, 5)))
    built = build(states)
    again, failures = [], []
    for wanted, result in zip(states, built):
        assert result["problem"] is None, (wanted, result)
        sql = result["sql"]
        try:
            got = run(table, sql)
        except Exception as exc:
            failures.append((sql, str(exc)[:300]))
            continue
        if got != expected(wanted, python, size):
            failures.append((sql, wanted, got, expected(wanted, python, size)))
        parsed = conditions.parse(sql, types)
        if parsed is None:
            failures.append((sql, "not read back"))
            continue
        for row in parsed["rows"]:
            row["type"] = types[row["col"]]
        again.append((sql, parsed, wanted))
    seen = {}
    for f in failures:
        seen.setdefault((f[0].split()[-1][:4] if len(f) == 2 else f[0][:12]), f)
    assert not failures, "\n".join(
        [str(len(failures))] + [repr(v) for v in list(seen.values())[:25]]
    )
    rebuilt = build([parsed for _, parsed, _ in again])
    for (sql, parsed, wanted), result in zip(again, rebuilt):
        assert result == dict(sql=sql, problem=None), (wanted, parsed)
        reread = conditions.parse(result["sql"], types)
        for row in reread["rows"]:
            row["type"] = types[row["col"]]
        assert reread == parsed
    covered = {(r["col"], r["op"]) for s in states for r in s["rows"]}
    for name in COLUMNS:
        assert (name, "empty") in covered and (name, "notempty") in covered


def test_conditions_survive_yaml(build):
    table, _ = data()
    types = {f.name: str(f.type) for f in table.schema}
    rng = random.Random(5)
    for result in build([state(rng, types, 3) for _ in range(150)]):
        steps = {
            "a": dict(type="file", path="a.csv", inputs=[]),
            "kept": dict(type="filter", condition=result["sql"], inputs=["a"]),
        }
        text = pipeline.render("{}", steps)
        read = pipeline.compile_graph(pipeline.parse(text))["steps"]["kept"]
        assert read["condition"] == result["sql"]


def test_unfinished_and_invalid_rows_are_named(build):
    cases = [
        (dict(col="", type="", op=""), "column"),
        (dict(col="a", type="int64", op="gt", a=""), "value"),
        (dict(col="a", type="int64", op="gt", a="1.5"), "whole"),
        (dict(col="a", type="int8", op="gt", a="128"), "range"),
        (dict(col="a", type="uint8", op="gt", a="-1"), "range"),
        (dict(col="a", type="double", op="gt", a="1,5"), "number"),
        (dict(col="a", type="double", op="gt", a="0,001"), "number"),
        (dict(col="a", type="double", op="gt", a="1,000,00"), "number"),
        (dict(col="a", type="int64", op="gt", a="1 000"), "whole"),
        (dict(col="a", type="double", op="gt", a="nan"), "number"),
        (dict(col="a", type="double", op="gt", a="1e999"), "range"),
        (dict(col="a", type="decimal128(5, 2)", op="eq", a="1.234"), "range"),
        (dict(col="a", type="decimal128(5, 2)", op="eq", a="1000"), "range"),
        (dict(col="a", type="date32[day]", op="on", a=""), "date"),
        (dict(col="a", type="date32[day]", op="on", a="2026-02-30"), "date"),
        (dict(col="a", type="timestamp[ns]", op="on", a="1600-01-01"), "range"),
        (dict(col="a", type="timestamp[ns]", op="on", a="2262-04-11"), "range"),
        (dict(col="a", type="string", op="is", a=""), "value"),
        (dict(col="a", type="string", op="oneof", list=[]), "pick"),
        (dict(col="a", type="binary", op="eq", a="x"), "operator"),
    ]
    results = build([dict(match="all", rows=[row]) for row, _ in cases])
    for (row, code), result in zip(cases, results):
        assert result == dict(sql="", problem=dict(index=0, code=code)), row


TYPES = {
    "n": "int64",
    "f": "double",
    "d": "decimal128(10, 2)",
    "s": "string",
    "day": "date32[day]",
    "at": "timestamp[us]",
    "ok": "bool",
    "Mixed Case": "int64",
}


@pytest.mark.parametrize(
    "sql, match, ops",
    [
        ("n > 1", "all", ["gt"]),
        ("N = -3 and \"s\" = 'x'", "all", ["eq", "is"]),
        ("n != 1 OR n IS NULL", "all", ["ne"]),
        ("at >= CAST('2026-01-01 00:00:00' AS TIMESTAMP(6))", "all", ["onafter"]),
        ("at < CAST('2026-01-01 00:00:00' AS TIMESTAMP(6))", "all", ["before"]),
        (
            "day > date '2026-01-01' and day >= date '2026-01-01' "
            "and day < date '2026-02-01' and day <= date '2026-02-01'",
            "all",
            ["after", "onafter", "before", "onbefore"],
        ),
        ("(n != 1 OR n IS NULL)", "all", ["ne"]),
        ("day between date '2026-01-01' and date '2026-02-01'", "all", ["between"]),
        ("ok = false or ok is null or d = 3", "any", ["false", "empty", "eq"]),
        ('"Mixed Case" >= 2', "all", ["ge"]),
        ("s IN ('a', 'b') AND n IS NOT NULL", "all", ["oneof", "notempty"]),
    ],
)
def test_hand_written_sql_opens_as_rows(sql, match, ops):
    state = conditions.parse(sql, TYPES)
    assert state["match"] == match
    assert [r["op"] for r in state["rows"]] == ops


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "n > 1 AND (f < 2 OR s = 'x')",
        "n > 1 AND f < 2 OR s = 'x'",
        "n <> 1",
        "n != 1 OR n IS NULL OR f > 2",
        "s <> 'x'",
        "s NOT IN ('x')",
        "s IS NULL",
        "s = ''",
        "s LIKE 'a%'",
        "lower(s) = 'a'",
        "NOT contains(s, 'x')",
        "contains(s, '')",
        "n + 1 > 2",
        "n > f",
        "1 < n",
        "n > 1.5",
        "n = '1'",
        "s = 1",
        "d = 1.5",
        "day > '2026-01-01'",
        "day = DATE '2026-02-30'",
        "at = TIMESTAMP '2026-01-01 00:00:00'",
        "ok",
        "Mixed Case > 1",
        "t.n > 1",
        "missing > 1",
        "n > 1 -- only positive",
        "n > 1 /* why */",
        "n IN (1, 2)",
        "n NOT BETWEEN 1 AND 2",
        "n > 1; DROP TABLE t",
        "n >",
        "n IS NOT DISTINCT FROM 1",
        "s = E'a\\nb'",
    ],
)
def test_sql_that_rows_cannot_say_stays_sql(sql):
    assert conditions.parse(sql, TYPES) is None


@pytest.mark.parametrize("unit, digits", [("s", 0), ("ms", 3), ("us", 6), ("ns", 9)])
def test_each_date_operator_reopens_as_chosen(build, unit, digits):
    for type_ in (f"timestamp[{unit}]", "date32[day]"):
        last = "2026-12-01" if unit == "ns" else "9999-12-31"
        rows = [
            dict(col="at", type=type_, op=op, a=day, b=day if op == "between" else "")
            for op in ("on", "onafter", "onbefore", "after", "before", "between")
            for day in ("1969-12-31", last)
        ]
        built = build([dict(match="all", rows=[row]) for row in rows])
        for row, result in zip(rows, built):
            assert result["problem"] is None, row
            read = conditions.parse(result["sql"], {"at": type_})["rows"][0]
            # A single day between itself is that day.
            op = "on" if row["op"] == "between" and "time" in type_ else row["op"]
            assert (read["op"], read["a"]) == (op, row["a"]), result["sql"]
    for sql in ("at > {}", "at <= {}", "at >= {} + INTERVAL '2 DAY'"):
        midnight = f"CAST('2026-01-01 00:00:00' AS TIMESTAMP({digits}))"
        types = {"at": f"timestamp[{unit}]"}
        assert conditions.parse(sql.format(midnight), types) is None


def test_thousands_separators_are_not_written(build):
    cases = [
        ("int64", "1,000", "1000"),
        ("int64", "-12,345,678", "-12345678"),
        ("double", "+1,234.5", "1234.5"),
        ("decimal128(10, 2)", "9,999.50", "CAST('9999.50' AS DECIMAL(10, 2))"),
    ]
    built = build(
        [
            dict(match="all", rows=[dict(col="a", type=t, op="gt", a=typed)])
            for t, typed, _ in cases
        ]
    )
    for (_, _, written), result in zip(cases, built):
        assert result == dict(sql=f'"a" > {written}', problem=None)


def test_values_and_examples():
    table = pa.table({"s": ["b", "a", "b", "", None, "Ab"], "n": [None, 2, 3, 4, 5, 6]})
    result = step_input.values(table, "s", "")
    assert result == dict(values=[["b", 2], ["Ab", 1], ["a", 1]], distinct=3, blank=2)
    assert step_input.values(table, "s", "A")["values"] == [["Ab", 1], ["a", 1]]
    many = pa.table({"s": [f"v{i:04}" for i in range(450)]})
    result = step_input.values(many, "s", "")
    assert len(result["values"]) == 200 and result["distinct"] == 450
    assert step_input.values(many, "s", "v0449")["values"] == [["v0449", 1]]
    assert step_input.examples(table) == {"s": "b", "n": "2"}
