"""A failed job holds back only the jobs which need it, and run --all."""

import json
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from icebrewer import chains, cli, day_history, i18n, jobs, overview, run_date, storage


def write(root, name, after=(), mode="append", rows=None, extra="", source=None):
    """A job which loads ``name``.csv into shop.``name``."""
    path = root / f"{name}.yaml"
    options = dict(upsert=", key: id", replace_date=", date_column: d").get(mode, "")
    path.write_text(
        f"name: Job {name}\nafter: {list(after)}\n{extra}"
        f"collect:\n  source: {source or name + '.csv'}\n"
        + (
            "transform:\n  day: {from: source, filter: \"d = $run_date\"}\n"
            f"serve:\n  shop.{name}: {{from: day, mode: {mode}{options}}}\n"
            if mode == "replace_date"
            else f"serve:\n  shop.{name}: {{from: source, mode: {mode}{options}}}\n"
        )
    )
    if rows is not None:
        data(root, name, rows)
    return path


def data(root, name, ids, day="2026-01-05"):
    (root / f"{name}.csv").write_text(
        "id,d\n" + "".join(f"{i},{day}\n" for i in ids)
    )


def table(root, name):
    """The IDs a table holds, in order: what a double load would change."""
    cat = storage.catalog(root)
    if not cat.table_exists(f"shop.{name}"):
        return None
    scan = cat.load_table(f"shop.{name}").scan(selected_fields=("id",))
    return sorted(scan.to_arrow()["id"].to_pylist())


def history(root, job):
    """(status, run ID) of each row of a job, oldest first."""
    with closing(sqlite3.connect(root / ".icebrewer/jobs.db")) as db:
        return db.execute(
            "SELECT status, run_id FROM runs WHERE job=? ORDER BY rowid", (job,)
        ).fetchall()


def statuses(report):
    return {k: v["status"] for k, v in report["jobs"].items()}


def apply(root, *paths):
    for path in paths:
        jobs.apply(root, path, validate=False)


def test_a_job_is_saved_while_the_one_before_it_is_still_to_be_registered(tmp_path):
    apply(tmp_path, write(tmp_path, "stock", rows=[1]))
    found = []
    jobs.apply(
        tmp_path,
        write(tmp_path, "grades", after=["orders"], rows=[2]),
        validate=False,
        late=["orders"],
        on_stranded=lambda *waiting: found.append(waiting),
    )
    # Nothing to tell: it can start once the other one is registered.
    assert not found


@pytest.fixture
def night(tmp_path):
    """orders and customers, sales after both, report after sales, and two
    which need none of them."""
    apply(
        tmp_path,
        write(tmp_path, "orders", rows=[1, 2]),
        write(tmp_path, "customers", rows=[3]),
        write(tmp_path, "sales", after=["orders", "customers"], rows=[4]),
        write(tmp_path, "report", after=["sales"], rows=[5]),
        write(tmp_path, "payments", rows=[6]),
        write(tmp_path, "products", mode="overwrite", rows=[7]),
    )
    return tmp_path


EVERY = ("orders", "customers", "sales", "report", "payments", "products")


def tables(root):
    return {k: table(root, k) for k in EVERY}


FULL = dict(
    orders=[1, 2], customers=[3], sales=[4], report=[5], payments=[6], products=[7]
)


def test_all_jobs_run_parents_first_under_one_run_id(night):
    report = chains.run_all(night)
    assert report["status"] == "success" and not report["failed"]
    order = list(report["jobs"])
    assert order.index("sales") > order.index("orders")
    assert order.index("sales") > order.index("customers")
    assert order.index("report") > order.index("sales")
    assert tables(night) == FULL
    assert {history(night, k)[0] for k in EVERY} == {("success", report["run_id"])}


