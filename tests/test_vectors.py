import os
import random
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest

from icebrewer import (
    documents,
    engine,
    i18n,
    pipeline,
    preview,
    server,
    storage,
    vectors,
)
from icebrewer.retrieval import search
from previews import previewed

JOB = """collect:
  docs: docs/*.md
transform:
  pieces: {from: docs, split: 7, overlap: 0}
  vectors: {from: pieces, embed: text}
serve:
  help.documents: {from: vectors, mode: upsert, key: [document_id, piece_id], replace_by: document_id}
"""


def test_telemetry_disabled_before_vector_imports(tmp_path):
    # A fresh interpreter avoids inheriting already imported dependencies.
    env = dict(os.environ, HOME=str(tmp_path), XDG_CACHE_HOME=str(tmp_path))
    env.update(ORT_DISABLE_TELEMETRY="0", HF_HUB_DISABLE_TELEMETRY="0")
    script = """
import os
import random
import sys
from icebrewer import vectors

assert not {"onnxruntime", "tokenizers", "huggingface_hub"}.intersection(sys.modules)
assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"
assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
"""
    subprocess.run([sys.executable, "-c", script], env=env, check=True)


@pytest.fixture
def calls(monkeypatch):
    calls = []

    def encode(model, batch):
        calls.extend(batch)
        return [
            [float("환불" in t), float("환불" not in t)] + [0.0] * 382 for t in batch
        ]

    monkeypatch.setattr(vectors, "NEW", vectors.E5)
    monkeypatch.setattr(vectors, "encode", encode)
    monkeypatch.setattr(
        vectors,
        "tokenizer",
        lambda model, preview=False: SimpleNamespace(encode=lambda t: SimpleNamespace(ids=t)),
    )
    return calls


def test_lossless(tmp_path):
    text = "안녕!  Hi.\r\n\r\n아주 긴 문장이 여기에 있습니다. 끝!"
    path = tmp_path / "doc.txt"
    path.write_bytes(text.encode())
    data = documents.read(path, tmp_path)
    pieces = documents.split(data, {"split": 6, "overlap": 0}).to_pylist()
    assert "".join(p["text"] for p in pieces) == text
    assert len(pieces) == 4
    for i, p in enumerate(pieces):
        assert text[p["char_start"] : p["char_end"]] == p["text"]
        assert p["position"] == i
    spans = list(documents.spans(text, 6, 1))
    assert spans[1] == (0, pieces[1]["char_end"])
    assert spans[-1][1] == len(text)
    path.write_text("다른 글!  " + text)
    updated = documents.split(
        documents.read(path, tmp_path), {"split": 6, "overlap": 0}
    )
    assert updated["piece_id"][-1].as_py() == pieces[-1]["piece_id"]


def test_rows_of_one_document():
    rng = random.Random(3)
    for case in range(300):
        rows = [
            (rng.choice("abc"), None, rng.choice(["x. y. x.", "x.", "환불. x. 환불."]))
            for _ in range(rng.randint(1, 7))
        ]
        data = pa.table(
            {"document_id": [r[0] for r in rows], "text": [r[2] for r in rows]}
        )
        got = documents.split(data, {"split": 1, "overlap": 0}).to_pylist()
        ids = [p["piece_id"] for p in got]
        assert len(set(ids)) == len(ids), case
        seen, position, want = {}, {}, []
        for doc, _, text in rows:
            for piece in documents.spans(text, 1, 0):
                piece = text[slice(*piece)]
                count = seen.get((doc, piece), 0)
                seen[doc, piece] = count + 1
                position[doc] = position.get(doc, -1) + 1
                want.append(
                    (documents.digest(f"{doc}:{count}:{piece}"), position[doc], piece)
                )
        assert [(p["piece_id"], p["position"], p["text"]) for p in got] == want


def test_pdf(monkeypatch, tmp_path):
    pytest.importorskip("pypdfium2")
    pages = [""]
    monkeypatch.setattr(documents, "pdf_pages", lambda source: pages)
    with pytest.raises(ValueError, match="extractable"):
        documents.read(tmp_path / "scan.pdf", tmp_path)
    pages[0] = "글"
    assert documents.read(tmp_path / "scan.pdf", tmp_path)["text"][0].as_py() == "글"


