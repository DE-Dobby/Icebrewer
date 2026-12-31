"""Turning a schedule on and off, against a crontab and a launchctl which are
made up: nothing here reaches those of the computer."""

import os
import plistlib
import re
import subprocess
from argparse import Namespace
from datetime import timedelta
from pathlib import Path

import pytest

from icebrewer import schedule, schedule_install, schedule_state


class Fake:
    """A computer with one user's crontab and a launchd which notes what it is
    told."""

    def __init__(self, home, platform="linux", table=None, broken=False, crontab=True):
        self.table, self.broken, self.told = table, broken, []
        self.system = schedule_install.System(
            platform, home, 501, lambda name: "/usr/bin/x" if crontab else None, self.run
        )

    def run(self, command, given=None):
        self.told.append(command)
        code, out, err = 0, "", ""
        if command[:2] == ["crontab", "-l"]:
            if self.broken:
                code, err = 1, "permission denied"
            elif self.table is None:
                code, err = 1, "no crontab for someone"
            else:
                out = self.table
        elif command == ["crontab", "-"]:
            self.table = given
        return subprocess.CompletedProcess(command, code, out, err)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    monkeypatch.delenv("ICEBREWER_MEMORY", raising=False)
    monkeypatch.delenv("ICEBREWER_SHARED", raising=False)
    project = tmp_path / "my project"
    project.mkdir()
    (project / "icebrewer-schedule.yaml").write_text("maintain: {every: 24h}\n")
    return project.resolve()


def args(**more):
    return Namespace(**dict(dict(lang="en", env_file=None, only_print=False), **more))


OWN = "MAILTO=me\n0 1 * * * /usr/local/bin/backup 100\\%\n"


def test_the_crontab_keeps_the_lines_of_the_user(root, tmp_path):
    fake = Fake(tmp_path / "home", table=OWN)
    schedule_install.on(root, args(), fake.system)
    schedule_install.on(root, args(), fake.system)
    assert fake.table.startswith(OWN)
    assert fake.table.count("schedule tick") == 1
    assert f"--root '{root}'" in fake.table
    assert schedule_state.switch(root)
    assert (tmp_path / "config/icebrewer/crontab.before").read_text().startswith(OWN)
    schedule_install.off(root, args(), fake.system)
    assert fake.table == OWN and schedule_state.switch(root) is None


def test_no_crontab_yet(root, tmp_path):
    fake = Fake(tmp_path / "home")
    schedule_install.on(root, args(), fake.system)
    assert fake.table.count("\n") == 3


@pytest.mark.parametrize(
    "made,said",
    [
        (dict(broken=True), "could not be read"),
        (dict(table="x\n# icebrewer:HASH begin\nmine\n"), "without its end line"),
    ],
)
def test_a_crontab_in_doubt_is_left_alone(root, tmp_path, made, said):
    if "table" in made:
        made["table"] = made["table"].replace("HASH", schedule_install.name_of(root))
    fake = Fake(tmp_path / "home", **made)
    before = fake.table
    with pytest.raises(ValueError, match=said):
        schedule_install.on(root, args(), fake.system)
    assert fake.table == before and schedule_state.switch(root) is None


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_print_writes_and_asks_nothing(root, tmp_path, capsys, platform):
    fake = Fake(tmp_path / "home", platform)
    schedule_install.on(root, args(only_print=True), fake.system)
    assert "schedule" in capsys.readouterr().out
    assert fake.told == [] and schedule_state.switch(root) is None
    assert not (tmp_path / "home").exists() and not (root / ".icebrewer").exists()


