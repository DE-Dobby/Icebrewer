import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SOURCE = Path(__file__).parents[1] / "icebrewer"
TEXT_FILES = {"read_text", "write_text", "TextIOWrapper"}
OPENERS = {"open", "fdopen"}
TEMPORARY = {"NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile"}


def locale_dependent(call):
    """Whether a call turns text into bytes in whatever the locale says."""
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    owner = ast.unparse(func.value) if isinstance(func, ast.Attribute) else ""
    keywords = {k.arg: k.value for k in call.keywords}
    if "encoding" in keywords:
        return False
    if name in TEXT_FILES:
        return True
    if name == "read":
        return "parser" in owner and bool(call.args)
    if owner == "subprocess":
        return bool({"text", "universal_newlines"} & set(keywords))
    if owner == "os" or "new_input(" in owner:
        return False
    if name in OPENERS or name in TEMPORARY:
        # Path.open takes the mode first, open() and fdopen() after the file.
        place = 1 if name == "fdopen" or isinstance(func, ast.Name) else 0
        mode = keywords.get("mode")
        if mode is None and name not in TEMPORARY and len(call.args) > place:
            mode = call.args[place]
        if mode is None:
            return name not in TEMPORARY
        return "b" not in ast.unparse(mode)
    return False


def test_every_text_file_is_utf8_whatever_the_locale():
    found = [
        f"{path.name}:{node.lineno}: {ast.unparse(node)[:80]}"
        for path in sorted(SOURCE.glob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and locale_dependent(node)
    ]
    assert not found, "Name the encoding, encoding='utf-8':\n" + "\n".join(found)


LOCALES = ["ko_KR.eucKR", "ko_KR.CP949", "en_US.ISO8859-1"]


def run(folder, name, *args):
    """The command line as a terminal of this locale starts it."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LC_", "PYTHON"))}
    env.update(LANG=name, PYTHONPATH=str(SOURCE.parent), ICEBREWER_CATALOG="local")
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from icebrewer.cli import main; main()",
            "--root",
            str(folder),
            *args,
        ],
        cwd=folder,
        env=env,
        capture_output=True,
        timeout=60,
    )


def available(name):
    env = dict(os.environ, LC_ALL=name)
    code = "import locale; print(locale.getpreferredencoding(False))"
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, encoding="ascii"
    ).stdout
    return out.strip().lower().replace("-", "") not in ("utf8", "usascii", "")


@pytest.mark.parametrize("name", LOCALES)
def test_a_good_run_stays_good_in_any_locale(tmp_path, name):
    if not available(name):
        pytest.skip(f"No locale {name} here")
    (tmp_path / "o.csv").write_text("id,city\n1,경기\n2,부산\n", encoding="utf-8")
    (tmp_path / "j.yaml").write_text(
        "version: 1\n"
        "collect:\n  o: {path: o.csv}\n"
        "transform:\n  seoul: {from: o, filter: \"city = '경기'\"}\n"
        "serve:\n  s.t: {from: seoul, mode: overwrite}\n",
        encoding="utf-8",
    )
    for lang in ("en", "ko"):
        args = ("--lang", lang)
        done = run(tmp_path, name, *args, "run", "j.yaml")
        assert done.returncode == 0, done.stderr.decode(errors="replace")
        for command in (("lineage", "j.yaml"), ("logs", "j"), ("verify", "j.yaml")):
            done = run(tmp_path, name, *args, *command)
            assert done.returncode == 0, done.stderr.decode(errors="replace")
    done = run(tmp_path, name, "run", "j.yaml", "--json")
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    report = json.loads(done.stdout.decode("ascii"))
    assert [v["rows"] for v in report["steps"].values() if v.get("table") == "s.t"] == [
        1
    ]


@pytest.mark.parametrize(
    "command", [["run", "j.yaml", "--json"], ["verify", "j.yaml"], ["--help"]]
)
def test_a_reader_which_leaves_early_changes_nothing(tmp_path, command):
    (tmp_path / "o.csv").write_text("id\n1\n", encoding="utf-8")
    (tmp_path / "j.yaml").write_text(
        "collect: {o: o.csv}\nserve:\n  s.t: {from: o, mode: overwrite}\n",
        encoding="utf-8",
    )
    read, write = os.pipe()
    os.close(read)
    code = "from icebrewer.cli import main; main()"
    done = subprocess.run(
        [sys.executable, "-c", code, *command],
        cwd=tmp_path,
        env=dict(os.environ, PYTHONPATH=str(SOURCE.parent), ICEBREWER_CATALOG="local"),
        stdout=write,
        stderr=subprocess.PIPE,
        timeout=60,
    )
    os.close(write)
    assert done.returncode == 0, done.stderr.decode()
    assert b"BrokenPipe" not in done.stderr


@pytest.mark.parametrize("closed", [">&-", ">/dev/null 2>&-", ">&- 2>&- <&-"])
@pytest.mark.parametrize("source, status", [("o.csv", 0), ("none.csv", 1)])
def test_a_closed_output_changes_nothing(tmp_path, closed, source, status):
    (tmp_path / "o.csv").write_text("id\n1\n", encoding="utf-8")
    (tmp_path / "j.yaml").write_text(
        f"collect: {{o: {source}}}\nserve:\n  s.t: {{from: o, mode: overwrite}}\n",
        encoding="utf-8",
    )
    code = "from icebrewer.cli import main; main()"
    done = subprocess.run(
        ["sh", "-c", f'exec "$0" -c "$1" run j.yaml {closed}', sys.executable, code],
        cwd=tmp_path,
        env=dict(os.environ, PYTHONPATH=str(SOURCE.parent), ICEBREWER_CATALOG="local"),
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == status, done.stderr.decode()
    assert b"Traceback" not in done.stderr
