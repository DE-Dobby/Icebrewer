"""Records of jobs in Git, with real temporary repositories."""

import json
import os
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path

import pytest

from history_fake import (
    JOB,
    changed,
    git,
    isolate,
    project,
    recorded_files,
    records,
    registry,
    save,
)
from icebrewer import git_run, job_history as history, jobs
from icebrewer.state import job_id

SENT = changed(JOB)
BRANCH = history.BRANCH


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)


@pytest.fixture
def root(tmp_path):
    return project(tmp_path / "shop")


def shared(folder):
    """A project inside a repository of the user's, with work of their own."""
    project(folder)
    git(folder, "init", "--quiet", "-b", "main")
    (folder / "notes.txt").write_text("first\n")
    git(folder, "add", "notes.txt")
    git(folder, "commit", "--quiet", "-m", "mine")
    (folder / "notes.txt").write_text("staged\n")
    git(folder, "add", "notes.txt")
    (folder / "notes.txt").write_text("not staged\n")
    return folder


def state(folder):
    """What the user would notice if it changed."""
    return (
        git(folder, "rev-parse", "HEAD"),
        git(folder, "symbolic-ref", "--quiet", "HEAD", check=False),
        git(folder, "ls-files", "-s"),
        (folder / ".git" / "config").read_text(),
        (folder / "notes.txt").read_text(),
    )


def test_saves_become_records(root):
    save(root)
    save(root, SENT)
    save(root, SENT)  # Nothing differs: no record.
    newest, first = records(root)
    assert first["first"] and first["kind"] == "save"
    assert first["counts"]["added"] == 4
    assert not newest["first"] and newest["counts"]["changed"] == 1
    step = newest["changed"][0]
    assert step["id"] == "paid"
    assert step["settings"] == [
        dict(setting="condition", before="status = 'paid'", after="status = 'sent'")
    ]
    assert history.read(root, "daily", first["id"])["yaml"] == JOB
    assert history.read(root, "daily", newest["id"])["steps"]["paid"]["condition"]
    # Plain Git shows the same, and finds nothing left over in what it tracks.
    assert git(root, "log", "--format=%s").splitlines() == [
        "Save daily",
        "First record of daily",
    ]
    assert git(root, "status", "--porcelain").splitlines() == ["?? orders.csv"]
    assert (root / ".gitignore").read_text() == ".icebrewer/\n"


def test_history_is_shown_per_job(root):
    save(root)
    save(root, JOB.replace("Daily", "Weekly"), "weekly.yaml", "weekly")
    save(root, SENT)
    assert len(records(root, "daily")) == 2
    assert len(records(root, "weekly")) == 1
    assert records(root, "other") == []


def test_no_git(root, monkeypatch):
    monkeypatch.setattr(git_run, "available", lambda: False)
    save(root, SENT)
    found = history.status(root)
    assert not found["available"] and found["mode"] == "off"
    assert not (root / ".git").exists() and not (root / ".icebrewer").exists()
    with pytest.raises(ValueError, match="not installed"):
        history.listing(root, "daily")


def test_no_user_name(root, tmp_path):
    save(root)
    assert records(root)[0]["author"] == "Icebrewer"
    assert "[user]" not in (root / ".git" / "config").read_text()
    assert not (tmp_path / "home" / "gitconfig").exists()


def test_user_name_is_used(root, tmp_path):
    (tmp_path / "home" / "gitconfig").write_text(
        "[user]\n\tname = 김 하늘\n\temail = sky@localhost\n", encoding="utf-8"
    )
    save(root)
    assert records(root)[0]["author"] == "김 하늘"


def test_a_repository_of_the_user_waits_to_be_asked(tmp_path):
    root = shared(tmp_path / "mine")
    before = state(root)
    save(root, SENT)
    found = history.status(root)
    assert found["ask"] and found["mode"] == "manual"
    assert found["repository"] == "shared"
    assert not git(root, "branch", "--list", BRANCH)
    assert records(root) == []
    assert state(root) == before


