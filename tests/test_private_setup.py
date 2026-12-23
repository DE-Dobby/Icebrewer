"""The shared setup keeps the runner's own profiles out of every test."""

import json
import os
import pwd
import subprocess
import sys
from pathlib import Path

import pytest

from icebrewer.privacy import diagnostic

REAL = pwd.getpwuid(os.getuid()).pw_dir
VARIABLES = ("HOME", "PYICEBERG_HOME", "AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE")
PROFILES = (".aws", ".pyiceberg.yaml")
# Run in a child too: what it is given, and every profile it opens.
WATCH = """
import json, os, sys
opened = []
sys.addaudithook(lambda event, args: event == "open" and opened.append(str(args[0])))
from icebrewer.privacy import diagnostic
from icebrewer import connections
diagnostic("anything")
connections.profiles()
print(json.dumps([{k: os.environ[k] for k in sys.argv[1:]}, opened]))
"""


def real_profiles(paths):
    return [
        p for p in paths if any(p.startswith(os.path.join(REAL, n)) for n in PROFILES)
    ]


@pytest.mark.parametrize("empty_iceberg_home", [False, True])
def test_no_test_reads_the_runners_profiles(tmp_path, monkeypatch, empty_iceberg_home):
    if empty_iceberg_home:
        # PyIceberg then looks in the home directory, which must not be theirs.
        monkeypatch.setenv("PYICEBERG_HOME", str(tmp_path))
    for variable in VARIABLES:
        assert not Path(os.environ[variable]).resolve().is_relative_to(REAL), variable
    assert Path(os.environ["AWS_CONFIG_FILE"]).read_text() == ""
    assert Path(os.environ["AWS_SHARED_CREDENTIALS_FILE"]).read_text() == ""
    done = subprocess.run(
        [sys.executable, "-c", WATCH, *VARIABLES],
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(__file__).resolve().parents[1],
    )
    given, opened = json.loads(done.stdout)
    assert given == {k: os.environ[k] for k in VARIABLES}
    assert any(p.endswith("aws-credentials") for p in opened)
    assert not real_profiles(opened)
    assert diagnostic("anything") == "anything"
