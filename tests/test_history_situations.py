"""The history during a rebase, in a worktree which was made again, in a
repository of the user's, and where the record of a restore cannot be made."""

import pytest

from history_fake import JOB, changed, git, isolate, project, records, save
from icebrewer import history_remote as remote, job_history as history


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)


def branched(folder):
    """A project of Icebrewer's own with a branch to merge into "main"."""
    root = project(folder)
    save(root)
    git(root, "checkout", "--quiet", "-b", "side")
    (root / "side.txt").write_text("side\n")
    git(root, "add", "side.txt")
    git(root, "commit", "--quiet", "-m", "side")
    git(root, "checkout", "--quiet", "main")
    return root


def start(root, what):
    if what == "merge":
        git(root, "merge", "--quiet", "--no-ff", "--no-commit", "side")
    elif what == "rebase":
        (root / "main.txt").write_text("main\n")
        git(root, "add", "main.txt")
        git(root, "commit", "--quiet", "-m", "main")
        stop = "sequence.editor=printf 'break\\n' >>"
        git(root, "-c", stop, "rebase", "--quiet", "--interactive", "side")
    elif what == "cherry-pick":  # It stops at a conflict.
        (root / "side.txt").write_text("other\n")
        git(root, "add", "side.txt")
        git(root, "commit", "--quiet", "-m", "other")
        git(root, "cherry-pick", "side", check=False)
    else:
        (root / "main.txt").write_text("main\n")
        git(root, "add", "main.txt")
        git(root, "commit", "--quiet", "-m", "main")
        git(root, "revert", "--no-commit", "main")


@pytest.mark.parametrize("what", ["merge", "rebase", "cherry-pick", "revert"])
def test_saves_wait_while_the_user_is_in_the_middle_of_it(tmp_path, what):
    root = branched(tmp_path / "shop")
    start(root, what)
    held, index = git(root, "rev-parse", "main"), git(root, "ls-files", "-s")
    save(root, changed(JOB))
    found = history.status(root)
    assert found["held"]["detail"] and found["pending"] == 1
    assert found["failure"] is None
    assert git(root, "rev-parse", "main") == held
    assert git(root, "ls-files", "-s") == index
    with pytest.raises(ValueError, match="rebase"):
        history.record(root)
    if what == "rebase":
        git(root, "stash", "push", "--quiet")  # Git goes on where nothing waits.
        git(root, "rebase", "--continue")
        git(root, "stash", "pop", "--quiet")
    else:
        git(root, what, "--abort" if what != "merge" else "--quit")
    assert len(records(root)) == 2  # By the next look, with nothing else done.
    assert git(root, "show", "main:daily.yaml") == changed(JOB).strip()
    assert "held" not in history.status(root)


def test_what_waited_is_recorded_after_an_aborted_merge(tmp_path):
    root = branched(tmp_path / "shop")
    start(root, "merge")
    save(root, changed(JOB))
    git(root, "merge", "--abort")
    assert history.status(root)["pending"] == 0
    assert [r["kind"] for r in records(root)] == ["save", "save"]


def test_committing_the_saved_file_with_the_merge_is_no_change_outside(tmp_path):
    root = branched(tmp_path / "shop")
    start(root, "merge")
    save(root, changed(JOB))
    save(root, changed(JOB, "status = 'paid'", "status = 'new'"))
    git(root, "commit", "--quiet", "--all", "-m", "merged")
    assert [r["kind"] for r in records(root)] == ["save", "save", "save"]
    assert git(root, "status", "--porcelain", "-uno") == ""


@pytest.mark.parametrize("action", ["check", "send", "receive"])
def test_nothing_goes_out_or_comes_in_during_a_merge(tmp_path, action):
    root = branched(tmp_path / "shop")
    git(tmp_path, "init", "--quiet", "--bare", "there.git")
    remote.connect(root, str(tmp_path / "there.git"))
    remote.check(root)
    head = git(root, "rev-parse", "main")
    start(root, "merge")
    save(root, changed(JOB))
    call = getattr(remote, action)
    with pytest.raises(ValueError, match="merge"):
        call(root) if action == "check" else call(root, head)
    assert git(tmp_path / "there.git", "for-each-ref") == ""


