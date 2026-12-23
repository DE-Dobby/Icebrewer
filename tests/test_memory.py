import sys
from contextlib import nullcontext

import pyarrow as pa
import pytest

from icebrewer import cli, engine, jobs, memory, server, storage


@pytest.mark.parametrize(
    "text,size",
    [
        ("1GB", 10**9),
        ("0.5 GiB", 2**29),
        ("2mib", 2**21),
        ("5MB", 5 * 10**6),
        ("auto", 1400000000),
    ],
)
def test_parse(text, size):
    assert memory.parse(text, 2 * 10**9) == size


@pytest.mark.parametrize(
    "value", ["0GB", "-1MB", "bad", "1TB", "1e6", "GB", None, True, "3GiB"]
)
def test_reject(value):
    with pytest.raises(ValueError):
        memory.parse(value, 2 * 10**9)


def test_settings(tmp_path, monkeypatch):
    monkeypatch.delenv("ICEBREWER_MEMORY", raising=False)
    monkeypatch.setattr(memory, "total_memory", lambda: 10**10)

    def read(**body):
        if body:
            body["revision"] = read()["revision"]
        return server.request(None, "memory", body, tmp_path)

    assert read()["limit_bytes"] == 7 * 10**9
    assert not (tmp_path / ".icebrewer").exists()
    assert read(value="3GB")["source"] == "saved"
    assert read()["limit_bytes"] == 3 * 10**9
    monkeypatch.setenv("ICEBREWER_MEMORY", "2GiB")
    assert read()["source"] == "env"
    assert read()["limit_bytes"] == 2**31
    with memory.override("1GB"):
        assert read()["source"] == "cli"
        assert read()["limit_bytes"] == 10**9
    with pytest.raises(ValueError):
        read(value="0MB")
    assert read()["saved"] == "3GB"
    monkeypatch.delenv("ICEBREWER_MEMORY")
    read(value="auto")
    monkeypatch.setattr(memory, "total_memory", lambda: 8 * 10**9)
    assert read()["limit_bytes"] == 5600000000


def test_cgroup(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        memory.psutil, "virtual_memory", lambda: SimpleNamespace(total=1000)
    )
    membership = tmp_path / "cgroup"

    def total():
        return memory.total_memory(tmp_path, membership)

    assert total() == 1000
    membership.write_text("0::/tasks/child")
    (tmp_path / "memory.max").write_text("max")
    (tmp_path / "tasks/child").mkdir(parents=True)
    (tmp_path / "tasks/memory.max").write_text("800")
    (tmp_path / "tasks/child/memory.max").write_text("900")
    assert total() == 800
    membership.write_text("7:memory:/branch")
    (tmp_path / "memory/branch").mkdir(parents=True)
    (tmp_path / "memory/memory.limit_in_bytes").write_text(str(2**63 - 4096))
    assert total() == 1000
    (tmp_path / "memory/branch/memory.limit_in_bytes").write_text("700")
    assert total() == 700


def job(root, mode="overwrite"):
    (root / "orders.csv").write_text("id,amount\n1,4\n2,5\n")
    (root / "items.csv").write_text("id,name\n1,pen\n2,book\n")
    path = root / "orders.yaml"
    path.write_text(
        """collect:
  orders: orders.csv
  items: items.csv
transform:
  joined: {join: [orders, items], by: id}
serve:
  demo.first: {from: joined, mode: """
        + mode
        + (", key: id" if mode == "upsert" else "")
        + """}
  demo.second: {from: joined, mode: overwrite}
"""
    )
    return path


@pytest.mark.parametrize(
    "lang,hint", [("en", "Raise the limit"), ("ko", "한도를 높이")]
)
def test_low_memory(tmp_path, monkeypatch, capsys, lang, hint):
    path = job(tmp_path)
    monkeypatch.chdir(tmp_path)
    for command in ["run", "verify"]:
        monkeypatch.setattr(
            sys,
            "argv",
            ["icebrewer", command, str(path), "--lang", lang, "--memory", "1MB"],
        )
        with pytest.raises(SystemExit):
            cli.main()
        msg = capsys.readouterr()
        assert hint in msg.out + msg.err
        assert "orders" in msg.out + msg.err
    row = jobs.logs(tmp_path, "orders")[0]
    assert row["status"] == "failed" and row["memory"]["limit_bytes"] == 1000000


@pytest.mark.parametrize("stage", ["items", "joined", "demo.first", "stage", "publish"])
def test_overrun(tmp_path, monkeypatch, stage):
    path = job(tmp_path, "upsert")
    jobs.run(tmp_path, path, "initial")
    cat = storage.catalog(tmp_path)

    def snapshots():
        return [
            cat.load_table("demo." + name).current_snapshot().snapshot_id
            for name in ("first", "second")
        ]

    before = snapshots()

    def files():
        return {p for p in tmp_path.rglob("*") if p.suffix in (".parquet", ".avro")}

    initial = files()
    (tmp_path / "orders.csv").write_text("id,amount\n1,7\n2,9\n")
    sample = memory.Meter.sample

    def overrun(self):
        current = sample(self)
        trigger = self.step == stage
        if stage == "stage":
            trigger = bool(self.staged.get("demo.second"))
        if stage == "publish":
            trigger = bool(self.published)
        if trigger:
            self.peak = self.limit
        return current

    monkeypatch.setattr(memory.Meter, "sample", overrun)
    with pytest.raises(ValueError, match="Memory limit") as error:
        jobs.run(tmp_path, path, "later", parallel=1)
    assert jobs.logs(tmp_path, "orders", "later")["status"] == (
        "partial" if stage in ("stage", "publish") else "failed"
    )
    if stage in ("stage", "publish"):
        assert "Already published demo.first" in str(error.value)
        assert snapshots()[0] != before[0]
        assert not any("second" in str(p) for p in files() - initial)
    else:
        assert snapshots() == before
        assert files() == initial
    assert snapshots()[1] == before[1]


@pytest.mark.parametrize("metered", [True, False])
def test_dedupe_after_a_count(metered, tmp_path):
    step = {"type": "dedupe", "key": "region", "inputs": ["a"]}
    query = "SELECT region, count(*) AS n FROM o GROUP BY region"
    grouped = {"type": "sql", "query": query, "inputs": ["o"]}
    orders = pa.table({"region": ["kr", "us", "kr"]})
    with memory.monitor(tmp_path) if metered else nullcontext():
        counted = engine.transform(grouped, {"o": orders})
        result = engine.transform(step, {"a": counted})
    assert sorted(result.to_pylist(), key=str) == [
        {"region": "kr", "n": 2},
        {"region": "us", "n": 1},
    ]
