"""date_trunc over the whole range of dates and timestamps."""

from datetime import date, datetime, timedelta, timezone

import pyarrow as pa
import pytest

from icebrewer import engine
from icebrewer.i18n import translate_error
from icebrewer.state import SettingsError

# The borders of the nanosecond range, far outside it, and ordinary days.
DAYS = [
    date(1, 1, 1),
    date(1600, 3, 15),
    date(1677, 9, 21),
    date(1677, 9, 22),
    date(1969, 12, 28),
    date(1970, 1, 1),
    date(2024, 5, 5),
    date(2024, 5, 6),
    date(2262, 4, 11),
    date(2262, 4, 12),
    date(9999, 12, 31),
    None,
]
PARTS = ("day", "week", "month", "quarter", "year")


def truncated(value, part):
    if value is None:
        return None
    day = date(value.year, value.month, value.day)
    if part == "week":
        day -= timedelta(days=day.weekday())
    elif part == "month":
        day = day.replace(day=1)
    elif part == "quarter":
        day = date(day.year, (day.month - 1) // 3 * 3 + 1, 1)
    elif part == "year":
        day = date(day.year, 1, 1)
    return datetime(day.year, day.month, day.day)


def column(kind, days=DAYS):
    if kind == "date":
        return pa.array(days, pa.date32())
    zone = "UTC" if kind == "utc" else None
    late = [
        None if d is None else datetime(d.year, d.month, d.day, 23, 59, 59, 999999)
        for d in days
    ]
    return pa.array(late, pa.timestamp("us", zone))


def naive(value):
    return value and value.replace(tzinfo=None)


def transform(kind, data, **settings):
    return engine.transform(dict(type=kind, inputs=["a"], **settings), {"a": data})


@pytest.mark.parametrize("part", PARTS)
@pytest.mark.parametrize("kind", ["date", "timestamp", "utc"])
def test_every_part_over_the_whole_range(kind, part):
    data = pa.table(dict(d=column(kind), n=range(len(DAYS))))
    expr = f"date_trunc('{part}', d)"
    expected = [truncated(d, part) for d in DAYS]

    computed = transform("tidy", data, columns={"t": {"sql": expr}})
    assert [naive(v) for v in computed["t"].to_pylist()] == expected
    assert computed["t"].type == pa.timestamp("us", "UTC" if kind == "utc" else None)

    grouped = transform(
        "aggregate", data, group_by={"t": expr}, metrics="count(*) AS c"
    )
    found = {naive(v): c for v, c in zip(*grouped.to_pydict().values())}
    assert found == {v: expected.count(v) for v in expected}

    text = transform("aggregate", data, group_by=expr, metrics="max(n) AS n")
    assert {naive(v) for v in text.column(0).to_pylist()} == set(expected)

    kept = transform("filter", data, condition=f"{expr} >= '2000-01-01'")
    assert kept["n"].to_pylist() == [
        n for n, v in enumerate(expected) if v and v >= datetime(2000, 1, 1)
    ]


def test_a_date_filter_compares_with_date_literals():
    data = pa.table(dict(d=column("date")))
    kept = transform(
        "filter", data, condition="date_trunc('month', d) = date '9999-12-01'"
    )
    assert kept["d"].to_pylist() == [date(9999, 12, 31)]


def test_in_range_data_is_calculated_as_before():
    data = pa.table(dict(d=column("date", [date(2024, 5, 17)])))
    out = transform(
        "aggregate", data, group_by="date_trunc('month', d)", metrics="count(*) AS c"
    )
    assert out.schema.field(0).type == pa.timestamp("us")


def test_nested_calls_quoted_names_and_metrics():
    data = pa.table({"Sold on": column("date")})
    out = transform(
        "aggregate",
        data,
        group_by={"y": "date_trunc('year', date_trunc('week', \"Sold on\"))"},
        metrics='max(DATE_TRUNC(\'month\', "Sold on")) AS "date_trunc(x)"',
    )
    assert datetime(9999, 1, 1) in out["y"].to_pylist()
    assert datetime(9999, 12, 1) in out["date_trunc(x)"].to_pylist()


@pytest.mark.parametrize(
    "kind,settings,value",
    [
        ("sql", dict(query="SELECT date_trunc('month', d) FROM a"), "0001-01-01"),
        (
            "tidy",
            dict(columns={"t": {"sql": "d < timestamp '2020-01-01 00:00:00'"}}),
            "0001-01-01",
        ),
        (
            "filter",
            dict(condition="arrow_cast(d, 'Timestamp(Nanosecond, None)') IS NULL"),
            "0001-01-01",
        ),
    ],
)
def test_what_cannot_be_calculated_names_the_value(kind, settings, value):
    data = pa.table(dict(d=column("date")))
    with pytest.raises(SettingsError, match=f"Cannot calculate with {value}") as e:
        transform(kind, data, **settings)
    assert "1677-09-22 to 2262-04-11" in str(e.value)
    assert value in translate_error(str(e.value), "ko")
    assert "계산할 수 없어요" in translate_error(str(e.value), "ko")


def test_another_time_zone_is_refused_by_name():
    data = pa.table(
        dict(
            t=pa.array(
                [datetime(9999, 12, 31, tzinfo=timezone.utc)],
                pa.timestamp("us", "Asia/Seoul"),
            )
        )
    )
    with pytest.raises(SettingsError, match="Cannot calculate with 9999-12-3"):
        transform("tidy", data, columns={"m": {"sql": "date_trunc('month', t)"}})
