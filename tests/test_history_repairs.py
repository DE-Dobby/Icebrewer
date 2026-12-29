"""Repairs after a review: what is a secret, saves by a command, the shared
settings, restoring all or nothing, and what was only suspected."""

import json
import subprocess
import threading

import pytest

from history_fake import JOB, changed, git, isolate, project, registry, save
from icebrewer import git_run, history_remote as remote, job_history as history, jobs

PYTHON_JOB = JOB.replace("filter: status = 'paid'", "python: code/step.py")


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)


def database(host, name="shop"):
    return dict(kind="postgres", name=name, host=host, database="d", user="u")


def settings(root):
    data = json.loads((root / "icebrewer-settings.json").read_text())
    return {item["name"]: item["host"] for item in data["connections"]}


@pytest.mark.parametrize(
    "line, found",
    [
        ('x = 1\npassword = "a b c d"', 2),
        ('os.environ["PGPASSWORD"] = "hunter2hunter2"', 1),
        ("setenv('API_KEY', 'abcd1234')", 1),
        ('cfg.get("client_secret", "abcd1234")', 1),
        ('h = {"Authorization": "Bearer abcdefgh12345678"}', 1),
        ('dsn = """host=db\n user=a password=hunter2"""', 2),
        ('url = "jdbc:postgresql://db/x?user=a&password=hunter2"', 1),
    ],
)
def test_where_a_secret_is(line, found):
    assert history.secret_line("code/step.py", line) == found


@pytest.mark.parametrize(
    "line",
    [
        "connect(password=password)",
        'password = os.environ["PGPASSWORD"]',
        'password = os.getenv("PGPASSWORD")',
        'password = os.getenv("PGPASSWORD", "")',
        'f"host=db password={password}"',
        "'host=db password=%s' % pw",
        'sql = "SELECT * FROM users WHERE password = ?"',
        "where password = :password",
        'raise ValueError("Set password= in the settings.")',
        'token = row.get("page_token", "0001")',
        'kind = body.get("token_type", "bearer")',
        'password_label = "Your password here"',
        'prompt = "Enter the password: "',
        'headers = {"Authorization": f"Bearer {token}"}',
        "# the user's password is never here",
    ],
)
def test_what_is_no_secret(line):
    assert history.secret_line("code/step.py", line) is None


def test_a_refused_file_is_named_with_its_line_and_never_its_value(tmp_path):
    root = project(tmp_path / "p", text=PYTHON_JOB)
    (root / "code").mkdir()
    (root / "code/step.py").write_text("import os\n\npassword = 'open sesame'\n")
    save(root)
    found = history.status(root)
    assert found["refused"] == {"daily": "code/step.py"}
    assert found["refused_lines"] == {"daily": 3}
    with pytest.raises(ValueError, match="code/step.py line 3") as said:
        history.record(root)
    assert "sesame" not in str(said.value) + json.dumps(found)


@pytest.fixture
def server(tmp_path):
    """A clone on a server, whose connections are its own."""
    git(tmp_path, "init", "--quiet", "--bare", "-b", "main", "hub.git")
    laptop = project(tmp_path / "laptop")
    registry(laptop, shop=database("laptop.invalid"))
    save(laptop)
    git(laptop, "push", "--quiet", str(tmp_path / "hub.git"), "main")
    git(tmp_path, "clone", "--quiet", "hub.git", "server")
    root = tmp_path / "server"
    registry(root, shop=database("server.invalid"))
    return root


def command_save(root, text):
    (root / "daily.yaml").write_text(text)
    if thread := history.saved(root, "daily", root / "daily.yaml", command=True):
        thread.join(60)


def test_a_command_in_a_clone_makes_no_commit_until_a_mode_is_chosen(server):
    before = git(server, "rev-parse", "main")
    command_save(server, changed(JOB))
    history.flush(server)
    assert git(server, "rev-parse", "main") == before
    assert history.status(server)["unrecorded"] == ["daily"]
    history.configure(server, "auto")
    command_save(server, changed(JOB))
    assert git(server, "rev-parse", "main~1") == before
    assert settings(server) == {"shop": "laptop.invalid"}


def test_a_command_where_the_repository_was_made_records(tmp_path):
    root = project(tmp_path / "p")
    save(root)
    before = git(root, "rev-parse", "main")
    command_save(root, changed(JOB))
    assert git(root, "rev-parse", "main~1") == before


