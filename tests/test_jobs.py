import json
import subprocess
import sys
from pathlib import Path
from shutil import copy

import pytest

from icebrewer import cli, jobs, server, storage


@pytest.fixture
def call(tmp_path, monkeypatch, capsys):
    def invoke(*args, fail=False):
        monkeypatch.setattr(
            sys,
            "argv",
            ["icebrewer", "--root", str(tmp_path), *map(str, args), "--json"],
        )
        if fail:
            with pytest.raises(SystemExit) as e:
                cli.main()
            assert e.value.code == 1
        else:
            cli.main()
        return json.loads(capsys.readouterr().out)

    return invoke


def job(root, name, after=(), condition="id > 0"):
    path = root / f"{name}.yaml"
    path.write_text(f"""name: Job {name}
after: {list(after)}
collect:
  source: input.csv
transform:
  valid:
    from: source
    filter: {condition}
serve:
  reports.{name}:
    from: valid
    mode: overwrite
    check:
      min_rows: 1
""")
    (root / "input.csv").write_text("id\n1\n")
    return path


def test_fan_in(tmp_path, call):
    a = job(tmp_path, "a")
    assert call("apply", a) == "created"
    assert call("apply", a) == "unchanged"
    for k in ("b", "c"):
        call("apply", job(tmp_path, k, ["a"]))
    call("apply", job(tmp_path, "d", ["b", "c"]))
    assert set(call("run", "a")["downstream"]) == {"b", "c", "d"}
    assert len(call("logs", "d")) == 1
    assert "downstream" not in call("run", "a", "--only")
    assert "downstream" not in call("run", "b")
    assert "depends" in call("delete", "a", fail=True)["error"]
    call("delete", "d")
    assert storage.catalog(tmp_path).table_exists("reports.d")
    call("apply", job(tmp_path, "x", ["missing"]), fail=True)
    call("apply", job(tmp_path, "a", ["b"]), fail=True)
    assert call("list")[0]["changed"]
    a.write_text("invalid")
    call("apply", a, fail=True)
    result = call("run", "a")
    detail = call("logs", "a", result["run_id"])
    assert detail["steps"]["valid"]["rows"] == 1
    assert "preview" not in str(detail)
    assert server.request(a, "past", {"run_id": result["run_id"]}) == detail


def test_failure(tmp_path, call):
    call("apply", job(tmp_path, "a", condition="id > 1"))
    call("apply", job(tmp_path, "b", ["a"]))
    call("run", "a", fail=True)
    assert not call("logs", "b")
    assert call("logs", "a")[0]["status"] == "failed"


def test_shared_catalog(tmp_path, call):
    folder = tmp_path / "src"
    folder.mkdir()
    for name in ("daily_orders.csv", "customers.csv", "raw.yaml", "summaries.yaml"):
        copy(Path(__file__).parents[1] / "examples" / name, folder)
    for name in ("raw", "summaries"):
        call("apply", folder / f"{name}.yaml")
    call("run", "raw")
    assert storage.catalog(tmp_path).table_exists("reports.by_grade")
    assert not (folder / ".icebrewer").exists()
    assert (
        server.request(folder / "raw.yaml", "open", {}, tmp_path)["results"]["orders"][
            "rows"
        ]
        == 6
    )


