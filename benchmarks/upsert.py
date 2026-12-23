"""Run with PYTHONPATH=. python benchmarks/upsert.py native|icebrewer."""

import os
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pyarrow as pa

from icebrewer import storage

os.environ["ICEBREWER_CATALOG"] = "local"


def rows(start, stop, value):
    return pa.table(
        {
            "region": ["east"] * (stop - start),
            "id": range(start, stop),
            "value": [value] * (stop - start),
        }
    )


def paths(table):
    return {task.file.file_path for task in table.scan().plan_files()}


def measure(method, n):
    with tempfile.TemporaryDirectory() as tmp:
        cat = storage.catalog(Path(tmp))
        cat.create_namespace("shop")
        name = "shop.customers"
        table = cat.create_table(name, rows(0, 1, 0).schema)
        width = n // 20
        for i in range(0, n, width):
            table.append(rows(i, i + width, 0))
        before = paths(table)
        data = pa.concat_tables([rows(0, 5000, 1), rows(n - 5000, n, 1)])
        start = time.monotonic()
        keys = ["region", "id"] if method.endswith("-pair") else ["id"]
        if method.startswith("native"):
            table.upsert(data, join_cols=keys)
        else:
            storage.load(
                cat,
                {"table": name, "mode": "upsert", "key": keys},
                data,
                "bench",
                {},
                lambda *_: None,
            )
        elapsed = time.monotonic() - start
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        after = paths(table.refresh())
        print(
            method,
            n,
            round(elapsed, 3),
            "seconds",
            round(rss / (1024**2 if sys.platform == "darwin" else 1024), 1),
            "MiB peak RSS",
            len(before - after),
            "of",
            len(before),
            "rewritten,",
            len(after - before),
            "created",
            flush=True,
        )
        assert table.scan().count() == n
        assert table.scan(row_filter="value = 1").count() == 10000


if __name__ == "__main__":
    if len(sys.argv) == 3:
        measure(sys.argv[1], int(sys.argv[2]))
    else:
        for n in (100000, 1000000):
            try:
                subprocess.run(
                    [sys.executable, __file__, sys.argv[1], str(n)],
                    timeout=62,
                    check=True,
                )
            except subprocess.TimeoutExpired:
                print(n, "timed out")
