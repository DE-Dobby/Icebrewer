"""A command run from another folder without --root says which folder it uses."""

import pytest

from icebrewer import cli


@pytest.fixture
def project(tmp_path, monkeypatch):
    home = tmp_path / "home"
    folder = tmp_path / "my project"
    (folder / "jobs").mkdir(parents=True)
    home.mkdir()
    (folder / "jobs" / "a.csv").write_text("id\n1\n")
    path = folder / "jobs" / "j.yaml"
    path.write_text("collect: {a: a.csv}\nserve:\n  s.a: {from: a, mode: overwrite}\n")

    def run(*argv, cwd=home):
        monkeypatch.chdir(cwd)
        monkeypatch.setattr("sys.argv", ["icebrewer", *argv])
        cli.main()

    return folder, path, run


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_warns_with_both_folders(project, capsys, lang):
    folder, path, run = project
    run("run", str(path), "--root", str(folder))
    assert not capsys.readouterr().err
    for command in ("verify", "run"):
        run("--lang", lang, command, str(path))
        err = capsys.readouterr().err
        assert f"--root '{folder}'" in err and str(folder.parent / "home") in err


def test_no_warning_where_the_folder_is_meant(project, capsys):
    folder, path, run = project
    # A first run, where no folder has state yet.
    run("run", str(path), cwd=folder)
    run("run", str(path), cwd=folder)
    run("run", str(path), "--root", str(folder.parent / "home"))
    assert not capsys.readouterr().err
