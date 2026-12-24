"""Vectors which a run has made and no table holds yet.

A run which is stopped, or whose load fails, finds them on its next run. Only a
hash of each text and its vector are on disk. Each file holds one batch and is
written whole under another name, then renamed, with a checksum at its end. A
file which is not whole is left alone, and nothing here ever stops a run.
"""

import hashlib
import os
import time
from contextlib import suppress
from uuid import uuid4

from .state import StoreError, state_path

MAGIC = b"IBV1"
# What a job nobody runs again leaves behind is removed by a later run of any
# job in the project, once it is this old.
DAYS = 14
_FAILED = (OSError, ValueError, StoreError)


def digest(model, text):
    """The name of the vector of ``text``: of exactly what the model reads."""
    said = (model.passage + text).encode("utf-8", "surrogatepass")
    return hashlib.sha256(said).digest()


def _folder(root, model):
    return state_path(root, "vectors", f"{model.revision}-{model.dimension}")


def _read(path, dimension):
    """The records of a whole file, none of any other."""
    import numpy as np

    data = path.read_bytes()
    size = 32 + 4 * dimension
    body, checksum = data[:-32], data[-32:]
    if (
        not body.startswith(MAGIC)
        or (len(body) - len(MAGIC)) % size
        or hashlib.sha256(body).digest() != checksum
    ):
        return []
    return [
        (body[at : at + 32], np.frombuffer(body, "<f4", dimension, at + 32))
        for at in range(len(MAGIC), len(body), size)
    ]


def _files(root, model):
    with suppress(*_FAILED):
        yield from _folder(root, model).glob("*.vec")


def load(root, model, wanted):
    """The kept vectors among the ``wanted`` digests."""
    found = {}
    for path in _files(root, model):
        with suppress(*_FAILED):
            for key, vector in _read(path, model.dimension):
                if key in wanted:
                    found[key] = vector.astype("float32")
    return found


def save(root, model, texts, vectors):
    """Keep one batch. Without a place to write, the run goes on all the same."""
    import numpy as np

    temporary = None
    with suppress(*_FAILED):
        folder = _folder(root, model)
        for part in (folder.parent.parent, folder.parent, folder):
            part.mkdir(mode=0o700, exist_ok=True)
        body = MAGIC + b"".join(
            digest(model, text) + np.asarray(vector, "<f4").tobytes()
            for text, vector in zip(texts, vectors)
        )
        name = uuid4().hex
        temporary = folder / f"{name}.tmp"
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        with os.fdopen(os.open(temporary, flags, 0o600), "wb") as stream:
            stream.write(body + hashlib.sha256(body).digest())
        os.replace(temporary, folder / f"{name}.vec")
        temporary = None
    if temporary:
        with suppress(OSError):
            temporary.unlink()


def forget(root, model, published):
    """Remove the files all of whose vectors are in a published table."""
    for path in _files(root, model):
        with suppress(*_FAILED):
            records = _read(path, model.dimension)
            if records and all(key in published for key, _ in records):
                path.unlink()


def expire(root):
    old = time.time() - DAYS * 24 * 60 * 60
    with suppress(*_FAILED):
        for path in state_path(root, "vectors").glob("*/*"):
            with suppress(OSError):
                if path.suffix in (".vec", ".tmp") and path.stat().st_mtime < old:
                    path.unlink()
