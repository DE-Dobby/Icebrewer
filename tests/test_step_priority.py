"""Partial evaluations read files as a run does, and runs come before counts."""

import json
import threading
import time

import pytest

from icebrewer import catalog_browse, engine, jobs, memory, pipeline, server
from icebrewer import step_action, step_input, storage
from icebrewer.cli import main

# A sibling branch calculates with the column which another branch makes text.
BRANCHES = """collect:
  orders: orders.csv
transform:
  big:
    from: orders
    filter: code > 1
  texts:
    from: orders
    columns: {code: {type: string}}
serve:
  shop.big: {from: big, mode: overwrite}
  shop.texts: {from: texts, mode: overwrite}
"""


def editor(text):
    return pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]


@pytest.fixture
def project(tmp_path):
    (tmp_path / "orders.csv").write_text("code,n\n1.50,1\n2.50,2\n")
    (tmp_path / "job.yaml").write_text(BRANCHES)
    return tmp_path


def act(root, steps, key, want, **body):
    body = dict(steps=steps, key=key, want=want, **body)
    return json.loads(json.dumps(server.clean(step_action.request(root, root, body))))


def run(root, capsys, monkeypatch):
    monkeypatch.chdir(root)
    monkeypatch.setattr(
        "sys.argv", ["icebrewer", "run", "job.yaml", "--json", "--root", str(root)]
    )
    main()
    return json.loads(capsys.readouterr().out)


def stored(root, name):
    from icebrewer import storage

    table = storage.catalog(root).load_table(name)
    return table.scan().to_arrow()["code"].to_pylist()


def test_every_preview_shows_what_the_run_stores(project, capsys, monkeypatch):
    steps = editor(BRANCHES)
    load = next(k for k, s in steps.items() if s.get("table") == "shop.texts")
    effect = act(project, steps, "texts", "effect")
    inputs = act(project, steps, load, "rules")
    shown = step_input.request(
        project, project, dict(steps=steps, key=load, mode="values", column="code")
    )
    incoming = catalog_browse.incoming(project, project, steps, load)
    run(project, capsys, monkeypatch)
    values = stored(project, "shop.texts")
    assert values == ["1.5", "2.5"]
    assert [row[0] for row in effect["sample"]] == values
    assert inputs["rows"] == 2
    assert sorted(v for v, _ in shown["values"]) == values
    assert incoming["columns"][0]["example"] == values[0]


def test_an_unfinished_branch_counts_as_a_reader(project, capsys, monkeypatch):
    """A preview reads as the job will, once the branch being written runs."""
    chain = BRANCHES.replace("filter: code > 1", "filter: n > 0")
    alone = editor(
        chain.replace("  big:\n    from: orders\n    filter: n > 0\n", "").replace(
            "  shop.big: {from: big, mode: overwrite}\n", ""
        )
    )
    assert act(project, alone, "texts", "effect")["sample"][0][0] == "1.50"
    (project / "job.yaml").write_text(
        pipeline.render("{}", {k: v for k, v in alone.items()})
    )
    run(project, capsys, monkeypatch)
    assert stored(project, "shop.texts") == ["1.50", "2.50"]
    half = dict(alone, big=dict(type="filter", condition="", inputs=["orders"]))
    assert act(project, half, "texts", "effect")["sample"][0][0] == "1.5"


def test_compare_reads_the_baseline_as_its_own_run_would(project, capsys, monkeypatch):
    old = BRANCHES.replace("filter: code > 1", "filter: n > 0")
    (project / "base.yaml").write_text(old)
    monkeypatch.chdir(project)
    monkeypatch.setattr(
        "sys.argv",
        [
            "icebrewer",
            "verify",
            "job.yaml",
            "--against",
            "base.yaml",
            "--json",
            "--root",
            str(project),
        ],
    )
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["ok"], report["errors"]


def pause(monkeypatch):
    """Hold a read at its first transform until the test lets it go on."""
    reached, resume = threading.Event(), threading.Event()
    real = engine.transform

    def held(*args, **kwargs):
        reached.set()
        assert resume.wait(30)
        memory.check()
        return real(*args, **kwargs)

    monkeypatch.setattr(engine, "transform", held)
    return reached, resume


BUSY = {"deferred": True, "busy": True}