def test_records_beside_the_work_of_the_user(tmp_path):
    root = shared(tmp_path / "mine")
    marker = tmp_path / "hook-ran"
    for name in ("pre-commit", "post-commit", "reference-transaction", "pre-push"):
        hook = root / ".git" / "hooks" / name
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        hook.chmod(0o755)
    before = state(root)
    marker.unlink(missing_ok=True)  # What the commands of the test itself ran.
    history.configure(root, "auto")
    save(root, SENT)
    assert not marker.exists()
    assert state(root) == before
    # The file as it was, and as it was saved.
    assert [r["kind"] for r in records(root)] == ["save", "start"]
    paths, _ = recorded_files(root, BRANCH)
    assert paths == {"daily.yaml"}
    assert not (root / ".gitignore").exists()
    assert git(root, "rev-list", "--count", "main") == "1"


@pytest.mark.parametrize("trouble", ["detached", "merge", "rebase", "locked"])
@pytest.mark.parametrize("kind", ["own", "shared"])
def test_records_while_git_is_busy(tmp_path, trouble, kind):
    root = tmp_path / "busy"
    if kind == "shared":
        shared(root)
        history.configure(root, "auto")
    else:
        project(root)
        save(root)
    head = git(root, "rev-parse", "HEAD")
    if trouble == "detached":
        git(root, "checkout", "--quiet", "--detach")
    elif trouble == "merge":
        (root / ".git" / "MERGE_HEAD").write_text(head + "\n")
    elif trouble == "rebase":
        (root / ".git" / "rebase-merge").mkdir()
    else:
        (root / ".git" / "index.lock").write_text("")
    index = (root / ".git" / "index").read_bytes()
    save(root, SENT)
    assert records(root)[0]["counts"]["lines_added"]
    assert (root / ".git" / "index").read_bytes() == index
    assert history.status(root)["failure"] is None
    if trouble == "locked":
        assert (root / ".git" / "index.lock").exists()


def test_what_the_user_staged_stays(root):
    save(root)
    (root / "daily.yaml").write_text(changed(JOB, "region", "status"))
    git(root, "add", "daily.yaml")
    staged = git(root, "ls-files", "-s", "daily.yaml")
    (root / "daily.yaml").write_text(JOB)
    save(root, SENT)
    assert git(root, "ls-files", "-s", "daily.yaml") == staged


def test_a_branch_of_the_same_name_is_left_alone(tmp_path):
    root = shared(tmp_path / "mine")
    git(root, "branch", BRANCH)
    before = git(root, "rev-parse", BRANCH)
    history.configure(root, "auto")
    save(root, SENT)
    assert git(root, "rev-parse", BRANCH) == before
    found = history.status(root)
    assert found["failure"]["code"] == "branchTaken" and found["pending"] == 1


def test_history_branch_checked_out_by_the_user(tmp_path):
    root = shared(tmp_path / "mine")
    history.configure(root, "auto")
    save(root)
    git(root, "stash", "--quiet")
    git(root, "checkout", "--quiet", "-f", BRANCH)
    tip = git(root, "rev-parse", BRANCH)
    save(root, SENT)
    assert git(root, "rev-parse", BRANCH) == tip
    assert history.status(root)["failure"]["code"] == "checkedOut"
    git(root, "checkout", "--quiet", "-f", "main")
    assert history.status(root)["pending"] == 0
    assert len(records(root)) == 2


def test_a_project_in_a_folder_of_a_repository(tmp_path):
    top = tmp_path / "team"
    top.mkdir()
    git(top, "init", "--quiet", "-b", "main")
    root = project(top / "sales pipeline")
    other = project(top / "stock")
    history.configure(root, "auto")
    history.configure(other, "auto")
    save(root)
    save(other)
    branches = git(top, "branch", "--list", BRANCH + "*", "--format=%(refname:short)")
    assert len(branches.split()) == 2
    for folder in (root, other):
        branch = history.status(folder)["branch"]
        assert git(top, "ls-tree", "-r", "--name-only", branch) == "daily.yaml"
        assert len(records(folder)) == 1


