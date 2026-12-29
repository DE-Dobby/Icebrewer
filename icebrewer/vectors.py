"""Pinned local multilingual E5 encoder and the Embed step."""

import hashlib
import json
import shutil
import tempfile
import ssl
import threading
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from http.client import HTTPException
from pathlib import Path
from uuid import uuid4

import pyarrow as pa
import pyarrow.compute as pc
from . import care_lock, files, memory, snapshots, storage, vector_store

TYPE = pa.list_(pa.float32())


@dataclass(frozen=True)
class Model:
    """What made the vectors of a table, which only its own questions fit."""

    name: str
    revision: str
    dimension: int
    weights: str
    files: dict  # File name to (path in the repository, SHA-256).
    limit: int  # The most tokens of a piece or a question.
    passage: str  # Written before a piece.
    pooling: str
    batch: int  # The most texts in one run of the model.

    @property
    def meta(self):
        return {
            "vector_model": self.name,
            "vector_revision": self.revision,
            "vector_dimension": self.dimension,
        }


# The model of 0.1.0, whose tables go on working.
E5 = Model(
    "intfloat/multilingual-e5-small",
    "614241f622f53c4eeff9890bdc4f31cfecc418b3",
    384,
    "model.onnx",
    {
        "model.onnx": (
            "onnx/model.onnx",
            "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
        ),
        "tokenizer.json": (
            "onnx/tokenizer.json",
            "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
        ),
    },
    512,
    "passage: ",
    "mean",
    16,
)
# It can read 8192 tokens. A piece that long would take several GB and give
# one vector to many subjects, so 1024, which is twice what E5 reads.
ARCTIC = Model(
    "Snowflake/snowflake-arctic-embed-l-v2.0",
    "ac6544c8a46e00af67e330e85a9028c66b8cfd9a",
    512,  # The first 512 of its 1024 numbers find as much as all of them.
    "model_int8.onnx",
    {
        "model_int8.onnx": (
            "onnx/model_int8.onnx",
            "4b164a8bd09dd9806e035bdf3c34a2d81848b3db9642ba2e342b8367c00872d8",
        ),
        "tokenizer.json": (
            "tokenizer.json",
            "39feb9863a378165ab9c5c689047203d789422966c0c58721c5309fd039a8edc",
        ),
    },
    1024,
    "",
    "cls",
    4,  # As quick as 16, and it holds far less memory.
)
NEW = ARCTIC  # A table which has no vectors yet gets these.
MODELS = {m.name: m for m in (E5, ARCTIC)}
# What `model:` of an Embed step can say.
CHOICES = {"accurate": ARCTIC, "fast": E5}
# Tokens of one run of the model, padding included. With the larger model it
# keeps the process near 2 GB, and twice as many are hardly quicker.
BATCH_TOKENS = 4096
def unreachable(name):
    return ValueError(
        f"Cannot download {name} of the embedding model from huggingface.co. "
        "Check the network and try again"
    )


def mismatched(path):
    return ValueError(
        f"The model file {path} does not match its checksum. "
        "Delete it and run again to download it anew"
    )


@contextmanager
def download(url, name):
    try:
        response = urllib.request.urlopen(url, timeout=90)
    except OSError as exc:  # A URL error says nothing about a model.
        raise unreachable(name) from exc
    try:
        with response:
            yield response
    except (TimeoutError, ConnectionError, ssl.SSLError, HTTPException) as exc:
        raise unreachable(name) from exc  # The connection broke on the way.


def url(model, name):
    path = model.files[name][0]
    return f"https://huggingface.co/{model.name}/resolve/{model.revision}/{path}"


def cached(model, name):
    return Path.home() / ".cache" / "icebrewer" / model.revision / name


def asset(model, name):
    path = cached(model, name)
    folder = path.parent
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        source = path
        if not path.exists():
            source = Path(temp) / name
            with download(url(model, name), name) as response:
                with source.open("wb") as f:
                    shutil.copyfileobj(response, f)
        with source.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != model.files[name][1]:
                raise mismatched(path) if source == path else unreachable(name)
        if source != path:
            source.replace(path)
    return str(path)