def test_one_failure_holds_back_only_what_needs_it_and_resume_finishes(night):
    (night / "orders.csv").unlink()
    report = chains.run_all(night)
    assert report["status"] == "failed"
    assert report["failed"] == ["orders"]
    assert report["not_run"] == ["sales", "report"]
    assert report["jobs"]["report"]["blocked_by"] == "orders"
    assert tables(night) == dict(
        FULL, orders=None, sales=None, report=None
    )
    assert history(night, "sales") == [("not_run", report["run_id"])]
    assert jobs.logs(night, "report")[0]["blocked_by"] == dict(
        job="orders", name="Job orders"
    )
    # Still missing: nothing is loaded twice and the failed attempt stays.
    again = chains.run_all(night, resume=True)
    assert again["run_id"] == report["run_id"]
    assert again["failed"] == ["orders"] and again["not_run"] == ["sales", "report"]
    assert statuses(again)["payments"] == "already_done"
    assert tables(night) == dict(FULL, orders=None, sales=None, report=None)
    assert len(history(night, "sales")) == 1
    data(night, "orders", [1, 2])
    done = chains.run_all(night, resume=True)
    assert done["status"] == "success"
    assert tables(night) == FULL
    assert [s for s, _ in history(night, "sales")] == ["success"]
    orders = jobs.logs(night, "orders")[0]
    assert [a["status"] for a in orders["attempts"]] == ["failed", "failed"]
    assert orders["attempts"][0]["error"].startswith("No files match orders.csv")
    assert jobs.logs(night, "sales")[0]["attempts"][0]["status"] == "not_run"
    with pytest.raises(ValueError, match="No failed run to resume"):
        chains.run_all(night, resume=True)
    assert tables(night) == FULL


def test_a_failure_in_the_middle(night):
    (night / "sales.csv").unlink()
    report = chains.run_all(night)
    assert report["failed"] == ["sales"] and report["not_run"] == ["report"]
    assert tables(night) == dict(FULL, sales=None, report=None)
    data(night, "sales", [4])
    assert chains.run_all(night, resume=True)["status"] == "success"
    assert tables(night) == FULL


def test_stop_on_failure_ends_at_the_first(night):
    (night / "customers.csv").unlink()
    report = chains.run_all(night, stop_on_failure=True)
    assert report["failed"] == ["customers"]
    assert report["not_started"]
    started = [k for k in EVERY if table(night, k) is not None]
    assert statuses(report)["customers"] == "failed"
    assert set(started) == {k for k, v in statuses(report).items() if v == "success"}
    data(night, "customers", [3])
    assert chains.run_all(night, resume=True)["status"] == "success"
    assert tables(night) == FULL


def test_a_run_of_one_job_goes_on_past_a_branch_which_fails(tmp_path):
    apply(
        tmp_path,
        write(tmp_path, "top", rows=[1]),
        write(tmp_path, "a", after=["top"], rows=[2]),
        write(tmp_path, "b", after=["top"], rows=[3]),
        write(tmp_path, "after_a", after=["a"], rows=[4]),
        write(tmp_path, "other", rows=[5]),
        write(tmp_path, "both", after=["b", "other"], rows=[6]),
    )
    (tmp_path / "a.csv").unlink()
    with pytest.raises(ValueError) as exc:
        jobs.run(tmp_path, "top")
    assert exc.value.downstream == "a"
    assert exc.value.not_run["jobs"] == ["after_a"]
    assert exc.value.waiting == {"both": ["other"]}
    assert table(tmp_path, "b") == [3] and table(tmp_path, "after_a") is None
    assert [s for s, _ in history(tmp_path, "after_a")] == ["not_run"]
    # It waits for a job which was never part of this run.
    assert history(tmp_path, "both") == []
    data(tmp_path, "a", [2])
    jobs.run(tmp_path, "a", resume=True)
    assert table(tmp_path, "after_a") == [4]
    assert [s for s, _ in history(tmp_path, "after_a")] == ["success"]
    assert table(tmp_path, "b") == [3]


def test_stop_on_failure_of_a_run_of_one_job(tmp_path):
    apply(
        tmp_path,
        write(tmp_path, "top", rows=[1]),
        write(tmp_path, "a", after=["top"], rows=[2]),
        write(tmp_path, "b", after=["top"], rows=[3]),
    )
    (tmp_path / "a.csv").unlink()
    with pytest.raises(ValueError) as exc:
        jobs.run(tmp_path, "top", stop_on_failure=True)
    assert table(tmp_path, "b") is None
    assert exc.value.not_run["jobs"] == ["b"]