def test_a_linked_worktree_has_a_history_of_its_own(tmp_path):
    root = shared(tmp_path / "mine")
    git(root, "add", "daily.yaml")
    git(root, "commit", "--quiet", "-m", "job")
    history.configure(root, "auto")
    save(root)
    tree = tmp_path / "second tree"
    git(root, "worktree", "add", "--quiet", "--detach", str(tree))
    history.configure(tree, "auto")
    save(tree, SENT)
    assert len(records(root)) == 1
    # With what was there before the worktree was made.
    assert len(records(tree)) == len(records(root)) + 1
    assert history.status(tree)["branch"] != history.status(root)["branch"]


def test_a_submodule(tmp_path):
    inner = shared(tmp_path / "inner")
    git(inner, "add", "daily.yaml", "orders.csv")
    git(inner, "commit", "--quiet", "-am", "job")
    outer = tmp_path / "outer"
    outer.mkdir()
    git(outer, "init", "--quiet", "-b", "main")
    git(outer, "submodule", "--quiet", "add", str(inner), "jobs")
    root = outer / "jobs"
    history.configure(root, "auto")
    save(root, SENT)
    assert records(root)[0]["counts"]["lines_added"]
    assert not git(outer, "branch", "--list", BRANCH + "*")
    # And around a submodule, the files of the project alone.
    history.configure(outer, "auto")
    project(outer)
    save(outer)
    assert recorded_files(outer, BRANCH)[0] == {"daily.yaml"}


def test_spaces_and_non_english_names(tmp_path):
    root = tmp_path / "내 프로젝트 2"
    name = "매출 보고.yaml"
    text = JOB.replace(
        "serve:", "  reason:\n    from: totals\n    sql: code/사유 분류.sql\nserve:"
    )
    project(root, name, text)
    job = job_id(root / name)
    (root / "code").mkdir()
    (root / "code" / "사유 분류.sql").write_text("select 1\n", encoding="utf-8")
    save(root, None, name, job)
    (root / "code" / "사유 분류.sql").write_text("select 2\n", encoding="utf-8")
    assert history.status(root)["unrecorded"] == [job]
    save(root, None, name, job)
    newest, first = records(root, job)
    assert newest["changed"][0]["id"] == "reason"
    assert newest["changed"][0]["code"] == ["code/사유 분류.sql"]
    assert history.read(root, job, first["id"])["code"] == {
        "code/사유 분류.sql": "select 1\n"
    }
    # A name which the disk of a Mac gives decomposed is the same file.
    assert unicodedata.is_normalized("NFC", history.read(root, job, first["id"])["path"])


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_a_read_only_folder(root):
    (root / ".icebrewer").mkdir()
    file = root / "daily.yaml"
    file.write_text(SENT)
    root.chmod(0o555)
    try:
        save(root)
        found = history.status(root)
        assert found["failure"]["code"] == "readOnly" and found["pending"] == 1
    finally:
        root.chmod(0o755)
    # Tried again, with what was saved then.
    found = history.status(root)
    assert found["failure"] is None and found["pending"] == 0
    assert history.read(root, "daily", records(root)[0]["id"])["yaml"] == SENT


def test_a_failed_record_is_tried_at_the_next_save(root, monkeypatch):
    real = history.Repository.commit

    def broken(*args, **options):
        raise git_run.GitError("timeout")

    monkeypatch.setattr(history.Repository, "commit", broken)
    save(root)
    assert history.status(root)["failure"]["code"] == "timeout"
    monkeypatch.setattr(history.Repository, "commit", real)
    save(root, SENT)
    assert [history.read(root, "daily", r["id"])["yaml"] for r in records(root)] == [
        SENT,
        JOB,
    ]


def test_a_save_does_not_wait_for_git(root, monkeypatch):
    held = threading.Event()
    monkeypatch.setattr(history, "flush", lambda root: held.wait(30))
    thread = history.saved(root, "daily", root / "daily.yaml")
    assert thread.is_alive()  # It returned while the record still waits.
    held.set()
    thread.join()
    assert history.queued(root)


