"""Running a range of dates, one run a day."""

import json
import signal
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from icebrewer import cli, day_range, i18n, jobs, storage, turns

FIRST = "2026-01-05"
DAYS = ["2026-01-05", "2026-01-06", "2026-01-07"]
LAST = DAYS[-1]
JOB = """run_date: {days_ago: 1}
collect:
  o: orders_{run_date}.csv
serve:
  shop.t: {from: o, mode: replace_date, date_column: day}
"""


def write_day(folder, day, ids=(1,)):
    (folder / f"orders_{day}.csv").write_text(
        "id,day\n" + "".join(f"{i},{day}\n" for i in ids)
    )


def job(folder, text=JOB, have=DAYS):
    for day in have:
        write_day(folder, day)
    path = folder / "daily.yaml"
    path.write_text(text)
    return path


def rows(folder, table="shop.t"):
    catalog = storage.catalog(folder)
    if not catalog.table_exists(table):
        return []
    return sorted(
        (str(row["day"]), row["id"])
        for row in catalog.load_table(table).scan().to_arrow().to_pylist()
    )


def expected(days, ids=(1,)):
    return sorted((day, i) for day in days for i in ids)


def states(days):
    return [day["status"] for day in days]


def runs(folder, name="daily"):
    return [(r["run_date"], r["status"]) for r in jobs.logs(folder, name)][::-1]


def test_each_day_is_a_run_of_its_own_oldest_first(tmp_path):
    path = job(tmp_path)
    days = day_range.run(tmp_path, path, FIRST, LAST)
    assert states(days) == ["success"] * 3
    assert [d["rows"] for d in days] == [1, 1, 1]
    assert runs(tmp_path) == [(day, "success") for day in DAYS]
    assert len({r["run_id"] for r in jobs.logs(tmp_path, "daily")}) == 3
    assert rows(tmp_path) == expected(DAYS)


def test_it_stops_at_the_failed_day_and_the_same_range_goes_on(tmp_path):
    path = job(tmp_path, have=[DAYS[0], DAYS[2]])
    seen = []
    with pytest.raises(day_range.RangeFailed) as failed:
        day_range.run(tmp_path, path, FIRST, LAST, on_day=lambda d: seen.append(states(d)))
    assert failed.value.day == DAYS[1]
    assert states(failed.value.days) == ["success", "failed", "notrun"]
    assert seen[0] == ["waiting"] * 3 and seen[-1] == states(failed.value.days)
    assert rows(tmp_path) == expected(DAYS[:1])
    broken = jobs.logs(tmp_path, "daily", latest=True)[0]["run_id"]
    write_day(tmp_path, DAYS[1])
    days = day_range.run(tmp_path, path, FIRST, LAST)
    assert states(days) == ["skipped", "success", "success"]
    # The failed run was resumed, not started anew.
    assert days[1]["run_id"] == broken
    assert rows(tmp_path) == expected(DAYS)
    assert states(day_range.run(tmp_path, path, FIRST, LAST)) == ["skipped"] * 3


def test_again_runs_the_days_which_were_done(tmp_path):
    path = job(tmp_path)
    day_range.run(tmp_path, path, FIRST, LAST)
    for day in DAYS:
        write_day(tmp_path, day, (1, 2))
    assert states(day_range.run(tmp_path, path, FIRST, LAST)) == ["skipped"] * 3
    assert rows(tmp_path) == expected(DAYS)
    assert states(day_range.run(tmp_path, path, FIRST, LAST, again=True)) == ["success"] * 3
    assert rows(tmp_path) == expected(DAYS, (1, 2))


def test_a_day_which_later_failed_is_not_done(tmp_path):
    path = job(tmp_path)
    day_range.run(tmp_path, path, FIRST, LAST)
    (tmp_path / f"orders_{DAYS[1]}.csv").unlink()
    with pytest.raises(Exception):
        jobs.run(tmp_path, path, date=DAYS[1])
    planned = day_range.plan(tmp_path, path, FIRST, LAST)
    assert states(planned) == ["skipped", "waiting", "skipped"]


def test_another_file_of_the_same_name_has_done_nothing(tmp_path):
    path = job(tmp_path)
    day_range.run(tmp_path, path, FIRST, LAST)
    other = tmp_path / "other"
    other.mkdir()
    for day in DAYS:
        write_day(other, day)
    (other / "daily.yaml").write_text(JOB)
    planned = day_range.plan(tmp_path, other / "daily.yaml", FIRST, LAST)
    assert states(planned) == ["waiting"] * 3