def test_job(tmp_path, calls):
    path = tmp_path / "job.yaml"
    path.write_text(JOB)
    (tmp_path / "docs").mkdir()
    doc = tmp_path / "docs" / "a.md"
    doc.write_text("환불 규칙. Delivery time.")
    (doc.parent / "b.md").write_text("Delivery time.")
    job = pipeline.read_pipeline(path)
    steps = pipeline.compile_graph(pipeline.parse(JOB), editor=True)["steps"]
    report = previewed(path, {"steps": steps, **server.request(path, "revision", {})})
    assert report["ok"], report
    assert report["results"]["pieces"]["rows"] == 3
    assert report["results"]["vectors"]["account"]["embedded"] == 2
    assert calls == []
    engine.execute(job, tmp_path)
    assert sorted(calls) == ["passage: Delivery time.", "passage: 환불 규칙. "]
    report = preview.verify(job, tmp_path, tmp_path)
    assert report["targets"]["help.documents"]["unchanged"] == 3
    assert report["steps"]["vectors"]["account"]["skipped"] == 3
    doc.write_text("환불 변경.")
    engine.execute(job, tmp_path)
    assert calls[2:] == ["passage: 환불 변경."]
    cat = storage.catalog(tmp_path)
    data = cat.load_table("help.documents").scan().to_arrow()
    assert sorted(data["text"].to_pylist()) == ["Delivery time.", "환불 변경."]
    assert data["vector"].type.value_type == pa.float32()
    hits = server.request(path, "search", {"table": "help.documents", "query": "환불"})
    assert hits["hits"][0]["text"] == "환불 변경."
    assert calls[-1] == "query: 환불"
    for name, value in [
        ("vector_revision", "bad"),
        ("vector_dimension", 12),
        ("vector_model", "other"),
        ("vector", [1.0]),
    ]:
        with pytest.raises(ValueError, match="Incompatible"):
            vectors.validate(
                data.set_column(
                    data.schema.get_field_index(name), name, pa.array([value] * 2)
                )
            )


def test_table(tmp_path, calls):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("shop")
    data = pa.table({"body": ["hello", "안녕"]})
    cat.create_table("shop.reviews", data.schema).append(data)
    job = pipeline.compile_graph(
        pipeline.parse("""collect:
  reviews: {table: shop.reviews}
transform:
  vectors: {from: reviews, embed: body}
serve:
  shop.indexed: {from: vectors, mode: append}
""")
    )
    engine.execute(job, tmp_path)
    assert len(calls) == 2
    engine.execute(job, tmp_path)
    assert len(calls) == 2
    assert len(search(cat, "shop.indexed", "hi", 1)) == 1


@pytest.mark.parametrize("value", [None, "  ", 42, "a" * 512])
def test_invalid(value, calls):
    with pytest.raises(ValueError, match="row 1"):
        vectors.embed(
            pa.table({"msg": [value]}),
            {"v": {"type": "embed", "embed": "msg"}},
            "v",
            None,
            {},
        )
    assert not calls


def test_asset_pin_and_offline(tmp_path, monkeypatch):
    import hashlib
    import io

    monkeypatch.setattr(vectors.Path, "home", lambda: tmp_path)
    monkeypatch.setitem(
        vectors.E5.files, "model.onnx", ("onnx/model.onnx", hashlib.sha256(b"test").hexdigest())
    )
    urls = []

    def download(url, **kwargs):
        urls.append(url)
        return io.BytesIO(b"test")

    monkeypatch.setattr(vectors.urllib.request, "urlopen", download)
    path = vectors.asset(vectors.E5, "model.onnx")
    assert path == vectors.asset(vectors.E5, "model.onnx")
    assert urls == [
        f"https://huggingface.co/{vectors.E5.name}/resolve/{vectors.E5.revision}/onnx/model.onnx"
    ]
    vectors.Path(path).write_bytes(b"bad")
    with pytest.raises(ValueError, match="checksum"):
        vectors.asset(vectors.E5, "model.onnx")


