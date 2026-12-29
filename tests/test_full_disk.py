"""A disk which fills up, or a state store which cannot take the last record."""

import errno
import os

import pytest

from icebrewer import pipeline, server

FULL = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def full(*args, **kwargs):
    raise FULL


def test_a_save_which_runs_out_of_room_leaves_no_file_behind(tmp_path, monkeypatch):
    path = tmp_path / "job.yaml"
    path.write_text("old\n")
    def no_room(*args, **kwargs):
        stream = open(*args, **kwargs)
        stream.write = full
        return stream

    # The name which atomic() opens its part file with.
    monkeypatch.setattr(pipeline, "open", no_room, raising=False)
    with pytest.raises(OSError):
        pipeline.atomic(path, "new\n")
    assert os.listdir(tmp_path) == ["job.yaml"] and path.read_text() == "old\n"


def test_a_new_job_which_cannot_be_written_leaves_no_file(tmp_path, monkeypatch):
    (tmp_path / "a.csv").write_text("id\n1\n")
    old = tmp_path / "old.yaml"
    old.write_text("collect: {a: a.csv}\nserve:\n  qa.a: {from: a, mode: append}\n")
    steps = server.request(old, "open", {})["steps"]
    body = {"job": {"filename": "new.yaml", "fresh": True}}
    opened = server.request(None, "open", body, tmp_path)
    new = tmp_path / "new.yaml"
    path_open = type(new).open

    def no_room(self, mode="r", *args, **kwargs):
        stream = path_open(self, mode, *args, **kwargs)
        if self.name == "new.yaml" and mode == "x":
            stream.write = full
        return stream

    monkeypatch.setattr(type(new), "open", no_room)
    with pytest.raises(OSError):
        server.request(
            None, "save", {**body, **opened, "steps": steps}, tmp_path
        )
    assert not new.exists()