@pytest.mark.parametrize(
    "change,first,last,said",
    [
        (("mode: replace_date, date_column: day", "mode: append"), FIRST, LAST, "append"),
        (("run_date: {days_ago: 1}\n", ""), FIRST, LAST, "no run date"),
        (("", ""), LAST, FIRST, "after the last day"),
        (("", ""), FIRST, "2999-01-01", "in the future"),
        (("", ""), "2025-01-01", "2025-04-03", "at most 92"),
        (("", ""), "2026-1-5", LAST, "date"),
    ],
)
def test_a_range_which_may_not_run_runs_nothing(tmp_path, change, first, last, said):
    text = JOB.replace(*change)
    if "run_date" not in text:
        text = text.replace("_{run_date}", "").replace(
            "mode: replace_date, date_column: day", "mode: overwrite"
        )
    path = job(tmp_path, text)
    with pytest.raises(ValueError, match=said) as refused:
        day_range.run(tmp_path, path, first, last)
    assert jobs.logs(tmp_path, "daily") == []
    assert rows(tmp_path) == []
    korean = i18n.translate_error(str(refused.value), "ko")
    assert any("가" <= c <= "힣" for c in korean), korean


def test_ninety_two_days_and_today_are_allowed(tmp_path):
    path = job(tmp_path)
    today = datetime.now(timezone.utc).date()
    first = str(today - timedelta(91))
    assert len(day_range.plan(tmp_path, path, first, str(today))) == 92


@pytest.mark.parametrize("step", ["a follower's append", "a raw table of new files"])
def test_an_append_anywhere_in_the_chain_is_refused(tmp_path, step):
    path = job(tmp_path)
    if step == "a raw table of new files":
        path.write_text(
            JOB.replace(
                "o: orders_{run_date}.csv",
                "o: {path: \"orders_{run_date}.csv\", save_raw: raw.o, only_new: true}",
            )
        )
        target = path
    else:
        jobs.apply(tmp_path, path)
        next_job = tmp_path / "next.yaml"
        next_job.write_text(
            "after: [daily]\ncollect:\n  o: {table: shop.t}\n"
            "serve:\n  shop.u: {from: o, mode: append}\n"
        )
        jobs.apply(tmp_path, next_job)
        target = "daily"
    with pytest.raises(ValueError, match="append"):
        day_range.plan(tmp_path, target, FIRST, LAST)


def test_a_second_range_of_the_job_is_refused_while_one_runs(tmp_path):
    path = job(tmp_path)
    inner = []

    def on_day(days):
        if days[0]["status"] == "running" and not inner:
            with pytest.raises(jobs.AlreadyRunning) as refused:
                day_range.run(tmp_path, path, FIRST, LAST)
            inner.append(str(refused.value))

    day_range.run(tmp_path, path, FIRST, LAST, on_day=on_day)
    assert "several days are already being run" in inner[0]
    assert rows(tmp_path) == expected(DAYS)


def test_stopping_lets_the_running_day_finish(tmp_path):
    path = job(tmp_path)
    seen = []
    days = day_range.run(
        tmp_path, path, FIRST, LAST,
        on_day=lambda d: seen.append(states(d)),
        stopping=lambda: any(s[0] == "running" for s in seen),
    )
    assert states(days) == ["success", "notrun", "notrun"]
    assert rows(tmp_path) == expected(DAYS[:1])


def test_a_job_changed_between_days_stops_the_range(tmp_path):
    path = job(tmp_path)

    def on_day(days):
        if days[0]["status"] == "success":
            path.write_text(JOB + "# changed\n")

    with pytest.raises(day_range.RangeFailed, match="changed while") as failed:
        day_range.run(tmp_path, path, FIRST, LAST, on_day=on_day)
    assert states(failed.value.days) == ["success", "failed", "notrun"]
    assert rows(tmp_path) == expected(DAYS[:1])


def test_the_followers_run_with_each_day(tmp_path):
    path = job(tmp_path)
    jobs.apply(tmp_path, path)
    next_job = tmp_path / "next.yaml"
    next_job.write_text(
        "after: [daily]\ncollect:\n  o: {table: shop.t}\n"
        "serve:\n  shop.u: {from: o, mode: overwrite}\n"
    )
    jobs.apply(tmp_path, next_job)
    days = day_range.run(tmp_path, "daily", FIRST, LAST)
    assert states(days) == ["success"] * 3
    assert [r["status"] for r in jobs.logs(tmp_path, "next")] == ["success"] * 3
    assert rows(tmp_path, "shop.u") == expected(DAYS)
    again = day_range.plan(tmp_path, "daily", FIRST, LAST)
    assert states(again) == ["skipped"] * 3