def test_every_load_mode_through_a_failed_and_resumed_night(tmp_path):
    # As the job takes it: its run_date names no time zone, so UTC.
    day = run_date.today(dict(days_ago=1, timezone="UTC")).isoformat()
    rule = "run_date: {days_ago: 1}\n"
    names = ("append", "overwrite", "upsert", "replace_date")
    for mode in names:
        extra = rule if mode == "replace_date" else ""
        apply(
            tmp_path,
            write(tmp_path, mode, after=["first"], mode=mode, extra=extra)
            if (tmp_path / "first.yaml").exists()
            else write(tmp_path, "first", rows=[0]),
        )
        if not (tmp_path / f"{mode}.yaml").exists():
            apply(tmp_path, write(tmp_path, mode, after=["first"], mode=mode, extra=extra))
        data(tmp_path, mode, [1, 2], day)
    apply(tmp_path, write(tmp_path, "last", after=list(names), rows=[9]))
    assert chains.run_all(tmp_path)["status"] == "success"
    before = {k: table(tmp_path, k) for k in (*names, "last")}
    for mode in names:
        data(tmp_path, mode, [2, 3], day)
    (tmp_path / "upsert.csv").unlink()
    report = chains.run_all(tmp_path)
    assert report["failed"] == ["upsert"] and report["not_run"] == ["last"]
    data(tmp_path, "upsert", [2, 3], day)
    assert chains.run_all(tmp_path, resume=True)["status"] == "success"
    assert table(tmp_path, "append") == sorted(before["append"] + [2, 3])
    assert table(tmp_path, "overwrite") == [2, 3]
    assert table(tmp_path, "upsert") == [1, 2, 3]
    assert table(tmp_path, "replace_date") == [2, 3]
    assert table(tmp_path, "last") == [9, 9]


def test_the_same_run_id_again_adds_nothing(night):
    first = chains.run_all(night, run_id="monday")
    assert first["status"] == "success"
    assert chains.run_all(night, run_id="monday")["status"] == "success"
    assert tables(night) == FULL
    with closing(sqlite3.connect(night / ".icebrewer/jobs.db")) as db:
        assert db.execute("SELECT count(*) FROM runs WHERE job=''").fetchone() == (1,)


def test_resume_after_a_rollback_leaves_what_succeeded(night):
    chains.run_all(night)
    cat = storage.catalog(night)
    first = cat.load_table("shop.payments").current_snapshot().snapshot_id
    data(night, "orders", [8])
    data(night, "payments", [10])
    (night / "customers.csv").unlink()
    chains.run_all(night)
    storage.rollback(cat, "shop.payments", first)
    data(night, "customers", [3])
    assert chains.run_all(night, resume=True)["status"] == "success"
    # The person took the load back. A resume does not put it in again.
    assert table(night, "payments") == [6]
    assert table(night, "sales") == [4, 4]


def test_a_job_run_by_hand_since_is_not_run_again(night):
    (night / "orders.csv").unlink()
    chains.run_all(night)
    data(night, "orders", [1, 2])
    jobs.run(night, "orders")  # Brings no other: sales waits for customers too.
    report = chains.run_all(night, resume=True)
    assert statuses(report)["orders"] == "ran_since"
    assert statuses(report)["sales"] == "success"
    assert table(night, "orders") == [1, 2]


def test_a_newer_failed_run_refuses_the_resume_of_that_job(night):
    (night / "orders.csv").unlink()
    chains.run_all(night)
    with pytest.raises(ValueError):
        jobs.run(night, "orders")
    data(night, "orders", [1, 2])
    report = chains.run_all(night, resume=True)
    assert report["jobs"]["orders"]["refused"] == "newer_run"
    assert report["not_run"] == ["sales", "report"]
    assert table(night, "orders") is None and table(night, "sales") is None


def test_jobs_added_or_removed_since_the_night(night):
    (night / "orders.csv").unlink()
    chains.run_all(night)
    data(night, "orders", [1, 2])
    apply(night, write(night, "later", rows=[11]))
    jobs.delete(night, "payments")
    report = chains.run_all(night, resume=True)
    assert statuses(report)["payments"] == "skipped"
    assert "later" not in report["jobs"] and table(night, "later") is None
    assert report["status"] == "success"


