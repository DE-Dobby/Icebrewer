"""Random sequences of loads and table care against a model of the rows.

Each load, rerun, resume and rollback is the command in a process of its own,
killed at times at a commit or between two deletions. After each step the rows
of the table and of every kept snapshot are compared, and every file which kept
metadata refers to must be there. ``test_care_model.py`` runs seeds of it.
"""

import json
import os
import random
import subprocess
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from icebrewer import care, care_keep, files, storage
from icebrewer.care_guard import Refused

TARGET, RAW = "shop.orders", "raw.orders"


def job_text(cfg, check_fail=False, days_ago=1):
    mode, extra = cfg["mode"], []
    if mode == "upsert":
        extra.append("    key: id")
    if mode == "replace_date":
        extra.append("    date_column: day")
    table = []
    if cfg["part"]:
        table.append("      partition: [%s]" % cfg["part"])
    if cfg["sort"]:
        table.append("      sort: [id]")
    if table:
        extra += ["    table:"] + table
    if check_fail:
        extra += ["    check:", "      min_rows: 1000000"]
    head = "run_date: {days_ago: %d, timezone: UTC}\n" % days_ago if mode == "replace_date" else ""
    raw = "    save_raw: raw.orders\n" if cfg["raw"] else ""
    return (
            f"""{head}collect:
  orders:
    path: 'data/*.csv'
    only_new: {str(cfg["only_new"]).lower()}
{raw}serve:
  {TARGET}:
    from: orders
    mode: {mode}
"""
            + "\n".join(extra)
            + "\n"
    )


def norm(rows):
    return Counter((r["id"], r["v"], str(r["day"])) for r in rows)


# ---------------------------------------------------------------- the child

CHILD = r"""
import json, os, sys, time, pathlib
args = json.loads(sys.argv[1])
from icebrewer import care, care_store, engine, storage, care_lock, jobs
root = pathlib.Path(args["root"])
point = args.get("point")
count = [0]
if point:
    kind, n = point
    if kind.startswith("commit"):
        real = storage.LocalCatalog.commit_table
        def commit(self, *a, **k):
            count[0] += 1
            if count[0] == n and kind == "commit_before": os._exit(9)
            out = real(self, *a, **k)
            if count[0] == n and kind == "commit_after": os._exit(9)
            return out
        storage.LocalCatalog.commit_table = commit
    else:
        for owner, name in ((os, "unlink"), (pathlib.Path, "unlink")):
            def wrap(real):
                def unlink(path, *a, **k):
                    if ".icebrewer" in str(path):
                        count[0] += 1
                        if count[0] == n: os._exit(9)
                    return real(path, *a, **k)
                return unlink
            setattr(owner, name, wrap(getattr(owner, name)))
if args["do"] == "care":
    try:
        care.run(root, args["table"], args["parts"], keep_days=0, keep=args["keep"])
    except care.Refused as r:
        print(r.key)
else:
    from icebrewer import cli
    sys.argv = ["icebrewer", "--root", str(root), *args["argv"]]
    sys.exit(cli.main())
"""


