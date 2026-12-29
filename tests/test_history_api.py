"""The change history through the server, the editor's save and the command."""

import json
import os
import shutil
import subprocess
import sys
import time
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from history_fake import JOB, git, isolate, project, records
from icebrewer import job_history as history, jobs
from icebrewer.cli import main
from icebrewer.server import request


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")


@pytest.fixture
def root(tmp_path):
    folder = project(tmp_path / "shop")
    (folder / "orders.csv").write_text(
        "region,amount,status\nnorth,3,paid\nsouth,4,sent\n"
    )
    return folder


def recorded(root, count, job="daily"):
    """A save does not wait for its record, so the test does."""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        history.flush(root)
        found = records(root, job) if (root / ".git").exists() else []
        if len(found) == count:
            return found
        time.sleep(0.05)
    raise AssertionError(f"Expected {count} records")


def save(file, change=None):
    steps = request(file, "open", {})["steps"]
    if change:
        steps["paid"]["condition"] = change
    body = {"steps": steps, **request(file, "revision", {})}
    return request(file, "save", body)


def test_a_save_of_the_editor_is_recorded(root):
    file = root / "daily.yaml"
    save(file, "status = 'paid'")
    recorded(root, 1)
    save(file, "status = 'sent'")
    newest, first = recorded(root, 2)
    assert newest["changed"][0]["id"] == "paid"
    ask = lambda name, **body: request(file, "changes_" + name, body)
    assert ask("status")["mode"] == "auto"
    assert ask("list", job="daily")["total"] == 2
    assert "status = 'paid'" in ask("read", job="daily", record=first["id"])["yaml"]
    found = ask("compare", job="daily", after=newest["id"])
    assert found["before"] == first["id"] and found["counts"]["changed"] == 1
    preview = ask("restore_preview", ids=["daily"], record=first["id"])
    done = ask("restore", job="daily", record=first["id"], expect=preview["expect"])
    assert done["restored"] == ["daily"]
    assert request(file, "open", {})["steps"]["paid"]["condition"] == "status = 'paid'"
    assert jobs.lookup(root, "daily")["version"] == file.read_text()
    assert ask("settings", mode="manual")["mode"] == "manual"
    save(file, "status = 'sent'")
    assert ask("status")["unrecorded"] == ["daily"]
    assert ask("record", title="mine")["recorded"] == ["daily"]


def test_a_save_works_where_the_history_cannot(root, monkeypatch):
    from icebrewer import git_run

    def broken(*args, **options):
        raise git_run.GitError("timeout")

    monkeypatch.setattr(history, "find", broken)
    result = save(root / "daily.yaml", "status = 'sent'")
    assert "error" not in result
    assert "status = 'sent'" in (root / "daily.yaml").read_text()
    history.flush(root)
    assert history.status(root)["pending"] == 1


def command(root, monkeypatch, capsys, *args, status=0):
    monkeypatch.setattr(
        "sys.argv", ["icebrewer", "changes", "--root", str(root), *args]
    )
    if status:
        with pytest.raises(SystemExit) as stopped:
            main()
        assert stopped.value.code == status
    else:
        main()
    return capsys.readouterr()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_command(root, tmp_path, monkeypatch, capsys, lang):
    def run(*args, status=0):
        return command(root, monkeypatch, capsys, *args, "--lang", lang, status=status)

    monkeypatch.setattr(
        "sys.argv", ["icebrewer", "apply", "--root", str(root), str(root / "daily.yaml")]
    )
    main()
    capsys.readouterr()
    first = recorded(root, 1)[0]["id"]
    (root / "daily.yaml").write_text(JOB.replace("'paid'", "'sent'"))
    assert "daily" in run("status").out
    assert run("record", "--title", "Sent only").out
    assert "Sent only" in run("list", "daily").out
    assert "'paid'" in run("show", "daily", first).out
    assert "+    filter: status = 'sent'" in run("compare", "daily", first).out
    run("restore", first, "daily", status=3)
    assert "'sent'" in (root / "daily.yaml").read_text()
    run("restore", first, "daily", "--yes")
    assert (root / "daily.yaml").read_text() == JOB
    git(tmp_path, "init", "--quiet", "--bare", "hub.git")
    run("remote", str(tmp_path / "hub.git"))
    run("check")
    run("send", status=3)
    assert not git(tmp_path / "hub.git", "branch", "--list")
    run("send", "--yes")
    assert git(tmp_path / "hub.git", "branch", "--list")
    run("receive")
    run("mode", "off")
    found = json.loads(run("status", "--json").out)
    assert found["mode"] == "off" and found["remote"] == str(tmp_path / "hub.git")
    run("remote", "none")
    assert history.status(root)["remote"] is None
    failed = run("show", "daily", "0" * 40, status=1)
    assert ("no such record" if lang == "en" else "항목이 없어요") in failed.err
    run("list", status=2)
    run("receive", "--choose", "x", status=2)


def test_a_conflict_at_the_command(root, tmp_path, monkeypatch, capsys):
    run = lambda *args, **options: command(root, monkeypatch, capsys, *args, **options)
    git(tmp_path, "init", "--quiet", "--bare", "hub.git")
    other = project(tmp_path / "other", text=JOB.replace("'paid'", "'done'"))
    for folder in (other, root):
        history.record(folder)
    command(other, monkeypatch, capsys, "remote", str(tmp_path / "hub.git"))
    command(other, monkeypatch, capsys, "check")
    command(other, monkeypatch, capsys, "send", "--yes")
    run("remote", str(tmp_path / "hub.git"))
    run("check")
    said = run("receive", "--yes", status=3).out
    assert "daily.yaml:transform.paid" in said
    run("receive", "--yes", "--choose", "daily.yaml:transform.paid=theirs")
    assert "'done'" in (root / "daily.yaml").read_text()


def test_over_http(root):
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from icebrewer.entry import main; sys.exit(main())",
            "ui",
            "--root",
            str(root),
            "--port",
            "0",
        ],
        stdout=subprocess.PIPE,
        text=True,
        env=dict(os.environ, PYTHONPATH=str(Path(__file__).parents[1])),
    )
    try:
        address = process.stdout.readline().strip()
        host = urlsplit(address).netloc

        def post(path, body, lang="en"):
            client = HTTPConnection(host, timeout=60)
            client.request(
                "POST",
                "/" + path,
                json.dumps(body),
                {
                    "Origin": "http://" + host,
                    "Content-Type": "application/json",
                    "Cookie": "lang=" + lang,
                },
            )
            return json.loads(client.getresponse().read())

        assert post("changes_status", {})["unrecorded"] == ["daily"]
        done = post("changes_record", {"title": "first"})
        job = done["recorded"][0]
        assert post("changes_list", {"job": job})["records"][0]["title"] == "first"
        read = post("changes_read", {"job": job, "record": done["record"]})
        assert read["steps"]["paid"]["type"] == "filter"
        # Only a repository can be connected; a plain folder is refused.
        subprocess.run(["git", "init", "-q", "--bare", root.parent / "x"], check=True)
        assert post("changes_remote", {"address": str(root.parent / "x")})["remote"]
        shutil.rmtree(root.parent / "x")  # Taken away after it was connected.
        assert "cannot be reached" in post("changes_check", {})["error"]
        assert "연결할 수 없어요" in post("changes_check", {}, "ko")["error"]
    finally:
        process.terminate()
        process.wait(30)
