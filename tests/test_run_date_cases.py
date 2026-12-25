"""Run date edge cases: clocks, daylight saving, paths, Resume, concurrency.

Days and boundaries are written out by hand or worked out with plain Python.
"""

import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from previews import previewed

from icebrewer import (
    cli,
    engine,
    i18n,
    jobs,
    notify,
    pipeline,
    preview,
    run_date,
    server,
    storage,
)


def clock(monkeypatch, instant):
    """Make now() answer this UTC instant wherever a run date is fixed."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(jobs, "datetime", Clock)
    monkeypatch.setattr(run_date, "datetime", Clock)


def rule(days=1, zone="Asia/Seoul"):
    return {"days_ago": days, "timezone": zone}


@pytest.mark.parametrize(
    "instant,zone,days,expected",
    [
        # 00:00 and 08:59 in Seoul are still the previous day in UTC.
        (datetime(2026, 12, 22, 15, 0, tzinfo=UTC), "Asia/Seoul", 1, "2026-12-22"),
        (datetime(2026, 12, 22, 14, 59, 59, tzinfo=UTC), "Asia/Seoul", 1, "2026-12-21"),
        (datetime(2026, 12, 22, 23, 59, tzinfo=UTC), "Asia/Seoul", 0, "2026-12-23"),
        (datetime(2026, 12, 22, 23, 59, tzinfo=UTC), "UTC", 0, "2026-12-22"),
        (datetime(2024, 3, 1, 3, 0, tzinfo=UTC), "UTC", 1, "2024-02-29"),
        (datetime(2025, 3, 1, 3, 0, tzinfo=UTC), "UTC", 1, "2025-02-28"),
        (datetime(2025, 1, 1, 0, 0, tzinfo=UTC), "UTC", 366, "2024-01-01"),
        (datetime(2026, 3, 8, 4, 59, tzinfo=UTC), "America/New_York", 0, "2026-03-07"),
        (datetime(2026, 3, 9, 4, 0, tzinfo=UTC), "America/New_York", 0, "2026-03-09"),
        (datetime(2026, 11, 2, 4, 59, tzinfo=UTC), "America/New_York", 0, "2026-11-01"),
    ],
)
def test_today_in_the_jobs_zone(instant, zone, days, expected):
    assert run_date.today(rule(days, zone), instant).isoformat() == expected


@pytest.mark.parametrize(
    "day,zone,start,end,hours",
    [
        ("2026-03-08", "America/New_York", "03-08T05", "03-09T04", 23),
        ("2026-11-01", "America/New_York", "11-01T04", "11-02T05", 25),
        ("2026-06-01", "Asia/Seoul", "05-31T15", "06-01T15", 24),
        # Chile skips midnight itself. The day starts where the clock lands.
        ("2026-09-06", "America/Santiago", "09-06T04", "09-07T03", 23),
    ],
)
def test_daylight_saving_days(day, zone, start, end, hours):
    bound = run_date.Bound(date.fromisoformat(day), zone)
    lo, hi = bound.range(True)
    assert (lo, hi) == tuple(
        datetime.fromisoformat(f"2026-{t}:00+00:00") for t in (start, end)
    )
    assert hi - lo == timedelta(hours=hours)
    assert bound.range(False) == (
        datetime.fromisoformat(day),
        datetime.fromisoformat(day) + timedelta(1),
    )


@pytest.mark.parametrize(
    "value",
    [
        None,
        {},
        {"days_ago": -1},
        {"days_ago": 367},
        {"days_ago": True},
        {"days_ago": "1"},
        {"days_ago": 1, "timezone": "Seoul"},
        {"days_ago": 1, "timezone": "localtime"},
        {"days_ago": 1, "hours": 1},
    ],
)
def test_bad_rule(value):
    with pytest.raises(ValueError):
        run_date.parse(value)


@pytest.mark.parametrize(
    "value", ["2026-2-1", "2026-02-30", "20260201", "today", "", 20260201]
)
def test_bad_date(value):
    with pytest.raises(ValueError, match="Bad run date"):
        run_date.parse_date(value)


@pytest.mark.parametrize(
    "sql,count",
    [
        ("d = $run_date", 1),
        ("s = '$run_date' -- $run_date", 0),
        ('"$run_date" = 1 /* $run_date */', 0),
        ("s = 'it''s $run_date' AND d < $run_date", 1),
        ("$run_dates + a$run_date + $RUN_DATE", 0),
        ("$run_date::varchar || $run_date", 2),
    ],
)
def test_only_real_placeholders(sql, count):
    assert len(run_date.spans(sql)) == count


def test_dialect_quoting():
    assert not run_date.spans("s = $tag$ $run_date $tag$", "postgres")
    assert not run_date.spans("s = E'\\' $run_date'", "postgres")
    assert not run_date.spans("s = 'a\\' $run_date' # $run_date", "mysql")
    assert len(run_date.spans("`$run_date` = $run_date", "mysql")) == 1


# Timestamps

# Instants around the Seoul day 2026-06-02: it runs from 06-01 15:00Z.
INSTANTS = [
    datetime(2026, 6, 1, 14, 59, 59, 999999, tzinfo=UTC),
    datetime(2026, 6, 1, 15, 0, tzinfo=UTC),
    datetime(2026, 6, 2, 0, 0, tzinfo=UTC),
    datetime(2026, 6, 2, 14, 59, 59, 999999, tzinfo=UTC),
    datetime(2026, 6, 2, 15, 0, tzinfo=UTC),
]
SEOUL_DAY = [1, 2, 3]  # indexes of INSTANTS inside it
NAIVE = [i.replace(tzinfo=None) for i in INSTANTS]
NAIVE_DAY = [2, 3, 4]  # written 06-02, whatever the zone of the job


def stamps(path, ids=None, zoned=True):
    ids = range(5) if ids is None else ids
    values = INSTANTS if zoned else NAIVE
    pq.write_table(
        pa.table(
            {
                "id": pa.array(list(ids), pa.int64()),
                "at": pa.array(
                    [values[i % 5] for i in ids],
                    pa.timestamp("us", "UTC" if zoned else None),
                ),
            }
        ),
        path,
    )


def ids(root, name="shop.t"):
    data = storage.catalog(root).load_table(name).scan().to_arrow()
    return sorted(data["id"].to_pylist())


def write_job(path, steps, serve, days="run_date: {days_ago: 1, timezone: Asia/Seoul}"):
    path.write_text(f"{days}\ncollect:\n  src: src.parquet\n{steps}serve:\n{serve}")
    return path


@pytest.mark.parametrize("zoned,expected", [(True, SEOUL_DAY), (False, NAIVE_DAY)])
@pytest.mark.parametrize(
    "step",
    [
        "filter: \"at >= $run_date AND at < $run_date + INTERVAL '1 day'\"",
        'filter: "CAST(at AS DATE) = $run_date"',
        'sql: "SELECT * FROM src WHERE at >= $run_date AND at < $run_date'
        " + INTERVAL '1 day'\"",
    ],
)
def test_sql_means_the_jobs_day(tmp_path, zoned, expected, step):
    stamps(tmp_path / "src.parquet", zoned=zoned)
    job = write_job(
        tmp_path / "job.yaml",
        f"transform:\n  day: {{from: src, {step}}}\n",
        "  shop.t: {from: day, mode: overwrite}\n",
    )
    jobs.run(tmp_path, job, date="2026-06-02")
    assert ids(tmp_path) == expected
    out = storage.catalog(tmp_path).load_table("shop.t").scan().to_arrow()
    # The instants are stored unchanged.
    values = INSTANTS if zoned else NAIVE
    assert sorted(out["at"].to_pylist()) == [values[i] for i in expected]


def test_computed_columns_and_groups_bind(tmp_path):
    stamps(tmp_path / "src.parquet")
    job = write_job(
        tmp_path / "job.yaml",
        "transform:\n"
        "  made:\n"
        "    from: src\n"
        "    columns:\n"
        '      today: {sql: "CAST(at AS DATE) = $run_date"}\n'
        "      note: {sql: \"'$run_date'\"}\n"
        '      day: {sql: "$run_date"}\n'
        "  summed:\n"
        "    from: made\n"
        '    group_by: "day"\n'
        '    metrics: {hits: "sum(CASE WHEN today THEN 1 ELSE 0 END)",'
        ' text: "max(note)", on_day: "count(*) FILTER (WHERE day = $run_date)"}\n',
        "  shop.t: {from: summed, mode: overwrite}\n",
    )
    jobs.run(tmp_path, job, date="2026-06-02")
    out = storage.catalog(tmp_path).load_table("shop.t").scan().to_arrow()
    assert out.to_pylist() == [
        {"day": date(2026, 6, 2), "hits": 3, "text": "$run_date", "on_day": 5}
    ]


@pytest.mark.parametrize("zoned,expected", [(True, SEOUL_DAY), (False, NAIVE_DAY)])
@pytest.mark.parametrize("partition", ["", ", table: {partition: ['day(at)']}"])
def test_replace_date_of_timestamps(tmp_path, zoned, expected, partition):
    serve = (
        "  shop.t: {from: src, mode: replace_date, date_column: at" + partition + "}\n"
    )
    job = write_job(tmp_path / "job.yaml", "", serve)
    source = tmp_path / "src.parquet"
    other = [i for i in range(5) if i not in expected]
    # Another day's rows are already there, on both sides of the boundary.
    # As written, the second moment is still on the day before.
    days = {
        0: "2026-06-01",
        1: "2026-06-02" if zoned else "2026-06-01",
        4: "2026-06-03",
    }
    stamps(source, expected, zoned)
    jobs.run(tmp_path, job, date="2026-06-02")
    for day in sorted({days[i] for i in other}):
        stamps(source, [i for i in other if days[i] == day], zoned)
        jobs.run(tmp_path, job, date=day)
    assert ids(tmp_path) == [0, 1, 2, 3, 4]
    # Restating the day replaces its rows alone.
    stamps(source, [expected[0] + 100 * 5], zoned)
    jobs.run(tmp_path, job, date="2026-06-02")
    assert ids(tmp_path) == sorted([*other, expected[0] + 500])
    # A row of the neighbouring day is refused.
    stamps(source, [expected[0], other[-1]], zoned)
    with pytest.raises(ValueError, match="1 incoming rows are not on 2026-06-02"):
        jobs.run(tmp_path, job, date="2026-06-02")
    assert ids(tmp_path) == sorted([*other, expected[0] + 500])


def test_leap_day_and_nulls_of_other_rows_stay(tmp_path):
    source = tmp_path / "src.csv"
    job = tmp_path / "job.yaml"
    job.write_text(
        "run_date: {days_ago: 1}\ncollect:\n  src: src.csv\n"
        "serve:\n  shop.t: {from: src, mode: append}\n"
    )
    source.write_text("d,id\n,1\n2024-02-28,2\n2024-02-29,3\n2024-03-01,4\n")
    jobs.run(tmp_path, job, date="2024-02-29")
    job.write_text(
        job.read_text().replace("mode: append", "mode: replace_date, date_column: d")
    )
    source.write_text("d,id\n2024-02-29,5\n")
    jobs.run(tmp_path, job, date="2024-02-29")
    # The row with no date and the neighbours of the leap day are untouched.
    assert ids(tmp_path) == [1, 2, 4, 5]


def test_concurrent_writer_stops_the_replace(tmp_path, monkeypatch):
    source = tmp_path / "src.csv"
    job = tmp_path / "job.yaml"
    job.write_text(
        "run_date: {days_ago: 1}\ncollect:\n  src: src.csv\n"
        "serve:\n  shop.t: {from: src, mode: replace_date, date_column: d}\n"
    )
    source.write_text("d,id\n2026-01-01,1\n")
    jobs.run(tmp_path, job, date="2026-01-01")
    source.write_text("d,id\n2026-01-01,2\n")
    real = storage.publish

    def interleaved(table, tx, branch, staged):
        other = storage.catalog(tmp_path).load_table("shop.t")
        other.append(
            pa.table(
                {"d": pa.array([date(2026, 1, 2)]), "id": pa.array([9], pa.int64())}
            )
        )
        real(table, tx, branch, staged)

    monkeypatch.setattr(storage, "publish", interleaved)
    with pytest.raises(ValueError, match="Publication conflict"):
        jobs.run(tmp_path, job, date="2026-01-01")
    # The other writer's row and the old day both survive.
    assert ids(tmp_path) == [1, 9]


def test_two_jobs_replace_different_days_at_once(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    jobs_ = []
    for n in range(4):
        (tmp_path / f"src{n}.csv").write_text(f"d,id\n2026-01-0{n + 1},{n}\n")
        job = tmp_path / f"job{n}.yaml"
        job.write_text(
            f"run_date: {{days_ago: 1}}\ncollect:\n  src: src{n}.csv\n"
            "serve:\n  shop.t: {from: src, mode: replace_date, date_column: d}\n"
        )
        jobs_.append((job, f"2026-01-0{n + 1}"))
    jobs.run(tmp_path, jobs_[0][0], date=jobs_[0][1])

    def attempt(item):
        for _ in range(50):
            try:
                jobs.run(tmp_path, item[0], date=item[1])
                return
            except ValueError as exc:
                assert "Publication conflict" in str(exc)
        raise AssertionError("never published")

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(attempt, jobs_[1:]))
    assert ids(tmp_path) == [0, 1, 2, 3]


def test_check_rules_take_the_date(tmp_path):
    (tmp_path / "src.csv").write_text("d,s\n2026-01-01,$run_date\n")
    job = tmp_path / "job.yaml"
    job.write_text(
        "run_date: {days_ago: 1}\ncollect:\n  src: src.csv\nserve:\n"
        "  shop.t:\n    from: src\n    mode: overwrite\n"
        "    check: {values: {d: [$run_date], s: [$run_date]},"
        " range: {d: [null, $run_date]}}\n"
    )
    jobs.run(tmp_path, job, date="2026-01-01")
    with pytest.raises(ValueError, match="values failed"):
        jobs.run(tmp_path, job, date="2026-01-02")
    with pytest.raises(ValueError, match="range failed"):
        jobs.run(tmp_path, job, date="2025-12-31")
    job.write_text(job.read_text().replace("run_date: {days_ago: 1}\n", ""))
    with pytest.raises(ValueError, match="needs run_date"):
        jobs.run(tmp_path, job)


@pytest.mark.parametrize(
    "step",
    ['filter: "x = $run_date"', 'sql: "SELECT $run_date AS d FROM src"'],
)
def test_placeholder_needs_a_rule(tmp_path, step):
    (tmp_path / "src.csv").write_text("x\n1\n")
    job = tmp_path / "job.yaml"
    job.write_text(
        f"collect:\n  src: src.csv\ntransform:\n  t: {{from: src, {step}}}\n"
        "serve:\n  shop.t: {from: t, mode: overwrite}\n"
    )
    with pytest.raises(ValueError, match="needs run_date"):
        jobs.apply(tmp_path, job)
    with pytest.raises(ValueError, match="needs run_date"):
        jobs.run(tmp_path, job)
    assert not (tmp_path / ".icebrewer" / "catalog.db").exists()


# Files


def path_job(tmp_path, path, extra="", serve="mode: overwrite", days=True):
    job = tmp_path / "job.yaml"
    head = "run_date: {days_ago: 1, timezone: Asia/Seoul}\n" if days else ""
    job.write_text(
        f"{head}collect:\n  src: {{path: '{path}'{extra}}}\n"
        f"serve:\n  shop.t: {{from: src, {serve}}}\n"
    )
    return job


def test_paths_of_the_day(tmp_path, monkeypatch):
    clock(monkeypatch, datetime(2026, 12, 22, 23, 0, tzinfo=UTC))  # 23rd, Seoul
    (tmp_path / "in-2026-12-22").mkdir()
    (tmp_path / "in-2026-12-22" / "a_20261222.csv").write_text("id\n1\n")
    (tmp_path / "in-2026-12-01").mkdir()
    (tmp_path / "in-2026-12-01" / "a_20261201.csv").write_text("id\n2\n")
    job = path_job(tmp_path, "in-{run_date}/a_{run_date:%Y%m%d}.csv")
    jobs.run(tmp_path, job)
    assert ids(tmp_path) == [1]
    jobs.run(tmp_path, job, date="2026-12-01")
    assert ids(tmp_path) == [2]
    with pytest.raises(ValueError, match="No files match.*in-2026-11-30"):
        jobs.run(tmp_path, job, date="2026-11-30")
    # A job can be saved before the day's file arrives.
    assert jobs.apply(tmp_path, job, date="2026-11-30") == "created"


@pytest.mark.parametrize("path", ["a_{run_date:%Q}.csv", "a_{run_date:%H}.csv"])
def test_bad_path_format(tmp_path, path):
    with pytest.raises(ValueError, match="Bad date format"):
        pipeline.read_pipeline(path_job(tmp_path, path))


def test_path_needs_a_rule(tmp_path):
    job = path_job(tmp_path, "a_{run_date}.csv", days=False)
    with pytest.raises(ValueError, match="needs run_date"):
        jobs.run(tmp_path, job)


def test_only_new_follows_the_days_files(tmp_path):
    for day, n in (("2026-01-01", 1), ("2026-01-02", 2)):
        (tmp_path / f"a_{day}_1.csv").write_text(f"id\n{n}\n")
    job = path_job(tmp_path, "a_{run_date}_*.csv", ", only_new: true", "mode: append")
    jobs.run(tmp_path, job, date="2026-01-01")
    jobs.run(tmp_path, job, date="2026-01-01")
    jobs.run(tmp_path, job, date="2026-01-02")
    assert ids(tmp_path) == [1, 2]
    (tmp_path / "a_2026-01-01_2.csv").write_text("id\n3\n")
    jobs.run(tmp_path, job, date="2026-01-01")
    assert ids(tmp_path) == [1, 2, 3]
    job.write_text(
        job.read_text().replace("mode: append", "mode: replace_date, date_column: id")
    )
    with pytest.raises(ValueError, match="only_new cannot feed a replace_date"):
        jobs.run(tmp_path, job)


def test_saved_raw_table_keeps_its_owner_across_days(tmp_path):
    (tmp_path / "a_2026-01-01.csv").write_text("id\n1\n")
    (tmp_path / "a_2026-01-02.csv").write_text("id\n2\n")
    job = path_job(tmp_path, "a_{run_date}.csv", ", save_raw: raw.a")
    jobs.run(tmp_path, job, date="2026-01-01")
    jobs.run(tmp_path, job, date="2026-01-02")
    assert ids(tmp_path) == ids(tmp_path, "raw.a") == [2]
    jobs.run(tmp_path, job, date="2026-01-02", transform_only=True)
    # The saved copy is of another day, so it must not stand in for this one.
    with pytest.raises(ValueError, match="holds run date 2026-01-02, not 2026-01-01"):
        jobs.run(tmp_path, job, date="2026-01-01", transform_only=True)
    assert ids(tmp_path) == [2]


# Runs


def two_targets(tmp_path, check="min_rows: 5"):
    (tmp_path / "src.csv").write_text(
        "d,id\n2026-12-22,1\n2026-12-23,2\n2026-01-01,3\n"
    )
    job = tmp_path / "job.yaml"
    job.write_text(
        "run_date: {days_ago: 1, timezone: Asia/Seoul}\n"
        "collect:\n  src: src.csv\n"
        'transform:\n  day: {from: src, filter: "d = $run_date"}\n'
        "serve:\n"
        "  shop.t: {from: day, mode: replace_date, date_column: d}\n"
        f"  shop.u:\n    from: day\n    mode: overwrite\n    check: {{{check}}}\n"
    )
    return job


def test_resume_after_midnight_keeps_the_date(tmp_path, monkeypatch):
    job = two_targets(tmp_path)
    clock(monkeypatch, datetime(2026, 12, 23, 14, 0, tzinfo=UTC))  # 23:00 Seoul
    with pytest.raises(ValueError) as failed:
        jobs.run(tmp_path, job)
    assert failed.value.run_date == "2026-12-22"
    clock(monkeypatch, datetime(2026, 12, 23, 16, 0, tzinfo=UTC))  # the 24th
    job.write_text(job.read_text().replace("min_rows: 5", "min_rows: 1"))
    with pytest.raises(ValueError, match="used run date 2026-12-22"):
        jobs.run(tmp_path, job, resume=True, date="2026-12-23")
    shown = jobs.logs(tmp_path, "job")[0]
    assert shown["resume"]["available"] and shown["run_date"] == "2026-12-22"
    result = jobs.run(tmp_path, job, resume=True)
    assert result["run_date"] == "2026-12-22"
    assert ids(tmp_path) == ids(tmp_path, "shop.u") == [1]
    assert [r["run_date"] for r in jobs.logs(tmp_path, "job")] == ["2026-12-22"]


def test_editor_resume_and_previewed_date(tmp_path, monkeypatch):
    job = two_targets(tmp_path)
    clock(monkeypatch, datetime(2026, 12, 23, 14, 0, tzinfo=UTC))
    opened = server.request(job, "open", {})
    body = {"revision": opened["revision"], "steps": opened["steps"]}
    seen = previewed(job, body)["run_date"]["date"]
    assert seen == "2026-12-22"
    clock(monkeypatch, datetime(2026, 12, 23, 16, 0, tzinfo=UTC))
    ran = server.request(job, "run", dict(body, date=seen, unchanged=True))
    assert ran["error"] and ran["run_date"]["date"] == seen
    assert ran["run_date"]["previous"]["status"] == "partial"
    job.write_text(job.read_text().replace("min_rows: 5", "min_rows: 1"))
    opened = server.request(job, "open", {})
    resumed = server.request(
        job,
        "run",
        {
            "revision": opened["revision"],
            "steps": opened["steps"],
            "unchanged": True,
            "resume": True,
            "run_id": ran["runs"][0]["run_id"],
        },
    )
    assert "error" not in resumed
    assert resumed["run_date"]["date"] == "2026-12-22"
    assert ids(tmp_path, "shop.u") == [1]


def test_run_id_keeps_its_date(tmp_path, monkeypatch):
    job = two_targets(tmp_path, "min_rows: 1")
    run_id = "a" * 32
    clock(monkeypatch, datetime(2026, 12, 23, 14, 0, tzinfo=UTC))
    jobs.run(tmp_path, job, run_id)
    clock(monkeypatch, datetime(2026, 12, 23, 16, 0, tzinfo=UTC))
    with pytest.raises(ValueError, match="used run date 2026-12-22, not 2026-12-23"):
        jobs.run(tmp_path, job, run_id, date="2026-12-23")
    assert jobs.run(tmp_path, job, run_id)["run_date"] == "2026-12-22"
    assert ids(tmp_path) == [1]


def test_next_jobs_receive_the_date(tmp_path, monkeypatch):
    (tmp_path / "src.csv").write_text("d,id\n2026-01-05,1\n2026-12-22,2\n")

    def make(name, head, table):
        job = tmp_path / f"{name}.yaml"
        job.write_text(
            f"{head}collect:\n  src: src.csv\n"
            'transform:\n  day: {from: src, filter: "d = $run_date"}\n'
            f"serve:\n  shop.{table}: {{from: day, mode: overwrite}}\n"
        )
        jobs.apply(tmp_path, job)
        return job

    clock(monkeypatch, datetime(2026, 12, 23, 3, 0, tzinfo=UTC))
    make("first", "run_date: {days_ago: 1}\n", "a")
    make("then", "after: [first]\nrun_date: {days_ago: 9}\n", "b")
    result = jobs.run(tmp_path, "first", date="2026-01-05")
    assert result["run_date"] == "2026-01-05"
    assert result["downstream"]["then"]["run_date"] == "2026-01-05"
    assert ids(tmp_path, "shop.a") == ids(tmp_path, "shop.b") == [1]
    result = jobs.run(tmp_path, "first")
    assert result["downstream"]["then"]["run_date"] == "2026-12-22"
    assert ids(tmp_path, "shop.b") == [2]


def chain_of(tmp_path, **jobs_):
    """Register jobs from (after, days_ago) pairs and return their dates."""
    (tmp_path / "src.csv").write_text("id\n1\n")
    for name, (after, days_ago) in jobs_.items():
        path = tmp_path / f"{name}.yaml"
        path.write_text(
            (f"after: [{after}]\n" if after else "")
            + ("" if days_ago is None else f"run_date: {{days_ago: {days_ago}}}\n")
            + f"collect:\n  src: src.csv\nserve:\n  shop.{name}: {{from: src, mode: overwrite}}\n"
        )
        jobs.apply(tmp_path, path)

    def dates(**kwargs):
        result = jobs.run(tmp_path, next(iter(jobs_)), **kwargs)
        found = {next(iter(jobs_)): result, **result.get("downstream", {})}
        return {name: r.get("run_date") for name, r in found.items()}

    return dates


def test_a_date_goes_along_the_after_edges_only(tmp_path, monkeypatch):
    clock(monkeypatch, datetime(2026, 12, 23, 3, 0, tzinfo=UTC))
    dates = chain_of(
        tmp_path, top=("", None), daily=("top", 1), today=("top", 0), next=("daily", 5)
    )
    assert dates() == {
        "top": None,
        "daily": "2026-12-22",
        "today": "2026-12-23",
        "next": "2026-12-22",
    }


def test_a_job_without_a_rule_hands_on_the_date(tmp_path, monkeypatch):
    clock(monkeypatch, datetime(2026, 12, 23, 3, 0, tzinfo=UTC))
    dates = chain_of(tmp_path, a=("", 1), b=("a", None), c=("b", 0))
    expected = {"a": "2026-12-22", "b": None, "c": "2026-12-22"}
    assert dates(run_id="day") == expected
    assert dates(date="2026-01-05") == {"a": "2026-01-05", "b": None, "c": "2026-01-05"}
    clock(monkeypatch, datetime(2026, 12, 30, 3, 0, tzinfo=UTC))
    assert dates(run_id="day") == expected
    # The job without a rule, started by itself with that ID, hands on the same.
    again = jobs.run(tmp_path, "b", run_id="day")
    assert again["downstream"]["c"]["run_date"] == "2026-12-22"


def test_parents_which_disagree_hand_on_no_date(tmp_path, monkeypatch):
    clock(monkeypatch, datetime(2026, 12, 23, 3, 0, tzinfo=UTC))
    dates = chain_of(
        tmp_path,
        top=("", None),
        a=("top", 1),
        e=("top", 2),
        b=("a, e", None),
        c=("b", 0),
    )
    assert dates()["c"] == "2026-12-23"


@pytest.mark.parametrize("failing", ["shop.mid", "shop.last"])
def test_resume_hands_on_the_date_through_a_job_without_a_rule(
    tmp_path, monkeypatch, failing
):
    clock(monkeypatch, datetime(2026, 12, 23, 3, 0, tzinfo=UTC))
    dates = chain_of(tmp_path, top=("", 1), mid=("top", None), last=("mid", 0))
    load = storage.load

    def fail(cat, step, *args, **kwargs):
        if step["table"] == failing:
            raise RuntimeError("disk full")
        return load(cat, step, *args, **kwargs)

    monkeypatch.setattr(storage, "load", fail)
    with pytest.raises(Exception, match="disk full"):
        dates()
    monkeypatch.setattr(storage, "load", load)
    clock(monkeypatch, datetime(2026, 12, 30, 3, 0, tzinfo=UTC))
    name = failing.partition(".")[2]
    run_id = jobs.logs(tmp_path, name)[0]["run_id"]
    result = jobs.run(tmp_path, name, run_id, resume=True)
    last = result["downstream"]["last"] if name == "mid" else result
    assert last["run_date"] == "2026-12-22"


@pytest.mark.parametrize("other, expected", [(1, "2026-12-22"), (2, "2026-12-14")])
def test_a_job_takes_the_date_its_parents_agree_on(
    tmp_path, monkeypatch, other, expected
):
    clock(monkeypatch, datetime(2026, 12, 23, 3, 0, tzinfo=UTC))
    dates = chain_of(
        tmp_path,
        top=("", None),
        left=("top", 1),
        right=("top", other),
        join=("left, right", 9),
    )
    assert dates()["join"] == expected


def test_resume_keeps_an_inherited_date(tmp_path, monkeypatch):
    clock(monkeypatch, datetime(2026, 12, 23, 3, 0, tzinfo=UTC))
    dates = chain_of(tmp_path, top=("", 1), child=("top", 9), after=("child", 5))
    load = storage.load

    def fail(cat, step, *args, **kwargs):
        if step["table"] == "shop.child":
            raise RuntimeError("disk full")
        return load(cat, step, *args, **kwargs)

    monkeypatch.setattr(storage, "load", fail)
    with pytest.raises(Exception, match="disk full"):
        dates()
    monkeypatch.setattr(storage, "load", load)
    clock(monkeypatch, datetime(2026, 12, 30, 3, 0, tzinfo=UTC))
    run_id = jobs.logs(tmp_path, "child")[0]["run_id"]
    result = jobs.run(tmp_path, "child", run_id, resume=True)
    assert result["run_date"] == "2026-12-22"
    assert result["downstream"]["after"]["run_date"] == "2026-12-22"


def test_notification_and_cli(tmp_path, monkeypatch, capsys):
    (tmp_path / "src.csv").write_text("d,id\n2026-01-05,1\n")
    job = tmp_path / "job.yaml"
    job.write_text(
        "run_date: {days_ago: 1}\nnotify: {on: [success], to: hook}\n"
        "collect:\n  src: src.csv\n"
        "serve:\n  shop.t: {from: src, mode: replace_date, date_column: d}\n"
    )
    sent = []
    monkeypatch.setattr(notify, "deliver", lambda to, summary: sent.append(summary))

    def call(*args):
        monkeypatch.setattr(sys, "argv", ["icebrewer", "--root", str(tmp_path), *args])
        try:
            cli.main()
        except SystemExit as exc:
            return exc.code, capsys.readouterr()
        return 0, capsys.readouterr()

    code, out = call("verify", str(job), "--date", "2026-01-05", "--json")
    report = json.loads(out.out)
    assert code == 0 and report["run_date"] == "2026-01-05"
    assert report["targets"]["shop.t"]["day"]["after"] == 1
    code, out = call("run", str(job), "--date", "2026-01-05", "--json")
    assert code == 0 and json.loads(out.out)["run_date"] == "2026-01-05"
    assert sent[0]["run_date"] == "2026-01-05"
    assert "Run date 2026-01-05" in json.dumps(
        notify.payload("hooks.slack.com", sent[0])
    )
    code, out = call("run", str(job), "--date", "2026-01-06", "--json")
    failed = json.loads(out.out)
    assert code == 1 and failed["run_date"] == "2026-01-06"
    assert jobs.logs(tmp_path, "job")[0]["run_date"] == "2026-01-06"
    code, out = call("logs", "job")
    assert "Run date 2026-01-05" in out.out
    code, out = call("run", str(job), "--date", "05/01", "--lang", "ko")
    assert code == 1 and "기준일자" in out.err
    code, out = call("apply", str(job), "--date", "2026-01-05")
    assert code == 0


def test_history_keeps_no_row_values(tmp_path):
    (tmp_path / "src.csv").write_text("d,id\n1999-09-09,1\n")
    job = tmp_path / "job.yaml"
    job.write_text(
        "run_date: {days_ago: 1}\ncollect:\n  src: src.csv\n"
        "serve:\n  shop.t: {from: src, mode: replace_date, date_column: d}\n"
    )
    with pytest.raises(ValueError, match="for example d 1999-09-09"):
        jobs.run(tmp_path, job, date="2026-01-01")
    stored = json.dumps(jobs.logs(tmp_path, "job", latest=True))
    assert "1999-09-09" not in stored
    assert "1 incoming rows are not on 2026-01-01. Nothing was replaced" in stored


# Jobs without a run date


@pytest.mark.parametrize(
    "name", sorted(p.name for p in Path("examples").glob("*.yaml"))
)
def test_old_jobs_are_stored_as_before(name):
    text = (Path("examples") / name).read_text()
    doc = pipeline.compile_graph(pipeline.parse(text), editor=True)
    assert doc["run_date"] is None
    assert pipeline.render(text, doc["steps"]) == text
    assert pipeline.render(text, doc["steps"], None) == text


def test_old_job_records_and_replies(tmp_path, monkeypatch):
    (tmp_path / "a.csv").write_text("x\n1\n")
    job = tmp_path / "job.yaml"
    job.write_text(
        "notify: {on: [success], to: hook}\ncollect:\n  a: a.csv\n"
        "serve:\n  n.t: {from: a, mode: overwrite}\n"
    )
    sent = []
    monkeypatch.setattr(notify, "deliver", lambda to, summary: sent.append(summary))
    jobs.run(tmp_path, job)
    assert "run_date" not in sent[0]
    with jobs.database(tmp_path) as db:
        stored = db.execute("SELECT sources,steps FROM runs").fetchone()
    assert "run_date" not in stored["sources"] + stored["steps"]
    opened = server.request(job, "open", {})
    assert opened["run_date"] is None
    jobs.apply(tmp_path, job)
    assert server.request(job, "list", {})["jobs"][0]["run_date"] is None


def test_engine_binds_each_document_alone(tmp_path):
    (tmp_path / "a.csv").write_text("x\n1\n")
    doc = pipeline.compile_graph(
        pipeline.parse(
            "collect:\n  a: a.csv\nserve:\n  n.t: {from: a, mode: overwrite}\n"
        )
    )
    with run_date.bound(rule()):
        assert "run_date" not in engine.execute(doc, tmp_path)
        assert run_date.current() is not None
        assert "run_date" not in preview.verify(doc, tmp_path, tmp_path)


def test_resume_after_the_time_zone_changed_is_refused(tmp_path):
    (tmp_path / "s.csv").write_text(
        "id,t\n1,2024-05-31T16:00:00Z\n2,2024-06-01T16:00:00Z\n"
    )
    path = tmp_path / "j.yaml"

    def write(zone, days=1, check=""):
        path.write_text(
            f"run_date: {{days_ago: {days}, timezone: {zone}}}\n"
            "collect:\n  s: s.csv\n"
            'transform:\n  f: {from: s, filter: "CAST(t AS DATE) = $run_date"}\n'
            f"serve:\n  o.r: {{from: f, mode: append{check}}}\n"
        )

    failing = ", check: {min_rows: 99}"
    write("Asia/Seoul", check=failing)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path, date="2024-06-01")
    assert server.request(path, "open", {})["runs"][0]["resume"]["available"]

    write("America/New_York")
    offered = server.request(path, "open", {})["runs"][0]["resume"]
    assert offered == {"available": False, "reason": "timezone_changed"}
    with pytest.raises(ValueError, match="time zone of the run date changed") as error:
        jobs.run(tmp_path, path, resume=True)
    assert "처음부터 실행" in i18n.translate_error(str(error.value), "ko")
    opened = server.request(path, "open", {})
    reply = server.request(
        path,
        "run",
        {
            **opened,
            "resume": True,
            "unchanged": True,
            "run_id": opened["runs"][0]["run_id"],
        },
    )
    assert reply["resume_refusal"] == "timezone_changed"
    assert not storage.catalog(tmp_path).table_exists("o.r")

    # The date is stored, so another days_ago changes nothing.
    write("Asia/Seoul", days=30)
    assert jobs.run(tmp_path, path, resume=True)["run_date"] == "2024-06-01"
    assert ids(tmp_path, "o.r") == [1]


def test_range_error_of_days_ago_is_translated():
    message = "j: days_ago must be a whole number from 0 to 366"
    assert i18n.translate_error(message, "ko") == (
        "j: days_ago는 0부터 366까지의 정수여야 해요."
    )
