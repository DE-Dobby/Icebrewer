"""Stop of a range of days, of a resumed run and on the page of the run history,
at many moments, against the server of the pages. A table is loaded whole or not
at all, and what is said afterwards is true."""

import json
import os
import subprocess
import sys
import time
import urllib.request
from uuid import uuid4

import pytest

from icebrewer import budget, jobs, memory
from test_day_range import DAYS, JOB, job, rows, states, expected, runs  # noqa: F401

# How long a load takes before it replaces anything.
SLOW = 3


@pytest.fixture(autouse=True)
def line(tmp_path, monkeypatch):
    folder = tmp_path / "line"
    folder.mkdir(mode=0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(folder))
    budget.choose("custom", 4 << 30, 2)


@pytest.fixture(params=["idle", "loaded"])
def load(request):
    burner = None
    if request.param == "loaded":
        burner = subprocess.Popen([sys.executable, "-c", "while True: pass"])
    yield
    if burner:
        burner.kill()
        burner.wait()


class Server:
    def __init__(self, root, patch):
        folder = root / ".patched"
        folder.mkdir()
        (folder / "sitecustomize.py").write_text(
            "import time\nfrom icebrewer import memory\nold = memory.publish\n"
            "def publish(name, commit):\n" + patch + "    return old(name, commit)\n"
            "memory.publish = publish\n"
        )
        path = os.pathsep.join(
            filter(None, (str(folder), os.environ.get("PYTHONPATH")))
        )
        self.process = subprocess.Popen(
            [sys.executable, "-u", "-c", "from icebrewer.cli import main; main()",
             "--root", str(root), "ui", "--port", "0"],
            cwd=root,
            env=dict(os.environ, PYTHONPATH=path),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.url = self.process.stdout.readline().strip().rstrip("/")
        self.open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open

    def post(self, route, **body):
        request = urllib.request.Request(
            f"{self.url}/{route}",
            json.dumps(body).encode(),
            {"Content-Type": "application/json", "Origin": self.url},
        )
        with self.open(request, timeout=60) as reply:
            return json.loads(reply.read())

    def until(self, ready, seconds=40):
        end = time.monotonic() + seconds
        while not (found := ready()):
            assert time.monotonic() < end, "Waited in vain"
            time.sleep(0.03)
        return found

    def entry(self, job="daily"):
        line = self.post("line")["line"]
        return next(
            (e for e in line["running"] + line["waiting"] if e["job"] == job), None
        )

    def over(self):
        line = self.post("line")["line"]
        return not line["running"] and not line["waiting"]

    def close(self):
        self.process.terminate()
        self.process.wait(20)


@pytest.fixture
def serve(tmp_path):
    servers = []

    def start(patch=f"    time.sleep({SLOW})\n"):
        servers.append(Server(tmp_path, patch))
        return servers[-1]

    yield start
    for server in servers:
        server.close()


# A range of days


def a_range(tmp_path, serve):
    jobs.apply(tmp_path, job(tmp_path))
    server = serve()
    found = server.post("range_start", job="daily", **{"from": DAYS[0], "to": DAYS[-1]})
    return server, found["range"]["id"]


def ranged(server):
    return server.post("range_status", job="daily")["range"]


def ended(server, tmp_path):
    """The range once it is over, whose loaded days are those in the table."""
    found = server.until(lambda: (r := ranged(server))["status"] != "running" and r)
    server.until(server.over)
    said = [d["date"] for d in found["days"] if d["status"] == "success"]
    assert rows(tmp_path) == expected(said)
    assert said == DAYS[: len(said)]
    return found, said


def day_at(server, index, *statuses):
    server.until(lambda: ranged(server)["days"][index]["status"] in statuses)


@pytest.mark.parametrize("moment", [0, 0.1, 0.3, 0.6, 1, 2])
def test_range_stop_right_after_the_start(tmp_path, serve, load, moment):
    server, key = a_range(tmp_path, serve)
    time.sleep(moment)
    server.post("range_stop", job="daily", id=key)
    found, loaded = ended(server, tmp_path)
    assert found["status"] == "stopped"
    assert len(loaded) <= 1, found  # Never a day which had not begun.


@pytest.mark.parametrize("moment", [0, 0.5, 2])
def test_range_stop_in_a_day(tmp_path, serve, load, moment):
    server, key = a_range(tmp_path, serve)
    day_at(server, 1, "running")
    time.sleep(moment)
    server.post("range_stop", job="daily", id=key)
    found, loaded = ended(server, tmp_path)
    assert found["status"] == "stopped"
    assert loaded and len(loaded) <= 2, found


def test_range_stop_between_two_days(tmp_path, serve, load):
    server, key = a_range(tmp_path, serve)
    day_at(server, 0, "success")
    server.post("range_stop", job="daily", id=key)
    found, loaded = ended(server, tmp_path)
    assert found["status"] == "stopped"
    assert len(loaded) <= 2, found


@pytest.mark.parametrize("moment", [0, 0.3, 1, 2])
def test_the_stop_of_the_line_in_a_day_of_a_range(tmp_path, serve, load, moment):
    server, _ = a_range(tmp_path, serve)
    entry = server.until(server.entry)
    time.sleep(moment)
    assert "error" not in server.post("line", op="stop", id=entry["id"])
    found, loaded = ended(server, tmp_path)
    assert found["status"] in ("stopped", "failed") and not loaded, found


def test_a_stop_for_a_day_which_has_ended_stops_the_range(tmp_path, serve, load):
    server, _ = a_range(tmp_path, serve)
    first = server.until(server.entry)
    day_at(server, 0, "success")
    assert "error" not in server.post("line", op="stop", id=first["id"])
    found, loaded = ended(server, tmp_path)
    assert found["status"] == "stopped" and len(loaded) <= 2, found


def test_a_stop_from_a_page_of_an_earlier_range_leaves_the_new_one(tmp_path, serve):
    server, _ = a_range(tmp_path, serve)
    old = server.until(server.entry)
    found, loaded = ended(server, tmp_path)
    assert found["status"] == "done" and loaded == DAYS
    server.post(
        "range_start", job="daily", again=True, **{"from": DAYS[0], "to": DAYS[-1]}
    )
    day_at(server, 0, "running")
    server.post("line", op="stop", id=old["id"])
    found = server.until(lambda: (r := ranged(server))["status"] != "running" and r)
    assert found["status"] == "done", found


# Resume, and the page of the run history


ORDERS = "collect:\n  o: o.csv\nserve:\n  shop.t: {from: o, mode: overwrite}\n"


def failed_run(tmp_path, monkeypatch, text=ORDERS):
    """A registered job whose last run failed before its table was replaced."""
    (tmp_path / "o.csv").write_text("id\n1\n")
    path = tmp_path / "daily.yaml"
    path.write_text(text)
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, path)
    (tmp_path / "o.csv").write_text("id\n1\n2\n")
    publish = memory.publish

    def refuse(*args):
        raise ValueError("refused")

    monkeypatch.setattr(memory, "publish", refuse)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path)
    monkeypatch.setattr(memory, "publish", publish)
    return jobs.logs(tmp_path, "daily", latest=True)[0]["run_id"]


