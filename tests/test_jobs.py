import json
import shlex
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from shutil import copy

import pytest

from icebrewer import budget, cli, i18n, jobs, server, storage, turns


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


@pytest.mark.parametrize("stem", ["매출", "my job", "daily.v2", "1st"])
def test_apply_and_run_take_any_file_name(tmp_path, call, stem):
    path = job(tmp_path, "a").rename(tmp_path / f"{stem}.yaml")
    other = tmp_path / f"{stem} 2.yaml"
    other.write_text(path.read_text().replace("reports.a", "reports.b"))
    assert call("apply", path) == "created"
    assert call("apply", other) == "created"
    assert call("apply", path) == "unchanged"
    ids = {item["id"] for item in call("list")}
    assert len(ids) == 2
    for item in ids:
        assert call("run", item)


def test_apply_keeps_the_id_a_file_was_given(tmp_path, call):
    path = job(tmp_path, "a").rename(tmp_path / "매출.yaml")
    assert call("apply", path, "--name", "sales") == "created"
    assert call("apply", path) == "unchanged"
    assert [item["id"] for item in call("list")] == ["sales"]


def test_logs_of_a_job_or_run_which_does_not_exist(tmp_path, call):
    path = job(tmp_path, "a")
    (tmp_path / ".icebrewer").mkdir()  # A project, so that logs reads it.
    assert call("logs", "nothing", fail=True) == {"error": "Unknown job nothing"}
    call("apply", path)
    assert call("logs", "a") == []
    assert call("logs", "a", "abc", fail=True) == {"error": "Unknown run abc for a"}
    call("run", "a")
    assert call("logs", "a", "abc", fail=True) == {"error": "Unknown run abc for a"}
    # A file which ran without registration has a history too.
    call("run", job(tmp_path, "b"))
    assert len(call("logs", "b")) == 1


@pytest.mark.parametrize("command", ["verify", "run", "lineage"])
def test_an_extension_in_capitals_is_a_file(tmp_path, call, command):
    path = job(tmp_path, "a").rename(tmp_path / "a.YAML")
    assert call(command, path)


@pytest.mark.parametrize("saved", ["999999GB", "lots"])
def test_a_saved_memory_limit_is_checked_before_a_run(tmp_path, call, saved):
    path = job(tmp_path, "a")
    call("apply", path)
    (tmp_path / ".icebrewer" / "memory.txt").write_text(saved)
    for command in ("run", "verify"):
        assert ".icebrewer/memory.txt" in call(command, path, fail=True)["error"]
    assert call("logs", "a") == []
    assert call("run", path, "--memory", "auto")


