"""Roads by which somebody without Python could read the secrets of a server."""


import pytest

from icebrewer import (
    access,
    accounts,
    evaluation,
    files,
    history_api,
    job_history,
    jobs,
    kept,
    own_files,
    python_consent,
    schedule_state,
)


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A project with accounts, and the files its secrets are kept in."""
    root, outside, home = (tmp_path / n for n in ("project", "outside", "home"))
    (root / ".icebrewer").mkdir(parents=True)
    (root / ".icebrewer" / "access.db").write_bytes(b"")
    (outside).mkdir()
    (home / ".aws").mkdir(parents=True)
    for path in (
        outside / "client.csv",
        outside / "first.csv",
        outside / "schedule.csv",
        outside / "data.csv",
        home / ".aws" / "keys.csv",
    ):
        path.write_text("v\nplain-fake-value\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ICEBREWER_ADMIN_PASSWORD_FILE", str(outside / "first.csv"))
    monkeypatch.setattr(
        schedule_state,
        "switch",
        lambda at: {"env_file": str(outside / "schedule.csv")},
    )
    own_files.hide(root, [outside / "client.csv", None])
    return root, outside, home


SECRETS = [
    "outside/client.csv",
    "outside/first.csv",
    "outside/schedule.csv",
    "home/.aws/keys.csv",
]


@pytest.mark.parametrize("name", SECRETS)
def test_secret_file_is_no_data(server, name):
    root = server[0]
    path = root.parent / name
    with pytest.raises(ValueError) as caught:
        files.matches(path, root)
    assert "plain-fake" not in str(caught.value)
    found = files.matches(path.parent / "*.csv", root)
    assert path not in found
    # Also by a link which lies in the project.
    (root / "harmless.csv").symlink_to(path)
    with pytest.raises(ValueError):
        files.matches(root / "harmless.csv", root)


def test_other_files_stay_data(server):
    root, outside, _ = server
    assert files.matches(outside / "data.csv", root) == [outside / "data.csv"]


def test_without_accounts_nothing_changes(server):
    root, outside, _ = server
    (root / ".icebrewer" / "access.db").unlink()
    assert files.matches(outside / "client.csv", root)


@pytest.mark.parametrize(
    "name", SECRETS + ["project/.icebrewer/secret-paths.json", "outside/plain"]
)
def test_questions_file(server, name):
    """Its errors name the first row, which in a secret file is the secret."""
    root, outside, _ = server
    (outside / "plain").write_text("plain-fake-value\n")
    with evaluation.within(root), pytest.raises(ValueError) as caught:
        with files.of_project(root):
            evaluation.read_questions(root.parent / name)
    assert "plain-fake" not in str(caught.value)


def test_kept_list_cannot_be_own(server):
    root = server[0]
    listed = root / ".icebrewer" / "list.csv"
    listed.write_text("plain-fake-value\n")
    with files.of_project(root), pytest.raises(ValueError) as caught:
        kept.about(root, root, ".icebrewer/list.csv")
    assert "plain-fake" not in str(caught.value)


def test_kept_list_is_a_csv(server):
    root = server[0]
    with files.of_project(root), pytest.raises(ValueError):
        kept.about(root, root, "helpers.py")


def person(*permissions):
    return accounts.Person(
        "id", "eve", ("editor",), None, frozenset(permissions), False, False, False, False
    )


JOB = """collect: {orders: orders.csv}
transform:
  made: {python: code.py, from: orders}
serve:
  qa.out: {from: made, mode: overwrite}
"""


def test_restore_writes_no_code_without_python(tmp_path, monkeypatch):
    """An earlier version of a job brings its code back, which is writing it."""
    (tmp_path / "orders.csv").write_text("id\n1\n")
    code = tmp_path / "code.py"
    code.write_text("def run(orders):\n    return orders\n")
    path = tmp_path / "j.yaml"
    path.write_text(JOB)
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    python_consent.trust(tmp_path)
    jobs.run(tmp_path, path)
    job_history.record(tmp_path, None, "one")
    first = job_history.listing(tmp_path, "j")["records"][0]["id"]
    code.write_text("def run(orders):\n    return orders.head(1)\n")
    job_history.record(tmp_path, None, "two")
    body = {"job": "j", "record": first}
    with access.acting(person("jobs.view", "jobs.edit")):
        with pytest.raises(ValueError, match="Python"):
            history_api.request(tmp_path, "changes_restore", body)
    assert "head(1)" in code.read_text()
    with access.acting(person("jobs.view", "jobs.edit", "python.write")):
        history_api.request(tmp_path, "changes_restore", body)
    assert "head(1)" not in code.read_text()
