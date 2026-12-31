"""The run history by day and the page of a table: what the server answers."""

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

import pytest
from editor_core import browser, editor  # noqa: F401
from test_jobs_table import define, record

from icebrewer import day_history, jobs, overview, project_files, storage, table_view

# Midnight in Seoul, so that no day of the page is a day of the server.
FIRST = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)
EDGES = [(FIRST + timedelta(days=i)).isoformat() for i in range(8)]


def at(root, job, when, status="success", **options):
    """A run of ``job`` which started at ``when``."""
    run_id = record(root, job, status, **options)
    with jobs.database(root) as db:
        db.execute(
            "UPDATE runs SET started=? WHERE run_id=?", (when.isoformat(), run_id)
        )
    return run_id


def test_a_week_counts_by_the_days_of_the_screen(tmp_path):
    define(tmp_path, "orders")
    define(tmp_path, "sales", title="매출")
    second = FIRST + timedelta(days=1)
    at(tmp_path, "orders", FIRST - timedelta(microseconds=1))
    at(tmp_path, "orders", FIRST, rows=4)
    at(tmp_path, "orders", second - timedelta(microseconds=1), "failed")
    at(tmp_path, "sales", second, "partial", tables=("d.t", "d.u"), loaded=1)
    at(tmp_path, "sales", FIRST + timedelta(days=7), "failed")
    found = day_history.week(tmp_path, EDGES, 0)
    assert [d["total"] for d in found["days"]] == [2, 1, 0, 0, 0, 0, 0]
    assert [d["attention"] for d in found["days"]] == [1, 1, 0, 0, 0, 0, 0]
    assert [r["status"] for r in found["runs"]] == ["failed", "success"]
    assert found["first"].startswith("2026-12-21T14:59:59.999999")
    assert [(j["id"], j["name"]) for j in found["choices"]] == [
        ("orders", "orders"),
        ("sales", "매출"),
    ]
    failed, done = found["runs"]
    assert failed["error"] == "Step failed" and failed["step"] == "d.t"
    assert done["tables"] == [
        dict(table="d.t", committed=4, added=0, updated=0, deleted=0)
    ]

    only = day_history.week(tmp_path, EDGES, 0, only="attention")
    assert [r["status"] for r in only["runs"]] == ["failed"]
    assert only["days"][0]["total"] == 2
    short = day_history.week(tmp_path, EDGES, 0, limit=1)
    assert len(short["runs"]) == 1 and short["more"] == 1
    one = day_history.week(tmp_path, EDGES, 1, job="sales")
    assert [d["total"] for d in one["days"]] == [0, 1, 0, 0, 0, 0, 0]
    assert [r["name"] for r in one["runs"]] == ["매출"]


def test_a_week_is_asked_for_in_full(tmp_path):
    empty = day_history.week(tmp_path, EDGES, 6)
    assert not empty["any"] and not empty["runs"] and empty["first"] is None
    for edges, day in ((EDGES[:7], 0), (EDGES[::-1], 0), (EDGES, 7), (EDGES, "1")):
        with pytest.raises(ValueError):
            day_history.week(tmp_path, edges, day)
    with pytest.raises(ValueError):
        day_history.week(tmp_path, ["2026-12-21T00:00:00"] * 8, 0)