def child(**args):
    # The child finds the package as the tests do, installed or not.
    source = str(Path(care.__file__).parents[1])
    path = os.pathsep.join(filter(None, [source, os.environ.get("PYTHONPATH")]))
    return subprocess.Popen(
        [sys.executable, "-c", CHILD, json.dumps(args)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=dict(os.environ, PYTHONPATH=path),
    )


# ---------------------------------------------------------------- the model


class Sequence:
    def __init__(self, seed, root):
        self.rng = r = random.Random(seed)
        self.root = root
        mode = r.choice(["append", "overwrite", "upsert", "replace_date", "create", "append", "upsert"])
        only = mode in ("append", "upsert") and r.random() < 0.45
        raw = mode in ("overwrite", "upsert") and r.random() < 0.35
        if raw:
            only = r.random() < 0.6
        part = r.choice([None, None, "day(day)", "day"]) if True else None
        self.cfg = dict(mode=mode, only_new=only, raw=raw, part=part, sort=r.random() < 0.4)
        self.names = [TARGET] + ([RAW] if raw else [])
        self.state = {n: dict(rows=Counter(), loaded=frozenset()) for n in self.names}
        self.seen = {n: {} for n in self.names}  # snapshot -> rows
        self.known = {n: {} for n in self.names}  # snapshot -> state, rollback targets
        self.numbers = {n: {} for n in self.names}
        self.files = {}  # name -> rows of each csv
        self.ids = 0
        self.runs = []
        self.log = []
        self.pending = None
        self.resumed = 0
        self.refused = Counter()
        (self.root / "data").mkdir()

    # -- helpers

    def table(self, name):
        return storage.catalog(self.root).load_table(name)

    def exists(self, name):
        return storage.catalog(self.root).table_exists(name)

    def new_file(self):
        r, mode = self.rng, self.cfg["mode"]
        if not self.cfg["only_new"]:
            for old in (self.root / "data").glob("*.csv"):
                old.unlink()
            self.files.clear()
        days_ago = r.randint(1, 3)
        today = datetime.now(timezone.utc).date()
        day = today - timedelta(days_ago) if mode == "replace_date" else date(2026, 1, r.randint(1, 3))
        rows, used = [], set()
        for _ in range(r.randint(1, 4)):
            update = mode == "upsert" and not self.cfg["raw"] and self.ids and r.random() < 0.5
            if update:
                i = r.randrange(self.ids)
                loaded = self.state[TARGET]["loaded"]
                pending = {row[0] for f, rs in self.files.items() if f not in loaded for row in rs}
                if i in used or i in pending:
                    continue
            else:
                i = self.ids
                self.ids += 1
            used.add(i)
            d = day if mode == "replace_date" else date(2026, 1, r.randint(1, 3))
            rows.append((i, r.randint(0, 9), str(d)))
        name = f"f{len(self.log):04}.csv"
        (self.root / "data" / name).write_text("id,v,day\n" + "".join(f"{i},{v},{d}\n" for i, v, d in rows))
        self.files[name] = rows
        return days_ago, str(day)

    def expect(self, check_fail, day):
        """The state of each table after a load of what lies in the folder."""
        cfg, mode = self.cfg, self.cfg["mode"]
        after = {n: dict(s) for n, s in self.state.items()}
        source = RAW if cfg["raw"] else TARGET
        loaded = self.state[source]["loaded"]
        fresh = [f for f in sorted(self.files) if f not in loaded] if cfg["only_new"] else sorted(self.files)
        incoming = Counter(row for f in fresh for row in self.files[f])
        if cfg["raw"]:
            if cfg["only_new"]:
                if fresh:
                    after[RAW] = dict(rows=self.state[RAW]["rows"] + incoming, loaded=loaded | set(fresh))
                incoming = after[RAW]["rows"]
            else:
                after[RAW] = dict(rows=incoming, loaded=frozenset())
        if check_fail or (cfg["only_new"] and not cfg["raw"] and not fresh):
            return after
        before = self.state[TARGET]["rows"]
        if mode in ("append", "create"):
            rows = before + incoming
        elif mode == "overwrite":
            rows = incoming
        elif mode == "upsert":
            new = {k[0] for k in incoming}
            rows = Counter({k: c for k, c in before.items() if k[0] not in new}) + incoming
        else:
            rows = Counter({k: c for k, c in before.items() if k[2] != day}) + incoming
        kept = loaded | set(fresh) if cfg["only_new"] and not cfg["raw"] else frozenset()
        after[TARGET] = dict(rows=rows, loaded=kept)
        return after

    def read(self, name, snapshot=None):
        t = self.table(name)
        scan = t.scan(snapshot_id=snapshot) if snapshot else t.scan()
        return norm(scan.to_arrow().to_pylist())

    def check(self):
        for name in self.names:
            if not self.exists(name):
                assert not self.state[name]["rows"], f"{name} is gone"
                continue
            t = self.table(name)
            got = self.read(name)
            assert got == self.state[name]["rows"], f"{name} current: extra {got - self.state[name]['rows']} missing {self.state[name]['rows'] - got}"
            for s in t.metadata.snapshots:
                rows = self.read(name, s.snapshot_id)
                first = self.seen[name].setdefault(s.snapshot_id, rows)
                assert rows == first, f"{name} snapshot {s.snapshot_id} changed"
            current = t.metadata.current_snapshot_id
            if current is not None:
                self.known[name][current] = dict(self.state[name])
            self.referenced(t)
            published = storage.published(t)
            for i, number in care_keep.numbers(t, published).items():
                assert self.numbers[name].setdefault(i, number) == number, f"{name}: history number of {i} moved"

    def referenced(self, t):
        def there(location):
            assert os.path.isfile(location.removeprefix("file://")), f"gone: {location}"

        there(t.metadata_location)
        for e in t.metadata.metadata_log:
            there(e.metadata_file)
        for k, v in t.properties.items():
            if k.startswith(files.PROPERTY + "."):
                there(v.split(" ", 1)[1])
        for s in t.metadata.snapshots:
            there(s.manifest_list)
            if ref := s.summary.get(files.PROPERTY):
                there(ref.split(" ", 1)[1])
            for m in s.manifests(t.io):
                there(m.manifest_path)
                for e in m.fetch_manifest_entry(t.io, discard_deleted=True):
                    there(e.data_file.file_path)

    def age(self):
        then = time.time() - self.rng.choice([4, 40, 400]) * 86400
        for p in (self.root / ".icebrewer").rglob("*"):
            if p.is_file() and p.suffix in (".parquet", ".avro", ".json"):
                os.utime(p, (then, then))

    def has_run(self, name, run):
        if not self.exists(name):
            return False
        t = self.table(name)
        return files.run_snapshot(t, run, None) is not None or files.noop(t, run, None) is not None

    # -- the steps

    def command(self, *argv, point=None, care_beside=None):
        p = child(root=str(self.root), do="command", argv=list(argv), point=point)
        if care_beside:  # care in this process, at the same time
            time.sleep(self.rng.random() * 0.6 + 0.2)
            try:
                care.run(self.root, care_beside, keep_days=0, keep=1)
            except Refused as refusal:
                assert refusal.key in ("careBusy", "careBusyUnnamed", "careTaken", "careMoved"), refusal.key
        out, err = p.communicate(timeout=180)
        return p.returncode, out + err

    def job(self, check_fail=False, days_ago=1):
        path = self.root / "orders.yaml"
        path.write_text(job_text(self.cfg, check_fail, days_ago))
        return str(path)

    def load(self, check_fail=False, how="plain"):
        self.pending = None
        days_ago, day = self.new_file()
        run = f"run{len(self.log)}"
        job = self.job(check_fail, days_ago)
        if self.cfg["mode"] == "create" and self.state[TARGET]["rows"]:
            code, said = self.command("run", job, "--run-id", run)
            assert code, "create into a filled table did not fail"
            return "create refused"
        after = self.expect(check_fail, day)
        if self.cfg["mode"] == "upsert" and not self.cfg["raw"]:
            loaded = self.state[TARGET]["loaded"]
            ids = [row[0] for f, rs in self.files.items() if f not in loaded for row in rs]
            if len(ids) != len(set(ids)):  # refused, two versions of one row
                code, said = self.command("run", job, "--run-id", run)
                assert code and "Duplicate key" in said, said[-1500:]
                return "duplicate refused"
        point = None
        if how == "killed":
            point = [self.rng.choice(["commit_before", "commit_after"]), self.rng.randint(1, len(self.names))]
        other = None
        if how == "beside":
            other = self.rng.choice(self.names)
            other = other if self.exists(other) else None
        code, said = self.command("run", job, "--run-id", run, point=point, care_beside=other)
        if how == "killed" and code == 9:
            for n in self.names:
                if self.has_run(n, run):
                    self.state[n] = after[n]
            self.pending = (after, run)
            if self.rng.random() < 0.7:
                return f"killed {point} " + self.resume()
            return f"killed {point}"
        if check_fail:
            assert code or after == self.state, "a failing check passed"
        else:
            assert code == 0, said[-1500:]
        self.state = after
        if not check_fail and all(self.has_run(n, run) for n in self.names):
            self.runs.append((run, days_ago, set(self.files)))
        return "loaded"

    def rerun(self):
        if not self.runs:
            return "-"
        run, days_ago, _ = self.rng.choice(self.runs)
        code, said = self.command("run", self.job(days_ago=days_ago), "--run-id", run)
        if code:
            assert self.cfg["raw"] and "removed the snapshot" in said or self.cfg["mode"] == "create", said[-1500:]
        return f"{run} {code}"

    def resume(self):
        """Finish a killed run, maybe after care."""
        if not self.pending:
            return "-"
        after, run = self.pending
        if self.rng.random() < 0.7:
            self.tidy()
            if not self.pending:
                return "-"
        self.pending = None
        code, said = self.command("run", str(self.root / "orders.yaml"), "--resume")
        if code == 0:
            self.state = after
            self.resumed += 1
            return "resumed"
        for n in self.names:
            if self.has_run(n, run):
                self.state[n] = after[n]
        self.refused[said.strip().splitlines()[-1][:120]] += 1
        return "not resumed"

    def rollback(self):
        name = self.rng.choice(self.names)
        if not self.exists(name):
            return "-"
        published = {s.snapshot_id for s in storage.published(self.table(name))}
        choices = sorted(published & set(self.known[name]))
        if not choices:
            return "-"
        to = self.rng.choice(choices)
        self.pending = None
        code, said = self.command("rollback", name, str(to))
        assert code == 0, said[-1500:]
        self.state[name] = dict(self.known[name][to])
        return f"{name} -> {to}"

    def tidy(self, how="plain"):
        name = self.rng.choice(self.names)
        if not self.exists(name):
            return "-"
        parts = self.rng.choice([["expire"], ["compact"], ["orphans"], list(care.PARTS), list(care.PARTS)])
        keep = self.rng.randint(1, 4)
        if how == "killed":
            point = self.rng.choice([["commit_before", 1], ["commit_after", 1], ["commit_before", 2], ["commit_after", 2]] + [["unlink", n] for n in range(1, 7)])
            p = child(root=str(self.root), do="care", table=name, parts=parts, keep=keep, point=point)
            _, err = p.communicate(timeout=120)
            assert p.returncode in (0, 9), err[-2000:]
            return f"{name} {parts} {point} rc={p.returncode}"
        if how == "two":
            p = child(root=str(self.root), do="care", table=name, parts=parts, keep=keep)
            time.sleep(self.rng.random() * 0.4 + 0.2)
            try:
                care.run(self.root, name, keep_days=0, keep=1)
            except Refused as refusal:
                assert refusal.key in ("careTaken", "careMoved"), refusal.key
            out, err = p.communicate(timeout=180)
            assert p.returncode == 0, err[-2000:]
            assert out.strip() in ("", "careTaken", "careMoved"), out
            return f"two {name}"
        found = care.preview(care.Table(self.root, care.open_catalog(self.root), name), 0, keep)
        later = self.rng.random() < 0.3 and not self.pending
        if later:
            time.sleep(0.005)
            self.load()
        result = care.run(self.root, name, parts, keep_days=0, keep=keep, as_of=found["as_of"])
        assert not result.get("failed"), result
        for item in result["done"]:
            assert "error" not in item and "refused" not in item, result
            part = item["part"]
            shown = found[part]["count"]
            if part == "expire":
                assert item["count"] == shown if not later else item["count"] <= shown + 0, f"expire: shown {shown}, did {item['count']} later={later}"
            elif part == "orphans" and parts == ["orphans"]:
                assert item["count"] <= shown if later else item["count"] == shown, f"orphans: shown {shown}, did {item['count']}"
            elif part == "compact" and parts == ["compact"] and not later:
                assert (item["count"], item["into"]) == (shown, found[part]["into"]), f"compact: {shown} {item}"
        return f"{name} {parts} keep={keep} later={later}"

    def junk(self):
        for name in self.names:
            folder = self.root / ".icebrewer" / name.replace(".", os.sep) / "data"
            if folder.is_dir():
                (folder / f"junk{len(self.log)}.parquet").write_bytes(b"x" * 10)
        return ""

    def step(self):
        ops = dict(load=30, fail=5, rerun=12, rollback=10, tidy=22, age=8, junk=3,
                   killed_load=6, resume=10, killed_tidy=8, beside=3, two=2)
        op = self.rng.choices(list(ops), list(ops.values()))[0]
        self.log.append((op,))
        if op == "load":
            said = self.load()
        elif op == "fail":
            said = self.load(check_fail=True)
        elif op == "killed_load":
            said = self.load(how="killed")
        elif op == "beside":
            said = self.load(how="beside")
        elif op == "killed_tidy":
            said = self.tidy("killed")
        elif op == "two":
            said = self.tidy("two")
        else:
            said = getattr(self, op)()
        self.log.append((op, said))
        self.check()
        return op


def run(seed, steps, root):
    """One sequence. A failure says the seed, the job and the last steps."""
    sequence = Sequence(seed, root)
    try:
        sequence.load()
        sequence.check()
        for _ in range(steps):
            sequence.step()
    except Exception as exc:
        last = "\n".join(map(str, sequence.log[-16:]))
        raise AssertionError(f"seed {seed} {sequence.cfg}\n{last}") from exc