def test_only_what_the_user_changed_goes_into_the_shared_settings(server):
    save(server)  # The editor on the server, nothing changed there.
    assert settings(server) == {"shop": "laptop.invalid"}
    assert git(server, "status", "--porcelain") == ""
    registry(
        server,
        shop=database("server.invalid"),
        extra=database("new.invalid", "extra"),
    )
    save(server, changed(JOB))
    # The added one, and the other stays as the file had it.
    assert settings(server) == {"shop": "laptop.invalid", "extra": "new.invalid"}
    registry(server, shop=database("moved.invalid"))
    save(server, JOB)
    assert settings(server) == {"shop": "moved.invalid"}


def test_two_jobs_are_restored_both_or_neither(tmp_path, monkeypatch):
    root = project(tmp_path / "p")
    (root / "weekly.yaml").write_text(JOB.replace("Daily", "Weekly"))
    save(root)
    save(root, name="weekly.yaml", job="weekly")
    record = history.listing(root, "weekly")["records"][0]["id"]
    save(root, changed(JOB))
    weekly = changed(JOB).replace("Daily", "Weekly")
    save(root, weekly, name="weekly.yaml", job="weekly")
    real = history.put

    def put(target, data):
        if target.name == "weekly.yaml":
            raise OSError(28, "No space left on device")
        real(target, data)

    monkeypatch.setattr(history, "put", put)
    with pytest.raises(OSError):
        history.restore(root, ["daily", "weekly"], record)
    assert (root / "daily.yaml").read_text() == changed(JOB)
    assert (root / "weekly.yaml").read_text() == weekly
    assert not list(root.glob(".write-*"))
    assert not git(root, "log", "--grep=^Restore", "--format=%s")


def test_what_cannot_be_put_back_is_said(tmp_path, monkeypatch):
    root = project(tmp_path / "p", text=PYTHON_JOB)
    (root / "code").mkdir()
    (root / "code/step.py").write_text("x = 1\n")
    save(root)
    record = history.listing(root, "daily")["records"][0]["id"]
    (root / "code/step.py").write_text("x = 2\n")
    save(root, PYTHON_JOB.replace("Daily", "Other"))
    real, calls = history.put, []

    def put(target, data):
        calls.append(target.name)
        if len(calls) > 1:
            raise OSError(28, "No space left on device")
        real(target, data)

    monkeypatch.setattr(history, "put", put)
    with pytest.raises(ValueError, match="could not be put back: code/step.py"):
        history.restore(root, ["daily"], record)


def test_a_registered_job_is_registered_as_before_where_a_restore_fails(
    tmp_path, monkeypatch
):
    root = project(tmp_path / "p")
    (root / "orders.csv").write_text("region,amount,status\nnorth,3,paid\n")
    (root / "weekly.yaml").write_text(JOB.replace("Daily", "Weekly"))
    jobs.apply(root, root / "daily.yaml", "daily")
    save(root)
    record = history.listing(root, "daily")["records"][0]["id"]
    save(root, name="weekly.yaml", job="weekly")
    record = history.listing(root, "weekly")["records"][0]["id"]
    newer = changed(JOB)
    (root / "daily.yaml").write_text(newer)
    jobs.apply(root, root / "daily.yaml", "daily")
    save(root)
    save(root, changed(JOB).replace("Daily", "Weekly"), "weekly.yaml", "weekly")
    real = history.put

    def put(target, data):
        if target.name == "weekly.yaml":
            raise OSError(28, "No space left on device")
        real(target, data)

    monkeypatch.setattr(history, "put", put)
    with pytest.raises(OSError):
        history.restore(root, ["daily", "weekly"], record)
    assert jobs.lookup(root, "daily")["version"] == newer


# What was only suspected


@pytest.mark.parametrize("action", ["check", "send"])
def test_talking_to_an_address_keeps_no_save_waiting(tmp_path, monkeypatch, action):
    git(tmp_path, "init", "--quiet", "--bare", "hub.git")
    root = project(tmp_path / "p")
    save(root)
    remote.connect(root, str(tmp_path / "hub.git"))
    head = remote.check(root)["send"]["head"]
    talking, done = threading.Event(), threading.Event()
    real = remote.network

    def network(*args):
        talking.set()
        assert done.wait(30)
        return real(*args)

    monkeypatch.setattr(remote, "network", network)
    monkeypatch.setattr(history, "PATIENCE", 3)
    work = (lambda: remote.check(root)) if action == "check" else (
        lambda: remote.send(root, head)
    )
    other = threading.Thread(target=work)
    other.start()
    try:
        assert talking.wait(30)
        (root / "daily.yaml").write_text(changed(JOB))
        assert history.record(root)["recorded"] == ["daily"]
    finally:
        done.set()
        other.join(30)


