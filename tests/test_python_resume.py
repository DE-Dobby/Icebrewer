"""A run which failed goes on, with a Python step in it."""

import pytest

from icebrewer import jobs, python_consent, python_step, storage


@pytest.fixture(autouse=True)
def own_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


# Fails until the file "go" is in the project, and counts its calls in "calls".
CODE = """import os
def run(orders):
    with open('calls', 'a') as calls:
        calls.write('{mark}')
    if not os.path.exists('go'):
        raise RuntimeError('not yet')
    return orders
"""


def allow(root):
    path = root / "code" / "step.py"
    python_consent.enable(root, python_step.code_files(path, root))


def write(root, mark):
    (root / "code" / "step.py").write_text(CODE.format(mark=mark))


@pytest.fixture
def failed(tmp_path):
    """A job whose Python step failed once, after its source was read."""
    root = tmp_path.resolve() / "project"
    (root / "code").mkdir(parents=True)
    write(root, "a")
    allow(root)
    (root / "orders.csv").write_text("id\n1\n2\n")
    (root / "job.yaml").write_text(
        "collect:\n  orders: orders.csv\n"
        "transform:\n  made: {python: code/step.py, from: orders}\n"
        "serve:\n  shop.out: {from: made, mode: append}\n"
    )
    with pytest.raises(ValueError, match="not yet"):
        jobs.run(root, root / "job.yaml")
    (root / "go").touch()
    return root


def resumed(root):
    result = jobs.run(root, root / "job.yaml", resume=True)
    assert result["status"] == "success"
    assert len(jobs.logs(root, "job")) == 1
    table = storage.catalog(root).load_table("shop.out")
    assert table.scan().count() == 2
    return (root / "calls").read_text()


def test_unchanged_code_goes_on(failed):
    assert resumed(failed) == "aa"


def test_changed_code_runs_again(failed):
    # As the editor saves it, which keeps what was allowed.
    write(failed, "b")
    allow(failed)
    assert resumed(failed) == "ab"


def test_a_file_changed_elsewhere_asks_again_and_keeps_the_run(failed):
    write(failed, "b")
    with pytest.raises(ValueError, match="changed outside the editor"):
        jobs.run(failed, failed / "job.yaml", resume=True)
    assert (failed / "calls").read_text() == "a"
    allow(failed)
    assert resumed(failed) == "ab"


def test_a_loaded_table_made_by_other_code_is_not_gone_on_from(tmp_path):
    root = tmp_path.resolve() / "project"
    (root / "code").mkdir(parents=True)
    (root / "code" / "step.py").write_text("def run(orders):\n    return orders\n")
    allow(root)
    (root / "orders.csv").write_text("id\n1\n1\n")
    (root / "job.yaml").write_text(
        "collect:\n  orders: orders.csv\n"
        "transform:\n  made: {python: code/step.py, from: orders}\n"
        "serve:\n"
        "  shop.first: {from: made, mode: append}\n"
        "  shop.second: {from: orders, mode: append, check: {unique: id}}\n"
    )
    with pytest.raises(ValueError, match="Duplicate key"):
        jobs.run(root, root / "job.yaml")
    assert storage.catalog(root).table_exists("shop.first")
    (root / "code" / "step.py").write_text(
        "def run(orders):\n    return orders.slice(0, 1)\n"
    )
    allow(root)
    with pytest.raises(ValueError, match="upstream_changed"):
        jobs.run(root, root / "job.yaml", resume=True)
