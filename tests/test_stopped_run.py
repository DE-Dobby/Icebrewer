"""What history says about a run which a signal stopped."""

import json
import signal
import subprocess
import sys

import pytest
import test_editor_menus as menus
from editor_core import command

from icebrewer import i18n, jobs, server, storage

browser = menus.browser  # The fixture of the editor tests.

# The signal arrives while a step runs, or after one has ended and before the next.
STOP = """
import signal,sys
from icebrewer import cli,engine
root,when,sig=sys.argv[1],sys.argv[2],int(sys.argv[3])
done=False
def stop():
    global done
    if not done:
        done=True
        signal.raise_signal(sig)
if when=="during":
    account=engine.integrity.account
    def during(*args):
        account(*args)
        stop()
    engine.integrity.account=during
else:
    schedule=engine.schedule
    def between(steps,data,run_step,limit):
        def one(key):
            result=run_step(key)
            if when=="between" or steps[key].get("table")==when:
                stop()
            return result
        return schedule(steps,data,one,limit)
    engine.schedule=between
sys.argv=["icebrewer","--root",root,"run",root+"/daily.yaml","--parallel","1"]
cli.main()
"""


ONE = "  qa.out: {from: x, mode: append}\n"


def stop_a_run(root, when, sig, serve=ONE):
    (root / "daily.yaml").write_text("collect: {x: a.csv}\nserve:\n" + serve)
    (root / "a.csv").write_text("id\n1\n")
    proc = subprocess.run(
        [sys.executable, "-c", STOP, str(root), when, str(int(sig))],
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == 128 + sig, proc.stderr
    return jobs.logs(root, "daily", latest=True)[0]


def reasons(record):
    return [s["error"] for s in record["steps"].values() if s.get("error")]


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
@pytest.mark.parametrize("when", ["during", "between"])
def test_a_stopped_run_reads_as_interrupted(tmp_path, when, sig):
    run = stop_a_run(tmp_path, when, sig)
    assert run["status"] == "failed" and run["interrupted"]
    assert reasons(run) == ["Interrupted"]
    assert run["resume"]["available"], run["resume"]
    for lang in ("en", "ko"):
        said = i18n.strings(lang)["interruptedReason"]
        assert server.list_failure("Interrupted", lang) == said
        assert i18n.translate_error("Interrupted", lang) == said
        word = i18n.strings(lang)["interrupted"]
        assert server.short_failure("Interrupted", lang) == word
    jobs.run(tmp_path, tmp_path / "daily.yaml", resume=True)
    assert storage.catalog(tmp_path).load_table("qa.out").scan().count() == 1


def test_a_failed_step_stays_failed_when_a_stop_follows(tmp_path):
    check = "  qa.out: {from: x, mode: append, check: {min_rows: 2}}\n"
    run = stop_a_run(tmp_path, "qa.out", signal.SIGTERM, check)
    assert run["status"] == "failed" and not run["interrupted"]
    assert reasons(run) == ["Expected at least 2 rows, found 1"]


def test_a_partly_loaded_run_stays_partial(tmp_path):
    two = ONE + "  qa.b: {from: x, mode: append}\n"
    run = stop_a_run(tmp_path, "qa.out", signal.SIGTERM, two)
    assert run["status"] == "partial" and run["interrupted"]
    assert reasons(run) == ["Interrupted"]
    assert run["tables_loaded"] == 1


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_editor_shows_where_a_run_stopped(tmp_path, browser, lang):
    two = ONE + "  qa.b: {from: x, mode: append}\n"
    stop_a_run(tmp_path, "between", signal.SIGTERM, two)
    with menus.editor(tmp_path, browser, lang) as page:
        page.goto(page.url.split("?")[0] + "?file=daily.yaml")
        page.wait_for_load_state("networkidle")
        command(page, "#more", "logs")
        words = i18n.strings(lang)
        line = page.locator("#logbody button").first
        line.wait_for()
        assert words["interruptedReason"] in line.inner_text()
        line.click()
        page.locator("#logbody table").wait_for()
        shown = page.locator("#logbody").inner_text()
        assert words["interrupted"] in shown and words["notStarted"] in shown
        assert words["stepAlreadyDone"] not in shown
        assert words["stepAlreadyDone"] not in page.locator("body").inner_text()


STAGES = """\
collect: {x: a.csv, y: b.csv}
transform:
  x2: {sql: select * from x, from: x}
serve:
  qa.one: {from: x2, mode: append}
  qa.two: {from: y, mode: append, check: {min_rows: 2}}
"""


def fail_one_of_two(root):
    """Load qa.one and leave qa.two, which wants more rows than there are."""
    (root / "a.csv").write_text("id\n1\n")
    (root / "b.csv").write_text("id\n1\n")
    (root / "daily.yaml").write_text(STAGES)
    with pytest.raises(ValueError):
        jobs.run(root, root / "daily.yaml")
    (root / "daily.yaml").write_text(STAGES.replace("min_rows: 2", "min_rows: 1"))


def record(root):
    return jobs.logs(root, "daily", latest=True)[0]


def marks(run):
    return {
        s.get("table", k): (s["status"], s.get("outcome"))
        for k, s in run["steps"].items()
    }


def unmark(root):
    """Rewrite the latest record as 0.1.0 wrote it: only loads carry a mark."""
    with jobs.database(root) as db:
        row, steps = db.execute(
            "SELECT rowid,steps FROM runs ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        steps = json.loads(steps)
        for step in steps.values():
            if "table" not in step and step["status"] == "skipped":
                step["outcome"] = None
        db.execute("UPDATE runs SET steps=? WHERE rowid=?", (json.dumps(steps), row))


DONE = ("skipped", "already_loaded")


@pytest.mark.parametrize("old_record", [False, True])
def test_a_resumed_run_calls_what_it_left_out_done(tmp_path, capsys, old_record):
    fail_one_of_two(tmp_path)
    result = jobs.run(tmp_path, tmp_path / "daily.yaml", resume=True)
    if old_record:
        unmark(tmp_path)
    run = record(tmp_path)
    assert run["status"] == "success"
    assert marks(run)["x"] == marks(run)["x2"] == marks(run)["qa.one"] == DONE
    for lang in ("en", "ko"):
        i18n.display(result, "run", lang)
        lines = capsys.readouterr().out.splitlines()
        said = i18n.strings(lang)["stepAlreadyDone"]
        for key in ("x ", "x2 ", "qa.one "):
            assert any(line.startswith(key) and said in line for line in lines), lines


def test_a_run_with_no_new_files_calls_what_it_left_out_done(tmp_path):
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "daily.yaml").write_text(
        "collect: {x: {path: a.csv, only_new: true}}\nserve:\n" + ONE
    )
    jobs.run(tmp_path, tmp_path / "daily.yaml")
    jobs.run(tmp_path, tmp_path / "daily.yaml")
    assert marks(record(tmp_path))["x"] == DONE


def test_a_failed_run_calls_a_branch_with_no_new_files_done(tmp_path):
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "b.csv").write_text("id\n1\n")
    job = STAGES.replace("x: a.csv", "x: {path: a.csv, only_new: true}")
    (tmp_path / "daily.yaml").write_text(job.replace("min_rows: 2", "min_rows: 1"))
    jobs.run(tmp_path, tmp_path / "daily.yaml")
    (tmp_path / "b.csv").write_text("id\n")
    with pytest.raises(ValueError):
        jobs.run(tmp_path, tmp_path / "daily.yaml")
    run = record(tmp_path)
    assert run["status"] != "success"
    assert marks(run)["x"] == marks(run)["x2"] == DONE, marks(run)


