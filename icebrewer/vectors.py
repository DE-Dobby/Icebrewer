"""Pinned local multilingual E5 encoder and Iceberg vector search."""

import hashlib
import shutil
import tempfile
import urllib.request
from functools import lru_cache
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
from datafusion import SessionContext, col, functions, lit

from . import files, memory, storage

MODEL = "intfloat/multilingual-e5-small"
REV = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
DIM = 384
TYPE = pa.list_(pa.float32())
DIGESTS = {
    "model.onnx": "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
}
META = {"vector_model": MODEL, "vector_revision": REV, "vector_dimension": DIM}


def asset(name):
    folder = Path.home() / ".cache" / "icebrewer" / REV
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        source = path
        if not path.exists():
            source = Path(temp) / name
            url = f"https://huggingface.co/{MODEL}/resolve/{REV}/onnx/{name}"
            with (
                urllib.request.urlopen(url, timeout=90) as response,
                source.open("wb") as f,
            ):
                shutil.copyfileobj(response, f)
        with source.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != DIGESTS[name]:
                raise ValueError("Invalid model checksum")
        if source != path:
            source.replace(path)
    return str(path)


@lru_cache
def tokenizer(preview=False):
    try:
        from tokenizers import Tokenizer
    except ImportError:
        raise ValueError("Install icebrewer[vectors]") from None
    if preview:
        # Never populate or modify the cache during a read-only comparison.
        name = "tokenizer.json"
        path = Path.home() / ".cache" / "icebrewer" / REV / name
        if path.exists():
            memory.check(extra_bytes=path.stat().st_size)
            data = path.read_bytes()
        else:
            url = f"https://huggingface.co/{MODEL}/resolve/{REV}/onnx/{name}"
            with urllib.request.urlopen(url, timeout=90) as response:
                data = response.read()
        if hashlib.sha256(data).hexdigest() != DIGESTS[name]:
            raise ValueError("Invalid model checksum")
        tok = Tokenizer.from_str(data.decode())
    else:
        tok = Tokenizer.from_file(asset("tokenizer.json"))
    tok.no_truncation()
    tok.no_padding()
    return tok


@lru_cache
def session():
    try:
        import onnxruntime as ort
    except ImportError:
        raise ValueError("Install icebrewer[vectors]") from None
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    return ort.InferenceSession(
        asset("model.onnx"), options, providers=["CPUExecutionProvider"]
    )


def tokens(text, row, prefix="passage: ", preview=False):
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"Expected nonempty text at row {row}")
    ids = tokenizer(preview).encode(prefix + text).ids
    if len(ids) > 512:
        raise ValueError(f"More than 512 tokens at row {row}")
    return ids


def encode(batch):
    import numpy as np

    width = max(map(len, batch))
    ids = np.ones((len(batch), width), dtype=np.int64)
    mask = np.zeros_like(ids)
    for i, seq in enumerate(batch):
        ids[i, : len(seq)] = seq
        mask[i, : len(seq)] = 1
    model = session()
    memory.check(extra_bytes=len(batch) * width * DIM * 4)
    hidden = model.run(
        None,
        {
            "input_ids": ids,
            "attention_mask": mask,
            "token_type_ids": np.zeros_like(ids),
        },
    )[0]
    memory.check(extra_bytes=hidden.nbytes)
    pooled = (hidden * mask[:, :, None].astype("float32")).sum(axis=1)
    return pooled / np.linalg.norm(pooled, axis=1, keepdims=True)


def validate(data):
    if not {*META, "vector", "vector_column"} <= set(data.column_names):
        raise ValueError("Expected an E5 vector table")
    for key, expected in META.items():
        if data[key].null_count or pc.any(pc.not_equal(data[key], expected)).as_py():
            raise ValueError("Incompatible model or dimension")
    for name in pc.unique(data["vector_column"]).to_pylist():
        if not isinstance(name, str) or name not in data.column_names:
            raise ValueError("Expected an E5 vector table")
    v = data["vector"]
    if (
        v.null_count
        or not (pa.types.is_list(v.type) or pa.types.is_large_list(v.type))
        or v.type.value_type != pa.float32()
        or pc.list_flatten(v).null_count
        or pc.any(pc.invert(pc.is_finite(pc.list_flatten(v)))).as_py()
        or pc.any(pc.not_equal(pc.list_value_length(v), DIM)).as_py()
    ):
        raise ValueError("Incompatible model or dimension")


def embed(data, steps, key, cat, stats, preview=False):
    field = steps[key]["embed"]
    if field not in data.column_names:
        raise ValueError(f"Missing text column {field}")
    memory.check(extra_bytes=data[field].nbytes)
    values = data[field].to_pylist()
    cache = {}
    for k, s in steps.items():
        if (
            s["type"] == "load"
            and key in files.ancestors(steps, k)
            and cat
            and cat.table_exists(s["table"])
        ):
            old = cat.load_table(s["table"]).scan().to_arrow()
            memory.check()
            validate(old)
            for i, name in enumerate(old["vector_column"].to_pylist()):
                cache[old[name][i].as_py()] = old["vector"][i]
    pending = {}
    for i, text in enumerate(values):
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"Expected nonempty text at row {i + 1}")
        if text not in cache and text not in pending:
            pending[text] = tokens(text, i + 1, preview=preview)
            if len(pending) % 1024 == 0:
                memory.check()
    stats.update(embedded=len(pending), skipped=len(values) - len(pending))
    if not preview:
        ordered = sorted(pending, key=lambda x: len(pending[x]))
        for i in range(0, len(ordered), 16):
            batch = ordered[i : i + 16]
            cache.update(zip(batch, encode([pending[t] for t in batch])))
    memory.check(extra_bytes=0 if preview else len(values) * DIM * 4)
    vectors = pa.array(
        [v.as_py() if isinstance(v, pa.Scalar) else v for v in map(cache.get, values)],
        TYPE,
    )
    for name, value in dict(**META, vector_column=field).items():
        data = data.append_column(name, pa.repeat(pa.scalar(value), len(data)))
    return data.append_column("vector", vectors)


def search(cat, table, query, limit=5):
    if type(limit) is not int or limit < 1:
        raise ValueError("Expected a positive limit")
    data = cat.load_table(storage.name(table)).scan().to_arrow()
    validate(data)
    if not len(data):
        return []
    q = pa.scalar(encode([tokens(query, 1, "query: ")])[0], TYPE)
    df = SessionContext().from_arrow(data)
    distance = functions.cosine_distance(col("vector").cast(TYPE), lit(q))
    top = df.with_column("distance", distance).sort(col("distance").sort()).limit(limit)
    return [
        {
            "distance": r["distance"],
            "text": r[r["vector_column"]],
            "path": r.get("path"),
            "piece_id": r.get("piece_id"),
        }
        for r in top.to_arrow_table().to_pylist()
    ]
