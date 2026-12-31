"""Going back where the job changed, where others loaded into its tables, and
where there is much history: what the next run holds is counted."""
# The fixture is imported, so each test which asks for it "redefines" it.
# ruff: noqa: F811

import datetime as dt
from decimal import Decimal

import pyarrow as pa
import pytest

from icebrewer import group_rollback, jobs, schedule, storage, table_rows, table_view
from icebrewer.state import Changed
from test_group_rollback import command, heights, load, root, snapshots  # noqa: F401


def define(root, tables, apply=True):
    """The job of the fixture, filling these tables. Without ``apply`` only
    the file says so, as where a person edits it and runs it."""
    rows = ", ".join(f'"{n}": table' for n in tables)
    code = (root / "collect.py").read_text()
    start = code.index("    yield {")
    end = code.index("\n", start)
    (root / "collect.py").write_text(f"{code[:start]}    yield {{{rows}}}{code[end:]}")
    serve = "".join(
        f"  c.{n}: {{from: chain.{n}, mode: replace_from, column: height}}\n"
        for n in tables
    )
    (root / "chain.yaml").write_text(
        f"collect:\n  chain: {{python: collect.py, tables: [{', '.join(tables)}]}}\n"
        f"serve:\n{serve}"
    )
    if apply:
        jobs.apply(root, root / "chain.yaml", "chain")


def read_on(root, tip):
    (root / "tip").write_text(str(tip))
    # The first run asks, and the answer is given to the second.
    command(root, "run", "chain.yaml")
    done = command(root, "run", "chain.yaml", "--new-tables", "from-now")
    assert done.returncode == 0, done.stdout + done.stderr


def plan(root, name, snapshot):
    return group_rollback.plan(root, storage.catalog(root), name, snapshot)


def all_heights(root, *names):
    return [heights(root, f"c.{n}") for n in names]


@pytest.mark.parametrize("registered", [True, False])
def test_a_point_before_a_table_was_added_is_refused_and_a_later_one_loses_nothing(
    root, registered
):
    early = snapshots(root, "c.blocks")[0]
    define(root, ["blocks", "txs", "logs"], apply=registered)
    read_on(root, 5)
    load(root, 7)
    found = plan(root, "c.blocks", early)
    assert [a["table"] for a in found["added"]] == ["c.logs"]
    assert found["works"][0]["snapshot"] != str(early)
    before = all_heights(root, "blocks", "txs", "logs")
    done = command(root, "rollback", "c.blocks", str(early))
    assert done.returncode != 0 and "c.logs" in done.stderr
    assert found["works"][0]["snapshot"] in done.stderr
    assert all_heights(root, "blocks", "txs", "logs") == before
    done = command(root, "rollback", "c.blocks", found["works"][0]["snapshot"])
    assert done.returncode == 0, done.stderr
    load(root, 9)
    assert all_heights(root, "blocks", "txs", "logs") == [
        list(range(10)),
        list(range(10)),
        list(range(4, 10)),
    ]


def test_a_table_the_job_no_longer_fills_stays_as_it_is(root):
    define(root, ["blocks", "txs", "logs"])
    read_on(root, 5)
    load(root, 7)
    both = snapshots(root, "c.blocks")[-2]  # Up to block 5, three tables.
    define(root, ["blocks", "txs"])
    read_on(root, 9)
    kept = heights(root, "c.logs")
    found = plan(root, "c.blocks", both)
    assert [t["table"] for t in found["tables"]] == ["c.blocks", "c.txs"]
    assert found["stays"] == ["c.logs"] and found["asks"]
    done = command(root, "rollback", "c.blocks", str(both))
    assert done.returncode == 0 and "c.logs" in done.stderr, done.stderr
    assert heights(root, "c.logs") == kept
    read_on(root, 9)
    assert all_heights(root, "blocks", "txs") == [list(range(10))] * 2
    assert heights(root, "c.logs") == kept


def other_job(root, table="c.txs"):
    (root / "extra.csv").write_text("height\n1000\n1001\n")
    (root / "other.yaml").write_text(
        f"collect: {{x: extra.csv}}\nserve:\n  {table}: {{from: x, mode: append}}\n"
    )
    jobs.apply(root, root / "other.yaml", "other")
    jobs.run(root, "other")


