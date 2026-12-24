"""Two models, and each table with its own."""

from types import SimpleNamespace

import pytest

from icebrewer import engine, pipeline, retrieval, storage, vectors

JOB = """collect:
  docs: docs/*.md
transform:
  pieces: {{from: docs, split: 500}}
  vectors: {{from: pieces, embed: text{model}}}
serve:
  help.documents: {{from: vectors, mode: {mode}}}
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project whose two models are stood in for, noting which one is asked."""
    asked = []

    def encode(model, batch):
        asked.append((model.name, len(batch)))
        return [[1.0] + [0.0] * (model.dimension - 1) for _ in batch]

    monkeypatch.setattr(vectors, "encode", encode)
    monkeypatch.setattr(
        vectors,
        "tokenizer",
        lambda model, preview=False: SimpleNamespace(
            encode=lambda t: SimpleNamespace(ids=t[:5])
        ),
    )
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/a.md").write_text("Refunds take seven days.")
    (tmp_path / "docs/b.md").write_text("Delivery takes two days.")
    return tmp_path, asked


def run(root, model="", mode="overwrite"):
    path = root / "job.yaml"
    path.write_text(JOB.format(model=f", model: {model}" if model else "", mode=mode))
    return engine.execute(pipeline.read_pipeline(path), root)


def made(root):
    data = storage.catalog(root).load_table("help.documents").scan().to_arrow()
    return set(data["vector_model"].to_pylist()), len(data["vector"][0].as_py())


def test_a_new_table_gets_the_accurate_model(project):
    root, asked = project
    run(root)
    assert made(root) == ({vectors.ARCTIC.name}, 512)
    hits = retrieval.search(storage.catalog(root), "help.documents", "refund")
    assert len(hits) == 2
    assert asked[-1] == (vectors.ARCTIC.name, 1)


def test_a_table_keeps_its_model_without_the_key(project):
    root, asked = project
    run(root, "fast")
    asked.clear()
    (root / "docs/c.md").write_text("A new document.")
    run(root)
    assert asked == [(vectors.E5.name, 1)]  # Only the new piece.
    assert made(root) == ({vectors.E5.name}, 384)
    retrieval.search(storage.catalog(root), "help.documents", "refund")
    assert asked[-1] == (vectors.E5.name, 1)


def test_another_choice_makes_every_piece_anew(project):
    root, asked = project
    run(root, "fast")
    before = storage.catalog(root).load_table("help.documents").current_snapshot()
    assert vectors.held(storage.catalog(root), "help.documents") == {
        "model": "fast",
        "pieces": 2,
    }
    asked.clear()
    run(root, "accurate")
    assert asked == [(vectors.ARCTIC.name, 2)]
    assert made(root) == ({vectors.ARCTIC.name}, 512)
    table = storage.catalog(root).load_table("help.documents")
    assert table.snapshot_by_id(before.snapshot_id)


def test_a_load_which_adds_rows_cannot_change_the_model(project):
    root, asked = project
    run(root, "fast", "append")
    asked.clear()
    with pytest.raises(Exception, match="icebrewer reembed help.documents"):
        run(root, "accurate", "append")
    assert asked == []
    assert made(root) == ({vectors.E5.name}, 384)


def test_reembed_counts_first_and_changes_only_when_told(project):
    root, asked = project
    run(root, "fast", "append")
    cat = storage.catalog(root)
    before = cat.load_table("help.documents").current_snapshot().snapshot_id
    asked.clear()
    report = vectors.reembed(root, "help.documents")
    assert (report["pieces"], report["done"], asked) == (2, False, [])
    assert made(root) == ({vectors.E5.name}, 384)

    assert vectors.reembed(root, "help.documents", yes=True)["done"]
    assert made(root) == ({vectors.ARCTIC.name}, 512)
    table = storage.catalog(root).load_table("help.documents")
    assert table.current_snapshot().snapshot_id != before
    assert table.snapshot_by_id(before)
    assert vectors.reembed(root, "help.documents", yes=True)["done"] is False
    # The job which made the table goes on with the model which it has now.
    asked.clear()
    (root / "docs/c.md").write_text("A new document.")
    run(root, "", "overwrite")
    assert asked == [(vectors.ARCTIC.name, 1)]


def test_vectors_of_two_models_are_refused(project):
    root, _ = project
    run(root, "fast")
    data = storage.catalog(root).load_table("help.documents").scan().to_arrow()
    mixed = data.to_pylist()
    mixed[0]["vector_model"] = vectors.ARCTIC.name
    with pytest.raises(ValueError, match="Incompatible model"):
        vectors.validate(type(data).from_pylist(mixed, schema=data.schema))


@pytest.mark.parametrize("value", ["large", "Fast", "true"])
def test_no_other_value(tmp_path, value):
    path = tmp_path / "job.yaml"
    path.write_text(JOB.format(model=f", model: {value}", mode="overwrite"))
    with pytest.raises(ValueError, match="model: accurate or model: fast"):
        pipeline.read_pipeline(path)