def test_a_keep_limit_which_is_no_number_is_said(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ICEBREWER_KEEP_BYTES", "4GB")
    path = job(tmp_path, "a")
    argv = ["icebrewer", "--root", str(tmp_path), "run", str(path), "--json"]
    monkeypatch.setattr(sys, "argv", argv)
    cli.main()
    out, err = capsys.readouterr()
    assert "ICEBREWER_KEEP_BYTES" in err and json.loads(out)["steps"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_apply_says_that_it_took_the_id_of_another_file(
    tmp_path, monkeypatch, capsys, lang
):
    paths = []
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        paths.append(job(tmp_path / folder, "daily"))

    def apply(path, *flags):
        argv = ["icebrewer", "--lang", lang, "--root", str(tmp_path), "apply"]
        monkeypatch.setattr(sys, "argv", [*argv, str(path), *flags])
        cli.main()
        return capsys.readouterr()

    first, second = paths
    assert not apply(first).err
    done = apply(second)
    assert done.out == i18n.strings(lang)["updated"] + "\n"
    words = i18n.strings(lang)["jobReplaced"]
    said = words.format(job="daily", path=first.resolve())
    assert done.err == f"{i18n.strings(lang)['warning']}: {said}\n"
    # A change of the same file says nothing.
    second.write_text(second.read_text() + "\n")
    assert not apply(second).err
    done = apply(first, "--json")
    assert json.loads(done.out) == "updated"
    said = words.format(job="daily", path=second.resolve())
    assert done.err == f"{i18n.strings(lang)['warning']}: {said}\n"
    # Neither does a registration whose file is gone, as after a move.
    first.unlink()
    done = apply(second, "--json")
    assert not done.err and json.loads(done.out) == "updated"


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
    assert [r["status"] for r in call("logs", "b")] == ["not_run"]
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


def test_other_jobs_run_while_a_job_is_validated(tmp_path, call, monkeypatch):
    # With room for both. What is validated has a place in the line, too.
    (tmp_path / "line").mkdir(mode=0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(tmp_path / "line"))
    monkeypatch.setattr(turns, "spare", lambda: 64 << 30)
    budget.choose("custom", 4 << 30, 2)
    call("apply", job(tmp_path, "a"))
    execute = jobs.engine.execute

    def validate(*args, **options):
        monkeypatch.setattr(jobs.engine, "execute", execute)
        assert jobs.run(tmp_path, "a")["status"] == "success"
        return execute(*args, **options)

    path = job(tmp_path, "b")
    monkeypatch.setattr(jobs.engine, "execute", validate)
    assert call("apply", path) == "created"


def test_a_job_deleted_while_another_is_validated(tmp_path, call, monkeypatch):
    call("apply", job(tmp_path, "a"))
    execute = jobs.engine.execute

    def validate(*args, **options):
        jobs.delete(tmp_path, "a")
        return execute(*args, **options)

    path = job(tmp_path, "b", after=["a"])
    monkeypatch.setattr(jobs.engine, "execute", validate)
    assert call("apply", path, fail=True)["error"] == (
        "Unknown job a in after. Apply the file of a first"
    )
    assert call("list") == []


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_later_job_which_failed_is_named(tmp_path, call, monkeypatch, lang, capsys):
    call("apply", job(tmp_path, "a"))
    call("apply", job(tmp_path, "b", after=["a"]))
    later = job(tmp_path, "b", after=["a"], condition="id > 9")
    call("apply", later)
    report = call("run", "a", fail=True)
    assert report["downstream_failed"] == "b"
    monkeypatch.setattr(
        sys, "argv", ["icebrewer", "--root", str(tmp_path), "run", "a", "--lang", lang]
    )
    with pytest.raises(SystemExit):
        cli.main()
    said = i18n.strings(lang)["failedAfter"].format(job="b", target="a")
    assert said in capsys.readouterr().err.splitlines()
    assert "downstream_failed" not in call("run", "b", fail=True)


def test_resume_of_a_run_id_which_was_never_used(tmp_path, call):
    path = job(tmp_path, "a", condition="id > 9")
    call("apply", path)
    for run in ("first", "second"):
        call("run", "a", "--run-id", run, fail=True)
    for run, said in (("first", "newer_run"), ("frist", "Unknown run frist for a")):
        report = call("run", "a", "--resume", "--run-id", run, fail=True)
        assert report["error"] == said


@pytest.mark.parametrize(
    "command",
    [
        ("run", "a.yaml"),
        ("apply", "a.yaml"),
        ("verify", "a.yaml"),
        ("lineage", "a.yaml"),
        ("verify", "b.yaml", "--against", "a.yaml"),
    ],
)
def test_a_job_file_which_is_not_utf8(tmp_path, call, command):
    path = job(tmp_path, "a")
    job(tmp_path, "b")
    call("apply", path)
    path.write_bytes(path.read_bytes() + "# 매출\n".encode("cp949"))
    command = [tmp_path / x if x.endswith(".yaml") else x for x in command]
    said = i18n.raised("en")["fileNotUtf8"].format(file="a.yaml")
    assert call(*command, fail=True)["error"] == said
    assert [(j["id"], j["changed"]) for j in call("list")] == [("a", True)]
    shown = server.overview.listing(tmp_path)
    assert [(j["id"], j["changed"]) for j in shown] == [("a", True)]


def test_the_jobs_a_failure_left_out_are_named(tmp_path, call, capsys, monkeypatch):
    for name, after in (("a", []), ("b", ["a"]), ("c", ["a"]), ("d", ["b", "c"])):
        call("apply", job(tmp_path, name, after=after))
    for name in "ac":
        path = tmp_path / f"{name}.yaml"
        path.write_text("run_date: {days_ago: 1}\n" + path.read_text())
        call("apply", path)
    call("apply", job(tmp_path, "b", after=["a"], condition="id > 9"))
    report = call("run", "a", "--date", "2026-01-02", fail=True)
    # c does not need b, so it ran. d needs both.
    assert report["not_run"] == ["d"]
    root = f"icebrewer --root {shlex.quote(str(tmp_path))} run"
    assert report["not_run_commands"] == [f"{root} d"]
    monkeypatch.setattr(sys, "argv", ["icebrewer", "--root", str(tmp_path), "run", "a"])
    with pytest.raises(SystemExit):
        cli.main()
    said = i18n.strings("en")["notRun"].format(jobs="d")
    assert said in capsys.readouterr().err.splitlines()
    shown = editor_run(tmp_path / "a.yaml")
    assert shown["not_run"]["jobs"] == ["d"]
    # Only what a resume of the failed job does not reach needs another run.
    report = call("run", "b", fail=True)
    assert "not_run" not in report
    assert "not_run" not in call("run", "a", "--only", "--resume", fail=True)


def test_resume_of_the_first_job_covers_all_that_follow(tmp_path, call):
    call("apply", job(tmp_path, "a", condition="id > 9"))
    call("apply", job(tmp_path, "b", after=["a"]))
    report = call("run", "a", fail=True)
    assert report["not_run"] == ["b"] and report["not_run_commands"] == []


def test_resume_cannot_turn_into_a_transform_only_run(tmp_path, call):
    path = job(tmp_path, "a", condition="id > 9")
    path.write_text(path.read_text().replace("input.csv", "{path: input.csv, save_raw: raw.a}"))
    call("apply", path)
    call("run", "a", fail=True)
    report = call("run", "a", "--resume", "--transform-only", fail=True)
    assert report["error"] == i18n.raised("en")["resumeReadsSources"]
    # A transform-only run may be resumed with the flag or without it.
    call("run", "a", "--transform-only", fail=True)
    for flags in (["--transform-only"], []):
        report = call("run", "a", "--resume", *flags, fail=True)
        assert report["error"] != i18n.raised("en")["resumeReadsSources"]


def test_logs_lets_runs_write_after_it_closes_a_killed_run(
    tmp_path, call, monkeypatch
):
    call("apply", job(tmp_path, "a", condition="id > 9"))
    call("run", "a", fail=True)
    store = tmp_path / ".icebrewer" / "jobs.db"
    with closing(sqlite3.connect(store)) as db, db:
        db.execute("UPDATE runs SET status='running'")
    reason = jobs.recovery.reason
    wrote = []

    def hashing(*args, **options):
        with closing(sqlite3.connect(store, timeout=0)) as db, db:
            db.execute("UPDATE jobs SET version=version")
        wrote.append(True)
        return reason(*args, **options)

    monkeypatch.setattr(jobs.recovery, "reason", hashing)
    assert jobs.logs(tmp_path, "a")[0]["status"] == "failed"
    assert wrote


def test_the_owner_marker_reaches_the_disk_before_it_is_published(
    tmp_path, monkeypatch
):
    done = []
    sync, link = jobs.os.fsync, Path.hardlink_to
    monkeypatch.setattr(jobs.os, "fsync", lambda fd: done.append("sync") or sync(fd))
    monkeypatch.setattr(
        Path, "hardlink_to", lambda *args: done.append("link") or link(*args)
    )
    with jobs.lock(tmp_path, "a"):
        assert done == ["sync", "link"]


@pytest.mark.parametrize("target", ["a", "a.yaml"])
def test_a_saved_memory_limit_still_reports_the_failure(
    tmp_path, call, monkeypatch, target
):
    path = job(tmp_path, "a")
    path.write_text(path.read_text() + "notify: {on: [failure], to: team}\n")
    call("apply", path)
    sent = []
    monkeypatch.setattr(jobs.notify, "deliver", lambda to, said: sent.append(said))
    (tmp_path / ".icebrewer" / "memory.txt").write_text("999999GB\n")
    target = tmp_path / target if target.endswith(".yaml") else target
    assert "memory.txt" in call("run", target, fail=True)["error"]
    assert [(s["job"], s["result"], s["reason"]) for s in sent] == [
        ("a", "failure", "Job failed")
    ]
    # A limit which a person has just typed is answered on the screen.
    call("run", target, "--memory", "999999GB", fail=True)
    monkeypatch.setenv("ICEBREWER_MEMORY", "999999GB")
    call("run", target, fail=True)
    assert len(sent) == 1


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_logs_in_words_says_that_a_publication_is_not_confirmed(
    tmp_path, call, monkeypatch, capsys, lang
):
    call("apply", job(tmp_path, "a"))

    def lost(*args, **options):
        raise OSError("connection lost")

    monkeypatch.setattr(storage, "publish", lost)
    monkeypatch.setattr(jobs.recovery, "reconcile", lost)
    report = call("run", "a", fail=True)
    assert report["needs_reconciliation"] == ["reports.a"]
    said = i18n.strings(lang)["unconfirmed"].format(tables="reports.a")
    for more in ([], [report["run_id"]]):
        argv = ["icebrewer", "--root", str(tmp_path), "logs", "a", *more]
        monkeypatch.setattr(sys, "argv", [*argv, "--lang", lang])
        cli.main()
        assert said in capsys.readouterr().out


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
    time.sleep(600)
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
        assert select.select([waiter.stderr], [], [], 90)[0]
        t = strings(lang)
        said = t["linePlace"].format(place=1) + " · " + t["lineSame"]
        assert waiter.stderr.readline().strip() == said
        assert waiter.poll() is None
    finally:
        p.kill()
        p.wait()
    out, err = waiter.communicate(timeout=90)
    assert err.strip() == t["lineStarted"]
    assert waiter.returncode == 0 and json.loads(out)["run_id"]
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
    time.sleep(600)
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
