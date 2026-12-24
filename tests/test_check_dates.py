"""Allowed values and ranges of date and timestamp columns."""

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pyarrow as pa
import pytest

from icebrewer import integrity, run_date

DATES = pa.array([date(2026, 1, 1), date(2026, 1, 31), date(2026, 2, 1), None])
TIMES = pa.array(
    [datetime(2025, 12, 31, 23), datetime(2026, 1, 31, 23, 59), datetime(2026, 2, 1)]
)


def bad(kind, col, arg):
    return integrity.bad_mask(kind, col, arg, None).to_pylist()


@pytest.mark.parametrize(
    "low,high",
    [
        ("2026-01-01", "2026-01-31"),
        (date(2026, 1, 1), date(2026, 1, 31)),
        ("2026-01-01", "$run_date"),
    ],
)
def test_range_of_dates_and_times(low, high):
    with run_date.bound({"days_ago": 0, "timezone": "UTC"}, "2026-01-31"):
        assert bad("range", DATES, [low, high]) == [False, False, True, False]
        assert bad("range", TIMES, [low, high]) == [True, False, True]


def test_allowed_dates_and_times():
    assert bad("values", DATES, ["2026-01-01", date(2026, 2, 1)]) == [
        False,
        True,
        False,
        False,
    ]
    assert bad("values", TIMES, ["2026-01-31", "2026-02-01"]) == [True, False, False]
    with run_date.bound({"days_ago": 0, "timezone": "UTC"}, "2026-02-01"):
        assert bad("values", TIMES, ["$run_date"]) == [True, True, False]


def test_zoned_times_take_the_day_of_the_job():
    at = datetime(2026, 1, 31, 16, tzinfo=timezone.utc)  # 1 February in Seoul
    col = pa.array([at], pa.timestamp("us", "UTC"))
    assert bad("range", col, [None, "2026-01-31"]) == [False]
    with run_date.bound({"days_ago": 0, "timezone": "Asia/Seoul"}, "2026-02-01"):
        assert bad("range", col, [None, "2026-01-31"]) == [True]


@pytest.mark.parametrize("value", [5, "today", "2026-02-30", datetime(2026, 1, 1)])
def test_not_a_date(value):
    with pytest.raises(ValueError, match="Expected a date"):
        bad("range", DATES, [value, None])


def test_reversed_and_wrong_column():
    with pytest.raises(ValueError, match="Reversed"):
        bad("range", TIMES, ["2026-02-01", "2026-01-01"])
    with pytest.raises(ValueError, match="numeric or date"):
        bad("range", pa.array(["a"]), ["a", "b"])
    assert bad("range", TIMES, [None, date(9999, 12, 31)]) == [False, False, False]


@pytest.mark.parametrize("zone", [None, "UTC", "Asia/Seoul", "America/New_York"])
def test_the_last_day_of_the_calendar_has_no_end(zone):
    # The usual mark for "still valid".
    values = [datetime(9999, 12, 31), datetime(9999, 12, 31, 12), datetime(2026, 1, 2)]
    col = pa.array(values, pa.timestamp("us", zone))
    if zone:
        local = [v.replace(tzinfo=ZoneInfo(zone)) for v in values]
        col = pa.array(local, pa.timestamp("us", zone))
    assert bad("range", col, ["2026-01-01", "9999-12-31"]) == [False, False, False]
    assert bad("values", col, ["9999-12-31"]) == [False, False, True]


@pytest.mark.parametrize("kind,arg", [("range", ["2026-01-01", None]), ("values", ["x"])])
def test_a_column_without_values_passes(kind, arg):
    assert bad(kind, pa.chunked_array([pa.nulls(2)]), arg) == [False, False]