def shop(tmp_path):
    from icebrewer import storage

    return storage.catalog(tmp_path).load_table("shop.t").scan().count()


def history(server, run_id):
    return server.post("history_run", job="daily", run_id=run_id)


def stopped(server, tmp_path, run_id):
    server.until(server.over)
    found = server.until(
        lambda: (h := history(server, run_id))["status"] != "running"
        and not h.get("going")
        and h
    )
    assert found["status"] != "success", found
    assert shop(tmp_path) == 1


@pytest.mark.parametrize("how", ["history", "editor"])
@pytest.mark.parametrize("moment", [0, 0.1, 0.3, 0.6, 1, 2])
def test_stop_of_a_resumed_run(tmp_path, monkeypatch, serve, load, how, moment):
    run_id = failed_run(tmp_path, monkeypatch)
    server = serve()
    if how == "history":
        server.post("resume_run", job="daily", run_id=run_id)
    else:  # The list's own Resume, which is answered at once.
        revision = jobs.applied(jobs.lookup(tmp_path, "daily"))
        server.post(
            "start", job="daily", run_id=run_id, revision=revision,
            resume=True, detach=True,
        )
    entry = server.until(server.entry)
    time.sleep(moment)
    assert "error" not in server.post("line", op="stop", id=entry["id"])
    stopped(server, tmp_path, run_id)


@pytest.mark.parametrize("moment", [0, 0.3, 1, 2])
def test_stop_on_the_page_of_the_run_history(tmp_path, monkeypatch, serve, load, moment):
    run_id = failed_run(tmp_path, monkeypatch)
    server = serve()
    server.post("resume_run", job="daily", run_id=run_id)
    # What the page offers its button for.
    stop = server.until(lambda: history(server, run_id).get("stop"))
    time.sleep(moment)
    assert "error" not in server.post("line", op="stop", id=stop["id"])
    stopped(server, tmp_path, run_id)
    again = server.post("line", op="stop", id=stop["id"])
    assert again["error"] == "The run has already finished"


# Before the second attempt begins, as it begins and while it loads.
@pytest.mark.parametrize("moment", [0, 5, 9.8, 10.3, 11])
def test_giving_up_a_retry_from_the_run_history(tmp_path, serve, load, moment):
    (tmp_path / "o.csv").write_text("id\n1\n")
    path = tmp_path / "daily.yaml"
    path.write_text("retry: {times: 2, wait: 10s}\n" + ORDERS)
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, path)
    (tmp_path / "o.csv").write_text("id\n1\n2\n")
    server = serve(
        "    if not hasattr(memory, 'tried'):\n"
        "        memory.tried = True\n"
        "        raise ConnectionError('gone')\n"
        "    time.sleep(8)\n"
    )
    revision = jobs.applied(jobs.lookup(tmp_path, "daily"))
    run_id = uuid4().hex
    server.post("start", job="daily", run_id=run_id, revision=revision, detach=True)

    def waiting():
        found = jobs.logs(tmp_path, "daily", latest=True)[0]
        return found["run_id"] == run_id and found.get("retry")

    server.until(waiting)
    time.sleep(moment)
    assert "error" not in server.post("retry_stop", job="daily", run_id=run_id)
    stopped(server, tmp_path, run_id)
