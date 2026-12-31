"""Findings of the second review of sign-in and permissions."""

import argparse
import json
from types import SimpleNamespace

import pytest

from history_fake import git, isolate, project, save
from icebrewer import access, accounts, ai_sources, history_api, own_files, signin
from icebrewer import schedule_api, schedule_file, users_cli
from icebrewer.i18n import strings

SCHEDULE = 'timezone: UTC\njobs:\n  daily: {daily: "03:00"}\n'
CARE = SCHEDULE + 'maintain: {daily: "04:00"}\n'


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")


def someone(*ticks):
    return SimpleNamespace(
        id="a1", name="pat", display=None, permissions=access.closed(ticks),
        admin=False,
    )


EDITS = ("jobs.edit", "jobs.run")


def scheduled(root, person, **body):
    revision = schedule_api.request(root, "schedule_file", {}, "en")["revision"]
    with access.acting(person):
        return schedule_api.request(
            root, "schedule_save", dict(body, revision=revision), "en"
        )


@pytest.mark.parametrize("before, after", [(SCHEDULE, CARE), (CARE, SCHEDULE), (CARE, CARE.replace("04:00", "05:00"))])
def test_the_text_of_the_schedule_changes_table_care_only_with_its_tick(tmp_path, before, after):
    root = project(tmp_path / "shop")
    schedule_file.path(root).write_text(before)
    with pytest.raises(ValueError, match="clean up tables"):
        scheduled(root, someone(*EDITS), text=after)
    assert schedule_file.path(root).read_text() == before
    assert scheduled(root, someone(*EDITS, "tables.maintain"), text=after)["saved"]


def test_the_rest_of_a_schedule_with_table_care_stays_an_editor_s(tmp_path):
    root = project(tmp_path / "shop")
    save(root)
    schedule_file.path(root).write_text(CARE)
    after = CARE.replace("03:00", "02:00")
    assert scheduled(root, someone(*EDITS), text=after)["saved"]


def forged(root):
    """A record which names the schedule file among the code of a job, as one
    received from another computer may."""
    save(root)
    schedule_file.path(root).write_text(CARE)
    git(root, "add", "daily.yaml", schedule_file.NAME)
    message = (
        "Forged\n\nIcebrewer-Kind: save\nIcebrewer-Job: daily daily.yaml\n"
        f"Icebrewer-Code: daily {schedule_file.NAME}\n"
    )
    git(root, "commit", "--allow-empty", "-m", message)
    record = git(root, "rev-parse", "HEAD")
    schedule_file.path(root).write_text(SCHEDULE)
    return record


def test_a_restore_brings_table_care_back_only_with_its_tick(tmp_path):
    root = project(tmp_path / "shop")
    record = forged(root)
    body = dict(job="daily", record=record)
    with access.acting(someone(*EDITS)):
        with pytest.raises(ValueError, match="clean up tables"):
            history_api.request(root, "changes_restore", body)
    assert schedule_file.path(root).read_text() == SCHEDULE
    with access.acting(someone(*EDITS, "tables.maintain")):
        history_api.request(root, "changes_restore", body)
    assert schedule_file.path(root).read_text() == CARE


def test_a_restore_which_changes_a_time_needs_the_right_to_run(tmp_path):
    root = project(tmp_path / "shop")
    record = forged(root)
    schedule_file.path(root).write_text(CARE.replace("03:00", "02:00"))
    body = dict(job="daily", record=record)
    with access.acting(someone("jobs.edit", "tables.maintain")):
        with pytest.raises(ValueError, match="time of a job"):
            history_api.request(root, "changes_restore", body)
    assert "02:00" in schedule_file.path(root).read_text()
    with access.acting(someone(*EDITS, "tables.maintain")):
        history_api.request(root, "changes_restore", body)
    assert schedule_file.path(root).read_text() == CARE


def test_a_restore_of_table_care_alone_needs_no_right_to_run(tmp_path):
    root = project(tmp_path / "shop")
    record = forged(root)
    with access.acting(someone("jobs.edit", "tables.maintain")):
        history_api.request(root, "changes_restore", dict(job="daily", record=record))
    assert schedule_file.path(root).read_text() == CARE


def test_receiving_stays_an_administrator_s():
    assert access.needed("changes_receive", {}) == (frozenset(["admin"]),)


def run(root, *argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=root)
    commands = parser.add_subparsers(dest="command")
    users_cli.arguments(commands, strings("en"))
    args = parser.parse_args(argv)
    args.lang = "en"
    return users_cli.run(args.root, args)


