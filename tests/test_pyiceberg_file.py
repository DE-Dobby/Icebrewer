"""A PyIceberg file which cannot be read, in a home folder of the test."""

import json
import os
import subprocess
import sys

import pytest

SECRET = "hunter2-not-to-be-shown"
BROKEN = f"catalog:\n  lake:\n    password: {SECRET}\n   uri: x\n"


def command(tmp_path, *args, home=None):
    for name in ("home", "own", "work"):
        (tmp_path / name).mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYICEBERG")}
    env.update(HOME=str(tmp_path / "home"))
    env.pop("ICEBREWER_LANG", None)
    if home:
        env["PYICEBERG_HOME"] = str(tmp_path / home)
    return subprocess.run(
        [sys.executable, "-c", "from icebrewer.cli import main; main()", *args],
        cwd=tmp_path / "work",
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize("folder", ["own", "home", "work"])
def test_the_broken_file_is_named_with_its_line_and_no_content(tmp_path, folder):
    (tmp_path / folder).mkdir()
    path = tmp_path / folder / ".pyiceberg.yaml"
    path.write_text(BROKEN)
    home = "own" if folder == "own" else None
    done = command(tmp_path, "list", home=home)
    assert done.returncode == 1
    assert len(done.stderr.strip().splitlines()) == 1
    assert str(path.resolve()) in done.stderr
    assert "line 4 is not valid YAML" in done.stderr
    assert SECRET not in done.stdout + done.stderr
    korean = command(tmp_path, "list", "--lang", "ko", home=home)
    assert "4번째 줄" in korean.stderr
    machine = command(tmp_path, "list", "--json", home=home)
    assert machine.returncode == 1
    assert "line 4" in json.loads(machine.stdout)["error"]
    assert SECRET not in machine.stdout + machine.stderr


@pytest.mark.parametrize(
    "content, said",
    [
        (f"- {SECRET}\n".encode(), "no list of settings by name"),
        (b"", "no list of settings by name"),
        (f"password: {SECRET} \xff\n".encode("latin-1"), "not UTF-8"),
        (None, "may not be read"),
    ],
)
def test_other_files_which_cannot_be_used(tmp_path, content, said):
    (tmp_path / "home").mkdir()
    path = tmp_path / "home" / ".pyiceberg.yaml"
    path.write_bytes(content if content is not None else b"a: 1\n")
    if content is None:
        path.chmod(0)
        if os.access(path, os.R_OK):
            pytest.skip("this user reads every file")
    done = command(tmp_path, "list")
    assert done.returncode == 1
    assert len(done.stderr.strip().splitlines()) == 1
    assert str(path.resolve()) in done.stderr and said in done.stderr
    assert SECRET not in done.stdout + done.stderr