def test_a_history_which_breaks_does_not_fail_a_save(root, monkeypatch):
    monkeypatch.setattr(history, "enqueue", lambda *a: 1 / 0)
    assert history.saved(root, "daily", root / "daily.yaml") is None


def test_two_saves_at_the_same_moment(root):
    save(root)
    texts = {f"job{n}": JOB.replace("Daily", f"Job {n}") for n in range(6)}
    for job, text in texts.items():
        (root / f"{job}.yaml").write_text(text)
    threads = [
        threading.Thread(
            target=lambda job=job: history.saved(root, job, root / f"{job}.yaml")
        )
        for job in texts
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    history.flush(root)
    for job, text in texts.items():
        assert history.read(root, job, records(root, job)[0]["id"])["yaml"] == text
    assert history.status(root)["pending"] == 0
    git(root, "fsck")


def test_a_file_changed_by_hand(root):
    save(root)
    (root / "daily.yaml").write_text(SENT)
    assert history.listing(root, "daily")["unrecorded"]
    assert history.status(root)["unrecorded"] == ["daily"]
    assert history.compare(root, "daily")["counts"]["changed"] == 1
    save(root, changed(SENT, "sum(amount)", "max(amount)"))
    kinds = [r["kind"] for r in records(root)]
    assert kinds == ["save", "outside", "save"]
    assert history.read(root, "daily", records(root)[1]["id"])["yaml"] == SENT


def test_a_file_changed_by_git_pull(tmp_path):
    origin = tmp_path / "origin"
    project(origin)
    git(origin, "init", "--quiet", "-b", "main")
    git(origin, "add", "-A")
    git(origin, "commit", "--quiet", "-m", "job")
    root = tmp_path / "clone"
    git(tmp_path, "clone", "--quiet", str(origin), str(root))
    history.configure(root, "auto")
    save(root)
    (origin / "daily.yaml").write_text(SENT)
    git(origin, "commit", "--quiet", "-am", "theirs")
    git(root, "pull", "--quiet")
    assert history.status(root)["unrecorded"] == ["daily"]
    assert history.record(root)["recorded"] == ["daily"]
    assert records(root)[0]["changed"][0]["id"] == "paid"


def test_only_when_i_say_so(root):
    history.configure(root, "manual")
    save(root)
    save(root, SENT)
    assert not (root / ".git").exists()
    done = history.record(root, title="Only paid and sent")
    assert done["recorded"] == ["daily"]
    assert records(root)[0]["title"] == "Only paid and sent"
    assert history.record(root) == dict(record=None, recorded=[])
    history.configure(root, "off")
    save(root, JOB)
    assert len(records(root)) == 1
    with pytest.raises(ValueError):
        history.configure(root, "sometimes")


def test_a_title_holds_no_token(root):
    history.configure(root, "manual")
    with pytest.raises(ValueError, match="password or key"):
        history.record(root, title="ghp_abcdefghijklmnopqrstuvwxyz0123")
    assert not (root / ".git").exists()


def test_restore_is_a_new_save(root):
    save(root)
    save(root, SENT)
    first = records(root)[-1]["id"]
    preview = history.restore_preview(root, ["daily"], first)
    assert preview["changes"]["daily"]["changed"][0]["id"] == "paid"
    assert (root / "daily.yaml").read_text() == SENT  # A preview writes nothing.
    history.restore(root, ["daily"], first, preview["expect"])
    assert (root / "daily.yaml").read_text() == JOB
    kinds = [r["kind"] for r in records(root)]
    assert kinds == ["restore", "save", "save"]
    assert git(root, "status", "--porcelain").splitlines() == ["?? orders.csv"]


def test_a_restore_preview_names_the_jobs_as_their_files_do(root):
    save(root)
    save(root, SENT)
    preview = history.restore_preview(root, ["daily"], records(root)[-1]["id"])
    assert preview["names"] == {"daily": "Daily sales"}


def test_restore_keeps_what_was_not_recorded(root):
    history.configure(root, "manual")
    history.record(root)
    first = records(root)[0]["id"]
    (root / "daily.yaml").write_text(SENT)
    history.restore(root, ["daily"], first)
    assert (root / "daily.yaml").read_text() == JOB
    assert history.read(root, "daily", records(root)[1]["id"])["yaml"] == SENT


def test_restore_refuses_a_file_which_changed_after_the_preview(root):
    save(root)
    save(root, SENT)
    first = records(root)[-1]["id"]
    expect = history.restore_preview(root, ["daily"], first)["expect"]
    (root / "daily.yaml").write_text(SENT + "# more\n")
    with pytest.raises(ValueError, match="changed since"):
        history.restore(root, ["daily"], first, expect)
    assert (root / "daily.yaml").read_text() == SENT + "# more\n"


def test_restore_of_a_deleted_file_and_its_code(root):
    text = JOB.replace("sum(amount)", "sum(amount)").replace(
        "serve:", "  extra:\n    from: totals\n    sql: extra.sql\nserve:"
    )
    (root / "extra.sql").write_bytes(b"select 1\r\n")
    save(root, text)
    first = records(root)[0]["id"]
    (root / "daily.yaml").unlink()
    (root / "extra.sql").write_text("select 2\n")
    history.restore(root, ["daily"], first)
    assert (root / "daily.yaml").read_text() == text
    assert (root / "extra.sql").read_bytes() == b"select 1\r\n"


def test_restore_registers_and_names_the_jobs_which_read(root):
    second = JOB.replace("demo.sales", "demo.sales").replace(
        "serve:\n", "serve:\n  demo.by_product:\n    from: totals\n    mode: overwrite\n"
    )
    report = """collect:
  sales:
    table: demo.by_product
serve:
  demo.report:
    from: sales
    mode: overwrite
"""
    save(root)
    first = records(root)[0]["id"]
    save(root, second)
    jobs.apply(root, root / "daily.yaml", "daily", validate=False)
    (root / "report.yaml").write_text(report)
    jobs.apply(root, root / "report.yaml", "report", validate=False)
    preview = history.restore_preview(root, ["daily"], first)
    assert preview["affected"] == [
        dict(job="report", tables=["demo.by_product"], restorable=False)
    ]
    history.restore(root, ["daily"], first, preview["expect"])
    assert jobs.lookup(root, "daily")["version"] == JOB


def test_no_record_of_an_unknown_id(root):
    save(root)
    for wrong in ("0" * 40, "HEAD", "--all", None):
        with pytest.raises(ValueError, match="no such record"):
            history.read(root, "daily", wrong)


@pytest.mark.parametrize(
    "line",
    [
        "    filter: password = 'hunter2'\n",
        "    filter: url = 'postgres://me:pw@db/x'\n",
        "    filter: key = 'ghp_abcdefghijklmnopqrstuvwxyz0123'\n",
        "    filter: key = 'AKIAABCDEFGHIJKLMNOP'\n",
    ],
)
def test_no_secret_gets_into_a_record(root, line):
    save(root)
    save(root, changed(JOB, "    filter: status = 'paid'\n", line))
    assert history.status(root)["refused"] == {"daily": "daily.yaml"}
    assert history.status(root)["pending"] == 0
    with pytest.raises(ValueError, match="password or key"):
        history.record(root)
    assert line.split("= ")[1].strip() not in recorded_files(root)[1]
    save(root, SENT)
    assert history.status(root)["refused"] == {}


@pytest.mark.parametrize(
    "code, secret",
    [
        ('password = "hunter2"\n', True),
        ('conn(api_key="abc123")\n', True),
        ('API_TOKEN: str = "abc123"\n', True),
        ('url = "mysql://me:pw@host/db"\n', True),
        ('password = os.environ["DB_PASSWORD"]\n', False),
        ('token = settings.token\nurl = f"mysql://{user}:{pw}@{host}"\n', False),
    ],
)
def test_secrets_in_code_files(root, code, secret):
    text = JOB.replace(
        "serve:", "  extra:\n    from: totals\n    sql: extra.py\nserve:"
    )
    (root / "extra.py").write_text(code)
    save(root, text)
    assert bool(history.status(root)["refused"]) == secret
    assert (history.status(root)["repository"] == "none") == secret


def test_a_configured_password_in_any_form(root, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "postgres://u:s3cr3t-Value@h/db")
    save(root, changed(JOB, "'paid'", "'s3cr3t-Value'"))
    assert history.status(root)["refused"]


def test_only_the_files_of_icebrewer(root):
    (root / ".env").write_text("TOKEN=abc\n")
    (root / ".pyiceberg.yaml").write_text("catalog: {a: {token: abc}}\n")
    (root / "compose.yaml").write_text("services: {}\n")
    (root / ".icebrewer" / "drafts").mkdir(parents=True)
    (root / ".icebrewer" / "drafts" / "x.json").write_text('{"note": "draft"}')
    registry(
        root,
        shop=dict(
            kind="postgres",
            name="shop",
            host="db.local",
            user="reader",
            database="shop",
            key="keychain-entry",
        ),
        lake=dict(kind="s3", name="lake", bucket="my-lake", user="KEYID123", key="k2"),
    )
    save(root)
    history.record(root)
    paths, contents = recorded_files(root)
    assert paths == {"daily.yaml", ".gitignore", history.SETTINGS_FILE}
    for hidden in ("keychain-entry", "KEYID123", "k2", "draft", "abc"):
        assert hidden not in contents
    settings = json.loads((root / history.SETTINGS_FILE).read_text())
    assert [c["name"] for c in settings["connections"]] == ["lake", "shop"]
    assert "password" not in contents


def test_a_step_cannot_name_a_file_outside_or_hidden(root, tmp_path):
    (tmp_path / "outside.py").write_text("x = 1\n")
    (root / ".icebrewer").mkdir()
    (root / ".icebrewer" / "inner.py").write_text("x = 1\n")
    (root / "link.py").symlink_to(tmp_path / "outside.py")
    for name in ("../outside.py", ".icebrewer/inner.py", "link.py"):
        save(root, JOB.replace("serve:", f"  e:\n    from: totals\n    sql: {name}\nserve:"))
    assert recorded_files(root)[0] == {"daily.yaml", ".gitignore"}


def test_git_is_given_a_time_limit_and_no_shell(tmp_path, monkeypatch):
    tool = tmp_path / "bin" / "git"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\nsleep 30\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tool.parent}{os.pathsep}{os.environ['PATH']}")
    with pytest.raises(git_run.GitError) as failed:
        git_run.run(tmp_path, "status", seconds=0.5)
    assert failed.value.code == "timeout"


