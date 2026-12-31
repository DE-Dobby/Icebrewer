"""Every reader of a run says of a table what the table itself holds. ``rows`` of
a step is what the run wrote; ``committed`` is the table after it, in every mode."""
# ruff: noqa: F811  (fixtures of another test file)

import datetime as dt
import json
import re
import subprocess

from icebrewer import day_history, jobs, overview, storage
from tests.test_collect_runs import (  # noqa: F401 (fixtures)
    command,
    icebrewer,
    project,
    services,
)

def held(root, table):
    return storage.catalog(root).load_table(table).scan().count()


def week(started):
    """The eight days around the run, so that midnight may pass during a test."""
    day = dt.datetime.fromisoformat(started).astimezone(dt.timezone.utc).date()
    start = dt.datetime.combine(day, dt.time(), dt.timezone.utc)
    return [(start + dt.timedelta(days=i - 3)).isoformat() for i in range(8)]


def agrees(root, name, ran):
    """Compare each reader of the latest run of a job with the catalog."""
    told = [s for s in ran["steps"].values() if s.get("table")]
    totals = {s["table"]: held(root, s["table"]) for s in told}
    # A step which saved nothing says no total, and no other one.
    wrote = {s["table"]: totals[s["table"]] for s in told if "committed" in s}
    assert {s["table"]: s["committed"] for s in told if "committed" in s} == wrote
    assert all(
        s.get("outcome") in ("unchanged", "no_new_files")
        for s in told
        if "committed" not in s
    ), name

    listed = next(j for j in overview.listing(root) if j["id"] == name)
    targets = {t["table"]: t for t in listed["targets"]}
    assert {t: targets[t]["rows"] for t in totals} == totals, name

    loads = {k: s for k, s in ran["steps"].items() if s.get("table")}
    for read in (jobs.logs, day_history.run):
        steps = read(root, name, ran["run_id"])["steps"]
        assert {k: steps[k].get("committed") for k in loads} == {
            k: s.get("committed") for k, s in loads.items()
        }, name

    edges = week(jobs.logs(root, name, ran["run_id"])["started"])
    found = day_history.week(root, edges, 3, job=name)["runs"]
    entry = next(r for r in found if r["run_id"] == ran["run_id"])
    assert {
        t["table"]: t["committed"]
        for t in entry["tables"]
        if t.get("committed") is not None
    } == wrote, name
    return targets


def said(root, *args):
    """What a person reads on the command line."""
    done = subprocess.run(
        command(root, *args),
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
        timeout=240,
    )
    return done.stdout


def printed_totals(root, text, tables):
    found = [int(n.replace(",", "")) for n in re.findall(r"snapshot: ([\d,]+) row", text)]
    assert sorted(found) == sorted(held(root, t) for t in tables), text


def test_replace_from_says_the_total_and_what_it_replaced(project, services):
    state = services.state
    jobs.apply(project, project / "bitcoin.yaml")
    first = icebrewer(project, "run", "bitcoin.yaml")
    assert first["rounds"] == 3
    targets = agrees(project, "bitcoin", first)
    assert targets["btc.blocks"]["replaced"] == dict(
        again=0, new=held(project, "btc.blocks"), removed=0
    )

    before = held(project, "btc.blocks")
    state.btc.reorganise(3)
    state.btc.mine(7)
    ran = icebrewer(project, "run", "bitcoin.yaml")
    targets = agrees(project, "bitcoin", ran)
    blocks = targets["btc.blocks"]
    assert blocks["rows"] == before + 7
    assert blocks["replaced"] == dict(again=3, new=7, removed=3)
    assert (blocks["added"], blocks["deleted"]) == (10, 3)
    assert targets["btc.txs"]["replaced"]["new"] > 0

    # History written before this said in committed what the run wrote.
    with jobs.database(project) as db:
        where, values = " WHERE run_id=?", (ran["run_id"],)
        kept = json.loads(db.execute("SELECT steps FROM runs" + where, values).fetchone()[0])
        old = {
            k: {**v, "committed": v["rows"]} if "committed" in v else v
            for k, v in kept.items()
        }
        db.execute("UPDATE runs SET steps=?" + where, (json.dumps(old), *values))
    listed = next(j for j in overview.listing(project) if j["id"] == "bitcoin")
    assert {t["table"]: t["rows"] for t in listed["targets"]} == {
        t: held(project, t) for t in ("btc.blocks", "btc.txs")
    }
    with jobs.database(project) as db:
        db.execute("UPDATE runs SET steps=?" + where, (json.dumps(kept), *values))

    quiet = icebrewer(project, "run", "bitcoin.yaml")
    assert quiet["nothing_new"]
    targets = agrees(project, "bitcoin", quiet)
    assert targets["btc.blocks"]["run_id"] == ran["run_id"]
    # A run which saved nothing is still one of which history says so.
    with jobs.database(project) as db:
        steps = db.execute(
            "SELECT steps FROM runs WHERE run_id=?", (quiet["run_id"],)
        ).fetchone()[0]
    assert jobs.quiet_run("success", steps)

    state.btc.mine(2)
    text = said(project, "run", "bitcoin.yaml")
    printed_totals(project, text, ["btc.blocks", "btc.txs"])
    state.btc.mine(1)
    text = said(project, "run", "--all")
    for table in ("btc.blocks", "btc.txs"):
        assert f"{table} {held(project, table):,} row" in text, text


