"""Random lives of a source and its table, every load through the command.

The rule: after a run which says it succeeded, the table holds each row as the
source does. Excused are only what the guide names: a row deleted in the source,
and a change whose value of the column already lay below what the next run reads
(committed later than the overlap, or without touching the column). A run which
cannot keep the rule has to fail, saying why, and leave the table as it was.

The stand-in driver filters by the bounds of the real plan; the SQL itself is
tried against servers elsewhere. INCREMENTAL_SEEDS=0:200 runs more lives."""

import contextlib
import io
import json
import math
import os
import random
import subprocess
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow as pa
import pytest

from icebrewer import cli, incremental, storage

from incremental_child import save
from incremental_source import Source, doc, mark, table

SEEDS = os.getenv("INCREMENTAL_SEEDS", "0:8").split(":")
TABLE = "shop.orders"
CHILD = Path(__file__).with_name("incremental_child.py")
SERVERS = ["postgresql://u:p@one.example/shop", "postgresql://u:p@two.example/shop"]
BERLIN = ZoneInfo("Europe/Berlin")
STATS = Counter()


class Life:
    def __init__(self, seed, root, monkeypatch):
        self.seed, self.root, self.patch = seed, root, monkeypatch
        self.chance = chance = random.Random(seed)
        self.kind = chance.choice(["naive", "zoned", "date", "int", "autumn"])
        self.mode = chance.choice(["upsert", "upsert", "append"])
        if self.kind == "date":
            self.mode = "upsert"  # append by a date is refused.
        self.precision = chance.choice([1, 1000, 1_000_000])  # in microseconds
        self.overlap = None
        if self.mode == "append":
            pass  # An overlap is refused.
        elif self.kind in ("naive", "zoned", "autumn"):
            self.overlap = chance.choice(["0", "10m", "2h", None])
        elif self.kind == "date":
            self.overlap = chance.choice(["0", "24h", "2d", None])
        self.margin = self.length()
        kind = {
            "naive": pa.timestamp("us"),
            "autumn": pa.timestamp("us"),
            "zoned": pa.timestamp("us", tz="UTC"),
            "date": pa.date32(),
            "int": pa.int64(),
        }[self.kind]
        self.source = Source(monkeypatch, root, id=pa.int64(), at=kind, v=pa.string())
        # The clock of the source. In autumn it passes the hour which repeats.
        self.clock = (
            datetime(2025, 10, 25, 23, 30, tzinfo=timezone.utc)
            if self.kind == "autumn"
            else datetime(2025, 3, 1, 12, tzinfo=timezone.utc)
        )
        self.number = 1000
        self.ids = 0
        self.ever = set()
        self.excused = set()
        self.definitions = {}  # What each source digest stands for.
        self.kills = self.runs = 0
        self.run_ids = []
        self.server = SERVERS[0]
        self.table_name = "public.orders"
        self.condition = None
        monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", self.server)
        self.path = root / "orders.yaml"
        self.other = root / "other.yaml"
        self.log = []

    def length(self):
        if self.kind == "int":
            return 0
        if self.overlap is None:
            if self.mode == "append":
                return timedelta()
            length = timedelta(minutes=10)
        else:
            n, unit = self.overlap, self.overlap[-1]
            seconds = dict(m=60, h=3600, d=86400)
            length = timedelta(
                seconds=int(n[:-1]) * seconds[unit] if unit in seconds else int(n)
            )
        if self.kind == "date":
            return timedelta(days=math.ceil(length / timedelta(days=1)))
        return length

    # The source.

    def stamp(self, back=timedelta()):
        if self.kind == "int":
            return self.number
        moment = self.clock - back
        if self.kind == "date":
            return moment.date()
        micro = moment.microsecond + moment.second * 1_000_000
        micro -= micro % self.precision
        moment = moment.replace(second=0, microsecond=0) + timedelta(microseconds=micro)
        if self.kind == "autumn":
            return moment.astimezone(BERLIN).replace(tzinfo=None)
        return moment if self.kind == "zoned" else moment.replace(tzinfo=None)

    def tick(self):
        step = self.chance.choice([0, 0, 1, 2, 5, 40, 1500])
        self.number += self.chance.choice([0, 0, 1, 1, 7])
        if step:
            self.clock += timedelta(
                minutes=step, microseconds=self.chance.randint(0, 59_999_999)
            )
        # A step of 0 gives several rows one value, also across two runs.

    def marked(self):
        if not storage.catalog(self.root).table_exists(TABLE):
            return None
        text = mark(self.root)
        if text is None:
            return None
        if self.kind == "int":
            return int(text)
        read = date if self.kind == "date" else datetime
        return read.fromisoformat(text)

    def definition(self):
        return self.table_name, self.condition, os.environ["ICEBREWER_CONNECTION_SHOP"]

    def recorded(self):
        """The definition under which the present mark of the table was read."""
        if not storage.catalog(self.root).table_exists(TABLE):
            return None
        found = incremental.look_back(table(self.root))[2]
        return found and self.definitions.setdefault(
            found["source"], self.definition()
        )

    def below(self, value):
        """Whether no later run from the present mark reads this value."""
        found = self.marked()
        if found is None:
            return False
        if self.mode == "append":
            return value <= found
        try:
            return value < found - (self.margin or type(found - found)())
        except TypeError:
            return value < found

    def write(self, id, at, v):
        fresh = id not in self.source.rows
        self.source.put(id, at=at, v=v)
        self.ever.add(id)
        if at is not None and self.below(at):
            self.excused.add(id)
            STATS["row below the bound"] += 1
        elif fresh or self.mode == "upsert":
            self.excused.discard(id)

    def change(self):
        self.tick()
        rows = self.source.rows
        kinds = ["new"] * 4 + ["late", "far late", "delete"]
        if self.mode == "upsert":
            kinds += ["update"] * 3 + ["untouched"]
        what = self.chance.choice(kinds)
        STATS["change " + what] += 1
        if what in ("update", "untouched", "delete") and rows:
            id = self.chance.choice(sorted(rows))
            if what == "delete":
                del rows[id]
                return
            at = self.stamp() if what == "update" else rows[id]["at"]
            self.write(id, at, f"u{self.chance.random()}")
            return
        self.ids += 1
        at = self.stamp()
        if what in ("late", "far late"):
            most = self.margin if self.kind != "int" else 0
            if self.kind == "int":
                at = self.number - self.chance.randint(0, 3)
            else:
                back = most * self.chance.random()
                if what == "far late":
                    back = most + timedelta(hours=self.chance.randint(1, 60))
                at = self.stamp(back)
        self.write(self.ids, at, f"n{self.ids}")

    # The job.

    def define(self, path=None, *, condition=None):
        condition = condition or self.condition
        column = "at"
        source = f"    overlap: {self.overlap}\n" if self.overlap is not None else ""
        text = doc(mode=self.mode, column=column, source=source)
        text = text.replace("table: public.orders", f"table: {self.table_name}")
        check = "check: {not_null: [v]}}\n"
        text = text.rstrip().removesuffix("}") + ", " + check
        if condition:
            step = f"kept: {{from: orders, filter: {json.dumps(condition)}}}"
            text = text.replace("from: orders,", "from: kept,")
            text = text.replace("serve:\n", f"transform:\n  {step}\nserve:\n")
        (path or self.path).write_text(text)

    # The command.

    def command(self, *words, env=None):
        argv = ["run", str(words[0]), "--root", str(self.root), *words[1:]]
        if env is None:
            out, err = io.StringIO(), io.StringIO()
            old = sys.argv
            sys.argv = ["icebrewer", *argv]
            code = 0
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    cli.main()
            except SystemExit as exc:
                code = exc.code
            finally:
                sys.argv = old
            return code, out.getvalue() + err.getvalue()
        return self.finish(self.start(argv, env))

    def start(self, argv, env):
        kept = self.root / "source.pickle"
        save(self.source, kept)
        path = os.pathsep.join([str(CHILD.parents[1]), str(CHILD.parent)])
        env = dict(os.environ, IB_SOURCE=str(kept), PYTHONPATH=path, **env)
        return subprocess.Popen(
            [sys.executable, str(CHILD), *argv],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def finish(self, process):
        out, _ = process.communicate(timeout=120)
        return process.returncode, out

    def held(self):
        if not storage.catalog(self.root).table_exists(TABLE):
            return []
        return sorted(
            table(self.root).scan().to_arrow().to_pylist(), key=lambda r: r["id"]
        )

    # What a run must say.

    def refusal(self, from_start=False, rewritten=False):
        """The words a run of the present state must fail with, or None."""
        values = [r["at"] for r in self.source.rows.values()]
        found = None if from_start else self.marked()
        if rewritten and not from_start:
            return "was rewritten since"
        if not from_start and self.recorded() not in (None, self.definition()):
            return "What is read has changed"
        if None in values:
            return "Rows without at"
        if found is not None and (not values or max(values) < found):
            return "gone back"
        return None

    def succeed(self, *words, env=None):
        before = self.held()
        fresh = "--from-start" in words
        code, out = self.command(self.path, *words, env=env)
        assert code == 0, (self.seed, self.log[-12:], words, out)
        self.runs += 1
        self.recorded()
        if fresh:
            self.excused.clear()
        self.compare()
        return before

    def fail(self, said, *words):
        before = self.held()
        code, out = self.command(self.path, *words)
        assert code != 0 and said in out, (self.seed, self.log, said, code, out)
        assert self.held() == before, (self.seed, self.log, said)
        STATS["refused: " + said] += 1

    def run(self, *words, env=None):
        said = self.refusal(from_start="--from-start" in words)
        if said:
            self.fail(said, *words)
        else:
            self.succeed(*words, env=env)
        return not said

    def compare(self):
        rows = self.held()
        ids = [r["id"] for r in rows]
        assert len(ids) == len(set(ids)), (self.seed, self.log, "doubled", ids)
        assert set(ids) <= self.ever, (self.seed, self.log, "from nowhere")
        held = {r["id"]: r for r in rows}
        for id, row in self.source.rows.items():
            if id not in self.excused:
                assert held.get(id) == row, (
                    self.seed,
                    self.log,
                    (self.kind, self.mode, self.overlap, self.precision, self.log[-8:]),
                    id,
                    held.get(id),
                    row,
                    mark(self.root),
                )

    # Events.

    def drop(self):
        storage.catalog(self.root).drop_table(TABLE)
        self.excused.clear()
        # What the source no longer holds does not come back.
        self.ever = set(self.source.rows)

    def event(self):
        event = self.chance.choice(
            ["run"] * 8
            + [
                "killed before",
                "killed after",
                "resume",
                "old run id",
                "rollback",
                "from start",
                "null",
                "future",
                "failed check",
                "went back",
                "during read",
                "nothing new",
                "overwritten",
                "renamed",
                "other query",
                "other server",
                "dropped",
                "two at once",
                "second job",
            ]
        )
        self.log.append(event)
        STATS["event " + event] += 1
        chance = self.chance
        if event.startswith("killed"):
            if self.kills < 3 and not self.refusal() and len(self.source.rows):
                self.kills += 1
                before = self.held(), self.marked()
                after = event.endswith("after")
                code, out = self.command(
                    self.path, env={"IB_KILL": "after" if after else "before"}
                )
                # 0: there was nothing to publish.
                assert code in (0, 9), (self.seed, self.log, out)
                if code == 9 and not after:
                    assert (self.held(), self.marked()) == before, (self.seed, self.log)
                if code == 9:
                    STATS["process " + event] += 1
                    if chance.random() < 0.5:
                        self.change()
                        self.log.append("resume after kill")
                        said = self.refusal()
                        code, out = self.command(self.path, "--resume")
                        if code == 0:
                            self.run()
                        else:
                            assert (said and said in out) or "resume" in out, (
                                self.seed,
                                self.log,
                                out,
                            )
        elif event == "resume":
            # A run fails on its check, the source is corrected, and it is resumed.
            if not self.refusal() and self.source.rows:
                self.bad_check()
                code, out = self.command(self.path, "--resume")
                STATS["resumed" if code == 0 else "resume refused"] += 1
                if code == 0:
                    self.run()
                else:
                    assert "resume" in out or self.refusal(), (self.seed, self.log, out)
        elif event == "failed check":
            if not self.refusal() and self.source.rows:
                self.bad_check()
        elif event == "old run id":
            if self.run_ids:
                old = chance.choice(self.run_ids)
                before = self.held()
                code, out = self.command(self.path, "--run-id", old)
                STATS["old run id ran" if code == 0 else "old run id refused"] += 1
                if code != 0:
                    assert self.held() == before, (self.seed, self.log, out)
        elif event == "rollback":
            if storage.catalog(self.root).table_exists(TABLE):
                earlier = storage.published(table(self.root))
                storage.rollback(
                    storage.catalog(self.root),
                    TABLE,
                    chance.choice(earlier).snapshot_id,
                )
        elif event == "from start":
            if self.mode == "append":
                self.fail("a second time", "--from-start")
            else:
                self.run("--from-start")
        elif event in ("null", "future"):
            if event == "future" and self.kind == "int":
                return
            self.ids += 1
            now = datetime.now(timezone.utc) + timedelta(days=3)
            far = dict(date=now.date(), zoned=now).get(
                self.kind, now.replace(tzinfo=None)
            )
            self.source.put(self.ids, at=None if event == "null" else far, v="bad")
            self.ever.add(self.ids)
            values = [r["at"] for r in self.source.rows.values()]
            if event == "null":
                self.fail("Rows without at")
            elif None not in values:
                self.fail("in the future")
            del self.source.rows[self.ids]
        elif event == "went back":
            values = [r["at"] for r in self.source.rows.values()]
            if values:
                high = max(values)
                for id in [i for i, r in self.source.rows.items() if r["at"] == high]:
                    del self.source.rows[id]
                if not self.run():
                    self.recover()
        elif event == "during read":
            # Rows committed while the source is read are due at the next run.
            if self.refusal() or not self.source.rows:
                return
            self.source.after_read = lambda: [self.change() for _ in range(2)]
            code, out = self.command(self.path)
            assert code == 0, (self.seed, self.log, out)
            self.source.after_read = None
            held = {r["id"]: r for r in self.held()}
            for id, row in self.source.rows.items():
                if held.get(id) != row and self.below(row["at"]):
                    self.excused.add(id)
            self.run()
        elif event == "nothing new":
            if self.run():
                before = table(self.root).current_snapshot().snapshot_id
                self.run()
                after = table(self.root).current_snapshot().snapshot_id
                STATS["quiet" if before == after else "not quiet"] += 1
        elif event == "overwritten":
            if storage.catalog(self.root).table_exists(TABLE):
                found = table(self.root)
                data = found.scan().to_arrow()
                if data.num_rows > 1:
                    found.overwrite(data.slice(1))
                    said = self.refusal(rewritten=True)
                    self.fail(said)
                    self.recover()
        elif event in ("renamed", "other query", "other server"):
            if self.marked() is None:
                return
            before = self.table_name, self.condition
            if event == "renamed":
                self.table_name += "_new"
            elif event == "other query":
                self.condition = f"id > -{self.runs}{len(self.log)}"
            else:
                other = SERVERS[1 - SERVERS.index(self.server)]
                self.patch.setenv("ICEBREWER_CONNECTION_SHOP", other)
            self.define()
            self.fail("What is read has changed")
            if chance.random() < 0.6:  # Back to what it was.
                self.table_name, self.condition = before
                self.patch.setenv("ICEBREWER_CONNECTION_SHOP", self.server)
                self.define()
            else:
                self.server = os.environ["ICEBREWER_CONNECTION_SHOP"]
                self.recover()
        elif event == "dropped":
            if storage.catalog(self.root).table_exists(TABLE):
                self.drop()
                self.run()
        elif event == "two at once":
            if not self.refusal() and self.source.rows:
                argv = ["run", str(self.path), "--root", str(self.root)]
                both = [self.start(argv, {"IB_PAUSE": "1"}) for _ in range(2)]
                results = [self.finish(p) for p in both]
                codes = [c for c, _ in results]
                STATS[f"two at once {sorted(codes)}"] += 1
                assert 0 in codes, (self.seed, self.log, results)
                for code, out in results:
                    assert code == 0 or "running" in out or "conflict" in out, out
                self.compare()
        elif event == "second job":
            # Another job into the same table, reading the same or less of it.
            if self.marked() is None or self.refusal():
                return
            condition = chance.choice([None, "id > 3"])
            self.define(self.other, condition=condition)
            before = self.held()
            code, out = self.command(self.other)
            if condition:
                assert code != 0 and "has changed" in out, (self.seed, self.log, out)
                assert self.held() == before
            else:
                STATS["second job ran" if code == 0 else "second job refused"] += 1
                if code == 0:
                    self.compare()
        else:
            self.run()

    def bad_check(self):
        """One row fails the check, then is corrected in the source."""
        self.tick()
        self.ids += 1
        self.write(self.ids, self.stamp(), None)
        read = self.refusal() is None and self.ids not in self.excused
        before = self.held()
        code, out = self.command(self.path)
        if read:
            assert code != 0 and self.held() == before, (self.seed, self.log, out)
            STATS["failed check"] += 1
        self.source.put(self.ids, v="corrected")

    def recover(self):
        """What a person does after a refusal which asks to read everything."""
        if self.mode == "append":
            self.drop()
            self.run()
        elif self.run("--from-start"):
            STATS["read again"] += 1


@pytest.mark.parametrize("seed", range(int(SEEDS[0]), int(SEEDS[1])))
def test_a_random_life_keeps_the_rows(tmp_path, monkeypatch, seed):
    life = Life(seed, tmp_path, monkeypatch)
    life.define()
    for _ in range(3):
        life.change()
    life.run()
    for step in range(30):
        for _ in range(life.chance.randint(0, 4)):
            life.change()
        life.event()
        if step % 5 == 4 and storage.catalog(tmp_path).table_exists(TABLE):
            life.run()
            history = storage.published(table(tmp_path))
            life.run_ids = [
                r for s in history if (r := s.summary.get("run-id"))
            ]
    life.run()
    if out := os.getenv("INCREMENTAL_STATS"):
        with open(out, "a") as stream:
            stream.write(json.dumps(dict(STATS, **{"lives": 1, "runs": life.runs})) + "\n")
        STATS.clear()
