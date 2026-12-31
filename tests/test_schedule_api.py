"""The calls of the pages about the schedule, over HTTP, with a computer which
only notes what it is told."""
# ruff: noqa: F811  (fixtures of another test file)

import json
from http.client import HTTPConnection
from threading import Thread

import pytest

from icebrewer import schedule_file, schedule_install, schedule_state, server

from test_schedule_install import Fake
from test_schedule_tick import add, blocks, root, state, tick  # noqa: F401

FILE = 'timezone: UTC\n# mine\njobs:\n  blocks: {every: "5m"}\n'


@pytest.fixture
def computer(tmp_path, monkeypatch):
    fake = Fake(tmp_path / "home", "linux")
    monkeypatch.setattr(
        schedule_install.System, "here", classmethod(lambda cls: fake.system)
    )
    return fake


def pages(monkeypatch, root, use):
    """Run ``use(post)`` against a server of the project."""

    def once(http):
        host = f"127.0.0.1:{http.server_port}"

        def post(route, body=None, lang="en", origin=None):
            thread = Thread(target=http.handle_request)
            thread.start()
            client = HTTPConnection(*http.server_address, timeout=60)
            try:
                client.request(
                    "POST",
                    route,
                    json.dumps(body or {}),
                    {
                        "Origin": origin or "http://" + host,
                        "Host": host,
                        "Content-Type": "application/json",
                        "X-Icebrewer-Lang": lang,
                    },
                )
                answer = client.getresponse()
                data = answer.read()
                return json.loads(data) if answer.status == 200 else answer.status
            finally:
                client.close()
                thread.join()

        use(post)

    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", once)
    server.serve(None, 0, root)


def test_list_and_pause(blocks, computer, monkeypatch):
    tick(blocks, 1)

    def use(post):
        found = post("/schedule_list")
        (line,) = found["entries"]
        assert line["tables"] == ["s.first", "s.second"]
        assert len(line["next_times"]) == 3 and line["last"]["status"] == "success"
        assert line["last"]["duration"] is not None and not found["care"]["on"]
        paused = post("/schedule_pause", {"job": "blocks"}, lang="ko")
        assert paused["entries"][0]["state"] == "paused"
        assert "blocks" in paused["paused"]
        assert not post("/schedule_resume", {"job": "blocks"})["paused"]
        assert "Unknown job" in post("/schedule_pause", {"job": "none"})["error"]
        every = post("/schedule_pause", {"every": True})
        assert sorted(every["paused"]) == ["blocks"]
        assert not post("/schedule_resume", {"every": True})["paused"]

    pages(monkeypatch, blocks, use)


def test_another_origin_changes_nothing(blocks, computer, monkeypatch):
    before = schedule_file.read(blocks)

    def use(post):
        for route, body in (
            ("/schedule_save", {"revision": "x", "text": ""}),
            ("/schedule_on", {}),
            ("/schedule_off", {}),
            ("/schedule_pause", {"job": "blocks"}),
        ):
            assert post(route, body, origin="http://elsewhere.invalid") == 403

    pages(monkeypatch, blocks, use)
    assert schedule_file.read(blocks) == before
    assert not computer.told and not state(blocks).get("paused")


def test_save_keeps_what_the_form_does_not_show(blocks, computer, monkeypatch):
    schedule_file.path(blocks).write_text(FILE)

    def use(post):
        shown = post("/schedule_file")
        assert shown["text"] == FILE and shown["problems"] == []
        change = {
            "revision": shown["revision"],
            "changes": {"maintain": {"daily": "04:00", "keep_days": 7}},
        }
        saved = post("/schedule_save", change)
        assert saved["saved"] and "# mine" in saved["text"]
        assert schedule_file.parse(saved["text"]).keep_days == 7
        # The revision of before is refused: someone else wrote since.
        assert post("/schedule_save", change)["conflict"]
        removed = post(
            "/schedule_save",
            {"revision": saved["revision"], "changes": {"blocks": None}},
        )
        assert removed["saved"] and "blocks" not in removed["text"]

    pages(monkeypatch, blocks, use)


