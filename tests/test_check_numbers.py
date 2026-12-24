"""The numbers of a check, compared with a decimal column as they were written."""

from decimal import Decimal

import pyarrow as pa
import pytest

from icebrewer import i18n, integrity, pipeline, server

LONG = "1234567890123.4567"


def result(column, rule):
    """The result of the one check written in this YAML."""
    step = {"type": "check", **pipeline.parse(rule)}
    table = pa.table({"v": column})
    return integrity.evaluate(step, table, table, None)[0]


def money(*values, precision=38, scale=4):
    return pa.array([Decimal(v) for v in values], pa.decimal128(precision, scale))


@pytest.mark.parametrize(
    "rule",
    [
        f"values: {{v: [{LONG}, 1.0000]}}",
        f"range: {{v: [1.0000, {LONG}]}}",
        "values: {v: [1.2345678901234567e+12, +1.0]}",
    ],
)
def test_a_long_decimal_is_compared_as_written(rule):
    assert result(money(LONG, "1.0000"), rule)["ok"]


@pytest.mark.parametrize(
    "rule,bad",
    [
        (f"values: {{v: [{LONG}]}}", 2),
        (f"range: {{v: [{LONG}, null]}}", 1),
        (f"range: {{v: [null, {LONG}]}}", 1),
        # More digits than the column has, past the edge in either direction.
        (f"range: {{v: [{LONG}00000001, null]}}", 2),
        (f"range: {{v: [null, {LONG[:-1]}69999999999]}}", 2),
    ],
)
def test_the_edges_of_a_long_decimal(rule, bad):
    near = money("1234567890123.4566", LONG, "1234567890123.4568")
    assert result(near, rule)["existing"] + result(near, rule)["new"] == bad


def test_long_numbers_with_the_same_float_are_not_the_same():
    a, b = (pipeline.parse(f"a: {LONG[:-1]}{d}")["a"] for d in "78")
    assert a == b and not pipeline.same_value(a, b)


def test_a_number_which_only_yaml_reads_stays_a_float():
    value = pipeline.parse("%YAML 1.1\n---\na: 1:30.5\n")["a"]
    assert integrity.written(value) == 90.5
    assert result(money("90.5"), "values: {v: [90.5]}")["ok"]


@pytest.mark.parametrize(
    "written",
    [LONG, "1.0000", "-0.10", "1.5e+3", "+1.5", ".5", "1.0"],
)
def test_the_browser_gets_and_returns_the_number(written):
    value = pipeline.parse(f"a: {written}")["a"]
    steps = {"c": {"type": "check", "values": {"v": [value]}}}
    token = server.browser_result({"steps": steps})["steps"]["c"]["values"]["v"][0]
    back = server.parse_number(token)
    assert pipeline.same_value(back, value)
    if not written.startswith(("+", ".")):
        assert token == {"number": written}
        assert pipeline.dump({"a": back}) == f"a: {written}\n"


@pytest.mark.parametrize(
    "column,rule,kind,words",
    [
        (money("0.1"), 'values: {v: ["0.10"]}', "badCheckNumber", '"0.10"'),
        (money("0.1"), "range: {v: [0, true]}", "badCheckNumber", "true"),
        (money("0.1"), "range: {v: [.nan, 1.0]}", "badCheckNumber", ".nan"),
        (pa.array([1]), 'values: {v: ["1"]}', "badCheckNumber", '"1"'),
        (pa.array(["1"]), "values: {v: [1.50]}", "badCheckText", "1.50"),
        (pa.array([True]), "values: {v: [yes]}", "badCheckBool", '"yes"'),
        (pa.array([b"x"]), "values: {v: [1]}", "badCheckType", "binary"),
        (pa.array([1], pa.date32()), "values: {v: [5]}", "badCheckColumnDate", "5"),
    ],
)
def test_a_value_which_does_not_suit_its_column(column, rule, kind, words):
    error = result(column, rule)["error"]
    type_ = str(column.type)
    value = error.rsplit("got ", 1)[-1]
    assert error == i18n.strings("en")[kind].format(column="v", type=type_, v=value)
    assert words in error
    said = i18n.translate_error(error, "ko")
    assert said == i18n.strings("ko")[kind].format(column="v", type=type_, v=value)