@pytest.mark.parametrize(
    "said, code",
    [
        ("fatal: '/tmp/x403/hub.git' does not appear to be a git repository", "unreachable"),
        ("fatal: unable to access 'u': The requested URL returned error: 403", "login"),
        ("Host key verification failed.\nfatal: Could not read from remote repository.", "hostKey"),
    ],
)
def test_what_an_address_says_is_told_apart(said, code):
    class Repo:
        def git(self, *args, **options):
            return subprocess.CompletedProcess(args, 128, b"", said.encode())

    with pytest.raises(git_run.GitError) as found:
        remote.network(Repo(), "fetch")
    assert found.value.code == code
    assert history.failure(found.value)


def test_two_writers_of_what_is_kept_lose_nothing(tmp_path, monkeypatch):
    both = threading.Barrier(2)
    real = history.load

    def load(root):
        data = real(root)
        try:
            both.wait(1)  # Both have read before either writes.
        except threading.BrokenBarrierError:
            pass
        return data

    monkeypatch.setattr(history, "load", load)
    threads = [
        threading.Thread(target=history.save, args=(tmp_path,), kwargs=values)
        for values in (dict(mode="manual"), dict(remote="/somewhere"))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert real(tmp_path) == dict(mode="manual", remote="/somewhere")


def test_a_save_which_cannot_be_queued_is_noted(tmp_path, monkeypatch):
    root = project(tmp_path / "p")

    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(history, "enqueue", full)
    save(root)
    assert "No space" in history.status(root)["failure"]["detail"]


def test_a_long_history_starts_git_a_few_times_only(tmp_path, monkeypatch):
    git(tmp_path, "init", "--quiet", "--bare", "hub.git")
    root = project(tmp_path / "p", text=PYTHON_JOB)
    (root / "code/sub").mkdir(parents=True)
    (root / "code/step.py").write_text("from sub import deep\n")
    for number in range(8):
        (root / "code/sub/deep.py").write_text(f"x = {number}\n")
        save(root)
    remote.connect(root, str(tmp_path / "hub.git"))
    remote.check(root)
    real, runs = git_run.run, []

    def run(folder, *args, **options):
        runs.append(args[0])
        return real(folder, *args, **options)

    monkeypatch.setattr(git_run, "run", run)
    found = remote.preview(root)
    assert found["send"]["files"] == [
        ".gitignore",
        "code/step.py",
        "code/sub/deep.py",
        "daily.yaml",
    ]
    assert len(found["send"]["records"]) == 8 and len(runs) < 15
    runs.clear()
    remote.send(root, found["send"]["head"])
    assert len(runs) < 30


def test_two_files_which_read_alike_are_not_taken_for_one(tmp_path):
    """Neither is UTF-8: decoded, both are the same replacement character."""
    git(tmp_path, "init", "--quiet", "--bare", "-b", "main", "hub.git")
    hub = str(tmp_path / "hub.git")
    one = project(tmp_path / "one", text=PYTHON_JOB)
    (one / "code").mkdir()
    (one / "code/step.py").write_bytes(b"x = 1\n")
    save(one)
    git(one, "push", "--quiet", hub, "main")
    git(tmp_path, "clone", "--quiet", "hub.git", "two")
    two = tmp_path / "two"
    (two / "code/step.py").write_bytes(b"x = '\xfe'\n")
    save(two)
    git(two, "push", "--quiet", hub, "main")
    (one / "code/step.py").write_bytes(b"x = '\xff'\n")
    save(one)
    remote.connect(one, hub)
    head = remote.check(one)["receive"]["head"]
    found = remote.receive(one, head)
    assert [item["file"] for item in found["conflicts"]] == ["code/step.py"]
    remote.receive(one, head, {"code/step.py": {"": "theirs"}})
    assert (one / "code/step.py").read_bytes() == b"x = '\xfe'\n"
