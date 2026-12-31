"""What a review proved wrong, and a random walk over changes of a job."""

import json
import random

import pyarrow as pa
import pytest

from icebrewer import collect, pipeline, storage
from tests.test_collect_changes import NOW, START, Project, held, job, settle
from tests.test_collect_faults import ids, run, trusted  # noqa: F401

# A change log: a key is given again each time it changes.
LOG = """
import json
from pathlib import Path
import pyarrow as pa
from icebrewer import Position

def collect(position=None):
    log = json.loads((Path(__file__).parent.parent / "log.json").read_text())
    new = log[position or 0:]
    if not new:
        return
    yield pa.Table.from_pylist([dict(id=key, src=value) for key, value in new])
    yield Position(len(log))
"""
EVENTS = {"events": "events"}
UA = {"s.a": ("events", "upsert")}
UAB = {**UA, "s.b": ("events", "upsert")}


def rows(root, table):
    found = storage.catalog(root).load_table(table).scan().to_arrow().to_pylist()
    return sorted((r["id"], r["src"]) for r in found)


def test_a_returning_upsert_table_does_not_stop_the_other(tmp_path):
    project = Project(tmp_path)
    (tmp_path / "code" / "events.py").write_text(LOG)
    log = [[1, "a"], [2, "a"]]

    def put(*more):
        log.extend(more)
        (tmp_path / "log.json").write_text(json.dumps(log))

    put()
    project.write(job(EVENTS, UAB))
    run(tmp_path)
    project.write(job(EVENTS, UA))
    put([1, "b"])
    settle(tmp_path, NOW)
    put([1, "c"])
    run(tmp_path)
    project.write(job(EVENTS, UAB))
    put([3, "a"])
    # Building them anew would have to choose between two rows of a key.
    with pytest.raises(ValueError, match="several rows for one key"):
        settle(tmp_path, START)
    assert rows(tmp_path, "s.a") == [(1, "c"), (2, "a")]
    run(tmp_path, new_tables="from-now")
    assert rows(tmp_path, "s.a") == [(1, "c"), (2, "a"), (3, "a")]
    assert rows(tmp_path, "s.b") == [(1, "a"), (2, "a"), (3, "a")]


def test_no_clock_says_which_position_is_the_later(tmp_path, monkeypatch):
    project = Project(tmp_path)
    project.write(job(EVENTS, UAB))
    project.grow()
    run(tmp_path)
    real = __import__("time").time_ns
    monkeypatch.setattr("time.time_ns", lambda: real() - 3600 * 10**9)
    project.write(job(EVENTS, UA))
    project.grow()
    settle(tmp_path, NOW)
    monkeypatch.undo()
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    project.write(job(EVENTS, UAB))
    project.grow()
    settle(tmp_path, NOW)
    assert ids(tmp_path, "s.a") == held("events", 1, 3)
    assert ids(tmp_path, "s.b") == held("events", 1, 1) + held("events", 3, 3)


@pytest.mark.parametrize("answer", [NOW, START])
def test_a_name_which_comes_back_is_not_given_the_old_position(tmp_path, answer):
    project = Project(tmp_path)
    union = {"s.u": (("events", "other"), "append")}
    project.write(job({"events": "events", "other": "third"}, union))
    project.grow()
    run(tmp_path)
    project.write(job(EVENTS, {"s.u": ("events", "append")}))
    project.grow()
    settle(tmp_path, NOW)
    # An unrelated step under the old name, whose ids lie below the old one's.
    project.write(job({"events": "events", "other": "other"}, union))
    project.grow()
    assert settle(tmp_path, answer)
    found = ids(tmp_path, "s.u")
    project.grow()
    run(tmp_path)
    assert set(ids(tmp_path, "s.u")) - set(found) >= set(held("other", 4, 4))
    if answer is START:
        assert ids(tmp_path, "s.u") == held("events", 1, 4) + held("other", 1, 4)


def test_edited_code_reads_on_and_says_so_once(tmp_path):
    project = Project(tmp_path)
    project.write(job(EVENTS, UA))
    project.grow()
    run(tmp_path)
    project.write(job({"events": "edited"}, UA))

    def notes():
        found = run(tmp_path)["steps"].values()
        return [w for s in found for w in s.get("account", {}).get("warnings", [])]

    [note] = notes()
    assert note["kind"] == "collectEdited" and note["position"] == "1"
    assert notes() == []
    project.grow()
    run(tmp_path, new_tables="from-start")
    assert ids(tmp_path, "s.a") == held("events", 1, 2)


E, O = ("events", "append"), ("other", "append")
TWO = {"events": "events", "other": "other"}


def refusal(root, **answer):
    """The sentence a run stops with."""
    with pytest.raises(ValueError, match="these changed") as said:
        run(root, **answer)
    return str(said.value)


