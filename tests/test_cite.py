"""split with cite: the heading and the page a piece comes from."""

import random

import pyarrow as pa
import pytest

from icebrewer import documents, engine, pipeline, preview, storage

WORDS = ["refund", "배송", "return", "환불 규칙", "Delivery", "기간", "# not", "a|b"]
# A heading as written, and the words it says.
TITLES = [
    ("Guide", "Guide"),
    ("설치 안내", "설치 안내"),
    ("**Bold** and *soft*", "Bold and soft"),
    ("`pip install` it", "pip install it"),
    ("[Docker](https://x.example/a_(b)) 쓰기", "Docker 쓰기"),
    ("![logo](a.png) Logo", "logo Logo"),
    ("snake_case_name", "snake_case_name"),
    ("`**kwargs` and __init__", "**kwargs and init"),
    ("C# and F#", "C# and F#"),
    ("1. Install", "1. Install"),
    ("Title {#anchor}", "Title"),
    (r"2 \* 3 * 4", "2 * 3 * 4"),
]


def sentence(rng):
    return " ".join(rng.choices(WORDS[:6], k=rng.randint(1, 4))) + rng.choice(".?!")


def markdown(rng):
    """A Markdown document and, for each line, what the reader would say of it:
    (text, whether it is content, the headings in force)."""
    lines, stack = [], []

    def path():
        return " > ".join(title for _, title in stack) or None

    def add(text, content):
        lines.append((text, content, path()))

    def head(level):
        written, said = rng.choice(TITLES)
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, said))
        return written

    if rng.random() < 0.2:
        for text in ["---", "title: x", "# no heading", "---"]:
            add(text, False)
    for _ in range(rng.randint(1, 14)):
        kind = rng.choice(
            ["atx", "atx", "setext", "text", "text", "fence", "blank", "list"]
        )
        if kind == "atx":
            level = rng.randint(1, 6)
            written = head(level)
            closing = rng.choice(["", " #", " ###"])
            if written.endswith("#"):
                closing = ""
            add(" " * rng.randint(0, 3) + "#" * level + " " + written + closing, False)
        elif kind == "setext":
            add("", False)
            level = rng.choice([1, 2])
            written, said = rng.choice(TITLES[:5])
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, said))
            add(written, False)
            add("=-"[level - 1] * rng.randint(1, 5), False)
        elif kind == "fence":
            mark = rng.choice(["```", "~~~", "````", "  ```", "- ```"])
            add(mark + rng.choice(["", "bash"]), True)
            inner = mark.strip("- ")
            for _ in range(rng.randint(0, 3)):
                other = "~~~" if inner[0] == "`" else "```"
                shorter = inner[:3] if len(inner) > 3 else other
                add(
                    rng.choice(["# comment", "text", "===", "---", other, shorter]),
                    True,
                )
            add("  " + inner + rng.choice(["", inner[0]]), True)
        elif kind == "blank":
            add("", False)
        elif kind == "list":
            add("", False)
            add("- " + sentence(rng), True)
            add(rng.choice(["---", "***", "_ _ _"]), False)
        else:
            add("", False)
            add(sentence(rng) + " " + sentence(rng), True)
    return lines


def expected(lines, newline, start, end):
    """The slow way: walk every line of the document."""
    offset, first, last = 0, None, None
    for text, content, path in lines:
        stop = offset + len(text) + len(newline)
        if offset < end and stop > start:
            last = path
            part = (text + newline)[max(0, start - offset) : end - offset]
            if first is None and content and part.strip():
                first = (path,)
        offset = stop
    return first[0] if first else last


def cite(rows, size, overlap=0, root=None):
    data = pa.table(
        {
            "document_id": [r[0] for r in rows],
            "path": [r[1] for r in rows],
            "text": [r[2] for r in rows],
        }
    )
    step = {"split": size, "overlap": overlap}
    plain = documents.split(data, step, root)
    cited = documents.split(data, {**step, "cite": True}, root)
    assert cited.column_names == plain.column_names + ["heading", "page"]
    # Citing changes no piece.
    assert cited.drop(["heading", "page"]).equals(plain)
    return cited.to_pylist()


