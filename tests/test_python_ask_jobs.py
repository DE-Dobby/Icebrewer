"""The Python question is about every job which a press runs, as it will run."""

import pytest

from icebrewer import i18n, jobs, python_assist, python_consent
from test_python_step import SAME, job as python_job, own_switch, serving, write  # noqa: F401
from test_turns import line, root  # noqa: F401


def plain(root, name, after="", extra=""):  # noqa: F811
    (root / f"{name}.csv").write_text("id\n1\n")
    path = root / f"{name}.yaml"
    path.write_text(
        after + extra + f"collect:\n  source: {name}.csv\n"
        f"serve:\n  shop.{name}: {{from: source, mode: overwrite}}\n"
    )
    return path


def chain(root, extra=""):  # noqa: F811
    """The job "first", and after it one with a Python step."""
    write(root, SAME)
    child = python_job(root)
    child.write_text("after: [first]\n" + extra + child.read_text())
    first = plain(root, "first", extra=extra)
    jobs.apply(root, first)
    jobs.apply(root, child)
    return first, child


def files(said):
    return [f["path"] for f in said["python_ask"]["files"]]


def test_a_job_after_the_one_which_is_run_is_asked_about(root):  # noqa: F811
    chain(root)
    revision = jobs.applied(jobs.lookup(root, "first"))
    with serving(root, None) as post:
        said = post("/start", dict(job="first", revision=revision, ask_python=True,
                                   run_id="a" * 32, detach=True))
        assert "python_ask" in said, said
        assert files(said) == ["code/step.py"]
        assert not jobs.logs(root, "first")


@pytest.mark.parametrize("route, body", [
    ("/run", dict(job={"filename": "first.yaml"}, steps={}, detach=True, run_id="a" * 32)),
    ("/run", dict(job="first", steps={}, resume=True, detach=True, run_id="a" * 32)),
    ("/resume_run", dict(job="first", run_id="a" * 32)),
    ("/resume_all", dict(run_id="a" * 32)),
])
def test_every_way_to_run_asks_about_the_job_which_follows(root, route, body):  # noqa: F811
    chain(root)
    with serving(root, None) as post:
        said = post(route, dict(body, ask_python=True))
    assert "python_ask" in said, said
    assert files(said) == ["code/step.py"]


def test_a_range_of_dates_asks_about_the_job_which_follows(root):  # noqa: F811
    chain(root, extra="run_date: {days_ago: 1}\n")
    with serving(root, None) as post:
        said = post("/range_start", {"job": "first", "from": "2026-01-01",
                                     "to": "2026-01-02", "ask_python": True})
    assert "python_ask" in said, said


def test_a_preview_asks_about_its_own_job_alone(root):  # noqa: F811
    chain(root)
    with serving(root, None) as post:
        said = post("/flow", dict(job="first", steps={}, ask_python=True, seq=1))
    assert "python_ask" not in said, said


def test_run_all_asks_although_one_job_file_was_moved(root):  # noqa: F811
    write(root, SAME)
    child = python_job(root)
    jobs.apply(root, child)
    other = plain(root, "other")
    jobs.apply(root, other)
    other.rename(root / "moved.txt")  # Run all still runs what is registered.
    child.rename(root / "moved2.txt")
    with serving(root, None) as post:
        said = post("/run_all", dict(ask_python=True))
    assert "python_ask" in said, said
    assert files(said) == ["code/step.py"]
    asked = said["python_ask"]
    assert asked["files"][0]["jobs"] == [child.name]
    for name in (other.name, child.name):
        assert i18n.strings("en")["pyAskMoved"].format(file=name) in asked["problems"]
    # Only what was shown is allowed.
    python_consent.enable(root, {f["path"]: f["sha256"] for f in asked["files"]})
    assert python_consent.read(root)["approved"].keys() == {"code/step.py"}


def test_run_all_reads_what_it_runs_and_not_the_file(root):  # noqa: F811
    write(root, SAME)
    child = python_job(root)
    jobs.apply(root, child)
    # An edit which was not registered takes the step out of the file only.
    other = plain(root, "other")
    child.write_text(other.read_text())
    with serving(root, None) as post:
        said = post("/run_all", dict(ask_python=True))
    assert "python_ask" in said, said


def test_a_job_which_cannot_be_read_is_named_and_the_rest_asked_about(root):  # noqa: F811
    write(root, SAME)
    jobs.apply(root, python_job(root))
    other = plain(root, "other")
    jobs.apply(root, other)
    with jobs.database(root) as db:
        db.execute("UPDATE jobs SET version='collect: [' WHERE id='other'")
    with serving(root, None) as post:
        said = post("/run_all", dict(ask_python=True))
    assert files(said) == ["code/step.py"]
    named = i18n.strings("en")["pyAskUnread"].format(file=other.name)
    assert named in said["python_ask"]["problems"]


def test_a_job_is_named_under_the_code_which_it_runs_and_no_other(root):  # noqa: F811
    write(root, SAME, "code/alone.py")
    write(root, "import shared\nfrom pkg import util\n" + SAME, "code/step.py")
    write(root, "from . import deep\n", "code/pkg/__init__.py")
    for name in ("shared", "pkg/util", "pkg/deep", "unused"):
        write(root, "", f"code/{name}.py")
    child = python_job(root)
    other = root / "other.yaml"
    other.write_text(
        child.read_text().replace("code/step.py", "code/alone.py")
        .replace("shop.out", "shop.other")
    )
    jobs.apply(root, child)
    jobs.apply(root, other)
    with serving(root, None) as post:
        said = post("/run_all", dict(run_id="a" * 32, ask_python=True))["python_ask"]
    used = {f["path"]: f["jobs"] for f in said["files"]}
    mine = ["code/step.py", "code/shared.py", "code/pkg/__init__.py",
            "code/pkg/util.py", "code/pkg/deep.py"]
    assert used == dict.fromkeys(mine, [child.name]) | {
        "code/alone.py": [other.name],
        # Allowed with them, so it is asked about, and said to be used by none.
        "code/unused.py": [],
    }
    assert {f["path"]: f["jobs"] for f in python_assist.files(root)[0]} == used
