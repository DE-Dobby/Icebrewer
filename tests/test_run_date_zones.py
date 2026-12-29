"""A zoned timestamp is compared with $run_date in the job's zone, or not at all."""

import re
from datetime import UTC, datetime, timedelta

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import i18n, jobs, preview, run_date, storage

DAY = "$run_date"
NEXT = "$run_date + INTERVAL '1 day'"
CHOSEN = "2024-06-01"
TICK = timedelta(microseconds=1)


def write(root, zone, step, columns):
    pq.write_table(pa.table(columns), root / "s.parquet")
    path = root / "job.yaml"
    path.write_text(
        f"run_date: {{days_ago: 1, timezone: {zone}}}\n"
        "collect:\n  s: s.parquet\n"
        f"transform:\n  f: {step}\n"
        "serve:\n  o.r: {from: f, mode: overwrite}\n"
    )
    return path


def moments(zone):
    """Both sides of both ends of the day, and a moment in its middle."""
    with run_date.bound({"days_ago": 1, "timezone": zone}, CHOSEN):
        start, end = run_date.current().range(True)
    values = [start - TICK, start, start + timedelta(hours=1), end - TICK, end]
    return {
        "id": pa.array(range(5), pa.int64()),
        "t": pa.array(values, pa.timestamp("us", "UTC")),
    }


INSIDE = [1, 2, 3]


def run(root, zone, step, columns=None):
    path = write(root, zone, step, columns or moments(zone))
    jobs.run(root, path, date=CHOSEN)
    return storage.catalog(root).load_table("o.r").scan().to_arrow()


def quoted(sql):
    return '"' + sql.replace('"', '\\"') + '"'


ZONES = ["Asia/Seoul", "America/New_York", "Pacific/Auckland", "UTC"]

FORMS = [
    f"t >= {DAY} AND t < {NEXT}",
    f"{DAY} <= t AND {NEXT} > t",
    f"t BETWEEN {DAY} AND {DAY} + INTERVAL '23 hours 59 minutes 59 seconds 999999 microseconds'",
    f"date_trunc('day', t) = {DAY}",
    f"{DAY} = date_trunc('day', t)",
    f"date_trunc('day', t) IN ({DAY})",
    f"CAST(t AS DATE) = {DAY}",
    f"CAST(t AS DATE) IN ({DAY})",
    f"CAST(t AS DATE) BETWEEN {DAY} AND {DAY}",
    f"t::date = {DAY}",
    f"t >= CAST({DAY} AS DATE) AND t < CAST({DAY} AS DATE) + INTERVAL '1 day'",
    f"t >= {DAY}::date AND t < {NEXT}",
    f"t >= (SELECT {DAY}) AND t < (SELECT {NEXT})",
    f"date_trunc('day', t) IN (SELECT {DAY})",
    f"t >= coalesce(NULL, {DAY}) AND t < coalesce(NULL, {NEXT})",
]


@pytest.mark.parametrize("zone", ZONES)
@pytest.mark.parametrize("condition", FORMS)
def test_filter(tmp_path, zone, condition):
    step = f"{{from: s, filter: {quoted(condition)}}}"
    assert sorted(run(tmp_path, zone, step)["id"].to_pylist()) == INSIDE


@pytest.mark.parametrize(
    "query",
    [
        f"SELECT * FROM s WHERE t >= {DAY} AND t < {NEXT}",
        f"SELECT * FROM (SELECT id, t AS u FROM s) WHERE u >= {DAY} AND u < {NEXT}",
        "WITH m AS (SELECT id, max(t) AS u FROM s GROUP BY id) "
        f"SELECT * FROM m WHERE u >= {DAY} AND u < {NEXT}",
        f"WITH x AS (SELECT {DAY} AS rd) "
        "SELECT s.* FROM s, x WHERE CAST(s.t AS DATE) = x.rd",
        f"SELECT id, t, {DAY} AS day FROM s WHERE CAST(t AS DATE) = {DAY}",
    ],
)
def test_sql(tmp_path, query):
    step = f"{{from: s, sql: {quoted(query)}}}"
    assert sorted(run(tmp_path, "Asia/Seoul", step)["id"].to_pylist()) == INSIDE


def test_tidy_and_group_by(tmp_path):
    hit = f"CASE WHEN t >= {DAY} AND t < {NEXT} THEN 1 ELSE 0 END"
    for name in ("tidy", "count", "group"):
        (tmp_path / name).mkdir()
    step = f"{{from: s, columns: {{hit: {{sql: {quoted(hit)}}}}}}}"
    out = run(tmp_path / "tidy", "Asia/Seoul", step)
    assert sorted(r["id"] for r in out.to_pylist() if r["hit"]) == INSIDE
    count = f"count(*) FILTER (WHERE t >= {DAY} AND t < {NEXT})"
    out = run(
        tmp_path / "count",
        "Asia/Seoul",
        f"{{from: s, group_by: id, metrics: {{hit: {quoted(count)}}}}}",
    )
    assert sorted(r["id"] for r in out.to_pylist() if r["hit"]) == INSIDE
    today = f"CAST(t AS DATE) = {DAY}"
    out = run(
        tmp_path / "group",
        "Asia/Seoul",
        f"{{from: s, group_by: {{today: {quoted(today)}}}, metrics: {{n: count(*)}}}}",
    )
    assert {r["today"]: r["n"] for r in out.to_pylist()} == {True: 3, False: 2}


