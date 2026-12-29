"""Sending and receiving, between two computers and a bare repository. No
network is used."""

import shutil
import subprocess

import pytest

from history_fake import (
    JOB,
    changed,
    git,
    isolate,
    project,
    records,
    save,
)
from icebrewer import git_run, history_remote as remote, job_history as history
from icebrewer.i18n import translate_error

SENT = changed(JOB)
BRANCH = history.MAIN  # In a repository which Icebrewer made.


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)


@pytest.fixture
def hub(tmp_path):
    git(tmp_path, "init", "--quiet", "--bare", "hub.git")
    return tmp_path / "hub.git"


@pytest.fixture
def one(tmp_path, hub):
    root = project(tmp_path / "one")
    save(root)
    remote.connect(root, str(hub))
    return root


def give(root):
    head = remote.check(root)["send"]["head"]
    return remote.send(root, head)


def take(root, choices=None):
    head = remote.check(root)["receive"]["head"]
    return remote.receive(root, head, choices)


@pytest.fixture
def two(tmp_path, hub, one):
    """A second computer which has received what the first one sent."""
    give(one)
    root = tmp_path / "two"
    root.mkdir()
    remote.connect(root, str(hub))
    take(root)
    return root


def test_nothing_leaves_or_comes_before_a_button(one, hub):
    assert not git(hub, "branch", "--list")
    # Connecting and looking ask the address nothing.
    found = remote.preview(one)
    assert not found["checked"] and len(found["send"]["records"]) == 1
    assert found["send"]["files"] == [".gitignore", "daily.yaml"]
    with pytest.raises(ValueError, match="Check the address first"):
        remote.send(one, found["send"]["head"])
    history.status(one)
    assert not git(hub, "branch", "--list")
    found = remote.check(one)
    assert found["checked"] and not git(hub, "branch", "--list")
    save(one, SENT)
    with pytest.raises(ValueError, match="changed since"):
        remote.send(one, found["send"]["head"])
    assert not git(hub, "branch", "--list")
    # The records: the first one, and the save.
    assert give(one) == dict(sent=2)
    assert git(hub, "show", f"{BRANCH}:daily.yaml") == SENT.strip()
    assert give(one) == dict(sent=0)


def test_a_second_computer(one, two, hub):
    assert (two / "daily.yaml").read_text() == JOB
    assert len(records(two)) == 1
    save(one, SENT)
    give(one)
    seen = remote.check(two)["receive"]
    assert [r["subject"] for r in seen["records"]] == ["Save daily"]
    assert seen["records"][0]["jobs"] == ["daily"]
    assert seen["files"][0]["path"] == "daily.yaml" and seen["files"][0]["added"] == 1
    assert (two / "daily.yaml").read_text() == JOB  # Seen is not received.
    done = remote.receive(two, seen["head"])
    assert done["written"] == ["daily.yaml"] and done["received"] == 1
    assert (two / "daily.yaml").read_text() == SENT
    assert git(two, "rev-parse", BRANCH) == git(hub, "rev-parse", BRANCH)


def test_two_sides_change_different_steps(one, two):
    save(one, SENT)
    give(one)
    (two / "daily.yaml").write_text(JOB.replace("sum(amount)", "max(amount)"))
    done = take(two)
    assert done["conflicts"] == []
    text = (two / "daily.yaml").read_text()
    assert "status = 'sent'" in text and "max(amount)" in text
    # What was there before receiving is in the history.
    assert any(
        "max(amount)" in history.read(two, "daily", r["id"])["yaml"]
        and "paid'" in history.read(two, "daily", r["id"])["yaml"]
        for r in records(two)
    )
    joined = records(two)[0]
    assert joined["kind"] == "merge" and joined["counts"]["changed"] == 1
    give(two)
    take(one)
    assert (one / "daily.yaml").read_text() == text


