import sys
import unicodedata

import pytest

from icebrewer import browse, files, jobs, project_files, server
from icebrewer.project_files import suggestions


def test_choices(tmp_path):
    text = "collect: {a: a.csv}"
    for name in ["a.yml", "b.yaml"]:
        (tmp_path / name).write_text(text)
    (tmp_path / "link.yaml").symlink_to(tmp_path / "a.yml")
    (tmp_path / "other.yaml").write_text("services: {}")
    jobs.apply(tmp_path, tmp_path / "a.yml", validate=False)
    assert project_files.discover(tmp_path) == ["b.yaml"]
    for value in ("../a", "/a", "foo/bar", "foo\\bar", ".", ""):
        with pytest.raises(ValueError):
            project_files.available(tmp_path, value)
    assert project_files.available(tmp_path, "link") == "link-2.yaml"
    body = {"job": {"filename": "new.yaml", "fresh": True}}
    opened = server.request(None, "open", body, tmp_path)
    path = tmp_path / "new.yaml"
    path.write_text(text)
    with pytest.raises(ValueError):
        server.request(None, "save", {**body, **opened}, tmp_path)
    assert path.read_text() == text


def test_discovery_limit_and_open(tmp_path):
    for i in range(42):
        (tmp_path / f"job{i}.yaml").write_text("collect: {a: a.csv}")
    listing = server.project_listing(tmp_path)
    names = listing["files"]
    assert len(names) == 30
    assert listing["total"] == 42
    assert server.project_listing(tmp_path, "JOB9.YAML")["files"] == ["job9.yaml"]
    for i in range(31):
        (tmp_path / f"copy{i}job9.yaml").write_text("collect: {a: a.csv}")
    assert server.project_listing(tmp_path, "job9.yaml")["files"][0] == "job9.yaml"
    body = {"job": {"filename": names[0]}}
    assert server.request(None, "open", body, tmp_path)["steps"]["a"]["path"] == "a.csv"
    assert not jobs.listing(tmp_path)


def test_path_suggestions(tmp_path):
    from icebrewer import project_files, server

    root = tmp_path / "project"
    for folder in ["data", ".icebrewer", ".hidden"]:
        (root / folder).mkdir(parents=True)
        (root / folder / "a.csv.gz").touch()
    for name in [".env", ".hidden.tsv", "notes.py", "orders.parquet"]:
        (root / name).touch()
    (tmp_path / "outside.csv").touch()
    (root / "link.csv").symlink_to(tmp_path / "outside.csv")
    (root / "parent").symlink_to(tmp_path, target_is_directory=True)
    assert server.request(None, "paths", {}, root) == {
        "paths": ["data/a.csv.gz", "orders.parquet"],
        "truncated": False,
    }
    assert server.request(None, "paths", {"prefix": "data/"}, root)["paths"] == [
        "data/a.csv.gz"
    ]
    assert project_files.suggestions(root, seconds=0)["truncated"]
    assert project_files.suggestions(root, limit=1)["truncated"]


def test_discovery_uses_pipeline_limits(tmp_path):
    (tmp_path / "valid.yaml").write_text("collect: {a: orders.csv}")
    (tmp_path / "alias.yaml").write_text("collect: {a: &first orders.csv, b: *first}")
    (tmp_path / "deep.yaml").write_text(
        "collect: {a: " + "[" * 70 + "1" + "]" * 70 + "}"
    )
    assert project_files.discover(tmp_path) == ["valid.yaml"]


def test_a_decomposed_name_is_found_as_typed(tmp_path):
    def apart(text):
        return unicodedata.normalize("NFD", text)

    (tmp_path / apart("매출")).mkdir()
    (tmp_path / apart("매출") / apart("지점.csv")).write_text("a\n1\n")
    (tmp_path / apart("매출[1].csv")).write_text("a\n1\n")
    found = suggestions(tmp_path, "매출", seconds=5)["paths"]
    chooser = browse.listing(tmp_path, str(tmp_path / apart("매출")))
    chosen = chooser["entries"][0]["value"]
    assert len(found) == 2
    assert chosen in found
    # Both open, and where the disk takes either spelling they are composed.
    assert (tmp_path / chosen).is_file()
    pattern = chooser["patterns"][0]["value"]
    # Ask what a job asks. Python 3.12's own glob compares folder names letter
    # by letter.
    assert len(files.matches(tmp_path / pattern, tmp_path)) == 1
    if sys.platform == "darwin":
        assert chosen == "매출/지점.csv"
        assert pattern == "매출/*.csv"
    # A pattern is matched letter by letter, so this one keeps the disk's.
    assert apart("매출[[]1].csv") in found
