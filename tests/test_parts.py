"""Word and PowerPoint files, and reading a chosen part of a document."""

import json
import struct
import zipfile
import zlib

import pytest

from icebrewer import chosen, documents, engine, jobs, pipeline, server, storage

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
P = (
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)


def relations(*items):
    kinds = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
    return (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
        'relationships">'
        + "".join(
            f'<Relationship Id="{i}" Type="{kinds}{kind}" Target="{target}"/>'
            for i, kind, target in items
        )
        + "</Relationships>"
    )


def pack(path, parts):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        for name, data in parts.items():
            out.writestr(name, data)


def para(text, style=None, props=""):
    if style:
        props = f'<w:pStyle w:val="{style}"/>{props}'
    return (
        f"<w:p><w:pPr>{props}</w:pPr><w:r>"
        f'<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'
    )


def word(path, body, extra=None):
    styles = "".join(
        f'<w:style w:type="paragraph" w:styleId="H{i}">'
        f'<w:name w:val="heading {i}"/></w:style>'
        for i in (1, 2)
    )
    pack(
        path,
        {
            "_rels/.rels": relations(("r", "officeDocument", "word/document.xml")),
            "word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>",
            "word/_rels/document.xml.rels": relations(
                ("s", "styles", "styles.xml"),
                ("n", "numbering", "numbering.xml"),
                ("f", "footnotes", "footnotes.xml"),
            ),
            "word/styles.xml": f"<w:styles {W}>{styles}</w:styles>",
            **(extra or {}),
        },
    )


def shape(number, text, holder=None):
    holder = f'<p:ph type="{holder}"/>' if holder else ""
    body = "".join(f"<a:p><a:r><a:t>{t}</a:t></a:r></a:p>" for t in text.split("\n"))
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{number}" name="s"/><p:cNvSpPr/>'
        f"<p:nvPr>{holder}</p:nvPr></p:nvSpPr><p:spPr><a:xfrm>"
        f'<a:off x="10" y="20"/><a:ext cx="100" cy="50"/></a:xfrm></p:spPr>'
        f"<p:txBody>{body}</p:txBody></p:sp>"
    )


def deck(path, slides):
    """``slides``: (id, shapes, hidden, notes) of each."""
    parts = {"_rels/.rels": relations(("r", "officeDocument", "ppt/presentation.xml"))}
    listed, links = "", []
    for n, (slide, shapes, hidden, notes) in enumerate(slides, 1):
        listed += f'<p:sldId id="{slide}" r:id="s{n}"/>'
        links.append((f"s{n}", "slide", f"slides/slide{n}.xml"))
        show = ' show="0"' if hidden else ""
        parts[f"ppt/slides/slide{n}.xml"] = (
            f"<p:sld {P}{show}><p:cSld><p:spTree>{shapes}</p:spTree></p:cSld></p:sld>"
        )
        if notes:
            parts[f"ppt/slides/_rels/slide{n}.xml.rels"] = relations(
                ("n", "notesSlide", f"../notesSlides/notesSlide{n}.xml")
            )
            parts[f"ppt/notesSlides/notesSlide{n}.xml"] = (
                f"<p:notes {P}><p:cSld><p:spTree>{shape(2, notes, 'body')}"
                "</p:spTree></p:cSld></p:notes>"
            )
    parts["ppt/presentation.xml"] = (
        f"<p:presentation {P}><p:sldIdLst>{listed}</p:sldIdLst>"
        '<p:sldSz cx="1000" cy="500"/></p:presentation>'
    )
    parts["ppt/_rels/presentation.xml.rels"] = relations(*links)
    pack(path, parts)


CONTRACT = (
    para("계약서", "H1")
    + para("2. 기간", "H2")
    + para("1년으로 한다.")
    + "<w:tbl>"
    + "".join(
        "<w:tr>" + "".join(f"<w:tc>{para(c)}</w:tc>" for c in row) + "</w:tr>"
        for row in (["회차", "비율"], ["1차", "30%"])
    )
    + "</w:tbl>"
    + para("3. 해지", "H2")
    + para("서면으로 알린다.")
)


def text_of(root, name, choice=None):
    return chosen.read_parts(root, name, choice)


