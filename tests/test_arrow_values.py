"""The same values whether pandas is installed or not."""

import json
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import arrow_values

# Runs a job which holds every kind of value pandas would answer differently,
# and prints what the screens get and what the table holds.
_PROGRAM = """
import json, os, pathlib, sys
from icebrewer import jobs, preview, storage
root = pathlib.Path(sys.argv[1])
os.chdir(root)
seen = preview.run(root, root / "job.yaml", 10)
done = jobs.run(root, root / "job.yaml")
table = storage.catalog(root).load_table("shop.out").scan().to_arrow()
print(json.dumps(dict(
    pandas="pandas" in sys.modules,
    ok=seen["ok"],
    errors=seen["errors"],
    preview={k: repr(v.get("preview")) for k, v in seen["steps"].items()},
    run={k: repr(v.get("preview")) for k, v in done["steps"].items()},
    table=repr(table.to_pylist()),
    schema=str(table.schema),
)))
"""


def outcome(folder, hidden):
    """What a fresh process says, with pandas out of reach where ``hidden``."""
    project = folder / ("without" if hidden else "with")
    project.mkdir()
    at = pa.array([1_700_000_000_123_456_000, None], pa.timestamp("ns"))
    pq.write_table(pa.table({"id": [1, 2], "at": at}), project / "in.parquet")
    (project / "job.yaml").write_text(
        "collect:\n  a: in.parquet\n"
        "transform:\n"
        "  made:\n"
        "    sql: |\n"
        "      SELECT id, at, CAST('1999-02-01' AS TIMESTAMP) AS day,\n"
        "             at - CAST('2020-01-01' AS TIMESTAMP) AS since FROM a\n"
        "    from: a\n"
        "serve:\n  shop.out: {from: made, mode: overwrite, skip: [since]}\n"
    )
    program = _PROGRAM
    if hidden:
        program = "import sys\nsys.modules['pandas'] = None\n" + program
    done = subprocess.run(
        [sys.executable, "-c", program, str(project)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout.splitlines()[-1])


def test_a_job_gives_the_same_with_and_without_pandas(tmp_path):
    pytest.importorskip("pandas")
    there, gone = outcome(tmp_path, False), outcome(tmp_path, True)
    there.pop("pandas")
    gone.pop("pandas")
    assert there["ok"], there["errors"]
    assert there == gone
    assert "Timestamp(" not in there["preview"]["made"]
    assert "Timedelta(" not in there["preview"]["made"]


def test_arrow_answers_without_pandas(tmp_path):
    program = (
        "from icebrewer import engine\n"
        "import pyarrow as pa\n"
        "print(type(pa.scalar(1000, pa.timestamp('ns')).as_py()).__name__,"
        " type(pa.scalar(1000, pa.duration('ns')).as_py()).__name__)\n"
    )
    # Also where the host imported pyarrow before this package.
    for first in ("", "import pyarrow\n"):
        done = subprocess.run(
            [sys.executable, "-c", first + program],
            capture_output=True,
            text=True,
            check=True,
        )
        assert done.stdout == "datetime timedelta\n"


def test_times_finer_than_a_microsecond_are_shown_as_text():
    fine = pa.table(
        {
            "at": pa.array([1_700_000_000_123_456_789], pa.timestamp("ns")),
            "for": pa.array([1], pa.duration("ns")),
            "n": [1],
        }
    )
    shown = arrow_values.readable(fine).to_pylist()
    assert shown == [{"at": "2023-11-14 22:13:20.123456789", "for": 1, "n": 1}]
    coarse = pa.table({"at": pa.array([1000], pa.timestamp("ns"))})
    assert arrow_values.readable(coarse) is coarse
