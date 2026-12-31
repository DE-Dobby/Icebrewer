"""Things a batch run accepted which did not do what they looked like."""

import json
import re
import shlex
import sys
from datetime import datetime, timedelta, timezone

import pytest

from icebrewer import airflow_dag, cli, jobs, overview, schedule
from icebrewer.state import state_path


@pytest.fixture
def ib(tmp_path, monkeypatch, capsys):
    """One command of the project in tmp_path: what it printed and its status."""

    def run(*args, lang="en", code=0):
        argv = ["icebrewer", "--lang", lang, "--root", str(tmp_path), *map(str, args)]
        monkeypatch.setattr(sys, "argv", argv)
        try:
            cli.main()
            status = 0
        except SystemExit as stop:
            status = stop.code
        out, err = capsys.readouterr()
        assert status == code, out + err
        return out, err

    return run


def job(folder, name, after=(), source="a.csv", head="", mode="overwrite"):
    (folder / "a.csv").write_text("id,x\n1,5\n2,7\n")
    path = folder / f"{name}.yaml"
    waits = f"after: [{', '.join(after)}]\n" if after else ""
    path.write_text(
        f"{head}{waits}collect:\n  a: {source}\n"
        f"serve:\n  s.{name}: {{from: a, mode: {mode}}}\n"
    )
    return path


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_job_which_also_waits_for_another_is_said(tmp_path, ib, lang):
    ib("apply", job(tmp_path, "p1"))
    ib("apply", job(tmp_path, "p2"))
    _, err = ib("apply", job(tmp_path, "c", ["p1", "p2"]), lang=lang)
    assert {"en": "never start", "ko": "자동으로 시작되지"}[lang] in err
    assert "p1, p2" in err
    out, err = ib("run", "p1", "--json", lang=lang)
    assert json.loads(out)["waiting_downstream"] == {"c": ["p2"]}
    assert {"en": "c did not run", "ko": "c 작업은 p2"}[lang] in err


def test_runs_next_names_only_what_a_run_of_the_job_reaches(tmp_path, ib):
    ib("apply", job(tmp_path, "r"))
    for name in ("p1", "p2"):
        ib("apply", job(tmp_path, name, ["r"]))
    _, err = ib("apply", job(tmp_path, "c", ["p1", "p2"]))
    assert not err  # A run of r reaches both.
    ib("apply", job(tmp_path, "d", ["r", "p1"]))

    def next_jobs(rows):
        return {row["id"]: sorted(row["next"]) for row in rows}

    expected = {"r": ["d", "p1", "p2"], "p1": [], "p2": [], "c": [], "d": []}
    assert next_jobs(jobs.listing(tmp_path)) == expected
    assert next_jobs(overview.listing(tmp_path)) == expected
    out, err = ib("run", "r", "--json")
    assert "waiting_downstream" not in json.loads(out) and not err
    # Alone, p1 runs neither d nor c, and says why.
    out, _ = ib("run", "p1", "--json")
    assert json.loads(out)["waiting_downstream"] == {"c": ["p2"], "d": ["r"]}
    _, err = ib("run", "p1", "--only")
    assert not err


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_run_by_path_names_the_jobs_it_leaves_out(tmp_path, ib, lang):
    parent = job(tmp_path, "p")
    _, err = ib("run", parent)
    assert not err
    ib("apply", parent)
    ib("apply", job(tmp_path, "c", ["p"]))
    ib("apply", job(tmp_path, "d", ["c"]))
    out, err = ib("run", parent, "--json", lang=lang)
    assert json.loads(out)["status"] == "success"
    (line,) = err.splitlines()
    assert {"en": "wait for p: 2", "ko": "p 작업을 기다리는 작업 2개"}[lang] in line
    assert f"--root {tmp_path} run p" in line
    # The run by ID brings them, and --only asks to leave them out.
    for again in (["run", "p"], ["run", parent, "--only"]):
        _, err = ib(*again)
        assert "p: 2" not in err and "작업 2개" not in err
    parent.write_text(parent.read_text() + "name: Parents\n")
    _, err = ib("run", parent, lang=lang)
    assert {"en": "apply it first", "ko": "먼저 apply"}[lang] in err
    # Another file of the same name is another job, which nothing waits for.
    (tmp_path / "copy").mkdir()
    _, err = ib("run", job(tmp_path / "copy", "p"))
    assert "p: 2" not in err