def test_word_is_read_as_markdown(tmp_path):
    note = (
        f'<w:footnotes {W}><w:footnote w:id="1">{para("각주예요.")}</w:footnote>'
        "</w:footnotes>"
    )
    numbering = (
        f'<w:numbering {W}><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0">'
        '<w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum>'
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'
    )
    listed = '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
    changed = (
        '<w:p><w:r><w:t xml:space="preserve">남는 </w:t></w:r>'
        "<w:del><w:r><w:delText>지운 </w:delText></w:r></w:del>"
        "<w:ins><w:r><w:t>더한 </w:t></w:r></w:ins>"
        "<w:hyperlink><w:r><w:t>링크</w:t></w:r></w:hyperlink>"
        '<w:r><w:footnoteReference w:id="1"/></w:r></w:p>'
    )
    boxed = (
        "<w:p><w:r><w:drawing><w:txbxContent>"
        + para("상자 글")
        + "</w:txbxContent></w:drawing></w:r></w:p>"
    )
    word(
        tmp_path / "a.docx",
        para("첫째", None, listed) + para("둘째", None, listed) + changed + boxed,
        {"word/footnotes.xml": note, "word/numbering.xml": numbering},
    )
    assert text_of(tmp_path, "a.docx")["text"] == (
        "1. 첫째\n2. 둘째\n\n남는 더한 링크[1]\n\n상자 글\n\n[1] 각주예요."
    )


def test_word_blocks_keep_their_ids_through_other_edits(tmp_path):
    word(tmp_path / "a.docx", CONTRACT)
    blocks = chosen.outline(tmp_path, "a.docx")["blocks"]
    ids = [b["id"] for b in blocks]
    assert ids[1] == "계약서 > 2. 기간"
    assert [b["type"] for b in blocks][2:4] == ["text", "table"]
    wanted = {"blocks": ["계약서 > 2. 기간", "계약서 > 3. 해지 | 서면으로 알린다."]}
    before = text_of(tmp_path, "a.docx", wanted)
    assert before["text"] == (
        "## 2. 기간\n\n1년으로 한다.\n\n| 회차 | 비율 |\n| --- | --- |\n"
        "| 1차 | 30% |\n\n서면으로 알린다."
    )
    word(
        tmp_path / "a.docx",
        para("머리말") + CONTRACT.replace("계약서<", "계약서<") + para("붙임", "H2"),
    )
    assert text_of(tmp_path, "a.docx", wanted) == before
    # Two equal headings are told apart.
    word(tmp_path / "a.docx", para("조", "H1") + para("가") + para("조", "H1"))
    assert [b["id"] for b in chosen.outline(tmp_path, "a.docx")["blocks"]] == [
        "조",
        "조 | 가",
        "조 (2)",
    ]


def test_slides(tmp_path):
    deck(
        tmp_path / "a.pptx",
        [
            (256, shape(3, "본문") + shape(2, "제목", "title"), False, "노트"),
            (257, shape(2, "숨김"), True, None),
            (258, f"<p:grpSp>{shape(4, '묶음')}</p:grpSp>", False, None),
        ],
    )
    found = chosen.outline(tmp_path, "a.pptx")
    assert [(s["id"], s["number"]) for s in found["slides"]] == [("256", 1), ("258", 3)]
    assert found["slides"][0]["boxes"][0] == dict(
        id="2", x=10, y=20, w=100, h=50, text="제목"
    )
    assert text_of(tmp_path, "a.pptx")["text"] == "제목\n\n본문\n\n묶음"
    choice = {"slides": {"256": {"without": ["3"]}}, "notes": True}
    assert text_of(tmp_path, "a.pptx", choice)["text"] == "제목\n\n노트"
    gone = {"slides": {"256": {"without": ["9"]}, "999": {}}}
    assert text_of(tmp_path, "a.pptx", gone)["missing"] == [
        "slide 999",
        "box 9 of slide 1",
    ]
    data = documents.read(tmp_path / "a.pptx", tmp_path)
    pieces = documents.split(data, {"split": 3, "overlap": 0, "cite": True}, tmp_path)
    assert pieces["page"].to_pylist() == [1, 1, 3]