# No row is near midnight: the refusal does not wait for one which is.
NOON = {
    "id": pa.array([1], pa.int64()),
    "t": pa.array([datetime(2024, 6, 1, 3, tzinfo=UTC)], pa.timestamp("us", "UTC")),
}


@pytest.mark.parametrize("columns", [None, NOON])
@pytest.mark.parametrize(
    "step",
    [
        f"{{from: s, filter: {quoted(where)}}}"
        for where in (
            f"CAST(t AS TIMESTAMP) >= {DAY} AND CAST(t AS TIMESTAMP) < {NEXT}",
            f"t >= arrow_cast({DAY}, 'Date32') AND t < arrow_cast({NEXT}, 'Date32')",
            f"date_bin(INTERVAL '1 day', t) = {DAY}",
            f"to_unixtime(t) >= to_unixtime({DAY})",
        )
    ]
    + [
        f"{{from: s, sql: {quoted(query)}}}"
        for query in (
            f"SELECT s.* FROM s JOIN (SELECT {DAY} AS rd) x ON s.t >= x.rd",
            f"WITH x AS (SELECT {DAY} AS rd) SELECT s.* FROM s, x "
            "WHERE s.t BETWEEN x.rd AND x.rd + INTERVAL '23 hours'",
        )
    ],
)
def test_what_is_not_certain_is_refused(tmp_path, step, columns):
    path = write(tmp_path, "Asia/Seoul", step, columns or moments("Asia/Seoul"))
    with pytest.raises(ValueError, match="time zone of column t") as error:
        jobs.run(tmp_path, path, date=CHOSEN)
    assert f"t >= {DAY} AND t < {NEXT}" in str(error.value)
    assert not storage.catalog(tmp_path).table_exists("o.r")
    assert not preview.run(tmp_path, path, None, date=CHOSEN)["ok"]
    message = re.sub(r"^.*?(?=\$run_date cannot)", "", str(error.value))
    assert "열의 시간대" in i18n.translate_error(message, "ko")


# What the screen's filter writes, for each of the three kinds of column.
@pytest.mark.parametrize(
    "condition,kinds",
    [
        (f"t = {DAY}", ["date"]),
        (f"t >= {DAY} AND t < {NEXT}", ["date", "naive", "zoned"]),
        (
            f"t >= {DAY} AND t < CAST({DAY} AS DATE) + INTERVAL '1 day'",
            ["date", "naive", "zoned"],
        ),
        (f"t >= {DAY} - INTERVAL '6 day' AND t < {NEXT}", ["week"]),
        (f"t BETWEEN {DAY} - INTERVAL '6 day' AND {DAY}", ["date6"]),
    ],
)
def test_screen_filters(tmp_path, condition, kinds):
    for kind in kinds:
        start = datetime(2024, 6, 1)
        after = start + timedelta(days=1)
        first = start - timedelta(days=6) if kind in ("week", "date6") else start
        values = [first - TICK, first, after - TICK, after]
        if kind in ("date", "date6"):
            column = pa.array([v.date() for v in values], pa.date32())
            expected = [1, 2]
        else:
            zoned = kind != "naive"
            if zoned:
                values = [v - timedelta(hours=9) for v in values]  # Seoul
            column = pa.array(values, pa.timestamp("us", "UTC" if zoned else None))
            expected = [1, 2]
        root = tmp_path / kind
        root.mkdir()
        step = f"{{from: s, filter: {quoted(condition)}}}"
        data = {"id": pa.array(range(4), pa.int64()), "t": column}
        out = run(root, "Asia/Seoul", step, data)
        assert sorted(out["id"].to_pylist()) == expected, kind


@pytest.mark.parametrize(
    "rule", ['{values: {t: ["$run_date"]}}', '{range: {t: [null, "$run_date"]}}']
)
def test_check_of_a_zoned_column_never_passes_quietly(tmp_path, rule):
    path = write(tmp_path, "Asia/Seoul", "{from: s, filter: id >= 0}", moments("UTC"))
    path.write_text(
        path.read_text().replace("mode: overwrite", f"mode: overwrite, check: {rule}")
    )
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path, date=CHOSEN)
    assert not storage.catalog(tmp_path).table_exists("o.r")