# Stopped or killed while the first table is being loaded.
CUT = """
import os,sys
from pathlib import Path
from icebrewer import engine,jobs
def cut(*args):
    if sys.argv[2]=="killed":
        os._exit(9)
    raise KeyboardInterrupt
engine.integrity.account=cut
root=Path(sys.argv[1])
jobs.run(root,root/"daily.yaml",resume=sys.argv[3]=="resume",parallel=1)
"""


def cut_a_run(root, how, resume=""):
    proc = subprocess.run(
        [sys.executable, "-c", CUT, str(root), how, resume],
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode, proc.stderr
    return record(root)


@pytest.mark.parametrize("how", ["stopped", "killed"])
def test_a_cut_run_does_not_call_an_unreached_step_done(tmp_path, how):
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "b.csv").write_text("id\n1\n")
    (tmp_path / "daily.yaml").write_text(STAGES)
    seen = marks(cut_a_run(tmp_path, how)).values()
    assert DONE not in seen and ("skipped", None) in seen, seen


@pytest.mark.parametrize("how", ["stopped", "killed"])
def test_a_resumed_run_which_is_cut_tells_done_from_unreached(tmp_path, how):
    fail_one_of_two(tmp_path)
    run = cut_a_run(tmp_path, how, "resume")
    assert run["status"] == "partial" and run["interrupted"]
    seen = marks(run)
    assert seen["x"] == seen["x2"] == seen["qa.one"] == DONE
    assert seen["qa.two"][1] is None, seen