DATED = "run_date: {days_ago: 1}\n"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_date_which_no_step_uses_is_said(tmp_path, ib, lang):
    ib("apply", job(tmp_path, "j", head=DATED, mode="append"))
    said = {"en": "No step uses the run date", "ko": "기준일자를 쓰는 단계가 없어"}[lang]
    for command in (["run", "j"], ["run", tmp_path / "j.yaml"], ["verify", "j"]):
        out, err = ib(*command, "--date", "2020-01-02", "--json", lang=lang)
        assert said in err and "2020-01-02" in err
        report = json.loads(out)
        if command[0] == "run":
            account = report["steps"]["publish"]["account"]
            assert account["unused_date"] == "2020-01-02"
        else:
            assert report["unused_date"] == "2020-01-02"
    out, _ = ib("logs", "j", report_id(tmp_path), "--json")
    assert json.loads(out)["steps"]["publish"]["account"]["unused_date"]
    out, _ = ib("logs", "j", report_id(tmp_path), lang=lang)
    assert said in out
    _, err = ib("run", "j")  # Nobody chose a date.
    assert not err or said not in err


def report_id(root):
    return jobs.logs(root, "j")[0]["run_id"]


@pytest.mark.parametrize(
    "steps",
    [
        "collect:\n  a: a{run_date}.csv\nserve:\n  s.j: {from: a, mode: overwrite}\n",
        "collect:\n  a: a.csv\ntransform:\n  b: {from: a, filter: x > 0 AND $run_date IS NOT NULL}\n"
        "serve:\n  s.j: {from: b, mode: overwrite}\n",
        "collect:\n  a: a.csv\nserve:\n  s.j: {from: a, mode: overwrite, "
        "check: {range: {d: [null, $run_date]}}}\n",
        "collect:\n  a: a.csv\nserve:\n  s.j: {from: a, mode: replace_date, date_column: d}\n",
    ],
)
def test_a_date_which_a_step_uses_is_not_warned(tmp_path, ib, steps):
    (tmp_path / "a2020-01-02.csv").write_text("id,x,d\n1,5,2020-01-02\n")
    (tmp_path / "a.csv").write_text("id,x,d\n1,5,2020-01-02\n")
    (tmp_path / "j.yaml").write_text(DATED + steps)
    _, err = ib("run", tmp_path / "j.yaml", "--date", "2020-01-02")
    assert "No step uses" not in err


def test_a_date_which_a_later_job_uses_is_not_warned(tmp_path, ib):
    ib("apply", job(tmp_path, "j", head=DATED))
    (tmp_path / "a2020-01-02.csv").write_text("id,x\n1,5\n")
    child = job(tmp_path, "c", ["j"], "'a{run_date}.csv'", DATED)
    ib("apply", child, "--date", "2020-01-02")
    _, err = ib("run", "j", "--date", "2020-01-02")
    assert "No step uses" not in err
    _, err = ib("run", "j", "--date", "2020-01-02", "--only")
    assert "No step uses" in err


MARK = "person@example.invalid"


def people(folder):
    """A job whose report would hold values in each of its places: rows, keys of
    a join and the values which break a check."""
    (folder / "p.csv").write_text(f"email,x\n{MARK},1\n{MARK},2\nb@example.invalid,3\n")
    (folder / "q.csv").write_text(f"email,y\n{MARK},1\n{MARK},2\n")
    path = folder / "people.yaml"
    path.write_text(
        "collect:\n  p: p.csv\n  q: q.csv\ntransform:\n"
        "  j: {join: [p, q], by: email, how: inner}\n"
        "serve:\n  s.all: {from: j, mode: overwrite}\n"
        "  s.one: {from: p, mode: overwrite, check: {unique: email}}\n"
    )
    return path


def test_run_json_holds_no_values(tmp_path, ib, monkeypatch):
    sent = []
    monkeypatch.setattr(
        "icebrewer.notify.deliver", lambda name, summary: sent.append(summary)
    )
    path = people(tmp_path)
    path.write_text("notify: {on: [failure, warning], to: ops}\n" + path.read_text())
    ib("apply", job(tmp_path, "r"))
    ib("apply", path)
    out, _ = ib("run", "people", "--json", code=1)
    report = json.loads(out)
    steps = report["steps"]
    assert not any("preview" in step for step in steps.values())
    # The counts stay, and which kind of warning and rule it was.
    assert steps["publish"]["rows"] == 4
    assert steps["j"]["account"]["warnings"][0]["kind"] == "multiplied"
    (check,) = [c for s in steps.values() for c in s.get("checks", ()) if not c["ok"]][:1]
    assert check["new"] and not {"new_examples", "existing_examples"} & set(check)
    for step in steps.values():
        step.pop("error", None)  # A sentence about one value, as on stderr.
    assert MARK not in json.dumps(steps)
    # What is promised to hold none: history, its reports and notifications.
    assert sent and MARK not in json.dumps(sent)
    for extra in (["--json"], []):
        out, _ = ib("logs", "people", report["run_id"], *extra)
        assert MARK not in out
    assert MARK.encode() not in (tmp_path / ".icebrewer" / "jobs.db").read_bytes()