def dated(root, name, after=(), days=1):
    return write(
        root,
        name,
        after=after,
        mode="replace_date",
        extra=f"run_date: {{days_ago: {days}}}\n",
    )


def test_parents_with_different_dates_need_date(tmp_path):
    apply(
        tmp_path,
        dated(tmp_path, "one"),
        dated(tmp_path, "two", days=2),
        dated(tmp_path, "both", after=["one", "two"]),
    )
    for name in ("one", "two", "both"):
        data(tmp_path, name, [1], "2026-01-05")
    with pytest.raises(ValueError, match="different run dates"):
        chains.run_all(tmp_path)
    assert [table(tmp_path, k) for k in ("one", "two", "both")] == [None] * 3
    assert history(tmp_path, "one") == []
    report = chains.run_all(tmp_path, date="2026-01-05")
    assert report["status"] == "success"
    assert jobs.logs(tmp_path, "both")[0]["run_date"] == "2026-01-05"


def test_resume_keeps_the_dates_of_the_night(tmp_path):
    apply(tmp_path, dated(tmp_path, "one"), dated(tmp_path, "two", after=["one"]))
    data(tmp_path, "two", [1], "2026-01-05")
    report = chains.run_all(tmp_path, date="2026-01-05")
    assert report["failed"] == ["one"]
    data(tmp_path, "one", [2], "2026-01-05")
    with pytest.raises(ValueError, match="used run date 2026-01-05"):
        chains.run_all(tmp_path, resume=True, date="2026-01-06")
    assert chains.run_all(tmp_path, resume=True)["status"] == "success"
    assert jobs.logs(tmp_path, "two")[0]["run_date"] == "2026-01-05"
    assert table(tmp_path, "two") == [1]


def test_a_second_run_of_all_is_refused(night):
    held = chains.all_lock(night)
    held.__enter__()
    try:
        assert chains.running(night)
        with pytest.raises(chains.NightRunning, match="already running"):
            chains.run_all(night)
    finally:
        held.__exit__(None, None, None)
    assert not chains.running(night)
    assert history(night, "orders") == []