def test_headings_random():
    rng = random.Random(7)
    checked = 0
    for case in range(600):
        lines = markdown(rng)
        newline = rng.choice(["\n", "\n", "\r\n"])
        text = "".join(line + newline for line, _, _ in lines)
        if not text.strip():
            continue
        for p in cite(
            [("d", "a.md", text)], rng.choice([1, 20, 80, 1000]), rng.randint(0, 2)
        ):
            want = expected(lines, newline, p["char_start"], p["char_end"])
            assert p["heading"] == want, (case, text, p)
            assert p["page"] is None
            checked += 1
    assert checked > 2000


@pytest.mark.parametrize(
    "text,heading",
    [
        ("Just text.", None),
        ("# A\n\n## B\n", "A > B"),
        ("# A\n\n### C\n\ntext", "A > C"),
        ("# A\n\ntext\n\n# Z\n\nmore", "A"),
        ("# A\n\n# Z\n\nmore", "Z"),
        ("## B\n\ntext", "B"),
        ("#hashtag\n\ntext", None),
        ("```\n# code\n```\ntext", None),
        ("```\n# never closed", None),
        ("---\nname: x\n---\ntext", None),
        ("---\n\n# A\n\n---\ntext", "A"),
        ("Two words\nand more\n===\ntext", "Two words and more"),
        ("> quote\n---\ntext", None),
        ("| a |\n---\ntext", None),
        ("﻿# A\ntext", "A"),
    ],
)
def test_heading_cases(text, heading):
    assert cite([("d", "a.md", text)], 1000)[0]["heading"] == heading


def test_only_markdown_and_pdf_are_cited():
    rows = [("a", "a.txt", "# A\ntext"), ("b", None, "# A\ntext")]
    assert [(p["heading"], p["page"]) for p in cite(rows, 1000)] == [(None, None)] * 2
    without = pa.table({"document_id": ["a"], "text": ["# A\ntext"]})
    out = documents.split(without, {"split": 9, "overlap": 0, "cite": True})
    assert out["heading"].null_count == len(out)
    assert out.schema.field("heading").type == pa.string()
    assert out.schema.field("page").type == pa.int64()


@pytest.mark.parametrize("name", ["heading", "page"])
def test_column_already_there(name):
    data = pa.table({"document_id": ["a"], "text": ["x"], name: [1]})
    documents.split(data, {"split": 9, "overlap": 0})
    with pytest.raises(ValueError, match=f"Split adds the column {name}"):
        documents.split(data, {"split": 9, "overlap": 0, "cite": True})


@pytest.fixture
def pdfs(monkeypatch):
    """A PDF is here a text file whose pages are parted by form feeds."""
    reads = []

    def pages(source, choice=None):
        payload = source if isinstance(source, bytes) else source.read_bytes()
        reads.append(1)
        return payload.decode().split("\f")

    monkeypatch.setattr(documents, "pdf_pages", pages)
    documents.PAGES.clear()
    return reads


def test_pages_random(tmp_path, pdfs):
    rng = random.Random(11)
    for case in range(300):
        pages = [
            "".join(
                rng.choice([sentence(rng) + " ", "\n\n", " "])
                for _ in range(rng.randint(0, 5))
            )
            for _ in range(rng.randint(1, 6))
        ]
        text = "\n\n".join(pages)
        if not text.strip():
            continue
        path = tmp_path / f"{case}.pdf"
        path.write_bytes("\f".join(pages).encode())
        data = documents.read(path, tmp_path)
        assert data["text"][0].as_py() == text
        if case % 2:
            documents.PAGES.clear()  # As when the text comes from a saved table.
        for p in cite(
            [("d", path.name, text)],
            rng.choice([1, 30, 200]),
            rng.randint(0, 1),
            tmp_path,
        ):
            first = p["char_start"]
            while text[first].isspace():
                first += 1
            offset = 0
            for number, page in enumerate(pages, 1):
                if first < offset + len(page):
                    break
                offset += len(page) + 2
            assert p["page"] == number, (case, pages, p)
            assert p["heading"] is None