@pytest.mark.parametrize("killed", [False, True])
def test_a_stop_after_the_last_table_says_it_was_interrupted(tmp_path, killed):
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "daily.yaml").write_text("collect: {x: a.csv}\nserve:\n" + ONE)
    stop = "os._exit(9)" if killed else "raise KeyboardInterrupt"
    code = f"""
import os,sys
from pathlib import Path
from icebrewer import jobs,resume
prune = resume.Journal.prune
def stop(*args, **kwargs):
    resume.Journal.prune = prune
    {stop}
resume.Journal.prune = stop
root = Path(sys.argv[1])
jobs.run(root, root / "daily.yaml")
"""
    proc = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)], capture_output=True, timeout=60
    )
    assert proc.returncode, proc.stderr
    run = record(tmp_path)
    assert run["status"] == "partial" and run["interrupted"], run
    assert run["tables_loaded"] == run["tables_total"] == 1
    assert not reasons(run) and run["resume"]["available"], run["resume"]
    jobs.run(tmp_path, tmp_path / "daily.yaml", resume=True)
    assert record(tmp_path)["status"] == "success"
    assert not record(tmp_path)["interrupted"]


@pytest.mark.parametrize("old_record", [False, True])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_editor_shows_a_resumed_run_as_done(tmp_path, browser, lang, old_record):
    fail_one_of_two(tmp_path)
    jobs.run(tmp_path, tmp_path / "daily.yaml", resume=True)
    if old_record:
        unmark(tmp_path)
    words = i18n.strings(lang)
    with menus.editor(tmp_path, browser, lang) as page:
        page.goto(page.url.split("?")[0] + "?file=daily.yaml")
        page.wait_for_load_state("networkidle")
        page.locator(".n.already").first.wait_for()
        assert page.locator(".n.skipped").count() == 0
        assert words["notStarted"] not in page.locator("body").inner_text()
        command(page, "#more", "logs")
        line = page.locator("#logbody button").first
        line.wait_for()
        assert words["notStarted"] not in line.inner_text()
        line.click()
        page.locator("#logbody table").wait_for()
        shown = page.locator("#logbody").inner_text()
        assert words["stepAlreadyDone"] in shown
        assert words["notStarted"] not in shown


def test_the_job_list_says_a_late_stop_interrupted_the_run(tmp_path, browser):
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text("collect: {x: a.csv}\nserve:\n" + ONE)
    late = """
from icebrewer import jobs,resume
from pathlib import Path
prune = resume.Journal.prune
def stop(*args, **kwargs):
    resume.Journal.prune = prune
    raise KeyboardInterrupt
resume.Journal.prune = stop
try:
    jobs.run(Path.cwd(), Path.cwd() / "orders.yaml")
except KeyboardInterrupt:
    pass
"""
    with menus.editor(tmp_path, browser, "en", late) as page:
        page.goto(page.url.split("?")[0].removesuffix("jobs") + "jobs")
        said = i18n.strings("en")["interruptedReason"]
        page.get_by_text(said).first.wait_for()
        words = page.locator("body").inner_text()
        assert i18n.strings("en")["listReasonStepFailed"] not in words


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_command_line_calls_an_unreached_step_not_started(tmp_path, capsys, lang):
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "b.csv").write_text("id\n1\n")
    (tmp_path / "daily.yaml").write_text(STAGES)
    run = cut_a_run(tmp_path, "stopped")
    i18n.display(jobs.logs(tmp_path, "daily", run["run_id"]), "logs", lang)
    out = capsys.readouterr().out
    words = i18n.strings(lang)
    assert words["notStarted"] in out and words["skipped"] not in out, out