def test_dragged_text_and_headings(tmp_path):
    text = "# T\r\n\r\n## A\r\n\r\nfirst\r\n\r\n## B\r\n\r\nsame.\r\n\r\n## A\r\n\r\nsame.\r\n"
    (tmp_path / "a.md").write_bytes(text.encode())
    assert [h["path"] for h in chosen.outline(tmp_path, "a.md")["headings"]] == [
        "T",
        "T > A",
        "T > B",
        "T > A (2)",
    ]
    parts = [{"heading": "T > A"}, {"text": "same.", "before": "## B\n\n"}]
    assert text_of(tmp_path, "a.md", {"parts": parts})["text"] == (
        "## A\n\nfirst\n\nsame."
    )
    # Which of two equal passages was meant cannot be told.
    assert text_of(tmp_path, "a.md", {"parts": [{"text": "same."}]})["missing"] == [
        "text 1"
    ]


@pytest.mark.parametrize(
    "data, said",
    [
        (b"not a zip", "may be damaged or in the old format"),
        (b"\xd0\xcf\x11\xe0 old", "may be damaged or in the old format"),
        (
            b"\xd0\xcf\x11\xe0" + "EncryptedPackage".encode("utf-16-le"),
            "needs a password",
        ),
    ],
)
def test_files_which_cannot_be_read(tmp_path, data, said):
    (tmp_path / "a.docx").write_bytes(data)
    with pytest.raises(ValueError, match=said):
        documents.read(tmp_path / "a.docx", tmp_path)


def test_entities_and_huge_parts_are_refused(tmp_path, monkeypatch):
    bomb = (
        '<!DOCTYPE d [<!ENTITY a "aaaaaaaaaa">]>'
        f"<w:document {W}><w:body>{para('&a;')}</w:body></w:document>"
    )
    word(tmp_path / "a.docx", "", {"word/document.xml": bomb})
    with pytest.raises(ValueError, match="damaged"):
        documents.read(tmp_path / "a.docx", tmp_path)
    word(tmp_path / "b.docx", para("x" * 1000))
    monkeypatch.setattr("icebrewer.office.PART_LIMIT", 500)
    with pytest.raises(ValueError, match="too large"):
        documents.read(tmp_path / "b.docx", tmp_path)
    monkeypatch.undo()
    word(tmp_path / "c.docx", "")
    with pytest.raises(ValueError, match="no text"):
        documents.read(tmp_path / "c.docx", tmp_path)


def lines_pdf(path, lines, rotate=0, crop=None):
    """Lines 20 apart on a page of 300 by 300, shown upright also when turned."""
    from pypdf import PdfWriter
    from pypdf.generic import (
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
        RectangleObject,
    )

    writer = PdfWriter()
    page = writer.add_blank_page(300, 300)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {NameObject("/F1"): writer._add_object(font)}
            )
        }
    )
    turn = {0: "1 0 0 1 0 0", 90: "0 1 -1 0 300 0"}[rotate]
    content = DecodedStreamObject()
    content.set_data(
        f"q {turn} cm ".encode()
        + b" ".join(
            b"BT /F1 12 Tf 10 %d Td (%s) Tj ET" % (200 - 20 * i, line.encode())
            for i, line in enumerate(lines)
        )
        + b" Q"
    )
    page[NameObject("/Contents")] = writer._add_object(content)
    if rotate:
        page.rotate(rotate)
    if crop:
        page.cropbox = RectangleObject(crop)
    writer.write(path)


LINES = ["HEADER", "first body line", "second co-", "operation here", "12"]


@pytest.mark.parametrize("rotate", [0, 90])
def test_a_box_takes_whole_lines(tmp_path, rotate):
    pytest.importorskip("pypdf")
    pytest.importorskip("pypdfium2")
    lines_pdf(tmp_path / "a.pdf", LINES, rotate)
    # The box cuts through the header above its middle and through the words.
    choice = {"box": [0, 0.35, 0.2, 0.55]}
    assert text_of(tmp_path, "a.pdf", choice)["text"] == (
        "first body line\nsecond cooperation"
    )
    assert text_of(tmp_path, "a.pdf", {"box": [0, 0, 1, 0.34]})["text"] == "HEADER"
    pages = {"box": [0, 0, 1, 1], "pages": {"1": [], "3": [[0, 0, 1, 1]]}}
    assert text_of(tmp_path, "a.pdf", pages) == dict(text="", missing=["page 3"])


def test_a_box_on_a_cropped_page(tmp_path):
    pytest.importorskip("pypdf")
    pytest.importorskip("pypdfium2")
    lines_pdf(tmp_path / "a.pdf", LINES, crop=[0, 100, 200, 220])
    assert text_of(tmp_path, "a.pdf", {"box": [0, 0, 1, 0.2]})["text"] == "HEADER"