def test_page_unknown_without_the_same_pdf(tmp_path, pdfs):
    path = tmp_path / "a.pdf"
    path.write_text("one.\ftwo.")
    documents.read(path, tmp_path)
    documents.PAGES.clear()
    assert cite([("d", "a.pdf", "changed.")], 1, root=tmp_path)[0]["page"] is None
    documents.PAGES.clear()
    path.unlink()
    assert cite([("d", "a.pdf", "one.\n\ntwo.")], 1, root=tmp_path)[0]["page"] is None


JOB = """collect:
  docs: {path: docs/*, save_raw: raw.docs}
transform:
  pieces: {from: docs, split: 1, cite: true}
serve:
  help.documents: {from: pieces, mode: upsert, key: [document_id, piece_id], replace_by: document_id}
"""


def test_job_with_saved_copy(tmp_path, pdfs):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.pdf").write_text("one.\ftwo.")
    (tmp_path / "docs" / "b.md").write_text("# Guide\n\n## 설치\n\ntext.\n")
    (tmp_path / "job.yaml").write_text(JOB)
    job = pipeline.read_pipeline(tmp_path / "job.yaml")
    report = preview.verify(job, tmp_path, tmp_path)
    assert report["ok"], report
    engine.execute(job, tmp_path)

    def table():
        rows = storage.catalog(tmp_path).load_table("help.documents").scan()
        return sorted(
            (r["path"], r["text"].strip(), r["heading"], r["page"])
            for r in rows.to_arrow().to_pylist()
        )

    first = table()
    assert ("docs/a.pdf", "two.", None, 2) in first
    assert ("docs/b.md", "text.", "Guide > 설치", None) in first
    # A new process reads the saved copy, and finds the pages again.
    documents.PAGES.clear()
    result = engine.execute(job, tmp_path, transform_only=True)
    assert result["steps"]["publish"]["updated"] == 0
    assert table() == first
    report = preview.verify(job, tmp_path, tmp_path, against=tmp_path / "job.yaml")
    assert report["ok"], report


def test_cite_in_the_job_file():
    for text, value in (("true", True), ("false", False), ("yes please", None)):
        source = JOB.replace("cite: true", f"cite: {text}")
        if value is None:
            with pytest.raises(ValueError, match="cite must be true or false"):
                pipeline.compile_graph(pipeline.parse(source))
            continue
        steps = pipeline.compile_graph(pipeline.parse(source), editor=True)["steps"]
        assert steps["pieces"]["cite"] is value
        assert pipeline.render(source, steps) == source
        steps["pieces"]["split"] = 2
        assert pipeline.render(source, steps) == source.replace("split: 1", "split: 2")
    plain = JOB.replace(", cite: true", "")
    assert (
        "cite" not in pipeline.compile_graph(pipeline.parse(plain))["steps"]["pieces"]
    )


@pytest.mark.parametrize("state", ["password", "damaged", "closed"])
def test_saved_text_needs_no_readable_file(tmp_path, monkeypatch, state):
    class Locked(Exception):
        err_code = 4

    def pages(source, choice=None):
        payload = source if isinstance(source, bytes) else source.read_bytes()
        if payload == b"damaged":
            raise OSError("not a PDF")
        if payload == b"password":
            raise Locked()
        return [payload.decode()]

    monkeypatch.setattr(documents, "pdf_pages", pages)
    documents.PAGES.clear()
    (tmp_path / "a.pdf").write_bytes(state.encode())
    if state == "closed":
        (tmp_path / "a.pdf").chmod(0)
    try:
        assert documents.page_starts("a.pdf", "saved text", tmp_path, set()) is None
    finally:
        (tmp_path / "a.pdf").chmod(0o644)


