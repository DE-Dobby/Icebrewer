"""Rules on date columns, and on columns without a value."""

from datetime import date

import pyarrow as pa
import pytest

from icebrewer import integrity, run_date

DATES = pa.array([date(2026, 1, 1), date(2026, 1, 31), date(2026, 2, 1), None])


def bad(kind, col, arg):
    return integrity.bad_mask(kind, col, arg, None, "d").to_pylist()


def test_the_run_date_bounds_a_date_column():
    with run_date.bound({"days_ago": 0, "timezone": "UTC"}, "2026-01-31"):
        assert bad("values", DATES, ["$run_date"]) == [True, False, True, False]
        assert bad("range", DATES, [None, "$run_date"]) == [False, False, True, False]


def test_a_written_date_is_not_compared():
    with run_date.bound({"days_ago": 0, "timezone": "UTC"}, "2026-01-31"):
        with pytest.raises(ValueError, match=r"Column d is a date.*\$run_date only"):
            bad("values", DATES, ["2026-01-01"])
        with pytest.raises(ValueError, match="numeric column"):
            bad("range", DATES, ["2026-01-01", None])


@pytest.mark.parametrize("kind,arg", [("range", [1, None]), ("values", ["x"])])
def test_a_column_without_values_passes(kind, arg):
    assert bad(kind, pa.chunked_array([pa.nulls(2)]), arg) == [False, False]
