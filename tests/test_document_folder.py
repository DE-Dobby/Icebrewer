"""One file step which reads every kind of document of a folder."""

import pytest
from test_parts import para, word
from test_unreadable import pdf

from icebrewer import files, i18n, jobs, pipeline, retrieval, run_date, storage

ENDINGS = "{md,markdown,txt,pdf,docx,pptx}"
JOB = """collect:
  documents: {path: "docs/*.%s", unreadable: skip}
transform:
  pieces: {from: documents, split: 500}
serve:
  help.documents:
    from: pieces
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    remove_missing: 20%%
""" % ENDINGS


def project(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    for name in "abcde":
        (docs / f"{name}.md").write_text(f"The words of {name}.\n")
    (docs / "f.txt").write_text("The only plain text.\n")
    # None of these is a document.
    for name in ("old.hwp", "~$open.docx", ".hidden.md", "picture.png"):
        (docs / name).write_bytes(b"x")
    (tmp_path / "job.yaml").write_text(JOB)
    return docs


def run(root, **options):
    return jobs.run(root, root / "job.yaml", **options)


def loaded(root):
    table = storage.catalog(root).load_table("help.documents")
    return sorted(set(table.scan().to_arrow()["path"].to_pylist()))


MARKDOWN = [f"docs/{name}.md" for name in "abcde"]


def test_the_last_file_of_a_kind_goes_and_a_new_kind_comes(tmp_path):
    docs = project(tmp_path)
    run(tmp_path)
    assert loaded(tmp_path) == [*MARKDOWN, "docs/f.txt"]
    (docs / "f.txt").unlink()
    run(tmp_path)
    assert loaded(tmp_path) == MARKDOWN
    word(docs / "g.DOCX", para("The first Word file."))
    run(tmp_path)
    assert loaded(tmp_path) == [*MARKDOWN, "docs/g.DOCX"]


def test_a_folder_with_no_document_left_stops_and_keeps_the_table(tmp_path):
    docs = project(tmp_path)
    run(tmp_path)
    before = loaded(tmp_path)
    for path in [*docs.glob("*.md"), docs / "f.txt"]:
        path.unlink()
    with pytest.raises(ValueError, match="No files match"):
        run(tmp_path)
    # The same for a folder which is not there, as an unmounted disk.
    docs.rename(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="No files match"):
        run(tmp_path)
    assert loaded(tmp_path) == before


def test_a_broken_document_among_them_is_left_out_and_named(tmp_path):
    docs = project(tmp_path)
    pdf(docs / "good.pdf", "Refunds take seven days.")
    (docs / "broken.pdf").write_bytes(b"%PDF-1.4 broken")
    result = run(tmp_path)
    assert loaded(tmp_path) == [*MARKDOWN, "docs/f.txt", "docs/good.pdf"]
    assert "docs/broken.pdf" in str(result)


def test_a_failed_run_is_resumed(tmp_path, monkeypatch):
    project(tmp_path)
    load = storage.load

    def fail(*args, **options):
        raise ValueError("the disk is full")

    monkeypatch.setattr(storage, "load", fail)
    with pytest.raises(ValueError, match="the disk is full"):
        run(tmp_path, run_id="first")
    monkeypatch.setattr(storage, "load", load)
    assert run(tmp_path, resume=True)["run_id"] == "first"
    assert loaded(tmp_path) == [*MARKDOWN, "docs/f.txt"]


def test_a_run_date_beside_the_endings_keeps_its_meaning(tmp_path):
    for name in ("2026-01-02.md", "2026-01-02.txt", "2026-01-03.md"):
        (tmp_path / name).write_text("Words.\n")
    step = engine_step("{run_date}.{md,txt}")
    with run_date.bound(run_date.parse({"days_ago": 0}), "2026-01-02"):
        found = files.matches(files.pattern_for(tmp_path, step["path"]), tmp_path)
    assert [p.name for p in found] == ["2026-01-02.md", "2026-01-02.txt"]


def engine_step(path):
    doc = pipeline.parse(f'collect:\n  d: {{path: "{path}"}}\n')
    return pipeline.compile_graph(doc, editor=True)["steps"]["d"]


@pytest.mark.parametrize(
    "path, said",
    [
        ("s3://bucket/docs/*.{md,txt}", "on S3"),
        ("data/*.{csv,parquet}", "Only the endings of documents"),
        ("data/*.{md,csv}", "Only the endings of documents"),
    ],
)
def test_endings_which_cannot_be_read_as_one_are_refused(path, said):
    with pytest.raises(ValueError, match=said) as refused:
        engine_step(path)
    assert i18n.translate_error(str(refused.value), "ko") != str(refused.value)


@pytest.mark.parametrize(
    "path, lang, said",
    [
        ("a.PPTX", "en", "a.PPTX · slide 2"),
        ("a.pptx", "ko", "a.pptx · 슬라이드 2"),
        ("a.pdf", "en", "a.pdf · p. 2"),
        ("a.pdf", "ko", "a.pdf · 2쪽"),
    ],
)
def test_a_slide_is_not_called_a_page(path, lang, said):
    assert retrieval.source(dict(path=path, page=2), i18n.strings(lang)) == said
