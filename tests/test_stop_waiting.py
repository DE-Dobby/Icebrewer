"""What has not begun to write does not begin after a Stop, wherever it waits;
a write under way is finished; and what was loaded is said."""

import os
import signal
import subprocess
import sys
import time
from uuid import uuid4

import pytest

from icebrewer import budget, i18n, jobs, storage, turns
from test_day_range import DAYS, job, rows, expected  # noqa: F401
from test_stop_runs import a_range, day_at, line, load, ranged, serve  # noqa: F401

# After the write of a table has begun and before it is over.
COMMIT = (
    "    inner = commit\n"
    "    def commit():\n"
    "        inner()\n"
    "        time.sleep(3)\n"
)
# One table takes long before it is written.
SLOW_NEXT = "    time.sleep(8 if name.endswith('next') else 0)\n"


@pytest.fixture
def one_at_a_time(line):  # noqa: F811
    budget.choose("custom", 4 << 30, 1)


def plain(tmp_path, name, after=(), mode="overwrite"):
    (tmp_path / f"{name}.csv").write_text("id\n1\n")
    path = tmp_path / f"{name}.yaml"
    path.write_text(
        f"after: {list(after)}\ncollect:\n  o: {name}.csv\n"
        f"serve:\n  shop.{name}: {{from: o, mode: {mode}}}\n"
    )
    jobs.apply(tmp_path, path)


def count(tmp_path, name):
    try:
        return storage.catalog(tmp_path).load_table(f"shop.{name}").scan().count()
    except Exception as exc:
        if type(exc).__name__ not in ("NoSuchTableError", "NoSuchNamespaceError"):
            raise
        return 0


def start(server, tmp_path, name, **more):
    revision = jobs.applied(jobs.lookup(tmp_path, name))
    server.post(
        "start", job=name, revision=revision, run_id=uuid4().hex, detach=True, **more
    )


def stop(server, name):
    entry = server.until(lambda: server.entry(name))
    assert "error" not in server.post("line", op="stop", id=entry["id"])


def waits(server, name):
    return server.until(
        lambda: (e := server.entry(name)) and e.get("place") and e
    )


def range_over(server):
    found = server.until(lambda: (r := ranged(server))["status"] != "running" and r)
    server.until(server.over)
    return found


def statuses(found):
    return [d["status"] for d in found["days"]]


@pytest.mark.parametrize("moment", [0, 0.5, 1.5])
def test_a_day_which_waits_in_line_is_taken_out_by_the_stop_of_its_range(
    tmp_path, serve, load, one_at_a_time, moment  # noqa: F811
):
    jobs.apply(tmp_path, job(tmp_path))
    plain(tmp_path, "other")
    plain(tmp_path, "later")
    server = serve()
    start(server, tmp_path, "other")
    server.until(lambda: server.entry("other"))
    key = server.post(
        "range_start", job="daily", **{"from": DAYS[0], "to": DAYS[-1]}
    )["range"]["id"]
    waits(server, "daily")
    start(server, tmp_path, "later")
    time.sleep(moment)
    server.post("range_stop", job="daily", id=key)
    found = range_over(server)
    assert found["status"] == "stopped" and statuses(found) == ["notrun"] * 3, found
    # The others go on.
    assert count(tmp_path, "other") == count(tmp_path, "later") == 1
    assert jobs.logs(tmp_path, "daily") == []


@pytest.mark.parametrize("moment", [0, 1])
def test_a_day_which_has_not_begun_to_write_is_not_written(
    tmp_path, serve, load, moment  # noqa: F811
):
    server, key = a_range(tmp_path, serve)
    day_at(server, 0, "success")
    day_at(server, 1, "running")
    time.sleep(moment)
    server.post("range_stop", job="daily", id=key)
    found = range_over(server)
    assert statuses(found) == ["success", "notrun", "notrun"], found
    assert rows(tmp_path) == expected(DAYS[:1])


@pytest.mark.parametrize("button", ["range", "line"])
def test_a_write_under_way_is_finished_and_no_other_begins(
    tmp_path, serve, load, button  # noqa: F811
):
    jobs.apply(tmp_path, job(tmp_path))
    server = serve(COMMIT)
    key = server.post(
        "range_start", job="daily", **{"from": DAYS[0], "to": DAYS[-1]}
    )["range"]["id"]
    entry = server.until(
        lambda: (e := server.entry()) and e.get("writing") is not False and e
    )
    server.until(lambda: rows(tmp_path))
    if button == "range":
        server.post("range_stop", job="daily", id=key)
        said = ranged(server)
        assert said["writing"] and said["stopping"], said
    else:
        server.post("line", op="stop", id=entry["id"])
    found = range_over(server)
    assert statuses(found) == ["success", "notrun", "notrun"], found
    assert rows(tmp_path) == expected(DAYS[:1])
    assert jobs.logs(tmp_path, "daily", latest=True)[0]["status"] == "success"


def follower(tmp_path):
    jobs.apply(tmp_path, job(tmp_path))
    path = tmp_path / "next.yaml"
    path.write_text(
        "after: [daily]\nrun_date: {days_ago: 1}\ncollect:\n"
        "  o: orders_{run_date}.csv\n"
        "serve:\n  shop.next: {from: o, mode: overwrite}\n"
    )
    jobs.apply(tmp_path, path)