def silent_git(tmp_path, monkeypatch, script):
    """A Git which does not answer."""
    tool = tmp_path / "bin" / "git"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\n" + script)
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tool.parent}{os.pathsep}{os.environ['PATH']}")


def test_a_save_returns_while_git_does_not_answer(root, tmp_path, monkeypatch):
    silent_git(tmp_path, monkeypatch, "sleep 30\n")
    monkeypatch.setattr(git_run, "LOCAL", 1)
    real = git_run.run
    monkeypatch.setattr(
        git_run, "run", lambda *a, **k: real(*a, **dict(k, seconds=1))
    )
    start = time.monotonic()
    thread = history.saved(root, "daily", root / "daily.yaml")
    assert time.monotonic() - start < 0.9  # Not even the time limit of Git.
    thread.join(30)
    assert not thread.is_alive()
    found = history.load(root)["failure"]
    assert found["code"] == "timeout" and history.queued(root)


def test_a_program_which_git_leaves_behind_is_not_waited_for(tmp_path, monkeypatch):
    """Such as a credential cache, which holds the output open."""
    leave = (
        f"{sys.executable} -c 'import os, time; os.setsid(); time.sleep(8)' &\n"
        "sleep 30\n"
    )
    silent_git(tmp_path, monkeypatch, leave)
    start = time.monotonic()
    with pytest.raises(git_run.GitError):
        git_run.run(tmp_path, "fetch", seconds=1)
    assert time.monotonic() - start < 6


