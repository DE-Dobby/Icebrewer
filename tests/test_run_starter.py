"""Who the page of a run says began its newest attempt: the person who pressed,
the command line or the schedule, as noted where the attempt is made."""
# The fixtures are imported, so each test which asks for one "redefines" it.
# ruff: noqa: F811

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from uuid import uuid4

from icebrewer import jobs, project_files
from icebrewer.i18n import strings
from test_people_server import admin, server  # noqa: F401
from test_signin import environment, signed_in


def give(root, name, there=True):
    file = root / f"{name}.csv"
    file.write_text("a\n1\n") if there else file.unlink(missing_ok=True)


def register(root, name, after=None, more=""):
    file = root / f"{name}.yaml"
    head = f"after: [{after}]\n" if after else ""
    file.write_text(
        f"{head}{more}collect:\n  o: {name}.csv\n"
        f"serve:\n  sales.{name}: {{from: o, mode: overwrite}}\n"
    )
    give(root, name)
    item = dict(
        id=project_files.job_id(file),
        path=str(file.resolve()),
        version=file.read_text(),
    )
    jobs.register(root, item["id"], candidate=item, expected="missing")
    return item["id"]


def terminal(root, *args, ok=True):
    found = subprocess.run(
        [sys.executable, "-c", "from icebrewer.cli import main; main()"]
        + ["--root", str(root), *args],
        env=environment(root),
        capture_output=True,
        text=True,
    )
    assert (found.returncode == 0) == ok, found.stderr


def shown(server, admin, job, run_id, status, attempts=0):
    for _ in range(600):
        found = server.post("/history_run", {"job": job, "run_id": run_id}, admin)[1]
        if (
            found.get("status") == status
            and len(found.get("attempts") or []) >= attempts
            and not found.get("going")
        ):
            return found
        time.sleep(0.1)
    raise AssertionError(found)


def start(server, job, token):
    run_id = uuid4().hex
    revision = jobs.applied(jobs.lookup(server.root, job))
    body = {"job": job, "run_id": run_id, "detach": True, "revision": revision}
    assert server.post("/start", body, token)[0] == 200
    return run_id


def night(server, admin, run_id):
    for _ in range(600):
        found = server.post("/night", {"run_id": run_id}, admin)[1].get("night")
        if found and not found["running"]:
            return
        time.sleep(0.1)
    raise AssertionError(found)


def test_a_resume_on_the_command_line_is_the_command_lines(server, admin):
    ed = signed_in(server.root, "h_ed", "editor")
    job = register(server.root, "cli_resume")
    give(server.root, "cli_resume", False)
    run_id = start(server, job, ed)
    assert shown(server, admin, job, run_id, "failed")["by"] == {"name": "h_ed"}
    give(server.root, "cli_resume")
    terminal(server.root, "run", job, "--resume")
    found = shown(server, admin, job, run_id, "success", 1)
    assert found["by"] == {"cli": True}
    # What history tells anybody names nobody.
    assert "began" not in json.dumps(found)


def test_a_late_press_of_resume_neither_names_nor_fails(server, admin):
    ed = signed_in(server.root, "s_ed", "editor")
    late = signed_in(server.root, "s_late", "editor")
    job = register(server.root, "stale")
    give(server.root, "stale", False)
    run_id = start(server, job, ed)
    shown(server, admin, job, run_id, "failed")
    give(server.root, "stale")
    asked = {"job": job, "run_id": run_id}
    server.post("/resume_run", asked, ed)
    shown(server, admin, job, run_id, "success", 1)
    server.post("/resume_run", asked, late)
    for _ in range(100):
        if server.post("/history_run", asked, admin)[1].get("refused"):
            break
        time.sleep(0.1)
    assert shown(server, admin, job, run_id, "success")["by"] == {"name": "s_ed"}
    rows = server.post("/audit_list", {}, admin)[1]["rows"]
    mine = [r["action"] for r in rows if r["name"] == "s_late"]
    assert "run_failed" not in mine, mine


