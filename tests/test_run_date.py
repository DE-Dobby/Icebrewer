"""The run date: the main path, and replace_date never touching another day.

Expected rows are worked out here in Python from the dates written into the
files, never by asking the engine which day a row belongs to.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from previews import previewed

from icebrewer import jobs, server, storage

pytestmark = pytest.mark.usefixtures("one_day")

SEOUL = ZoneInfo("Asia/Seoul")

JOB = """run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  sales: sales.csv
transform:
  day: {from: sales, filter: "d = $run_date"}
serve:
  shop.daily: {from: day, mode: replace_date, date_column: d}
"""


def yesterday():
    return datetime.now(SEOUL).date() - timedelta(1)


def write(path, rows):
    path.write_text("d,id\n" + "".join(f"{d or ''},{i}\n" for d, i in rows))


def table(root, name="shop.daily", columns=("d", "id")):
    data = storage.catalog(root).load_table(name).scan().to_arrow()
    return sorted(
        (tuple(row[c] for c in columns) for row in data.to_pylist()),
        key=repr,
    )


def rows_of(*pairs):
    return sorted(pairs, key=repr)


@pytest.fixture
def job(tmp_path):
    path = tmp_path / "job.yaml"
    path.write_text(JOB)
    return path


@pytest.mark.parametrize("partition", [None, "d", "day(d)", "month(d)"])
def test_replace_only_that_day(tmp_path, job, partition):
    if partition:
        job.write_text(
            JOB.replace(
                "date_column: d}",
                f"date_column: d, table: {{partition: ['{partition}']}}}}",
            )
        )
    day, older, oldest = (yesterday() - timedelta(n) for n in (0, 1, 40))
    source = tmp_path / "sales.csv"
    write(source, [(day, 1), (day, 2), (older, 3), (oldest, 4)])

    first = jobs.run(tmp_path, job)
    assert first["run_date"] == day.isoformat()
    assert table(tmp_path) == rows_of((day, 1), (day, 2))

    jobs.run(tmp_path, job, date=older.isoformat())
    jobs.run(tmp_path, job, date=oldest.isoformat())
    assert table(tmp_path) == rows_of((day, 1), (day, 2), (older, 3), (oldest, 4))

    # The day is restated. Only its own rows change.
    write(source, [(day, 5), (older, 6), (oldest, 7)])
    jobs.run(tmp_path, job)
    expected = rows_of((day, 5), (older, 3), (oldest, 4))
    assert table(tmp_path) == expected
    jobs.run(tmp_path, job)
    assert table(tmp_path) == expected

    history = jobs.logs(tmp_path, "job")
    assert [r["run_date"] for r in history] == [
        d.isoformat() for d in (day, day, oldest, older, day)
    ]
    assert {r["status"] for r in history} == {"success"}


@pytest.mark.parametrize(
    "rows,message",
    [
        ([], "No incoming rows"),
        ([(0, 8), (1, 9)], "1 incoming rows are not on"),
        ([(0, 8), (None, 9)], "1 incoming rows have no d"),
    ],
)
def test_refused_before_writing(tmp_path, job, rows, message):
    day = yesterday()
    write(tmp_path / "sales.csv", [(day, 1), (day - timedelta(1), 2)])
    jobs.run(tmp_path, job)
    jobs.run(tmp_path, job, date=(day - timedelta(1)).isoformat())
    before = storage.catalog(tmp_path).load_table("shop.daily").metadata_location

    # Without the filter every row of the file is incoming.
    job.write_text(JOB.replace("d = $run_date", "id >= 0"))
    write(
        tmp_path / "sales.csv",
        [(None if n is None else day - timedelta(n), i) for n, i in rows]
        or [(day, -1)],
    )
    with pytest.raises(ValueError, match=message):
        jobs.run(tmp_path, job)
    assert (
        storage.catalog(tmp_path).load_table("shop.daily").metadata_location == before
    )


@pytest.mark.parametrize(
    "change,message",
    [
        ("date_column: missing", "Unknown date_column missing"),
        ("date_column: id", "not a date or timestamp"),
    ],
)
def test_wrong_date_column(tmp_path, job, change, message):
    write(tmp_path / "sales.csv", [(yesterday(), 1)])
    job.write_text(JOB.replace("date_column: d", change))
    with pytest.raises(ValueError, match=message):
        jobs.run(tmp_path, job)
    assert not storage.catalog(tmp_path).table_exists("shop.daily")


def test_editor_main_path(tmp_path, job):
    day, older = yesterday(), yesterday() - timedelta(3)
    write(tmp_path / "sales.csv", [(day, 1), (day, 2), (older, 3)])
    opened = server.request(job, "open", {})
    rule = {"date": day.isoformat(), "days_ago": 1, "timezone": "Asia/Seoul"}
    assert opened["run_date"] == dict(rule, previous=None)
    body = {"revision": opened["revision"], "steps": opened["steps"]}

    preview = previewed(job, dict(body, date=older.isoformat()))
    assert preview["ok"], preview["errors"]
    assert preview["run_date"]["date"] == older.isoformat()
    assert preview["targets"]["shop.daily"]["day"] == dict(
        column="d", date=older.isoformat(), now=0, after=1
    )
    step = next(k for k, s in opened["steps"].items() if s["type"] == "filter")
    effect = server.request(
        job, "step", dict(body, key=step, want="effect", date=older.isoformat())
    )
    assert (effect["rows_out"], effect["run_date"]["date"]) == (1, older.isoformat())

    ran = server.request(job, "run", dict(body, unchanged=True))
    assert "error" not in ran
    assert table(tmp_path) == rows_of((day, 1), (day, 2))
    assert ran["run_date"]["previous"]["status"] == "success"
    again = server.request(
        job,
        "run",
        {
            "revision": ran["revision"],
            "steps": ran["steps"],
            "unchanged": True,
            "date": older.isoformat(),
        },
    )
    assert again["runs"][0]["run_date"] == older.isoformat()
    assert table(tmp_path) == rows_of((day, 1), (day, 2), (older, 3))

    asked = server.request(job, "revision", {"date": older.isoformat()})
    assert asked["run_date"]["previous"]["status"] == "success"
    listed = server.request(job, "list", {})["jobs"][0]
    assert listed["run_date"]["date"] == day.isoformat()
    assert listed["last"]["run_date"] == older.isoformat()


def test_save_form(tmp_path, job):
    write(tmp_path / "sales.csv", [(yesterday(), 1)])
    opened = server.request(job, "open", {})
    body = {"revision": opened["revision"], "steps": opened["steps"]}
    kept = server.request(job, "save", body)
    assert job.read_text() == JOB
    saved = server.request(
        job,
        "save",
        {
            "revision": kept["revision"],
            "steps": kept["steps"],
            "run_date": {"days_ago": 0, "timezone": "UTC"},
        },
    )
    assert "run_date: {days_ago: 0, timezone: UTC}" in job.read_text()
    assert saved["run_date"]["days_ago"] == 0
    # Steps still use the date, so the rule cannot be taken away unnoticed.
    text = job.read_text()
    refused = dict(body, revision=saved["revision"], run_date=None)
    with pytest.raises(ValueError, match="needs run_date"):
        server.request(job, "save", refused)
    assert job.read_text() == text


def test_date_needs_a_rule(tmp_path):
    path = tmp_path / "plain.yaml"
    path.write_text("collect:\n  a: a.csv\nserve:\n  n.t: {from: a, mode: overwrite}\n")
    (tmp_path / "a.csv").write_text("x\n1\n")
    with pytest.raises(ValueError, match="no run_date"):
        jobs.run(tmp_path, path, date="2026-01-01")
    result = jobs.run(tmp_path, path)
    assert "run_date" not in result
    assert "run_date" not in jobs.logs(tmp_path, "plain")[0]
    opened = server.request(path, "open", {})
    assert opened["run_date"] is None


def test_jobs_list_run_uses_the_chosen_date(tmp_path, job):
    """The jobs list runs through "start". A lost date would replace another day."""
    day = yesterday()
    older = day - timedelta(2)
    write(tmp_path / "sales.csv", [(day, 1), (older, 2)])
    jobs.apply(tmp_path, job)
    listed = server.request(job, "list", {})["jobs"][0]
    server.request(
        job,
        "start",
        {
            "job": listed["id"],
            "revision": listed["revision"],
            "date": older.isoformat(),
        },
    )
    assert table(tmp_path) == rows_of((older, 2))
    assert jobs.logs(tmp_path, listed["id"])[0]["run_date"] == older.isoformat()