def test_the_picture_of_a_page(tmp_path):
    pytest.importorskip("pypdf")
    pytest.importorskip("pypdfium2")
    lines_pdf(tmp_path / "a.pdf", LINES)
    picture = chosen.page_image(tmp_path, "a.pdf", 1, 150)
    assert picture.startswith(b"\x89PNG")
    width, height = struct.unpack(">II", picture[16:24])
    assert (width, height) == (150, 150)
    size = struct.unpack(">I", picture[33:37])[0]
    pixels = zlib.decompress(picture[41 : 41 + size])
    assert len(pixels) == height * (1 + width * 3) and len(set(pixels)) > 2
    assert chosen.outline(tmp_path, "a.pdf") == dict(
        kind="pdf", pages=1, size=[300.0, 300.0]
    )
    with pytest.raises(ValueError, match="damaged"):
        chosen.page_image(tmp_path, "a.pdf", 2, 150)


def test_only_files_of_the_project(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (tmp_path / "out.md").write_text("secret")
    (project / "link.md").symlink_to(tmp_path / "out.md")
    for name in ("../out.md", "link.md", str(tmp_path / "out.md")):
        with pytest.raises(ValueError, match="file of the project"):
            chosen.outline(project, name)


@pytest.mark.parametrize(
    "parts",
    [
        {"a.pdf": {"box": [0, 0, 2, 1]}},
        {"a.pdf": {"box": [1, 0, 0, 1]}},
        {"a.pdf": {"blocks": ["x"]}},
        {"a.docx": {"blocks": []}},
        {"a.md": {"parts": [{"text": ""}]}},
        {"a.csv": {"parts": [{"heading": "x"}]}},
    ],
)
def test_a_choice_which_cannot_be_used(parts):
    text = json.dumps({"collect": {"d": {"path": "docs/*", "parts": parts}}})
    with pytest.raises(ValueError, match="choice of parts"):
        pipeline.compile_graph(pipeline.parse(text), editor=False)


JOB = """collect:
  docs:
    path: docs/*.docx
    parts:
      docs/a.docx: {blocks: ["계약서 > 3. 해지"]}
transform:
  pieces: {from: docs, split: 500}
serve:
  help.pieces: {from: pieces, mode: overwrite}
"""


def test_a_job_reads_the_chosen_part(tmp_path):
    (tmp_path / "docs").mkdir()
    word(tmp_path / "docs" / "a.docx", CONTRACT)
    path = tmp_path / "job.yaml"
    path.write_text(JOB, encoding="utf-8")

    def run():
        engine.execute(pipeline.read_pipeline(path), tmp_path)
        return storage.catalog(tmp_path).load_table("help.pieces").scan().to_arrow()

    first = run()
    assert first["text"].to_pylist() == ["## 3. 해지\n\n서면으로 알린다."]
    word(tmp_path / "docs" / "a.docx", CONTRACT.replace("3. 해지", "3. 종료"))
    with pytest.raises(ValueError, match="Cannot find 계약서 > 3. 해지") as error:
        run()
    assert chosen.missing_parts(error.value) == dict(
        file="docs/a.docx", parts=["계약서 > 3. 해지"]
    )
    kept = storage.catalog(tmp_path).load_table("help.pieces").scan().to_arrow()
    assert kept.equals(first)
    path.write_text(JOB.replace("docs/a.docx:", "docs/gone.docx:"), encoding="utf-8")
    with pytest.raises(ValueError, match="docs/gone.docx, which is not among"):
        run()


def test_another_choice_is_another_document_for_only_new(tmp_path):
    (tmp_path / "docs").mkdir()
    word(tmp_path / "docs" / "a.docx", CONTRACT)
    path = tmp_path / "job.yaml"
    text = JOB.replace("    path:", "    only_new: true\n    path:").replace(
        "mode: overwrite", "mode: append"
    )
    path.write_text(text, encoding="utf-8")
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    path.write_text(text.replace("3. 해지", "2. 기간"), encoding="utf-8")
    with pytest.raises(ValueError, match="Previously loaded file changed"):
        engine.execute(pipeline.read_pipeline(path), tmp_path)


def test_the_editor_keeps_the_choice(tmp_path):
    job = pipeline.parse(JOB)
    graph = pipeline.compile_graph(job, editor=True)
    assert graph["steps"]["docs"]["parts"]
    kept = pipeline.compile_graph(
        pipeline.parse(pipeline.dump(pipeline.encode(graph["steps"], job))),
        editor=True,
    )
    assert kept["steps"]["docs"]["parts"] == graph["steps"]["docs"]["parts"]


def test_server_actions(tmp_path):
    (tmp_path / "docs").mkdir()
    word(tmp_path / "docs" / "a.docx", CONTRACT)
    path = tmp_path / "job.yaml"
    path.write_text(JOB, encoding="utf-8")
    ask = lambda action, **body: server.request(path, action, body)
    assert ask("part-files", path="docs/*") == dict(files=["docs/a.docx"])
    assert ask("outline", path="docs/a.docx")["kind"] == "docx"
    assert ask("read-parts", path="docs/a.docx", choice=None)["text"].startswith("# ")


def test_the_run_of_the_editor_names_the_missing_part(tmp_path):
    (tmp_path / "docs").mkdir()
    word(tmp_path / "docs" / "a.docx", CONTRACT)
    path = tmp_path / "job.yaml"
    path.write_text(JOB, encoding="utf-8")
    jobs.apply(tmp_path, path)
    word(tmp_path / "docs" / "a.docx", CONTRACT.replace("3. 해지", "3. 종료"))
    with pytest.raises(ValueError) as error:
        jobs.run(tmp_path, "job")
    assert chosen.missing_parts(error.value) == dict(
        file="docs/a.docx", parts=["계약서 > 3. 해지"]
    )
    # The names of parts are text of the document: not in the history.
    assert "해지" not in str(jobs.logs(tmp_path, "job"))
    [run] = jobs.logs(tmp_path, "job")
    assert "해지" not in str(jobs.logs(tmp_path, "job", run["run_id"]))


def test_a_box_written_in_a_job_file_is_taken():
    job = (
        "collect:\n  docs:\n    path: docs/*\n    parts:\n"
        "      docs/a.pdf: {box: [0.1, 0, 0.9, 0.95]}\n"
        "serve:\n  a.b: {from: docs, mode: append}\n"
    )
    steps = pipeline.compile_graph(pipeline.parse(job), editor=True)["steps"]
    assert steps["docs"]["parts"]["docs/a.pdf"] == {"box": [0.1, 0.0, 0.9, 0.95]}


def test_a_job_cites_the_slides_of_the_chosen_part(tmp_path):
    (tmp_path / "docs").mkdir()
    slides = [(256, shape(2, "one"), False, None), (257, shape(2, "two"), False, None)]
    deck(tmp_path / "docs" / "a.pptx", slides)
    path = tmp_path / "job.yaml"
    path.write_text(
        "collect:\n  docs:\n    path: docs/*.pptx\n"
        '    parts: {docs/a.pptx: {slides: {"257": {}}}}\n'
        "transform:\n  pieces: {from: docs, split: 3, cite: true}\n"
        "serve:\n  help.pieces: {from: pieces, mode: overwrite}\n"
    )
    documents.PAGES.clear()
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    table = storage.catalog(tmp_path).load_table("help.pieces").scan().to_arrow()
    assert table.select(["text", "page"]).to_pylist() == [{"text": "two", "page": 2}]
    # A later read of another step must not use this step's choice.
    whole = path.read_text().replace(
        '    parts: {docs/a.pptx: {slides: {"257": {}}}}\n', ""
    )
    path.write_text(whole)
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    table = storage.catalog(tmp_path).load_table("help.pieces").scan().to_arrow()
    assert table["page"].to_pylist() == [1, 2]


def test_xml_nested_without_end_and_a_start_out_of_measure(tmp_path):
    deep = "<w:sdt>" * 5000 + para("x") + "</w:sdt>" * 5000
    word(tmp_path / "a.docx", deep)
    with pytest.raises(ValueError, match="damaged"):
        documents.read(tmp_path / "a.docx", tmp_path)
    numbering = (
        f'<w:numbering {W}><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0">'
        '<w:start w:val="999999999999"/><w:numFmt w:val="upperRoman"/>'
        '<w:lvlText w:val="%1."/></w:lvl></w:abstractNum>'
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'
    )
    listed = '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
    word(
        tmp_path / "b.docx", para("x", None, listed), {"word/numbering.xml": numbering}
    )
    assert documents.read(tmp_path / "b.docx", tmp_path)["text"][0].as_py()