def test_two_sides_change_the_same_step(one, two, hub):
    save(one, SENT)
    give(one)
    mine = changed(JOB, "status = 'paid'", "status = 'done'")
    save(two, mine)
    before = git(two, "rev-parse", BRANCH)
    seen = remote.check(two)
    [conflict] = seen["conflicts"]
    assert conflict["file"] == "daily.yaml" and conflict["entry"] == "transform.paid"
    assert conflict["job"] == "daily"
    assert "done" in conflict["ours"] and "sent" in conflict["theirs"]
    stopped = remote.receive(two, seen["receive"]["head"])
    assert stopped["conflicts"] and (two / "daily.yaml").read_text() == mine
    assert git(two, "rev-parse", BRANCH) == before
    # Never forced: what is there stays until it was received.
    theirs = git(hub, "rev-parse", BRANCH)
    with pytest.raises(ValueError, match="records which are not here"):
        remote.send(two, before)
    assert git(hub, "rev-parse", BRANCH) == theirs
    take(two, {"daily.yaml": {"transform.paid": "ours"}})
    assert (two / "daily.yaml").read_text() == mine
    give(two)
    take(one)
    assert (one / "daily.yaml").read_text() == mine


def test_an_address_which_moved_on_after_the_check(one, two, hub):
    save(one, SENT)
    head = remote.check(one)["send"]["head"]
    save(two, JOB.replace("sum(amount)", "max(amount)"))
    give(two)
    theirs = git(hub, "rev-parse", BRANCH)
    with pytest.raises(ValueError, match="records which are not here"):
        remote.send(one, head)
    assert git(hub, "rev-parse", BRANCH) == theirs


def test_two_computers_which_began_apart(tmp_path, hub, one):
    give(one)
    other = project(tmp_path / "other", text=SENT)
    save(other)
    history.record(other)
    remote.connect(other, str(hub))
    [conflict] = remote.check(other)["conflicts"]
    assert conflict["entry"] == "transform.paid"
    take(other, {"daily.yaml": {"transform.paid": "theirs"}})
    assert "status = 'paid'" in (other / "daily.yaml").read_text()
    give(other)


def test_what_is_received_stays_inside(one, two, tmp_path, hub):
    """Records of somebody else may hold anything."""
    work = tmp_path / "work"
    git(tmp_path, "clone", "--quiet", "-b", BRANCH, str(hub), str(work))
    (work / ".env").write_text("A=1\n")
    (work / "README.md").write_text("hello\n")
    (work / "data.csv").write_text("a\n")
    (work / "compose.yaml").write_text("services: {}\n")
    (work / "leak.py").write_text('password = "hunter2"\n')
    (work / "code.py").write_text("x = 1\n")
    git(work, "add", "-A", "-f")
    git(work, "commit", "--quiet", "-m", "by hand")
    git(work, "push", "--quiet", "origin", BRANCH)
    done = take(two)
    assert done["written"] == ["README.md", "code.py"]
    assert {s["reason"] for s in done["skipped"]} == {"other", "notJob", "secret"}
    for name in (".env", "data.csv", "compose.yaml", "leak.py"):
        assert not (two / name).exists()


@pytest.mark.parametrize(
    "name, text, message",
    [
        ("data.csv", "a,b\n", "does not record"),
        ("notes.py", 'token = "abc123"\n', "password or key"),
    ],
)
def test_what_was_committed_by_hand_is_looked_into(one, hub, name, text, message):
    (one / name).write_text(text)
    git(one, "add", name)
    git(one, "commit", "--quiet", "-m", "by hand")
    # Taken back again, it is still in what would be sent.
    git(one, "rm", "--quiet", name)
    git(one, "commit", "--quiet", "-m", "gone")
    with pytest.raises(ValueError, match=message):
        give(one)
    assert not git(hub, "branch", "--list")


def test_a_repository_of_the_user_sends_only_the_history(tmp_path, hub):
    root = project(tmp_path / "mine")
    git(root, "init", "--quiet", "-b", "main")
    (root / "private.txt").write_text("mine\n")
    git(root, "add", "private.txt")
    git(root, "commit", "--quiet", "-m", "mine")
    history.configure(root, "auto")
    save(root)
    remote.connect(root, str(hub))
    give(root)
    assert git(hub, "branch", "--format=%(refname:short)") == history.BRANCH
    assert git(hub, "ls-tree", "--name-only", history.BRANCH) == "daily.yaml"
    assert not git(root, "remote")
    assert "remote" not in (root / ".git" / "config").read_text()


