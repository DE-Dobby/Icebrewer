"""Python helper files which the code of a step imports: recorded, compared and
restored with the job, and never run to find them."""

import os
import sys

import pytest

from history_fake import git, isolate, project, records, save
from icebrewer import history_imports, job_diff, job_history as history
from icebrewer.cli import main

JOB = """name: Daily
collect:
  orders: orders.csv
transform:
  typed:
    python: code/kind.py
    from: [orders]
serve:
  demo.sales:
    from: typed
    mode: overwrite
"""
STEP = """import pyarrow as pa
from helpers import shout
from lib import names


def run(table):
    return table
"""


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path):
    folder = project(tmp_path / "shop", text=JOB)
    write(folder, "code/kind.py", STEP)
    write(folder, "code/helpers.py", "from lib.deep import one\n\nshout = 1\n")
    write(folder, "code/lib/__init__.py", "")
    write(folder, "code/lib/names.py", "from . import deep\n")
    write(folder, "code/lib/deep.py", "one = 1\n")
    write(folder, "code/unused.py", "x = 1\n")
    return folder


HELPERS = [
    "code/helpers.py",
    "code/lib/__init__.py",
    "code/lib/deep.py",
    "code/lib/names.py",
]


def tree(root, rev="main"):
    return git(root, "ls-tree", "-r", "--name-only", rev).splitlines()


def test_what_a_step_imports_is_recorded(root):
    save(root)
    assert tree(root) == [
        ".gitignore",
        *["code/helpers.py", "code/kind.py"],
        *["code/lib/__init__.py", "code/lib/deep.py", "code/lib/names.py"],
        "daily.yaml",
    ]
    assert history.status(root)["unfound"] == {}
    assert history.read(root, "daily", records(root)[0]["id"])["code"].keys() == {
        "code/kind.py",
        *HELPERS,
    }


def test_a_changed_helper_is_seen_and_restored(root):
    save(root)
    write(root, "code/lib/deep.py", "one = 2\n")
    assert history.status(root)["unrecorded"] == ["daily"]
    found = history.compare(root, "daily")
    assert [f["path"] for f in found["files"]] == ["code/lib/deep.py"]
    save(root)
    newest, first = records(root)
    assert newest["counts"]["lines_added"] == newest["counts"]["lines_removed"] == 1
    preview = history.restore_preview(root, ["daily"], first["id"])
    assert preview["helpers"] == [
        dict(path=path, restored=True, jobs=[]) for path in HELPERS
    ]
    history.restore(root, ["daily"], first["id"], preview["expect"])
    assert (root / "code/lib/deep.py").read_text() == "one = 1\n"


def test_a_helper_which_is_gone_comes_back(root):
    save(root)
    first = records(root)[0]["id"]
    write(root, "code/kind.py", "def run(table):\n    return table\n")
    write(root, "code/new.py", "y = 1\n")
    write(root, "code/helpers.py", "changed = 1\n")
    (root / "code/lib/deep.py").unlink()
    write(root, "code/kind.py", "import new\n\n\ndef run(table):\n    return table\n")
    save(root)
    preview = history.restore_preview(root, ["daily"], first)
    # The helper which only the job of now has is named, and stays.
    assert dict(path="code/new.py", restored=False, jobs=[]) in preview["helpers"]
    history.restore(root, ["daily"], first, preview["expect"])
    assert (root / "code/lib/deep.py").read_text() == "one = 1\n"
    assert (root / "code/helpers.py").read_text().startswith("from lib.deep")
    assert (root / "code/new.py").read_text() == "y = 1\n"


def test_a_helper_of_two_jobs(root):
    write(root, "weekly.yaml", JOB.replace("Daily", "Weekly").replace("kind", "week"))
    write(root, "code/week.py", "import helpers\n\n\ndef run(table):\n    return table\n")
    save(root)
    save(root, name="weekly.yaml", job="weekly")
    first = records(root)[0]["id"]
    week = records(root, "weekly")[0]["id"]
    write(root, "code/helpers.py", "from lib.deep import one\n\nshout = 2\n")
    save(root)
    preview = history.restore_preview(root, ["daily"], first)
    used = {item["path"]: item["jobs"] for item in preview["helpers"]}
    assert used["code/helpers.py"] == ["weekly"]
    assert used["code/lib/deep.py"] == ["weekly"]
    assert used["code/lib/names.py"] == []
    assert "code/helpers.py" in preview["shared_code"]
    # Restored together, the one does not stand in the way of the other.
    preview = history.restore_preview(root, ["daily", "weekly"], week)
    assert all(item["jobs"] == [] for item in preview["helpers"])
    done = history.restore(root, ["daily", "weekly"], week, preview["expect"])
    assert done["restored"] == ["daily", "weekly"]
    assert (root / "code/helpers.py").read_text().endswith("shout = 1\n")


