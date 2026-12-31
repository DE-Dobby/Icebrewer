"""A changed job is no damage: every change of its steps and tables goes on,
asking where it cannot know, and every refusal of collect has a way out. Rows
are counted against what the sources hold."""

import os
import signal
import subprocess
import sys

import pyarrow as pa
import pytest

from icebrewer import python_consent, reasons, storage
from tests.test_collect_faults import CURSOR, HERE, ids, run, trusted  # noqa: F401

# What a source holds after k rounds.
BASE = {"events": 0, "other": 100, "third": 200}


def held(name, first, last):
    return [BASE[name] + i for i in range(first, last + 1)]


def job(steps, tables):
    """``steps`` is title -> code file, ``tables`` table -> (titles, mode)."""
    lines = ["collect:"]
    lines += [f"  {t}: {{python: code/{f}.py}}" for t, f in steps.items()]
    united, served = [], ["serve:"]
    for table, (titles, mode) in tables.items():
        source = titles
        if isinstance(titles, tuple):
            source = "u_" + table.split(".")[1]
            united.append(f"  {source}: {{union: [{', '.join(titles)}]}}")
        more = ", key: id" if mode == "upsert" else ""
        served.append(f"  {table}: {{from: {source}, mode: {mode}{more}}}")
    if united:
        lines += ["transform:", *united]
    return "\n".join(lines + served) + "\n"


class Project:
    def __init__(self, root, edit=()):
        self.root, self.k = root, 0
        (root / "code").mkdir()
        for name in BASE:
            code = CURSOR.replace("NAME", name)
            (root / "code" / f"{name}.py").write_text(code)
        # The same source as events, written another way.
        (root / "code" / "edited.py").write_text(
            "# changed\n" + CURSOR.replace("NAME", "events")
        )

    def write(self, text):
        (self.root / "j.yaml").write_text(text)
        python_consent.trust(self.root)

    def grow(self):
        self.k += 1
        for name in BASE:
            rows = ",".join(
                f'{{"id": {i}, "src": "{name}"}}' for i in held(name, 1, self.k)
            )
            (self.root / f"{name}.json").write_text(f"[{rows}]")


# The changes: the jobs one after another, what is answered where the run asks,
# and what each table holds after the last change and one more run. ``n`` runs
# were made before the first change and ``k`` rounds in all.
EVENTS = {"events": "events"}
BOTH = {"events": "events", "other": "other"}
A = {"s.a": ("events", "append")}
AB = {**A, "s.b": ("events", "append")}
EO = {"s.e": ("events", "upsert"), "s.o": ("other", "upsert")}
U = {"s.u": (("events", "other"), "append")}
TWO = job(BOTH, U)
START = {"new_tables": "from-start"}
NOW = {"new_tables": "from-now"}


def all_of(*names):
    return lambda n, k: sorted(sum((held(x, 1, k) for x in names), []))


EV, OT = all_of("events"), all_of("other")


def before(name):
    return lambda n, k: held(name, 1, n) if n else None


def change(jobs_, rows, answer=None, asks=lambda n: n > 0):
    return dict(jobs=jobs_, rows=rows, answer=answer, asks=asks)


def never(n):
    return False


def always(n):
    return True


def renamed(before_, after):
    """A job whose two united steps change their names or code."""
    return [
        job(before_, {"s.u": (tuple(before_), "append")}),
        job(after, {"s.u": (tuple(after), "append")}),
    ]


ADD = [job(EVENTS, A), job(EVENTS, AB)]
BACK = [job(EVENTS, AB), job(EVENTS, A), job(EVENTS, AB)]
UPSERTS = {"s.a": ("events", "upsert"), "s.b": ("events", "upsert")}
THIRD = {**EO, "s.both": (("events", "other"), "upsert")}
UNITE = [job(BOTH, EO), job(BOTH, THIRD)]
SECOND = [job(EVENTS, {"s.u": ("events", "append")}), TWO]
OUT = [TWO, job(EVENTS, {"s.u": ("events", "append")}), TWO]

