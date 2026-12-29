"""Where reading only changed rows meets retrying, held jobs, `run --all`, a range
of dates and `--from-start`."""

import sys

import pytest

from icebrewer import cli, day_range, jobs, retry, storage

from incremental_source import MINUTE, NOON, doc, loaded, mark, write
from test_incremental import everything, timed


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(retry, "MIN_WAIT", 0)
    monkeypatch.setattr(retry, "DEFAULT_WAIT", 1)


def command(monkeypatch, capsys, root, *args):
    monkeypatch.setattr(sys, "argv", ["icebrewer", "--root", str(root), *args])
    code = 0
    try:
        cli.main()
    except SystemExit as exc:
        code = exc.code
    return code, capsys.readouterr().err


def stored(root, name="shop.orders"):
    return (root / name).exists()


@pytest.mark.parametrize("from_start", [False, True])
def test_a_retry_reads_again_and_marks_what_it_committed(tmp_path, monkeypatch, from_start):
    source = timed(monkeypatch, tmp_path)
    source.put(1, updated_at=NOON, v="a")
    path = write(tmp_path, "retry: {times: 2, wait: 1s}\n" + doc())
    jobs.run(tmp_path, path)
    source.put(2, updated_at=NOON + MINUTE, v="b")
    real = storage.commit_main
    failing = [True]

    def commit(*args, **kwargs):
        if failing:
            failing.clear()
            # Changed after the source was read and before anything was committed.
            source.put(3, updated_at=NOON + 2 * MINUTE, v="c")
            raise ConnectionError("the catalog went away")
        return real(*args, **kwargs)

    monkeypatch.setattr(storage, "commit_main", commit)
    reads = len(source.reads)
    jobs.run(tmp_path, path, from_start=from_start)
    assert source.reads[reads:] == [[1, 2], [1, 2, 3]]
    assert loaded(tmp_path) == everything(source)
    assert mark(tmp_path) == (NOON + 2 * MINUTE).isoformat(timespec="microseconds")


def test_a_retry_after_an_unconfirmed_commit_does_not_load_twice(tmp_path, monkeypatch):
    source = timed(monkeypatch, tmp_path)
    source.put(1, updated_at=NOON, v="a")
    text = "retry: {times: 2, wait: 1s}\n" + doc(mode="append", column="id")
    path = write(tmp_path, text)
    jobs.run(tmp_path, path)
    source.put(2, updated_at=NOON + MINUTE, v="b")
    real = storage.commit_main
    failing = [True]

    def commit(*args, **kwargs):
        real(*args, **kwargs)
        if failing:
            failing.clear()
            raise ConnectionError("no answer")

    monkeypatch.setattr(storage, "commit_main", commit)
    jobs.run(tmp_path, path)
    assert loaded(tmp_path) == everything(source)
    assert mark(tmp_path) == "2"


CHILD = "after: [first]\n"


def night(tmp_path, monkeypatch):
    """A job which reads changed rows, after one which can be made to fail."""
    source = timed(monkeypatch, tmp_path)
    source.put(1, updated_at=NOON, v="a")
    (tmp_path / "in.csv").write_text("id\n1\n")
    jobs.apply(
        tmp_path,
        write(
            tmp_path,
            "collect:\n  rows: in.csv\nserve:\n  shop.first: {from: rows, mode: overwrite}\n",
            "first.yaml",
        ),
    )
    jobs.apply(tmp_path, write(tmp_path, CHILD + doc(), "second.yaml"))
    return source


@pytest.mark.parametrize("how", ["resume", "again"])
def test_run_all_and_a_job_held_back(tmp_path, monkeypatch, how):
    source = night(tmp_path, monkeypatch)
    assert jobs_status(tmp_path) == "success"
    source.put(2, updated_at=NOON + MINUTE, v="b")
    good = (tmp_path / "in.csv").read_text()
    (tmp_path / "in.csv").unlink()
    reads = len(source.reads)
    assert jobs_status(tmp_path) == "failed"
    assert source.reads[reads:] == []
    source.put(3, updated_at=NOON + 2 * MINUTE, v="c")
    (tmp_path / "in.csv").write_text(good)
    assert jobs_status(tmp_path, resume=how == "resume") == "success"
    assert source.reads[reads:] == [[1, 2, 3]]
    assert loaded(tmp_path) == everything(source)


def jobs_status(root, **options):
    from icebrewer import chains

    return chains.run_all(root, **options)["status"]


def test_run_all_resumes_an_interrupted_incremental_job(tmp_path, monkeypatch):
    source = night(tmp_path, monkeypatch)
    jobs_status(tmp_path)
    source.put(2, updated_at=NOON + MINUTE, v="b")
    failing = [True]
    real = storage.commit_main

    def commit(table_, *args, **kwargs):
        if failing and table_.name()[-1] == "orders":
            failing.clear()
            raise ValueError("Publication conflict: made to fail")
        return real(table_, *args, **kwargs)

    monkeypatch.setattr(storage, "commit_main", commit)
    assert jobs_status(tmp_path) == "failed"
    source.put(3, updated_at=NOON + 2 * MINUTE, v="c")
    reads = len(source.reads)
    assert jobs_status(tmp_path, resume=True) == "success"
    assert source.reads[reads:] == [[1, 2, 3]]
    assert loaded(tmp_path) == everything(source)


@pytest.mark.parametrize(
    "options,said",
    [
        (["run", "--all", "--from-start"], "--all cannot be used with --from-start"),
        (
            ["run", "orders.yaml", "--from", "2025-03-01", "--to", "2025-03-02", "--from-start"],
            "--from cannot be used with --from-start",
        ),
        (["run", "orders.yaml", "--resume", "--from-start"], "cannot be used with --resume"),
    ],
)
def test_from_start_is_not_passed_over(tmp_path, monkeypatch, capsys, options, said):
    timed(monkeypatch, tmp_path).put(1, updated_at=NOON, v="a")
    write(tmp_path, doc())
    monkeypatch.chdir(tmp_path)
    code, err = command(monkeypatch, capsys, tmp_path, *options)
    assert code and said in err
    code, err = command(monkeypatch, capsys, tmp_path, "--lang", "ko", *options)
    assert code and "--from-start" in err and "cannot" not in err


@pytest.mark.parametrize("only", [False, True])
def test_a_range_of_dates_is_refused(tmp_path, monkeypatch, only):
    source = timed(monkeypatch, tmp_path)
    source.put(1, updated_at=NOON, v="a")
    (tmp_path / "in.csv").write_text("id,day\n1,2025-03-01\n")
    text = "run_date: {days_ago: 1}\n" + doc(
        "  days: in.csv\n", transform=""
    ) + "  shop.days: {from: days, mode: overwrite}\n"
    path = write(tmp_path, text)
    with pytest.raises(ValueError, match="orders reads only changed rows"):
        day_range.run(tmp_path, path, "2025-03-01", "2025-03-02", only=only)
    assert source.reads == []
