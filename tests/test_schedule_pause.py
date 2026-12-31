"""``schedule pause all`` is the entry ``all`` alone, and says so where jobs go on
beside it. ``--every`` does what the button of the page does."""
# ruff: noqa: F811  (fixtures of another test file)

import json
import sys

import pytest

from icebrewer import cli

from test_schedule_tick import BLOCKS, add, plan, put, root  # noqa: F401


def said(root, monkeypatch, capsys, *args):
    monkeypatch.setattr(
        sys, "argv", ["icebrewer", "schedule", *args, "--root", str(root)]
    )
    try:
        cli.main()
    except SystemExit as stopped:
        assert not stopped.code, capsys.readouterr().err
    return capsys.readouterr().out


def paused(root, monkeypatch, capsys):
    found = said(root, monkeypatch, capsys, "status", "--json")
    return sorted(json.loads(found)["paused"])


@pytest.fixture
def two(root):
    put(root, "in/a.csv", "id\n1\n")
    add(root, "one", BLOCKS)
    add(root, "two", BLOCKS.replace("demo.", "other."))
    return root


def test_all_alone_and_every(two, monkeypatch, capsys):
    plan(two, "timezone: UTC\nall: {daily: \"03:00\"}\njobs:\n  one: {every: 5m}\n")
    text = said(two, monkeypatch, capsys, "pause", "all")
    assert "one" in text and "schedule pause --every" in text
    assert paused(two, monkeypatch, capsys) == ["all"]

    said(two, monkeypatch, capsys, "pause", "--every")
    assert paused(two, monkeypatch, capsys) == ["all", "one"]
    assert "go on" not in said(two, monkeypatch, capsys, "pause", "all")
    said(two, monkeypatch, capsys, "resume", "--every")
    assert paused(two, monkeypatch, capsys) == []


def test_nothing_goes_on_beside_all(two, monkeypatch, capsys):
    plan(two, "timezone: UTC\nall: {daily: \"03:00\"}\n")
    assert "--every" not in said(two, monkeypatch, capsys, "pause", "all")


@pytest.mark.parametrize("args", [("pause", "one", "--every"), ("run", "--every")])
def test_every_takes_no_job(two, monkeypatch, capsys, args):
    plan(two, "timezone: UTC\nall: {daily: \"03:00\"}\n")
    monkeypatch.setattr(
        sys, "argv", ["icebrewer", "schedule", *args, "--root", str(two)]
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code
    assert "--every goes with" in capsys.readouterr().err
