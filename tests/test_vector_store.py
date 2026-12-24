"""Vectors which are made survive a run which is stopped or fails."""

import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from icebrewer import engine, pipeline, preview, vector_store, vectors

JOB = """collect:
  docs: docs/*.md
transform:
  pieces: {{from: docs, split: 500}}
  vectors: {{from: pieces, embed: text{model}}}
serve:
  help.documents: {{from: vectors, mode: overwrite{check}}}
"""
FAILING = ", check: {min_rows: 100}"
TEXTS = 10  # Three batches of the accurate model: 4, 4 and 2.

# A job whose process ends, as when killed, after two batches.
KILLED = """
import os, sys
from pathlib import Path
from types import SimpleNamespace
from icebrewer import engine, pipeline, vectors
runs = []
def encode(model, batch):
    if len(runs) == 2:
        os._exit(9)
    runs.append(1)
    return [[1.0] + [0.0] * (model.dimension - 1) for _ in batch]
vectors.encode = encode
vectors.tokenizer = lambda model, preview=False: SimpleNamespace(
    encode=lambda t: SimpleNamespace(ids=t))
engine.execute(pipeline.read_pipeline(Path(sys.argv[1])), Path(sys.argv[2]))
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    given = []  # Every text which reaches the model.

    def encode(model, batch):
        given.extend(batch)
        return [[1.0] + [0.0] * (model.dimension - 1) for _ in batch]

    monkeypatch.setattr(vectors, "encode", encode)
    monkeypatch.setattr(
        vectors,
        "tokenizer",
        lambda model, preview=False: SimpleNamespace(
            encode=lambda t: SimpleNamespace(ids=t)
        ),
    )
    (tmp_path / "docs").mkdir()
    for i in range(TEXTS):
        (tmp_path / f"docs/{i}.md").write_text(f"Secret number {i}." + "!" * i)
    return tmp_path, given


def job(root, model="", check=""):
    path = root / "job.yaml"
    path.write_text(JOB.format(model=model, check=check))
    return pipeline.read_pipeline(path)


def run(root, **kwargs):
    return engine.execute(job(root, **kwargs), root)


def kept(root):
    return sorted((root / ".icebrewer/vectors").glob("*/*"))


def failed_load(root, **kwargs):
    with pytest.raises(ValueError):
        run(root, check=FAILING, **kwargs)


def test_a_killed_run_goes_on_from_its_batches(project):
    root, given = project
    job(root)
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).parents[1]))
    done = subprocess.run(
        [sys.executable, "-c", KILLED, str(root / "job.yaml"), str(root)], env=env
    )
    assert done.returncode == 9 and len(kept(root)) == 2
    run(root)
    assert len(given) == TEXTS - 8
    assert kept(root) == []  # The table is published.


def test_a_failed_load_loses_no_vector(project):
    root, given = project
    failed_load(root)
    assert len(given) == TEXTS
    given.clear()
    result = run(root)
    assert given == []
    assert result["steps"]["vectors"]["account"]["skipped"] == TEXTS
    assert kept(root) == []


def test_only_hashes_and_vectors_in_private_files(project):
    root, _ = project
    failed_load(root)
    for path in kept(root):
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.parent.stat().st_mode & 0o777 == 0o700
        data = path.read_bytes()
        assert b"Secret" not in data and b"docs" not in data
        assert (len(data) - 36) % (32 + 4 * 512) == 0


@pytest.mark.parametrize("damage", ["cut", "changed", "empty"])
def test_a_file_which_is_not_whole_is_left_alone(project, damage):
    root, given = project
    failed_load(root)
    path = kept(root)[0]
    data = path.read_bytes()
    path.write_bytes(
        {
            "cut": data[:-7],
            "changed": data[:50] + bytes([data[50] ^ 1]) + data[51:],
            "empty": b"",
        }[damage]
    )
    lost = (len(data) - 36) // (32 + 4 * 512)
    given.clear()
    run(root)
    assert len(given) == lost


def test_a_changed_text_is_made_anew(project):
    root, given = project
    failed_load(root)
    (root / "docs/3.md").write_text("Another sentence.")
    given.clear()
    run(root)
    assert given == ["Another sentence."]


def test_another_model_is_never_served(project):
    root, given = project
    failed_load(root)
    given.clear()
    run(root, model=", model: fast")
    assert len(given) == TEXTS


def test_a_preview_writes_nothing(project):
    root, _ = project
    preview.verify(job(root), root, root)
    assert not (root / ".icebrewer/vectors").exists()


def test_without_a_place_to_write_the_run_goes_on(project):
    root, _ = project
    (root / ".icebrewer").mkdir()
    (root / ".icebrewer/vectors").write_text("a file where the folder goes")
    failed_load(root)


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="Needs a user's rights"
)
def test_a_folder_which_cannot_be_written_stops_nothing(project):
    root, given = project
    folder = root / ".icebrewer/vectors"
    folder.mkdir(parents=True)
    folder.chmod(0o500)
    try:
        run(root)
        assert len(given) == TEXTS and kept(root) == []
    finally:
        folder.chmod(0o700)


def test_two_runs_keep_and_remove_the_same_texts(project):
    root, _ = project
    model, vector = vectors.ARCTIC, [[1.0] * 512]
    for _ in range(2):
        vector_store.save(root, model, ["same"], vector)
    key = vector_store.digest(model, "same")
    assert len(kept(root)) == 2 and list(vector_store.load(root, model, {key})) == [key]
    for _ in range(2):
        vector_store.forget(root, model, {key})
    assert kept(root) == []


def test_a_full_disk_stops_nothing(project, monkeypatch):
    root, _ = project

    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(vector_store.os, "replace", full)
    failed_load(root)
    assert kept(root) == []


def test_old_leftovers_are_removed(project):
    root, _ = project
    failed_load(root)
    old = time.time() - (vector_store.DAYS + 1) * 86400
    first, *others = kept(root)
    os.utime(first, (old, old))
    vector_store.expire(root)
    assert kept(root) == others


def test_reembed_keeps_its_batches_too(project, monkeypatch):
    root, given = project
    run(root, model=", model: fast")
    encode = vectors.encode

    def stop_at_the_second(model, batch):
        if given and len(given) >= 4:
            raise KeyboardInterrupt
        return encode(model, batch)

    given.clear()
    monkeypatch.setattr(vectors, "encode", stop_at_the_second)
    with pytest.raises(KeyboardInterrupt):
        vectors.reembed(root, "help.documents", "accurate", yes=True)
    monkeypatch.setattr(vectors, "encode", encode)
    assert vectors.reembed(root, "help.documents", "accurate", yes=True)["done"]
    assert len(given) == TEXTS  # Four before the stop, the other six after.
    assert kept(root) == []
