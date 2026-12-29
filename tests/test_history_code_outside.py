"""A change made outside of Icebrewer to a job with a Python step: its code stayed."""

import pytest

from history_fake import isolate
from icebrewer import job_history as history

JOB = (
    "name: Orders\ncollect:\n  orders: orders.csv\ntransform:\n"
    "  py:\n    from: orders\n    python: code/python.py\n"
    "serve:\n  demo.orders:\n    from: py\n    mode: overwrite\n"
)


def saved_after_an_outside_change(tmp_path):
    file = tmp_path / "orders.yaml"
    file.write_text(JOB)
    (tmp_path / "code").mkdir()
    (tmp_path / "code/python.py").write_text("def step(t):\n    return t\n")
    history.record(tmp_path)
    before = JOB.replace("name: Orders", "name: Changed outside")
    file.write_text(before.replace("mode: overwrite", "mode: append"))
    history.saved(tmp_path, "orders", file, before=before.encode()).join()
    records = history.listing(tmp_path, "orders")["records"]
    assert [r["kind"] for r in records] == ["save", "outside", "record"]
    return records


@pytest.mark.parametrize("written", ["now", "before"])
def test_the_code_is_not_shown_as_deleted(monkeypatch, tmp_path, written):
    isolate(monkeypatch, tmp_path)
    with monkeypatch.context() as old:
        if written == "before":  # As such a record was written: without the code.
            old.setattr(history, "code_then", lambda *a, **kw: {})
        save, outside, first = saved_after_an_outside_change(tmp_path)
    for before, after in (
        (first["id"], outside["id"]),
        (outside["id"], save["id"]),
        (outside["id"], None),
    ):
        found = history.compare(tmp_path, "orders", before, after)
        assert [f["path"] for f in found["files"]] == ["orders.yaml"], found["files"]
    assert "code/python.py" in history.read(tmp_path, "orders", outside["id"])["code"]
