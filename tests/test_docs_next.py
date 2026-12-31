"""The commands of the pages about collecting, schedules and Airflow, run as
they are written, as real processes against local data and the fake services.
Nothing is turned on: ``schedule on`` only prints here."""

import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from icebrewer import pipeline, schedule_file
from tests.test_collect_runs import EXAMPLES, fake

DOCS = Path(__file__).parent.parent / "docs"
PAGES = ("collect", "schedule", "airflow")


def blocks(page, kind, lang=""):
    text = (DOCS / f"{page}{lang}.md").read_text(encoding="utf-8")
    return re.findall(rf"```{kind}\n(.*?)```", text, re.S)


@pytest.fixture
def project(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.delenv("ICEBREWER_PYTHON", raising=False)
    root = tmp_path / "project"
    root.mkdir()
    return root


def icebrewer(root, line):
    words = shlex.split(line)
    assert words[0] == "icebrewer"
    done = subprocess.run(
        [sys.executable, "-c", "from icebrewer.entry import main; main()", *words[1:]],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, f"{line}\n{done.stdout}{done.stderr}"
    return done.stdout


@pytest.mark.parametrize("page", PAGES)
def test_both_languages_show_the_same_code(page):
    for kind in ("yaml", "python", "sh"):
        assert blocks(page, kind) == blocks(page, kind, ".ko")


def test_first_collect_example(project):
    (project / "code").mkdir()
    (project / "numbers.yaml").write_text(blocks("collect", "yaml")[0])
    (project / "code" / "numbers.py").write_text(blocks("collect", "python")[0])
    said = [icebrewer(project, line) for line in blocks("collect", "sh")[0].splitlines()]
    _, verified, run, position, again = said
    assert "numbers  10 rows" in verified
    assert "Confirmed in snapshot: 25 rows" in run
    assert "25 numbers" in position
    assert "Nothing new" in again


def test_node_example(project, monkeypatch):
    shown = pipeline.parse(blocks("collect", "yaml")[2])
    assert shown == pipeline.parse((EXAMPLES / "bitcoin.yaml").read_text())
    shutil.copytree(EXAMPLES, project, dirs_exist_ok=True)
    server = fake.serve()
    try:
        for name, value in fake.connections(server.server_address[1]).items():
            monkeypatch.setenv(name, value)
        lines = next(b for b in blocks("collect", "sh") if "bitcoin" in b)
        said = [icebrewer(project, line) for line in lines.splitlines()]
    finally:
        server.shutdown()
    assert "block 29" in said[3]
    assert "Confirmed in snapshot: 30 rows" in said[4]


def jobs(root):
    for name in ("orders", "prices"):
        (root / f"{name}.csv").write_text("id,amount\n1,10\n")
        (root / f"{name}.yaml").write_text(
            f"collect:\n  rows: {name}.csv\n"
            f"serve:\n  shop.{name}: {{from: rows, mode: upsert, key: id}}\n"
        )


def test_schedule_commands(project):
    text = blocks("schedule", "yaml")[0]
    assert len(schedule_file.parse(text).entries) == 3
    (project / "icebrewer-schedule.yaml").write_text(text)
    jobs(project)
    first, printed, env = [b.splitlines() for b in blocks("schedule", "sh")[:3]]
    # The last line of the first block turns it on, which a test never does.
    assert first[-1] == "icebrewer schedule on"
    for line in first[:-1]:
        said = icebrewer(project, line)
    assert "orders: daily 03:00 Asia/Seoul" in said
    assert "prices: every 15m" in said
    icebrewer(project, printed[0])
    (project / "schedule.env").write_text("ICEBREWER_MEMORY=8GB\n")
    subprocess.run(env[0].split(), cwd=project, check=True)
    icebrewer(project, env[1] + " --print")
    assert not (Path.home() / "Library").exists()


def test_airflow_command(project):
    jobs(project)
    apply, airflow = blocks("airflow", "sh")[0].splitlines()
    icebrewer(project, apply)
    command, target = airflow.split(" > ")
    text = icebrewer(project, command)
    compile(text, target, "exec")
    assert 'PROJECT = "/srv/project"' in text
    assert 'ICEBREWER = "/srv/venv/bin/icebrewer"' in text
