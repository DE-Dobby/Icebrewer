"""Run with PYTHONPATH=. python benchmarks/compare.py [overwrite|upsert]."""

import os
import resource
import sys
import tempfile
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from icebrewer import jobs, preview

os.environ["ICEBREWER_CATALOG"] = "local"
mode = sys.argv[1] if len(sys.argv) > 1 else "overwrite"
assert mode in ("overwrite", "upsert")
with tempfile.TemporaryDirectory() as root:
    root = Path(root)
    path = root / "test.yaml"
    data = root / "input.parquet"
    load = "mode: upsert, key: id" if mode == "upsert" else "mode: overwrite"
    path.write_text(
        "collect: {source: input.parquet}\nserve: {db.sales: {from: source, "
        + load
        + "}}"
    )
    arr = pa.array(range(1000000))
    pq.write_table(pa.table({"id": arr, "amount": arr}), data)
    jobs.run(root, path)
    pq.write_table(
        pa.table(
            {"id": arr, "amount": pc.if_else(pc.less(arr, 10000), pc.add(arr, 1), arr)}
        ),
        data,
    )
    t = time.perf_counter()
    result = preview.run(root, path, None, key="id")
    elapsed = time.perf_counter() - t
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (
        2**20 if sys.platform == "darwin" else 1024
    )
    assert result["ok"], result["errors"]
    diff = result["targets"]["db.sales"]["comparison"]
    assert diff["changed"] == 10000 and diff["unchanged"] == 990000
    print(
        f"{mode} · 1,000,000 rows · 10,000 changes · verify {elapsed:.3f} s · peak including setup {peak:.1f} MiB"
    )
