"""One ``icebrewer`` command in a process of its own, reading a source kept in a
file. IB_KILL ends it around its first publication, as a killed process ends."""

import os
import pickle
import sys
import time

import pytest

from icebrewer import cli, storage

from incremental_source import Source


def source_from(monkeypatch, root, path):
    with open(path, "rb") as stream:
        schema, rows = pickle.load(stream)
    source = Source(monkeypatch, root, **dict(zip(schema.names, schema.types)))
    source.rows = rows
    return source


def save(source, path):
    with open(path, "wb") as stream:
        pickle.dump((source.schema, source.rows), stream)


if __name__ == "__main__":
    patch = pytest.MonkeyPatch()
    source = source_from(patch, None, os.environ["IB_SOURCE"])
    if pause := os.getenv("IB_PAUSE"):
        source.after_read = lambda: time.sleep(float(pause))
    if kill := os.getenv("IB_KILL"):

        def dying(commit):
            def wrapped(*args, **kwargs):
                if kill == "after":
                    commit(*args, **kwargs)
                os._exit(9)

            return wrapped

        patch.setattr(storage, "commit_main", dying(storage.commit_main))
        patch.setattr(storage, "create_commit", dying(storage.create_commit))
    sys.argv = ["icebrewer", *sys.argv[1:]]
    cli.main()
