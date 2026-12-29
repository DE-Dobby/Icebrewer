"""Saving a job runs no code, so it works while Python is switched off."""

import json
import sys

import pytest

from icebrewer import cli, jobs, python_consent, python_step, server, source_schema

# Writes a file where it is imported or run.
MARKS = "open('ran', 'w').close()\ndef run(orders, factor: int = 1):\n    return orders\n"
JOB = (
    "collect:\n  orders: orders.csv\n"
    "transform:\n"
    "  made: {{python: code/step.py, from: orders, settings: {{factor: {factor}}}}}\n"
    "  after: {{filter: id > 0, from: made}}\n"
    "serve:\n  shop.out: {{from: after, mode: overwrite, check: {{unique: id}}}}\n"
)


@pytest.fixture(autouse=True)
def own_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


@pytest.fixture(params=[False, True], ids=["off", "on"])
def root(tmp_path, request):
    folder = tmp_path.resolve() / "project"
    (folder / "code").mkdir(parents=True)
    (folder / "code" / "step.py").write_text(MARKS)
    (folder / "orders.csv").write_text("id\n1\n")
    (folder / "job.yaml").write_text(JOB.format(factor=1))
    if request.param:
        files = python_step.code_files(folder / "code" / "step.py", folder)
        python_consent.enable(folder, files)
    return folder


def registered(root):
    with jobs.database(root) as db:
        return jobs.definitions(db)["job"]["version"]


def test_apply_and_an_older_version(root):
    # "apply" on the command line, and what restores an older version.
    path = root / "job.yaml"
    assert jobs.apply(root, path) == "created"
    first = registered(root)
    path.write_text(JOB.format(factor=2))
    assert jobs.apply(root, path) == "updated"
    path.write_text(first)
    assert jobs.apply(root, path) == "updated"
    assert registered(root) == first
    assert not (root / "ran").exists()


def test_register_from_the_job_list(root):
    path = root / "job.yaml"
    candidate = dict(id="job", path=str(path), version=path.read_text())
    jobs.register(root, "job", candidate=candidate, expected="missing")
    assert registered(root) == candidate["version"]
    assert not (root / "ran").exists()


def test_save_in_the_editor(root):
    path = root / "job.yaml"
    opened = server.request(path, "open", {}, root)
    saved = server.request(
        path,
        "save",
        dict(
            steps=opened["steps"],
            revision=opened["revision"],
            source=opened["source"],
        ),
        root,
    )
    assert "error" not in saved, json.dumps(saved, default=str)
    assert registered(root)
    assert not (root / "ran").exists()


@pytest.mark.parametrize(
    "code, said",
    [
        ("def run(orders):\n    return orders\n", "has no setting factor"),
        ("def run(a, b, factor: int = 1):\n    pass\n", "takes 2 input"),
        ("def run(:\n", "SyntaxError"),
    ],
)
def test_what_reading_the_code_shows_still_refuses(root, code, said):
    (root / "code" / "step.py").write_text(code)
    with pytest.raises(ValueError, match=said):
        jobs.apply(root, root / "job.yaml")


def test_saving_says_that_the_code_would_not_run(root, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["icebrewer", "--root", str(root), "apply", str(root / "job.yaml")])
    cli.main()
    on = python_consent.read(root)["enabled"]
    assert ("is off for this job" in capsys.readouterr().err) != on
    opened = server.request(root / "job.yaml", "open", {}, root)
    assert opened["python_off"] != on


def test_a_python_step_can_be_put_between_steps(root):
    path = root / "job.yaml"
    path.write_text(JOB.format(factor=1))
    opened = server.request(path, "open", {}, root)
    steps = opened["steps"]
    for key in ("made", "after"):
        asked = dict(steps=steps, key=key, revision=opened["revision"], source=opened["source"])
        assert server.request(path, "validate-insert", asked, root) == {"ok": True}
    described = source_schema.describe(root, steps, "after")
    assert described["needs_preview"] and "error" not in described
    assert not (root / "ran").exists()
