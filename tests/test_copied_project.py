"""A copied project still uses the tables of the folder it came from."""

import shutil
import subprocess
import sys
from urllib.request import urlopen

import pytest
import test_editor_menus as menus

from icebrewer import jobs

browser = menus.browser  # The fixture of the editor tests.

CLI = "import sys;from icebrewer.cli import main;sys.exit(main())"


def ib(root, *args, lang="en"):
    done = subprocess.run(
        [sys.executable, "-c", CLI, "--root", str(root), "--lang", lang, *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return done.returncode, done.stderr


@pytest.fixture
def original(tmp_path):
    root = tmp_path / "@@orig <b>"  # Shown as it is in the editor.
    root.mkdir()
    (root / "s.csv").write_text("id\n1\n")
    (root / "j.yaml").write_text(
        "collect: {s: s.csv}\nserve:\n  t.a: {from: s, mode: overwrite}\n"
    )
    assert ib(root, "apply", "j.yaml")[0] == 0
    assert ib(root, "run", "j")[0] == 0
    return root


def copy(original, name="copy", ignore=None):
    root = original.parent / name
    shutil.copytree(original, root, ignore=ignore)
    return root


def test_run_in_a_copy_warns_once_and_names_the_original(original):
    root = copy(original)
    code, err = ib(root, "run", "j")
    assert code == 0, err  # No refusal.
    assert err.count(f"This project is a copy of {original}.") == 1
    assert "deleting that folder breaks the tables here" in err
    assert f"Job j reads {original / 'j.yaml'}," in err
    assert f"icebrewer apply {root / 'j.yaml'}." in err
    # Read from the copy itself, the job file is this project's.
    err = ib(root, "run", "j.yaml")[1]
    assert f"copy of {original}." in err
    assert "Job j reads" not in err
    assert "복사본이에요" in ib(root, "run", "j", lang="ko")[1]


def test_a_job_which_has_not_run_names_the_file_of_the_original(tmp_path):
    root = tmp_path / "new"
    root.mkdir()
    (root / "s.csv").write_text("id\n1\n")
    (root / "j.yaml").write_text(
        "collect: {s: s.csv}\nserve:\n  t.a: {from: s, mode: overwrite}\n"
    )
    assert ib(root, "apply", "j.yaml")[0] == 0
    err = ib(copy(root), "run", "j")[1]
    assert f"Job j reads {root / 'j.yaml'}," in err


def test_no_warning_without_a_copy(original):
    link = original.parent / "link"
    link.symlink_to(original)
    bare = copy(original, "bare", shutil.ignore_patterns(".icebrewer"))
    assert ib(bare, "apply", "j.yaml")[0] == 0
    for root in (original, link, bare):
        assert jobs.copy_warnings(root, "en") == [], root
        assert "copy" not in ib(root, "run", "j")[1]


def test_a_moved_project_is_named_as_such(original):
    moved = original.rename(original.parent / "moved")
    warnings = jobs.copy_warnings(moved, "en")
    assert warnings[0].startswith(f"This project was moved from {original}.")
    assert f"The file of job j, {original / 'j.yaml'}, is not there." in warnings[1]
    assert not any("is a copy" in w for w in warnings)
    code, err = ib(moved, "run", "j")
    assert code == 1
    assert err.count("This project was moved from") == 1
    assert "is not there" not in err


def test_the_editor_names_a_job_file_which_is_not_there(original):
    (original / "j.yaml").unlink()
    assert jobs.copy_warnings(original, "en", "j") == []
    [warning] = jobs.copy_warnings(original, "en")
    assert "icebrewer delete j" in warning


def test_the_editor_says_that_the_project_is_a_copy(original, browser):
    root = copy(original)
    with subprocess.Popen(
        [sys.executable, "-c", CLI, "--root", str(root), "ui", "--port", "0"],
        stdout=subprocess.PIPE,
        text=True,
    ) as editor:
        try:
            url = editor.stdout.readline().strip()
            page = browser.new_page()
            for route in ("jobs", "?job=j"):
                page.goto(url + route)
                notice = page.locator("#copyNotice")
                assert notice.count() == 1 and notice.is_visible()
                assert f"This project is a copy of {original}." in notice.inner_text()
            page.close()
        finally:
            editor.terminate()


def test_only_the_jobs_page_names_a_job_file_which_is_not_there(original):
    (original / "j.yaml").unlink()
    with subprocess.Popen(
        [sys.executable, "-c", CLI, "--root", str(original), "ui", "--port", "0"],
        stdout=subprocess.PIPE,
        text=True,
    ) as editor:
        try:
            url = editor.stdout.readline().strip()
            for route, named in (("jobs", True), ("?job=j", False), ("", False)):
                with urlopen(url + route, timeout=30) as response:
                    assert ("is not there" in response.read().decode()) is named, route
        finally:
            editor.terminate()