def untouched(root):
    assert ids(root, "s.e") == held("events", 1, 1)
    assert ids(root, "s.o") == held("other", 1, 1)
    found = storage.catalog(root)
    assert not any(found.table_exists(t) for t in ("s.e2", "s.o2", "s.o3"))


def two_groups(root):
    project = Project(root)
    project.write(job(TWO, {"s.e": E, "s.o": O}))
    project.grow()
    run(root)
    changed = {"s.e": E, "s.e2": E, "s.o": O, "s.o2": O}
    project.write(job(TWO, changed))
    project.grow()
    return project, changed


@pytest.mark.parametrize("answer", ["from-now", "from-start"])
def test_one_question_for_all_groups_and_it_answers_only_those(tmp_path, answer):
    project, changed = two_groups(tmp_path)
    # Not asked yet, so there is nothing an answer could be for.
    said = refusal(tmp_path, new_tables=answer)
    assert "s.e2" in said and "s.o2" in said
    untouched(tmp_path)
    project.write(job(TWO, {**changed, "s.o3": O}))
    # A change made between the question and its answer.
    said = refusal(tmp_path, new_tables=answer)
    assert all(t in said for t in ("s.e2", "s.o2", "s.o3"))
    untouched(tmp_path)
    run(tmp_path, new_tables=answer)
    first = 1 if answer == "from-start" else 2
    for name, table in (("events", "s.e2"), ("other", "s.o2"), ("other", "s.o3")):
        assert ids(tmp_path, table) == held(name, first, 2)
    assert ids(tmp_path, "s.e") == held("events", 1, 2)
    assert ids(tmp_path, "s.o") == held("other", 1, 2)


def test_an_answer_which_names_what_it_was_shown(tmp_path):
    project, _ = two_groups(tmp_path)
    said = refusal(tmp_path, new_tables="from-now", shown=["s.e2"])
    assert "s.o2" in said
    untouched(tmp_path)
    run(tmp_path, new_tables="from-now", shown=["s.e2", "s.o2"])
    assert ids(tmp_path, "s.e2") == held("events", 2, 2)
    assert ids(tmp_path, "s.o2") == held("other", 2, 2)


def test_what_was_listed_is_forgotten_with_the_next_commit(tmp_path):
    project = Project(tmp_path)
    project.write(job(EVENTS, {"s.e": E}))
    project.grow()
    run(tmp_path)
    project.write(job(EVENTS, {"s.e": E, "s.e2": E}))
    refusal(tmp_path)
    run(tmp_path, new_tables="from-now")
    project.write(job(EVENTS, {"s.e": E}))
    project.grow()
    refusal(tmp_path)
    run(tmp_path, new_tables="from-now")
    # The same names as at the first question, but the tables went on since.
    project.write(job(EVENTS, {"s.e": E, "s.e2": E}))
    refusal(tmp_path, new_tables="from-now")


def test_a_rename_answers_the_rename_alone(tmp_path):
    project = Project(tmp_path)
    project.write(job(TWO, {"s.e": E, "s.o": O}))
    project.grow()
    run(tmp_path)
    renamed = {"feed": "edited", "other": "other"}
    changed = {"s.e": ("feed", "append"), "s.e2": ("feed", "append"), "s.o": O}
    project.write(job(renamed, changed))
    project.grow()
    said = refusal(tmp_path, was={"feed": "events"})
    assert "s.e2" in said and "feed" not in said.split("changed: ")[1].split(".")[0]
    assert ids(tmp_path, "s.e") == held("events", 1, 1)
    run(tmp_path, was={"feed": "events"}, new_tables="from-now")
    assert ids(tmp_path, "s.e") == held("events", 1, 2)
    assert ids(tmp_path, "s.e2") == held("events", 2, 2)


# The random walk. The code runs in this process: the walk is about what is
# saved and what is asked, and two hundred processes take minutes.


def reading(step, name, path, content, function, *, position, **_):
    source = step["settings"]["file"]
    found = json.loads((path.parent.parent / f"{source}.json").read_text())
    new = [r for r in found if r["id"] > (json.loads(position) if position else 0)]
    return collect.Collected(
        {"": [pa.Table.from_pylist(new)]} if new else {},
        dict(value=json.dumps(max(r["id"] for r in new)), label=None, more=False)
        if new
        else None,
        None,
        0,
        False,
        "",
    )


FILE = "def collect(position=None, *, file=\"\"):\n    pass\n"


