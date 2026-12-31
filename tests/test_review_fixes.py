"""What the review of sign-in found, each proved on the road it was found on."""

import json
import sqlite3
import subprocess
import time

import pytest

from icebrewer import accounts, ai_sources, chosen, files, jobs, own_files
from icebrewer import project_files, python_step, signin
from test_auth_attack import person
from test_editor_late import project as job_project
from test_signin import PASSWORD, serving, signed_in


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project with accounts whose secrets lie in files of its own folder."""
    (tmp_path / ".icebrewer").mkdir()
    (tmp_path / ".icebrewer" / "access.db").write_bytes(b"")
    for name in ("admin-password.txt", "code.py", "job.yaml", "notes.txt"):
        text = "collect:\n  a: {path: x.csv}\n" if name == "job.yaml" else "plain-fake\n"
        (tmp_path / name).write_text(text)
    own_files.hide(
        tmp_path,
        [tmp_path / n for n in ("admin-password.txt", "code.py", "job.yaml")],
    )
    return tmp_path


@pytest.mark.parametrize("read", [chosen.outline, chosen.read_parts])
def test_the_part_chooser_reads_no_secret(project, read):
    with pytest.raises(ValueError, match="secrets of this server") as caught:
        read(project, "admin-password.txt")
    assert "plain-fake" not in str(caught.value)
    assert "plain-fake" in str(read(project, "notes.txt"))


def test_no_other_road_opens_one_either(project):
    with pytest.raises(ValueError, match="secrets of this server"):
        python_step.code_file(project, project, "code.py")
    assert not project_files.candidate(project, "job.yaml")
    with pytest.raises(ai_sources.Refused):
        ai_sources.within(project, project / "admin-password.txt")


def test_without_accounts_files_named_as_icebrewers_stay_data(tmp_path):
    for name in ("jan.csv", "icebrewer-export-feb.csv"):
        (tmp_path / name).write_text("v\n1\n")
    found = files.matches(tmp_path / "*.csv", tmp_path)
    assert [p.name for p in found] == ["icebrewer-export-feb.csv", "jan.csv"]
    assert files.matches(tmp_path / "icebrewer-export-feb.csv", tmp_path)
    (tmp_path / ".icebrewer").mkdir()
    (tmp_path / ".icebrewer" / "access.db").write_bytes(b"")
    with pytest.raises(ValueError, match="own files"):
        files.matches(tmp_path / "icebrewer-export-feb.csv", tmp_path)
    assert [p.name for p in files.matches(tmp_path / "*.csv", tmp_path)] == ["jan.csv"]


def test_a_folder_of_the_state_is_own_in_any_case_and_place(tmp_path):
    assert own_files.own(tmp_path / ".Icebrewer" / "a.csv")
    assert own_files.own(tmp_path / "a" / ".icebrewer" / "b.csv", tmp_path)


def kept_actions(root):
    with sqlite3.connect(accounts.Store(root).path) as db:
        rows = db.execute(
            "SELECT action, outcome, job, count, name FROM audit"
        ).fetchall()
    db.close()
    return rows


@pytest.fixture
def auth(tmp_path):
    made = signin.SignIn(tmp_path, signin.settings(url="http://127.0.0.1:1"))
    made.store.first_admin("a-plainly-fake-password", False)
    return made


@pytest.mark.parametrize(
    "operation, body, result, kept",
    [
        ("connections", {"action": "add"}, {"failure": "no"}, "failed"),
        ("connections", {"action": "remove"}, {"confirm": []}, None),
        ("connections", {"action": "remove"}, {"items": []}, "ok"),
        ("save", {}, {"suggestion": "a.yaml"}, None),
        ("changes_receive", {}, {"received": 0, "conflicts": ["a"]}, None),
        ("changes_receive", {}, {"received": 1, "conflicts": []}, "ok"),
        ("changes_record", {}, {"record": None, "recorded": []}, None),
        ("keep", {}, {"state": "already"}, None),
        ("keep", {}, {"state": "saved"}, "ok"),
        ("schedule_save", {}, {"saved": False, "problems": ["x"]}, "failed"),
        ("ai_job_apply", {}, {"state": "outdated"}, "failed"),
        ("ai_job_apply", {}, {"state": "applied"}, "ok"),
        ("resume_run", {}, {"refused": {"a": "newer"}}, "failed"),
        ("run", {}, {"cancelled": True}, None),
        ("care_start", {"request": "2"}, {"job": {"id": "1"}}, None),
        ("care_start", {"request": "2"}, {"job": {"id": "2"}}, "ok"),
    ],
)
def test_the_record_says_what_happened(tmp_path, auth, operation, body, result, kept):
    auth.keep(person("jobs.edit"), operation, body, result)
    assert [row[1] for row in kept_actions(tmp_path)] == ([kept] if kept else [])


def test_a_record_which_cannot_be_written_holds_no_answer_back(tmp_path, auth):
    auth.store.path.write_bytes(b"not a database at all" * 100)
    auth.keep(person("jobs.edit"), "delete", {}, {})


def test_strangers_share_one_row_of_failed_sign_ins(tmp_path):
    store = accounts.Store(tmp_path)
    store.first_admin("a-plainly-fake-password", False)
    for i in range(30):
        with pytest.raises(accounts.Refused):
            store.sign_in(f"nobody{i}", "wrong-fake-password", f"10.0.0.{i}")
    (row,) = [r for r in kept_actions(tmp_path) if r[0] == "sign_in_failed"]
    assert row[3] == 30 and row[4] == "…"


def test_old_entries_go_and_the_last_change_of_a_job_stays(tmp_path, monkeypatch):
    store = accounts.Store(tmp_path)
    store.first_admin("a-plainly-fake-password", False)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now - 400 * 86400)
    store.record("cli", "save", "change", job="orders")
    store.record("cli", "export", "download")
    monkeypatch.setattr(time, "time", lambda: now - 40 * 86400)
    store.record("cli", "run", "run")
    monkeypatch.setattr(time, "time", lambda: now)
    store.record("cli", "users_add", "change")
    assert [r[0] for r in kept_actions(tmp_path)] == ["save", "run", "users_add"]
    store.record_days(30)
    store.record("cli", "users_role", "change")
    assert [r[0] for r in kept_actions(tmp_path)] == [
        "save",
        "users_add",
        "users_role",
    ]


@pytest.mark.parametrize(
    "lang, said", [("en", "Entra tenant"), ("ko", "테넌트")], ids=["en", "ko"]
)
def test_a_wrong_setting_is_said_in_words(tmp_path, lang, said):
    config = tmp_path / "auth.toml"
    config.write_text(
        'provider="entra"\nissuer="https://login.microsoftonline.com/common/v2.0"\n'
        'client_id="fake"\n'
    )
    asked = signin.settings(url="http://127.0.0.1:1", auth_config=config)
    with pytest.raises(ValueError) as caught:
        signin.SignIn(tmp_path, asked, lang)
    assert said in str(caught.value) and "oidc" not in str(caught.value)


def test_a_fault_is_still_answered(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("plain-fake-secret")
    config = tmp_path.parent / f"{tmp_path.name}.toml"
    config.write_text(
        'issuer="https://id.example"\nclient_id="fake"\n'
        f"client_secret_file={json.dumps(str(secret))}\n"
    )
    flags = "--url", "http://127.0.0.1:{port}", "--auth-config", str(config)
    with serving(tmp_path, *flags, ICEBREWER_ADMIN_PASSWORD=PASSWORD) as web:
        token = signed_in(tmp_path, "Sora", "admin")
        secret.unlink()
        status, headers, _ = web.ask("GET", "/oidc/start")
        assert status == 303 and "noSecret" in headers["Location"]
        assert web.post("/signin_get", token=token)[0] == 200
        (tmp_path / ".icebrewer" / "access.db").write_bytes(b"not a database" * 100)
        status, _, data = web.ask("GET", "/jobs", token=token)
        assert status == 500 and b"access.db" in data


def saved_without_sign_in(tmp_path):
    job_project(tmp_path, "{from: orders, filter: amount > 100}")
    with serving(tmp_path, str(tmp_path / "orders.yaml")) as web:
        _, opened = web.post("/open", {})
        steps = opened["steps"]
        (step,) = [s for s in steps.values() if s["type"] == "filter"]
        step["condition"] = "amount > 200"
        _, said = web.post("/save", dict(steps=steps, revision=opened["revision"]))
        assert not said.get("error"), said
        assert "amount > 200" in (tmp_path / "orders.yaml").read_text()
        lone = b'{"query": "\\ud800"}'
        status, _ = web.post("/files", raw=lone)
    return status


def commits(tmp_path):
    for _ in range(100):
        found = subprocess.run(
            ["git", "log", "--all", "--format=%B"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        ).stdout
        if "Icebrewer-Job" in found:
            return found
        time.sleep(0.2)
    raise AssertionError("Nothing was recorded")


def test_without_sign_in_a_save_adds_nothing_to_its_commit(tmp_path):
    # Half a character in a request is taken as before, too.
    assert saved_without_sign_in(tmp_path) == 200
    assert "Icebrewer-Wrote" not in commits(tmp_path)


def failed_runs(root, count):
    store = accounts.Store(root)
    for _ in range(300):
        rows = [
            r
            for r in store.audit_list()["rows"]
            if r["action"] == "run_failed" and r["job"]
        ]
        if len(rows) >= count:
            return rows
        time.sleep(0.1)
    raise AssertionError(store.audit_list()["rows"])


@pytest.mark.parametrize("road", ["/run_all", "/range_start"])
def test_a_failed_night_or_range_is_in_the_record(tmp_path, road):
    job_project(tmp_path, "{from: orders, filter: amount > 100}")
    path = tmp_path / "orders.yaml"
    path.write_text("run_date: {days_ago: 1}\n" + path.read_text())
    jobs.apply(tmp_path, path)
    (tmp_path / "orders.csv").unlink()
    body = {}
    if road == "/range_start":
        body = {"job": "orders", "from": "2026-01-01", "to": "2026-01-01"}
    flags = "--url", "http://127.0.0.1:{port}"
    with serving(tmp_path, *flags, ICEBREWER_ADMIN_PASSWORD=PASSWORD) as web:
        token = signed_in(tmp_path, "Sora", "admin")
        _, said = web.post(road, body, token)
        assert not said.get("error"), said
        (row,) = failed_runs(tmp_path, 1)
    assert row["job"] == "orders" and row["name"] == "Sora"