def test_the_loads_of_another_job_are_named_before_they_leave(root):
    first = snapshots(root, "c.blocks")[0]
    other_job(root)
    found = plan(root, "c.blocks", first)
    assert [(o["table"], o["job"], o["rows"]) for o in found["others"]] == [
        ("c.txs", "other", 2)
    ]
    done = command(root, "rollback", "c.blocks", str(first), "--dry-run")
    assert done.returncode == 0, done.stderr
    assert "other job" in done.stderr and "does not come back" in done.stderr
    assert heights(root, "c.txs") == [0, 1, 2, 3, 1000, 1001]


def test_a_partner_which_is_gone_is_said_by_the_command(root):
    first = snapshots(root, "c.blocks")[0]
    storage.catalog(root).rename_table("c.txs", "c.txs_old")
    done = command(root, "rollback", "c.blocks", str(first), "--dry-run")
    assert "There is no table c.txs." in done.stderr


def test_the_pause_is_taken_back_where_nothing_went_back(root, monkeypatch):
    paused = {}
    monkeypatch.setattr(
        schedule,
        "rolled_back",
        lambda root, table, dry=False, before=None: ["chain"],
    )
    monkeypatch.setattr(schedule, "on_airflow", lambda root: False)
    monkeypatch.setattr(schedule, "unpause", lambda root, before: paused.clear())
    monkeypatch.setattr(
        group_rollback, "_together", lambda *a: (_ for _ in ()).throw(Changed())
    )
    paused["chain"] = True
    with pytest.raises(Changed):
        group_rollback.rollback(
            root, storage.catalog(root), "c.blocks", snapshots(root, "c.blocks")[0]
        )
    assert not paused


def test_a_load_older_than_fifty_failed_runs_is_still_the_last_success(root):
    with jobs.database(root) as db:
        columns = [r[1] for r in db.execute("PRAGMA table_info(runs)")]
        good = dict(db.execute("SELECT * FROM runs ORDER BY rowid DESC").fetchone())
        for i in range(60):
            row = dict(good, run_id=f"{i:032x}", status="failed", sources="{}")
            db.execute(
                f"INSERT INTO runs({','.join(columns)}) VALUES"
                f"({','.join('?' * len(columns))})",
                [row[c] for c in columns],
            )
    shown = table_view.view(root, "c.blocks", "en")
    assert shown["writer"]["good"]["run_id"] == good["run_id"]
    listed = {t["table"]: t for t in table_view.tree(root)["tables"]}
    assert listed["c.blocks"]["good"] == good["started"]


def test_the_present_snapshot_is_listed_however_old(root, monkeypatch):
    monkeypatch.setattr(table_view, "SNAPSHOTS", 1)
    group_rollback.rollback(
        root, storage.catalog(root), "c.blocks", snapshots(root, "c.blocks")[0]
    )
    shown = table_view.view(root, "c.blocks", "en")
    assert [s["current"] for s in shown["snapshots"]] == [False, True]
    assert shown["snapshot"] == table_view.state(root, "c.blocks")["snapshot"]


def typed(tmp_path, data):
    catalog = storage.catalog(tmp_path)
    catalog.create_namespace_if_not_exists("t")
    table = catalog.create_table("t.typed", schema=data.schema)
    table.append(data)
    return catalog.load_table("t.typed")


@pytest.mark.parametrize(
    "column,op,value",
    [
        ("at", "contains", "2025-01-01T04"),
        ("at", "contains", "2025-01-01 04:00"),
        ("at", "eq", "2025-01-01T04:00:00+00:00"),
        ("at", "eq", "2025-01-01"),
        ("at", "ge", "2025-01-01"),
        ("at", "ge", "2025-01-01T04:00:00"),
        ("at", "le", "2025-01-01"),
        ("local", "ge", "2025-01-01"),
        ("name", "eq", " a "),
        ("count", "eq", "1,000"),
        ("price", "eq", "1,010.50"),
        ("price", "contains", "1,010.5"),
    ],
)
def test_what_the_page_shows_can_be_typed_back(tmp_path, monkeypatch, column, op, value):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    at = dt.datetime(2025, 1, 1, 4, tzinfo=dt.timezone.utc)
    table = typed(
        tmp_path,
        pa.table(
            {
                "at": pa.array([at, None], pa.timestamp("us", "UTC")),
                "local": pa.array([at.replace(tzinfo=None), None], pa.timestamp("us")),
                "name": [" a ", "a"],
                "count": [1000, 1],
                "price": pa.array([Decimal("1010.50"), None], pa.decimal128(12, 2)),
            }
        ),
    )
    one = dict(column=column, op=op, value=value)
    assert table_rows.read(tmp_path, table, None, filters=[one])["matched"] == 1