@lru_cache
def tokenizer(model, preview=False):
    try:
        from tokenizers import Tokenizer
    except ImportError:
        raise ValueError("Install icebrewer[vectors]") from None
    if preview:
        # Never populate or modify the cache during a read-only comparison.
        name = "tokenizer.json"
        path = cached(model, name)
        if path.exists():
            memory.check(extra_bytes=path.stat().st_size)
            data = path.read_bytes()
        else:
            with download(url(model, name), name) as response:
                data = response.read()
        if hashlib.sha256(data).hexdigest() != model.files[name][1]:
            raise mismatched(path) if path.exists() else unreachable(name)
        tok = Tokenizer.from_str(data.decode())
    else:
        tok = Tokenizer.from_file(asset(model, "tokenizer.json"))
    tok.no_truncation()
    tok.no_padding()
    return tok


# Threads which search at once would otherwise each load the model.
_loading = threading.Lock()


def session(model):
    with _loading:
        return _session(model)


@lru_cache
def _session(model):
    try:
        import onnxruntime as ort
    except ImportError:
        raise ValueError("Install icebrewer[vectors]") from None
    options = ort.SessionOptions()
    # More threads gain little and leave nothing to the rest of the computer.
    options.intra_op_num_threads = 4
    path = asset(model, model.weights)
    memory.check(extra_bytes=Path(path).stat().st_size)
    return ort.InferenceSession(path, options, providers=["CPUExecutionProvider"])


# Model has a dictionary, which lru_cache cannot hash by value.
Model.__hash__ = lambda self: hash((self.name, self.revision))


