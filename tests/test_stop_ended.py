"""What the entry of a job which has ended, in a run which goes on, stands for."""

import signal
import time

import pytest

from icebrewer import budget, jobs, turns


@pytest.fixture(autouse=True)
def line(tmp_path, monkeypatch):
    folder = tmp_path / "line"
    folder.mkdir(mode=0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(folder))
    monkeypatch.setattr(turns, "stoppable", True)  # As where a command runs.
    budget.choose("custom", 4 << 30, 2)


def write_job(root, name, after=()):
    (root / f"{name}.csv").write_text("id\n1\n")
    path = root / f"{name}.yaml"
    path.write_text(
        f"after: {list(after)}\ncollect:\n  o: {name}.csv\n"
        f"serve:\n  shop.{name}: {{from: o, mode: overwrite}}\n"
    )
    return path


def test_a_job_does_not_wait_for_one_which_has_ended_in_a_run_which_goes_on(
    tmp_path,
):
    path = write_job(tmp_path, "daily")
    item = dict(id="next", version=write_job(tmp_path, "next", ["daily"]).read_text())
    with turns.span():
        with turns.Turn(tmp_path, "daily") as turn:
            turn.start()
            assert jobs.awaited(tmp_path, item) == (["daily"], [])
        assert jobs.awaited(tmp_path, item) == ([], ["daily"]), path


def test_no_stop_is_signalled_while_the_job_which_was_run_is_registered(
    tmp_path, monkeypatch
):
    path = write_job(tmp_path, "daily")
    jobs.apply(tmp_path, path)
    with jobs.database(tmp_path) as db:
        prior = jobs.definitions(db)["daily"]
    candidate = dict(prior, version=prior["version"] + "# changed\n")
    keep, seen, signals = jobs.keep_replaced, [], []
    ids = []
    start = turns.Turn.start

    def noted(self, *args, **kwargs):
        ids.append(self.id)
        return start(self, *args, **kwargs)

    def late(*args):
        seen.append(turns.act("stop", ids[0]))
        time.sleep(1.2)  # Longer than the watcher takes to look.
        return keep(*args)

    monkeypatch.setattr(turns.Turn, "start", noted)
    monkeypatch.setattr(jobs, "keep_replaced", late)
    monkeypatch.setattr(turns, "listening", True)
    before = signal.signal(signal.SIGTERM, lambda *_: signals.append(True))
    try:
        jobs.run(
            tmp_path,
            "daily",
            expected=jobs.applied(prior),
            candidate=candidate,
        )
    finally:
        signal.signal(signal.SIGTERM, before)
    assert seen == [None] and not signals, (seen, signals)
    with jobs.database(tmp_path) as db:
        assert jobs.definitions(db)["daily"]["version"] == candidate["version"]
