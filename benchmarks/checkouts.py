"""Compare the speed and memory of two checkouts.

Run python benchmarks/checkouts.py OLD NEW, with a Python which has Icebrewer's
dependencies. OLD and NEW are the roots of two checkouts.

A preview (verify) and a run of one job (filter, dedupe, join, SQL, aggregate,
upsert with a check) are measured with a large and a small input, old and new
in turn, so that other load on the machine hits both alike. Every measurement
starts from the same loaded tables, with part of the input changed since.
Peak memory is that of the command's process.

Give the same checkout twice to see how far apart two equal sides can come out.
Linux and macOS.
"""

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

SMALL = 20
JOB = """\
name: Benchmark
collect:
  orders: orders.parquet
  customers: customers.parquet
transform:
  paid: {from: orders, filter: status = 'paid'}
  once: {from: paid, dedupe: id}
  joined: {join: [once, customers], by: customer_id, how: left}
  lines:
    from: joined
    sql: |
      SELECT id, customer_id, region, category, quantity,
             quantity * price AS amount
      FROM joined
  totals:
    from: lines
    group_by: region, category
    metrics:
      orders: count(*)
      amount: CAST(sum(amount) AS BIGINT)
serve:
  bench.lines:
    from: lines
    mode: upsert
    key: id
    check: {unique: id, min_rows: 1}
  bench.totals: {from: totals, mode: overwrite}
"""