CHANGES = {
    "add a table, from the start": change(ADD, {"s.a": EV, "s.b": EV}, START),
    "add a table, from now": change(
        ADD, {"s.a": EV, "s.b": lambda n, k: held("events", n + 1, k)}, NOW
    ),
    "remove a table": change(
        [job(EVENTS, AB), job(EVENTS, A)], {"s.a": EV, "s.b": before("events")}, NOW
    ),
    "return a table, from the start": change(
        BACK, {"s.a": EV, "s.b": EV}, START, always
    ),
    "return a table, from now": change(
        BACK,
        {
            "s.a": EV,
            "s.b": lambda n, k: held("events", 1, n) + held("events", n + 2, k),
        },
        NOW,
        always,
    ),
    "return a table which merges by key": change(
        [
            job(EVENTS, UPSERTS),
            job(EVENTS, {"s.a": ("events", "upsert")}),
            job(EVENTS, UPSERTS),
        ],
        {"s.a": EV, "s.b": EV},
        START,
        always,
    ),
    "rename a table": change(
        [job(EVENTS, AB), job(EVENTS, {**A, "s.c": ("events", "append")})],
        {"s.a": EV, "s.c": EV},
        START,
    ),
    "add a step": change(
        [job(EVENTS, {"s.e": EO["s.e"]}), job(BOTH, EO)],
        {"s.e": EV, "s.o": OT},
        asks=never,
    ),
    "remove a step": change(
        [job(BOTH, EO), job(EVENTS, {"s.e": EO["s.e"]})],
        {"s.e": EV, "s.o": before("other")},
        asks=never,
    ),
    "return a step which fills its own table": change(
        [job(BOTH, EO), job(EVENTS, {"s.e": EO["s.e"]}), job(BOTH, EO)],
        {"s.e": EV, "s.o": OT},
        asks=never,
    ),
    "unite two steps into a third table, from the start": change(
        UNITE, {"s.e": EV, "s.o": OT, "s.both": all_of("events", "other")}, START
    ),
    "unite two steps into a third table, from now": change(
        UNITE,
        {
            "s.e": EV,
            "s.o": OT,
            "s.both": lambda n, k: held("events", n + 1, k)
            + held("other", n + 1, k),
        },
        NOW,
    ),
    "unite a second step into a table, from the start": change(
        SECOND, {"s.u": all_of("events", "other")}, START
    ),
    "unite a second step into a table, from now": change(
        SECOND,
        {
            "s.u": lambda n, k: sorted(
                held("events", 1, k) + held("other", n + 2 if n else 1, k)
            )
        },
        NOW,
    ),
    "separate two united steps": change(
        [TWO, job(BOTH, {"s.u": ("events", "append"), "s.o": ("other", "append")})],
        {
            "s.u": lambda n, k: sorted(held("events", 1, k) + held("other", 1, n)),
            "s.o": OT,
        },
        NOW,
    ),
    "take a step out of a union and put it back, from the start": change(
        OUT, {"s.u": all_of("events", "other")}, START, always
    ),
    "take a step out of a union and put it back, from now": change(
        OUT,
        {
            "s.u": lambda n, k: sorted(
                held("events", 1, k)
                + held("other", 1, n)
                + held("other", n + 3, k)
            )
        },
        NOW,
        always,
    ),
    "append to upsert": change(
        [job(EVENTS, A), job(EVENTS, {"s.a": ("events", "upsert")})],
        {"s.a": EV},
        asks=never,
    ),
    "upsert to append": change(
        [job(EVENTS, {"s.a": ("events", "upsert")}), job(EVENTS, A)],
        {"s.a": EV},
        asks=never,
    ),
    "a table takes a step which its group already reads": change(
        [
            job(BOTH, {"s.a": ("events", "append"), **U}),
            job(BOTH, {"s.a": (("events", "other"), "append"), **U}),
        ],
        {"s.a": all_of("events", "other"), "s.u": all_of("events", "other")},
        START,
    ),
    "edit the code": change(
        [job(EVENTS, A), job({"events": "edited"}, A)], {"s.a": EV}, asks=never
    ),
    "rename a step": change(
        [job(EVENTS, A), job({"feed": "events"}, {"s.a": ("feed", "append")})],
        {"s.a": EV},
        {"was": {"feed": "events"}},
    ),
    "rename two united steps": change(
        renamed(BOTH, {"feed": "events", "more": "other"}),
        {"s.u": all_of("events", "other")},
        {"was": {"feed": "events", "more": "other"}},
    ),
    "swap two names": change(
        renamed(BOTH, {"events": "other", "other": "events"}),
        {"s.u": all_of("events", "other")},
        {"was": {"events": "other", "other": "events"}},
    ),
    "rename a step whose code changed": change(
        [job(EVENTS, A), job({"feed": "edited"}, {"s.a": ("feed", "append")})],
        {"s.a": EV},
        {"was": {"feed": "events"}},
    ),
    "remove a step and add another, from now": change(
        renamed(BOTH, {"events": "events", "third": "third"}),
        {
            "s.u": lambda n, k: sorted(
                held("events", 1, k)
                + held("other", 1, n)
                + held("third", n + 2 if n else 1, k)
            )
        },
        NOW,
    ),
    "remove a step and add another, from the start": change(
        renamed(BOTH, {"events": "events", "third": "third"}),
        {"s.u": all_of("events", "third")},
        START,
    ),
}