@pytest.mark.parametrize("lang,target", [("en", "a"), ("ko", "a.yaml")])
def test_concurrent_kill(tmp_path, call, lang, target):
    import select

    from icebrewer.i18n import strings

    call("apply", job(tmp_path, "a"))
    code = """import sys,time
from pathlib import Path
from icebrewer import jobs,engine
def pause(*a,**kw):
    print("ready",flush=True)
    time.sleep(60)
engine.execute=pause
jobs.run(Path(sys.argv[1]),'a')
"""
    p = subprocess.Popen(
        [sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert p.stdout.readline().strip() == "ready"
        waiter = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "from icebrewer.cli import main; main()",
                "--root",
                str(tmp_path),
                "run",
                str(tmp_path / target) if target.endswith(".yaml") else target,
                "--lang",
                lang,
                "--json",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert select.select([waiter.stderr], [], [], 10)[0]
        assert waiter.stderr.readline().strip() == strings(lang)["waitForRun"].format(
            job="a"
        )
        assert waiter.poll() is None
    finally:
        p.kill()
        p.wait()
    out, err = waiter.communicate(timeout=15)
    assert not err and waiter.returncode == 0 and json.loads(out)["run_id"]
    assert [r["status"] for r in jobs.logs(tmp_path, "a")] == ["success", "failed"]
    call("run", "a")


def editor_run(path, **options):
    opened = server.request(path, "open", {})
    return server.request(path, "run", dict(opened, unchanged=True, **options))


def test_failed_edit_keeps_timer_version(tmp_path, call):
    from icebrewer.state import Changed

    path = job(tmp_path, "a")
    original = path.read_text()
    call("apply", path)
    stale = server.request(path, "open", {})
    edit = server.request(path, "open", {})
    edit["steps"]["valid"]["condition"] = "id > 8"
    failed = server.request(path, "run", edit)
    assert failed["error"] and "id > 8" in path.read_text()
    assert jobs.lookup(tmp_path, "a")["version"] == original
    assert call("list")[0]["changed"]
    assert failed["revision"] == server.request(path, "revision", {})["revision"]
    assert server.request(path, "progress", {})["same_version"]
    assert "counts_version" not in server.request(path, "open", {})
    with pytest.raises(Changed):
        server.request(path, "save", stale)

    # File retries do not register anything. Timers run the applied version.
    run_id = failed["runs"][0]["run_id"]
    call("run", path, "--run-id", run_id, fail=True)
    assert call("run", "a")["steps"]["valid"]["rows"] == 1
    assert call("list")[0]["changed"]
    assert not server.request(path, "progress", {})["same_version"]
    assert server.request(path, "open", {})["counts_version"] == "earlier"
    server.request(path, "save", dict(failed, unchanged=True))
    assert jobs.lookup(tmp_path, "a")["version"] == path.read_text()
    assert not call("list")[0]["changed"]


def test_first_editor_failure(tmp_path, call):
    path = job(tmp_path, "first", condition="id > 9")
    result = editor_run(path)
    assert result["error"]
    (row,) = call("list")
    assert row["id"] == "first" and row["last"]["status"] == "failed"
    assert call("logs", "first")[0]["run_id"] == result["runs"][0]["run_id"]
    path.write_text(path.read_text().replace("id > 9", "id > 0"))
    assert call("apply", path) == "updated"


def test_editor_promotes_after_chain(tmp_path, call):
    parent = job(tmp_path, "a")
    original = parent.read_text()
    call("apply", parent)
    call("apply", job(tmp_path, "b", ["a"], "id > 1"))
    parent.write_text(original.replace("Job a", "New parent"))
    assert editor_run(parent)["error"]
    a, b = call("list")
    assert a["changed"] and a["name"] == "Job a"
    assert a["last"]["status"] == "success" and b["last"]["status"] == "failed"
    assert a["last"]["run_id"] == b["last"]["run_id"]
    (tmp_path / "input.csv").write_text("id\n2\n")
    assert "error" not in editor_run(parent)
    assert jobs.lookup(tmp_path, "a")["version"] == parent.read_text()


def test_editor_partial_publication_and_retry(tmp_path, call, monkeypatch):
    path = job(tmp_path, "a")
    original = path.read_text()
    call("apply", path)
    path.write_text(original + "  reports.other: {from: valid, mode: append}\n")
    publish = storage.publish

    targets = []

    def fail_second(table, *args, **kwargs):
        targets.append(table.name())
        if len(targets) == 2:
            raise ValueError("Second target failed")
        return publish(table, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage, "publish", fail_second)
        failed = editor_run(path)
    assert "Second target failed" in failed["error"]
    assert jobs.lookup(tmp_path, "a")["version"] == original
    cat = storage.catalog(tmp_path)
    first = cat.load_table(targets[0]).current_snapshot()
    assert first
    call("run", path, "--run-id", failed["runs"][0]["run_id"])
    assert cat.load_table(targets[0]).current_snapshot() == first
    assert cat.load_table(targets[1]).scan().count() == 1
    assert call("list")[0]["changed"]


def test_transform_only_promotes_on_success(tmp_path):
    path = job(tmp_path, "a")
    original = path.read_text().replace(
        "source: input.csv", "source: {path: input.csv, save_raw: raw.src}"
    )
    path.write_text(original)
    assert "error" not in editor_run(path)
    (tmp_path / "input.csv").unlink()
    path.write_text(original.replace("id > 0", "id > 9"))
    assert editor_run(path, transform_only=True)["error"]
    assert jobs.lookup(tmp_path, "a")["version"] == original
    path.write_text(original.replace("id > 0", "id = 1"))
    assert "error" not in editor_run(path, transform_only=True)
    assert jobs.lookup(tmp_path, "a")["version"] == path.read_text()


def test_interrupted_edit_never_applies(tmp_path, call):
    path = job(tmp_path, "a")
    original = path.read_text()
    call("apply", path)
    path.write_text(original.replace("Job a", "Edited"))
    code = """import sys,time
from pathlib import Path
from icebrewer import engine,server
def pause(*a,**kw):
    print("ready",flush=True)
    time.sleep(60)
engine.execute=pause
p=Path(sys.argv[1])
server.request(p,"run",dict(server.request(p,"open",{}),unchanged=True))
"""
    p = subprocess.Popen(
        [sys.executable, "-c", code, str(path)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert p.stdout.readline().strip() == "ready"
        assert jobs.lookup(tmp_path, "a")["version"] == original
        assert call("list")[0]["last"]["status"] == "running"
        assert "already running" in call("apply", path, fail=True)["error"]
    finally:
        p.kill()
        p.wait()
    (row,) = call("list")
    assert row["changed"] and row["last"]["status"] == "failed"
    assert jobs.lookup(tmp_path, "a")["version"] == original
    assert call("run", "a")["steps"]["valid"]["rows"] == 1