def test_the_launch_agent(root, tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_SHARED", "/srv/shared")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "do-not-write")
    fake = Fake(tmp_path / "home", "darwin")
    schedule_install.on(root, args(), fake.system)
    (path,) = (tmp_path / "home/Library/LaunchAgents").iterdir()
    agent = plistlib.loads(path.read_bytes())
    assert agent["ProgramArguments"][-4:] == ["--root", str(root), "schedule", "tick"]
    assert agent["StartInterval"] == 60 and agent["AbandonProcessGroup"] is True
    assert agent["EnvironmentVariables"]["ICEBREWER_SHARED"] == "/srv/shared"
    assert b"do-not-write" not in path.read_bytes()
    assert fake.told[-1][:2] == ["launchctl", "bootstrap"]
    schedule_install.off(root, args(), fake.system)
    assert not path.exists() and fake.told[-1][:2] == ["launchctl", "bootout"]


def test_without_crontab_the_units_are_printed(root, tmp_path, capsys):
    fake = Fake(tmp_path / "home", crontab=False)
    schedule_install.on(root, args(), fake.system)
    out = capsys.readouterr().out
    assert "KillMode=process" in out and "enable-linger" in out
    assert fake.told == []


def test_the_environment_file_must_be_private_and_is_only_named(root, tmp_path):
    secrets = tmp_path / "env"
    secrets.write_text("ICEBREWER_TOKEN=do-not-write\n")
    secrets.chmod(0o644)
    fake = Fake(tmp_path / "home")
    with pytest.raises(ValueError, match="chmod 600"):
        schedule_install.on(root, args(env_file=str(secrets)), fake.system)
    secrets.chmod(0o600)
    schedule_install.on(root, args(env_file=str(secrets)), fake.system)
    assert schedule_state.switch(root)["env_file"] == str(secrets.resolve())
    assert "do-not-write" not in fake.table


@pytest.mark.parametrize("mark", ["\n", "\r", "\t", "\x0c", "\x85", "\u2028"])
@pytest.mark.parametrize("kind", ["launchd", "crontab", "systemd"])
def test_a_path_with_a_control_character_is_refused_in_each_kind(
    tmp_path, monkeypatch, mark, kind
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    project = tmp_path / f"a{mark}b"
    fake = Fake(
        tmp_path / "home",
        "darwin" if kind == "launchd" else "linux",
        crontab=kind == "crontab",
    )
    with pytest.raises(ValueError, match="control character"):
        schedule_install.entry_of(project, fake.system)
    assert fake.told == []


def unit_words(line):
    """The words of a line, unquoted as systemd.syntax(7) says."""
    found = re.findall(r'"((?:\\.|[^"\\])*)"', line)
    return [re.sub(r"\\(.)", r"\1", w).replace("%%", "%") for w in found]


def test_the_units_keep_each_character_of_a_path(monkeypatch):
    odd = "/srv/my data/$HOME ${x} %h \\n \"q\" 'r'"
    monkeypatch.setenv("ICEBREWER_SHARED", odd)
    text = schedule_install.units(Path(odd))
    lines = dict(line.split("=", 1) for line in text.split("\n") if "=" in line)
    # ":" turns substitution off, so a $ is written once.
    assert lines["ExecStart"].startswith(":")
    assert unit_words(lines["ExecStart"])[1:] == ["--root", odd, "schedule", "tick"]
    assert unit_words(lines["Environment"])[-1] == f"ICEBREWER_SHARED={odd}"
    assert "%%h \\\\n \\\"q\\\"" in lines["ExecStart"]


def test_the_copy_of_the_crontab_is_for_the_user_only(root, tmp_path):
    copy = tmp_path / "config/icebrewer/crontab.before"
    fake = Fake(tmp_path / "home", table=OWN)
    old = os.umask(0o022)
    try:
        schedule_install.on(root, args(), fake.system)
        assert copy.stat().st_mode & 0o777 == 0o600
        copy.chmod(0o644)  # One of before.
        schedule.tick(root, start=lambda *a: None)
        assert copy.stat().st_mode & 0o777 == 0o600
        copy.chmod(0o644)
        schedule_install.off(root, args(), fake.system)
        assert copy.stat().st_mode & 0o777 == 0o600
    finally:
        os.umask(old)


@pytest.mark.parametrize(
    "table",
    [
        "0 1 * * * printf 'a\x0cb\u2028c\x0bd\x85e' >> /tmp/mine\n",
        "MAILTO=me\r\n0 1 * * * dos\r\n",
        "\n\n# blank lines around\n\n",
        "0 1 * * * trailing space \n",
    ],
)
def test_the_lines_of_the_user_come_back_byte_for_byte(
    root, tmp_path, monkeypatch, table
):
    """Through the commands of the computer, with a crontab which is a file."""
    held = tmp_path / "table"
    held.write_bytes(table.encode())
    command = tmp_path / "bin/crontab"
    command.parent.mkdir()
    command.write_text(
        f'#!/bin/sh\nif [ "$1" = -l ]; then cat "{held}"; else cat > "{held}"; fi\n'
    )
    command.chmod(0o755)
    monkeypatch.setenv("PATH", f"{command.parent}:/usr/bin:/bin")
    system = schedule_install.System.here()
    system.platform, system.home = "linux", tmp_path / "home"
    schedule_install.on(root, args(), system)
    assert held.read_bytes().startswith(table.encode())
    schedule_install.off(root, args(), system)
    assert held.read_bytes() == table.encode()


def test_a_crontab_which_is_not_utf_8_is_left_alone(root, tmp_path, monkeypatch):
    held = tmp_path / "table"
    held.write_bytes(b"# caf\xe9\n")
    command = tmp_path / "bin/crontab"
    command.parent.mkdir()
    command.write_text(f'#!/bin/sh\n[ "$1" = -l ] && exec cat "{held}"\nexit 1\n')
    command.chmod(0o755)
    monkeypatch.setenv("PATH", f"{command.parent}:/usr/bin:/bin")
    system = schedule_install.System.here()
    system.platform, system.home = "linux", tmp_path / "home"
    with pytest.raises(ValueError, match="not UTF-8"):
        schedule_install.on(root, args(), system)
    assert held.read_bytes() == b"# caf\xe9\n"


def test_off_takes_back_the_last_tick(root, tmp_path):
    """The screen does not go on saying "still on" after it was turned off."""
    fake = Fake(tmp_path / "home", "linux")
    with schedule_state.edit(root) as data:
        data["tick"] = "2026-01-01T00:00:00+00:00"
    schedule_install.remove(root, fake.system)
    assert not schedule_state.read(root).get("tick")


def test_turned_on_again_is_not_silent_since_an_old_tick(root, monkeypatch):
    """Until the first tick the time it was turned on is the one which counts."""
    # A computer which can wake a schedule: a container without crontab cannot.
    monkeypatch.setattr(schedule, "by_command_only", lambda: False)
    old = schedule.utcnow() - timedelta(days=2)
    with schedule_state.edit(root) as data:
        data["tick"] = old.isoformat()
    schedule_state.set_switch(root, schedule_install.settings_of(None))
    codes = [w["code"] for w in schedule.status(root)["warnings"]]
    assert "scheduleNoTick" not in codes
    later = schedule.utcnow() + timedelta(minutes=10)
    (said,) = [w for w in schedule.status(root, now=later)["warnings"] if w["code"] == "scheduleNoTick"]
    assert said["time"] == schedule_state.switch(root)["since"]