def started(root, config):
    options = signin.settings(url="http://127.0.0.1:8765", auth_config=config)
    server = signin.SignIn(root, options)
    server.start("127.0.0.1:8765")
    return server


def test_auth_says_that_the_settings_file_decides(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ICEBREWER_ADMIN_PASSWORD", "test-only-first-password")
    config = tmp_path / "auth.toml"
    config.write_text(
        'provider = "keycloak"\nissuer = "https://sso.example.com/realms/data"\nclient_id = "test-client"\n'
    )
    started(tmp_path, config)
    t = strings("en")
    for command in ("show", "off"):
        assert run(tmp_path, "auth", command) == 0
        said = capsys.readouterr().out
        assert str(config) in said and "--auth-config" in said
        assert f"{t['companySignIn']}: {t['off']}" not in said
    assert run(tmp_path, "auth", "show", "--json") == 0
    assert json.loads(capsys.readouterr().out)["settingsFile"] == str(config)
    started(tmp_path, None)  # Started again without the file.
    assert run(tmp_path, "auth", "show") == 0
    assert f"{t['companySignIn']}: {t['off']}" in capsys.readouterr().out


def test_a_day_which_is_none_is_named_as_a_date(tmp_path, capsys):
    with pytest.raises(SystemExit):
        run(tmp_path, "audit", "list", "--since", "yesterday")
    said = capsys.readouterr().err
    assert "invalid date value: 'yesterday'" in said


def test_a_company_person_is_known_by_the_shown_name(tmp_path):
    store = accounts.Store(tmp_path)
    store.first_admin("test-only-first-password", False)
    identity = dict(issuer="https://id.example.com", subject="1", email="sora@example.com", name="Sora Kim")
    store.company_sign_in(identity)
    found = next(u for u in store.users() if u["name"] == "sora@example.com")
    shown = {}
    with store._db() as db:
        for user in store.users():
            shown[user["name"]] = store._person(db, store._user(db, user["id"])).display
    assert shown == {"admin": None, found["name"]: "Sora Kim"}


def test_no_secret_of_the_server_is_offered_to_the_ai_as_data(tmp_path):
    store = accounts.Store(tmp_path)
    store.first_admin("test-only-first-password", False)
    (tmp_path / "client.csv").write_text("key\ntest-only\n")
    (tmp_path / "orders.csv").write_text("a\n1\n")
    own_files.hide(tmp_path, [tmp_path / "client.csv"])
    found = [p.name for p in ai_sources.project_data(tmp_path, tmp_path)]
    assert found == ["orders.csv"]


def test_a_restore_does_not_change_who_runs_the_schedule(tmp_path):
    root = project(tmp_path / "shop")
    record = forged(root)
    schedule_file.path(root).write_text("runs_on: airflow\n" + CARE)
    person = someone(*EDITS, "tables.maintain", "python.write")
    with access.acting(person):
        with pytest.raises(ValueError, match="who runs the schedule"):
            history_api.request(root, "changes_restore", dict(job="daily", record=record))
    assert "runs_on" in schedule_file.path(root).read_text()


EVERY = 'jobs:\n  daily: {every: "30m"}\n'
NIGHT = {"maintain": {"daily": "04:00"}}


@pytest.mark.parametrize("before", [None, EVERY, "jobs: {}\n"])
def test_the_first_time_zone_comes_with_table_care_without_the_right_to_run(tmp_path, before):
    root = project(tmp_path / "shop")
    save(root)
    if before:
        schedule_file.path(root).write_text(before)
    person = someone("jobs.edit", "tables.maintain")
    assert scheduled(root, person, changes=NIGHT, timezone="Asia/Seoul")["saved"]


@pytest.mark.parametrize(
    "before",
    [
        # The zone would move this time.
        SCHEDULE,
        # A time which counts for nothing until the file names a zone.
        'jobs:\n  daily: {daily: "03:00"}\n',
        'all: {cron: "0 3 * * *"}\n',
    ],
)
def test_a_time_zone_which_moves_a_job_needs_the_right_to_run(tmp_path, before):
    root = project(tmp_path / "shop")
    save(root)
    schedule_file.path(root).write_text(before)
    person = someone("jobs.edit", "tables.maintain")
    with pytest.raises(ValueError, match="time of a job"):
        scheduled(root, person, changes=NIGHT, timezone="Europe/Paris")
    assert schedule_file.path(root).read_text() == before
    person = someone(*EDITS, "tables.maintain")
    assert scheduled(root, person, changes=NIGHT, timezone="Europe/Paris")["saved"]