def test_no_question_is_asked(monkeypatch):
    monkeypatch.setenv("SSH_ASKPASS", "/bin/false")
    env = git_run.environment()
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_ASKPASS"] == ""
    assert env["SSH_ASKPASS_REQUIRE"] == "never"


def test_a_history_which_another_process_holds_is_not_waited_for(root, monkeypatch):
    monkeypatch.setattr(history, "PATIENCE", 0.3)
    with history.locked(root):
        save(root)  # The record gives up, and the save is as it was.
        assert history.status(root)["failure"]["code"] == "busy"
    assert history.status(root)["pending"] == 0
    assert len(records(root)) == 1


def test_an_inherited_git_folder_is_not_used(root, tmp_path, monkeypatch):
    other = tmp_path / "elsewhere"
    other.mkdir()
    subprocess.run(["git", "init", "--quiet", str(other)], check=True)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "index"))
    save(root)
    monkeypatch.delenv("GIT_DIR")
    monkeypatch.delenv("GIT_INDEX_FILE")
    assert (root / ".git").is_dir() and len(records(root)) == 1
    assert git(other, "branch", "--list") == ""


def test_older_records_are_listed_by_an_offset(root):
    for status in ("a", "b", "c", "d"):
        (root / "daily.yaml").write_text(changed(JOB, "paid'", status + "'"))
        history.record(root)
    every = history.listing(root, "daily")["records"]
    page = history.listing(root, "daily", 2, 2)
    assert page["total"] == len(every) == 4
    assert [r["id"] for r in page["records"]] == [r["id"] for r in every[2:]]
    assert history.listing(root, "daily", 2, 4)["records"] == []


