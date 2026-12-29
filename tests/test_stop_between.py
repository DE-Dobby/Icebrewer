"""A Stop which falls between the two tables of a job."""

import os
import subprocess

import pytest

from icebrewer import jobs, memory
from test_review_joined import two_loads
from test_turns import RUN, line, root, table  # noqa: F401


@pytest.mark.parametrize("steps_at_once", [1, 2])
def test_one_table_is_loaded_whole_and_the_run_says_which(
    root, tmp_path, monkeypatch, steps_at_once  # noqa: F811
):
    path = two_loads(root)
    memory.parallel(root, save=True, value=str(steps_at_once))
    jobs.run(root, path)
    # Stop arrives in the instant before the second table is replaced.
    patched = tmp_path / "patched"
    patched.mkdir()
    (patched / "sitecustomize.py").write_text(
        "from icebrewer import turns\nold = turns.heed\nasked = []\n"
        "def heed():\n"
        "    asked.append(1)\n"
        "    if len(asked) == 2:\n"
        "        turns.act('stop', turns.active.get().id)\n"
        "    return old()\n"
        "turns.heed = heed\n"
    )
    paths = os.pathsep.join(filter(None, (str(patched), os.environ.get("PYTHONPATH"))))
    monkeypatch.setenv("PYTHONPATH", paths)
    done = subprocess.run(
        [*RUN, "--root", str(root), "run", str(path)], capture_output=True, timeout=60
    )
    assert done.returncode, done.stderr
    counts = {name: table(root, name) for name in "bc"}
    assert sorted(counts.values()) == [1, 2], counts
    last = jobs.logs(root, "b", latest=True)[0]
    assert last["status"] == "partial" and last["interrupted"]
    loads = {s["table"]: s for s in last["steps"].values() if s.get("table")}
    for name, count in counts.items():
        step = loads["shop." + name]
        if count == 2:
            assert step["status"] == "done" and step["committed"] == 2, step
        else:
            assert step["status"] == "failed", step
            assert step["failure_code"] == "interrupted", step