def test_tracked_union_database_and_notification_privacy(tmp_path, calls, monkeypatch):
    from icebrewer import database, jobs, notify

    path = tmp_path / "index.yaml"
    path.write_text("""notify: {on: [failure], to: local}
collect:
  docs: {path: '*.md', only_new: true}
  reviews: {connection: local, table: reviews}
transform:
  all_docs: {union: [docs, reviews], missing: null}
  pieces: {from: all_docs, split: 12}
  indexed: {from: pieces, embed: text}
serve:
  help.docs: {from: indexed, mode: upsert, key: [document_id, piece_id], replace_by: document_id}
""")
    secret = "private-document"
    text = ["private-review. Old sentence."]
    monkeypatch.setattr(
        database, "read", lambda *args: pa.table({"document_id": ["db"], "text": text})
    )
    sent = []
    monkeypatch.setattr(
        notify, "deliver", lambda name, summary: sent.append(summary) or True
    )
    (tmp_path / "first.md").write_text(secret)
    jobs.apply(tmp_path, path)
    assert calls == []
    assert preview.run(tmp_path, "index", None)["ok"]
    jobs.run(tmp_path, "index", "first")
    assert (
        jobs.run(tmp_path, "index", "skip")["steps"]["publish"]["outcome"]
        == "no_new_files"
    )
    text[0] = "private-review."
    (tmp_path / "second.md").write_text(secret)
    run = jobs.run(tmp_path, "index", "second")
    assert run["steps"]["publish"]["deleted"] == 2
    assert run["steps"]["indexed"]["account"]["skipped"] == 1
    (tmp_path / "bad.md").write_text(secret * 100)
    # Split cuts such a text now. Keep it whole to reach the refusal of Embed.
    monkeypatch.setattr(documents, "WHOLE", 10_000)
    with pytest.raises(ValueError, match="512"):
        jobs.run(tmp_path, "index", "bad")
    assert len(sent) == 1 and sent[0]["result"] == "failure"
    for name in ["first", "second", "skip", "bad"]:
        history = jobs.logs(tmp_path, "index", name)
        assert "private-" not in str((history, sent))
    assert len(storage.catalog(tmp_path).load_table("help.docs").snapshots()) == 2


def test_unrelated_vector_columns_are_not_reserved(tmp_path):
    (tmp_path / "data.csv").write_text("vector,vector_model\n1,linear\n")
    graph = pipeline.compile_graph(
        pipeline.parse("""collect: {data: data.csv}
serve: {shop.features: {from: data, mode: append}}
""")
    )
    assert engine.execute(graph, tmp_path)["steps"]["publish"]["committed"] == 1


def test_pending_union_compare_is_readonly(tmp_path, calls):
    from icebrewer import jobs

    path = tmp_path / "batch.yaml"
    path.write_text("""collect:
  east: {path: 'east*.csv', only_new: true}
  west: {path: 'west*.csv', only_new: true}
transform:
  combined: {union: [east, west]}
  keep: {from: combined, filter: piece > 0}
  indexed: {from: keep, embed: text}
serve:
  help.docs: {from: indexed, mode: upsert, key: [doc, piece], replace_by: doc}
""")
    header = "doc,piece,text\n"
    (tmp_path / "east1.csv").write_text(header + "1,1,old\n1,2,obsolete\n")
    (tmp_path / "west1.csv").write_text(header + "2,1,unrelated\n")
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "batch")
    calls.clear()
    (tmp_path / "east2.csv").write_text(header + "1,1,new\n1,3,extra\n")
    path.write_text(path.read_text().replace("piece > 0", "piece = 1"))

    def state():
        return {
            p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in tmp_path.rglob("*")
        }

    before = state()
    result = preview.run(tmp_path, path, None, against="batch")
    assert result["ok"], result["errors"]
    target = result["targets"]["help.docs"]
    assert target["edit"]["removed"] == 1
    diff = target["comparison"]
    assert diff["columns"] == {"text": 1}
    assert diff["removed"] == 1 and diff["changed"] == 1
    assert "vector" not in target["changes"][0]["after"]
    with pytest.raises(ValueError, match="Unknown job"):
        preview.run(tmp_path, path, None, against="unknown")
    assert not calls and state() == before