# A killed process cannot write its finished report. History then holds what
# the last progress record said.
KILL = """
import os,signal,sys
from icebrewer import cli,memory,resume
root,when=sys.argv[1],sys.argv[2]
def kill():
    os.kill(os.getpid(),signal.SIGKILL)
if when=="end":
    resume.Journal.prune=lambda self:kill()
else:
    publish=memory.publish
    def after(target,commit):
        publish(target,commit)
        if target==when:
            kill()
    memory.publish=after
sys.argv=["icebrewer","--root",root,"run",root+"/daily.yaml","--parallel","1"]
cli.main()
"""

EVERY_KIND = """
collect:
  x: {path: in/*.csv, only_new: true}
  kept: {path: a.csv, save_raw: raw.kept}
transform:
  both: {union: [x, kept]}
serve:
  qa.appended:
    from: both
    mode: append
    check: {min_rows: 1}
  qa.merged:
    from: kept
    mode: upsert
    key: id
"""


def killed_project(root):
    (root / "in").mkdir(parents=True)
    (root / "in/1.csv").write_text("id\n1\n2\n")
    (root / "a.csv").write_text("id\n3\n")
    (root / "daily.yaml").write_text(EVERY_KIND)


def kill_a_run(root, when):
    proc = subprocess.run(
        [sys.executable, "-c", KILL, str(root), when],
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == -signal.SIGKILL, proc.stderr
    listed = jobs.logs(root, "daily", latest=True)[0]
    return jobs.logs(root, "daily", listed["run_id"])


def lasting(steps):
    """Step records without what differs from one run to the next."""
    passing = ("title", "duration", "started", "finished", "snapshot")
    found = {}
    for k, s in steps.items():
        found[k] = {
            f: v for f, v in s.items() if f not in passing and v not in (None, {})
        }
        # The settings are told apart by the project folder, too.
        found[k].get("source_schema", {}).pop("settings", None)
    return found


def test_a_killed_run_keeps_what_its_finished_steps_said(tmp_path):
    for name in ("whole", "killed"):
        killed_project(tmp_path / name)
    whole = tmp_path / "whole"
    jobs.run(whole, whole / "daily.yaml", parallel=1)
    expected = jobs.logs(whole, "daily", latest=True)[0]
    run = kill_a_run(tmp_path / "killed", "end")
    assert run["status"] == "partial"
    assert lasting(run["steps"]) == lasting(expected["steps"])
    assert run["steps"]["publish"]["committed"] == 3
    assert run["steps"]["publish_2"]["committed"] == 1
    assert run["steps"]["kept"]["snapshot"]


@pytest.mark.parametrize("table", ["qa.appended", "qa.merged", "raw.kept"])
def test_history_holds_the_rows_of_a_table_loaded_before_a_kill(tmp_path, table):
    killed_project(tmp_path)
    run = kill_a_run(tmp_path, table)
    steps = {s.get("table"): s for s in run["steps"].values()}
    if table == "raw.kept":
        # Not loaded as a target, so nothing is claimed about the raw table.
        assert "raw_status" not in run["steps"]["kept"]
    else:
        assert steps[table]["committed"] == {"qa.appended": 3, "qa.merged": 1}[table]
        assert steps[table]["lineage"]
        assert steps[table]["added"] == steps[table]["committed"]
    for lang in ("en", "ko"):
        i18n.display(run, "logs", lang)


def test_a_record_which_names_a_raw_table_without_a_count_is_readable(capsys):
    step = dict(raw="raw.kept", raw_status="rawSaved", status="failed")
    i18n.display({"run_id": "1", "steps": {"kept": step}}, "logs", "en")
    assert "raw.kept" in capsys.readouterr().out
