"""The printed Airflow file: what is in it, and that it is Python whatever the
names and paths hold. Airflow itself is not imported."""

import ast
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import pytest

from icebrewer import airflow_dag, jobs, schedule_times
from icebrewer.i18n import strings


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    project = tmp_path / 'my "shop" {x}'
    project.mkdir()

    def add(name, text):
        (project / f"{name}.yaml").write_text(f"name: {name}\n{text}")
        jobs.apply(project, project / f"{name}.yaml", validate=False)

    full = "collect:\n  b: {path: 'in/*.csv'}\nserve:\n  s.%s: {from: b, mode: %s}\n"
    add("first", full % ("first", "overwrite"))
    add(
        "then-on",
        "after: [first]\ncollect:\n  b: {table: s.first}\n"
        "serve:\n  s.then: {from: b, mode: overwrite}\n",
    )
    add("bad", full % ("bad", "append"))
    add("dated", "run_date: {days_ago: 1}\n" + full % ("dated", "overwrite"))
    return project


def plan(root, text):
    (root / "icebrewer-schedule.yaml").write_text("timezone: Asia/Seoul\n" + text)


def test_one_dag_for_each_entry(root):
    plan(
        root,
        'jobs:\n  first: {every: 5m}\n  bad: {daily: "03:00"}\n'
        '  dated: {every: 1h}\nmaintain: {daily: "04:00", keep_days: 7}\n',
    )
    text, said = airflow_dag.printed(root, executable="/usr/bin/icebrewer")
    ast.parse(text)
    assert 'schedule="*/5 * * * *"' in text
    assert "t0 >> t1" in text
    assert '"af-{{ dag.dag_id }}-{{ run_id }}"' in text
    assert '"{{ dag_run.run_after.isoformat() }}"' in text
    assert "s.bad" not in text and 'job("bad")' not in text
    assert 'job("dated")' not in text
    assert '"IB_DAYS": "7"' in text
    assert {code for code, _ in said} == {"scheduleAppend", "airflowDated"}


@pytest.mark.parametrize(
    "timing,rule",
    [
        ("{every: 1m}", '"* * * * *"'),
        ("{every: 2h}", '"0 */2 * * *"'),
        ("{every: 24h}", '"0 0 * * *"'),
        ("{every: 7m}", "pendulum.duration(seconds=420)"),
        ('{daily: "03:05"}', '"5 3 * * *"'),
        ('{weekdays: "08:30"}', '"30 8 * * 1-5"'),
        ('{cron: "*/10 9-18 * * 1-5"}', '"*/10 9-18 * * 1-5"'),
    ],
)
def test_the_timetable(root, timing, rule):
    plan(root, f"jobs:\n  first: {timing}\n")
    text, _ = airflow_dag.printed(root)
    assert f"schedule={rule}," in text
    ast.parse(text)


def test_without_a_schedule_file_one_dag_holds_all_jobs(root):
    text, said = airflow_dag.printed(root, queue='a "b"', worker_root="/srv/x")
    ast.parse(text)
    assert "schedule=None" in text and text.count("= job(") == 4
    assert 'PROJECT = "/srv/x"' in text and 'queue="a \\"b\\""' in text
    assert said == []


def test_one_job_and_what_follows(root):
    text, _ = airflow_dag.printed(root, job="first")
    assert text.count("= job(") == 2


# Day of month and weekday of a cron line: what is exported, and what is not.
PRINTED = [
    "0 6 * * *",
    "0 6 */2 * *",
    "0 6 * * 1",
    "0 6 * * */2",
    "30 2 * * 0",
    "0 6 1,15 * *",
    "0 6 13 * 5",
    "0 6 1-7 * 1",
    "0 6 31 * 1",
    "0 6 29 2 1",
    "0 6 1,3,5 * 1-5",
    "*/10 9-18 * * 1-5",
    "0 */3 2-30/2 1-6 6,7",
]
REFUSED = [
    "0 6 */2 * 1",
    "0 6 13 * */2",
    "0 6 */2 * */3",
    "0 6 */1 * 1",
    "0 6 1-31 * 1",
    "0 6 13 * 0-6",
    "0 6 13 * 1-7",
    "0 6 1,* * 1",
]


@pytest.mark.parametrize("line", REFUSED)
def test_a_cron_line_which_airflow_may_read_otherwise_is_not_printed(root, line):
    plan(root, f'jobs:\n  first: {{cron: "{line}"}}\n')
    for job in (None, "first"):
        text, said = airflow_dag.printed(root, job=job)
        assert "with DAG(" not in text
        assert ("airflowDays", dict(job="first", line=line)) in said
    for lang in ("en", "ko"):
        assert line in strings(lang)["airflowDays"].format(job="first", line=line)


def test_table_care_on_such_a_line_is_not_printed_either(root):
    plan(root, 'maintain: {cron: "0 4 */2 * 1"}\n')
    text, said = airflow_dag.printed(root)
    assert "_maintain" not in text
    assert [code for code, _ in said] == ["airflowDays"]