def test_tokenizer_preview_does_not_write_cache(tmp_path, monkeypatch):
    import hashlib
    import io

    monkeypatch.setattr(vectors.Path, "home", lambda: tmp_path)
    monkeypatch.setitem(
        vectors.E5.files, "tokenizer.json", ("onnx/tokenizer.json", hashlib.sha256(b"{}").hexdigest())
    )
    monkeypatch.setattr(
        vectors.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(b"{}")
    )
    monkeypatch.setitem(
        sys.modules,
        "tokenizers",
        SimpleNamespace(
            Tokenizer=SimpleNamespace(
                from_str=lambda _: SimpleNamespace(
                    no_padding=lambda: None, no_truncation=lambda: None
                )
            )
        ),
    )
    vectors.tokenizer.__wrapped__(vectors.E5, True)
    assert not list(tmp_path.iterdir())


def vector_table(root, vectors_):
    rows = len(vectors_)
    data = pa.table(
        dict(
            text=[f"row {i}" for i in range(rows)],
            vector=pa.array(vectors_, vectors.TYPE),
            vector_column=["text"] * rows,
            **{k: [v] * rows for k, v in vectors.E5.meta.items()},
        )
    )
    cat = storage.catalog(root)
    cat.create_namespace_if_not_exists("d")
    cat.create_table("d.v", schema=data.schema).append(data)
    return cat


def test_search_a_table_made_by_hand(tmp_path, calls, capsys):
    near = [0.0, 1.0] + [0.0] * 382
    cat = vector_table(tmp_path, [[0.0] * 384, near])
    found = search(cat, "d.v", "apple", limit=10**30)
    assert [r["text"] for r in found] == ["row 1", "row 0"]
    i18n.display(found, "search", "en")
    out = "1. — · meaning #1\n   row 1\n\n2. — · meaning #2\n   row 0\n"
    assert capsys.readouterr().out == out
    with pytest.raises(ValueError, match="Enter words"):
        search(cat, "d.v", "  ")
    with pytest.raises(ValueError, match="search query is longer"):
        search(cat, "d.v", "a" * 600)


@pytest.mark.parametrize(
    "sentence",
    [
        "Table does not exist: d.nothing",
        "Enter words to search for",
        "The search query is longer than 512 tokens. Use fewer words",
        "Cannot download model.onnx of the embedding model from huggingface.co. "
        "Check the network and try again",
    ],
)
def test_search_failures_are_korean(sentence):
    said = i18n.translate_error(sentence, "ko")
    assert i18n.strings("ko")["badData"] not in said and said != sentence