def test_rows_which_differ_late_in_a_long_value_leave(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    long = "x" * 90
    table = typed(tmp_path, pa.table({"text": [long + "A"], "raw": [b"y" * 40 + b"A"]}))
    before = table.metadata.current_snapshot_id
    table.overwrite(pa.table({"text": [long + "B"], "raw": [b"y" * 40 + b"B"]}))
    table = storage.catalog(tmp_path).load_table("t.typed")
    assert table_rows.dropped(table, before)["count"] == 1


def rename_step(root):
    text = (root / "chain.yaml").read_text()
    text = text.replace("  chain: {", "  chain2: {").replace("chain.", "chain2.")
    (root / "chain.yaml").write_text(text)


def three_then_two(root, registered):
    """The job fills logs too for a while. Returns a point of that time."""
    define(root, ["blocks", "txs", "logs"])
    read_on(root, 5)
    point = snapshots(root, "c.blocks")[-1]
    load(root, 7)
    define(root, ["blocks", "txs"], apply=registered)
    read_on(root, 9)
    return point


def whole(tip):
    return list(range(tip + 1))


# Which tables go together is said by the tables: however the job's file and the
# registered copy of it are, the answer is the same one.
@pytest.mark.parametrize("registered", [True, False])
@pytest.mark.parametrize("file", ["as_run", "edited", "broken", "moved", "gone"])
def test_the_job_file_does_not_decide_what_goes_back(root, registered, file):
    point = three_then_two(root, registered)
    path = root / "chain.yaml"
    text, code = path.read_text(), (root / "collect.py").read_text()
    if file == "edited":
        define(root, ["blocks"], apply=False)
    elif file == "broken":
        path.write_text("serve: [\n")
    elif file == "moved":
        path.rename(root / "elsewhere.yaml")
    elif file == "gone":
        path.unlink()
    found = plan(root, "c.blocks", point)
    assert [t["table"] for t in found["tables"]] == ["c.blocks", "c.txs"]
    assert found["stays"] == ["c.logs"] and found["asks"] is True
    done = command(root, "rollback", "c.blocks", str(point), "--yes")
    assert done.returncode == 0, done.stderr
    assert all_heights(root, "blocks", "txs", "logs") == [
        whole(5), whole(5), list(range(4, 8)),
    ]
    path.write_text(text)
    (root / "collect.py").write_text(code)
    read_on(root, 11)
    load(root, 13)
    assert all_heights(root, "blocks", "txs", "logs") == [
        whole(13), whole(13), list(range(4, 8)),
    ]


def test_a_retired_table_goes_back_alone(root):
    define(root, ["blocks", "logs"])
    read_on(root, 5)
    point = snapshots(root, "c.logs")[0]
    load(root, 7)
    define(root, ["blocks", "txs"])
    read_on(root, 9)
    found = plan(root, "c.logs", snapshots(root, "c.logs")[0])
    assert point == snapshots(root, "c.logs")[0]
    assert [t["table"] for t in found["tables"]] == ["c.logs"]
    assert found["stays"] == ["c.blocks"]
    assert found["asks"] is False and found["positions"] == []
    before = all_heights(root, "blocks", "txs")
    done = command(root, "rollback", "c.logs", str(point), "--yes")
    assert done.returncode == 0, done.stderr
    load(root, 11)  # No question and no refusal: the job does not read logs.
    assert heights(root, "c.blocks") == before[0] + [10, 11]
    assert heights(root, "c.logs") == [4, 5]


def test_a_renamed_table_is_a_new_one(root):
    early = snapshots(root, "c.blocks")[-1]
    define(root, ["blocks", "txs2"])
    read_on(root, 5)
    load(root, 7)
    found = plan(root, "c.blocks", early)
    assert [a["table"] for a in found["added"]] == ["c.txs2"]
    assert found["stays"] == ["c.txs"]
    done = command(root, "rollback", "c.blocks", found["works"][0]["snapshot"], "--yes")
    assert done.returncode == 0, done.stderr
    load(root, 9)
    assert all_heights(root, "blocks", "txs2", "txs") == [
        whole(9), list(range(4, 10)), whole(3),
    ]


def test_a_table_removed_and_added_again(root):
    both = snapshots(root, "c.blocks")[-1]
    define(root, ["blocks"])
    read_on(root, 5)
    without = snapshots(root, "c.blocks")[-1]
    load(root, 7)
    define(root, ["blocks", "txs"])
    read_on(root, 9)
    found = plan(root, "c.blocks", without)
    assert [a["table"] for a in found["added"]] == ["c.txs"]
    added = storage.catalog(root).load_table("c.txs").snapshots()[-1].timestamp_ms
    assert found["added"][0]["time"] == added
    found = plan(root, "c.blocks", both)
    assert [t["table"] for t in found["tables"]] == ["c.blocks", "c.txs"]
    done = command(root, "rollback", "c.blocks", str(both), "--yes")
    assert done.returncode == 0, done.stderr
    assert all_heights(root, "blocks", "txs") == [whole(3), whole(3)]
    load(root, 13)
    assert all_heights(root, "blocks", "txs") == [whole(13), whole(13)]


def test_two_jobs_which_fill_the_same_tables(root):
    (root / "back.yaml").write_text((root / "chain.yaml").read_text())
    jobs.apply(root, root / "back.yaml", "back")

    def run(file, tip):
        (root / "tip").write_text(str(tip))
        done = command(root, "run", file, "--same-source")
        assert done.returncode == 0, done.stdout + done.stderr

    run("back.yaml", 5)
    point = snapshots(root, "c.blocks")[-1]
    run("chain.yaml", 7)
    found = plan(root, "c.blocks", point)
    assert [t["table"] for t in found["tables"]] == ["c.blocks", "c.txs"]
    done = command(root, "rollback", "c.blocks", str(point), "--yes")
    assert done.returncode == 0, done.stderr
    run("chain.yaml", 9)
    assert all_heights(root, "blocks", "txs") == [whole(9), whole(9)]
    run("back.yaml", 11)
    assert all_heights(root, "blocks", "txs") == [whole(11), whole(11)]


def test_going_back_past_a_renamed_step_names_the_answer(root):
    point = snapshots(root, "c.blocks")[-1]
    rename_step(root)
    (root / "tip").write_text("5")
    command(root, "run", "chain.yaml", "--was", "chain2=chain")
    done = command(root, "run", "chain.yaml", "--was", "chain2=chain")
    assert done.returncode == 0, done.stdout + done.stderr
    load(root, 7)
    found = plan(root, "c.blocks", point)
    assert found["renamed"] == [dict(step="chain2", was="chain")]
    assert [(p["now"], p["then"]) for p in found["positions"]] == [
        ("block 7", "block 3")
    ]
    done = command(root, "rollback", "c.blocks", str(point), "--yes")
    assert done.returncode == 0, done.stderr
    assert "--was chain2=chain" in done.stdout + done.stderr
    load(root, 9, ok=False)  # It asks.
    done = command(root, "run", "chain.yaml", "--was", "chain2=chain")
    assert done.returncode == 0, done.stdout + done.stderr
    load(root, 11)
    assert all_heights(root, "blocks", "txs") == [whole(11), whole(11)]


def test_equals_compares_the_whole_of_a_long_value(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    values = ["x" * 100 + "a", "x" * 100 + "b"]
    table = typed(tmp_path, pa.table({"name": values}))
    shown = "x" * 79 + "…"

    def matched(op, value):
        one = dict(column="name", op=op, value=value)
        return table_rows.read(tmp_path, table, None, filters=[one])["matched"]

    assert matched("eq", shown) == 0
    assert matched("eq", values[0]) == 1
    assert matched("contains", shown) == 2


# A second job loads rows of its own. Whatever the registry says of it, they are
# named with it before they leave: the snapshots say who wrote them.
def upsert_job(root, job, rows, table):
    name = table[2:]
    (root / f"{job}.py").write_text(
        "import pyarrow as pa\n"
        "from icebrewer import Position\n\n"
        "def collect(position=None):\n"
        f'    yield {{"{name}": pa.table({{"height": pa.array({rows}, pa.int64())}})}}\n'
        "    yield Position((position or 0) + 1)\n"
    )
    (root / f"{job}.yaml").write_text(
        f"collect:\n  {job}: {{python: {job}.py, tables: [{name}]}}\n"
        f"serve:\n  {table}: {{from: {job}.{name}, mode: upsert, key: height}}\n"
    )


@pytest.mark.parametrize("registry", ["registered", "not registered", "gone"])
@pytest.mark.parametrize(
    "tables", [["c.blocks"], ["c.txs"], ["c.blocks", "c.txs"]], ids=str
)
def test_every_load_of_another_job_is_named(root, registry, tables):
    code = (root / "collect.py").read_text()
    (root / "collect.py").write_text(code.replace("    yield ReplaceFrom(start)\n", ""))
    text = (root / "chain.yaml").read_text()
    text = text.replace("mode: replace_from, column: height", "mode: upsert, key: height")
    (root / "chain.yaml").write_text(text)
    jobs.apply(root, root / "chain.yaml", "chain")
    read_on(root, 4)

    def extra(job, table, rows):
        upsert_job(root, job, rows, table)
        if registry != "not registered":
            jobs.apply(root, root / f"{job}.yaml", job)
        # The first run asks what to do with tables another job wrote.
        command(root, "run", f"{job}.yaml")
        command(root, "run", f"{job}.yaml", "--new-tables", "from-now")
        done = command(root, "run", f"{job}.yaml")
        assert done.returncode == 0, done.stdout + done.stderr

    # One before the batch gone back to, which stays, and one after it.
    for table in tables:
        extra("early" + table[2:], table, [500])
    read_on(root, 5)
    point = snapshots(root, "c.blocks")[-1]
    for table in tables:
        extra("late" + table[2:], table, [1000, 1001])
    read_on(root, 7)
    if registry == "gone":
        for table in tables:
            jobs.delete(root, "late" + table[2:])
    found = plan(root, "c.blocks", point)
    assert sorted((o["table"], o["job"], o["rows"]) for o in found["others"]) == [
        (table, "late" + table[2:], 2) for table in tables
    ]


def test_a_load_whose_writer_is_not_known_is_named_as_such(root):
    point = snapshots(root, "c.blocks")[-1]
    load(root, 5)
    table = storage.catalog(root).load_table("c.txs")
    table.append(pa.table({"height": pa.array([1000], pa.int64())}))
    found = plan(root, "c.blocks", point)
    assert [(o["table"], o["job"], o["rows"]) for o in found["others"]] == [
        ("c.txs", None, 1)
    ]
    done = command(root, "rollback", "c.blocks", str(point), "--dry-run")
    assert "writer unknown" in done.stdout + done.stderr


def test_one_line_for_each_run_of_another_job(root):
    (root / "fix.py").write_text((root / "collect.py").read_text())
    code = (root / "fix.py").read_text().replace('"blocks": table, ', "")
    (root / "fix.py").write_text(code)
    (root / "fix.yaml").write_text(
        "collect:\n  fix: {python: fix.py, tables: [txs]}\n"
        "serve:\n  c.txs: {from: fix.txs, mode: replace_from, column: height}\n"
    )
    (root / "tip").write_text("5")
    command(root, "run", "fix.yaml")
    done = command(root, "run", "fix.yaml", "--new-tables", "from-start")
    assert done.returncode == 0, done.stdout + done.stderr
    found = plan(root, "c.txs", snapshots(root, "c.txs")[1])
    assert [(o["job"], o["rows"]) for o in found["others"]] == [("fix", 6)]
