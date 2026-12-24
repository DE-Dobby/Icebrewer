"""Table steps are named by their tables, never publish_2 or verify."""

import json
import sys

import pytest

from icebrewer import cli, i18n, jobs, memory, server

JOB = """collect: {a: a.csv}
serve:
  qa.one: {from: a, mode: append, check: {min_rows: 0}}
  qa.two: {from: a, mode: append}
  qa.three: {from: a, mode: append}
"""
INTERNAL = ("publish", "verify")


@pytest.fixture
def job(tmp_path, monkeypatch):
    path = tmp_path / "j.yaml"
    path.write_text(JOB)
    (tmp_path / "a.csv").write_text("id,v\n1,5\n")
    monkeypatch.chdir(tmp_path)
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "j")
    return path


def ib(capsys, monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["icebrewer", *args])
    code = 0
    try:
        cli.main()
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    return code, out + err


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_tables_which_fail_alike_share_one_sentence(job, capsys, monkeypatch, lang):
    (job.parent / "a.csv").write_text("id,v\n1,x\n")
    code, text = ib(capsys, monkeypatch, "--lang", lang, "run", "j")
    assert code == 1 and not any(word in text for word in INTERNAL)
    [line] = [x for x in text.splitlines() if x.startswith("qa.one, qa.two, qa.three: ")]
    assert line.count("v") >= 1 and ";" not in line

    _, raw = ib(capsys, monkeypatch, "run", "j", "--json")
    error = json.loads(raw[raw.index("{") :])["error"]
    assert error.startswith("qa.one, qa.two, qa.three: Type mismatch for v")

    message = server.request(job, "run", server.request(job, "open", {}))["error"]
    assert message.startswith("qa.one, qa.two, qa.three: ")


def test_tables_which_fail_apart_are_named_in_file_order(job):
    job.write_text(
        JOB.replace("min_rows: 0", "min_rows: 9").replace(
            "qa.three: {from: a, mode: append}",
            "qa.three: {from: a, mode: append, check: {min_rows: 7}}",
        )
    )
    with pytest.raises(ValueError) as failure:
        jobs.run(job.parent, job)
    text = str(failure.value)
    assert text == (
        "qa.one: Expected at least 9 rows, found 2; "
        "qa.three: Expected at least 7 rows, found 2"
    )
    for lang in ("en", "ko"):
        said = i18n.translate_error(text, lang)
        assert said.startswith("qa.one: ") and "; qa.three: " in said


def test_run_and_logs_name_the_tables(job, capsys, monkeypatch):
    for command in (("run", "j"), ("logs", "j")):
        _, text = ib(capsys, monkeypatch, *command)
    run_id = text.split("\t")[0]
    _, logs = ib(capsys, monkeypatch, "logs", "j", run_id)
    _, run = ib(capsys, monkeypatch, "run", "j")
    for text in (logs, run):
        assert not any(word in text for word in INTERNAL), text
        for name in ("qa.one.check ", "qa.one ", "qa.two ", "qa.three "):
            assert any(x.startswith(name) for x in text.splitlines()), name
    _, raw = ib(capsys, monkeypatch, "logs", "j", run_id, "--json")
    assert {"verify", "publish", "publish_2"} <= set(json.loads(raw)["steps"])


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_step_of_the_memory_peak_is_named(job, capsys, monkeypatch, lang):
    # Which step it is depends on the moment, so each one is set.
    reached = []
    monkeypatch.setattr(
        memory.Meter,
        "report",
        lambda self: dict(peak_bytes=1, limit_bytes=2, peak_step=reached[0]),
    )
    for key, name in (
        ("verify", "qa.one.check"),
        ("publish_2", "qa.two"),
        ("a", "a"),
        ("qa.three", "qa.three"),
    ):
        reached[:] = [key]
        said = f"{i18n.strings(lang)['historyPeakStep']} {name}"
        code, run = ib(capsys, monkeypatch, "--lang", lang, "run", "j")
        _, listed = ib(capsys, monkeypatch, "--lang", lang, "logs", "j")
        run_id = listed.split("\t")[0]
        _, one = ib(capsys, monkeypatch, "--lang", lang, "logs", "j", run_id)
        assert code == 0, run
        for text in (run, listed.splitlines()[0], one):
            assert said in text, text
        _, raw = ib(capsys, monkeypatch, "logs", "j", run_id, "--json")
        assert json.loads(raw)["memory"]["peak_step"] == key


def test_the_memory_limit_stops_a_check_by_its_name(job, monkeypatch):
    original = memory.step

    def full(name):
        original(name)
        if name == "verify":
            memory._active.get().exceeded()

    monkeypatch.setattr(memory, "step", full)
    with pytest.raises(ValueError, match=r"reached at qa\.one\.check"):
        jobs.run(job.parent, job)


def test_history_of_0_1_0_names_them_too():
    # It kept no word of which table a check guards.
    steps = {
        "a": {},
        "verify": {"checks": [{}]},
        "publish": {"table": "qa.one"},
        "verify_2": {"checks": [{}]},
        "publish_2": {"table": "qa.two"},
    }
    assert i18n.step_names(steps) == {
        "publish": "qa.one",
        "publish_2": "qa.two",
        "verify": "qa.one.check",
        "verify_2": "qa.two.check",
    }
    # A step the job calls "verify", and a row without a journal.
    assert i18n.step_names({"verify": {}, "publish": {"table": "q.a"}}) == {
        "publish": "q.a"
    }
    assert i18n.step_names({"verify": {"checks": [{}]}, "publish": {}}) == {}