def test_a_day_whose_follower_was_stopped_says_what_is_loaded(
    tmp_path, serve, load  # noqa: F811
):
    follower(tmp_path)
    server = serve(SLOW_NEXT)
    key = server.post(
        "range_start", job="daily", **{"from": DAYS[0], "to": DAYS[-1]}
    )["range"]["id"]
    server.until(lambda: server.entry("next"))
    server.post("range_stop", job="daily", id=key)
    found = range_over(server)
    assert found["status"] == "stopped", found
    assert statuses(found) == ["partial", "notrun", "notrun"], found
    day = found["days"][0]
    assert (day["loaded"], day["rest"]) == ("shop.t", "next"), day
    assert rows(tmp_path) == expected(DAYS[:1]) and count(tmp_path, "next") == 0


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("flags", [["range"], ["one"]])
def test_the_terminal_says_that_the_table_is_loaded_and_the_follower_not(
    tmp_path, lang, flags
):
    words = i18n.strings(lang)
    follower(tmp_path)
    if flags == ["one"]:
        plain(tmp_path, "daily", mode="append")
        plain(tmp_path, "next", ["daily"], mode="append")
    patched = tmp_path / "patched"
    patched.mkdir()
    (patched / "sitecustomize.py").write_text(
        "import time\nfrom icebrewer import memory\nold = memory.publish\n"
        "def publish(name, commit):\n" + SLOW_NEXT + "    return old(name, commit)\n"
        "memory.publish = publish\n"
    )
    days = ["--from", DAYS[0], "--to", DAYS[-1]] if flags == ["range"] else []
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(patched), env.get("PYTHONPATH")))
    )
    process = subprocess.Popen(
        [sys.executable, "-c", "from icebrewer.cli import main; main()", "--root",
         str(tmp_path), "run", "daily", "--lang", lang, *days],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        end = time.monotonic() + 40
        while not (
            found := [e for e in turns.look()["running"] if e["job"] == "next"]
        ):
            assert time.monotonic() < end and process.poll() is None
            time.sleep(0.05)
        assert turns.act("stop", found[0]["id"]) is True
        err = process.communicate(timeout=60)[1]
    finally:
        process.kill()
    # By the signal, or where the follower was still taking its turn, by itself.
    assert process.returncode in (1, 128 + signal.SIGTERM), err
    if flags == ["range"]:
        said = words["rgPart"].format(date=DAYS[0], loaded="shop.t", rest="next")
    else:
        said = words["stoppedAfter"].format(job="next", target="daily")
        assert count(tmp_path, "daily") == 1 and count(tmp_path, "next") == 0
    assert said in err, err


@pytest.mark.parametrize("moment", [0, 0.5, 1.5])
def test_a_single_run_and_a_follower_which_wait_in_line_never_load(
    tmp_path, serve, load, one_at_a_time, moment  # noqa: F811
):
    plain(tmp_path, "first")
    plain(tmp_path, "second", ["first"])
    plain(tmp_path, "single")
    plain(tmp_path, "other")
    server = serve()
    start(server, tmp_path, "first")
    server.until(lambda: server.entry("first"))
    start(server, tmp_path, "single")
    waits(server, "single")
    start(server, tmp_path, "other")
    time.sleep(moment)
    stop(server, "single")
    # The follower takes its place behind the job which was asked for meanwhile.
    waits(server, "second")
    time.sleep(moment)
    stop(server, "second")
    server.until(server.over)
    assert [count(tmp_path, n) for n in ("first", "second", "single", "other")] == [
        1, 0, 0, 1,
    ]


@pytest.mark.parametrize("moment", [0, 0.5, 1.5])
def test_run_all_stopped_while_it_waits_in_line_loads_nothing(
    tmp_path, serve, load, one_at_a_time, moment  # noqa: F811
):
    plain(tmp_path, "other")
    plain(tmp_path, "a")
    plain(tmp_path, "b", ["a"])
    server = serve()
    start(server, tmp_path, "other")
    server.until(lambda: server.entry("other"))
    server.post("run_all")
    waiting = server.until(lambda: server.entry("a") or server.entry("b"))
    time.sleep(moment)
    assert "error" not in server.post("line", op="stop", id=waiting["id"])
    server.until(server.over)
    time.sleep(1)
    assert server.over()
    assert [count(tmp_path, n) for n in ("other", "a", "b")] == [1, 0, 0]


@pytest.mark.parametrize("moment", [0, 0.5, 1.5])
def test_a_resume_stopped_while_it_waits_in_line_loads_nothing(
    tmp_path, serve, load, one_at_a_time, monkeypatch, moment  # noqa: F811
):
    from test_stop_runs import failed_run, shop

    run_id = failed_run(tmp_path, monkeypatch)
    plain(tmp_path, "other")
    server = serve()
    start(server, tmp_path, "other")
    server.until(lambda: server.entry("other"))
    server.post("resume_run", job="daily", run_id=run_id)
    waits(server, "daily")
    time.sleep(moment)
    stop(server, "daily")
    server.until(server.over)
    assert shop(tmp_path) == 1 and count(tmp_path, "other") == 1