def count(root, steps, **body):
    return step_input.request(
        root,
        root,
        dict(steps=steps, key="big", mode="count", condition="n > 0", **body),
    )


def test_counts_wait_while_a_run_is_active(project, monkeypatch):
    steps = editor(BRANCHES)
    monkeypatch.setattr(step_input, "TINY", 1)
    with memory.running():
        assert count(project, steps, load=True) == BUSY
        assert count(project, steps) == BUSY
        assert act(project, steps, "texts", "effect", load=True) == BUSY
        assert act(project, steps, "texts", "effect") == BUSY
        assert server.request(project, "busy", {}) == {"busy": True}
    assert server.request(project, "busy", {}) == {"busy": False}
    assert count(project, steps) == dict(kept=2, total=2)


def test_a_really_small_read_goes_on_during_a_run(project):
    steps = editor(BRANCHES)
    with memory.running():
        assert count(project, steps) == dict(kept=2, total=2)
        assert count(project, steps, load=True) == BUSY


@pytest.mark.parametrize("kind", ["count", "effect"])
def test_a_run_cancels_a_count_and_starts_after_it(project, monkeypatch, kind):
    steps = editor(BRANCHES.replace("filter: code > 1", "filter: n > 0"))
    monkeypatch.setattr(step_input, "TINY", 1)
    reached, resume = pause(monkeypatch)
    answers, order = [], []

    def read():
        if kind == "count":
            answers.append(count(project, steps, load=True))
        else:
            answers.append(act(project, steps, "texts", "effect", load=True))
        order.append("count ended")

    started, finish = threading.Event(), threading.Event()

    def pipeline_run():
        with memory.running():
            order.append("run started")
            started.set()
            assert finish.wait(30)

    reader = threading.Thread(target=read)
    reader.start()
    assert reached.wait(30)
    runner = threading.Thread(target=pipeline_run)
    runner.start()
    while not memory.busy():
        pass
    assert not started.wait(0.2)
    resume.set()
    reader.join(30)
    assert started.wait(30)
    finish.set()
    runner.join(30)
    assert answers == [BUSY]
    assert not memory.busy()


def test_a_job_run_holds_the_memory(project, monkeypatch, capsys):
    seen = []
    real = engine.execute

    def watched(*args, **kwargs):
        seen.append(memory.busy())
        return real(*args, **kwargs)

    monkeypatch.setattr(jobs.engine, "execute", watched)
    run(project, capsys, monkeypatch)
    assert seen == [True]
    assert not memory.busy()


@pytest.mark.parametrize("again", ["resume", "start_over"])
def test_running_again_during_a_count_loads_once(tmp_path, monkeypatch, again):
    """The run neither waits out the count nor lets it run the load twice."""
    (tmp_path / "a.csv").write_text("n\n1\n2\n")
    path = tmp_path / "job.yaml"
    path.write_text(
        "collect: {a: a.csv}\n"
        "transform:\n  big: {from: a, filter: n > 0}\n"
        "serve:\n"
        "  shop.one: {from: big, mode: append}\n"
        "  shop.two: {from: big, mode: append, check: {min_rows: 3}}\n"
    )
    opened = server.request(path, "open", {})
    body = dict(opened, unchanged=True, run_id="a" * 32)
    failed = server.request(path, "run", body)
    assert failed["status"] == "partial"
    failed["steps"]["verify"]["min_rows"] = 2

    monkeypatch.setattr(step_input, "TINY", 1)
    reached, release = pause(monkeypatch)
    answers = []
    reader = threading.Thread(
        target=lambda: answers.append(
            count(tmp_path, editor(path.read_text()), load=True)
        )
    )
    reader.start()
    assert reached.wait(30)
    # The count reaches its next memory check only once the run has begun.
    def let_go():
        while not memory.busy():
            time.sleep(0.01)
        release.set()

    threading.Thread(target=let_go).start()
    extra = dict(resume=True) if again == "resume" else dict(run_id="b" * 32)
    result = server.request(path, "run", dict(failed, **{"run_id": "a" * 32, **extra}))
    reader.join(30)
    assert result["status"] == "success", result.get("error")
    assert answers == [BUSY]
    assert not memory.busy()
    one = 2 if again == "resume" else 4
    for name, rows in (("shop.one", one), ("shop.two", 2)):
        assert storage.catalog(tmp_path).load_table(name).scan().count() == rows