def inputs(folder, rows, *, changed):
    """The job's two files. The changed input differs in one row of a hundred
    and has as many new rows. One order in fifty is in the file twice."""
    count = rows + (max(rows // 100, 1) if changed else 0)
    ids = pa.array(range(count), pa.int64())

    def cycle(size, step=1):
        return pa.array([i * step % size for i in range(count)], pa.int64())

    price = cycle(997)
    if changed:
        price = pc.if_else(pc.equal(cycle(100), 0), pc.add(price, 1), price)
    customers = max(rows // 100, 4)
    orders = pa.table(
        {
            "id": ids,
            "customer_id": cycle(customers, 7919),
            "category": pa.array([f"category-{i % 23}" for i in range(count)]),
            "status": pa.array(
                ["cancelled" if i % 10 == 9 else "paid" for i in range(count)]
            ),
            "quantity": cycle(9),
            "price": price,
        }
    )
    orders = pa.concat_tables([orders, orders.slice(0, max(rows // 50, 1))])
    pq.write_table(orders, folder / "orders.parquet")
    pq.write_table(
        pa.table(
            {
                "customer_id": pa.array(range(customers), pa.int64()),
                "region": pa.array([f"region-{i % 7}" for i in range(customers)]),
            }
        ),
        folder / "customers.parquet",
    )


class Side:
    """One checkout with its own project for each size of input."""

    def __init__(self, checkout, folder, rows):
        self.checkout = checkout.resolve()
        if not (self.checkout / "icebrewer" / "entry.py").is_file():
            sys.exit(f"Not a checkout of Icebrewer: {checkout}")
        home = folder / "home"
        line = home / "line"
        line.mkdir(parents=True, mode=0o700)
        # Its own line and memory choice: it neither waits for the jobs of
        # whoever runs this nor follows their settings.
        (line / "memory.json").write_text('{"choice": "much"}\n')
        self.env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("ICEBREWER_", "PYICEBERG_"))
        }
        self.env.pop("XDG_CONFIG_HOME", None)
        self.env.update(
            HOME=str(home),
            PYICEBERG_HOME=str(home),
            PYTHONPATH=str(self.checkout),
            ICEBREWER_CATALOG="local",
            ICEBREWER_SHARED=str(line),
        )
        # A project keeps absolute paths, so it is restored where it was made.
        self.project = folder / "project"
        self.saved = {size: folder / f"saved-{size}" for size in rows}
        found = subprocess.check_output(
            [sys.executable, "-c", "import icebrewer; print(icebrewer.__file__)"],
            env=self.env,
            cwd=folder,
            text=True,
        ).strip()
        if Path(found).resolve().parents[1] != self.checkout:
            sys.exit(f"{checkout} is not what Python imports, but {found}")
        for size, count in rows.items():
            self.project.mkdir()
            (self.project / "job.yaml").write_text(JOB)
            inputs(self.project, count, changed=False)
            self.command("run")
            inputs(self.project, count, changed=True)
            self.project.rename(self.saved[size])

    def command(self, action):
        """Wall time in seconds and peak memory in MiB of one command."""
        argv = [
            sys.executable,
            "-c",
            "from icebrewer.entry import main; raise SystemExit(main())",
            "--root",
            str(self.project),
            action,
            str(self.project / "job.yaml"),
            "--json",
        ]
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            start = time.perf_counter()
            process = subprocess.Popen(
                argv, env=self.env, cwd=self.project, stdout=out, stderr=err
            )
            try:
                _, status, used = os.wait4(process.pid, 0)
            except BaseException:
                process.kill()
                process.wait()
                raise
            seconds = time.perf_counter() - start
            process.returncode = os.waitstatus_to_exitcode(status)
            out.seek(0)
            err.seek(0)
            said = out.read().decode(errors="replace")
            if process.returncode:
                sys.exit(
                    f"{action} failed in {self.checkout}:\n{said}\n"
                    + err.read().decode(errors="replace")
                )
        return seconds, used.ru_maxrss / (2**20 if sys.platform == "darwin" else 1024)

    def measure(self, size, action):
        shutil.rmtree(self.project, ignore_errors=True)
        shutil.copytree(self.saved[size], self.project, symlinks=True)
        try:
            return self.command(action)
        finally:
            shutil.rmtree(self.project)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--json", type=Path, help="also write every measurement")
    args = parser.parse_args()
    if args.rows < 1 or args.rounds < 1:
        parser.error("--rows and --rounds must be at least 1")
    rows = {"large": args.rows, "small": SMALL}
    with tempfile.TemporaryDirectory(prefix="icebrewer-bench-") as folder:
        folder = Path(folder).resolve()
        sides = {}
        for name, checkout in (("old", args.old), ("new", args.new)):
            print(f"preparing {name}", file=sys.stderr, flush=True)
            sides[name] = Side(checkout, folder / name, rows)
        cases = [(s, a) for s in rows for a in ("verify", "run")]
        values = {(*case, name): [] for case in cases for name in sides}
        for number in range(args.rounds):
            print(f"round {number + 1}/{args.rounds}", file=sys.stderr, flush=True)
            for case in cases:
                for name, side in sides.items():
                    values[(*case, name)].append(side.measure(*case))
    print(f"{args.rounds} rounds, large {args.rows:,} rows, small {SMALL} rows")
    print("change: median of new/old of each round, with the lowest and highest round")
    print(f"{'case':<22}{'old':>11}{'new':>11}   change (range)")
    for size, action in cases:
        for index, unit in enumerate(("s", "MiB")):
            old, new = (
                [v[index] for v in values[size, action, name]] for name in sides
            )
            ratios = [(n / o - 1) * 100 for o, n in zip(old, new)]
            label = f"{size} {action} {'time' if unit == 's' else 'peak'}"
            digits = 2 if unit == "s" else 0
            print(
                f"{label:<22}"
                f"{statistics.median(old):>7.{digits}f} {unit:<3}"
                f"{statistics.median(new):>7.{digits}f} {unit:<3}"
                f" {statistics.median(ratios):+6.1f} % "
                f"({min(ratios):+.1f} to {max(ratios):+.1f})"
            )
    if args.json:
        args.json.write_text(
            json.dumps(
                [
                    {"size": s, "action": a, "side": n, "seconds_mib": v}
                    for (s, a, n), v in values.items()
                ]
            )
        )


if __name__ == "__main__":
    main()
