"""Tables of a collect step: saved together, replaced from a value, kept small."""

import datetime as dt
import os
import signal
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pytest
from pyiceberg.exceptions import CommitStateUnknownException

from icebrewer import engine, pipeline, storage, together
from icebrewer.i18n import translate_error
from tests.rest_fake import RestFake

TABLES = ("c.blocks", "c.txs")


def rows(heights, tag="a", per=1):
    pairs = [(h, f"{tag}-{h}-{i}") for h in heights for i in range(per)]
    return pa.table(
        {
            "height": pa.array([h for h, _ in pairs], pa.int64()),
            "id": pa.array([i for _, i in pairs], pa.string()),
        }
    )


def collect_step(target, mode, value, position, moved=True, together_=True, **more):
    step = dict(
        table=target,
        mode=mode,
        _collect=dict(
            properties={
                "icebrewer.collect.position": position,
                "icebrewer.collect.batch": more.pop("batch", position),
            },
            replace_from=value,
            moved=moved,
            from_start=more.pop("from_start", False),
        ),
        _together=together_,
        **more,
    )
    if mode == "replace_from":
        step.setdefault("column", "height")
    if mode == "upsert":
        step.setdefault("key", "id")
    return step


def save(cat, run_id, data, mode="replace_from", value=None, position="p", **more):
    """One round: stage each table, then commit them together."""
    deferred, reports = [], {}
    for target, table in data.items():
        step = collect_step(
            target, mode, value, position, together_=len(data) > 1, **more
        )
        reports[target] = {}
        storage.load(
            cat,
            step,
            table,
            run_id,
            {},
            lambda *_: None,
            defer=deferred.append,
            report=reports[target],
        )
    if len(data) > 1:
        together.commit(cat, deferred)
    else:
        for commit in deferred:
            commit()
    return reports


def held(cat, target):
    table = cat.load_table(target)
    return sorted(table.scan().to_arrow()["id"].to_pylist())


def local(tmp_path):
    return storage.catalog(tmp_path)


def rest(tmp_path):
    fake = RestFake(tmp_path / "server")
    cat = storage.RestCatalog("fake", uri=fake.url, warehouse="w")
    return fake, cat


def both(heights, tag="a"):
    return {name: rows(heights, tag) for name in TABLES}


@pytest.fixture(params=["local", "rest"])
def cat(request, tmp_path):
    if request.param == "local":
        yield local(tmp_path)
        return
    fake, found = rest(tmp_path)
    yield found
    fake.close()


def test_two_tables_get_one_commit_each_round(cat):
    save(cat, "r1", both(range(3)), value=0, position="p1")
    reports = save(cat, "r2", both(range(2, 5), "b"), value=2, position="p2")
    for name in TABLES:
        assert held(cat, name) == ["a-0-0", "a-1-0", "b-2-0", "b-3-0", "b-4-0"]
        assert reports[name]["replaced"]["removed"] == 1
        assert reports[name]["replaced"]["added"] == 3
        assert reports[name]["replaced"]["highest_before"] == "2"
        state = storage.collect_state(cat.load_table(name))
        assert (state["position"], state["batch"], state["run-id"]) == (
            "p2",
            "p2",
            "r2",
        )
        assert state["load-mode"] == "replace_from"


def test_a_table_without_rows_is_written_with_the_others(cat):
    save(cat, "r1", both([0]), value=0, position="p1")
    save(
        cat,
        "r2",
        {"c.blocks": rows([1]), "c.txs": rows([])},
        value=1,
        position="p2",
    )
    assert held(cat, "c.txs") == ["a-0-0"]
    assert storage.collect_state(cat.load_table("c.txs"))["position"] == "p2"


def test_replace_from_without_rows_removes(cat):
    save(cat, "r1", both(range(3)), value=0, position="p1")
    save(cat, "r2", both([]), value=1, position="p2")
    assert held(cat, "c.blocks") == held(cat, "c.txs") == ["a-0-0"]