@pytest.mark.parametrize(
    "given, kept",
    [
        ("https://me:ghp_token123@example.invalid/a.git", "https://example.invalid/a.git"),
        ("https://ghp_token123@example.invalid/a.git", "https://example.invalid/a.git"),
        ("https://example.invalid/a.git?token=abc", "https://example.invalid/a.git"),
        ("ssh://git:pw@example.invalid/a.git", "ssh://git@example.invalid/a.git"),
        ("git@github.com:team/shop.git", "git@github.com:team/shop.git"),
    ],
)
def test_no_token_is_kept_with_an_address(tmp_path, given, kept):
    root = project(tmp_path / "p")
    found = remote.connect(root, given)
    assert found == dict(remote=kept, stripped=kept != given)
    stored = (root / ".icebrewer" / "history" / "settings.json").read_text()
    assert "ghp_token123" not in stored and ":pw@" not in stored
    assert history.status(root)["remote"] == kept
    assert remote.connect(root, None)["remote"] is None


@pytest.mark.parametrize(
    "address",
    ["", "--upload-pack=x", "ext::sh -c id", "http://example.invalid/a", "relative/path"],
)
def test_addresses_which_are_refused(tmp_path, address):
    with pytest.raises(ValueError, match="https or ssh"):
        remote.connect(project(tmp_path / "p"), address)


def test_what_git_says_shows_no_credentials():
    said = git_run.cleaned(
        "fatal: unable to access 'https://me:ghp_abc@example.invalid/x.git/'"
    )
    assert "ghp_abc" not in said and "example.invalid" in said


def test_an_address_which_is_not_there(one, tmp_path):
    gone = tmp_path / "nowhere.git"
    subprocess.run(["git", "init", "-q", "--bare", str(gone)], check=True)
    remote.connect(one, str(gone))
    shutil.rmtree(gone)  # Taken away after it was connected.
    with pytest.raises(ValueError, match="cannot be reached"):
        remote.check(one)
    assert records(one)


def test_without_an_address(tmp_path):
    root = project(tmp_path / "p")
    save(root)
    with pytest.raises(ValueError, match="No address"):
        remote.check(root)
    assert remote.preview(root)["remote"] is None


def github(tmp_path, hub, **files):
    """A repository as GitHub makes one, with files on its "main"."""
    work = tmp_path / "github"
    work.mkdir()
    git(work, "init", "--quiet", "-b", "main")
    for name, text in files.items():
        (work / name.replace("_", ".")).write_text(text)
    git(work, "add", "-A", "-f")
    git(work, "commit", "--quiet", "-m", "Initial commit")
    git(work, "push", "--quiet", str(hub), "main")
    return work


def test_the_records_of_an_own_repository_are_on_main(one, hub):
    assert git(one, "symbolic-ref", "--short", "HEAD") == "main"
    give(one)
    assert git(hub, "branch", "--format=%(refname:short)") == "main"


def test_a_repository_made_anew_by_the_user_is_theirs(tmp_path):
    root = project(tmp_path / "p")
    save(root)
    shutil.rmtree(root / ".git")
    git(root, "init", "--quiet", "-b", "main")
    assert history.status(root)["ask"]
    save(root, SENT)
    assert git(root, "branch", "--list") == ""


def test_a_readme_of_the_address_is_joined_by_sending(one, hub, tmp_path):
    github(tmp_path, hub, README_md="Hello\n", LICENSE="words\n", _gitignore="*.log\n")
    before = git(hub, "rev-parse", "main")
    found = remote.check(one)
    assert found["join"] == dict(
        files=[".gitignore", "LICENSE", "README.md"], blocked=[]
    )
    assert found["unrelated"] is True
    assert git(hub, "rev-parse", "main") == before
    remote.send(one, found["send"]["head"])
    assert git(hub, "show", "main:README.md") == "Hello"
    assert git(hub, "merge-base", "--is-ancestor", before, "main") == ""
    assert (one / "README.md").read_text() == "Hello\n"
    assert (one / ".gitignore").read_text() == "*.log\n.icebrewer/\n"
    assert git(one, "status", "--porcelain").splitlines() == ["?? orders.csv"]