# What the screen writes needs no second run of the step.
@pytest.mark.parametrize(
    "condition,expected",
    [
        (f"t >= {DAY} AND t < {NEXT}", INSIDE),
        (f"t >= {DAY} AND t < CAST({DAY} AS DATE) + INTERVAL '1 DAY'", INSIDE),
        (f"{DAY} <= t AND {NEXT} > t", INSIDE),
        (f"t BETWEEN {DAY} - INTERVAL '1 day' AND {DAY}", [0, 1]),
        (
            f"t >= CAST(date_trunc('month', {DAY}) AS DATE) AND t < {NEXT}",
            INSIDE,
        ),
        (f"t = {DAY}", [1]),
    ],
)
# Santiago skips the midnight which begins 2026-09-06.
@pytest.mark.parametrize(
    "zone,chosen", [("Asia/Seoul", CHOSEN), ("America/Santiago", "2026-09-06")]
)
def test_direct_comparison_runs_once(
    tmp_path, monkeypatch, condition, expected, zone, chosen
):
    from icebrewer import calculation

    if "month" in condition and chosen != CHOSEN:
        expected = [0, *INSIDE]  # The month began five days before.
    with run_date.bound({"days_ago": 1, "timezone": zone}, chosen):
        start, end = run_date.current().range(True)
    values = [start - TICK, start, start + timedelta(hours=1), end - TICK, end]
    columns = {
        "id": pa.array(range(5), pa.int64()),
        "t": pa.array(values, pa.timestamp("us", "UTC")),
    }
    calls, real = [], calculation.part().calculate

    def counted(*args):
        calls.append(1)
        return real(*args)

    monkeypatch.setattr(calculation.part(), "calculate", counted)
    path = write(tmp_path, zone, f"{{from: s, filter: {quoted(condition)}}}", columns)
    jobs.run(tmp_path, path, date=chosen)
    out = storage.catalog(tmp_path).load_table("o.r").scan().to_arrow()
    assert sorted(out["id"].to_pylist()) == expected
    assert len(calls) == 1


# The day is chosen with a column or one of the advised forms, and whatever else
# the query does with the instant is none of the run date's business.
ONE_DAY = "CAST(t AS DATE) = $run_date"
ORDINARY = [
    f"SELECT id FROM s WHERE {ONE_DAY}",
    "SELECT id FROM s WHERE t::date = $run_date",
    "SELECT id FROM s WHERE date_trunc('day', t) = $run_date",
    "SELECT id FROM s a WHERE CAST(a.t AS DATE) = CAST($run_date AS DATE)",
    "SELECT id FROM s WHERE CAST(t AS DATE) BETWEEN $run_date AND $run_date",
    "SELECT id, date_part('epoch', t) AS e FROM s WHERE d = $run_date",
    "SELECT id, CAST(t AS VARCHAR) AS x FROM s WHERE d = $run_date",
    "SELECT id, to_unixtime(t) AS e FROM s WHERE d = $run_date",
    f"SELECT id, row_number() OVER (ORDER BY t) AS n FROM s WHERE {ONE_DAY}",
    f"SELECT id, lag(id) OVER (ORDER BY t) AS before FROM s WHERE {ONE_DAY}",
    f"SELECT id, t - INTERVAL '24 hours' AS earlier FROM s WHERE {ONE_DAY}",
    "SELECT a.id FROM s a JOIN s b ON a.t = b.t WHERE a.d = $run_date",
]


@pytest.mark.parametrize("query", ORDINARY)
@pytest.mark.parametrize(
    "zone,chosen",
    [
        ("Asia/Seoul", CHOSEN),
        ("America/New_York", "2024-11-03"),
        ("America/Havana", "2024-03-10"),
    ],
)
def test_ordinary_queries_run_once(tmp_path, monkeypatch, query, zone, chosen):
    from zoneinfo import ZoneInfo

    from icebrewer import calculation

    with run_date.bound({"days_ago": 1, "timezone": zone}, chosen):
        start, end = run_date.current().range(True)
    values = [start - TICK, start, start + timedelta(hours=1), end - TICK, end]
    columns = {
        "id": pa.array(range(5), pa.int64()),
        "t": pa.array(values, pa.timestamp("us", "UTC")),
        "d": pa.array([v.astimezone(ZoneInfo(zone)).date() for v in values]),
    }
    calls, real = [], calculation.part().calculate

    def counted(*args):
        calls.append(1)
        return real(*args)

    monkeypatch.setattr(calculation.part(), "calculate", counted)
    path = write(tmp_path, zone, f"{{from: s, sql: {quoted(query)}}}", columns)
    jobs.run(tmp_path, path, date=chosen)
    out = storage.catalog(tmp_path).load_table("o.r").scan().to_arrow()
    assert sorted(out["id"].to_pylist()) == INSIDE
    assert len(calls) == 1


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM s WHERE coalesce(t, $run_date) >= $run_date",
        "SELECT * FROM (SELECT id, CAST(t AS DATE) AS u FROM s) WHERE u = $run_date",
    ],
)
def test_a_mixed_use_is_still_checked(tmp_path, monkeypatch, query):
    from icebrewer import calculation

    calls, real = [], calculation.part().calculate

    def counted(*args):
        calls.append(1)
        return real(*args)

    monkeypatch.setattr(calculation.part(), "calculate", counted)
    run(tmp_path, "Asia/Seoul", f"{{from: s, sql: {quoted(query)}}}")
    assert len(calls) > 1
