"""What two computers on one catalog, and a schedule which nobody watches,
have to get right."""
# ruff: noqa: F811  (fixtures of another test file)

import json

import pytest
from pyiceberg.table.update import AddSnapshotUpdate

from icebrewer import care_cli, collect, engine, files, i18n, jobs, reasons
from icebrewer import resume as recovery
from icebrewer import retry as retries
from icebrewer import schedule, schedule_state, storage, together

from test_together import JOB, doc, held as held_rows, local
from test_schedule_tick import add, minutes, plan, put, root, tick  # noqa: F401


class Tables:
    """Two tables of a group, which another computer saves between two loads."""

    def __init__(self, monkeypatch, saves):
        self.at = {"s.a": 1, "s.b": 1}
        self.saves, self.loads = saves, 0
        monkeypatch.setattr(storage, "collect_state", lambda t: dict(t.state))

    def table_exists(self, name):
        return True

    def load_table(self, name):
        self.loads += 1
        if change := self.saves.get(self.loads):
            self.at.update(change)
        number = self.at[name]

        class Table:
            state = dict(
                batch=str(number), position=str(number), tables='["s.a", "s.b"]'
            )

            def current_snapshot(self):
                return type("Snapshot", (), {"snapshot_id": number})

        return Table()


def read(cat):
    found = collect.settled(cat, ["s.a", "s.b"])
    collect.whole(found, "s")
    return {name: state["batch"] for name, (_, state) in found[0].items()}


def test_a_group_saved_between_two_loads_is_read_again(monkeypatch):
    # The other computer commits after table a was read.
    tables = Tables(monkeypatch, {2: {"s.a": 2, "s.b": 2}})
    assert read(tables) == {"s.a": "2", "s.b": "2"}


def test_tables_which_go_on_being_written_are_a_conflict(monkeypatch):
    saves = {n: {"s.b": n} for n in range(2, 40, 2)}
    with pytest.raises(collect.CollectError, match="Publication conflict") as failed:
        read(Tables(monkeypatch, saves))
    assert failed.value.transient and not failed.value.needs_person


def test_a_difference_which_stands_needs_a_person(monkeypatch):
    with pytest.raises(collect.CollectError, match="do not hold the same run") as failed:
        read(Tables(monkeypatch, {1: {"s.b": 2}}))
    assert failed.value.needs_person


COLLECT = """import pyarrow as pa
from icebrewer import Position


def collect(position=None):
    n = position or 0
    yield pa.table({"id": [n]})
    %s
"""


def job(root, then):
    (root / "code").mkdir(exist_ok=True)
    (root / "code" / "a.py").write_text(COLLECT % "yield Position(n + 1)")
    add(root, "j", "collect:\n  s: {python: code/a.py}\nserve:\n  d.a: {from: s, mode: append}\n")
    plan(root, "jobs:\n  j: {every: 1m}\n")
    tick(root, 0, "job.j")
    tick(root, 1, "job.j")
    (root / "code" / "a.py").write_text(COLLECT % then)


@pytest.mark.parametrize(
    "then,english,korean",
    [
        ("pass", "rows were given and no Position", "Position"),
        (
            'raise RuntimeError("password hunter2 for row 41")',
            "Python error in code/a.py line 8: RuntimeError. Run the job by hand",
            "Python 오류",
        ),
    ],
)
def test_the_person_is_told_why(root, monkeypatch, then, english, korean):
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    job(root, then)
    for n in (2, 3, 4):
        tick(root, n, "job.j")
    for lang, expected in (("en", english), ("ko", korean)):
        found = schedule.status(root, lang)
        said = found["paused"]["j"]["text"] + found["entries"][0]["last"]["error"]
        assert expected in said and "hunter2" not in said
    history = jobs.logs(root, "j", jobs.logs(root, "j")[0]["run_id"])
    kept = history["steps"]["s"]["error"]
    assert english in kept and "hunter2" not in json.dumps(kept)


def test_what_only_a_person_can_fix_pauses_at_once(root, monkeypatch):
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    job(root, "yield Position(n + 1)")
    # Something else writes the table: the next collect cannot go on.
    cat = storage.catalog(root)
    table = cat.load_table("d.a")
    table.append(table.scan().to_arrow())
    tick(root, 2, "job.j")
    assert "j" in schedule_state.read(root)["paused"]
    said = schedule.status(root, "en")["paused"]["j"]["text"]
    assert "was written by something else" in said
    assert "Step failed" not in said


def test_a_value_of_a_row_is_left_out_of_a_refusal():
    said = reasons.reason(
        {},
        "ReplaceFrom(4711) lies further below the newest height of s.a (9000) than "
        "max_back allows. Nothing was saved. If this is right, raise max_back",
    )
    assert "4711" not in said and "9000" not in said and "height of s.a" in said
    assert "max_back" in i18n.translate_error(said, "ko")


