"""Where trying again and running a range meet the run of all jobs."""

import signal
import subprocess
import sys
import threading
import urllib.request

import pytest
from history_core import run_view
from editor_core import browser, editor  # noqa: F401

from icebrewer import chains, cli, day_range, engine, i18n, jobs, notify, retry, storage

WAITS = "retry: {times: 2, wait: 1s}\n"


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(retry, "MIN_WAIT", 1)
    monkeypatch.setattr(retry, "POLL", 0.05)


def write(root, name, after=(), extra="", notifies=False):
    path = root / f"{name}.yaml"
    hook = "notify: {to: team, on: [failure, success]}\n"
    path.write_text(
        f"{extra}{hook if notifies else ''}after: {list(after)}\n"
        f"collect:\n  source: {name}.csv\n"
        f"serve:\n  shop.{name}: {{from: source, mode: append}}\n"
    )
    (root / f"{name}.csv").write_text("id\n1\n2\n")
    jobs.apply(root, path, validate=False)
    return path


def graph(root, **options):
    for name, after in (
        ("orders", ()),
        ("sales", ("orders",)),
        ("report", ("sales",)),
        ("payments", ()),
    ):
        write(root, name, after, **options)


def table(root, name):
    catalog = storage.catalog(root)
    if not catalog.table_exists(f"shop.{name}"):
        return None
    scan = catalog.load_table(f"shop.{name}").scan(selected_fields=("id",))
    return sorted(scan.to_arrow()["id"].to_pylist())


NAMES = ("orders", "sales", "report", "payments")
FULL = {name: [1, 2] for name in NAMES}


def tables(root):
    return {name: table(root, name) for name in NAMES}


def history(root, name):
    return jobs.logs(root, name)


@pytest.fixture
def broken(monkeypatch):
    """How often the load of a table cannot reach its server."""
    left = {}
    real = engine.execute

    def execute(doc, *args, **kwargs):
        for name in left:
            if f"serve.shop.{name} " in str(doc.get("locations")) and left[name]:
                left[name] -= 1
                raise ConnectionError("server is away")
        return real(doc, *args, **kwargs)

    monkeypatch.setattr(engine, "execute", execute)
    return left


def one_after_another(row):
    found = [a["started"] for a in row.get("attempts", [])] + [row["started"]]
    assert found == sorted(found) and len(set(found)) == len(found), found
    return [a["status"] for a in row.get("attempts", [])] + [row["status"]]


def test_a_night_waits_and_then_goes_on(tmp_path, broken, monkeypatch):
    graph(tmp_path, notifies=True, extra=WAITS)
    sent, said = [], []
    monkeypatch.setattr(notify.Chain, "finish", lambda self, ok: sent.append(ok))
    broken["orders"] = 1
    report = chains.run_all(
        tmp_path, retry=2, on_retry=lambda name, *_: said.append(name)
    )
    assert report["status"] == "success" and said == ["orders"] and sent == [True]
    assert tables(tmp_path) == FULL
    (row,) = history(tmp_path, "orders")
    assert one_after_another(row) == ["failed", "success"]


def test_followers_are_held_only_after_the_last_attempt(tmp_path, broken):
    graph(tmp_path, extra=WAITS)
    seen = []
    broken["orders"] = 3
    report = chains.run_all(
        tmp_path, on_retry=lambda *_: seen.append(len(history(tmp_path, "sales")))
    )
    assert seen == [0, 0]
    assert report["failed"] == ["orders"] and report["not_run"] == ["sales", "report"]
    assert tables(tmp_path) == dict(FULL, orders=None, sales=None, report=None)
    (row,) = history(tmp_path, "orders")
    assert one_after_another(row) == ["failed"] * 3

    report = chains.run_all(tmp_path, resume=True)
    assert report["status"] == "success" and tables(tmp_path) == FULL
    (row,) = history(tmp_path, "orders")
    assert one_after_another(row) == ["failed"] * 3 + ["success"]


def test_attempts_of_a_resume_which_is_tried_again(tmp_path, broken):
    graph(tmp_path, extra=WAITS)
    broken["orders"] = 3
    chains.run_all(tmp_path)
    broken["orders"] = 1
    assert chains.run_all(tmp_path, resume=True)["status"] == "success"
    (row,) = history(tmp_path, "orders")
    assert one_after_another(row) == ["failed"] * 4 + ["success"]
    assert tables(tmp_path) == FULL