def settle(root, answer):
    """Run, and answer where the run asks. Whether it did."""
    try:
        run(root)
        return False
    except ValueError as exc:
        assert "--new-tables from-start" in str(exc), exc
    run(root, **answer)
    return True


def apply(case, root, n, kill=None):
    project = Project(root)
    first, *later = case["jobs"]
    project.write(first)
    for _ in range(n):
        project.grow()
        run(root)
    asked = False
    for text in later:
        project.write(text)
        project.grow()
        if not kill or text is not later[-1]:
            asked = settle(root, case["answer"]) or asked
            continue
        answer = case["answer"] if case["asks"](n) else {}
        if answer:
            with pytest.raises(ValueError, match="these changed"):
                run(root)
        killed(root, kill, answer or {})
        # The same answer again is safe.
        run(root, **(answer or {}))
    if not kill:
        assert asked == case["asks"](n)
    project.grow()
    run(root)
    for table, rows in case["rows"].items():
        assert ids(root, table) == rows(n, project.k), table


@pytest.mark.parametrize("n", [0, 1, 2])
@pytest.mark.parametrize("name", CHANGES)
def test_a_change_of_the_job(tmp_path, name, n):
    apply(CHANGES[name], tmp_path, n)


KILLED = """
import json, os, signal, sys
from pathlib import Path
from icebrewer import jobs, python_consent, storage, together
root, at, answer = Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
python_consent.trust(root)


def killing(real, alone):
    def commit(*args):
        if alone and together._recording.get() is not None:
            return real(*args)
        if at == "after":
            real(*args)
        os.kill(os.getpid(), signal.SIGKILL)

    return commit


together.commit = killing(together.commit, False)
storage.publish = killing(storage.publish, True)
jobs.run(root, root / "j.yaml", **answer)
"""


def killed(root, at, answer):
    done = subprocess.run(
        [sys.executable, "-c", KILLED, str(root), at, __import__("json").dumps(answer)],
        env={**os.environ, "PYTHONPATH": str(HERE)},
        cwd=HERE,
        capture_output=True,
        text=True,
        timeout=200,
    )
    assert done.returncode == -signal.SIGKILL, done.stdout + done.stderr


@pytest.mark.parametrize("at", ["before", "after"])
@pytest.mark.parametrize("name", CHANGES)
def test_a_change_of_the_job_after_a_kill(tmp_path, name, at):
    apply(CHANGES[name], tmp_path, 1, kill=at)


# Every refusal which a state of the tables can bring about, and its way out.


def start(root, text=None, rounds=1):
    project = Project(root)
    project.write(text or job(EVENTS, AB))
    for _ in range(rounds):
        project.grow()
        run(root)
    return project


def roll_back(root, table):
    history = storage.catalog(root).load_table(table).history()
    command = [sys.executable, "-c", "from icebrewer.cli import main; main()"]
    command += ["--root", str(root), "rollback", table, str(history[-2].snapshot_id)]
    env = {**os.environ, "PYTHONPATH": str(HERE)}
    subprocess.run(command, env=env, cwd=HERE, check=True, capture_output=True)


def split(root, table):
    """Move one table of a group alone, as another tool or an earlier release
    could: the command takes the others with it."""
    cat = storage.catalog(root)
    history = cat.load_table(table).history()
    storage.rollback(cat, table, history[-2].snapshot_id)


def write_from_outside(root, table):
    found = storage.catalog(root).load_table(table)
    row = found.scan().to_arrow().slice(0, 1)
    found.append(pa.table({"id": [999], "src": ["x"]}).cast(row.schema))