def tokens(model, text, row, prefix=None, preview=False):
    """The tokens of a piece, or of what follows ``prefix``."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"Expected nonempty text at row {row}")
    prefix = model.passage if prefix is None else prefix
    ids = tokenizer(model, preview).encode(prefix + text).ids
    if len(ids) > model.limit:
        raise ValueError(f"More than {model.limit} tokens at row {row}")
    return ids


def batches(model, pending):
    """The texts of ``pending`` in runs of similar length."""
    run = []
    for text in sorted(pending, key=lambda x: len(pending[x])):
        if run and (
            len(run) == model.batch or (len(run) + 1) * len(pending[text]) > BATCH_TOKENS
        ):
            yield run
            run = []
        run.append(text)
    if run:
        yield run


def encode(model, batch):
    import numpy as np

    width = max(map(len, batch))
    ids = np.ones((len(batch), width), dtype=np.int64)
    mask = np.zeros_like(ids)
    for i, seq in enumerate(batch):
        ids[i, : len(seq)] = seq
        mask[i, : len(seq)] = 1
    loaded = session(model)
    tokens_run = len(batch) * width
    if model == E5:
        memory.check(extra_bytes=tokens_run * model.dimension * 4)
    else:
        # Its hidden states are 1024 numbers wide, and what it holds while it
        # works grows faster than the length of a piece. Fitted to measurements.
        memory.check(extra_bytes=tokens_run * 1024 * 4 * (16 + width // 32))
    feed = {
        "input_ids": ids,
        "attention_mask": mask,
        "token_type_ids": np.zeros_like(ids),
    }
    taken = {item.name for item in loaded.get_inputs()}
    hidden = loaded.run(None, {k: v for k, v in feed.items() if k in taken})[0]
    memory.check(extra_bytes=hidden.nbytes)
    if model.pooling == "mean":
        pooled = (hidden * mask[:, :, None].astype("float32")).sum(axis=1)
    else:  # The first token stands for the text.
        pooled = hidden[:, 0, : model.dimension]
    return pooled / np.linalg.norm(pooled, axis=1, keepdims=True)


def make(model, pending, root=None):
    """The vector of each text of ``pending``, batch by batch. With ``root``
    each batch is kept in that project, and what was kept is not made again.
    Also say how many were kept."""
    made = {}
    if root and pending:
        keys = {vector_store.digest(model, text): text for text in pending}
        for key, vector in vector_store.load(root, model, keys).items():
            made[keys[key]] = vector
    found = len(made)
    for batch in batches(model, {t: ids for t, ids in pending.items() if t not in made}):
        vectors = encode(model, [pending[t] for t in batch])
        if root:
            vector_store.save(root, model, batch, vectors)
        made.update(zip(batch, vectors))
        memory.check()
    return made, found


def validate(data):
    """The model which made the vectors of ``data``, all of them the same one."""
    needed = {*NEW.meta, "vector", "vector_column"}
    if not needed <= set(data.column_names):
        raise ValueError("Expected a vector table")
    names = pc.unique(data["vector_model"]).to_pylist()
    model = MODELS.get(names[0]) if len(names) == 1 else None
    if not names:
        model = NEW
    if model is None:
        raise ValueError("Incompatible model or dimension")
    for key, expected in model.meta.items():
        if data[key].null_count or pc.any(pc.not_equal(data[key], expected)).as_py():
            raise ValueError("Incompatible model or dimension")
    for name in pc.unique(data["vector_column"]).to_pylist():
        if not isinstance(name, str) or name not in data.column_names:
            raise ValueError("Expected a vector table")
    v = data["vector"]
    if (
        v.null_count
        or not (pa.types.is_list(v.type) or pa.types.is_large_list(v.type))
        or v.type.value_type != pa.float32()
        or pc.list_flatten(v).null_count
        or pc.any(pc.invert(pc.is_finite(pc.list_flatten(v)))).as_py()
        or pc.any(pc.not_equal(pc.list_value_length(v), model.dimension)).as_py()
    ):
        raise ValueError("Incompatible model or dimension")
    return model


def present_name(table, fields, name):
    """The name which the column ``name`` of a table has among ``fields``.
    Another engine may have renamed it, and Iceberg keeps its number."""
    if any(field.name == name for field in fields):
        return name
    numbers = {
        field.field_id
        for schema in table.metadata.schemas
        for field in schema.fields
        if field.name == name
    }
    now = [field.name for field in fields if field.field_id in numbers]
    return now[0] if len(now) == 1 else name


def followed(data, table, fields):
    """Rows of ``table`` in which vector_column names the text column as it is
    called now."""
    if "vector_column" not in data.column_names:
        return data
    column = data["vector_column"]
    for name in pc.unique(column).to_pylist():
        if isinstance(name, str) and name not in data.column_names:
            now = present_name(table, fields, name)
            column = pc.if_else(pc.equal(column, name), now, column)
    index = data.column_names.index("vector_column")
    return data.set_column(index, "vector_column", column)


def stored(table, pin):
    """The rows of a snapshot of a vector table, under the names which Icebrewer
    wrote, whatever another engine has renamed since."""
    scan = snapshots.scan(table, pin)
    data = memory.scan(scan)
    fields = scan.projection().fields
    for name in ("path", "heading", "page", "piece_id"):
        now = present_name(table, fields, name)
        if now != name and name not in data.column_names:
            data = data.append_column(name, data[now])
    return followed(data, table, fields)


def embed(data, steps, key, cat, stats, preview=False, root=None):
    field = steps[key]["embed"]
    if field not in data.column_names:
        raise ValueError(f"Missing text column {field}")
    for name in (*NEW.meta, "vector", "vector_column"):
        if name in data.column_names:
            raise ValueError(
                f"Embed adds the column {name}, which is already there. "
                "Rename that column in a step before Embed"
            )
    memory.check(extra_bytes=data[field].nbytes)
    values = data[field].to_pylist()
    wanted = CHOICES.get(steps[key].get("model"))
    targets = []  # The rows of each table which is loaded and has vectors.
    for k, s in steps.items():
        if (
            s["type"] == "load"
            and key in files.ancestors(steps, k)
            and cat
            and cat.table_exists(s["table"])
        ):
            target = cat.load_table(s["table"])
            with storage.reading(s["table"], target):
                old = stored(target, target.metadata.current_snapshot_id)
            memory.check()
            if "vector" not in old.column_names:
                continue  # A table without vectors has none to reuse.
            made = validate(old)
            if len(old):
                targets.append((s, made, old))
    # Without a choice the table keeps its model, and a new one gets the default.
    model = wanted or (targets[0][1] if targets else NEW)
    cache, former = {}, None
    for s, made, old in targets:
        if made == model:
            for i, name in enumerate(old["vector_column"].to_pylist()):
                cache[old[name][i].as_py()] = old["vector"][i]
            continue
        if not wanted:
            raise ValueError(
                f"Tables {targets[0][0]['table']} and {s['table']} have vectors of "
                "different models. Choose model: accurate or model: fast"
            )
        if s.get("mode") != "overwrite":
            raise ValueError(
                f"Table {s['table']} has vectors of another model, and a load "
                "which adds or updates rows cannot change it. Run: icebrewer "
                f"reembed {s['table']} --model {steps[key]['model']}"
            )
        former = made
    pending = {}
    paths = data["path"].to_pylist() if "path" in data.column_names else []
    for i, text in enumerate(values):
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"Expected nonempty text at row {i + 1}")
        if text not in cache and text not in pending:
            try:
                pending[text] = tokens(model, text, i + 1, preview=preview)
            except ValueError as exc:
                if f"{model.limit} tokens" not in str(exc):
                    raise
                # The reader can act on a document, seldom on a row number.
                if paths and paths[i]:
                    raise ValueError(
                        f"A text of {paths[i]} is longer than the "
                        f"{model.limit} tokens which the model reads. Use "
                        f"split: {model.limit - 12} or less, smaller for text "
                        "full of symbols such as ㎢, or add a Split step before Embed"
                    ) from None
                raise ValueError(
                    f"A text at row {i + 1} is longer than the "
                    f"{model.limit} tokens which the model reads. Use "
                    f"split: {model.limit - 12} or less, smaller for text "
                    "full of symbols such as ㎢, or add a Split step before Embed"
                ) from None
            if len(pending) % 1024 == 0:
                memory.check()
    if former:  # Said before the run, in what verify and Test report.
        stats["anew"] = len(pending)
    made, found = ({}, 0) if preview else make(model, pending, root)
    cache.update(made)
    embedded = len(pending) - found
    stats.update(embedded=embedded, skipped=len(values) - embedded)
    memory.check(extra_bytes=0 if preview else len(values) * model.dimension * 4)
    vectors = pa.array(
        [v.as_py() if isinstance(v, pa.Scalar) else v for v in map(cache.get, values)],
        TYPE,
    )
    for name, value in dict(**model.meta, vector_column=field).items():
        data = data.append_column(name, pa.repeat(pa.scalar(value), len(data)))
    return data.append_column("vector", vectors)


def held(cat, table):
    """The model of a table which has vectors, and how many pieces making them
    anew would take. Nothing where there is no such table."""
    if not cat.table_exists(storage.name(table)):
        return {}
    target = cat.load_table(storage.name(table))
    with storage.reading(table, target):
        data = stored(target, target.metadata.current_snapshot_id)
    if "vector" not in data.column_names or not len(data):
        return {}
    made = validate(data)
    columns = data["vector_column"].to_pylist()
    pieces = {data[column][i].as_py() for i, column in enumerate(columns)}
    return {
        "model": next(word for word, m in CHOICES.items() if m == made),
        "pieces": len(pieces),
    }


def reembed(root, table, model=None, yes=False):
    """Make the vectors of ``table`` anew with another model, and
    publish them all at once. Without ``yes`` only say how many."""
    from .connect import opened

    target_name = storage.name(table)
    new_model = CHOICES[model] if model else NEW
    with (
        opened(root) as cat,
        memory.monitor(root),
        care_lock.writing(root, [target_name]),
    ):
        target = cat.load_table(target_name)
        memory.step(table)
        base = target.current_snapshot()
        data, fields = None, None
        if base:
            with storage.reading(table, target):
                scan = snapshots.scan(target, base.snapshot_id)
                data, fields = memory.scan(scan), scan.projection().fields
        if data is None or "vector" not in data.column_names or not len(data):
            raise ValueError(f"Table {table} has no vectors to make anew")
        named = followed(data, target, fields)
        old = validate(named)
        columns = named["vector_column"].to_pylist()
        texts = [named[column][i].as_py() for i, column in enumerate(columns)]
        report = dict(table=table, rows=len(data), model=new_model.name, former=old.name)
        report["pieces"] = 0 if old == new_model else len(set(texts))
        report["done"] = False
        if old == new_model or not yes:
            return report
        pending = {}
        for i, text in enumerate(texts):
            if text not in pending:
                pending[text] = tokens(new_model, text, i + 1)
        made, _ = make(new_model, pending, root)
        new = dict(vector=[list(map(float, made[t])) for t in texts])
        new.update({k: [v] * len(data) for k, v in new_model.meta.items()})
        for name, values in new.items():
            index = data.column_names.index(name)
            field = data.schema.field(index)
            data = data.set_column(index, field, pa.array(values, field.type))
        summary = base.summary
        step = dict(table=table, mode="overwrite", _base=target, _progress=True)
        if summary and (job := summary.get(files.JOB)):
            step["_job"] = job
        sources = json.loads((summary and summary.get("source-snapshots")) or "{}")
        storage.load(
            cat, step, data, uuid4().hex, sources, lambda full, planning: validate(full)
        )
        published = {vector_store.digest(new_model, text) for text in pending}
        vector_store.forget(root, new_model, published)
        report["done"] = True
        return report