def test_nothing_new_writes_nothing(tmp_path):
    cat = local(tmp_path)
    save(cat, "r1", both([0]), value=0, position="p1")
    before = cat.load_table("c.blocks").metadata_location
    step = collect_step("c.blocks", "replace_from", None, "p1", moved=False, together_=False)
    report = {}
    storage.load(cat, step, rows([]), "r2", {}, lambda *_: None, report=report)
    assert report["status"] == "unchanged"
    assert cat.load_table("c.blocks").metadata_location == before


def test_brake_and_from_start(tmp_path):
    cat = local(tmp_path)
    save(cat, "r1", both(range(10)), value=0, position="p1")
    with pytest.raises(ValueError, match="further below the newest height"):
        save(cat, "r2", both([1], "b"), value=1, position="p2", max_back=5)
    save(cat, "r3", both([1], "b"), value=1, position="p2", max_back=5, from_start=True)
    assert held(cat, "c.txs") == ["a-0-0", "b-1-0"]


def test_rows_below_replace_from_and_no_value(tmp_path):
    cat = local(tmp_path)
    with pytest.raises(ValueError, match="below ReplaceFrom"):
        save(cat, "r1", both([0]), value=1)
    with pytest.raises(ValueError, match="yield ReplaceFrom"):
        save(cat, "r2", both([0]), value=None)


def test_dates_and_times(tmp_path):
    cat = local(tmp_path)
    for i, (column, first, second) in enumerate(
        [
            (pa.date32(), dt.date(2026, 1, 1), dt.date(2026, 1, 3)),
            (
                pa.timestamp("us", "UTC"),
                dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
                dt.datetime(2026, 1, 3, tzinfo=dt.timezone.utc),
            ),
        ]
    ):
        name = f"c.t{i}"
        data = pa.table(
            {"height": pa.array([first, second], column), "id": ["x", "y"]}
        )
        save(cat, "r1", {name: data}, value=first, position="p1")
        later = pa.table({"height": pa.array([second], column), "id": ["z"]})
        save(cat, "r2", {name: later}, value=second, position="p2")
        assert held(cat, name) == ["x", "z"]
        with pytest.raises(ValueError, match="max_back"):
            save(cat, "r3", {name: later}, value=first - dt.timedelta(days=30))


def test_append_and_upsert(cat):
    save(cat, "r1", both([0, 1]), mode="append", position="p1")
    save(cat, "r2", both([2]), mode="append", position="p2")
    save(cat, "r3", both([1, 3]), mode="upsert", position="p3")
    for name in TABLES:
        assert held(cat, name) == ["a-0-0", "a-1-0", "a-2-0", "a-3-0"]
        summary = cat.load_table(name).current_snapshot().summary
        assert summary.get("load-mode") == "collect_upsert"
        assert summary.get("icebrewer.added") == "1"


def test_upsert_reads_only_files_which_may_hold_a_key(tmp_path, monkeypatch):
    cat = local(tmp_path)
    for round_ in range(4):
        save(
            cat,
            f"r{round_}",
            {"c.one": rows([round_ * 10], "k")},
            mode="upsert",
            position=str(round_),
        )
    table = cat.load_table("c.one")
    found = storage.upsert.candidates(
        table, dict(mode="upsert", key="height"), rows([20], "k")
    )
    assert len(found) == 1


def test_a_second_writer_changes_neither(cat):
    save(cat, "r1", both([0]), value=0, position="p1")
    deferred = []
    for name in TABLES:
        storage.load(
            cat,
            collect_step(name, "replace_from", 1, "p2"),
            rows([1]),
            "r2",
            {},
            lambda *_: None,
            defer=deferred.append,
        )
    # Another writer moves one table between staging and the commit.
    save(cat, "other", {"c.txs": rows([1], "other")}, value=1, position="px")
    with pytest.raises(ValueError, match="conflict"):
        together.commit(cat, deferred)
    assert held(cat, "c.blocks") == ["a-0-0"]
    assert held(cat, "c.txs") == ["a-0-0", "other-1-0"]