def test_collect_upsert_and_append(project, services):
    state = services.state
    jobs.apply(project, project / "orders.yaml")
    for mode in ("upsert", "append"):
        job = project / "orders.yaml"
        text = job.read_text()
        if mode == "append":
            text = text.replace(
                "shop.orders: {from: orders, mode: upsert, key: id}",
                "shop.log: {from: orders, mode: append}",
            )
            job.write_text(text)
            jobs.apply(project, job)
        # The last turn brings nothing. Added rows would refuse that.
        turns = ((30, 0), (4, 5), (0, 0))
        for count, again in turns if mode == "upsert" else turns[:2]:
            state.sell(count, again)
            agrees(project, "orders", icebrewer(project, "run", "orders.yaml"))


JOBS = dict(
    created="from: data, mode: create",
    appended="from: data, mode: append",
    replaced="from: data, mode: overwrite",
    merged="from: data, mode: upsert, key: id",
    dated="from: data, mode: replace_date, date_column: day",
    fresh="from: data, mode: append",
)


def test_every_mode_without_a_collect_step(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    root = tmp_path / "project"
    (root / "in").mkdir(parents=True)
    # The date of the rows and of every run, also when midnight passes meanwhile.
    day = dt.datetime.now(dt.timezone.utc).date()

    def data(name, *ids):
        (root / f"{name}.csv").write_text(
            "id,day\n" + "".join(f"{i},{day}\n" for i in ids)
        )

    for name, serve in JOBS.items():
        source = f"{name}.csv"
        if name == "fresh":
            source = "\n    path: in/*.csv\n    only_new: true"
        (root / f"{name}.yaml").write_text(
            f"run_date: {{days_ago: 0, timezone: UTC}}\n"
            f"collect:\n  data: {source}\n"
            f"serve:\n  s.{name}: {{{serve}}}\n"
        )
    for name in JOBS:
        data(name, 1)
        (root / "in" / "0.csv").write_text(f"id,day\n1,{day}\n")
        jobs.apply(root, root / f"{name}.yaml")
    for turn, ids in enumerate(((1, 2, 3), (2, 3, 4, 5), (2, 3, 4, 5))):
        for name in JOBS:
            data(name, *ids)
            if name == "fresh" and turn < 2:
                (root / "in" / f"{turn}.csv").write_text(
                    "id,day\n" + "".join(f"{i},{day}\n" for i in ids)
                )
            if name == "created" and turn:
                continue
            ran = icebrewer(root, "run", f"{name}.yaml", "--date", str(day))
            targets = agrees(root, name, ran)
            # History of 0.4.0 has these records: nothing in them is new.
            step = next(s for s in ran["steps"].values() if s.get("table"))
            assert "table_rows" not in step and "replaced" not in step
            assert "replaced" not in targets[f"s.{name}"]
