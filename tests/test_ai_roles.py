"""What the AI does for a person is never more than the person may do by hand,
and what it keeps of a request stays with who may ask it."""

import json
import os
import subprocess
import time

import pytest
from ai_fake import Fake
from test_ai_job import ANSWER, ORDERS, create
from test_signin import PASSWORD, serving, signed_in

from icebrewer import accounts, ai_history, jobs, own_files

SENTENCE = "Sales by day, with the words zebra-lantern"
HISTORY = ".icebrewer/ai_talk.json"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    fake = Fake()
    fake.say(ANSWER)
    root = tmp_path_factory.mktemp("ai_roles")
    (root / "orders.csv").write_text(ORDERS)
    with serving(
        root,
        "--url",
        "http://127.0.0.1:{port}",
        ICEBREWER_ADMIN_PASSWORD=PASSWORD,
        ICEBREWER_AI_URL=fake.url,
        ICEBREWER_AI_MODEL="m",
        # Its own line: it waits for no AI request of another test run.
        ICEBREWER_SHARED=os.environ["ICEBREWER_SHARED"],
    ) as found:
        found.fake = fake
        found.asks = signed_in(root, "asks", ["ai.use"])
        found.looks = signed_in(root, "looks", "viewer")
        yield found
    fake.stop()


@pytest.fixture(scope="module")
def draft(server):
    """One request of the own role, waited for."""
    status, found = server.post("/ai_job_start", create(SENTENCE), server.asks)
    assert status == 200 and found.get("id"), found
    end = time.monotonic() + 120
    ident = found["id"]
    while found["state"] == "waiting":
        assert time.monotonic() < end, found
        time.sleep(0.1)
        _, found = server.post("/ai_job_poll", {"id": ident}, server.asks)
    assert found["state"] == "ready", found
    return found


def rows(server, name):
    found = accounts.Store(server.root).audit_list(days=1, limit=1000)["rows"]
    return [row for row in found if row["name"] == name]


def test_the_record_says_who_asked_for_which_job_and_not_what(server, draft):
    (asked,) = [r for r in rows(server, "asks") if r["action"] == "ai_job_start"]
    assert (asked["job"], asked["kind"]) == ("daily.yaml", "ai")
    assert "zebra" not in json.dumps(rows(server, "asks"))


def test_an_answer_gives_no_more_than_the_person_has(server, draft):
    token = server.asks
    for path, body in (
        ("/run", {"filename": "daily.yaml", "steps": {}}),
        ("/start", {"job": "daily"}),
        ("/python", {"op": "try"}),
        ("/python", {"op": "save"}),
        ("/connections", {"action": "add"}),
        ("/ai_models", {}),
    ):
        status, _ = server.post(path, body, token)
        assert status == 403, (path, body)


def test_the_kept_requests_are_for_who_may_ask(server, draft):
    body = {"job": {"filename": "daily.yaml", "fresh": True}}
    status, found = server.post("/ai_job_history", body, server.asks)
    assert status == 200 and found["items"][0]["request"] == SENTENCE, found
    for path in ("/ai_job_history", "/ai_job_examples"):
        assert server.post(path, body, server.looks)[0] == 403, path
    assert not [r for r in rows(server, "asks") if r["action"] == "ai_job_history"]


@pytest.mark.parametrize(
    "path, body",
    [
        ("/outline", {"path": HISTORY}),
        ("/header", {"path": HISTORY}),
        ("/read-parts", {"path": HISTORY}),
        ("/part-files", {"path": HISTORY}),
        ("/browse", {"path": ".icebrewer"}),
        ("/dated_file", {"path": HISTORY}),
        ("/export", {"table": HISTORY, "snapshot": "1", "format": "csv"}),
        ("/ai_job_start", create("x", HISTORY)),
    ],
)
def test_the_kept_requests_are_read_by_no_other_road(server, draft, path, body):
    admin = signed_in(server.root, f"reads {path[1:]}", "admin")
    _, _, data = server.ask("POST", path, body, admin)
    assert b"zebra" not in data


def test_the_kept_requests_are_one_of_the_files_which_are_no_data(server, draft):
    path = server.root / HISTORY
    assert "zebra" in path.read_text(encoding="utf-8")
    assert own_files.own(path, server.root)
    # A project with accounts: every road which opens a named file asks here.
    with pytest.raises(ValueError):
        own_files.refuse(path, server.root)


def test_the_kept_requests_never_go_into_git(server, draft):
    admin = signed_in(server.root, "keeps", "admin")
    server.post("/changes_settings", {"mode": "auto"}, admin)
    (server.root / "kept.yaml").write_text(
        "collect:\n  orders: orders.csv\nserve:\n  shop.kept: {from: orders, mode: overwrite}\n"
    )
    server.post("/changes_record", {"ids": ["kept.yaml"]}, admin)
    subprocess.run(["git", "add", "-A"], cwd=server.root, check=True)
    held = subprocess.run(
        ["git", "ls-files"], cwd=server.root, check=True, capture_output=True, text=True
    ).stdout
    assert "orders.csv" in held and ".icebrewer" not in held


DAILY = {"job": {"filename": "daily.yaml", "fresh": True}}
UNSAVED = {}  # A job which is not saved: one list for all of them.