@pytest.mark.parametrize(
    "held,stands",
    # The late commit lands between the two tables; or one table alone has it.
    [([False, True, True, True], False), ([False, True, False, True], True)],
)
def test_a_late_commit_between_two_tables_is_no_part(held, stands):
    answers = iter(held)

    class Table:
        def name(self):
            return ("s", "a")

        def snapshot_by_id(self, _):
            return next(answers) or None

    class Catalog:
        def load_table(self, name):
            return Table()

    update = AddSnapshotUpdate.model_construct(
        snapshot=type("Snapshot", (), {"snapshot_id": 1})()
    )
    recorded = [(Table(), [], [update])] * 2
    if stands:
        with pytest.raises(ValueError, match="saved only some"):
            together._find_out(Catalog(), recorded, None)
    else:
        together._find_out(Catalog(), recorded, None)


def test_a_group_saved_by_another_between_two_reads_is_a_conflict(
    tmp_path, monkeypatch
):
    (tmp_path / "job.yaml").write_text(JOB)
    text = "height,id\n0,a\n"
    engine.execute(doc(tmp_path, text, "p1"), root=tmp_path, run_id="R1")
    real, asked = files.run_snapshot, []

    def late(table, run_id, job):
        # The first table is read before the other computer's commit.
        if table.name()[-1] == "blocks" and not asked:
            asked.append(1)
            return None
        return real(table, run_id, job)

    monkeypatch.setattr(files, "run_snapshot", late)
    with pytest.raises(ValueError, match="Publication conflict"):
        engine.execute(doc(tmp_path, text, "p1"), root=tmp_path, run_id="R1")
    assert held_rows(local(tmp_path), "c.blocks") == ["a"]


# A job without a collect step which another writer beats to the table.

PLAIN = (
    "collect:\n  f: {path: k.csv}\n"
    "serve:\n  s.k: {from: f, mode: upsert, key: id}\n"
)


def beaten(monkeypatch, root):
    """Before each commit of a run, someone else commits to the table."""
    real = storage.commit_main

    def commit_main(table, *a, **k):
        other = storage.catalog(root).load_table("s.k")
        monkeypatch.setattr(storage, "commit_main", real)
        other.append(other.scan().to_arrow().slice(0, 0))
        monkeypatch.setattr(storage, "commit_main", commit_main)
        return real(table, *a, **k)

    monkeypatch.setattr(storage, "commit_main", commit_main)


def plain(root):
    put(root, "k.csv", "id,v\n1,a\n")
    add(root, "k", PLAIN)
    plan(root, "jobs:\n  k: {every: 1m}\n")
    jobs.run(root, "k")
    tick(root, 0, "job.k")


def changed(root, n):
    put(root, "k.csv", f"id,v\n1,{n}\n")


def test_a_lost_race_pauses_no_scheduled_job(root, monkeypatch):
    plain(root)
    beaten(monkeypatch, root)
    for n in range(1, 5):
        changed(root, n)
        tick(root, n, "job.k")
    found = schedule_state.read(root)
    assert found["entries"]["job.k"]["last"]["status"] == "failed"
    assert "Publication conflict" in found["entries"]["job.k"]["last"]["error"]
    assert not found.get("paused") and not found.get("failures")


def test_a_lost_race_by_hand_is_as_it_was(root, monkeypatch):
    plain(root)
    beaten(monkeypatch, root)
    changed(root, 2)
    with pytest.raises(ValueError, match="Publication conflict") as failed:
        jobs.run(root, "k")
    assert retries.transient(failed.value) is False and failed.value.resume["available"]


def test_a_commit_which_may_have_arrived_is_no_lost_race(root, monkeypatch):
    plain(root)
    beaten(monkeypatch, root)

    def unsure(*a, **k):
        raise OSError("cannot look")

    monkeypatch.setattr(recovery, "reconcile", unsure)
    changed(root, 2)
    with pytest.raises(ValueError, match="Publication conflict") as failed:
        jobs.run(root, "k")
    assert schedule.verdict(failed.value) == (False, True)


@pytest.mark.parametrize(
    "error,counts",
    [
        (ValueError("File changed while reading: in/a.csv. Run again."), False),
        (ValueError("S3 object changed while reading"), False),
        (ValueError("a: raw table changed during file selection"), False),
        (ValueError("Publication conflict: table created during staging"), False),
        (ValueError("Unknown column"), True),
    ],
)
def test_what_passes_counts_towards_no_pause(error, counts):
    assert schedule.verdict(error) == (False, counts)


def test_a_gateway_which_timed_out_counts_towards_no_pause():
    from pyiceberg.exceptions import ServerError
    from requests import HTTPError, Response

    response = Response()
    response.status_code = 504
    error = ServerError("504")
    error.__cause__ = HTTPError(response=response)
    assert schedule.verdict(error) == (False, False)
    assert retries.transient(error) is False  # A job's own retry is as it was.


@pytest.mark.parametrize(
    "item,counts",
    [
        (dict(refused=dict(key="careMoved", values={})), False),
        (dict(error="(sqlite3.OperationalError) database is locked"), False),
        (dict(error="no space left"), True),
    ],
)
def test_care_which_lost_to_a_load_counts_towards_no_pause(
    root, monkeypatch, item, counts
):
    report = dict(tables=[dict(table="s.k", done=[dict(part="compact", **item)])])
    monkeypatch.setattr(care_cli, "command", lambda *a: (report, 1))
    found = schedule.care_for(root, type("Plan", (), {"keep_days": None}))
    assert schedule.verdict(found["maintain"]) == (False, counts)
