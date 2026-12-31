"""Collect steps which share a table, run again with nothing new, or get a new
table. Rows are counted against what the source holds."""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from icebrewer import jobs, python_consent, storage

HERE = Path(__file__).parent.parent

CURSOR = """
import json
from pathlib import Path
import pyarrow as pa
from icebrewer import Position

def collect(position=None):
    rows = json.loads((Path(__file__).parent.parent / "NAME.json").read_text())
    new = [r for r in rows if r["id"] > (position or 0)]
    if not new:
        return
    yield pa.Table.from_pylist(new)
    yield Position(max(r["id"] for r in new))
"""
FULL = """
import json
from pathlib import Path
import pyarrow as pa

def collect():
    rows = json.loads((Path(__file__).parent.parent / "NAME.json").read_text())
    if rows:
        yield pa.Table.from_pylist(rows)
"""


@pytest.fixture(autouse=True)
def trusted(monkeypatch, tmp_path):
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


def project(root, job, **code):
    (root / "code").mkdir(exist_ok=True)
    for name, text in code.items():
        (root / "code" / f"{name}.py").write_text(text.replace("NAME", name))
    (root / "j.yaml").write_text(job)
    python_consent.trust(root)
    return root


def source(root, name, ids, **more):
    (root / f"{name}.json").write_text(
        json.dumps([{"id": i, "src": name, **more} for i in ids])
    )


def run(root, **options):
    return jobs.run(root, root / "j.yaml", **options)


def ids(root, table):
    cat = storage.catalog(root)
    if not cat.table_exists(table):
        return None
    return sorted(cat.load_table(table).scan().to_arrow()["id"].to_pylist())


UNION = """collect:
  events: {python: code/events.py}
  other: {python: code/other.py}
transform:
  both: {union: [events, other]}
serve:
  s.all: {from: both, mode: MODE}
"""


@pytest.mark.parametrize("mode", ["append", "upsert, key: id"])
def test_two_collect_steps_fill_one_table_each_with_its_position(tmp_path, mode):
    root = project(
        tmp_path, UNION.replace("MODE", mode), events=CURSOR, other=CURSOR
    )
    source(root, "events", [1, 2])
    source(root, "other", [100])
    run(root)
    for events, other in [([1, 2, 3], [100]), ([1, 2, 3], [100, 101]), ([1, 2, 3], [100, 101])]:
        source(root, "events", events)
        source(root, "other", other)
        run(root)
        assert ids(root, "s.all") == sorted(events + other)


@pytest.mark.parametrize("other", [FULL, None])
def test_a_table_is_loaded_when_another_of_its_sources_changed(tmp_path, other):
    job = UNION.replace("MODE", "upsert, key: id")
    if other is None:
        job = job.replace("{python: code/other.py}", "other.json")
    root = project(tmp_path, job, events=CURSOR, **({"other": other} if other else {}))
    source(root, "events", [1, 2])
    source(root, "other", [100])
    run(root)
    source(root, "other", [100, 101])
    run(root)
    assert ids(root, "s.all") == [1, 2, 100, 101]
    if other:
        # The full step gives nothing, and the other has news.
        source(root, "other", [])
        source(root, "events", [1, 2, 3])
        run(root)
        assert ids(root, "s.all") == [1, 2, 3, 100, 101]


def test_append_with_a_united_file_is_refused_before_anything_is_read(tmp_path):
    job = UNION.replace("MODE", "append").replace(
        "{python: code/other.py}", "other.json"
    )
    root = project(tmp_path, job, events=CURSOR)
    source(root, "events", [1])
    source(root, "other", [100])
    with pytest.raises(ValueError, match="append would add the rows"):
        run(root)
    assert ids(root, "s.all") is None


JOINED = """collect:
  events: {python: code/events.py}
  names: NAMES
transform:
  both: {join: [events, names], by: src, how: left}
serve:
  s.all: {from: both, mode: append}
"""


@pytest.mark.parametrize("names", ["names.json", "{python: code/names.py}"])
def test_append_with_a_looked_up_side_adds_each_row_once(tmp_path, names):
    root = project(
        tmp_path,
        JOINED.replace("NAMES", names),
        events=CURSOR,
        **({"names": FULL} if "python" in names else {}),
    )
    source(root, "events", [1, 2])
    (root / "names.json").write_text('[{"src": "events", "label": "x"}]')
    run(root)
    (root / "names.json").write_text('[{"src": "events", "label": "y"}]')
    run(root)
    source(root, "events", [1, 2, 3])
    run(root)
    assert ids(root, "s.all") == [1, 2, 3]