def test_ten_thousand_runs_are_read_one_week_at_a_time(tmp_path, monkeypatch):
    define(tmp_path, "orders")
    record(tmp_path, "orders", rows=2)
    with jobs.database(tmp_path) as db:
        row = db.execute("SELECT steps,sources FROM runs").fetchone()
        db.execute("DELETE FROM runs")
        # 25 runs a day for 400 days, the newest in the week which is asked for.
        db.executemany(
            "INSERT INTO runs(job,run_id,started,status,duration,steps,sources)"
            " VALUES ('orders',?,?,'success',1,?,?)",
            (
                (
                    f"{i:032x}",
                    (FIRST + timedelta(days=6 - i // 25, seconds=i % 25)).isoformat(),
                    *row,
                )
                for i in range(10_000)
            ),
        )
    read = []
    loads = json.loads

    def counted(text):
        read.append(text)
        return loads(text)

    monkeypatch.setattr(day_history.json, "loads", counted)
    began = time.monotonic()
    found = day_history.week(tmp_path, EDGES, 6, limit=20)
    took = time.monotonic() - began
    assert [d["total"] for d in found["days"]] == [25] * 7
    assert len(found["runs"]) == 20 and found["more"] == 5
    # Only the rows which are shown have their record read.
    assert len(read) == 40
    assert took < 2, took


JOB = """name: 주문 가져오기
collect:
  orders: orders.csv
transform:
  paid:
    from: orders
    filter: amount > 0
serve:
  shop.orders:
    from: paid
    mode: overwrite
"""


def ran(root, monkeypatch, text=JOB):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    (root / "orders.csv").write_text("id,amount\n1,5\n2,0\n3,7\n")
    path = root / "orders.yaml"
    path.write_text(text)
    jobs.apply(root, path)
    jobs.run(root, "orders", run_id="a" * 32)
    return path


def test_a_run_shows_the_flow_as_it_was_then(tmp_path, monkeypatch):
    path = ran(tmp_path, monkeypatch)
    found = day_history.run(tmp_path, "orders", "a" * 32)
    assert not found["changed"] and found["registered"]
    assert [(s["kind"], s["inputs"]) for s in found["flow"]] == [
        ("file", []),
        ("filt", ["orders"]),
        ("load", ["paid"]),
    ]
    assert found["steps"]["paid"]["rows"] == 2

    path.write_text(JOB.replace("amount > 0", "amount > 6"))
    jobs.apply(tmp_path, path)
    found = day_history.run(tmp_path, "orders", "a" * 32)
    assert found["changed"]
    assert [s["key"] for s in found["flow"]] == ["orders", "paid", "publish"]

    for kept in (tmp_path / ".icebrewer" / "versions").glob("*.yaml"):
        kept.unlink()
    found = day_history.run(tmp_path, "orders", "a" * 32)
    # Today's flow is not drawn as if it were that of the run.
    assert found["flow"] is None and found["changed"]
    assert list(found["steps"]) == ["orders", "paid", "publish"]
    with pytest.raises(ValueError):
        day_history.run(tmp_path, "orders", "b" * 32)


def test_a_table_and_its_rollback(tmp_path, monkeypatch):
    ran(tmp_path, monkeypatch)
    (tmp_path / "orders.csv").write_text("id,amount\n4,1\n")
    jobs.run(tmp_path, "orders", run_id="b" * 32)
    found = table_view.view(tmp_path, "shop.orders", "en")
    assert [c["name"] for c in found["columns"]] == ["id", "amount"]
    assert found["values"] == [["4", "1"]]
    assert [(s["rows"], s["change"], s["current"]) for s in found["snapshots"]] == [
        (1, -1, True),
        (2, 2, False),
    ]
    assert found["total"] == 2 and found["rows"] == 1
    writer = found["writer"]
    assert writer["name"] == "주문 가져오기" and writer["last"]["status"] == "ok"
    assert writer["steps"]["paid"]["rows"] == 1
    [listed] = table_view.tree(tmp_path)["tables"]
    assert (listed["table"], listed["status"]) == ("shop.orders", "ok")
    assert table_view.view(tmp_path, "shop.none", "en") == dict(missing=True)

    new, old = found["snapshots"]
    with pytest.raises(ValueError):
        table_view.rollback(tmp_path, "shop.orders", old["id"], old["id"])
    table_view.rollback(tmp_path, "shop.orders", old["id"], new["id"])
    table = storage.catalog(tmp_path).load_table("shop.orders")
    assert table.scan().to_arrow().num_rows == 2


def ask(url, action, body, lang="en"):
    request = Request(
        f"{url}/{action}",
        json.dumps(body).encode(),
        {"Origin": url, "Content-Type": "application/json", "Cookie": f"lang={lang}"},
    )
    with urlopen(request, timeout=60) as answer:
        return json.load(answer)


def test_the_server_answers_in_the_words_of_the_page(tmp_path, monkeypatch):
    from test_care_pages import serve

    path = ran(tmp_path, monkeypatch)
    (tmp_path / "orders.csv").unlink()
    with pytest.raises(ValueError):
        jobs.run(tmp_path, "orders", run_id="c" * 32)
    proc, url = serve(tmp_path, "en")
    try:
        now = datetime.now(timezone.utc)
        edges = [(now + timedelta(days=i - 6, hours=-1)).isoformat() for i in range(8)]
        week = ask(url, "history_week", dict(edges=edges, day=6), "ko")
        assert "error" not in week, week
        failed, done = week["runs"]
        assert failed["reason"] == "파일이 없어요: orders.csv"
        assert "error" not in failed and "reason" not in done
        one = ask(url, "history_run", dict(job="orders", run_id="c" * 32))
        assert one["going"] is False
        assert "orders.csv" in one["steps"]["orders"]["reason"]
        assert one["resume"]["available"]
        tables = ask(url, "table_tree", {})["tables"]
        assert [(t["table"], t["status"]) for t in tables] == [("shop.orders", "failed")]

        # The file is there now, and the run goes on where it stopped.
        (tmp_path / "orders.csv").write_text("id,amount\n1,5\n2,8\n")
        ask(url, "resume_run", dict(job="orders", run_id="c" * 32))
        for _ in range(600):
            one = ask(url, "history_run", dict(job="orders", run_id="c" * 32))
            if not one["going"] and one["status"] != "running":
                break
            time.sleep(0.1)
        assert one["status"] == "success" and "refused" not in one
        assert [a["status"] for a in one["attempts"]] == ["failed"]

        # A resume which cannot be is said.
        path.write_text(JOB.replace("amount > 0", "amount > 1"))
        ask(url, "resume_run", dict(job="orders", run_id="a" * 32))
        for _ in range(600):
            one = ask(url, "history_run", dict(job="orders", run_id="a" * 32))
            if not one["going"]:
                break
            time.sleep(0.1)
        assert one["refused"]["orders"]
    finally:
        proc.kill()
        proc.wait(timeout=60)


def test_a_run_of_all_jobs_from_the_list(tmp_path, monkeypatch):
    from test_care_pages import serve

    ran(tmp_path, monkeypatch)
    proc, url = serve(tmp_path, "en")
    try:
        run_id = ask(url, "run_all", {})["run_id"]
        for _ in range(600):
            night = ask(url, "night", dict(run_id=run_id))["night"]
            if night and not night["running"]:
                break
            time.sleep(0.1)
        assert [(j["id"], j["status"]) for j in night["jobs"]] == [
            ("orders", "success")
        ]
        assert len(jobs.logs(tmp_path, "orders")) == 2
    finally:
        proc.kill()
        proc.wait(timeout=60)


def test_rules_of_a_check_name_their_columns():
    step = dict(
        unique="id",
        not_null=["id", "amount"],
        range={"amount": [0, 9]},
        min_rows=1,
    )
    assert day_history.rules(step) == [
        dict(rule="unique", columns=["id"]),
        dict(rule="min_rows", columns=[]),
        dict(rule="not_null", columns=["id", "amount"]),
        dict(rule="range", columns=["amount"]),
    ]


def test_a_job_of_a_run_of_all_is_opened_and_resumed(tmp_path, monkeypatch):
    from test_care_pages import serve

    ran(tmp_path, monkeypatch)
    (tmp_path / "orders.csv").unlink()
    proc, url = serve(tmp_path, "en")
    try:
        run_id = ask(url, "run_all", {})["run_id"]
        for _ in range(600):
            night = ask(url, "night", dict(run_id=run_id))["night"]
            if night and not night["running"]:
                break
            time.sleep(0.1)
        one = dict(job="orders", run_id=run_id)
        assert ask(url, "history_run", one)["status"] == "failed"
        (tmp_path / "orders.csv").write_text("id,amount\n1,5\n2,8\n")
        found = ask(url, "resume_run", one)
        for _ in range(600):
            if not found["going"] and found["status"] not in ("running", "failed"):
                break
            time.sleep(0.1)
            found = ask(url, "history_run", one)
        assert found["status"] == "success"
    finally:
        proc.kill()
        proc.wait(timeout=60)


def test_a_day_which_cannot_be_read_shows_no_other_day(tmp_path, browser):  # noqa: F811
    define(tmp_path, "orders")
    now = datetime.now(timezone.utc)
    at(tmp_path, "orders", now)
    at(tmp_path, "orders", now - timedelta(days=1))
    yesterday = (now - timedelta(days=1)).astimezone().date().isoformat()
    with editor(tmp_path, browser, "en") as page:
        page.goto(page.url.split("?")[0].rstrip("/") + "/history")
        rows = page.locator("#runs tbody tr")
        rows.first.wait_for()
        assert rows.count() == 1
        page.route("**/history_week", lambda route: route.abort())
        page.click(f'[data-day="{yesterday}"]')
        page.locator("#error").filter(has_text=".").wait_for()
        assert rows.count() == 0 and page.locator("#dayTitle").count() == 0
        page.unroute("**/history_week")
        rows.first.wait_for()
        assert rows.count() == 1


def test_a_job_which_only_has_a_file_is_called_by_its_name(tmp_path):
    (tmp_path / "매출.yaml").write_text(
        "collect:\n  a: in.csv\nserve:\n  d.t: {from: a, mode: overwrite}\n",
        encoding="utf-8",
    )
    key = project_files.job_id(tmp_path / "매출.yaml")
    run_id = at(tmp_path, key, FIRST)
    found = day_history.week(tmp_path, EDGES, 0)
    assert [r["name"] for r in found["runs"]] == ["매출.yaml"]
    assert found["choices"] == [dict(id=key, name="매출.yaml")]
    assert day_history.run(tmp_path, key, run_id)["name"] == "매출.yaml"


def test_a_day_of_a_narrow_window_holds_its_words(tmp_path, browser):  # noqa: F811
    define(tmp_path, "orders")
    at(tmp_path, "orders", datetime.now(timezone.utc))
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size(dict(width=700, height=800))
        page.goto(page.url.split("?")[0].rstrip("/") + "/history")
        page.locator(".days em.good").first.wait_for()
        assert page.locator(".days em").evaluate_all(
            """all => all.filter(e => e.getBoundingClientRect().right
                > e.closest('button').getBoundingClientRect().right - 1).length"""
        ) == 0


def test_a_registered_job_without_a_name_is_called_by_its_file(tmp_path):
    (tmp_path / "in.csv").write_text("id\n1\n")
    file = tmp_path / "매출.yaml"
    file.write_text(
        "collect:\n  a: in.csv\nserve:\n  d.t: {from: a, mode: overwrite}\n",
        encoding="utf-8",
    )
    jobs.apply(tmp_path, file)
    key = project_files.job_id(file)
    assert [(j["id"], j["name"]) for j in overview.listing(tmp_path)] == [
        (key, "매출.yaml")
    ]
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0)
    edges = [(today + timedelta(days=i)).isoformat() for i in range(8)]
    at(tmp_path, key, today)
    assert day_history.week(tmp_path, edges, 0)["runs"][0]["name"] == "매출.yaml"
    assert jobs.called(tmp_path, key) == "매출.yaml"


def test_the_command_line_calls_such_a_job_by_its_file(tmp_path):
    (tmp_path / "매출.yaml").write_text(
        "collect:\n  a: missing.csv\nserve:\n  d.t: {from: a, mode: overwrite}\n",
        encoding="utf-8",
    )
    (tmp_path / "missing.csv").write_text("id\n1\n")
    jobs.apply(tmp_path, tmp_path / "매출.yaml")
    (tmp_path / "missing.csv").unlink()
    said = subprocess.run(
        [sys.executable, "-c", "from icebrewer.entry import main; main()",
         "run", "--all", "--root", str(tmp_path), "--lang", "en"],
        cwd=tmp_path, capture_output=True, text=True, timeout=240,
    )
    assert "매출.yaml" in said.stdout + said.stderr
    assert "job_" not in said.stdout + said.stderr