def test_a_job_which_follows_names_who_resumed_the_chain(server, admin):
    ed = signed_in(server.root, "c_ed", "editor")
    two = signed_in(server.root, "c_two", "editor")
    parent = register(server.root, "chain_p")
    child = register(server.root, "chain_c", after=parent)
    give(server.root, "chain_p", False)
    run_id = server.post("/run_all", {}, ed)[1]["run_id"]
    night(server, admin, run_id)
    give(server.root, "chain_p")
    server.post("/resume_run", {"job": parent, "run_id": run_id}, two)
    found = shown(server, admin, child, run_id, "success", 1)
    assert found["by"] == {"name": "c_two"}


def test_resume_all_renames_only_what_it_runs(server, admin):
    ed = signed_in(server.root, "a_ed", "editor")
    two = signed_in(server.root, "a_two", "editor")
    one = register(server.root, "all_one")
    other = register(server.root, "all_other")
    give(server.root, "all_one", False), give(server.root, "all_other", False)
    run_id = server.post("/run_all", {}, ed)[1]["run_id"]
    night(server, admin, run_id)
    give(server.root, "all_one"), give(server.root, "all_other")
    server.post("/resume_run", {"job": one, "run_id": run_id}, ed)
    shown(server, admin, one, run_id, "success", 1)
    server.post("/resume_all", {"run_id": run_id}, two)
    night(server, admin, run_id)
    assert shown(server, admin, other, run_id, "success", 1)["by"] == {"name": "a_two"}
    assert shown(server, admin, one, run_id, "success", 1)["by"] == {"name": "a_ed"}


def test_each_day_of_a_range_names_who_asked_for_it(server, admin):
    ed = signed_in(server.root, "r_ed", "editor")
    job = register(server.root, "ranged", more="run_date: {days_ago: 1, timezone: UTC}\n")
    body = {
        "job": job,
        "from": "2026-01-01",
        "to": "2026-01-02",
        "revision": jobs.applied(jobs.lookup(server.root, job)),
    }
    status, said = server.post("/range_start", body, ed)
    assert status == 200 and not said.get("error"), said
    for _ in range(600):
        with jobs.database(server.root) as db:
            rows = db.execute(
                "SELECT run_id FROM runs WHERE job=? AND status='success'", (job,)
            ).fetchall()
        if len(rows) == 2:
            break
        time.sleep(0.1)
    for row in rows:
        found = shown(server, admin, job, row["run_id"], "success")
        assert found["by"] == {"name": "r_ed"}


def test_the_schedule_the_command_line_and_runs_of_before(tmp_path):
    job = register(tmp_path, "plain")
    give(tmp_path, "plain", False)
    due = datetime.now(timezone.utc)
    run_id = uuid4().hex

    def failing(**options):
        try:
            jobs.run(tmp_path, job, run_id, **options)
        except ValueError:
            return
        raise AssertionError("ran")

    failing(scheduled=due, now=due)
    assert jobs.began(tmp_path, job, run_id) == dict(by="schedule")
    give(tmp_path, "plain")
    # The scheduler tries the same run again.
    jobs.run(tmp_path, job, run_id, resume=True, scheduled=due, now=due)
    assert jobs.began(tmp_path, job, run_id) == dict(by="schedule")

    give(tmp_path, "plain", False)
    run_id = uuid4().hex
    failing(scheduled=due, now=due)
    give(tmp_path, "plain")
    jobs.run(tmp_path, job, run_id, resume=True)
    assert jobs.began(tmp_path, job, run_id) == dict(by="cli")
    # A run of before has no note, and nothing is guessed for it.
    with jobs.database(tmp_path) as db, db:
        db.execute(
            "UPDATE runs SET sources=json_remove(sources, '$.\"icebrewer:resume\".began')"
        )
    assert jobs.began(tmp_path, job, run_id) is None


def test_the_command_line_says_the_words_which_yaml_takes():
    for lang in ("en", "ko"):
        said = strings(lang)
        assert "(upsert)" in said["scheduleAppend"]
        assert "(replace_date)" in said["scheduleAppend"]
        assert "(overwrite)" in said["newFilesSplit"]
