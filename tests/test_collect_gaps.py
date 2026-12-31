"""Rows which an answer left out are said until the table is built anew."""

# ruff: noqa: F811

import json
import subprocess
import sys

from icebrewer import collect, jobs, overview, preview, storage
from icebrewer.pipeline import compile_graph, parse

CODE = """import os
import pyarrow as pa
from icebrewer import Position


def collect(position=None):
    top = position or 0
    end = int(os.environ.get("SOURCE", "10"))
    yield pa.table({"height": list(range(top, end))}, schema=pa.schema([("height", pa.int64())]))
    yield Position(end)
"""


def run(root, *args, source=10, ok=True):
    done = subprocess.run(
        [sys.executable, "-c", "from icebrewer.entry import main; main()", "run",
         "feed.yaml", "--root", str(root), "--json", *args],
        cwd=root, capture_output=True, text=True, timeout=240,
        env={**__import__("os").environ, "SOURCE": str(source)},
    )
    assert (done.returncode == 0) is ok, done.stdout + done.stderr
    return done


def job(root, step):
    (root / "feed.yaml").write_text(
        f"collect:\n  {step}: {{python: code/feed.py}}\n"
        f"serve:\n  s.blocks: {{from: {step}, mode: upsert, key: height}}\n"
    )
    jobs.apply(root, root / "feed.yaml")


def heights(root):
    table = storage.catalog(root).load_table("s.blocks")
    return sorted(table.scan().to_arrow()["height"].to_pylist())


def test_a_renamed_step_answered_as_another_leaves_a_gap_until_rebuilt(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    root = tmp_path
    (root / "code").mkdir()
    (root / "code" / "feed.py").write_text(CODE)
    job(root, "chain")
    run(root)
    job(root, "btc")
    asked = run(root, source=20, ok=False)
    assert "s.blocks: 10" in asked.stdout

    done = run(root, "--new-tables", "from-now", source=20)
    assert heights(root) == list(range(10))
    step = next(s for s in json.loads(done.stdout)["steps"].values() if s.get("table"))
    assert step["gap"] == {"since": "10", "held": True, "step": "btc"}
    assert "s.blocks: rows are missing" in done.stderr

    # Later runs read on, and go on saying it: also one with nothing new.
    for source in (22, 22):
        done = run(root, source=source)
        assert "rows are missing" in done.stderr
    assert heights(root) == [*range(10), 20, 21]
    listed = next(j for j in overview.listing(root) if j["id"] == "feed")
    assert listed["targets"][0]["gap"]["since"] == "10"
    steps = compile_graph(parse((root / "feed.yaml").read_text()))["steps"]
    assert [g["table"] for g in collect.gaps(steps, preview.readonly(root))] == ["s.blocks"]

    done = run(root, "--new-tables", "from-start", source=22)
    assert heights(root) == list(range(22))
    assert "rows are missing" not in done.stderr
    assert collect.gaps(steps, preview.readonly(root)) == []