def test_problems_name_their_lines(blocks, computer, monkeypatch):
    before = schedule_file.read(blocks)

    def use(post):
        text = (
            "timezone: UTC\nwhen: 1\njobs:\n  blocks: {every: 5s}\n"
            '  other: {daily: "25:00"}\n'
        )
        revision = post("/schedule_file")["revision"]
        found = post("/schedule_save", {"revision": revision, "text": text})
        assert not found["saved"]
        assert [p["line"] for p in found["problems"]] == [2, 4, 5]
        broken = post("/schedule_check", {"text": "jobs:\n  a: {every: 5m\n"})
        assert broken["problems"][0]["line"] >= 2
        unknown = post(
            "/schedule_check", {"text": "jobs:\n  gone: {every: 5m}\n"}
        )
        assert unknown["problems"] == []
        assert (unknown["notes"][0]["line"], unknown["notes"][0]["job"]) == (2, "gone")

    pages(monkeypatch, blocks, use)
    assert schedule_file.read(blocks) == before


def test_on_takes_only_the_entry_which_was_shown(blocks, computer, monkeypatch):
    def use(post):
        shown = post("/schedule_entry")
        assert shown["kind"] == "crontab" and "schedule tick" in shown["text"]
        assert post("/schedule_on", {"shown": "0" * 64})["conflict"]
        assert computer.table is None and schedule_state.switch(blocks) is None
        assert post("/schedule_on", {"shown": shown["shown"]})["on"]
        assert shown["text"] in computer.table
        assert post("/schedule_list")["switched"]
        assert post("/schedule_off")["on"] is False
        assert "icebrewer" not in computer.table

    pages(monkeypatch, blocks, use)


def test_job_panel_and_airflow(blocks, computer, monkeypatch):
    add(
        blocks,
        "orders",
        "collect:\n  b: {path: 'in/*.csv'}\n"
        "serve:\n  s.orders: {from: b, mode: append}\n",
    )

    def use(post):
        job = post("/schedule_job", {"job": "orders", "timing": {"daily": "03:00"}, "timezone": "UTC"})
        (refused,) = job["refused"]
        assert refused["cures"] == ["upsert", "only_new", "replace_date"]
        assert job["entry"] is None and len(job["next_times"]) == 3
        often = post("/schedule_job", {"job": "blocks", "timing": {"every": "5m"}})
        assert often["often"] and not often["care"] and not often["refused"]
        assert post("/schedule_next", {"timing": {"every": "5s"}})["problem"]
        dag = post("/schedule_airflow", {"job": "blocks"})
        assert "with DAG(" in dag["text"] and dag["filename"].endswith("_blocks.py")
        assert not dag["empty"]
        # A file with no job in it is not one to save.
        (blocks / "icebrewer-schedule.yaml").write_text(
            'timezone: UTC\njobs:\n  orders: {daily: "03:00"}\n'
        )
        assert post("/schedule_airflow", {"job": "orders"})["empty"]

    pages(monkeypatch, blocks, use)


def test_list_says_failures_in_a_row_and_a_check_shortly(blocks, computer, monkeypatch):
    tick(blocks, 1)
    with schedule_state.edit(blocks) as data:
        data["failures"] = {"blocks": 3}
        data["entries"]["job.blocks"]["last"].update(
            id="gone", status="failed", error="blocks: unique failed: order_id"
        )

    def use(post):
        (line,) = post("/schedule_list", lang="ko")["entries"]
        assert line["failures"] == 3 and line["at_round"] == {}
        assert line["last"]["error"] == "중복 없음 order_id 검사"
        (line,) = post("/schedule_list")["entries"]
        assert line["last"]["error"] == "Unique check on order_id"

    pages(monkeypatch, blocks, use)


def test_a_catch_up_is_said_with_its_round_and_how_far_it_read():
    from icebrewer.schedule_api import _read_to

    rounds = [
        {"round": 13, "state": "saved", "label": "871,399"},
        {"round": 14, "state": "running"},
    ]
    assert _read_to({"a": {}, "b": {"rounds": rounds}}) == {"round": 14, "label": "871,399"}
    assert _read_to({"a": {}}) == {}