def read_as_airflow(line, collapse):
    """The days of two years as croniter has them: either field where both say
    something. Its versions differ in whether 1-31 or 0-6 says something."""
    fields = line.split()
    day, month, weekday = (
        schedule_times.field(fields[i], *schedule_times.LIMITS[i]) for i in (2, 3, 4)
    )
    weekday = {n % 7 for n in weekday}
    said = [fields[2] != "*", fields[4] != "*"]
    if collapse:
        said = [said[0] and len(day) < 31, said[1] and len(weekday) < 7]
    found = []
    for n in range(731):
        on = date(2027, 1, 1) + timedelta(n)
        hits = [on.day in day, on.isoweekday() % 7 in weekday]
        both = [hits[i] for i in (0, 1) if fields[(2, 4)[i]] != "*"]
        if on.month in month and (any(both) if all(said) else all(both)):
            found.append(on)
    return found


@pytest.mark.parametrize("line", PRINTED)
def test_a_printed_cron_line_has_the_same_days_in_both(root, line):
    plan(root, f'jobs:\n  first: {{cron: "{line}"}}\n')
    text, said = airflow_dag.printed(root)
    assert f'schedule="{line}",' in text and said == []
    timing = schedule_times.cron(line, timezone.utc)
    ours = [
        on for n in range(731) if timing.on(on := date(2027, 1, 1) + timedelta(n))
    ]
    assert ours == read_as_airflow(line, False) == read_as_airflow(line, True)


@pytest.mark.parametrize("line", PRINTED)
def test_a_printed_cron_line_gives_the_same_times_in_croniter(line):
    croniter = pytest.importorskip("croniter").croniter
    timing = schedule_times.cron(line, timezone.utc)
    end = datetime(2029, 1, 1, tzinfo=timezone.utc)
    theirs = croniter(line, datetime(2027, 1, 1, tzinfo=timezone.utc))
    at = datetime(2027, 1, 1, tzinfo=timezone.utc)
    while at < end:
        at = timing.after(at)
        assert theirs.get_next(datetime) == at


HOSTILE = [
    "/srv/{{ 6*7 }}/p",
    "/srv/a{% b/{# x #}",
    "/srv/{% endraw %}",
    "/home/u/loader.sh",
    "/home/u/loader.bash",
    "/srv/a b $HOME \\x41 %b 'q' \"r\"",
    "/srv/작업-\U0001f600",
]


def run_tasks(text, tmp_path):
    """Run the bash of each task with its env, as Airflow would."""
    made = []

    class Task:
        def __init__(self, **given):
            made.append(given)

        def __rshift__(self, other):
            return other

    class Dag:
        def __init__(self, *a, **k):
            pass

        __enter__ = __init__

        def __exit__(self, *a):
            pass

    modules = {
        "pendulum": SimpleNamespace(datetime=lambda *a, **k: None),
        "airflow": SimpleNamespace(),
        "airflow.sdk": SimpleNamespace(DAG=Dag),
        "airflow.providers.standard.operators.bash": SimpleNamespace(BashOperator=Task),
    }
    with mock.patch.dict(sys.modules, modules):
        exec(compile(text.encode("utf-8"), "dag.py", "exec"), {})
    return made


@pytest.mark.parametrize("folder", HOSTILE)
def test_airflow_gets_no_path_it_could_read(root, tmp_path, folder):
    plan(root, 'jobs:\n  first: {every: 5m}\nmaintain: {daily: "04:00"}\n')
    spy = tmp_path / "spy {{ x }}.sh"
    spy.write_text('#!/bin/sh\nprintf "%s\\n" "$0" "$@"\n')
    spy.chmod(0o755)
    text, _ = airflow_dag.printed(root, worker_root=folder, executable=str(spy))
    for task in run_tasks(text, tmp_path):
        env = task["env"]
        for value in (env["IB"], env["IB_ROOT"], task["bash_command"]):
            assert not any(mark in value for mark in ("{{", "{%", "{#"))
            assert not value.endswith((".sh", ".bash"))
        plain = {k: v for k, v in env.items() if "{{" not in v}
        said = subprocess.run(
            ["bash", "-c", task["bash_command"]],
            env=dict(os.environ, **plain),
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split("\n")
        assert said[:3] == [str(spy), "--root", folder]


def test_a_character_outside_the_bmp_stays_one(root):
    plan(root, "jobs:\n  first: {every: 5m}\n")
    text, _ = airflow_dag.printed(root, worker_root="/srv/\U0001f600")
    assert 'PROJECT = "/srv/\U0001f600"' in text
    assert eval(airflow_dag.literal("a\U0001f600\udcff\x7f\u2028")) == (
        "a\U0001f600\udcff\x7f\u2028"
    )
    airflow_dag.literal("\udcff").encode("utf-8")


@pytest.mark.parametrize("mark", ["\n", "\r", "\t", "\x0c", "\x7f", "\u2028"])
def test_a_path_with_a_control_character_is_not_printed(root, mark):
    for given in (dict(worker_root=f"/srv/a{mark}b"), dict(executable=f"/b{mark}/ib")):
        with pytest.raises(ValueError, match="control character"):
            airflow_dag.printed(root, **given)