def files_in(tmp_path, table):
    return {p for p in Path(tmp_path).rglob("*.parquet") if table in str(p)}


def test_a_refused_rest_commit_leaves_no_files(tmp_path):
    fake, cat = rest(tmp_path)
    try:
        save(cat, "r1", both([0]), value=0, position="p1")
        before = files_in(tmp_path, "txs")
        fake.fail("POST", "commit", 409)
        with pytest.raises(ValueError, match="conflict"):
            save(cat, "r2", both([1]), value=1, position="p2")
        assert files_in(tmp_path, "txs") == before
    finally:
        fake.close()


@pytest.mark.parametrize(
    "how, saved", [("cut-after", True), ("cut", False), (500, False), (503, False)]
)
def test_lost_answer_is_learned_from_the_tables(tmp_path, how, saved):
    fake, cat = rest(tmp_path)
    try:
        save(cat, "r1", both([0]), value=0, position="p1")
        fake.fail("POST", "commit", how)
        if saved:
            save(cat, "r2", both([1]), value=1, position="p2")
        else:
            with pytest.raises(CommitStateUnknownException):
                save(cat, "r2", both([1]), value=1, position="p2")
        expected = ["a-0-0", "a-1-0"] if saved else ["a-0-0"]
        assert held(cat, "c.blocks") == held(cat, "c.txs") == expected
        # The same round again never doubles a row.
        save(cat, "r2", both([1]), value=1, position="p2")
        assert held(cat, "c.blocks") == held(cat, "c.txs") == ["a-0-0", "a-1-0"]
    finally:
        fake.close()


@pytest.mark.parametrize(
    "listed, refused", [(None, False), (True, False), (False, True)]
)
def test_a_catalog_without_the_route_is_refused(tmp_path, listed, refused):
    fake = RestFake(tmp_path / "server")
    fake.endpoints = (
        None
        if listed is None
        else ["GET /v1/{prefix}/namespaces/{namespace}/tables/{table}"]
        + ([together.ENDPOINT] if listed else [])
        + ["POST /v1/{prefix}/namespaces/{namespace}/tables/{table}"]
    )
    try:
        cat = storage.RestCatalog("fake", uri=fake.url, warehouse="w")
        if refused:
            with pytest.raises(ValueError, match="cannot save 2 tables"):
                together.refuse(cat, 2)
            together.refuse(cat, 1)
        else:
            together.refuse(cat, 2)
    finally:
        fake.close()


def test_old_snapshots_go_with_the_commit(cat, monkeypatch):
    monkeypatch.setattr(storage, "KEEP_SNAPSHOTS", 3)
    for i in range(6):
        save(cat, f"r{i}", both([i]), mode="append", position=str(i))
    for name in TABLES:
        table = cat.load_table(name)
        assert len(table.snapshots()) == 3
        assert held(cat, name) == [f"a-{i}-0" for i in range(6)]
        assert storage.collect_state(table)["position"] == "5"
    # A tag keeps what it names.
    table = cat.load_table("c.blocks")
    oldest = min(table.snapshots(), key=lambda s: s.sequence_number).snapshot_id
    table.manage_snapshots().create_tag(oldest, "mine").commit()
    for i in range(6, 9):
        save(cat, f"r{i}", both([i]), mode="append", position=str(i))
    assert cat.load_table("c.blocks").snapshot_by_id(oldest)


def test_a_table_written_by_something_else(tmp_path):
    cat = local(tmp_path)
    save(cat, "r1", both([0]), value=0, position="p1")
    table = cat.load_table("c.txs")
    table.append(rows([5]))
    assert storage.collect_state(cat.load_table("c.txs")) is None


def test_manifests_do_not_pile_up(tmp_path):
    cat = local(tmp_path)
    for i in range(30):
        save(cat, f"r{i}", {"c.one": rows([i])}, value=max(i - 1, 0), position=str(i))
    table = cat.load_table("c.one")
    assert len(table.current_snapshot().manifests(table.io)) < 25