@pytest.mark.parametrize("left", ["MERGE_HEAD", "rebase-merge"])
def test_a_merge_under_way_is_told(root, left):
    history.record(root)
    assert history.status(root)["merging"] is False
    (root / ".git" / left).mkdir()
    assert history.status(root)["merging"] is True


def test_a_job_file_with_merge_marks_is_told_and_can_be_restored(root):
    history.record(root)
    both = "<<<<<<< HEAD\n" + JOB + "=======\n" + JOB + ">>>>>>> other\n"
    (root / "daily.yaml").write_text(both)
    assert history.status(root)["marked"] == {"daily.yaml": "daily"}
    found = history.compare(root, "daily")
    assert found["unreadable"] and found["files"][0]["path"] == "daily.yaml"
    record = history.listing(root, "daily")["records"][0]["id"]
    preview = history.restore_preview(root, ["daily"], record)
    history.restore(root, ["daily"], record, preview["expect"])
    assert (root / "daily.yaml").read_text() == JOB
    assert history.status(root)["marked"] == {}


def test_a_file_with_merge_marks_keeps_its_code_files(root):
    (root / "q.sql").write_text("SELECT * FROM orders\n")
    job = JOB.replace("filter: status = 'paid'", "sql: q.sql")
    (root / "daily.yaml").write_text(job)
    history.record(root)
    (root / "daily.yaml").write_text("<<<<<<< HEAD\n" + job + ">>>>>>> other\n")
    paths = [f["path"] for f in history.compare(root, "daily")["files"]]
    assert paths == ["daily.yaml"]


def test_a_job_file_which_leads_outside_is_not_read(root, tmp_path):
    history.record(root)
    other = tmp_path / "private.txt"
    other.write_text("not to be shown\n")
    (root / "daily.yaml").unlink()
    (root / "daily.yaml").symlink_to(other)
    with pytest.raises(ValueError):
        history.compare(root, "daily")


@pytest.mark.parametrize("offset", [None, "x", []])
def test_an_offset_which_is_no_number_is_refused(root, offset):
    history.record(root)
    with pytest.raises(ValueError):
        history.listing(root, "daily", 100, offset)


def test_the_docker_image_can_keep_the_history():
    text = (Path(__file__).parents[1] / "Dockerfile").read_text(encoding="utf-8")
    assert "apt-get install -y --no-install-recommends git " in text
    # A mounted project folder often belongs to another user.
    assert "git config --system --add safe.directory '*'" in text
