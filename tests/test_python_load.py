"""A job without a Python step does not pay for the module which runs one."""

import os
import subprocess
import sys
from pathlib import Path

CALL = """import sys
from icebrewer import cli
sys.argv = ['icebrewer', *sys.argv[1:]]
cli.main()
assert 'icebrewer.python_step' not in sys.modules, 'python_step was loaded'
"""


def test_a_job_without_a_python_step_does_not_load_it(tmp_path):
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    (tmp_path / "job.yaml").write_text(
        "collect:\n  orders: orders.csv\n"
        "transform:\n  made: {sql: select * from orders, from: orders}\n"
        "serve:\n  shop.out: {from: made, mode: overwrite}\n"
    )
    for command in (
        ["verify", "job.yaml"],
        ["apply", "job.yaml"],
        ["run", "job"],
        ["run", "job"],
        ["list"],
    ):
        done = subprocess.run(
            [sys.executable, "-c", CALL, *command],
            cwd=tmp_path,
            # The Icebrewer under test, not another which is installed.
            env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])),
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert done.returncode == 0, (command, done.stderr[-2000:])