def test_two_at_once(night):
    found = []

    def go():
        try:
            found.append(chains.run_all(night)["status"])
        except chains.NightRunning:
            found.append("refused")

    workers = [threading.Thread(target=go) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert "success" in found
    if "refused" in found:
        assert tables(night) == FULL
    else:  # They did not meet: two nights, which append twice.
        assert table(night, "payments") == [6, 6]


# A process which dies at one point, as kill -9 would end it.
DIE = """
import os, sys
from icebrewer import chains, engine, jobs, notify, resume
from icebrewer.cli import main

point, job = sys.argv.pop(1), sys.argv.pop(1)

def die():
    os._exit(9)

def patch(owner, name, when):
    original = getattr(owner, name)
    setattr(owner, name, lambda *a, **k: when(original, a, k))

def of_job(args):
    return args[1] == job

if point == "plan":  # The night is written, no job has started.
    patch(jobs, "execute_one", lambda f, a, k: die())
elif point == "row":  # The row of the job says running, nothing is read.
    patch(engine, "execute", lambda f, a, k: die() if "shop." + job in a[0]["locations"].__str__() else f(*a, **k))
elif point == "commit":  # The table has the rows, no receipt is written.
    patch(resume.Journal, "loaded", lambda f, a, k: die() if "shop." + job in a[0].state["targets"].values() else f(*a, **k))
elif point == "receipt":  # The receipt is written, the result is not.
    patch(resume.Journal, "loaded", lambda f, a, k: (f(*a, **k), "shop." + job in a[0].state["targets"].values() and die()))
elif point == "result":  # The result is written, the next job has not started.
    patch(notify.Chain, "record", lambda f, a, k: die() if a[1] == job else f(*a, **k))
elif point == "held":  # A failure is written, what it holds back is not.
    patch(chains, "write_held", lambda f, a, k: die())
elif point == "held_one":  # Only the first held job has its row.
    patch(chains, "write_held", lambda f, a, k: (f(*a, **k), die()))
main()
"""


def killed(root, point, job, *args):
    done = subprocess.run(
        [sys.executable, "-c", DIE, point, job, "--root", str(root), "run", *args],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 9, done.stderr
    return done


@pytest.mark.parametrize(
    "point,job",
    [
        ("plan", "orders"),
        ("row", "orders"),
        ("row", "sales"),
        ("commit", "orders"),
        ("commit", "report"),
        ("receipt", "sales"),
        ("result", "orders"),
        ("result", "sales"),
    ],
)
def test_a_night_killed_is_resumed_without_loading_twice(night, point, job):
    killed(night, point, job, "--all")
    report = chains.run_all(night, resume=True)
    assert report["status"] == "success", report
    assert tables(night) == FULL
    for name in EVERY:
        assert [s for s, _ in history(night, name)] == ["success"]


def test_killed_after_the_last_job_leaves_nothing_to_resume(night):
    killed(night, "result", "report", "--all")
    with pytest.raises(ValueError, match="No failed run to resume"):
        chains.run_all(night, resume=True)
    assert tables(night) == FULL


@pytest.mark.parametrize("point", ["held", "held_one"])
def test_killed_before_and_between_the_held_rows(night, point):
    (night / "orders.csv").unlink()
    killed(night, point, "orders", "--all")
    data(night, "orders", [1, 2])
    assert chains.run_all(night, resume=True)["status"] == "success"
    assert tables(night) == FULL


@pytest.mark.parametrize("point", ["row", "commit", "receipt", "result"])
def test_a_resume_killed_is_resumed_again(night, point):
    (night / "orders.csv").unlink()
    chains.run_all(night)
    data(night, "orders", [1, 2])
    killed(night, point, "orders", "--all", "--resume")
    assert chains.run_all(night, resume=True)["status"] == "success"
    assert tables(night) == FULL
    attempts = jobs.logs(night, "orders")[0]["attempts"]
    # The failed night stays, each attempt once.
    assert attempts[0]["status"] == "failed"
    assert len({a["started"] for a in attempts}) == len(attempts)


@pytest.fixture
def cli_call(night, monkeypatch, capsys):
    def invoke(*args, code=None, lang="en"):
        argv = ["icebrewer", "--root", str(night), "--lang", lang, *args]
        monkeypatch.setattr(sys, "argv", argv)
        if code is None:
            cli.main()
        else:
            with pytest.raises(SystemExit) as exc:
                cli.main()
            assert exc.value.code == code
        return capsys.readouterr()

    return invoke


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_command_line(night, cli_call, lang):
    (night / "orders.csv").unlink()
    said = cli_call("run", "--all", code=1, lang=lang)
    t = i18n.strings(lang)
    assert chains.ALL not in said.out
    assert t["nightSummary"].format(total=6, failed=1, not_run=2) in said.out
    assert "run --all --resume" in said.err
    listed = cli_call("list", lang=lang).out
    assert i18n.held_because("Job orders", lang) in listed
    assert i18n.held_because("Job orders", lang) in cli_call("logs", "report", lang=lang).out
    report = json.loads(cli_call("run", "--all", "--resume", "--json", code=1).out)
    assert report["not_run"] == ["sales", "report"] and report["error"]
    data(night, "orders", [1, 2])
    done = json.loads(cli_call("run", "--all", "--resume", "--json").out)
    assert done["status"] == "success"
    assert "preview" not in json.dumps(done)
    history_said = cli_call("logs", "report", lang=lang).out
    assert i18n.held_because("Job orders", lang) in history_said
    refused = cli_call("run", "--all", "--resume", code=1, lang=lang)
    assert i18n.translate_error("No failed run to resume", lang) in refused.err


@pytest.mark.parametrize(
    "args,key",
    [
        (["orders", "--all"], "allTarget"),
        (["--all", "--only"], "allOnly"),
        (["--all", "--transform-only"], "allTransform"),
    ],
)
def test_what_all_refuses(night, cli_call, args, key):
    for lang in ("en", "ko"):
        said = cli_call("run", *args, code=1, lang=lang).err
        assert i18n.raised(lang)[key] in said
    assert tables(night) == {k: None for k in EVERY}


def test_run_without_a_job_is_refused_as_before(cli_call):
    assert "required: target" in cli_call("run", code=2).err


@pytest.fixture
def hooks(monkeypatch):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            calls.append((self.path, json.loads(body)))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        for name in ("team", "other"):
            monkeypatch.setenv(
                f"ICEBREWER_WEBHOOK_{name.upper()}",
                f"http://127.0.0.1:{server.server_port}/{name}",
            )
        worker = threading.Thread(target=server.serve_forever, args=(0.01,))
        worker.start()
        try:
            yield calls
        finally:
            server.shutdown()
            worker.join()


def test_one_message_for_a_night(night, hooks):
    notify = "notify: {on: [failure, success], to: team}\n"
    # Only a job which is held back names the hook.
    apply(night, write(night, "report", after=["sales"], rows=[5], extra=notify))
    (night / "orders.csv").unlink()
    chains.run_all(night)
    assert [path for path, _ in hooks] == ["/team"]
    sent = hooks[0][1]
    assert sent["result"] == "failure" and sent["job"] == "orders"
    assert sent["failed"] == ["orders"] and sent["not_run"] == ["sales", "report"]
    hooks.clear()
    data(night, "orders", [1, 2])
    chains.run_all(night, resume=True)
    assert [(p, m["result"]) for p, m in hooks] == [("/team", "success")]
    assert "failed" not in hooks[0][1]


def test_each_hook_of_a_night_is_told_once(night, hooks):
    for name, to in (("payments", "team"), ("products", "other"), ("orders", "team")):
        extra = f"notify: {{on: [failure], to: {to}}}\n"
        apply(night, write(night, name, rows=FULL[name], extra=extra))
    (night / "customers.csv").unlink()
    chains.run_all(night)
    assert sorted(path for path, _ in hooks) == ["/other", "/team"]
    assert {m["job"] for _, m in hooks} == {"customers"}


def test_the_same_run_id_keeps_the_dates_of_its_night(tmp_path):
    apply(tmp_path, dated(tmp_path, "one"), dated(tmp_path, "two", after=["one"]))
    data(tmp_path, "two", [1], "2026-01-05")
    assert chains.run_all(tmp_path, run_id="n", date="2026-01-05")["failed"] == ["one"]
    data(tmp_path, "one", [2], "2026-01-05")
    assert chains.run_all(tmp_path, run_id="n")["status"] == "success"
    assert jobs.logs(tmp_path, "two")[0]["run_date"] == "2026-01-05"
    assert table(tmp_path, "one") == [2] and table(tmp_path, "two") == [1]


@pytest.mark.parametrize("again", ["run", "run_all", "resume"])
def test_a_job_which_failed_before_it_began_in_a_run_of_all_runs_again(
    tmp_path, monkeypatch, again
):
    path = write(tmp_path, "orders", rows=[1, 2])
    apply(tmp_path, path)

    def broken(*args, **kwargs):
        raise ValueError("broken")

    with monkeypatch.context() as patch:
        patch.setattr(jobs, "fixed_date", broken)
        report = chains.run_all(tmp_path)
    assert report["failed"] == ["orders"]
    assert history(tmp_path, "orders") == [("failed", report["run_id"])]
    # What the history, the job list and the resume button read of that row.
    found = jobs.logs(tmp_path, "orders", latest=True)[0]
    assert found["night"] and found["tables_loaded"] == found["tables_total"] == 0
    assert found["resume"] == dict(available=False, reason="not_kept")
    assert overview.listing(tmp_path)
    with jobs.database(tmp_path) as db:
        assert overview.summaries(db, tmp_path, {"orders": ["shop.orders"]})
    with pytest.raises(Exception, match="not_kept"):
        jobs.run(tmp_path, path, resume=True)

    if again == "run":
        jobs.run(tmp_path, path)
    else:
        assert chains.run_all(tmp_path, resume=again == "resume")["status"] == "success"
    assert table(tmp_path, "orders") == [1, 2]
    # The day and the run of all which the history page reads.
    assert day_history.run(tmp_path, "orders", report["run_id"])