@pytest.mark.parametrize(
    "text, path",
    [
        ("# A\n<!--\n# old\n-->\nbody", "A"),
        ("# A\n<!-- # old -->\n## B\nbody", "A > B"),
        ("# A\n<pre>\n# shell\n</pre>\nbody", "A"),
        ('# A\n<!--\n```\n-->\n## B\nbody', "A > B"),
        ("## Usage <!-- omit in toc -->\nbody", "Usage"),
        ("## See `<!-- x -->`\nbody", "See <!-- x -->"),
        ("## [[Page|Alias]] and [[Other]]\nbody", "Alias and Other"),
    ],
)
def test_headings_hidden_in_html_and_wiki_links(text, path):
    start = text.index("body")
    assert documents.Headings(text).at(start, len(text)) == path


def test_a_pdf_in_many_rows_is_read_once(tmp_path, pdfs):
    (tmp_path / "a.pdf").write_text("one.\ftwo.\fthree.")
    data = pa.table(
        {
            "document_id": ["d"] * 3,
            "path": ["a.pdf"] * 3,
            "text": ["one.", "two.", "three."],
        }
    )
    out = documents.split(data, {"split": 50, "overlap": 0, "cite": True}, tmp_path)
    assert out["page"].to_pylist() == [None, None, None]
    assert len(pdfs) == 1


@pytest.mark.parametrize(
    "title, said",
    [
        ("Fixes [[#123]](https://github.com/x/y/pull/123)", "Fixes [#123]"),
        ("[[1.0.0]](https://x/y) - 2026-01-01", "[1.0.0] - 2026-01-01"),
        ("[[1]][ref] text", "[1] text"),
        ('df[["a", "b"]] and Array[[0]]', 'df[["a", "b"]] and Array[[0]]'),
        ("f()[[1]] x_[[2]]", "f()[[1]] x_[[2]]"),
        ("[[A]][[B]] then 문서[[C]]", "AB then 문서C"),
        ("![[Image]] [[Page|Alias]]", "Image Alias"),
    ],
)
def test_wiki_links_are_not_other_brackets(title, said):
    assert documents.words(title) == said


def test_a_folder_which_cannot_be_asked_leaves_page_empty(tmp_path, monkeypatch):
    def closed(path):
        raise PermissionError(13, "Permission denied", str(path))

    documents.PAGES.clear()
    monkeypatch.setattr(documents.Path, "is_file", closed)
    assert documents.page_starts("a/b.pdf", "text", tmp_path, set()) is None


@pytest.mark.parametrize(
    "text, path",
    [
        ("# T\n<!-- note -->\n## B\nbody", "T > B"),
        ("# T\n<!--\n# old\n-->\n## B\nbody", "T > B"),
        ("# T\n<!-- a\nb --> <!-- c -->\n## B\nbody", "T > B"),
        ("# T\n<!-- a --> seen\n## B\nbody", "T"),
        ("# T\n<!-- a\n--> seen\n## B\nbody", "T"),
    ],
)
def test_a_comment_begins_no_section(text, path):
    assert documents.Headings(text).at(0, len(text)) == path


def test_a_table_over_two_pages(tmp_path, pdfs):
    rows = ["".join(f"| row {p} {i} |\n" for i in range(60)) for p in (1, 2)]
    (tmp_path / "t.pdf").write_text("\f".join(rows))
    data = documents.read(tmp_path / "t.pdf", tmp_path)
    out = documents.split(
        data, {"split": 500, "overlap": 1, "cite": True}, tmp_path
    ).to_pylist()
    assert max(len(p["text"]) for p in out) <= 500
    for piece in out:
        assert piece["page"] == int(piece["text"].split()[2])
    assert {p["page"] for p in out} == {1, 2}