@pytest.mark.parametrize(
    "files, local",
    [
        (dict(README_md="Theirs\n", data_csv="a\n"), None),
        (dict(README_md="Theirs\n"), "Mine\n"),
    ],
)
def test_what_cannot_be_joined_is_said_and_left(one, hub, tmp_path, files, local):
    github(tmp_path, hub, **files)
    if local:
        (one / "README.md").write_text(local)
    before = git(hub, "rev-parse", "main")
    mine = git(one, "rev-parse", "main")
    found = remote.check(one)
    assert found["join"]["blocked"]
    with pytest.raises(ValueError, match="Receive them first"):
        remote.send(one, found["send"]["head"])
    assert git(hub, "rev-parse", "main") == before
    assert git(one, "rev-parse", "main") == mine
    if local:
        assert (one / "README.md").read_text() == local


def test_a_readme_changed_there_is_not_taken_back(one, hub, tmp_path):
    work = github(tmp_path, hub, README_md="Hello\n")
    give(one)
    git(work, "pull", "--quiet", "--no-rebase", str(hub), "main")
    (work / "README.md").write_text("Edited on GitHub\n")
    (work / "notes.txt").write_text("kept\n")
    git(work, "add", "-A")
    git(work, "commit", "--quiet", "-m", "edit")
    git(work, "push", "--quiet", str(hub), "main")
    save(one, SENT)
    take(one)
    assert (one / "README.md").read_text() == "Edited on GitHub\n"
    give(one)
    assert git(hub, "show", "main:README.md") == "Edited on GitHub"
    assert git(hub, "show", "main:notes.txt") == "kept"
    assert git(hub, "show", "main:daily.yaml") == SENT.strip()


def test_what_was_joined_goes_on_to_another_address(one, hub, tmp_path):
    github(tmp_path, hub, README_md="Hello\n")
    give(one)
    git(tmp_path, "init", "--quiet", "--bare", "next.git")
    remote.connect(one, str(tmp_path / "next.git"))
    assert give(one)["sent"]
    assert git(tmp_path / "next.git", "show", "main:README.md") == "Hello"


def test_an_address_which_refuses_says_why(one, hub):
    hook = hub / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho Not allowed here >&2\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(ValueError, match="nothing was sent.*Not allowed here"):
        give(one)


def clone(tmp_path, hub, name="clone", *options):
    """What a second computer or a server has: only what is in the repository."""
    git(tmp_path, "clone", "--quiet", "--branch", "main", *options, str(hub), name)
    return tmp_path / name


def test_a_clone_goes_on_recording_on_main(one, hub, tmp_path):
    work = github(tmp_path, hub, README_md="Hello\n")
    give(one)
    git(work, "pull", "--quiet", "--no-rebase", str(hub), "main")
    (work / "README.md").write_text("Edited on GitHub\n")
    git(work, "commit", "--quiet", "-am", "edit")
    git(work, "push", "--quiet", str(hub), "main")
    two = clone(tmp_path, hub)
    found = history.status(two)
    assert (found["repository"], found["branch"]) == ("own", "main")
    assert (found["mode"], found["ask"], found["offer"]) == ("auto", False, None)
    before = git(two, "rev-parse", "main")
    save(two, SENT)
    assert git(two, "rev-parse", "main~1") == before
    assert git(two, "status", "--porcelain") == ""
    assert git(two, "branch", "--format=%(refname:short)") == "main"
    remote.connect(two, str(hub))
    give(two)
    assert git(hub, "show", "main:daily.yaml") == SENT.strip()
    assert git(hub, "show", "main:README.md") == "Edited on GitHub"
    # The first computer takes it in, on the same line of records.
    take(one)
    assert git(one, "rev-parse", "main") == git(two, "rev-parse", "main")


def test_readme_first_and_a_clone(tmp_path, hub):
    """The address had a README, which was received before anything was
    recorded: the first record stands on it."""
    github(tmp_path, hub, README_md="Hello\n")
    root = tmp_path / "one"
    root.mkdir()
    history.initialize(root)
    remote.connect(root, str(hub))
    take(root)
    project(root)
    save(root)
    give(root)
    assert history.status(clone(tmp_path, hub))["repository"] == "own"