def test_a_job_with_conflict_marks_is_not_a_version_of_it(tmp_path):
    root = project(tmp_path / "shop")
    save(root)
    marked = f"<<<<<<< HEAD\n{JOB}=======\n{changed(JOB)}>>>>>>> side\n"
    save(root, marked)
    assert history.status(root)["unrecorded"] == []
    assert history.record(root)["recorded"] == []
    save(root, changed(JOB))
    assert [r["kind"] for r in records(root)] == ["save", "save"]
    assert "<<<<<<<" not in git(root, "log", "-p", "main")


def theirs(folder):
    """A repository of the user's, with records asked for."""
    root = project(folder)
    git(root, "init", "--quiet")
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "theirs")
    return root


def test_a_worktree_made_again_does_not_show_the_removed_one(tmp_path):
    main = theirs(tmp_path / "shop")
    history.configure(main, "auto")
    save(main)
    tree = tmp_path / "tree"
    git(main, "worktree", "add", "--quiet", "--detach", str(tree))
    history.configure(tree, "auto")
    save(tree, changed(JOB))
    assert len(records(tree)) == 2
    git(main, "worktree", "remove", "--force", str(tree))
    save(main, changed(JOB, "status = 'paid'", "status = 'new'"))
    git(main, "worktree", "add", "--quiet", "--detach", str(tree))
    history.configure(tree, "auto")
    save(tree, changed(JOB, "status = 'paid'", "status = 'old'"))
    save(tree, changed(JOB, "status = 'paid'", "status = 'due'"))
    shown = [history.read(tree, "daily", r["id"]) for r in records(tree)]
    assert "'sent'" not in str(shown)
    assert "'new'" in str(shown)  # What was recorded before it was made.


@pytest.mark.parametrize("folder", [".", "jobs"])
def test_the_state_folder_is_not_taken_into_their_repository(tmp_path, folder):
    top = theirs(tmp_path / "shop")
    root = project(top / folder)
    ignore = (top / ".gitignore").exists()
    history.configure(root, "auto")
    save(root)
    records(root)
    assert (root / ".icebrewer").is_dir()
    git(top, "add", "-A")
    assert ".icebrewer" not in git(top, "ls-files")
    assert (top / ".gitignore").exists() == ignore


def test_a_restore_whose_record_fails_stays_and_is_recorded_later(
    tmp_path, monkeypatch
):
    root = project(tmp_path / "shop")
    save(root)
    first = records(root)[0]["id"]
    save(root, changed(JOB))
    commit = history.Repository.commit

    def refused(repo, *args, **options):
        raise history.GitError("failed", "no space left")

    monkeypatch.setattr(history.Repository, "commit", refused)
    answer = history.restore(root, ["daily"], first)
    assert answer == dict(record=None, restored=["daily"], waiting=True)
    assert (root / "daily.yaml").read_text() == JOB
    assert history.status(root)["failure"]["detail"] == "no space left"

    monkeypatch.setattr(history.Repository, "commit", commit)
    newest = records(root)[0]
    assert newest["kind"] == "restore"
    assert history.status(root)["failure"] is None
    assert git(root, "show", "main:daily.yaml") == JOB.strip()


def test_looking_at_an_older_commit_is_not_a_change_outside(tmp_path):
    root = project(tmp_path / "shop")
    save(root)
    save(root, changed(JOB))
    git(root, "checkout", "--quiet", "--detach", "HEAD~1")
    save(root, changed(JOB, "status = 'paid'", "status = 'new'"))
    assert [r["kind"] for r in history.listing(root, "daily")["records"]] == [
        "save",
        "save",
        "save",
    ]


def test_finishing_a_merge_keeps_what_was_saved_during_it(tmp_path):
    root = project(tmp_path / "shop")
    save(root)
    git(root, "checkout", "--quiet", "-b", "side")
    (root / "side.txt").write_text("side\n")
    git(root, "add", "side.txt")
    git(root, "commit", "--quiet", "-m", "side")
    git(root, "checkout", "--quiet", "main")
    git(root, "merge", "--quiet", "--no-ff", "--no-commit", "side")
    save(root, changed(JOB))
    records(root)  # What waits is recorded.
    git(root, "commit", "--quiet", "-m", "merged")
    records(root)  # Recorded now that the merge is finished.
    assert git(root, "show", "HEAD:daily.yaml") == changed(JOB).strip()
