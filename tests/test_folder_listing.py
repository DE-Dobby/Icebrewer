"""What the drawer of files is told about a folder."""

from icebrewer import project_files


def names(found):
    return [e["name"] for e in found["entries"]]


def test_one_folder_without_hidden_names_links_or_what_no_source_reads(tmp_path):
    root = tmp_path / "project"
    (root / "data").mkdir(parents=True)
    (root / ".icebrewer").mkdir()
    (root / ".icebrewer" / "state.csv").write_text("a\n")
    (root / "b.csv").write_text("a\n")
    (root / "A[1].csv").write_text("a\n")
    (root / "notes.bin").write_text("a\n")
    (root / "data" / "inner.parquet").write_text("a")
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "secret.csv").write_text("a\n")
    (root / "away").symlink_to(tmp_path / "outside")
    found = project_files.folder_listing(root)
    assert names(found) == ["data", "A[1].csv", "b.csv"]
    assert found["entries"][1]["path"] == "A[[]1].csv"
    inner = project_files.folder_listing(root, "data")
    assert [e["path"] for e in inner["entries"]] == ["data/inner.parquet"]
    for folder in ("..", "../outside", "away", ".icebrewer", "data/../.."):
        assert project_files.folder_listing(root, folder)["problem"] == "missing"
    # A search looks below, and keeps to the same rules.
    assert names(project_files.folder_listing(root, query="CSV")) == ["A[1].csv", "b.csv"]
    assert names(project_files.folder_listing(root, query="inner")) == ["data/inner.parquet"]
    assert not names(project_files.folder_listing(root, query="secret"))


def test_a_large_folder_comes_in_parts(tmp_path, monkeypatch):
    monkeypatch.setattr(project_files, "PART", 2)
    for i in range(5):
        (tmp_path / f"{i}.csv").write_text("a\n")
    first = project_files.folder_listing(tmp_path)
    assert names(first) == ["0.csv", "1.csv"] and first["total"] == 5
    assert names(project_files.folder_listing(tmp_path, offset=4)) == ["4.csv"]
