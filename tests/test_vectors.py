import os
import subprocess
import sys
from types import SimpleNamespace

import pyarrow as pa
import pytest

from icebrewer import documents, engine, pipeline, preview, server, storage, vectors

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

    def encode(batch):
        calls.extend(batch)
        return [
            [float("환불" in t), float("환불" not in t)] + [0.0] * 382 for t in batch
        ]

    monkeypatch.setattr(vectors, "encode", encode)
    monkeypatch.setattr(
        vectors,
        "tokenizer",
        lambda preview=False: SimpleNamespace(encode=lambda t: SimpleNamespace(ids=t)),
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


def test_pdf(monkeypatch, tmp_path):
    page = SimpleNamespace(extract_text=lambda: "")
    monkeypatch.setitem(
        sys.modules,
        "pypdf",
        SimpleNamespace(PdfReader=lambda p: SimpleNamespace(pages=[page])),
    )
    with pytest.raises(ValueError, match="extractable"):
        documents.read(tmp_path / "scan.pdf", tmp_path)
    page.extract_text = lambda: "글"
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
    report = server.request(
        path, "verify", {"steps": steps, **server.request(path, "revision", {})}
    )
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
    assert len(vectors.search(cat, "shop.indexed", "hi", 1)) == 1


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
        vectors.DIGESTS, "model.onnx", hashlib.sha256(b"test").hexdigest()
    )
    urls = []

    def download(url, **kwargs):
        urls.append(url)
        return io.BytesIO(b"test")

    monkeypatch.setattr(vectors.urllib.request, "urlopen", download)
    path = vectors.asset("model.onnx")
    assert path == vectors.asset("model.onnx")
    assert urls == [
        f"https://huggingface.co/{vectors.MODEL}/resolve/{vectors.REV}/onnx/model.onnx"
    ]
    vectors.Path(path).write_bytes(b"bad")
    with pytest.raises(ValueError, match="checksum"):
        vectors.asset("model.onnx")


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
        vectors.DIGESTS, "tokenizer.json", hashlib.sha256(b"{}").hexdigest()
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
    vectors.tokenizer.__wrapped__(True)
    assert not list(tmp_path.iterdir())
