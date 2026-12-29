"""Korean file names as a Mac stores them, decomposed, which Linux keeps as a
name of its own."""

import os
import unicodedata
from pathlib import Path

import pytest

from history_fake import JOB, git, isolate, project, records, save
from icebrewer import disk_names, job_history as history
from icebrewer.state import job_id

# The job of 매출.yaml, whose name is not one which can be an ID as it stands.
SALES = job_id(Path("매출.yaml"))


def decomposed(text):
    return unicodedata.normalize("NFD", text)


def composed(text):
    return unicodedata.normalize("NFC", text)


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)


PYTHON_JOB = JOB.replace("filter: status = 'paid'", "python: 코드/단계.py")


def made(folder, spell):
    """A project whose job, step file and helper are stored by ``spell``."""
    root = project(folder)
    (root / "daily.yaml").unlink()
    (root / spell("매출.yaml")).write_text(PYTHON_JOB, encoding="utf-8")
    (root / spell("코드")).mkdir()
    (root / spell("코드") / spell("단계.py")).write_text("import 도움\n")
    (root / spell("코드") / spell("도움.py")).write_text("x = 1\n")
    return root


# On any computer. The first two put what Linux would list in its place.


def test_the_name_the_disk_holds_is_the_one_used(tmp_path, monkeypatch):
    names = {tmp_path: [decomposed("코드")]}
    names[tmp_path / decomposed("코드")] = [decomposed("도움.py")]
    monkeypatch.setattr(disk_names, "listing", lambda folder: names.get(folder, []))
    found = disk_names.actual(tmp_path, composed("코드/도움.py"))
    assert found == tmp_path / decomposed("코드") / decomposed("도움.py")
    # What is not there yet is written composed, in the folder which is there.
    new = disk_names.actual(tmp_path, composed("코드/새.py"))
    assert new == tmp_path / decomposed("코드") / composed("새.py")


def test_two_names_side_by_side_are_said(tmp_path, monkeypatch):
    both = [composed("도움.py"), decomposed("도움.py")]
    monkeypatch.setattr(disk_names, "listing", lambda folder: both)
    with pytest.raises(disk_names.Twins, match="two files named"):
        disk_names.actual(tmp_path, composed("도움.py"))


def test_a_restore_writes_under_the_name_the_disk_holds(tmp_path, monkeypatch):
    """Every computer lists a name in the form it was made with, so no listing
    is pretended here: one which the disk does not have would make a second
    file on Linux."""
    root = made(tmp_path / "p", decomposed)
    save(root, name=decomposed("매출.yaml"), job=SALES)
    first = records(root, SALES)[0]["id"]
    (root / decomposed("코드") / decomposed("도움.py")).write_text("x = 2\n")
    save(root, name=decomposed("매출.yaml"), job=SALES)
    real_put, written = history.put, []

    def put(target, data):
        written.append(target.relative_to(root.resolve()).as_posix())
        real_put(target, data)

    monkeypatch.setattr(history, "put", put)
    history.restore(root, [SALES], first)
    assert written == [decomposed("코드/도움.py")]


# Only where the file system keeps the two forms apart.


def tells_apart(folder):
    (folder / decomposed("가")).write_text("")
    found = (folder / composed("가")).exists()
    (folder / decomposed("가")).unlink()
    return not found


@pytest.fixture
def linux(tmp_path):
    if not tells_apart(tmp_path):
        pytest.skip("this file system takes both forms for one name")
    return tmp_path


def names_in(folder):
    return sorted(n for n in os.listdir(folder) if not n.isascii())


def test_record_compare_and_restore_of_decomposed_names(linux):
    root = made(linux / "p", decomposed)
    name = composed("매출.yaml")
    save(root, name=decomposed("매출.yaml"), job=SALES)
    first = records(root, SALES)[0]["id"]
    assert git(root, "status", "--porcelain").splitlines() == ["?? orders.csv"]
    assert history.status(root)["unrecorded"] == []
    code = root / decomposed("코드")
    (code / decomposed("도움.py")).write_text("x = 2\n")
    assert history.status(root)["unrecorded"] == [SALES]
    found = history.compare(root, SALES)
    assert [f["path"] for f in found["files"]] == [composed("코드/도움.py")]
    save(root, name=decomposed("매출.yaml"), job=SALES)
    assert git(root, "status", "--porcelain").splitlines() == ["?? orders.csv"]
    history.restore(root, [SALES], first)
    assert (code / decomposed("도움.py")).read_text() == "x = 1\n"
    assert names_in(code) == sorted([decomposed("단계.py"), decomposed("도움.py")])
    assert names_in(root) == sorted([decomposed("매출.yaml"), decomposed("코드")])
    assert name not in os.listdir(root)


def test_a_record_of_composed_names_finds_the_decomposed_files(linux):
    """Recorded on one computer, and the files copied from a Mac to another."""
    root = made(linux / "p", composed)
    save(root, name="매출.yaml", job=SALES)
    first = records(root, SALES)[0]["id"]
    folder = root / "코드"
    os.rename(folder / "도움.py", folder / decomposed("도움.py"))
    (folder / decomposed("도움.py")).write_text("x = 2\n")
    assert history.status(root)["unrecorded"] == [SALES]
    save(root, name="매출.yaml", job=SALES)
    history.restore(root, [SALES], first)
    assert names_in(folder) == sorted(["단계.py", decomposed("도움.py")])
    assert (folder / decomposed("도움.py")).read_text() == "x = 1\n"


def test_twins_on_the_disk_are_said_and_nothing_is_written(linux):
    root = made(linux / "p", composed)
    save(root, name="매출.yaml", job=SALES)
    (root / "코드" / decomposed("도움.py")).write_text("x = 9\n")
    found = history.status(root)
    assert "two files named" in found["problem"]["detail"]
    with pytest.raises(ValueError, match="two files named"):
        history.record(root)
