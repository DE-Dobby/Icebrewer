import codecs
import os
import stat

import pytest

from icebrewer import kept, evaluation
from icebrewer.i18n import translate_error

Q = 'Fee, "return"\nhow much?'


def keep(tmp_path, question=Q, document="refund.md", name=None):
    return kept.keep(tmp_path, tmp_path, question, document, name)


def back(tmp_path, question=Q, document="refund.md", name=None):
    return kept.take_back(tmp_path, tmp_path, question, document, name)


def said(tmp_path, *args, **kwargs):
    with pytest.raises(ValueError) as error:
        keep(tmp_path, *args, **kwargs)
    message = str(error.value)
    assert translate_error(message, "ko") != message
    return message


def test_a_missing_list_is_made_and_the_row_reads_back(tmp_path):
    assert keep(tmp_path) == dict(state="saved", file="questions.csv", questions=1)
    path = tmp_path / "questions.csv"
    assert path.read_bytes().startswith(codecs.BOM_UTF8 + b"question,document\r\n")
    [found] = evaluation.read_questions(path)
    assert (found["question"], found["documents"]) == (Q, ["refund.md"])
    assert keep(tmp_path)["state"] == "already"
    assert back(tmp_path)["questions"] == 0
    assert path.read_bytes() == codecs.BOM_UTF8 + b"question,document\r\n"


@pytest.mark.parametrize(
    "written",
    [
        codecs.BOM_UTF8 + b"note,document,question\r\nx,a.md,one\r\n",
        b"note,document,question\nx,a.md,one",
        b"question,document\rone,a.md\r",
        b'question,document\n"two\r\nlines",a.md\n,\n',
    ],
)
def test_the_file_stays_as_it_was_written(tmp_path, written):
    path = tmp_path / "list.csv"
    path.write_bytes(written)
    before = len(evaluation.read_questions(path))
    keep(tmp_path, name="list.csv")
    assert path.read_bytes().startswith(written)
    assert evaluation.read_questions(path)[-1]["question"] == Q
    keep(tmp_path, "next?", name="list.csv")
    back(tmp_path, "next?", name="list.csv")
    back(tmp_path, name="list.csv")
    assert path.read_bytes() == written
    assert len(evaluation.read_questions(path)) == before


@pytest.mark.parametrize(
    "written, words",
    [
        ("질문,문서\n".encode(), "must name the columns"),
        (b"question;document\na;b\n", "must name the columns"),
        ("question,document\n환불,a.md\n".encode("cp949"), "CSV UTF-8"),
        ("question,document\na,b\n".encode("utf-16"), "CSV UTF-8"),
        (b'question,document\n"a,b\n', "quotation mark"),
    ],
)
def test_a_list_which_cannot_be_added_to_is_left_alone(tmp_path, written, words):
    path = tmp_path / "questions.csv"
    path.write_bytes(written)
    assert words in said(tmp_path)
    assert path.read_bytes() == written


def test_read_only_excel_outside_and_changed(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    path = project / "questions.csv"
    path.write_bytes(b"question,document\n")
    path.chmod(stat.S_IRUSR)
    assert "read-only" in said(project)
    path.chmod(0o640)
    lock = project / "~$questions.csv"
    lock.touch()
    assert "Excel" in said(project)
    lock.unlink()
    for name in ("../out.csv", str(tmp_path / "out.csv")):
        assert "outside the project" in said(project, name=name)
    (tmp_path / "far.csv").write_bytes(b"question,document\n")
    (project / "link.csv").symlink_to(tmp_path / "far.csv")
    assert "outside the project" in said(project, name="link.csv")
    fsync = os.fsync

    def owner_saves(number):
        path.write_bytes(b"question,document\nmine,a.md\n")
        fsync(number)

    monkeypatch.setattr(os, "fsync", owner_saves)
    assert "was changed" in said(project)
    assert path.read_bytes() == b"question,document\nmine,a.md\n"
    assert not list(project.glob(".*.tmp"))
    monkeypatch.setattr(os, "fsync", fsync)
    keep(project)
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


def test_an_edited_row_is_not_taken_out(tmp_path):
    keep(tmp_path, "one?")
    path = tmp_path / "questions.csv"
    edited = path.read_bytes().replace(b"refund.md", b"other.md")
    path.write_bytes(edited)
    with pytest.raises(ValueError, match="no longer"):
        back(tmp_path, "one?")
    assert path.read_bytes() == edited


@pytest.mark.parametrize(
    "written", [b"", codecs.BOM_UTF8, b"question,document", b"\n\n"]
)
def test_a_list_without_rows_gets_its_first_one(tmp_path, written):
    path = tmp_path / "questions.csv"
    path.write_bytes(written)
    assert keep(tmp_path, "=one, two", "a, b.md")["questions"] == 1
    [found] = evaluation.read_questions(path)
    assert (found["question"], found["documents"]) == ("=one, two", ["a, b.md"])
    assert path.read_bytes().startswith(written)


def test_messages_name_the_list_from_the_job_folder(tmp_path):
    (tmp_path / "questions.csv").write_bytes(b"wrong,columns\n")
    message = said(tmp_path)
    assert message.startswith("The first row of questions.csv must")
    assert str(tmp_path) not in message


def test_an_editor_started_without_a_file_names_files_from_the_project(tmp_path):
    """``icebrewer ui`` with no file, as a new user starts it."""
    from icebrewer import jobs, server

    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/a.md").write_text("# A\n\nWords.\n")
    listed = server.request(None, "kept_list", {"file": "q.csv"}, tmp_path)
    assert listed["file"] == "q.csv" and not listed["questions"]
    found = server.request(None, "part-files", {"path": "docs/*.md"}, tmp_path)
    assert found["files"]
    # A job which the editor names by its key is one of the project too.
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub/q.csv").write_text("question,document\n", encoding="utf-8")
    (tmp_path / "sub/job.yaml").write_text("collect:\n  a: q.csv\nserve:\n  s.t: {from: a, mode: overwrite}\n")
    key = "docs_job"
    jobs.apply(tmp_path, tmp_path / "sub/job.yaml", key, validate=False)
    assert server.job_folder(tmp_path, None, {"job": key}) == tmp_path / "sub"