@pytest.mark.parametrize("yields", ["filtered", "nothing"])
def test_an_overwrite_with_an_empty_result_empties_the_table(tmp_path, yields):
    job = """collect:
  events: {python: code/events.py}
serve:
  s.open: {from: events, mode: overwrite}
"""
    if yields == "filtered":
        job = job.replace(
            "serve:", "transform:\n  open: {from: events, filter: id > 10}\nserve:"
        ).replace("from: events, mode", "from: open, mode")
    root = project(tmp_path, job, events=FULL)
    source(root, "events", [11, 12])
    run(root)
    assert ids(root, "s.open") == [11, 12]
    source(root, "events", [1] if yields == "filtered" else [])
    run(root)
    assert ids(root, "s.open") == []


def test_replace_date_of_a_day_without_rows_is_refused_as_for_a_file(tmp_path):
    job = """run_date: {days_ago: 0, timezone: UTC}
collect:
  events: {python: code/events.py}
serve:
  s.day: {from: events, mode: replace_date, date_column: d}
"""
    code = FULL.replace(
        "pa.Table.from_pylist(rows)",
        'pa.Table.from_pylist([dict(r, d=__import__("datetime").date(2026, 3, 10)) for r in rows])',
    )
    root = project(tmp_path, job, events=code)
    source(root, "events", [1])
    run(root, date="2026-03-10")
    source(root, "events", [])
    with pytest.raises(ValueError, match="No incoming rows for 2026-03-10"):
        run(root, date="2026-03-10")
    assert ids(root, "s.day") == [1]


ONE = """collect:
  events: {python: code/events.py}
serve:
  s.a: {from: events, mode: append}
"""
TWO = ONE + "  s.b: {from: events, mode: append}\n"


def grown(tmp_path):
    root = project(tmp_path, ONE, events=CURSOR)
    source(root, "events", [1, 2, 3])
    run(root)
    (root / "j.yaml").write_text(TWO)
    source(root, "events", [1, 2, 3, 4])
    # An answer is for what was asked, so it is asked here.
    with pytest.raises(ValueError, match="these changed: s.b"):
        run(root)
    return root


def test_a_new_table_waits_for_a_choice(tmp_path):
    root = grown(tmp_path)
    with pytest.raises(ValueError, match="these changed: s.b"):
        run(root)
    assert ids(root, "s.a") == [1, 2, 3] and ids(root, "s.b") is None
    # The screens read it from the history, not out of the sentence.
    command = [sys.executable, "-c", "from icebrewer.cli import main; main()"]
    env = {**os.environ, "PYTHONPATH": str(HERE)}

    def logs(*args):
        more = ["--root", str(root), "logs", "j", *args, "--json"]
        return json.loads(subprocess.check_output(command + more, env=env, cwd=HERE))

    said = logs(logs()[0]["run_id"])
    asked = dict(step="events", new=["s.b"], lost=[], steps=[], old=[])
    asked.update(again=True, lacks={"s.b": 3}, shown=["s.b"])
    asked["tables"] = {"s.b": {"held": False, "steps": []}}
    assert [s["new_tables"] for s in said["steps"].values() if "new_tables" in s] == [
        asked
    ]


def test_from_now_gives_the_new_table_the_rows_from_now_on(tmp_path):
    root = grown(tmp_path)
    run(root, new_tables="from-now")
    assert ids(root, "s.a") == [1, 2, 3, 4] and ids(root, "s.b") == [4]
    source(root, "events", [1, 2, 3, 4, 5])
    run(root)
    assert ids(root, "s.b") == [4, 5]


def test_from_now_also_holds_when_there_is_nothing_new(tmp_path):
    root = grown(tmp_path)
    source(root, "events", [1, 2, 3])
    run(root, new_tables="from-now")
    assert ids(root, "s.b") == []
    source(root, "events", [1, 2, 3, 4])
    run(root)
    assert ids(root, "s.a") == [1, 2, 3, 4] and ids(root, "s.b") == [4]


def test_from_start_reads_every_table_again_without_doubling(tmp_path):
    root = grown(tmp_path)
    run(root, new_tables="from-start")
    for table in ("s.a", "s.b"):
        assert ids(root, table) == [1, 2, 3, 4]
    source(root, "events", [1, 2, 3, 4, 5])
    run(root)
    for table in ("s.a", "s.b"):
        assert ids(root, table) == [1, 2, 3, 4, 5]


