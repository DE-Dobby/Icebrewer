"""Where nothing of the computer can start a schedule, as in a container."""
# ruff: noqa: F811  (fixtures of another test file)

import os
import signal
import subprocess
import sys
import time

import pytest

from icebrewer import schedule, schedule_install, schedule_state
from test_schedule_api import pages
from test_schedule_install import Fake, args
from test_schedule_tick import add, blocks, count, minutes, put, root, state  # noqa: F401

CLI = [sys.executable, "-c", "from icebrewer.cli import main; main()"]


@pytest.fixture
def nothing(tmp_path, monkeypatch):
    """Linux with no crontab and no running systemd."""
    fake = Fake(tmp_path / "home", "linux", crontab=False)
    fake.system.booted = False
    monkeypatch.setattr(
        schedule_install.System, "here", classmethod(lambda cls: fake.system)
    )
    return fake


def codes(report):
    return [w["code"] for w in report["warnings"]]


def test_status_does_not_say_on_where_nothing_starts_it(blocks, nothing):
    report = schedule.status(blocks, now=minutes(0))
    assert report["manual"] and not report["on"]
    assert "scheduleNoWaker" in codes(report) and "scheduleOff" not in codes(report)
    # A switch of before the repair changes nothing about that.
    schedule_state.set_switch(blocks, dict(since=minutes(0).isoformat()))
    report = schedule.status(blocks, now=minutes(60))
    assert not report["on"] and "scheduleNoWaker" in codes(report)
    assert "scheduleNoTick" not in codes(report)


def test_it_is_on_while_the_command_ticks(blocks, nothing):
    schedule.tick(blocks, now=minutes(1), start=lambda *_: None, require_switch=False)
    report = schedule.status(blocks, now=minutes(2))
    assert report["on"] and report["manual"]
    assert "scheduleNoWaker" not in codes(report)
    assert not schedule.status(blocks, now=minutes(30))["on"]


def test_on_is_refused_and_sets_nothing(blocks, nothing, capsys):
    with pytest.raises(ValueError, match="icebrewer schedule run"):
        schedule_install.on(blocks, args(), nothing.system)
    assert schedule_state.switch(blocks) is None and nothing.told == []
    schedule.tick(blocks, start=lambda *_: None, require_switch=False)
    schedule_install.on(blocks, args(), nothing.system)
    assert "schedule run" in capsys.readouterr().out
    assert schedule_state.switch(blocks) is None


def test_off_names_nothing_to_remove_by_hand(blocks, nothing):
    schedule_state.set_switch(blocks, dict(since=minutes(0).isoformat()))
    assert schedule_install.remove(blocks, nothing.system) is None
    assert schedule_state.switch(blocks) is None


@pytest.mark.parametrize("booted,platform", [(True, "linux"), (False, "darwin")])
def test_a_computer_is_as_before(blocks, tmp_path, monkeypatch, booted, platform):
    fake = Fake(tmp_path / "home", platform, crontab=False)
    fake.system.booted = booted
    monkeypatch.setattr(
        schedule_install.System, "here", classmethod(lambda cls: fake.system)
    )
    report = schedule.status(blocks, now=minutes(0))
    assert not report["manual"] and "scheduleOff" in codes(report)


def test_the_pages_say_it_and_offer_no_turning_on(blocks, nothing, monkeypatch):
    def use(post):
        listed = post("/schedule_list")
        assert listed["manual"] and not listed["on"]
        assert "scheduleNoWaker" in codes(listed)
        assert "schedule run" in post("/schedule_entry")["error"]
        assert not post("/schedule_job", {"job": "blocks"})["switched"]
        schedule.tick(blocks, start=lambda *_: None, require_switch=False)
        assert post("/schedule_job", {"job": "blocks"})["switched"]

    pages(monkeypatch, blocks, use)


def test_the_command_ends_on_sigterm(blocks):
    running = subprocess.Popen(
        CLI + ["--root", str(blocks), "schedule", "run"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 30
        while not schedule_state.read(blocks).get("tick"):
            assert time.monotonic() < deadline
            time.sleep(0.2)
        running.send_signal(signal.SIGTERM)
        assert running.wait(20) == 128 + signal.SIGTERM
    finally:
        running.kill()


def test_two_ways_at_once_run_one_due_time_once(blocks):
    """The entry of a system and the command both start a runner for it."""
    put(blocks, "in/b.csv", "id\n2\n")
    before = count(blocks, "s.first")
    runners = [
        subprocess.Popen(
            CLI + ["--root", str(blocks), "schedule", "tick", "--one", "job.blocks"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=os.environ,
        )
        for _ in range(3)
    ]
    assert [r.wait(120) for r in runners] == [0, 0, 0]
    assert count(blocks, "s.first") == before + 2
    assert not state(blocks).get("pending")
