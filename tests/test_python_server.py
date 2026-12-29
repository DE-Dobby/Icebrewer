"""A project which arrives on a server with git pull or in an image, run by an
outside scheduler with nobody there."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

CODE = "def run(orders):\n    return orders\n"
# The commands run in the project, where another Icebrewer which is installed
# would be found before the one under test.
HERE = str(Path(__file__).resolve().parents[1])


class Server:
    def __init__(self, root, config):
        self.root = root
        self.env = dict(os.environ, XDG_CONFIG_HOME=str(config), PYTHONPATH=HERE)
        self.env.pop("ICEBREWER_PYTHON", None)

    def __call__(self, *command, **env):
        return subprocess.run(
            [sys.executable, "-c", "from icebrewer.cli import main; main()", "--root", str(self.root), *command],
            cwd=self.root,
            env={**self.env, **env},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
        )


def job(root, name, step):
    (root / f"{name}.yaml").write_text(
        "collect:\n  orders: orders.csv\n"
        f"transform:\n  made: {{{step}, from: orders}}\n"
        f"serve:\n  shop.{name}: {{from: made, mode: overwrite}}\n"
    )


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "project"
    (root / "code").mkdir(parents=True)
    (root / "code" / "step.py").write_text(CODE)
    (root / "orders.csv").write_text("id\n1\n2\n")
    job(root, "coded", "python: code/step.py")
    job(root, "plain", "sql: select * from orders")
    found = Server(root, tmp_path / "config")
    for name in ("coded", "plain"):
        done = found("apply", f"{name}.yaml")
        assert done.returncode == 0, done.stderr
    return found


def said(done):
    return done.stdout + done.stderr


def pulled(server):
    """git pull changed the code after it had been allowed."""
    done = server("python", "on")
    assert done.returncode == 0, done.stderr
    # Without a terminal it prints what it allowed.
    assert "code/step.py" in done.stdout
    (server.root / "code" / "step.py").write_text(CODE + "# new\n")


def test_changed_code_fails_before_anything_is_loaded(server):
    pulled(server)
    done = server("run", "coded")
    assert done.returncode != 0
    for part in ("code/step.py", "icebrewer python on", "ICEBREWER_PYTHON=trust"):
        assert part in said(done)
    # The history says that it failed, and nothing was read or written.
    [run] = json.loads(server("logs", "coded", "--json").stdout)
    assert (run["status"], run["tables_loaded"]) == ("failed", 0)
    steps = server("logs", "coded", run["run_id"]).stdout
    assert "orders done" not in steps
    resumed = server("run", "coded", "--resume", ICEBREWER_PYTHON="trust")
    assert resumed.returncode == 0, said(resumed)


def test_the_variable_lets_it_run_and_the_record_says_so(server):
    pulled(server)
    done = server("run", "coded", ICEBREWER_PYTHON="trust")
    assert done.returncode == 0, said(done)
    assert "Python allowed by the environment" in said(done)
    logs = server("logs", "coded", run_ids(server, "coded")[0])
    assert "Python allowed by the environment" in logs.stdout
    # Nothing was stored: the next process has not heard of it.
    assert server("run", "coded").returncode != 0
    # Another value says nothing.
    assert server("run", "coded", ICEBREWER_PYTHON="1").returncode != 0


def run_ids(server, name):
    done = server("logs", name, "--json")
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout)
    rows = found if isinstance(found, list) else found["runs"]
    return [row["run_id"] for row in rows]


def test_the_variable_is_for_the_project_of_the_command_alone(server, tmp_path):
    from icebrewer import python_consent

    python_consent._trusted.clear()
    other = tmp_path / "other"
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("ICEBREWER_PYTHON", "trust")
        patch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        assert not python_consent.trusted(server.root)  # the editor never asks
        python_consent.trust(server.root)
        assert python_consent.unapproved(server.root, {"a.py": "x"}) == []
        assert python_consent.unapproved(other, {"a.py": "x"}) is None
    python_consent._trusted.clear()


def test_every_other_job_runs_and_the_same_id_goes_again(server):
    pulled(server)
    done = server("run", "--all", "--run-id", "night")
    assert done.returncode != 0
    assert "code/step.py" in said(done)
    assert server("history", "shop.plain").returncode == 0
    assert "night" in run_ids(server, "plain")
    again = server("run", "--all", "--run-id", "night", ICEBREWER_PYTHON="trust")
    assert again.returncode == 0, said(again)
    assert server("history", "shop.coded").returncode == 0


def test_resume_after_a_refusal(server):
    done = server("run", "coded", "--run-id", "first")
    assert done.returncode != 0
    again = server("run", "coded", "--run-id", "first", ICEBREWER_PYTHON="trust")
    assert again.returncode == 0, said(again)


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_a_user_whose_home_cannot_be_written(server, tmp_path):
    home = tmp_path / "home"
    home.mkdir(mode=0o500)
    server.env.pop("XDG_CONFIG_HOME")
    server.env["HOME"] = str(home)
    refused = server("python", "on")
    assert refused.returncode != 0
    assert "XDG_CONFIG_HOME" in said(refused) and "Traceback" not in said(refused)
    assert "ICEBREWER_PYTHON=trust" in said(refused)
    done = server("run", "coded", ICEBREWER_PYTHON="trust")
    assert done.returncode == 0, said(done)
    server.env["HOME"] = "/nonexistent"
    assert "XDG_CONFIG_HOME" in said(server("python", "on"))
    done = server("run", "coded", ICEBREWER_PYTHON="trust")
    assert done.returncode == 0, said(done)