def test_from_start_with_an_empty_source_changes_nothing(tmp_path):
    root = grown(tmp_path)
    source(root, "events", [])
    with pytest.raises(ValueError, match="nothing was read from the start"):
        run(root, new_tables="from-start")
    assert ids(root, "s.a") == [1, 2, 3]


@pytest.mark.parametrize("choice", ["from-start", "from-now"])
def test_a_table_dropped_from_outside_stops_the_job(tmp_path, choice):
    root = grown(tmp_path)
    run(root, new_tables="from-start")
    storage.catalog(root).drop_table("s.b")
    source(root, "events", [1, 2, 3, 4, 5])
    with pytest.raises(ValueError, match="these changed: s.b"):
        run(root)
    assert ids(root, "s.a") == [1, 2, 3, 4]
    run(root, new_tables=choice)
    assert ids(root, "s.a") == [1, 2, 3, 4, 5]
    assert ids(root, "s.b") == ([1, 2, 3, 4, 5] if choice == "from-start" else [5])


KILLED = """
import os, signal, sys
from pathlib import Path
from icebrewer import jobs, python_consent, together
root, at, choice = Path(sys.argv[1]), sys.argv[2], sys.argv[3] or None
python_consent.trust(root)
real = together.commit
def commit(*args):
    if at == "after":
        real(*args)
    os.kill(os.getpid(), signal.SIGKILL)
together.commit = commit
jobs.run(root, root / "j.yaml", new_tables=choice)
"""


def killed(root, at, choice=""):
    done = subprocess.run(
        [sys.executable, "-c", KILLED, str(root), at, choice],
        env={**os.environ, "PYTHONPATH": str(HERE)},
        cwd=HERE,
        capture_output=True,
        text=True,
        timeout=200,
    )
    assert done.returncode == -signal.SIGKILL, done.stderr


@pytest.mark.parametrize("at", ["before", "after"])
def test_a_kill_around_the_commit_of_a_reading_from_the_start(tmp_path, at):
    root = grown(tmp_path)
    killed(root, at, "from-start")
    # The same answer again is safe, and after the commit it is not needed.
    run(root, new_tables="from-start" if at == "before" else None)
    for table in ("s.a", "s.b"):
        assert ids(root, table) == [1, 2, 3, 4]


@pytest.mark.parametrize("at", ["before", "after"])
def test_a_kill_around_the_commit_of_two_united_steps(tmp_path, at):
    # A second table makes it a commit of two, which the kill is around.
    job = UNION.replace("MODE", "append") + "  s.one: {from: events, mode: append}\n"
    root = project(tmp_path, job, events=CURSOR, other=CURSOR)
    source(root, "events", [1])
    source(root, "other", [100])
    run(root)
    source(root, "events", [1, 2])
    source(root, "other", [100, 101])
    killed(root, at)
    run(root)
    assert ids(root, "s.all") == [1, 2, 100, 101]
    assert ids(root, "s.one") == [1, 2]


def test_two_runs_at_once_add_each_row_once(tmp_path):
    root = project(
        tmp_path, UNION.replace("MODE", "append"), events=CURSOR, other=CURSOR
    )
    source(root, "events", [1])
    source(root, "other", [100])
    run(root)
    source(root, "events", [1, 2])
    source(root, "other", [100, 101])
    command = [sys.executable, "-c", "from icebrewer.cli import main; main()"]
    command += ["--root", str(root), "run", str(root / "j.yaml")]
    env = {**os.environ, "PYTHONPATH": str(HERE)}
    found = [
        subprocess.Popen(
            command, env=env, cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
        )
        for _ in range(2)
    ]
    codes = [p.wait(200) for p in found]
    assert 0 in codes
    run(root)
    assert ids(root, "s.all") == [1, 2, 100, 101]


def test_verify_asks_the_same_choice(tmp_path):
    root = grown(tmp_path)
    command = [sys.executable, "-c", "from icebrewer.cli import main; main()"]
    command += ["--root", str(root), "verify", str(root / "j.yaml")]
    done = subprocess.run(
        command,
        env={**os.environ, "PYTHONPATH": str(HERE)},
        cwd=HERE,
        capture_output=True,
        text=True,
        timeout=200,
    )
    assert "--new-tables from-start" in done.stderr, done.stderr + done.stdout
    assert ids(root, "s.b") is None
