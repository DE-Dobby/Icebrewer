"""What holds for the processes which the tests start."""

import subprocess
import sys
from pathlib import Path


def test_a_child_started_elsewhere_runs_this_checkout(tmp_path):
    found = subprocess.run(
        [sys.executable, "-c", "import icebrewer; print(icebrewer.__file__)"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert Path(found).parents[1] == Path(__file__).resolve().parents[1]