# Killed before or after the table is committed, on the second day.
KILLED = """
import os, signal, sys
from pathlib import Path
from icebrewer import day_range, memory
root = Path(sys.argv[1])
real, count = memory.publish, []
def publish(*args, **kwargs):
    count.append(1)
    if len(count) == 2 and sys.argv[2] == "before":
        os.kill(os.getpid(), signal.SIGKILL)
    result = real(*args, **kwargs)
    if len(count) == 2:
        os.kill(os.getpid(), signal.SIGKILL)
    return result
memory.publish = publish
day_range.run(root, root / "daily.yaml", "2026-01-05", "2026-01-07")
"""


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_range_killed_in_the_middle_goes_on_without_doubling(tmp_path, when):
    path = job(tmp_path)
    proc = subprocess.run([sys.executable, "-c", KILLED, str(tmp_path), when], timeout=60)
    assert proc.returncode == -signal.SIGKILL
    assert rows(tmp_path) == expected(DAYS[: 1 if when == "before" else 2])
    days = day_range.run(tmp_path, path, FIRST, LAST)
    assert states(days)[0] == "skipped" and states(days)[1:] == ["success"] * 2
    assert rows(tmp_path) == expected(DAYS)
    assert [day for day, _ in runs(tmp_path)] == DAYS


def command(monkeypatch, folder, *args):
    monkeypatch.chdir(folder)
    monkeypatch.setattr(sys, "argv", ["icebrewer", "run", "daily.yaml", *args])
    try:
        cli.main()
    except SystemExit as exc:
        return exc.code
    return 0


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_command_says_each_day_and_how_to_go_on(tmp_path, monkeypatch, capsys, lang):
    job(tmp_path, have=[DAYS[0]])
    words = i18n.strings(lang)
    code = command(monkeypatch, tmp_path, "--from", FIRST, "--to", LAST, "--lang", lang)
    said = capsys.readouterr()
    assert code
    for day, state in zip(DAYS, ["success", "failed", "notrun"]):
        assert f"{day} {words['day_' + state]}" in said.err
    assert words["rangeAgain"].split("{")[0].strip() in said.err + said.out


@pytest.mark.parametrize(
    "args",
    [
        ["--from", FIRST],
        ["--to", LAST],
        ["--from", FIRST, "--to", LAST, "--date", FIRST],
        ["--from", FIRST, "--to", LAST, "--resume"],
        ["--from", FIRST, "--to", LAST, "--run-id", "x"],
        ["--from", FIRST, "--to", LAST, "--transform-only"],
        ["--again"],
    ],
)
def test_options_which_do_not_go_together_run_nothing(tmp_path, monkeypatch, capsys, args):
    job(tmp_path)
    assert command(monkeypatch, tmp_path, *args)
    assert jobs.logs(tmp_path, "daily") == []


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("how", ["taken out", "stopped"])
def test_the_command_says_which_days_a_stopped_range_loaded(
    tmp_path, monkeypatch, capsys, lang, how
):
    job(tmp_path)
    words = i18n.strings(lang)
    real = jobs.run

    def run(*args, date, **kwargs):
        if date != DAYS[2]:
            return real(*args, date=date, **kwargs)
        if how == "taken out":
            raise turns.NotStarted("daily")
        raise SystemExit(143)  # As at SIGTERM, which a Stop sends.

    monkeypatch.setattr(jobs, "run", run)
    code = command(monkeypatch, tmp_path, "--from", FIRST, "--to", LAST, "--lang", lang)
    assert code == (0 if how == "taken out" else 143)
    line = words["rgLoadedDays"].format(days=f"{DAYS[0]} ~ {DAYS[1]}")
    assert line in capsys.readouterr().err


def test_json_says_that_a_range_was_stopped(tmp_path, monkeypatch, capsys):
    job(tmp_path)

    def run(*args, **kwargs):
        raise turns.NotStarted("daily")

    monkeypatch.setattr(jobs, "run", run)
    assert not command(monkeypatch, tmp_path, "--from", FIRST, "--to", LAST, "--json")
    assert json.loads(capsys.readouterr().out)["status"] == "stopped"
    assert day_range.loaded([]) == ""


def test_loaded_days_next_to_each_other_are_one_span():
    states_ = ["success", "skipped", "notrun", "success", "failed"]
    days = [dict(date=str(n), status=s) for n, s in enumerate(states_)]
    assert day_range.loaded(days) == "0 ~ 1, 3"


def test_json_tells_every_day(tmp_path, monkeypatch, capsys):
    job(tmp_path)
    assert not command(monkeypatch, tmp_path, "--from", FIRST, "--to", LAST, "--json")
    out = json.loads(capsys.readouterr().out)
    assert [d["date"] for d in out["days"]] == DAYS
