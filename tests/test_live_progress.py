import json
import sys

import pytest

from icebrewer import cli, engine, jobs, memory, server
from icebrewer.pipeline import compile_graph, parse


def register(root, name="daily", *, after=(), extra=False):
    (root / "input.csv").write_text("id\n1\n2\n")
    path = root / f"{name}.yaml"
    text = f"""after: {list(after)}
collect:
  source: input.csv
transform:
  valid:
    from: source
    filter: id > 1
serve:
  reports.{name}:
    from: valid
    mode: overwrite
"""
    if extra:
        text += """  reports.second:
    from: valid
    mode: overwrite
"""
    path.write_text(text)
    jobs.apply(root, path)
    return path


def progress(path, steps=None):
    body = {} if steps is None else {"steps": steps}
    return server.request(path, "progress", body, path.parent)


def observe_transform(monkeypatch, callback):
    original = engine.transform

    def inspect(*args, **kwargs):
        callback()
        return original(*args, **kwargs)

    monkeypatch.setattr(engine, "transform", inspect)


def test_live_progress_and_versions(tmp_path, monkeypatch):
    path = register(tmp_path)
    text = path.read_text()
    steps = compile_graph(parse(text), editor=True)["steps"]
    assert progress(path)["run"] is None
    seen = {}

    def inspect():
        seen["editor"] = progress(path, steps)
        seen["plain"] = progress(path)
        seen["log"] = jobs.logs(tmp_path, "daily", "live")
        seen["last"] = jobs.listing(tmp_path)[0]["last"]
        changed = dict(steps, valid=dict(steps["valid"], condition="id > 0"))
        seen["edited"] = progress(path, changed)
        try:
            path.write_text(text.replace("id > 1", "id > 0"))
            seen["disk"] = progress(path, steps)
            seen["both"] = progress(path, changed)
        finally:
            path.write_text(text)

    observe_transform(monkeypatch, inspect)
    jobs.run(tmp_path, "daily", run_id="live")
    assert seen["plain"]["same_version"] is True
    assert seen["editor"]["same_version"] is True
    for key in ("edited", "disk", "both"):
        assert seen[key]["same_version"] is False
        assert seen[key]["run"]["run_id"] == "live"
    for run in (seen["editor"]["run"], seen["log"], seen["last"]):
        assert run["run_id"] == "live"
        assert run["started"] and run["duration"] >= 0
        assert run["status"] == "running"
        assert run["current"] == "valid"
        assert (run["completed"], run["total"]) == (1, 3)
        assert "memory" in run
        assert "preview" not in json.dumps(run)
        source = run["steps"]["source"]
        assert source["rows"] == 2 and source["status"] == "done"
        assert source["duration"] >= 0
        assert run["steps"]["valid"]["status"] == "running"
        assert run["steps"]["valid"]["title"]
    final = jobs.logs(tmp_path, "daily", "live")
    assert final["status"] == "success"
    assert final["steps"]["publish"]["committed"] == 1
    assert progress(path)["run"]["status"] == "success"


def test_midway_failure(tmp_path, monkeypatch):
    path = register(tmp_path)
    seen = []

    def fail():
        seen.append(progress(path)["run"])
        raise ValueError("transform failed")

    observe_transform(monkeypatch, fail)
    with pytest.raises(ValueError, match="transform failed"):
        jobs.run(tmp_path, "daily", run_id="broken")
    assert seen[0]["current"] == "valid"
    assert seen[0]["completed"] == 1
    assert progress(path)["run"]["status"] != "running"
    final = jobs.logs(tmp_path, "daily", "broken")
    assert final["status"] == "failed"
    assert {k: s["status"] for k, s in final["steps"].items()} == {
        "source": "done",
        "valid": "failed",
        "publish": "blocked",
    }


def test_several_targets_count_each_commit_once(tmp_path, monkeypatch):
    path = register(tmp_path, extra=True)
    publish = memory.publish
    seen = []

    def inspect(target, commit):
        seen.append(progress(path)["run"])
        return publish(target, commit)

    monkeypatch.setattr(memory, "publish", inspect)
    jobs.run(tmp_path, "daily", parallel=1)
    assert {r["current"] for r in seen} == {"publish", "publish_2"}
    assert [(r["completed"], r["total"]) for r in seen] == [(2, 4), (3, 4)]
    assert seen[1]["steps"][seen[0]["current"]]["status"] == "done"


def test_chain_scopes_progress_by_job(tmp_path, monkeypatch):
    parent = register(tmp_path)
    child = register(tmp_path, "child", after=["daily"])
    seen = []

    def inspect():
        seen.append([progress(p)["run"] for p in (parent, child)])

    observe_transform(monkeypatch, inspect)
    jobs.run(tmp_path, "daily", run_id="shared")
    (first, idle), (finished, second) = seen
    assert idle is None and finished["status"] == "success"
    for run in (first, second):
        assert run["run_id"] == "shared"
        assert run["current"] == "valid"
        assert run["completed"] == 1
    assert all(j["last"]["status"] == "success" for j in jobs.listing(tmp_path))


def test_listing_recovers_only_unlocked_runs(tmp_path):
    path = register(tmp_path)
    with jobs.lock(tmp_path, "daily"):
        with jobs.database(tmp_path) as db:
            db.execute(
                """INSERT INTO runs(job,run_id,started,status,duration,steps,sources)
                   VALUES ('daily','lost','2026-01-01T00:00:00+00:00','running',0,'{}','{}')"""
            )
        assert jobs.listing(tmp_path)[0]["last"]["status"] == "running"
    assert jobs.listing(tmp_path)[0]["last"]["status"] == "interrupted"
    assert progress(path)["run"]["status"] == "interrupted"
    assert jobs.logs(tmp_path, "daily", "lost")["status"] == "interrupted"


def test_progress_write_failure_preserves_final_log(tmp_path):
    register(tmp_path)
    with jobs.database(tmp_path) as db:
        db.execute(
            """CREATE TRIGGER reject_progress BEFORE UPDATE OF steps ON runs
               WHEN NEW.status='running'
               BEGIN SELECT RAISE(ABORT, 'cannot write progress'); END"""
        )
    jobs.run(tmp_path, "daily", run_id="durable")
    final = jobs.logs(tmp_path, "daily", "durable")
    assert final["status"] == "success"
    assert final["steps"]["publish"]["committed"] == 1


def test_cli_live_logs(tmp_path, monkeypatch, capsys):
    register(tmp_path)
    seen = {}

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["icebrewer", "--root", str(tmp_path), *args])
        cli.main()
        return capsys.readouterr().out

    def inspect():
        seen["json"] = invoke("logs", "daily", "live", "--json")
        seen["list"] = invoke("list", "--json")
        seen["human"] = invoke("logs", "daily", "live")

    observe_transform(monkeypatch, inspect)
    jobs.run(tmp_path, "daily", run_id="live")
    for run in (json.loads(seen["json"]), json.loads(seen["list"])[0]["last"]):
        assert run["status"] == "running"
        assert run["current"] == "valid"
        assert run["completed"] == 1
    assert "live" in seen["human"] and "valid" in seen["human"]
