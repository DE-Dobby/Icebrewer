"""Data sent to an AI server has a kind of its own in the record."""

import json
import time

import pytest

from icebrewer import accounts, signin


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.delenv("ICEBREWER_AI_URL", raising=False)
    found = signin.SignIn(tmp_path, signin.settings(url="https://a.example"))
    found.store.first_admin("plainly-fake-pass-1", False)
    path = tmp_path / ".icebrewer" / "connections.json"
    path.write_text(json.dumps(dict(
        catalog="default",
        ai="office",
        items={
            "office": dict(kind="ai", endpoint="https://ai.example.test/v1", model="m"),
            "other": dict(kind="ai", endpoint="https://ai2.example.test/v1", model="m"),
        },
    )))
    return found


def rows(server, **query):
    return server.store.audit_list(days=1, **query)["rows"]


def kept(server, operation, body, result):
    server.keep("admin", operation, body, result)
    return rows(server)[0]


ASKED = dict(job=dict(filename="daily.yaml"), mode="create", request="zebra words")
ANSWER = dict(id="1", question="zebra words", pieces=[dict(text="p")],
              job="daily", table="help.documents")


def test_a_request_to_the_ai_is_its_own_kind_and_names_the_connection(server):
    row = kept(server, "ai_job_start", ASKED, dict(id="j"))
    assert (row["kind"], row["job"], row["detail"]) == ("ai", "daily.yaml", "office")
    row = kept(server, "ai_job_start", ASKED | dict(connection="Other"), dict(id="j"))
    assert row["detail"] == "other"
    row = kept(server, "answer", ANSWER, dict(answer="a"))
    assert (row["kind"], row["job"], row["table"], row["detail"]) == (
        "ai", "daily", "help.documents", "office")
    assert "zebra" not in json.dumps(rows(server)) and "example.test" not in json.dumps(rows(server))


def test_the_ai_of_the_server_settings_is_told_apart(server, monkeypatch):
    monkeypatch.setenv("ICEBREWER_AI_URL", "https://env.example.test/v1")
    row = kept(server, "ai_job_start", ASKED, dict(id="j"))
    assert row["detail"] == "$ICEBREWER_AI_URL"
    row = kept(server, "ai_job_start", ASKED | dict(connection="other"), dict(id="j"))
    assert row["detail"] == "other"


def test_a_failed_request_names_nothing_and_no_pieces_send_nothing(server):
    row = kept(server, "answer", ANSWER, dict(error="no"))
    assert (row["kind"], row["detail"]) == ("fail", None)
    before = len(rows(server))
    server.keep("admin", "answer", ANSWER | dict(pieces=[]), dict(answer=None))
    assert len(rows(server)) == before


def test_entries_kept_as_downloads_before_are_read_as_ai(server):
    for action in ("ai_job_start", "answer", "export"):
        server.store.record("admin", action, "download", job="daily.yaml")
    assert [r["kind"] for r in rows(server, kind="ai")] == ["ai", "ai"]
    assert [r["action"] for r in rows(server, kind="download")] == ["export"]
    found = server.store.audit_people(days=1)
    assert (found["total"]["ai"], found["total"]["download"]) == (2, 1)
    assert found["people"][0]["counts"]["ai"] == 2


def test_only_a_change_of_the_job_or_its_schedule_says_whose_it_is(server):
    store = server.store
    store.record("admin", "save", "change", job="daily")
    for action in ("ai_job_apply", "ai_job_history", "range_stop", "care_start"):
        store.record("cli", action, "change", job="daily")
    assert store.job_owners() == {"daily": store.audit_list(days=1)["rows"][-1]["person"]}
    # What was kept as a change before is read as what it is.
    assert [r["action"] for r in rows(server, kind="ai")] == ["ai_job_history"]


def test_the_change_which_says_whose_a_job_is_outlives_the_record(server, monkeypatch):
    store = server.store
    store.record("admin", "save", "change", job="daily")
    store.record("cli", "ai_job_apply", "change", job="daily")
    later = time.time() + 400 * 86400
    monkeypatch.setattr(accounts.time, "time", lambda: later)
    store.record("cli", "export", "download")
    assert list(store.job_owners()) == ["daily"]


def test_a_save_under_the_name_of_the_file_is_one_of_the_job(server):
    store = server.store
    store.record("cli", "save", "change", job="daily")
    store.record("admin", "python:save", "change", job="sales.yaml")  # Its code.
    newest = store.audit_list(days=1)["rows"][0]["person"]
    assert store.job_owners({"sales.yaml": "daily"}) == {"daily": newest}