class Walk:
    def __init__(self, root, chosen):
        self.root, self.chosen = root, chosen
        self.files, self.made = {}, 0  # source file -> its ids
        self.steps = {}  # step -> source file, for good
        self.tables = {}  # table -> (steps, mode)
        self.dirty = set()  # tables which a person let lack rows or keep old ones
        (root / "code").mkdir()
        (root / "code" / "read.py").write_text(FILE)
        self.add_table([self.add_step()])

    def name(self, kind):
        self.made += 1
        return f"{kind}{self.made}"

    def add_step(self):
        step = self.name("step")
        self.steps[step] = source = self.name("source")
        self.files[source] = []
        self.grow(source)
        return step

    def grow(self, source):
        start = int(source.removeprefix("source")) * 1000
        found = self.files[source]
        found.append(start + len(found) + 1)
        text = json.dumps([{"id": i} for i in found])
        (self.root / f"{source}.json").write_text(text)

    def add_table(self, steps):
        mode = self.chosen.choice(["append", "upsert"])
        self.tables[self.name("s.t")] = (tuple(steps), mode)

    def change(self):
        """One change of the job. ``(old name, new name)`` of a renamed step."""
        chosen, tables = self.chosen, self.tables
        what = chosen.choice(
            ["grow"] * 4
            + ["table", "drop", "rename table", "step", "remove", "rename"]
            + ["unite", "separate", "mode"]
        )
        table = chosen.choice(list(tables))
        steps, mode = tables[table]
        if what == "table" and len(tables) < 3:
            self.add_table(steps)
        elif what == "drop" and len(tables) > 1:
            del tables[table]
        elif what == "rename table":
            tables[self.name("s.t")] = tables.pop(table)
        elif what == "step" and len(self.used()) < 3:
            step = self.add_step()
            if chosen.random() < 0.5 and len(tables) < 3:
                self.add_table([step])
            else:
                tables[table] = ((*steps, step), mode)
        elif what == "remove" and len(steps) > 1:
            gone = chosen.choice(steps)
            tables[table] = (tuple(x for x in steps if x != gone), mode)
        elif what == "rename":
            old, new = chosen.choice(steps), self.name("step")
            self.steps[new] = self.steps[old]
            for key, (held_, how) in list(tables.items()):
                tables[key] = (tuple(new if x == old else x for x in held_), how)
            return old, new
        elif what == "unite" and (more := [x for x in self.used() if x not in steps]):
            tables[table] = ((*steps, chosen.choice(more)), mode)
        elif what == "separate" and len(steps) > 1 and len(tables) < 3:
            tables[table] = (steps[:-1], mode)
            self.add_table(steps[-1:])
        elif what == "mode":
            tables[table] = (steps, "append" if mode == "upsert" else "upsert")
        for source in chosen.sample(list(self.files), 1):
            self.grow(source)
        return None

    def used(self):
        return list(dict.fromkeys(x for held_, _ in self.tables.values() for x in held_))

    def write(self):
        lines = ["collect:"]
        lines += [
            f"  {x}: {{python: code/read.py, settings: {{file: {self.steps[x]}}}}}"
            for x in self.used()
        ]
        united, served = [], ["serve:"]
        for table, (steps, mode) in self.tables.items():
            source = steps[0]
            if len(steps) > 1:
                source = "u_" + table.split(".")[1]
                united.append(f"  {source}: {{union: [{', '.join(steps)}]}}")
            more = ", key: id" if mode == "upsert" else ""
            served.append(f"  {table}: {{from: {source}, mode: {mode}{more}}}")
        if united:
            lines += ["transform:", *united]
        text = "\n".join(lines + served) + "\n"
        (self.root / "j.yaml").write_text(text)
        return pipeline.compile_graph(pipeline.parse(text))["steps"]

    def whole(self, table):
        steps, _ = self.tables[table]
        return sorted(i for x in steps for i in self.files[self.steps[x]])

    def turn(self, number):
        before = {t: {self.steps[x] for x in s} for t, (s, _) in self.tables.items()}
        renaming = self.change()
        for table, (steps, _) in self.tables.items():
            # Rows of a step which fills it no longer stay.
            if before.get(table, set()) - {self.steps[x] for x in steps}:
                self.dirty.add(table)
        graph = self.write()
        try:
            run(self.root)
        except ValueError as exc:
            assert "--new-tables from-start" in str(exc), (number, exc)
            asking = collect.questions(graph, storage.catalog(self.root))
            assert asking, (number, exc)
            named = {x for q in asking for x in q["step"].split(", ")}
            touched = {t for t, (s, _) in self.tables.items() if named & set(s)}
            if self.chosen.random() < 0.5:
                run(self.root, new_tables="from-start")
                self.dirty -= touched
            else:
                answer = dict(new_tables="from-now")
                if renaming and self.chosen.random() < 0.7:
                    answer["was"] = {renaming[1]: renaming[0]}
                run(self.root, **answer)
                self.dirty |= touched
        for table in self.tables:
            found = ids(self.root, table) or []
            assert len(found) == len(set(found)), (number, table, "twice", found)
            if table not in self.dirty:
                assert found == self.whole(table), (number, table)


@pytest.mark.parametrize("seed", [1])
def test_a_random_walk_of_changes(tmp_path, monkeypatch, seed):
    monkeypatch.setattr(collect, "call", reading)
    walk = Walk(tmp_path, random.Random(seed))
    from icebrewer import python_consent

    python_consent.trust(tmp_path)
    walk.write()
    run(tmp_path)
    for number in range(200):
        walk.turn(number)
