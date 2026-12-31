import argparse
import io
import json
import secrets
import subprocess
import sys

import pytest

from icebrewer import accounts, signin, users_cli
from icebrewer.accounts import FIRST_PASSWORD, Store
from icebrewer.i18n import strings

PASSWORD = "plainly-fake-" + secrets.token_hex(4)


@pytest.fixture(autouse=True)
def cheap(monkeypatch):
    monkeypatch.setattr(accounts, "N", 2**4)


def run(root, *argv, lang="en"):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=root)
    commands = parser.add_subparsers(dest="command")
    users_cli.arguments(commands, strings(lang))
    args = parser.parse_args(argv)
    args.lang = lang
    return users_cli.run(args.root, args)


@pytest.fixture
def store(tmp_path):
    found = Store(tmp_path)
    found.first_admin(None, True)
    return found


def test_another_command_is_not_taken(tmp_path):
    assert users_cli.run(tmp_path, argparse.Namespace(command="run")) is None


def test_a_project_without_accounts_stays_without(tmp_path, capsys):
    (tmp_path / ".icebrewer").mkdir()
    assert run(tmp_path, "users", "list") == 1
    assert run(tmp_path, "auth", "off") == 1
    assert not list((tmp_path / ".icebrewer").iterdir())
    assert capsys.readouterr().err


def test_reset_and_sign_out_are_recorded(store, tmp_path, capsys, monkeypatch):
    token, _ = store.sign_in("admin", FIRST_PASSWORD, "127.0.0.1")
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert run(tmp_path, "users", "reset-password", "ADMIN", "--password-stdin") == 0
    assert store.session(token) is None
    token, _ = store.sign_in("admin", PASSWORD, "127.0.0.1")
    assert run(tmp_path, "users", "sign-out", "admin") == 0
    assert store.session(token) is None
    out = capsys.readouterr()
    assert PASSWORD not in out.out + out.err
    rows = [r for r in store.audit_list()["rows"] if r["person"] == "cli"]
    assert [r["action"] for r in rows] == ["users_signout", "password_reset"]


def test_refusals(store, tmp_path, capsys, monkeypatch):
    for given in ("short", FIRST_PASSWORD):
        monkeypatch.setattr("sys.stdin", io.StringIO(given + "\n"))
        assert (
            run(tmp_path, "users", "reset-password", "admin", "--password-stdin") == 1
        )
    assert run(tmp_path, "users", "reset-password", "admin") == 1  # No terminal.
    assert run(tmp_path, "users", "sign-out", "nobody") == 1
    assert run(tmp_path, "auth", "password", "emergency") == 1
    assert store.sign_in("admin", FIRST_PASSWORD, "127.0.0.1")
    assert not [r for r in store.audit_list()["rows"] if r["person"] == "cli"]


def test_lists(store, tmp_path, capsys):
    role = store.save_role(None, "당직", ["jobs.run"])
    store.add_user("sora", role)
    store.record("sora", "save", "change", job="orders\x1b[2J")
    assert run(tmp_path, "users", "list") == 0
    assert "당직" in capsys.readouterr().out
    assert run(tmp_path, "auth", "show", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {
        "company": None,
        "passwords": "all",
        "admins": ["admin"],
    }
    assert run(tmp_path, "audit", "list") == 0
    out = capsys.readouterr().out
    assert "orders?[2J" in out and "\x1b" not in out
    assert run(tmp_path, "audit", "list", "--since", "2999-01-01", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {"rows": []}


def test_the_program_exits_with_the_status_of_the_command(tmp_path):
    Store(tmp_path).first_admin(None, True)
    for command in (["users", "list"], ["auth", "show"], ["audit", "list", "--json"]):
        ran = subprocess.run(
            [sys.executable, "-c", "from icebrewer.cli import main; main()"]
            + ["--root", str(tmp_path), *command],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert (ran.returncode, ran.stderr) == (0, ""), command
        assert not ran.stdout.endswith("\n0\n"), command


def test_auth_off_says_that_a_settings_file_still_decides(tmp_path, capsys):
    config = tmp_path / "auth.toml"
    config.write_text(
        'provider = "keycloak"\nissuer = "https://sso.example.test/r"\n'
        'client_id = "icebrewer"\n'
    )

    def start(**more):
        found = signin.SignIn(
            tmp_path, signin.settings(url="https://a.example", **more)
        )
        found.store.first_admin("plainly-fake-pass-1", False)
        found.start("a.example")

    start(auth_config=config)
    capsys.readouterr()
    for action in ("off", "show"):
        assert run(tmp_path, "auth", action) == 0
        said = capsys.readouterr().out
        assert str(config) in said and "--auth-config" in said
        assert "Company sign-in: off" not in said
    assert run(tmp_path, "auth", "off", "--json", lang="ko") == 0
    assert json.loads(capsys.readouterr().out)["settingsFile"] == str(config)
    # Started without the option, no file decides any more.
    start()
    capsys.readouterr()
    assert run(tmp_path, "auth", "off") == 0
    said = capsys.readouterr().out
    assert "Company sign-in: off" in said and "--auth-config" not in said
