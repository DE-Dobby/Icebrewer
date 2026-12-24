"""unreadable: skip, and which documents went in."""

import json
import os
import sys

import pytest

from icebrewer import cli, pipeline, storage

JOB = """collect:
  docs:
    path: docs/*
    unreadable: skip
transform:
  pieces: {from: docs, split: 1}
serve:
  help.documents:
    from: pieces
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    remove_missing: true
"""


def pdf(path, *pages, password=None):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(width=612, height=792)
        if not text:
            continue
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        resources = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        page[NameObject("/Resources")] = resources
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    if password:
        writer.encrypt(password, algorithm="RC4-128")
    with open(path, "wb") as out:
        writer.write(out)


def bad_folder(docs):
    """One document of each bad kind among good ones."""
    docs.mkdir()
    pdf(docs / "good.pdf", "Refunds take seven days.")
    pdf(docs / "scan.pdf", "")
    pdf(docs / "locked.pdf", "Secret.", password="secret")
    (docs / "damaged.pdf").write_bytes(b"%PDF-1.4 broken")
    (docs / "latin.txt").write_bytes(b"caf\xe9")
    (docs / "empty.md").write_text("  \n")
    (docs / "kept.md").write_text("Call us on weekdays. Shipping is free.")
    (docs / "gone.md").write_text("Old notice.")
    (docs / "old-name.md").write_text("Coupons end in May.")
    (docs / "private.md").write_text("Private.")
    (docs / "private.md").chmod(0)


BAD = ["damaged.pdf", "empty.md", "latin.txt", "locked.pdf", "private.md", "scan.pdf"]


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def call(capsys, *args):
    code = 0
    try:
        sys.argv = ["icebrewer", *args, "--root", "."]
        code = cli.main() or 0
    except SystemExit as exc:
        code = exc.code
    out = capsys.readouterr()
    return code, out.out + out.err


def report(capsys, command):
    code, out = call(capsys, command, "help.yaml", "--json")
    data = json.JSONDecoder().raw_decode(out, out.index("{"))[0]
    return code, data


def documents(data):
    step = next(s for s in data["steps"].values() if "documents" in s)
    found = step["documents"]
    return found, {
        d["name"].removeprefix("docs/"): (d["state"], d["pieces"])
        for d in found["list"]
    }


def held(root):
    table = storage.catalog(root).load_table("help.documents")
    rows = table.scan().to_arrow().to_pylist()
    return sorted((r["path"], r["text"]) for r in rows), (
        table.current_snapshot().snapshot_id
    )


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0, reason="needs file permissions"
)
def test_a_folder_of_bad_documents(project, capsys):
    bad_folder(project / "docs")
    (project / "help.yaml").write_text(JOB)

    code, data = report(capsys, "verify")
    assert not code, data
    found, listed = documents(data)
    assert (found["new"], found["unreadable"]) == (4, 6), found

    code, data = report(capsys, "run")
    assert not code, data
    found, listed = documents(data)
    assert [d["name"].removeprefix("docs/") for d in found["list"][:6]] == BAD
    assert (found["total"], found["new"]) == (10, 4)
    assert all(listed[name] == ("unreadable", 0) for name in BAD)
    first, _ = held(project)

    # One good file is now damaged, one deleted, one renamed, one repaired.
    kept = [row for row in first if row[0] == "docs/good.pdf"]
    (project / "docs/good.pdf").write_bytes(b"%PDF-1.4 broken")
    (project / "docs/gone.md").unlink()
    (project / "docs/old-name.md").rename(project / "docs/new-name.md")
    pdf(project / "docs/scan.pdf", "Now it has text.")
    code, data = report(capsys, "run")
    assert not code, data
    found, listed = documents(data)
    assert listed["good.pdf"] == ("unreadable", len(kept))
    assert listed["gone.md"][0] == listed["old-name.md"][0] == "removed"
    assert listed["new-name.md"][0] == listed["scan.pdf"][0] == "new"
    assert listed["kept.md"][0] == "same"
    assert (found["removed"], found["new"], found["same"]) == (2, 2, 1)
    rows, _ = held(project)
    assert set(kept) <= set(rows)

    code, out = call(capsys, "run", "help.yaml")
    assert not code, out
    assert "Documents: 9 · new 0 · changed 0 · same 3 · removed 0" in out
    assert "docs/good.pdf: Cannot read this PDF" in out

    # A new split setting changes every document which can be read.
    (project / "help.yaml").write_text(JOB.replace("split: 1", "split: 500"))
    code, data = report(capsys, "run")
    assert not code, data
    found, listed = documents(data)
    assert listed["kept.md"] == ("changed", 1)
    assert (found["same"], found["unreadable"]) == (2, 6), found

    # A load which writes the table anew would lose the damaged one.
    before = held(project)
    anew = JOB.split("    mode: upsert")[0] + "    mode: overwrite\n"
    (project / "help.yaml").write_text(anew)
    for command in ("verify", "run"):
        code, out = call(capsys, command, "help.yaml")
        assert code and "would lose what it holds of docs/good.pdf" in out, out
    assert held(project) == before

    code, out = call(capsys, "--lang", "ko", "verify", "help.yaml")
    assert "못 읽" in out or "사라질" in out, out


