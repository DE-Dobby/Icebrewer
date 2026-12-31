"""A file pattern never reaches what is Icebrewer's own."""

import os

import pytest

from icebrewer import files


def project(tmp_path):
    (tmp_path / "a.json").write_text("[]")
    (tmp_path / "icebrewer-settings.json").write_text("{}")
    state = tmp_path / ".icebrewer"
    (state / "deep").mkdir(parents=True)
    (state / "access.db").write_text("x")
    (state / "python.json").write_text("{}")
    (state / "deep" / "b.json").write_text("{}")
    return tmp_path


def names(root, pattern):
    return [p.name for p in files.matches(root / pattern, root)]


@pytest.mark.parametrize("pattern", ["*.json", "**/*.json", "*.{json,csv}"])
def test_wildcard_leaves_own_files_out(tmp_path, pattern):
    root = project(tmp_path)
    assert names(root, pattern) == ["a.json"]


@pytest.mark.parametrize("pattern", [".*/*", ".ice*/*.db", ".ice*/**/*.json", "icebrewer-*"])
def test_wildcard_which_names_them_finds_nothing(tmp_path, pattern):
    assert names(project(tmp_path), pattern) == []


@pytest.mark.parametrize(
    "pattern",
    [".icebrewer/access.db", ".ICEBREWER/access.db", "icebrewer-settings.json"],
)
def test_own_file_by_name_is_refused(tmp_path, pattern):
    root = project(tmp_path)
    if not (root / pattern).exists():
        pytest.skip("this file system tells the two spellings apart")
    with pytest.raises(ValueError) as caught:
        files.matches(root / pattern, root)
    message = str(caught.value)
    assert "Icebrewer" in message and str(tmp_path) not in message


@pytest.mark.parametrize("target", [".icebrewer/access.db", "icebrewer-settings.json"])
def test_link_to_an_own_file(tmp_path, target):
    root = project(tmp_path)
    os.symlink(root / target, root / "harmless.json")
    assert names(root, "h*.json") == []
    with pytest.raises(ValueError):
        files.matches(root / "harmless.json", root)


def test_link_to_the_state_folder(tmp_path):
    root = project(tmp_path)
    os.symlink(root / ".icebrewer", root / "data")
    assert names(root, "data/*.db") == []
    with pytest.raises(ValueError):
        files.matches(root / "data" / "access.db", root)


def test_project_which_itself_lies_under_that_name(tmp_path):
    root = tmp_path / ".icebrewer" / "p"
    root.mkdir(parents=True)
    (root / "a.json").write_text("[]")
    assert names(root, "*.json") == ["a.json"]
