from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from icebrewer import schedule_file, schedule_times

UTC = timezone.utc


def at(text):
    return datetime.fromisoformat(text).astimezone(UTC)


def calendar(rule, zone="UTC"):
    return schedule_times.cron(rule, ZoneInfo(zone))


@pytest.mark.parametrize(
    "text, now, due",
    [
        ("1m", "2026-03-01T10:07:59+00:00", "2026-03-01T10:07:00+00:00"),
        ("5m", "2026-03-01T10:07:00+00:00", "2026-03-01T10:05:00+00:00"),
        ("15m", "2026-03-01T10:15:00+00:00", "2026-03-01T10:15:00+00:00"),
        ("1h", "2026-03-01T10:59:00+00:00", "2026-03-01T10:00:00+00:00"),
        ("24h", "2026-03-01T23:59:00+00:00", "2026-03-01T00:00:00+00:00"),
    ],
)
def test_every_counts_from_1970(text, now, due):
    assert schedule_times.every(text).latest(at(now)) == at(due)


@pytest.mark.parametrize("text", ["0m", "25h", "90s", "5", "m", "-5m", "1d"])
def test_an_interval_outside_one_minute_to_a_day_is_refused(text):
    with pytest.raises(ValueError, match="every must be from 1m to 24h"):
        schedule_times.every(text)


@pytest.mark.parametrize(
    "rule, zone, after, due",
    [
        # Half-hour zone.
        ("0 3 * * *", "Asia/Kolkata", "2026-03-01T00:00:00+00:00", "2026-03-01T21:30:00+00:00"),
        # Weekdays in Seoul: Friday evening goes to Monday.
        ("30 8 * * 1-5", "Asia/Seoul", "2026-03-06T00:00:00+00:00", "2026-03-08T23:30:00+00:00"),
        # Month end and leap day.
        ("0 0 31 * *", "UTC", "2026-04-01T00:00:00+00:00", "2026-05-31T00:00:00+00:00"),
        ("0 0 29 2 *", "UTC", "2026-01-01T00:00:00+00:00", "2028-02-29T00:00:00+00:00"),
        # Day of month OR day of week where both are limited.
        ("0 0 13 * 5", "UTC", "2026-03-07T00:00:00+00:00", "2026-03-13T00:00:00+00:00"),
        ("0 0 15 * 1", "UTC", "2026-03-10T00:00:00+00:00", "2026-03-15T00:00:00+00:00"),
        # 7 is Sunday too.
        ("0 0 * * 7", "UTC", "2026-03-02T00:00:00+00:00", "2026-03-08T00:00:00+00:00"),
    ],
)
def test_calendar(rule, zone, after, due):
    timing = calendar(rule, zone)
    assert timing.after(at(after)) == at(due)
    assert timing.latest(at(due)) == at(due)


def test_a_time_which_the_clock_skips_runs_at_the_jump():
    timing = calendar("30 2 * * *", "America/New_York")
    assert timing.after(at("2026-03-07T12:00:00+00:00")) == at("2026-03-08T03:00:00-04:00")
    assert timing.latest(at("2026-03-08T06:59:00+00:00")) == at("2026-03-07T02:30:00-05:00")


def test_a_time_which_comes_twice_runs_once_unless_every_hour_runs():
    once = calendar("30 1 * * *", "America/New_York")
    first = at("2026-11-01T01:30:00-04:00")
    assert once.after(at("2026-11-01T00:00:00-04:00")) == first
    assert once.after(first) == at("2026-11-02T01:30:00-05:00")
    both = calendar("30 * * * *", "America/New_York")
    assert both.after(first) == at("2026-11-01T01:30:00-05:00")


@pytest.mark.parametrize(
    "rule", ["* * * *", "60 * * * *", "* 24 * * *", "@daily", "*/0 * * * *", "5/5 * * * *", "0 0 30 2 *", "0 0 * JAN *", "1,,2 * * * *"]
)
def test_a_wrong_cron_line_is_refused(rule):
    with pytest.raises(ValueError, match="cron needs five fields"):
        calendar(rule)


def test_the_file():
    plan = schedule_file.parse(
        """
timezone: Asia/Seoul
all: {daily: "03:00"}
jobs:
  blocks: {every: 5m}
  report: {weekdays: "08:30"}
  odd: {cron: "*/10 9-18 * * 1-5"}
maintain: {daily: 04:00, keep_days: 7}
"""
    )
    assert [e.key for e in plan.entries] == [
        "all", "job.blocks", "job.report", "job.odd", "maintain"
    ]
    assert plan.keep_days == 7
    assert plan.entry("job.report").when.after(at("2026-03-06T00:00:00+00:00")) == at(
        "2026-03-09T08:30:00+09:00"
    )
    assert schedule_file.parse("").entries == ()
    assert schedule_file.parse("jobs: {a: {every: 1m}}").entry("job.a").job == "a"


@pytest.mark.parametrize(
    "text, said",
    [
        ("jobs: {a: {every: 1m, daily: '03:00'}}", "a needs exactly one of"),
        ("jobs: {a: {}}", "a needs exactly one of"),
        ("jobs: {a: {daily: '03:00'}}", "add timezone"),
        ("timezone: Asia/Seoul\njobs: {a: {daily: '24:00'}}", "a needs a time"),
        ("timezone: Mars/Base", "Unknown time zone"),
        ("job: {}", "does not take job"),
        ("- a", "needs keys such as"),
        ("jobs: {a: {every: 1m}, a: {every: 2m}}", "not valid YAML"),
        ("<<<<<<< ours\njobs:", "not valid YAML"),
        ("maintain: {every: 1h, keep_days: 0}", "keep_days"),
    ],
)
def test_a_wrong_file_is_refused(text, said):
    with pytest.raises(ValueError, match=said):
        schedule_file.parse(text)