def test_what_cannot_be_followed_is_said(root, capsys, monkeypatch):
    write(
        root,
        "code/kind.py",
        "import importlib\nimport sys\nimport nowhere_to_be_found\n"
        "from os import path\nfrom icebrewer import Column\nimport fast\n\n\n"
        "def run(table):\n"
        "    sys.path.append('..')\n"
        "    return importlib.import_module('helpers')\n",
    )
    (root / "code/fast.so").write_bytes(b"\0")
    save(root)
    said = history.status(root)["unfound"]["daily"]
    assert {(item["name"], item["why"]) for item in said} == {
        ("nowhere_to_be_found", "missing"),
        ("fast", "compiled"),
        ("sys.path", "dynamic"),
        ("import_module", "dynamic"),
    }
    assert tree(root) == [".gitignore", "code/kind.py", "daily.yaml"]
    first = records(root)[0]["id"]
    assert history.compare(root, "daily", after=first)["unfound"] == said
    preview = history.restore_preview(root, ["daily"], first)
    assert preview["unfound"]["daily"] == said
    monkeypatch.chdir(root)
    monkeypatch.setattr(sys, "argv", ["icebrewer", "changes", "status"])
    main()
    assert "nowhere_to_be_found may leave files out" in capsys.readouterr().out


def test_nothing_is_run_to_find_imports(root):
    write(root, "code/helpers.py", "open('ran', 'w').close()\n")
    write(root, "code/kind.py", "import helpers\nraise SystemExit('ran')\n")
    save(root)
    assert "code/helpers.py" in tree(root)
    assert not (root / "ran").exists() and not (root / "code/ran").exists()


@pytest.mark.parametrize("folder", [False, True])
def test_a_link_to_outside_is_not_recorded(root, tmp_path, folder):
    outside = tmp_path / "outside"
    write(outside, "__init__.py", "kept_out = 1\n")
    write(root, "code/kind.py", "import linked\n")
    if folder:
        (root / "code/linked").symlink_to(outside)
    else:
        (root / "code/linked.py").symlink_to(outside / "__init__.py")
    save(root)
    assert tree(root) == [".gitignore", "code/kind.py", "daily.yaml"]
    assert [i["why"] for i in history.status(root)["unfound"]["daily"]] == ["refused"]


def test_a_helper_with_a_key_stops_the_record(root):
    write(root, "code/helpers.py", "password = 'hunter2hunter2'\n")
    save(root)
    assert history.status(root)["refused"] == {"daily": "code/helpers.py"}
    assert not (root / ".git").exists() or not git(root, "branch", "--list")
    with pytest.raises(ValueError, match="code/helpers.py line 1 looks like"):
        history.record(root)


def test_a_large_helper_is_said(root):
    write(root, "code/helpers.py", "#" * (history.LARGEST + 1))
    save(root)
    assert "code/helpers.py" not in tree(root)
    assert history.status(root)["unfound"]["daily"][0]["why"] == "refused"


def test_a_restore_does_not_write_through_a_link(root, tmp_path):
    save(root)
    first = records(root)[0]["id"]
    outside = tmp_path / "outside"
    write(outside, "deep.py", "one = 'theirs'\n")
    write(outside, "names.py", "")
    write(outside, "__init__.py", "")
    os.rename(root / "code/lib", root / "code/was")
    (root / "code/lib").symlink_to(outside)
    with pytest.raises(ValueError):
        preview = history.restore_preview(root, ["daily"], first)
        history.restore(root, ["daily"], first, preview["expect"])
    assert (outside / "deep.py").read_text() == "one = 'theirs'\n"


@pytest.mark.parametrize(
    "source, found",
    [
        (
            "import helpers as h",
            [
                "code/helpers.py",
                "code/lib/__init__.py",
                "code/lib/deep.py",
            ],
        ),
        ("def run(t):\n    from lib import deep", ["code/lib/__init__.py", "code/lib/deep.py"]),
        ("import lib.deep", ["code/lib/__init__.py", "code/lib/deep.py"]),
        ("import space.inner", ["code/space/inner.py"]),
        ("import Helpers", []),
    ],
)
def test_where_imports_are_looked_for(root, source, found):
    write(root, "code/kind.py", source)
    write(root, "code/space/inner.py", "")
    disk = history_imports.Disk(root, history.LARGEST)
    helpers = history_imports.follow(disk, "code/kind.py")[0]
    assert sorted(set(helpers) - {"code/lib/names.py"}) == found


def test_a_changed_helper_changes_the_step_of_its_code():
    text = """name: d
collect:
  orders: orders.csv
transform:
  t:
    from: orders
    sql: code/q.sql
serve:
  demo.x:
    from: t
    mode: overwrite
"""
    found = job_diff.compare(
        text,
        text,
        code_before={"code/q.sql": "select 1", "code/h.py": "1"},
        code_after={"code/q.sql": "select 1", "code/h.py": "2"},
        uses={"code/q.sql": {"code/h.py"}},
    )
    assert [item["code"] for item in found["changed"]] == [["code/h.py"]]
