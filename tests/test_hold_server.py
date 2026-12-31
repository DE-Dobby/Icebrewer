"""The addresses of a held run, with sign-in off and on."""

import json
import time

import pytest

from icebrewer import hold_api, jobs, memory
from test_hold import data, held, table, usual
from test_signin import PASSWORD, serving, signed_in


@pytest.fixture
def project(tmp_path):
    usual(tmp_path)
    data(tmp_path, paid=2, other=31)
    return tmp_path, held(tmp_path).run_id


def ended(root, rows):
    """Accept answers at once and loads in the background, as resume does."""
    until = time.monotonic() + 60
    while time.monotonic() < until:
        last = jobs.logs(root, "daily", latest=True)[0]
        if last["status"] == "success" and table(root) == rows:
            return
        time.sleep(0.2)
    raise AssertionError((last["status"], table(root)))


def changes(server, run_id, token=None):
    status, headers, found = server.ask(
        "GET", f"/api/run-changes?job=daily&run={run_id}", token=token
    )
    return status, json.loads(found)


def test_the_page_of_a_held_run_asks_and_accepts(project):
    root, run_id = project
    with serving(root) as server:
        status, found = changes(server, run_id)
        assert status == 200 and found["status"] == "held"
        assert found["stopped_at"] == "paid" and found["good"]["run"]
        assert changes(server, "nosuch") == (200, None)
        asked = dict(job="daily", run_id=run_id)
        status, rows = server.post("/held_rows", asked)
        assert status == 200, rows
        assert rows["total"] == 31 and rows["marked"] == ["status"]
        assert rows["tally"]["values"] == [["cancelled", 31]]
        assert len(rows["rows"]) == 5
        # A source which changed is not read and called what the run read.
        data(root, paid=3)
        assert server.post("/held_rows", asked)[1] == dict(step="paid", cannot="changed")
        data(root, paid=2, other=31)

        status, detail = server.post("/history_run", asked)
        assert status == 200 and detail["status"] == "held"
        assert detail["hold_rule"] == dict(on=True, below=0.1, adding=False)
        assert detail["held_said"].startswith("Held, nothing was loaded")
        status, detail = server.post("/accept_run", asked)
        assert status == 200 and "error" not in detail, detail
        ended(root, 2)


def test_the_rule_is_written_to_the_job(project):
    root, _ = project
    with serving(root) as server:
        status, said = server.post("/hold_setting", dict(job="daily", on=False))
        assert status == 200 and said["on"] is False and said["applies"] is False, said
        assert "hold: false" in (root / "daily.yaml").read_text()
        # The next run of the applied job follows it.
        jobs.run(root, "daily")
        assert table(root) == 2
        status, said = server.post(
            "/hold_setting", dict(job="daily", on=True, below=0.5)
        )
        assert status == 200 and said["below"] == 0.5 and said["applies"] is True
        status, said = server.post("/hold_setting", dict(job="daily", below=0.1))
        assert status == 200, said
        assert "hold" not in (root / "daily.yaml").read_text()
        status, said = server.post(
            "/hold_setting", dict(job="daily", on=True, below=2)
        )
        assert status == 200 and "hold:" in said["error"], said
        assert "hold" not in (root / "daily.yaml").read_text()


def test_who_may_see_and_accept(project):
    root, run_id = project
    asked = dict(job="daily", run_id=run_id)
    flags = "--url", "http://127.0.0.1:{port}"
    with serving(root, *flags, ICEBREWER_ADMIN_PASSWORD=PASSWORD) as server:
        viewer = signed_in(root, "p_viewer", "viewer")
        editor = signed_in(root, "p_editor", "editor")
        runner = signed_in(root, "p_runner", ["jobs.view", "jobs.run"])
        assert changes(server, run_id)[0] == 401
        assert changes(server, run_id, viewer)[0] == 200
        for path in ("/accept_run", "/held_rows", "/hold_setting"):
            assert server.post(path, asked, viewer)[0] == 403, path
        # Rows are shown to whoever may see them in the editor.
        assert server.post("/held_rows", asked, runner)[0] == 403
        assert server.post("/held_rows", asked, editor)[0] == 200
        assert table(root) == 30
        status, said = server.post("/accept_run", asked, runner)
        assert status == 200 and "error" not in said, said
        ended(root, 2)


def test_dropped_rows_are_read_within_the_memory_of_a_job(project, monkeypatch):
    root, run_id = project
    asked = dict(job="daily", run_id=run_id, tab="one")
    with monkeypatch.context() as patch:
        patch.setattr(memory, "aside", lambda root: 1)
        assert hold_api.held_rows(root, asked) == dict(step="paid", cannot="large")
    assert hold_api.held_rows(root, asked)["total"] == 31


def test_reading_the_dropped_rows_can_be_stopped(project, monkeypatch):
    root, run_id = project
    asked = dict(job="daily", run_id=run_id, tab="one")
    real = hold_api._read

    def press_stop(*args):
        monkeypatch.setattr(hold_api, "_read", real)
        assert hold_api.held_rows(root, dict(asked, stop=True))["cannot"] == "stopped"
        return real(*args)

    monkeypatch.setattr(hold_api, "_read", press_stop)
    assert hold_api.held_rows(root, asked) == dict(step="paid", cannot="stopped")
    assert hold_api.held_rows(root, asked)["total"] == 31