KILLED = """
import os, signal, sys
from pathlib import Path
from icebrewer import engine, pipeline, storage, together
from icebrewer.i18n import translate_error
from tests.test_together import TABLES, both, save

root, at = Path(sys.argv[1]), sys.argv[2]
cat = storage.catalog(root)
if at == "staged":
    together.commit = lambda *a: os.kill(os.getpid(), signal.SIGKILL)
elif at == "between":
    calls = []
    real = cat._update_and_stage_table
    def stage(*a):
        calls.append(1)
        if len(calls) == 2:
            os.kill(os.getpid(), signal.SIGKILL)
        return real(*a)
    type(cat)._update_and_stage_table = lambda self, *a: stage(*a)
elif at == "committed":
    together.care_trim.sweep = lambda *a: os.kill(os.getpid(), signal.SIGKILL)
save(cat, "r2", both([1]), value=1, position="p2")
"""


@pytest.mark.parametrize("at", ["staged", "between", "committed"])
def test_kill_leaves_both_or_neither(tmp_path, at):
    cat = local(tmp_path)
    save(cat, "r1", both([0]), value=0, position="p1")
    here = Path(__file__).parent.parent
    done = subprocess.run(
        [sys.executable, "-c", KILLED, str(tmp_path), at],
        env={**os.environ, "PYTHONPATH": str(here)},
        cwd=here,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == -signal.SIGKILL, done.stderr
    cat = local(tmp_path)
    saved = at == "committed"
    expected = ["a-0-0", "a-1-0"] if saved else ["a-0-0"]
    assert held(cat, "c.blocks") == held(cat, "c.txs") == expected
    save(cat, "r2", both([1]), value=1, position="p2")
    assert held(cat, "c.blocks") == held(cat, "c.txs") == ["a-0-0", "a-1-0"]


JOB = """
collect:
  src: {path: src.csv}
serve:
  c.blocks: {from: src, mode: append}
  c.txs:
    from: src
    mode: append
    check: {not_null: [id]}
"""


def doc(tmp_path, text, collect):
    (tmp_path / "src.csv").write_text(text)
    found = pipeline.read_pipeline(tmp_path / "job.yaml")
    for step in found["steps"].values():
        if step["type"] == "load":
            step["_group"] = "src"
            if collect:
                step["_collect"] = dict(
                    properties={"icebrewer.collect.position": collect},
                    replace_from=None,
                    moved=True,
                )
    return found


@pytest.mark.parametrize("collect", [None, "p"])
def test_the_engine_saves_a_group_together_or_not_at_all(tmp_path, collect):
    (tmp_path / "job.yaml").write_text(JOB)
    good = doc(tmp_path, "height,id\n0,a\n", collect)
    done = engine.execute(good, root=tmp_path)
    cat = local(tmp_path)
    assert held(cat, "c.blocks") == held(cat, "c.txs") == ["a"]
    assert {s["status"] for s in done["steps"].values()} == {"done"}
    # One table fails its check: neither gets the rows.
    with pytest.raises(ValueError, match="not_null"):
        engine.execute(doc(tmp_path, "height,id\n1,\n", collect), root=tmp_path)
    assert held(cat, "c.blocks") == held(cat, "c.txs") == ["a"]


def test_unique_reads_the_rows_which_stay(tmp_path):
    (tmp_path / "job.yaml").write_text(
        JOB.replace("not_null: [id]", "unique: id")
    )
    engine.execute(doc(tmp_path, "height,id\n0,a\n", "p1"), root=tmp_path)
    with pytest.raises(ValueError, match="Duplicate key"):
        engine.execute(doc(tmp_path, "height,id\n1,a\n", "p2"), root=tmp_path)
    assert held(local(tmp_path), "c.blocks") == ["a"]


@pytest.mark.parametrize(
    "serve, words",
    [
        ("{from: src, mode: replace_from}", "needs column"),
        ("{from: src, mode: append, column: height}", "require replace_from"),
        ("{from: src, mode: replace_from, column: height, max_back: soon}", "max_back"),
    ],
)
def test_the_yaml_of_replace_from(tmp_path, serve, words):
    path = tmp_path / "job.yaml"
    path.write_text(f"collect:\n  src: {{path: a.csv}}\nserve:\n  c.a: {serve}\n")
    with pytest.raises(ValueError, match=words):
        pipeline.read_pipeline(path)


def test_refusals_are_said_in_korean(tmp_path):
    cat = local(tmp_path)
    save(cat, "r1", both(range(10)), value=0, position="p1")
    for run, data, more in [
        ("a", both([1]), dict(value=1, max_back=2)),
        ("b", both([1]), dict(value=5)),
        ("c", both([1]), dict(value=None)),
        ("d", both([1]), dict(value="x")),
    ]:
        with pytest.raises(ValueError) as refused:
            save(cat, run, data, **more)
        said = translate_error(str(refused.value), "ko")
        assert said != str(refused.value), str(refused.value)
    for sentence in (
        together.CANNOT.format(n=2),
        together.FORBIDDEN.format(n=2),
        together.DISAGREE.format(tables="c.a, c.b"),
        together.UNKNOWN,
        "mode: replace_from needs column",
    ):
        assert translate_error(sentence, "ko") != sentence, sentence


def test_a_step_which_fails_above_one_table_saves_neither(tmp_path):
    (tmp_path / "job.yaml").write_text(
        JOB.replace(
            "serve:", "transform:\n  f: {from: src, filter: nosuch > 0}\nserve:"
        ).replace("from: src\n    mode: append\n    check", "from: f\n    mode: append\n    check")
    )
    with pytest.raises(ValueError, match="nosuch"):
        engine.execute(doc(tmp_path, "height,id\n0,a\n", "p1"), root=tmp_path)
    cat = local(tmp_path)
    for name in TABLES:
        assert not cat.table_exists(name) or not cat.load_table(name).snapshots()


def test_a_run_saved_in_part_of_a_group_is_no_success(tmp_path):
    (tmp_path / "job.yaml").write_text(JOB)
    text = "height,id\n0,a\n"
    engine.execute(doc(tmp_path, text, "p1"), root=tmp_path, run_id="R1")
    local(tmp_path).drop_table("c.txs")
    with pytest.raises(ValueError, match="already saved in some tables"):
        engine.execute(doc(tmp_path, text, "p1"), root=tmp_path, run_id="R1")
    cat = local(tmp_path)
    assert held(cat, "c.blocks") == ["a"]
    assert not cat.load_table("c.txs").snapshots()


def test_the_position_stays_through_table_care_twice(tmp_path):
    cat = local(tmp_path)
    for i in range(6):
        save(cat, f"r{i}", {"c.one": rows([i])}, mode="append", position=str(i))
    here = Path(__file__).parent.parent
    command = [sys.executable, "-c", "from icebrewer.cli import main; main()"]
    command += ["--root", str(tmp_path), "maintain", "c.one", "--yes"]
    command += ["--keep-days", "0", "--keep", "1"]
    for _ in range(2):
        done = subprocess.run(
            command,
            env={**os.environ, "PYTHONPATH": str(here)},
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert done.returncode == 0, done.stderr
    table = local(tmp_path).load_table("c.one")
    assert len(table.snapshots()) == 1
    assert storage.collect_state(table)["position"] == "5"
    # And the next round goes on from it.
    save(cat, "r6", {"c.one": rows([6])}, mode="append", position="6")
    assert len(held(local(tmp_path), "c.one")) == 7


def test_a_preview_says_what_would_be_removed(tmp_path):
    cat = local(tmp_path)
    save(cat, "r1", both(range(5)), value=0, position="p1")
    before = cat.load_table("c.txs").metadata_location
    report = {}
    storage.load(
        cat,
        collect_step("c.txs", "replace_from", 3, "p2", together_=False),
        rows([3], "b"),
        None,
        {},
        lambda *_: None,
        report=report,
    )
    assert report["replaced"]["removed"] == 2
    assert report["replaced"]["highest_before"] == "4"
    assert cat.load_table("c.txs").metadata_location == before