def test_a_stop_while_it_waits_leaves_a_night_to_resume(tmp_path, broken):
    graph(tmp_path, extra=WAITS)
    broken["orders"] = 1

    def stop(name, waiting, error):
        (row,) = history(tmp_path, name)
        assert row["status"] == "running" and row["retry"]["attempt"] == 1
        seen = chains.view(tmp_path, row["run_id"])
        entry = next(j for j in seen["jobs"] if j["id"] == name)
        assert entry["status"] == "running" and entry["retry"]["times"] == 2
        retry.request_stop(tmp_path, name, row["run_id"])

    report = chains.run_all(tmp_path, on_retry=stop)
    assert report["failed"] == ["orders"] and report["not_run"] == ["sales", "report"]
    (row,) = history(tmp_path, "orders")
    assert one_after_another(row) == ["failed"]
    assert chains.run_all(tmp_path, resume=True)["status"] == "success"
    assert tables(tmp_path) == FULL


KILLED = """
import sys, time
from pathlib import Path
from icebrewer import chains, engine, retry
retry.MIN_WAIT, retry.POLL = 1, 0.05
real = engine.execute
calls = []
def execute(doc, *args, **kwargs):
    if "serve.shop.orders " in str(doc.get("locations")):
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("server is away")
        print("second", flush=True)
        time.sleep(60)
    return real(doc, *args, **kwargs)
engine.execute = execute
def waiting(*_):
    print("waiting", flush=True)
chains.run_all(Path(sys.argv[1]), on_retry=waiting)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="needs signals")
@pytest.mark.parametrize("at", ["waiting", "second"])
def test_a_night_killed_in_a_wait_or_the_next_attempt_goes_on(tmp_path, at):
    graph(tmp_path, extra="retry: {times: 2, wait: 2s}\n" if at == "second" else "retry: {times: 2, wait: 60s}\n")
    proc = subprocess.Popen(
        [sys.executable, "-c", KILLED, str(tmp_path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        while proc.stdout.readline().strip() != at:
            assert proc.poll() is None
    finally:
        proc.send_signal(signal.SIGKILL)
        proc.wait(10)
    assert chains.run_all(tmp_path, resume=True)["status"] == "success"
    assert tables(tmp_path) == FULL
    (row,) = history(tmp_path, "orders")
    stopped = ["interrupted"] if row["attempts"][-1]["status"] == "interrupted" else ["failed"]
    before = ["failed"] if at == "second" else []
    assert one_after_another(row) == before + stopped + ["success"]


@pytest.mark.parametrize("option", [("--from", "2026-01-05"), ("--to", "2026-01-05"), ("--again",)])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_range_of_all_jobs_is_refused(tmp_path, monkeypatch, capsys, lang, option):
    graph(tmp_path)
    monkeypatch.setenv("ICEBREWER_LANG", lang)
    monkeypatch.setattr(
        sys, "argv", ["icebrewer", "--root", str(tmp_path), "run", "--all", *option]
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code
    assert i18n.strings(lang)["allRange"] in capsys.readouterr().err
    assert tables(tmp_path) == {name: None for name in NAMES}


DAYS = ["2026-01-05", "2026-01-06", "2026-01-07"]
DATED = """run_date: {{days_ago: 1}}
after: {after}
collect:
  o: {name}_{{run_date}}.csv
serve:
  shop.{name}: {{from: o, mode: replace_date, date_column: day}}
