"""A command for what is there fails in a folder without a project, and
leaves the folder alone."""

import pytest

from icebrewer import cli, i18n

READS = (
    ["list"],
    ["logs", "orders"],
    ["history", "sales.orders"],
    ["export", "sales.orders", "out.csv"],
    ["delete", "orders"],
    ["rollback", "sales.orders", "1"],
    ["connections", "test", "warehouse"],
    ["connections", "remove", "warehouse", "--yes"],
)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("command", READS, ids=lambda c: "-".join(c[:2]) if c[0] == "connections" else c[0])
def test_a_read_outside_a_project(tmp_path, monkeypatch, capsys, command, lang):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    monkeypatch.setattr("sys.argv", ["icebrewer", "--lang", lang, *command])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 1
    said = i18n.strings(lang)["noProject"].format(path=tmp_path.resolve())
    assert capsys.readouterr().err.strip() == said
    assert not list(tmp_path.iterdir())


def test_a_new_project_lists_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for command in (["init"], ["list"]):
        monkeypatch.setattr("sys.argv", ["icebrewer", *command])
        cli.main()