def kept(server, token, body=DAILY, **more):
    status, found = server.post("/ai_job_history", body | more, token)
    assert status == 200, found
    return [item["request"] for item in found["items"]]


def test_the_kept_requests_of_others_are_not_shown_or_cleared(server, draft):
    other = signed_in(server.root, "other", ["ai.use"])
    admin = signed_in(server.root, "boss", "admin")
    mine = accounts.Store(server.root).session(server.asks).id
    ai_history.add(server.root, "", request="unsaved", mode="create", model="m",
                   state="ready", reason={}, owner=mine)
    for token in (other, admin):
        assert kept(server, token) == []
        assert kept(server, token, clear=True) == []
        assert kept(server, token, UNSAVED, clear=True) == []
    assert kept(server, server.asks) == [SENTENCE]
    assert kept(server, server.asks, UNSAVED) == ["unsaved"]


def test_an_entry_from_before_accounts_is_for_an_administrator(tmp_path):
    def add(job, request, owner=None):
        ai_history.add(tmp_path, job, request=request, mode="create", model="m",
                       state="ready", reason={}, owner=owner)

    def seen(person, job=""):
        return [i["request"] for i in ai_history.items(tmp_path, job, "en", person)]

    one = accounts.Person("1", "one", (), None, frozenset(), False, False, False, False)
    two = accounts.Person("2", "two", (), None, frozenset(), False, False, False, False)
    boss = accounts.Person("3", "boss", (), None, frozenset(), True, False, False, False)
    add("", "old")
    add("", "of two", "2")
    for i in range(12):
        add("", f"of one {i}", "1")
    # Ten for each person: those of one push out nobody else's.
    assert seen(one) == [f"of one {i}" for i in range(11, 1, -1)]
    assert seen(two) == ["of two"]
    assert seen(boss) == ["old"]
    assert len(seen(None)) == 10  # Without sign-in nothing changes.
    ai_history.clear(tmp_path, "", two)
    assert (seen(two), len(seen(one)), seen(boss)) == ([], 10, ["old"])
    ai_history.clear(tmp_path, "", boss)
    assert (seen(boss), len(seen(one))) == ([], 10)
    ai_history.forget(tmp_path, "")
    assert seen(None) == []


def test_deleting_a_job_takes_the_requests_of_everybody_with_it(tmp_path):
    (tmp_path / "orders.csv").write_text(ORDERS)
    (tmp_path / "gone.yaml").write_text(
        "collect:\n  orders: orders.csv\nserve:\n  shop.gone: {from: orders, mode: overwrite}\n"
    )
    jobs.apply(tmp_path, tmp_path / "gone.yaml")
    for job, owner in (("gone.yaml", "1"), ("gone.yaml", "2"), ("gone.yaml", None), ("stays.yaml", "1")):
        ai_history.add(tmp_path, job, request="r", mode="create", model="m",
                       state="ready", reason={}, owner=owner)
    jobs.delete(tmp_path, "gone")
    assert ai_history.items(tmp_path, "gone.yaml", "en") == []
    assert len(ai_history.items(tmp_path, "stays.yaml", "en")) == 1


def test_clearing_them_is_recorded_as_ai_and_is_no_change_of_the_job(server, draft):
    assert kept(server, server.asks, clear=False) == [SENTENCE]
    assert not [r for r in rows(server, "asks") if r["action"] == "ai_job_history"]
    assert kept(server, server.asks, clear=True) == []
    (row,) = [r for r in rows(server, "asks") if r["action"] == "ai_job_history"]
    assert (row["kind"], row["job"], row["detail"]) == ("ai", "daily.yaml", None)


def test_a_run_which_writes_the_job_file_is_a_change_of_the_job(server):
    """The editor's Run, also after Apply of an AI draft, saves what it runs."""
    text = "collect:\n  orders: orders.csv\nserve:\n  shop.ran: {from: orders, mode: overwrite}\n"
    (server.root / "ran.yaml").write_text(text)
    token = signed_in(server.root, "runs", "admin")
    job = {"filename": "ran.yaml"}

    def run(change):
        status, opened = server.post("/open", {"job": job}, token)
        assert status == 200, opened
        steps = opened["steps"]
        change(steps)
        status, found = server.post(
            "/run", {"job": job, "revision": opened["revision"], "steps": steps}, token
        )
        assert status == 200 and not found.get("error"), found
        return [(r["action"], r["kind"]) for r in rows(server, "runs") if r["kind"] != "signin"]

    assert run(lambda steps: None) == [("run", "run")]
    assert (server.root / "ran.yaml").read_text() == text

    def rename(steps):
        (load,) = [s for s in steps.values() if s["type"] == "load"]
        load["table"] = "shop.ran_again"

    assert ("save", "change") in run(rename)
    assert "shop.ran_again" in (server.root / "ran.yaml").read_text()
    # The record names the file here, the schedule the job.
    owner = accounts.Store(server.root).session(token).id
    assert accounts.Store(server.root).job_owners({"ran.yaml": "ran"})["ran"] == owner
    status, found = server.post("/users_schedules", {"id": owner}, token)
    assert status == 200, found
