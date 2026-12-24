import json
import sys

import pytest

from icebrewer import cli, database


def said(tmp_path, monkeypatch, capsys, command):
    argv = ["icebrewer", "--root", str(tmp_path), command]
    monkeypatch.setattr(sys, "argv", [*argv, str(tmp_path / "j.yaml"), "--json"])
    with pytest.raises(SystemExit):
        cli.main()
    report = json.loads(capsys.readouterr().out)
    return json.dumps(report.get("errors", report))


@pytest.mark.parametrize("command", ["verify", "run"])
def test_unique_which_names_no_column(tmp_path, monkeypatch, capsys, command):
    (tmp_path / "o.csv").write_text("id\n1\n")
    (tmp_path / "j.yaml").write_text(
        "collect: {o: o.csv}\n"
        "serve:\n  s.t: {from: o, mode: overwrite, check: {unique: 5}}\n"
    )
    words = said(tmp_path, monkeypatch, capsys, command)
    assert "unique must name a column" in words and "iterable" not in words


@pytest.mark.parametrize("command", ["verify", "run"])
def test_date_column_without_run_date(tmp_path, monkeypatch, capsys, command):
    monkeypatch.setenv(database.PREFIX + "DB", "postgresql://u@127.0.0.1:1/d")
    (tmp_path / "j.yaml").write_text(
        "collect:\n  o: {connection: db, table: t, date_column: day}\n"
        "serve:\n  s.t: {from: o, mode: overwrite}\n"
    )
    words = said(tmp_path, monkeypatch, capsys, command)
    assert "date_column needs run_date" in words