@pytest.mark.parametrize("way", ["roll back", "new table", "from start"])
def test_a_table_written_from_outside(tmp_path, way):
    project = start(tmp_path)
    write_from_outside(tmp_path, "s.b")
    project.grow()
    with pytest.raises(ValueError, match="written by something else"):
        run(tmp_path)
    if way == "roll back":
        roll_back(tmp_path, "s.b")
        run(tmp_path)
        last = "s.b"
    elif way == "from start":
        run(tmp_path, new_tables="from-start")
        last = "s.b"
    else:
        # s.c stands where s.b stood.
        project.write(job(EVENTS, {"s.a": A["s.a"], "s.c": ("events", "append")}))
        with pytest.raises(ValueError, match="these changed: .*s.c"):
            run(tmp_path)
        run(tmp_path, new_tables="from-start")
        last = "s.c"
    assert ids(tmp_path, "s.a") == ids(tmp_path, last) == held("events", 1, 2)


@pytest.mark.parametrize("way", ["roll back", "new table", "from start"])
def test_tables_which_do_not_hold_the_same_run(tmp_path, way):
    project = start(tmp_path, rounds=2)
    split(tmp_path, "s.b")
    project.grow()
    with pytest.raises(ValueError, match="do not hold the same run"):
        run(tmp_path)
    if way == "roll back":
        roll_back(tmp_path, "s.a")
        run(tmp_path)
        last = "s.b"
    elif way == "from start":
        run(tmp_path, new_tables="from-start")
        last = "s.b"
    else:
        # s.c stands where s.b stood.
        project.write(job(EVENTS, {"s.a": A["s.a"], "s.c": ("events", "append")}))
        with pytest.raises(ValueError, match="these changed: .*s.c"):
            run(tmp_path)
        run(tmp_path, new_tables="from-start")
        last = "s.c"
    assert ids(tmp_path, "s.a") == ids(tmp_path, last) == held("events", 1, 3)


def test_from_the_start_with_append(tmp_path):
    project = start(tmp_path)
    project.grow()
    with pytest.raises(ValueError, match="Load into a new table"):
        run(tmp_path, from_start=True)
    run(tmp_path, new_tables="from-start")
    assert ids(tmp_path, "s.a") == ids(tmp_path, "s.b") == held("events", 1, 2)


@pytest.mark.parametrize("mode", ["from-now", "wait"])
def test_from_the_start_with_nothing_there(tmp_path, mode):
    project = start(tmp_path, job(EVENTS, A))
    project.write(job(EVENTS, AB))
    (tmp_path / "events.json").write_text("[]")
    with pytest.raises(ValueError, match="these changed"):
        run(tmp_path)
    with pytest.raises(ValueError, match="nothing was read from the start"):
        run(tmp_path, new_tables="from-start")
    if mode == "wait":
        project.grow()
        run(tmp_path, new_tables="from-start")
        assert ids(tmp_path, "s.b") == held("events", 1, 2)
    else:
        run(tmp_path, new_tables="from-now")
        assert ids(tmp_path, "s.b") == []
    assert ids(tmp_path, "s.a") == held("events", 1, project.k)


@pytest.mark.parametrize(
    "wrong,said",
    [
        ("yield pa.Table.from_pylist(rows)", "no Position"),
        (
            "yield pa.Table.from_pylist(rows)\n        yield Position(position)",
            "did not move",
        ),
    ],
)
def test_code_which_is_refused(tmp_path, wrong, said):
    project = start(tmp_path, job(EVENTS, A))
    code = tmp_path / "code" / "events.py"
    right = code.read_text()
    text = right[: right.index("    if not new:")] + (
        f"    if True:\n        {wrong}\n"
    )
    code.write_text(text.replace("(rows)", "(new or rows)"))
    python_consent.trust(tmp_path)
    project.grow()
    with pytest.raises(ValueError, match=said):
        run(tmp_path)
    code.write_text(right)
    python_consent.trust(tmp_path)
    run(tmp_path)
    assert ids(tmp_path, "s.a") == held("events", 1, 2)


def test_a_name_which_is_not_saved_is_refused(tmp_path):
    project = start(tmp_path, job(EVENTS, A))
    project.write(job({"feed": "edited"}, {"s.a": ("feed", "append")}))
    with pytest.raises(ValueError, match="no position of nothing is saved"):
        run(tmp_path, was={"feed": "nothing"})
    run(tmp_path, was={"feed": "events"})
    assert ids(tmp_path, "s.a") == held("events", 1, project.k)


def test_the_history_keeps_what_was_asked(tmp_path):
    project = start(tmp_path, job(EVENTS, A))
    project.write(job({"feed": "edited"}, {"s.a": ("feed", "append")}))
    with pytest.raises(ValueError) as refused:
        run(tmp_path)
    said = str(refused.value).split(": ", 1)[1]
    assert reasons._refusal(said) == said