def test_stop_is_the_default_and_one_reason_for_all_stops(project, capsys):
    docs = project / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("Text.")
    (docs / "b.txt").write_bytes(b"caf\xe9")
    stop = JOB.replace("    unreadable: skip\n", "")
    (project / "help.yaml").write_text(stop)
    code, out = call(capsys, "run", "help.yaml")
    assert code and "not UTF-8" in out, out

    (docs / "a.md").unlink()
    (project / "help.yaml").write_text(JOB)
    for command in ("verify", "run"):
        code, out = call(capsys, command, "help.yaml")
        assert code and "None of the documents can be read. docs/b.txt" in out, out
    code, out = call(capsys, "--lang", "ko", "run", "help.yaml")
    assert "하나도 없어요" in out and "UTF-8" in out, out


@pytest.mark.parametrize("other", ["only_new", "save_raw"])
def test_settings_which_would_lose_a_document_are_refused(project, capsys, other):
    (project / "docs").mkdir()
    (project / "docs/a.md").write_text("Text.")
    value = "true" if other == "only_new" else "raw.docs"
    job = JOB.replace("unreadable: skip", f"unreadable: skip\n    {other}: {value}")
    job = job.replace("    remove_missing: true\n", "")
    (project / "help.yaml").write_text(job)
    code, out = call(capsys, "run", "help.yaml")
    assert code and f"unreadable: skip does not work with {other}" in out, out


def test_the_yaml_of_the_editor_keeps_the_setting():
    data = pipeline.source({"path": "docs/*", "unreadable": "skip"})
    assert data["unreadable"] == "skip"
    with pytest.raises(ValueError, match="stop or skip"):
        pipeline.source({"path": "docs/*", "unreadable": "no"})


UNION = """collect:
  notes:
    path: notes/*.md
    unreadable: skip
  docs:
    path: docs/*.txt
    unreadable: skip
transform:
  both:
    from: [notes, docs]
    sql: SELECT * FROM notes UNION ALL SELECT * FROM docs
  pieces: {from: both, split: 500}
serve:
  help.documents:
    from: pieces
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    remove_missing: true
"""


def test_several_patterns_one_of_them_wholly_unreadable(project, capsys):
    for folder in ("notes", "docs"):
        (project / folder).mkdir()
    (project / "notes/a.md").write_text("A note.")
    (project / "docs/b.txt").write_text("A document.")
    (project / "help.yaml").write_text(UNION)
    code, out = call(capsys, "run", "help.yaml")
    assert not code, out
    (project / "docs/b.txt").write_bytes(b"caf\xe9")
    code, data = report(capsys, "run")
    assert not code, data
    found, _ = documents(data)
    assert (found["unreadable"], found["same"], found["removed"]) == (1, 1, 0)
    assert [p for p, _ in held(project)[0]] == ["docs/b.txt", "notes/a.md"]


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0, reason="needs file permissions"
)
def test_append_goes_on_past_a_file_without_permission(project, capsys):
    (project / "docs").mkdir()
    (project / "docs/a.md").write_text("Text.")
    (project / "docs/b.md").write_text("Private.")
    (project / "docs/b.md").chmod(0)
    job = JOB.split("    mode: upsert")[0] + "    mode: append\n"
    (project / "help.yaml").write_text(job)
    for _ in range(2):
        code, out = call(capsys, "run", "help.yaml")
        assert not code, out
    assert "Documents which cannot be read: 1" in out
    assert "docs/b.md: No permission to read this document" in out