def test_a_repository_with_other_work_is_not_taken_over(one, hub, tmp_path):
    """A record which was copied onto the work of the user carries the mark."""
    give(one)
    own = tmp_path / "own"
    git(tmp_path, "init", "--quiet", "-b", "main", "own")
    (own / "app.py").write_text("print()\n")
    git(own, "add", "app.py")
    git(own, "commit", "--quiet", "-m", "mine")
    git(own, "fetch", "--quiet", str(hub), "main")
    git(own, "cherry-pick", "--allow-empty", "FETCH_HEAD")
    found = history.status(own)
    assert (found["repository"], found["branch"]) == ("shared", history.BRANCH)
    assert (found["mode"], found["ask"], found["offer"]) == ("manual", True, "main")


def test_records_merged_into_other_work_offer_nothing(one, hub, tmp_path):
    give(one)
    own = tmp_path / "own"
    git(tmp_path, "init", "--quiet", "-b", "main", "own")
    (own / "app.py").write_text("print()\n")
    git(own, "add", "app.py")
    git(own, "commit", "--quiet", "-m", "mine")
    git(own, "pull", "--quiet", "--no-rebase", "--allow-unrelated-histories",
        "--no-edit", str(hub), "main")
    before = git(own, "rev-parse", "main")
    found = history.status(own)
    assert (found["repository"], found["ask"], found["offer"]) == ("shared", True, None)
    save(own, SENT)
    assert git(own, "rev-parse", "main") == before
    with pytest.raises(ValueError, match="Choose auto"):
        history.configure(own, "main")


def test_a_shallow_clone_asks_and_offers_main(one, hub, tmp_path):
    save(one, SENT)
    give(one)
    two = clone(tmp_path, f"file://{hub}", "shallow", "--depth", "1")
    found = history.status(two)
    assert (found["repository"], found["ask"], found["offer"]) == (
        "shared",
        True,
        "main",
    )
    before = git(two, "rev-parse", "main")
    save(two, JOB)
    assert git(two, "rev-parse", "main") == before
    history.configure(two, "main")
    found = history.status(two)
    assert (found["repository"], found["mode"], found["offer"]) == ("own", "auto", None)
    save(two, SENT.replace("overwrite", "append"))
    assert git(two, "rev-parse", "main") != before
    assert git(two, "merge-base", "main", before) == before


def test_a_clone_of_a_repository_of_the_user_waits_to_be_asked(tmp_path, hub):
    github(tmp_path, hub, daily_yaml=JOB, README_md="Hello\n")
    two = clone(tmp_path, hub)
    found = history.status(two)
    assert (found["repository"], found["ask"], found["offer"]) == ("shared", True, None)
    before = git(two, "rev-parse", "main")
    save(two, SENT)
    assert git(two, "rev-parse", "main") == before
    assert git(two, "branch", "--format=%(refname:short)") == "main"


def test_a_join_which_cannot_be_sent_says_what_it_wrote(one, hub, tmp_path):
    github(tmp_path, hub, README_md="Hello\n", LICENSE="words\n")
    head = remote.check(one)["send"]["head"]
    hook = hub / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho no records today\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(ValueError) as failed:
        remote.send(one, head)
    said = str(failed.value)
    assert "no records today" in said
    assert "stay there: LICENSE, README.md" in said
    assert (one / "README.md").read_text() == "Hello\n"
    korean = translate_error(said, "ko")
    assert "LICENSE, README.md" in korean and "stay there" not in korean
    hook.unlink()
    give(one)
    assert git(hub, "show", "main:README.md") == "Hello"


def test_a_conflict_is_said_by_names_and_a_check_by_its_time(one, two):
    titled = changed(SENT, "  paid:\n", "  paid:\n    title: Paid orders\n")
    give(one)
    assert remote.preview(one)["checked_at"]
    save(one, titled)
    give(one)
    save(two, changed(JOB, "status = 'paid'", "status = 'done'"))
    [conflict] = remote.check(two)["conflicts"]
    assert conflict["job_name"] == "Daily sales"
    assert conflict["title"] == "Paid orders"
    remote.connect(two, None)
    assert "checked_at" not in remote.preview(two)