def test_a_model_which_cannot_be_downloaded_is_named(tmp_path, monkeypatch):
    def offline(url, **kwargs):
        raise OSError("nodename nor servname provided")

    monkeypatch.setattr(vectors.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(vectors.urllib.request, "urlopen", offline)
    with pytest.raises(ValueError, match="model.onnx of the embedding model"):
        vectors.asset(vectors.E5, "model.onnx")


@pytest.mark.parametrize(
    "text", ["\n\nA long first sentence. Another.", "One.\n\n \n\n。\n\nTwo.\n\n\n"]
)
def test_blank_lines_are_no_piece_of_their_own(text):
    spans = list(documents.spans(text, 1, 0))
    assert all(text[a:b].strip() for a, b in spans)
    assert "".join(text[a:b] for a, b in spans) == text


def test_an_empty_document_is_named(tmp_path):
    path = tmp_path / "empty.md"
    path.write_text("")
    with pytest.raises(ValueError, match="Document empty.md has no text"):
        documents.split(documents.read(path, tmp_path), {"split": 6, "overlap": 0})


def test_target_without_vectors(tmp_path, calls):
    (tmp_path / "s.csv").write_text("id,body\n1,hello\n")
    path = tmp_path / "job.yaml"
    path.write_text("collect: {s: s.csv}\nserve: {t.x: {from: s, mode: overwrite}}\n")
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    path.write_text(
        "collect: {s: s.csv}\ntransform: {v: {from: s, embed: body}}\n"
        "serve: {t.x: {from: v, mode: overwrite}}\n"
    )
    with pytest.raises(ValueError, match=r"new \['vector'"):
        engine.execute(pipeline.read_pipeline(path), tmp_path)


def test_column_named_distance(tmp_path, calls):
    (tmp_path / "s.csv").write_text("distance\nfive kilometres\n")
    path = tmp_path / "job.yaml"
    path.write_text(
        "collect: {s: s.csv}\ntransform: {v: {from: s, embed: distance}}\n"
        "serve: {t.x: {from: v, mode: overwrite}}\n"
    )
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    [hit] = search(storage.catalog(tmp_path), "t.x", "five")
    assert hit["text"] == "five kilometres"
    assert isinstance(hit["distance"], float)


def test_pdf_surrogate(monkeypatch, tmp_path):
    pytest.importorskip("pypdfium2")
    monkeypatch.setattr(
        documents, "pdf_pages", lambda source: ["a\ud800b \ud83d\ude00"]
    )
    data = documents.read(tmp_path / "a.pdf", tmp_path)
    assert data["text"][0].as_py() == "a\ufffdb \U0001f600"


@pytest.mark.parametrize("codec", ["utf-16", "cp949"])
def test_document_not_utf8(tmp_path, codec):
    (tmp_path / "a.txt").write_bytes("안녕하세요.".encode(codec))
    with pytest.raises(ValueError, match="Save it as UTF-8"):
        documents.read(tmp_path / "a.txt", tmp_path)


def test_output_column_taken(calls):
    data = pa.table({"document_id": ["d"], "text": ["Hi."], "position": ["boss"]})
    with pytest.raises(ValueError, match="column position"):
        documents.split(data, {"split": 10, "overlap": 0})
    data = pa.table({"body": ["Hi."], "vector": ["north"]})
    with pytest.raises(ValueError, match="column vector"):
        vectors.embed(data, {"v": {"type": "embed", "embed": "body"}}, "v", None, {})


def test_search_plain_table(tmp_path, calls):
    (tmp_path / "s.csv").write_text("id\n1\n")
    path = tmp_path / "job.yaml"
    path.write_text("collect: {s: s.csv}\nserve: {t.plain: {from: s, mode: overwrite}}\n")
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    with pytest.raises(ValueError, match="t.plain has no vectors"):
        search(storage.catalog(tmp_path), "t.plain", "hi")


def test_long_run_of_stops():
    text = "." * 100_000 + "x. End。.next"
    start = time.monotonic()
    pieces = list(documents.spans(text, 5, 0))
    assert time.monotonic() - start < 5
    assert "".join(text[a:b] for a, b in pieces) == text
    assert [text[a:b] for a, b in pieces][-2:] == ["End。", ".next"]


@pytest.mark.parametrize("cached", [True, False])
def test_bad_model_file(tmp_path, monkeypatch, cached):
    class Broken:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, *args):
            raise TimeoutError("The read operation timed out")

    monkeypatch.setattr(vectors.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(vectors.urllib.request, "urlopen", lambda *a, **kw: Broken())
    path = tmp_path / ".cache" / "icebrewer" / vectors.E5.revision / "model.onnx"
    said = "Cannot download model.onnx"
    if cached:
        path.parent.mkdir(parents=True)
        path.write_bytes(b"bad")
        said = "model.onnx does not match its checksum. Delete it"
    with pytest.raises(ValueError, match=said):
        vectors.asset(vectors.E5, "model.onnx")


def test_pdf_extra():
    root = Path(__file__).parents[1]
    assert 'pdf = ["pypdfium2>=5.16,<6"]' in (root / "pyproject.toml").read_text()


def test_long_sentences_are_cut_at_lines_then_spaces():
    rows = "| a | b |\n" * 200
    pieces = [rows[a:b] for a, b in documents.spans(rows, 500, 1)]
    assert "".join(pieces) == rows
    assert all(len(p) == 500 for p in pieces)
    words = "word " * 300
    pieces = [words[a:b] for a, b in documents.spans(words, 500, 0)]
    assert "".join(pieces) == words and all(p.endswith("word ") for p in pieces)
    assert max(map(len, pieces)) == 500
    # Neither a mark nor the rest of a Hangul syllable starts a part.
    for unit in ["e\u0301", "\u1100\u1161\u11a8"]:
        text = "x" + unit * 400
        pieces = [text[a:b] for a, b in documents.spans(text, 500, 0)]
        assert "".join(pieces) == text and max(map(len, pieces)) <= 500
        assert all(p.startswith(unit) for p in pieces[1:])


def test_cutting_keeps_the_text_and_the_limit(monkeypatch):
    atoms = ["a", "word ", "환불 ", " ", "\n", "\r\n", ". ", "\n\n", "x" * 40, "é"]
    rng = random.Random(5)
    monkeypatch.setattr(documents, "WHOLE", 30)
    for case in range(2000):
        text = "".join(rng.choice(atoms) for _ in range(rng.randint(1, 60)))
        if not text.strip():
            continue
        size, overlap = rng.choice([1, 20, 80]), rng.choice([0, 1, 3, 10**9])
        limit = max(size, 30)
        at = 0
        for a, b in documents.spans(text, size, overlap):
            assert a <= at < b and text[a:b].strip(), case
            # Only white space which fits in no part may pass the limit.
            assert b - a <= limit or len(text[a:b].strip()) <= limit, case
            at = b
        assert at == len(text), case


@pytest.mark.parametrize("path", ["docs/price.md", None])
def test_too_long_names_the_document(path, calls):
    data = {"text": ["short", "a" * 600]}
    if path:
        data["path"] = ["docs/ok.md", path]
    with pytest.raises(ValueError) as error:
        vectors.embed(
            pa.table(data), {"v": {"type": "embed", "embed": "text"}}, "v", None, {}
        )
    assert (path or "row 2") in str(error.value)
    for lang in ("en", "ko"):
        said = i18n.translate_error(str(error.value), lang)
        assert (path or "2") in said and "500" in said and "Split" in said


def test_a_heading_stays_with_the_long_text_below_it():
    items = "".join(f"- item {i} to do\n" for i in range(100))
    text = "# Closing list\n\n" + items
    found = [text[a:b] for a, b in documents.spans(text, 500, 1)]
    assert found[0].startswith("# Closing list\n\n- item 0 to do\n")
    assert max(map(len, found)) <= 500
    assert "".join(found) == text
    # A short text below its heading is one piece with it, as before.
    assert list(documents.spans("# T\n\nShort.", 500, 1)) == [(0, 11)]


def mapped_pdf(path, lines, characters):
    """A page whose font's character map names ``characters`` for some bytes."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    def stream(data):
        item = DecodedStreamObject()
        item.set_data(data)
        return writer._add_object(item)

    writer = PdfWriter()
    page = writer.add_blank_page(300, 300)
    pairs = "".join(f"<{code:02X}> <{ord(c):04X}>\n" for code, c in characters.items())
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/ToUnicode"): stream(
                (
                    "begincmap 1 begincodespacerange <00> <FF> endcodespacerange "
                    f"{len(characters)} beginbfchar\n{pairs}endbfchar endcmap"
                ).encode()
            ),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {NameObject("/F1"): writer._add_object(font)}
            )
        }
    )
    shown = b" ".join(
        b"BT /F1 12 Tf 10 %d Td <%s> Tj ET" % (200 - 20 * i, line.hex().encode())
        for i, line in enumerate(lines)
    )
    page[NameObject("/Contents")] = stream(shown)
    writer.write(path)


def test_pdf_characters_of_a_font_map(tmp_path, calls):
    pytest.importorskip("pypdf")
    pytest.importorskip("pypdfium2")
    # As Chrome on a Mac prints: one glyph draws several characters and the map
    # names the lowest, so a space is U+0001 and 日 is a Kangxi radical.
    mapped_pdf(
        tmp_path / "a.pdf",
        [b"One.\x01Two.\x01\x03\x04\x02x\x05y", b"A\x06z"],
        {1: "\x01", 2: "\t", 3: "\u2f47", 4: "\u2f42", 5: "\x00", 6: "\x9f"},
    )
    data = documents.read(tmp_path / "a.pdf", tmp_path)
    assert data["text"][0].as_py() == "One. Two. 日文 xy\nA z"
    pieces = documents.split(data, {"split": 6, "overlap": 0})
    assert pieces["text"].to_pylist()[:2] == ["One. ", "Two. "]


def korean_pdf(path):
    """As macOS writes Korean: a font of Adobe-Korea1 codes and no ToUnicode."""
    from pypdf import PdfWriter
    from pypdf.generic import (
        ArrayObject,
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
        NumberObject,
        TextStringObject,
    )

    def dictionary(**items):
        return DictionaryObject({NameObject(f"/{k}"): v for k, v in items.items()})

    writer = PdfWriter()
    page = writer.add_blank_page(300, 300)
    descendant = dictionary(
        Type=NameObject("/Font"),
        Subtype=NameObject("/CIDFontType0"),
        BaseFont=NameObject("/AppleSDGothicNeo-Regular"),
        CIDSystemInfo=dictionary(
            Registry=TextStringObject("Adobe"),
            Ordering=TextStringObject("Korea1"),
            Supplement=NumberObject(0),
        ),
    )
    font = dictionary(
        Type=NameObject("/Font"),
        Subtype=NameObject("/Type0"),
        BaseFont=NameObject("/AppleSDGothicNeo-Regular"),
        Encoding=NameObject("/Identity-H"),
        DescendantFonts=ArrayObject([writer._add_object(descendant)]),
    )
    page[NameObject("/Resources")] = dictionary(
        Font=dictionary(F1=writer._add_object(font))
    )
    content = DecodedStreamObject()
    # The codes for 반품, as in a file which the Mac wrote.
    content.set_data(b"BT /F1 12 Tf 10 200 Td <07c80cbf> Tj ET")
    page[NameObject("/Contents")] = writer._add_object(content)
    writer.write(path)


def test_pdf_korean_without_a_character_map(tmp_path):
    pytest.importorskip("pypdf")
    pytest.importorskip("pypdfium2")
    korean_pdf(tmp_path / "a.pdf")
    assert documents.read(tmp_path / "a.pdf", tmp_path)["text"][0].as_py() == "반품"


def test_pdf_word_divided_at_a_line_end(tmp_path):
    pytest.importorskip("pypdf")
    pytest.importorskip("pypdfium2")
    letters = {ord(c): c for c in "Aaehilnort- "}
    mapped_pdf(tmp_path / "a.pdf", [b"An inter-", b"national - ", b"rate"], letters)
    data = documents.read(tmp_path / "a.pdf", tmp_path)
    assert data["text"][0].as_py() == "An international - \nrate"


@pytest.mark.parametrize(
    "raw, text",
    [
        ("inter\x02national", "international"),
        ("co\ufffe\r\noperation", "cooperation"),
        ("서울\x02부산", "서울-부산"),
        ("UTF\x028", "UTF-8"),
        ("X\x02Ray", "X-Ray"),
        ("A\x02\r\n320", "A-320"),
        ("GPT\x024o", "GPT-4o"),
        ("\x02ray x\x02", "-ray x-"),
    ],
)
def test_pdf_hyphen_at_a_line_end(raw, text):
    assert documents.whole_words(raw) == text


def test_pdf_name_divided_at_a_line_end(tmp_path):
    pytest.importorskip("pypdf")
    pytest.importorskip("pypdfium2")
    letters = {ord(c): c for c in "UTF8 is-"}
    mapped_pdf(tmp_path / "a.pdf", [b"UTF-", b"8 is"], letters)
    assert documents.read(tmp_path / "a.pdf", tmp_path)["text"][0].as_py() == "UTF-8 is"


def test_pdfs_read_in_two_threads(tmp_path):
    pytest.importorskip("pypdf")
    pytest.importorskip("pypdfium2")
    korean_pdf(tmp_path / "a.pdf")
    mapped_pdf(tmp_path / "b.pdf", [b"ab"], {97: "a", 98: "b"})
    names = [tmp_path / "a.pdf", tmp_path / "b.pdf"] * 100
    with ThreadPoolExecutor(8) as pool:
        texts = list(
            pool.map(lambda p: documents.read(p, tmp_path)["text"][0].as_py(), names)
        )
    assert texts == ["반품", "ab"] * 100