"""


def dated(root):
    for name, after in (("top", []), ("left", ["top"]), ("right", ["top"]), ("end", ["left"])):
        path = root / f"{name}.yaml"
        path.write_text(DATED.format(name=name, after=after))
        for day in DAYS:
            (root / f"{name}_{day}.csv").write_text(f"id,day\n1,{day}\n")
        jobs.apply(root, path, validate=False)


def days_of(root, name):
    catalog = storage.catalog(root)
    if not catalog.table_exists(f"shop.{name}"):
        return []
    scan = catalog.load_table(f"shop.{name}").scan()
    return sorted(str(v) for v in scan.to_arrow()["day"].to_pylist())


def test_a_failed_branch_stops_the_range_and_its_day_is_finished_later(tmp_path):
    dated(tmp_path)
    missing = tmp_path / f"left_{DAYS[1]}.csv"
    missing.unlink()
    with pytest.raises(day_range.RangeFailed) as failed:
        day_range.run(tmp_path, "top", DAYS[0], DAYS[-1])
    assert [d["status"] for d in failed.value.days] == ["success", "failed", "notrun"]
    assert days_of(tmp_path, "right") == DAYS[:2]
    assert days_of(tmp_path, "left") == days_of(tmp_path, "end") == DAYS[:1]
    assert history(tmp_path, "end")[0]["status"] == "not_run"
    assert [d["status"] for d in day_range.plan(tmp_path, "top", DAYS[0], DAYS[-1])] == [
        "skipped",
        "waiting",
        "waiting",
    ]
    missing.write_text(f"id,day\n1,{DAYS[1]}\n")
    day_range.run(tmp_path, "top", DAYS[0], DAYS[-1])
    for name in ("top", "left", "right", "end"):
        assert days_of(tmp_path, name) == DAYS, name


def test_a_day_with_a_held_job_is_not_done_by_an_older_success(tmp_path):
    dated(tmp_path)
    day_range.run(tmp_path, "top", DAYS[0], DAYS[0])
    # The whole day again, and this time a branch fails and holds back "end".
    (tmp_path / f"left_{DAYS[0]}.csv").unlink()
    with pytest.raises(day_range.RangeFailed):
        day_range.run(tmp_path, "top", DAYS[0], DAYS[0], again=True)
    (tmp_path / f"left_{DAYS[0]}.csv").write_text(f"id,day\n1,{DAYS[0]}\n")
    # The branch is repaired by itself. "end" has not seen what it loaded.
    jobs.run(tmp_path, "left", only=True, date=DAYS[0])
    plan = day_range.plan(tmp_path, "top", DAYS[0], DAYS[0])
    assert [d["status"] for d in plan] == ["waiting"]


@pytest.mark.parametrize("flags,left", [([], True), (["--stop-on-failure"], False)])
def test_a_range_follows_the_rule_of_stopping(tmp_path, monkeypatch, capsys, flags, left):
    dated(tmp_path)
    (tmp_path / f"left_{DAYS[0]}.csv").unlink()
    monkeypatch.setattr(
        sys,
        "argv",
        ["icebrewer", "--root", str(tmp_path), "run", "top", "--from", DAYS[0], "--to", DAYS[0], *flags],
    )
    with pytest.raises(SystemExit):
        cli.main()
    assert bool(days_of(tmp_path, "right")) is left


# The first load of the orders table cannot reach its server, and waits.
AWAY = """
from icebrewer import engine, retry
retry.MIN_WAIT, retry.POLL = 1, 0.05
real = engine.execute
calls = []
def execute(doc, *args, **kwargs):
    if "serve.shop.orders " in str(doc.get("locations")) and not calls:
        calls.append(1)
        raise ConnectionError("server is away")
    return real(doc, *args, **kwargs)
engine.execute = execute
"""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_run_whose_request_is_cut_in_a_wait_is_found_again(
    tmp_path,
    browser,  # noqa: F811
    lang,
):
    from playwright.sync_api import expect

    write(tmp_path, "orders", extra="retry: {times: 1, wait: 6s}\n")
    words = i18n.strings(lang)
    asked, threads = [], []

    def cut(route):
        """The server gets the request, and the browser never its answer."""
        request = route.request
        headers = {
            k: v
            for k, v in request.all_headers().items()
            if not k.startswith(":") and k not in ("content-length", "host")
        }
        ask = urllib.request.Request(
            request.url, data=request.post_data_buffer, headers=headers
        )
        thread = threading.Thread(
            target=lambda: urllib.request.urlopen(ask, timeout=60).read(), daemon=True
        )
        thread.start()
        threads.append(thread)
        asked.append(1)
        route.abort("connectionreset")

    with editor(tmp_path, browser, lang, AWAY) as page:
        page.goto(page.url.split("?")[0].removesuffix("jobs") + "?job=orders")
        expect(page.locator("#go")).to_be_enabled()
        page.route("**/run", cut)
        page.click("#go")
        if page.locator("#appendConfirm[open]").count():
            page.locator("#appendConfirm button").last.click()
        head = page.locator("#st")
        expect(head).to_have_text(words["rtState"], timeout=60_000)
        expect(head).to_have_text(words["success"], timeout=60_000)
        for thread in threads:
            thread.join(30)
    assert asked == [1]
    (row,) = history(tmp_path, "orders")
    assert one_after_another(row) == ["failed", "success"]
    assert table(tmp_path, "orders") == [1, 2]


@pytest.mark.skipif(sys.platform == "win32", reason="needs signals")
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_history_of_a_night_names_the_job_which_waits(
    tmp_path,
    browser,  # noqa: F811
    lang,
):
    from playwright.sync_api import expect

    graph(tmp_path, extra="retry: {times: 2, wait: 60s}\n")
    words = i18n.strings(lang)
    proc = subprocess.Popen(
        [sys.executable, "-c", KILLED, str(tmp_path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        while proc.stdout.readline().strip() != "waiting":
            assert proc.poll() is None
        with editor(tmp_path, browser, lang) as page:
            page.goto(page.url.split("?")[0].removesuffix("jobs") + "?job=orders&history")
            run_view(page)
            line = page.locator("#night tr[data-job=orders]")
            expect(line).to_contain_text(words["rtState"])
            expect(line).to_contain_text(
                "Trying again in" if lang == "en" else "뒤 다시 시도해요"
            )
    finally:
        proc.send_signal(signal.SIGKILL)
        proc.wait(10)
