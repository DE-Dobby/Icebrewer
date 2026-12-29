"""Faults found in review of the change history. Each test says what should
happen."""

import pytest

from history_fake import JOB, changed, git, isolate, project, registry, save
from icebrewer import job_history as history


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return path


PYTHON_JOB = """name: Daily
collect:
  orders: orders.csv
transform:
  made:
    from: orders
    python: code/step.py
serve:
  demo.sales:
    from: made
    mode: overwrite
"""


def test_restore_keeps_the_bytes_of_a_file_which_is_not_utf8(tmp_path):
    root = project(tmp_path / "shop", text=PYTHON_JOB)
    code = (
        "# -*- coding: euc-kr -*-\n"
        "def run(orders):\n    name = '매출'\n    return orders\n"
    ).encode("euc-kr")
    write(root, "code/step.py", code)
    save(root)
    first = history.listing(root, "daily")["records"][0]["id"]
    save(root, PYTHON_JOB.replace("Daily", "Daily sales"))
    # Only the name of the job differs. The code never changed.
    preview = history.restore_preview(root, ["daily"], first)
    history.restore(root, ["daily"], first, preview["expect"])
    assert (root / "code/step.py").read_bytes() == code


def test_a_restore_which_fails_leaves_the_job_as_it_was(tmp_path, monkeypatch):
    root = project(tmp_path / "shop", text=PYTHON_JOB)
    write(root, "code/step.py", "def run(orders):\n    return orders\n")
    save(root)
    first = history.listing(root, "daily")["records"][0]["id"]
    write(root, "code/step.py", "def run(orders):\n    return orders.slice(0)\n")
    newer = PYTHON_JOB.replace("Daily", "Daily sales")
    save(root, newer)
    real = history.put

    def put(target, data):
        if target.suffix == ".yaml":
            raise OSError(28, "No space left on device")
        real(target, data)

    monkeypatch.setattr(history, "put", put)
    with pytest.raises(OSError):
        history.restore(root, ["daily"], first)
    assert (root / "daily.yaml").read_text() == newer
    assert "slice" in (root / "code/step.py").read_text(), "only the code went back"


def test_a_job_in_a_folder_which_is_gone_can_be_restored(tmp_path):
    root = project(tmp_path / "shop")
    write(root, "jobs/weekly.yaml", JOB)
    save(root, name="jobs/weekly.yaml", job="weekly")
    first = history.listing(root, "weekly")["records"][0]["id"]
    (root / "jobs/weekly.yaml").unlink()
    (root / "jobs").rmdir()
    history.restore(root, ["weekly"], first)
    assert (root / "jobs/weekly.yaml").read_text() == JOB


def test_git_pull_still_works_on_a_server_with_its_own_connections(tmp_path):
    def database(host):
        return dict(kind="postgres", name="shop", host=host, database="shop", user="u")

    git(tmp_path, "init", "--quiet", "--bare", "-b", "main", "hub.git")
    laptop = project(tmp_path / "laptop")
    registry(laptop, shop=database("laptop.invalid"))
    save(laptop)
    git(laptop, "push", "--quiet", str(tmp_path / "hub.git"), "main")
    git(tmp_path, "clone", "--quiet", "hub.git", "server")
    server = tmp_path / "server"
    registry(server, shop=database("server.invalid"))
    save(server)  # "icebrewer apply daily.yaml" as a step of the deployment.
    save(laptop, changed(JOB))
    git(laptop, "push", "--quiet", str(tmp_path / "hub.git"), "main")
    git(server, "config", "pull.ff", "only")
    git(server, "pull", "--quiet")
    assert (server / "daily.yaml").read_text() == changed(JOB)


@pytest.mark.parametrize(
    "line",
    [
        'password = "correct horse battery"',
        'os.environ.setdefault("PGPASSWORD", "hunter2hunter2")',
        'connect("host=db user=a password=hunter2hunter2")',
        'password = os.getenv("DB_PASSWORD", "hunter2hunter2")',
        'headers = {"X-Api-Key": "hunter2hunter2"}',
    ],
)
def test_a_password_written_into_code_is_not_recorded(line):
    assert history.holds_secret("code/step.py", line)


def test_restoring_a_job_leaves_the_shared_settings_alone(tmp_path):
    """The settings file is recorded as a code file of whichever job was saved."""

    def database(host):
        return dict(kind="postgres", name="shop", host=host, database="d", user="u")

    root = project(tmp_path / "shop")
    registry(root, shop=database("old.invalid"))
    save(root)
    first = history.listing(root, "daily")["records"][0]["id"]
    registry(root, shop=database("new.invalid"))
    save(root, changed(JOB))
    history.restore(root, ["daily"], first)
    assert "new.invalid" in (root / "icebrewer-settings.json").read_text()