def test_run_json_of_a_later_job_holds_no_rows(tmp_path, ib):
    ib("apply", job(tmp_path, "p"))
    ib("apply", job(tmp_path, "c", ["p"]))
    out, _ = ib("run", "p", "--json")
    report = json.loads(out)
    assert "preview" not in out and report["downstream"]["c"]["steps"]["a"]["rows"] == 2
    out, _ = ib("verify", "p", "--json")  # Rows are what a preview is for.
    assert json.loads(out)["targets"]["s.p"]["preview"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_one_object_holding_a_list_is_said(tmp_path, ib, lang):
    (tmp_path / "a.json").write_text('{"Data": [{"id": 1}, {"id": 2}], "page": 1}\n')
    path = tmp_path / "j.yaml"
    path.write_text(
        "collect:\n  a: a.json\nserve:\n  s.j: {from: a, mode: overwrite}\n"
    )
    said = {"en": "read as one row", "ko": "한 행으로 읽었어요"}[lang]
    query = 'SELECT unnest("Data") AS item FROM a'
    for command in ("verify", "run"):
        out, _ = ib(command, path, lang=lang)
        assert said in out and query in out
    out, _ = ib("run", path, "--json")
    assert json.loads(out)["steps"]["a"]["account"]["wrapped_list"] == "Data"
    # The sentence's query gives one row for each item.
    path.write_text(
        f"collect:\n  a: a.json\ntransform:\n  b: {{from: a, sql: '{query}'}}\n"
        "serve:\n  s.items: {from: b, mode: overwrite}\n"
    )
    out, _ = ib("run", path, "--json")
    assert json.loads(out)["steps"]["b"]["rows"] == 2


@pytest.mark.parametrize(
    "name, text",
    [
        ("a.json", '[{"data": [{"id": 1}]}]'),
        ("a.jsonl", '{"id": 1, "items": [{"n": 1}]}\n'),
        ("a.json", '{"id": 1, "items": [{"n": 1}]}\n{"id": 2, "items": []}\n'),
        ("a.json", '{"id": 1, "tags": ["a"]}\n'),
    ],
)
def test_other_json_is_not_warned(tmp_path, ib, name, text):
    (tmp_path / name).write_text(text)
    path = tmp_path / "j.yaml"
    path.write_text(f"collect:\n  a: {name}\nserve:\n  s.j: {{from: a, mode: overwrite}}\n")
    for extra in ([], ["--sample", "1"]):
        out, _ = ib("verify", path, *extra)
        assert "read as one row" not in out


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_unreadable_skip_on_a_data_file_is_said_and_still_runs(tmp_path, ib, lang):
    """0.2.0 took the key on any file, so a job which holds it goes on running."""
    path = job(tmp_path, "j", source="{path: a.csv, unreadable: skip}")
    said = {"en": "only for documents", "ko": "문서 파일에만"}[lang]
    for command in ("verify", "run"):
        out, _ = ib(command, path, lang=lang)
        assert said in out
    (tmp_path / "a.csv").write_text("id,x\n1,5\n2\n")
    for command in ("verify", "run"):
        out, _ = ib(command, path, lang=lang, code=1)
        assert said in out
    # stop is what happens anyway, and a folder may hold documents.
    (tmp_path / "a.csv").write_text("id,x\n1,5\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.txt").write_text("Icebrewer")
    for source in (
        "{path: a.csv, unreadable: stop}",
        "{path: 'docs/*', unreadable: skip}",
    ):
        other = tmp_path / "k.yaml"
        other.write_text(
            f"collect:\n  a: {source}\nserve:\n  s.k: {{from: a, mode: overwrite}}\n"
        )
        out, _ = ib("verify", other, lang=lang)
        assert said not in out


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_list_says_where_the_runs_of_a_file_are(tmp_path, ib, lang):
    ib("run", job(tmp_path, "j"))
    out, _ = ib("list", "--help", lang=lang)
    assert "logs" in out and ".yaml" in out
    out, _ = ib("list")
    assert len(out.splitlines()) == 1  # The heading: the file is not registered,
    out, _ = ib("logs", "j")  # and logs has its run.
    assert "Succeeded" in out


@pytest.mark.parametrize("key", ["'id,x'", "'id, x'", "? [id, x]\n        "])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_exists_in_of_several_columns_is_refused_when_read(tmp_path, ib, key, lang):
    path = job(tmp_path, "j")
    path.write_text(
        "collect:\n  a: a.csv\nserve:\n  s.j:\n    from: a\n    mode: overwrite\n"
        f"    check:\n      exists_in:\n        {key}: s.ref.id\n"
    )
    _, err = ib("apply", path, lang=lang, code=1)
    said = {"en": "one column for each reference", "ko": "참조 하나에 열 하나"}[lang]
    assert said in err and "s.j" in err


def test_exists_in_takes_a_column_whose_name_has_a_comma_and_a_space_word(tmp_path):
    from icebrewer.pipeline import compile_graph, parse

    for name in ("Last name, first", "amount (a,b)", "주문 번호"):
        compile_graph(
            parse(
                "collect:\n  a: a.csv\nserve:\n  s.j: {from: a, mode: overwrite, "
                f"check: {{exists_in: {{'{name}': s.ref.id}}}}}}\n"
            )
        )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_an_unsupported_pivot_is_named_without_the_parser_tree(tmp_path, ib, lang):
    path = job(tmp_path, "j")
    path.write_text(
        "collect:\n  a: a.csv\ntransform:\n"
        "  b: {from: a, sql: \"SELECT * FROM a PIVOT (sum(x) FOR id IN (1, 2))\"}\n"
        "serve:\n  s.j: {from: b, mode: overwrite}\n"
    )
    for command in ("verify", "run"):
        out, err = ib(command, path, "--json", lang=lang, code=1)
        said = out + err
        assert "Unsupported ast node Pivot" in said
        assert "ObjectName" not in said and len(said) < 3000


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_list_in_an_object_over_several_lines_is_said(tmp_path, ib, lang):
    (tmp_path / "a.json").write_text('{\n "Data": [\n  {"id": 1}\n ]\n}\n')
    path = tmp_path / "j.yaml"
    path.write_text("collect: {a: a.json}\nserve:\n  s.j: {from: a, mode: overwrite}\n")
    said = {"en": "holds a list in Data", "ko": "Data에 목록을 담은 객체"}[lang]
    for command in ("verify", "run"):
        out, err = ib(command, path, lang=lang, code=1)
        assert said in out + err and "JSONDecodeError" not in out + err


@pytest.mark.parametrize("text", ['{\n "id": 1\n}\n', '{"id": 1}\n{"id":\n'])
def test_other_broken_json_keeps_its_own_message(tmp_path, ib, text):
    (tmp_path / "a.json").write_text(text)
    path = tmp_path / "j.yaml"
    path.write_text("collect: {a: a.json}\nserve:\n  s.j: {from: a, mode: overwrite}\n")
    out, err = ib("run", path, code=1)
    assert "holds a list" not in out + err


def test_no_machine_output_holds_values(tmp_path, ib, monkeypatch, capsys):
    """A collect step whose rows repeat a key, run every way which a program or a
    log reads. The history of this computer keeps the keys, for the editor."""
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    sent = []
    monkeypatch.setattr(
        "icebrewer.notify.deliver", lambda name, summary: sent.append(summary)
    )
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "people.py").write_text(
        "import pyarrow as pa\n"
        "from icebrewer import Position\n"
        "def collect(position=None):\n"
        f"    print('saw {MARK}')\n"
        f"    yield pa.table({{'email': ['{MARK}', '{MARK}']}})\n"
        "    yield Position(1)\n"
    )
    path = tmp_path / "found.yaml"
    path.write_text(
        "notify: {on: [failure], to: ops}\n"
        "collect:\n  p: {python: code/people.py}\n"
        "serve:\n  s.p: {from: p, mode: append, check: {unique: email}}\n"
    )
    ib("apply", path)
    out, err = ib("run", "found", "--json", code=1)
    said = [out, err]
    run_id = json.loads(out)["run_id"]
    for args in (("logs", "found"), ("logs", "found", run_id), ("list",)):
        said += ib(*args, "--json")

    # The task of the DAG file, as Airflow would give it to its shell.
    command = re.search(r"bash_command='(.*)',", airflow_dag.TASK)[1]
    args = shlex.split(command)
    args = args[args.index("$ib") + 1 :]
    assert args[-1] == "--json"
    values = {"$IB_ROOT": str(tmp_path), "$IB_JOB": "found", "$IB_RUN": "af-1"}
    values["$IB_AT"] = "2026-03-10T00:00:00+00:00"
    said += ib(*[values.get(a, a) for a in args[2:]], code=1)

    # What a scheduled tick writes, which goes into the schedule log.
    (tmp_path / "icebrewer-schedule.yaml").write_text(
        "jobs:\n  found: {every: 5m}\n"
    )
    capsys.readouterr()
    for minutes in (0, 10):
        now = datetime.now(timezone.utc) + timedelta(minutes=minutes)
        schedule.tick_one(tmp_path, "job.found", now=now)
    said += capsys.readouterr()
    log = state_path(tmp_path, "schedule.log")
    said.append(log.read_text() if log.exists() else "")
    assert len(jobs.logs(tmp_path, "found")) == 3

    assert sent and MARK not in json.dumps(sent)
    for text in said:
        assert MARK not in text, text
    # Git gets job files and code, never the database of runs.
    steps = jobs.logs(tmp_path, "found", run_id)["steps"]
    assert any(MARK in json.dumps(s.get("repeated")) for s in steps.values())
