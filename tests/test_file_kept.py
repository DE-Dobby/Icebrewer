"""Saving replaces a file. What the user set on it stays: its mode, its owner
where that can be given, a link, and that it may not be written."""

import os
import stat

import pytest

from history_fake import isolate, project
from icebrewer import connections, job_history as history, memory
from icebrewer import python_assist, python_step
from icebrewer.i18n import translate_error
from icebrewer.pipeline import atomic
from icebrewer.server import request

JOB = "collect:\n  o: orders.csv\nserve:\n  s.t: {from: o, mode: overwrite}\n"


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.parametrize("had", [0o644, 0o664, 0o600])
def test_the_mode_stays(tmp_path, had):
    file = tmp_path / "daily.yaml"
    file.write_text("old")
    file.chmod(had)
    atomic(file, "new")
    assert (file.read_text(), mode(file)) == ("new", had)


@pytest.fixture
def umask():
    before = os.umask(0o022)
    yield
    os.umask(before)


def test_new_files_of_settings_and_state_are_for_their_owner(tmp_path, umask):
    connections.handle(tmp_path, {"action": "noai", "name": "ai"})
    history.save(tmp_path, mode="manual")
    memory.settings(tmp_path, save=True, value="2GB")
    memory.parallel(tmp_path, save=True, value="2")
    new = [p for p in (tmp_path / ".icebrewer").rglob("*") if p.is_file()]
    found = {p.name: mode(p) for p in new if p.suffix in (".json", ".txt")}
    assert {"connections.json", "settings.json", "memory.txt"} <= found.keys()
    assert set(found.values()) == {0o600}, found
    # A job or code file follows the umask.
    atomic(tmp_path / "daily.yaml", "new")
    assert mode(tmp_path / "daily.yaml") == 0o644


def test_a_private_file_is_never_readable_on_the_way(tmp_path, umask):
    file = tmp_path / "settings.json"
    seen = []

    def look():
        seen.extend(mode(p) for p in tmp_path.glob(".write-*"))

    atomic(file, "{}", before_replace=look, private=True)
    atomic(file, "[]", before_replace=look, private=True)
    assert seen == [0o600, 0o600] and mode(file) == 0o600


def test_a_new_file_is_as_any_other_of_the_user(tmp_path):
    (tmp_path / "other").write_text("")
    atomic(tmp_path / "daily.yaml", "new")
    assert mode(tmp_path / "daily.yaml") == mode(tmp_path / "other")


def test_the_owner_is_given_back_where_it_can_be(tmp_path, monkeypatch):
    file = tmp_path / "daily.yaml"
    file.write_text("old")
    given = []

    def chown(path, uid, gid):
        given.append((uid, gid))
        if uid != -1:
            raise PermissionError

    monkeypatch.setattr(os, "chown", chown)
    atomic(file, "new")
    held = file.stat()
    assert given == [(held.st_uid, held.st_gid), (-1, held.st_gid)]


def test_a_link_stays_a_link(tmp_path):
    (tmp_path / "shared").mkdir()
    real = tmp_path / "shared/daily.yaml"
    real.write_text("old")
    link = tmp_path / "daily.yaml"
    link.symlink_to(real)
    atomic(link, "new")
    assert link.is_symlink() and real.read_text() == "new"


def test_a_read_only_file_is_refused_in_both_languages(tmp_path):
    file = tmp_path / "daily.yaml"
    file.write_text("old")
    file.chmod(0o444)
    with pytest.raises(ValueError, match="daily.yaml is read-only") as said:
        atomic(file, "new")
    assert (file.read_text(), mode(file)) == ("old", 0o444)
    assert not list(tmp_path.glob(".write-*"))
    korean = translate_error(str(said.value), "ko")
    assert korean.startswith("daily.yaml 파일은 읽기 전용")


def test_restoring_writes_none_where_one_is_read_only(tmp_path):
    root = project(tmp_path / "shop", text=JOB)
    (root / "other.yaml").write_text(JOB)
    history.record(root)
    first = history.listing(root, "daily")["records"][0]["id"]
    changed = JOB.replace("orders.csv", "new.csv")
    for name in ("daily.yaml", "other.yaml"):
        (root / name).write_text(changed)
    history.record(root)
    (root / "other.yaml").chmod(0o444)
    with pytest.raises(ValueError, match="other.yaml is read-only"):
        history.restore(root, ["daily", "other"], first)
    assert (root / "daily.yaml").read_text() == changed
    assert (root / "other.yaml").read_text() == changed


def test_the_editor_says_that_a_job_file_is_read_only(tmp_path):
    root = project(tmp_path / "shop", text=JOB)
    (root / "orders.csv").write_text("region,amount,status\nn,1,paid\n")
    file = root / "daily.yaml"
    opened = request(file, "open", {"job": {"filename": "daily.yaml"}}, root)
    file.chmod(0o444)
    steps = opened["steps"]
    load = next(s for s in steps.values() if s["type"] == "load")
    load["mode"] = "append"
    body = {
        "job": {"filename": "daily.yaml"},
        "steps": steps,
        "run_date": opened["run_date"],
        "revision": opened["revision"],
        "replace": True,
    }
    with pytest.raises(ValueError, match="daily.yaml is read-only"):
        request(file, "save", body, root)
    assert (file.read_text(), mode(file)) == (JOB, 0o444)


def test_a_code_file_is_kept_as_a_job_file_is(tmp_path):
    root = project(tmp_path / "shop")
    (root / "code").mkdir()
    real = root / "code/step.py"
    real.write_text("old\n")
    real.chmod(0o664)
    before = python_step.digest(real.read_bytes())
    python_assist.save_file(root, root, "code/step.py", "new\n", before)
    assert (real.read_text(), mode(real)) == ("new\n", 0o664)
    real.chmod(0o444)
    with pytest.raises(ValueError, match="step.py is read-only"):
        after = python_step.digest(real.read_bytes())
        python_assist.save_file(root, root, "code/step.py", "more\n", after)
    assert real.read_text() == "new\n"
