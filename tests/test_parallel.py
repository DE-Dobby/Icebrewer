import random
from threading import Barrier, Event, Thread

import pyarrow as pa
import pytest

from icebrewer import database, engine, jobs, memory, server
from icebrewer.state import Changed


def test_saved_limit(tmp_path):
    def call(**kw):
        return server.request(None, "parallel", kw, tmp_path)

    initial = call()
    assert 1 <= initial["default"] <= 4
    assert call(value=1, revision=initial["revision"])["limit"] == 1
    with pytest.raises(Changed):
        call(value=4, revision=initial["revision"])
    assert memory.parallel(tmp_path, value="2")["limit"] == 2


def test_shared_meter(tmp_path, monkeypatch):
    path = tmp_path / "daily.yaml"
    path.write_text("""collect:
  a: {connection: local, table: a}
  b: {connection: local, table: b}
transform:
  combined: {join: [a, b], by: id}
serve:
  db.out: {mode: append, from: combined}
""")
    gate = Barrier(2, timeout=5)
    meters = []

    def read(s):
        meter = memory._active.get()
        meters.append(meter)
        gate.wait()
        assert meter.step == s["table"]
        live = jobs.logs(tmp_path, "daily", latest=True)[0]
        assert {k for k, v in live["steps"].items() if v["status"] == "running"} == {
            "a",
            "b",
        }
        gate.wait()
        return pa.table({"id": [1, 2]})

    monkeypatch.setattr(database, "read", read)
    monkeypatch.setattr(memory, "total_memory", lambda: 8 << 30)
    result = jobs.run(tmp_path, path, parallel=2)
    assert meters[0] is meters[1] and result["memory"] == meters[0].report()
    assert result["steps"]["publish"]["rows"] == 2


def test_two_resumes(tmp_path, monkeypatch):
    path = tmp_path / "daily.yaml"
    path.write_text("""collect:
  a: {connection: local, table: a}
serve:
  db.out: {mode: append, from: a}
""")

    def fail(s):
        raise ValueError("later")

    monkeypatch.setattr(database, "read", fail)
    with pytest.raises(ValueError, match="later"):
        jobs.run(tmp_path, path)
    ready, go = Event(), Event()

    def pause(s):
        ready.set()
        assert go.wait(60)
        return pa.table({"id": [1]})

    monkeypatch.setattr(database, "read", pause)
    thread = Thread(target=jobs.run, args=(tmp_path, path), kwargs={"resume": True})
    thread.start()
    try:
        assert ready.wait(60)
        with pytest.raises(jobs.AlreadyRunning):
            jobs.run(tmp_path, path, resume=True)
    finally:
        go.set()
        thread.join()
    assert jobs.logs(tmp_path, "daily")[0]["status"] == "success"


@pytest.mark.parametrize("seed", range(50))
def test_graph(tmp_path, monkeypatch, seed):
    rng = random.Random(seed)
    steps = {}
    failed = set()
    for i in range(20):
        key = "n" + str(i)
        deps = [] if i < 5 else rng.sample(list(steps), rng.randint(1, 3))
        steps[key] = {"type": "sql" if deps else "database", "inputs": deps, "tag": key}
        if rng.random() < 0.15:
            failed.add(key)
    for i in range(10, 20):
        steps["out" + str(i)] = dict(
            type="load", table="db.t" + str(i), inputs=["n" + str(i)], mode="overwrite"
        )
    monkeypatch.setattr(engine.storage, "catalog", lambda root: None)

    def load(cat, step, data, *args, **kw):
        loaded[step["table"]] = data["id"][0].as_py()
        return data

    monkeypatch.setattr(engine.storage, "load", load)

    def evaluate(s, inputs=None, stats=None):
        assert all(results[d]["status"] == "done" for d in s["inputs"])
        if s["tag"] in failed:
            raise ValueError("planned")
        return pa.table(
            {"id": [1 + sum(v["id"][0].as_py() for v in (inputs or {}).values())]}
        )

    monkeypatch.setattr(engine, "transform", evaluate)
    monkeypatch.setattr(database, "read", evaluate)
    outcomes = []
    blocked = set()
    for k, s in steps.items():
        if (failed | blocked).intersection(s["inputs"]):
            blocked.add(k)
    for limit in (1, 4):
        results, loaded = {}, {}
        try:
            engine.execute({"steps": steps}, tmp_path, results=results, parallel=limit)
        except ValueError:
            assert failed
        assert {k for k, v in results.items() if v["status"] == "blocked"} == blocked
        assert set(loaded) == {
            s["table"]
            for k, s in steps.items()
            if s["type"] == "load" and k not in blocked
        }
        outcomes.append(loaded)
    assert outcomes[0] == outcomes[1]


def test_parallel_pressure(tmp_path, monkeypatch):
    path = tmp_path / "daily.yaml"
    path.write_text("""collect:
  a: {connection: local, table: a}
  b: {connection: local, table: b}
serve:
  db.one: {mode: append, from: a}
  db.two: {mode: append, from: b}
""")
    gate = Barrier(2, timeout=5)
    calls = []

    def read(s):
        calls.append(s["table"])
        if memory.speculative():
            gate.wait()
            memory.check(extra_bytes=9 << 30)
        return pa.table({"id": [1, 2]})

    monkeypatch.setattr(database, "read", read)
    monkeypatch.setattr(memory, "total_memory", lambda: 8 << 30)
    result = jobs.run(tmp_path, path, parallel=2)
    assert result["tables_loaded"] == 2
    assert sorted(calls) == ["a", "a", "b", "b"]
