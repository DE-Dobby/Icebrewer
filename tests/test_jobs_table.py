"""The jobs list as one table: what the server reads and what the page does."""

import json
import os
import sqlite3
from contextlib import closing, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from editor_core import until
from test_editor_menus import browser, editor  # noqa: F401

from icebrewer import (
    i18n,
    jobs,
    overview,
    project_files,
    resume,
    server,
    storage,
)


def definition(tables, title=None, after=()):
    text = f"name: {json.dumps(title, ensure_ascii=False)}\n" if title else ""
    if after:
        text += f"after: {json.dumps(list(after))}\n"
    text += "collect:\n  a: a.csv\nserve:\n"
    return text + "".join(f"  {t}: {{from: a, mode: overwrite}}\n" for t in tables)


def define(root, name, tables=("d.t",), **options):
    """Register without running the engine."""
    path = root / f"{name}.yaml"
    path.write_text(definition(tables, **options))
    (root / "a.csv").write_text("id\n1\n2\n")
    with jobs.database(root) as db:
        db.execute(
            "INSERT OR REPLACE INTO jobs VALUES (?,?,?)",
            (name, str(path.resolve()), path.read_text()),
        )
    return path


def record(
    root,
    name,
    status="success",
    minutes=1,
    *,
    tables=("d.t",),
    rows=None,
    added=0,
    deleted=0,
    loaded=None,
    error=None,
    uncertain=(),
):
    """Add one run to history, the way a finished run leaves it."""
    keys = [f"s{i}" for i in range(len(tables))]
    if loaded is None:
        loaded = len(tables) if status == "success" else 0
    steps = {}
    for i, (key, table) in enumerate(zip(keys, tables)):
        steps[key] = dict(status="done", table=table, title=table)
        if i < loaded and rows is not None:
            steps[key].update(committed=rows, added=added, deleted=deleted, updated=0)
        if i == loaded and status != "success":
            steps[key].update(status="failed", error=error or "Step failed")
        if status == "running":
            steps[key].update(status="running" if i == 0 else "waiting")
    state = dict(
        targets=dict(zip(keys, tables)),
        loaded={k: rows for k in keys[:loaded]},
        uncertain=[keys[i] for i in uncertain],
    )
    started = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    with jobs.database(root) as db:
        count = db.execute("SELECT count(*) FROM runs").fetchone()[0]
        run_id = f"{count:032x}"
        db.execute(
            "INSERT INTO runs(job,run_id,started,status,duration,steps,sources,revision)"
            " VALUES (?,?,?,?,?,?,?,'x')",
            (
                name,
                run_id,
                started.isoformat(),
                status,
                1.25,
                json.dumps(steps),
                json.dumps({resume.KEY: state}),
            ),
        )
    return run_id


def by_id(root):
    return {j["id"]: j for j in overview.listing(root)}


def test_rows_come_from_recorded_loads_without_a_catalog(tmp_path, monkeypatch):
    path = tmp_path / "job.yaml"
    path.write_text(definition(["d.t"]))
    (tmp_path / "a.csv").write_text("id\n1\n2\n3\n")
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "job")
    (tmp_path / "a.csv").write_text("id\n1\n")
    jobs.run(tmp_path, "job")

    def forbidden(*args, **kwargs):
        raise AssertionError("The list opened a catalog")

    monkeypatch.setattr(storage, "catalog", forbidden)
    item = by_id(tmp_path)["job"]
    last = item["last"]
    assert item["targets"] == [
        dict(
            table="d.t",
            rows=1,
            added=1,
            updated=0,
            deleted=3,
            run_id=last["run_id"],
            started=last["started"],
        )
    ]
    assert [r["status"] for r in item["history"]] == ["success", "success"]


def test_unknown_zero_and_older_publications(tmp_path):
    define(tmp_path, "never")
    define(tmp_path, "empty")
    record(tmp_path, "empty", rows=0)
    define(tmp_path, "broken", ["d.a", "d.b"])
    record(tmp_path, "broken", tables=["d.a", "d.b"], rows=7, minutes=100)
    for n in range(9):
        record(tmp_path, "broken", "failed", 20 - n, tables=["d.a", "d.b"])
    define(tmp_path, "unsure")
    record(tmp_path, "unsure", rows=4, minutes=5)
    record(tmp_path, "unsure", "failed", uncertain=[0])

    items = by_id(tmp_path)
    assert items["never"]["targets"] == [dict(table="d.t")]
    assert items["never"]["last"] is None and items["never"]["history"] == []
    assert items["empty"]["targets"][0]["rows"] == 0
    # The load is older than the seven runs on screen.
    assert [t["rows"] for t in items["broken"]["targets"]] == [7, 7]
    assert len(items["broken"]["history"]) == 7
    started = [r["started"] for r in items["broken"]["history"]]
    assert started == sorted(started)
    assert items["unsure"]["targets"] == [dict(table="d.t")]
    assert items["unsure"]["last"]["needs_reconciliation"] == ["d.t"]


def test_dead_run_is_closed_and_a_live_one_is_not(tmp_path):
    define(tmp_path, "live")
    record(tmp_path, "live", "running")
    define(tmp_path, "dead")
    record(tmp_path, "dead", "running")
    with jobs.lock(tmp_path, "live"):
        items = by_id(tmp_path)
    assert items["live"]["last"]["status"] == "running"
    assert items["live"]["last"]["completed"] == 0
    assert items["live"]["last"]["total"] == 1
    assert items["dead"]["last"]["status"] in ("failed", "interrupted")


@pytest.mark.parametrize("count", [3, 60])
def test_no_query_per_job(tmp_path, monkeypatch, count):
    for i in range(count):
        define(tmp_path, f"job{i}")
        record(tmp_path, f"job{i}", rows=i)
    statements, opened = [], []
    connect = sqlite3.connect

    def traced(*args, **kwargs):
        db = connect(*args, **kwargs)
        opened.append(db)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(sqlite3, "connect", traced)
    assert len(overview.listing(tmp_path)) == count
    assert len(opened) == 1
    assert len([s for s in statements if s.startswith("SELECT")]) <= 6


def test_files_carry_names_tables_history_and_register(tmp_path):
    (tmp_path / "a.csv").write_text("id\n1\n")
    path = tmp_path / "monthly.yaml"
    path.write_text(definition(["finance.monthly"], "Month close"))
    for query in ("", "finance.monthly", "month close", "monthly.yaml"):
        found = server.request(None, "files", {"query": query}, tmp_path)
        assert found["files"] == ["monthly.yaml"], query
    assert not server.request(None, "files", {"query": "zzz"}, tmp_path)["files"]
    info = found["fileInfo"]["monthly.yaml"]
    assert (info["name"], info["tables"]) == ("Month close", ["finance.monthly"])
    assert info["last"] is None and info["targets"] == [{"table": "finance.monthly"}]

    done = server.request(
        None,
        "register",
        dict(filename=path.name, revision=info["revision"], applied=info["applied"]),
        tmp_path,
    )
    assert done["job"] == "monthly"
    assert done["revision"] == by_id(tmp_path)["monthly"]["revision"]
    assert not server.request(None, "files", {}, tmp_path)["files"]


def test_draft_rows_name_their_tables(tmp_path):
    state = {"steps": {"l": {"type": "load", "table": "shop.coupon", "inputs": []}}}
    body = {"path": None, "name": "Coupons", "state": state}
    assert server.request(None, "draft_put", body, tmp_path)["id"]
    (item,) = server.request(None, "list", {}, tmp_path)["jobs"]
    assert item["draft_only"] and item["tables"] == ["shop.coupon"]


def project(root):
    """One job in each state, plus an unsaved draft."""
    define(root, "zebra", ["shop.daily", "shop.audit"], title="Zebra orders")
    both = ["shop.daily", "shop.audit"]
    record(root, "zebra", tables=both, rows=22, added=22, minutes=300)
    record(
        root,
        "zebra",
        "partial",
        10,
        tables=both,
        rows=30,
        added=8,
        loaded=1,
        error="Expected at least 30 rows, found 22",
    )
    define(root, "yak", title="Yak join")
    record(root, "yak", "running", 1)
    define(root, "apple", ["shop.sales"], title="Apple sales")
    for n in range(5):
        record(
            root, "apple", tables=["shop.sales"], rows=4484964, added=1198, minutes=n
        )
    define(root, "mango", ["shop.stock"], title="Mango stock", after=["apple"])
    server.request(
        None,
        "draft_put",
        {"path": None, "name": "Coupon draft", "state": {"steps": {}}},
        root,
    )


def open_jobs(page, width=1280, height=720):
    page.set_viewport_size({"width": width, "height": height})
    page.goto(page.url.split("?")[0].removesuffix("jobs") + "jobs")
    page.locator("#items tr").first.wait_for()


def names(page):
    return page.locator("#items th .title").all_inner_texts()


def row(page, key):
    return page.locator(f'#items tr[data-id="{key}"]')


def no_sideways_scroll(page):
    return page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_order_filters_search_and_semantics(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    with jobs.lock(tmp_path, "yak"), editor(tmp_path, browser, lang) as page:
        open_jobs(page)
        assert names(page) == [
            "Yak join",
            "Zebra orders",
            "Apple sales",
            "Coupon draft",
            "Mango stock",
            "Order import",
        ]
        assert page.get_by_role("table", name=t["jobs"]).count() == 1
        assert page.get_by_role("columnheader").count() == 7
        # The six jobs, and over them what runs and the rest.
        assert page.get_by_role("rowheader").count() == 8
        chips = page.locator("#count button:visible")
        assert [c.split("\n")[0].rstrip(" 0123456789") for c in chips.all_inner_texts()] == [
            t["filterAll"],
            t["filterAttention"],
            t["running"],
            t["filterOk"],
        ]
        assert chips.locator("b").all_inner_texts() == ["6", "1", "1", "1"]
        zebra = row(page, "zebra")
        assert zebra.locator(".state").inner_text().endswith(t["partialRun"])
        assert t["listMinRows"].format(
            n="30" + t["rows"], actual="22" + t["rows"]
        ) in zebra.inner_text()
        assert t["loadedSummary"].format(loaded=1, total=2) in zebra.inner_text()
        rows_count = t["rowsCount"].format(count="4,484,964")
        apple = row(page, "apple").inner_text()
        assert rows_count in apple
        assert t["rowsAdded"].format(count=t["rowsCount"].format(count="1,198")) in apple
        assert t["runsNext"].format(jobs="Mango stock") in apple
        assert row(page, "mango").locator(".rows").inner_text() == "–"
        assert t["notRunYet"] in row(page, "mango").inner_text()
        assert t["notSaved"] in page.inner_text("#items")
        running = row(page, "yak").inner_text()
        assert t["stepsOf"].format(done=0, total=1) in running
        # It runs elsewhere, outside the line, so it cannot be stopped here.
        assert row(page, "yak").locator(".run").count() == 0
        assert zebra.locator(".fix").get_attribute("href") == "/?job=zebra&fix"

        page.click('[data-filter="ok"]')
        assert names(page) == ["Apple sales"]
        page.click('[data-filter="all"]')
        for query, expected in (
            ("shop.stock", ["Mango stock"]),
            ("zebra.yaml", ["Zebra orders"]),
            ("yak", ["Yak join"]),
            ("orders.yaml", ["Order import"]),
        ):
            page.fill("#jobSearch", query)
            page.wait_for_function(
                "n => [...document.querySelectorAll('#items th .title')]"
                ".map(e => e.textContent).join() === n",
                arg=",".join(expected),
            )
        page.fill("#jobSearch", "nothing like this")
        page.locator("#items p").filter(has_text=t["noMatchJob"]).wait_for()


def test_zero_filters_are_hidden_and_empty_project(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        open_jobs(page)
        assert page.locator("#count button:visible").count() == 1
        (tmp_path / "orders.yaml").unlink()
        page.reload()
        page.locator("#items p").wait_for()
        assert page.inner_text("#items p") == t["noJobs"]
        assert page.is_visible("#newJob") and no_sideways_scroll(page)


@pytest.mark.parametrize("how", ["pointer", "keyboard"])
def test_row_stays_under_pointer_and_focus(tmp_path, browser, how):  # noqa: F811
    for name in ("alpha", "beta", "gamma"):
        define(tmp_path, name)
        record(tmp_path, name, rows=1)
    with editor(tmp_path, browser, "en") as page:
        open_jobs(page)
        gamma = row(page, "gamma")
        if how == "pointer":
            gamma.hover()
        else:
            gamma.locator(".run").focus()
        before = gamma.bounding_box()
        record(tmp_path, "gamma", "failed", 0)
        gamma.locator(".state.failed").wait_for(timeout=8000)
        assert names(page)[:3] == ["alpha", "beta", "gamma"]
        assert gamma.bounding_box()["y"] == before["y"]
        if how == "keyboard":
            # Run turned into Fix, and the keyboard stayed with it.
            assert gamma.locator(".fix:focus").count() == 1
            page.locator("#jobSearch").focus()
        else:
            page.mouse.move(5, 5)
        page.wait_for_function(
            "() => document.querySelector('#items th .title').textContent === 'gamma'"
        )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_change_belongs_to_the_run_that_loaded(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    both = ["d.kept", "d.fresh"]
    define(tmp_path, "part", both)
    record(tmp_path, "part", tables=both, rows=9, added=5, minutes=3000)
    record(tmp_path, "part", "partial", 1, tables=["d.fresh"], rows=12, added=3, loaded=1)
    define(tmp_path, "lost")
    record(tmp_path, "lost", rows=9, added=5, minutes=3000)
    record(tmp_path, "lost", "failed", 2)
    with editor(tmp_path, browser, lang) as page:
        open_jobs(page)
        added = t["rowsAdded"].format(count="5" + t["rows"])
        since = t["keptFrom"].split("{time}")[-1 if lang == "ko" else 0].strip()
        for key in ("part", "lost"):
            text = row(page, key).locator(".rows").inner_text()
            assert added not in text and since in text, text
        part = row(page, "part").locator(".rows .pair")
        assert since in part.nth(0).inner_text()
        assert t["rowsAdded"].format(count="3" + t["rows"]) in part.nth(1).inner_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_time_inside_a_sentence_has_no_capital(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    define(tmp_path, "lost")
    record(tmp_path, "lost", rows=9, added=5, minutes=0.5)
    # A later run which loaded nothing, so the count names the time of the one before.
    record(tmp_path, "lost", loaded=0, minutes=0)
    with editor(tmp_path, browser, lang) as page:
        open_jobs(page)
        inside = t["countFrom"].format(time=t["justNow"].lower())
        assert inside in row(page, "lost").locator(".rows").inner_text()
        # Where the time stands alone, the capital stays.
        assert t["justNow"] in row(page, "lost").inner_text()


def test_newest_failure_and_run_come_first(tmp_path, browser):  # noqa: F811
    for name, status, minutes in (
        ("a_old", "failed", 900),
        ("z_new", "failed", 10),
        ("b_run", "running", 60),
        ("y_run", "running", 1),
        ("c_done", "success", 5),
        ("a_done", "success", 500),
    ):
        define(tmp_path, name)
        record(tmp_path, name, status, minutes)
    with jobs.lock(tmp_path, "b_run"), jobs.lock(tmp_path, "y_run"):
        with editor(tmp_path, browser, "en") as page:
            open_jobs(page)
            assert names(page)[:6] == [
                "y_run",
                "b_run",
                "z_new",
                "a_old",
                "a_done",
                "c_done",
            ]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_table_names_line_up_with_their_counts(tmp_path, browser, lang):  # noqa: F811
    both = ["shop.daily", "shop.a_rather_long_audit_table_name_that_wraps"]
    define(tmp_path, "pair", both)
    record(tmp_path, "pair", tables=both, rows=9, added=5, minutes=3000)
    record(tmp_path, "pair", "partial", 1, tables=both, rows=12, added=3, loaded=1)
    with editor(tmp_path, browser, lang) as page:
        open_jobs(page)
        # The first line of each name and of its count, as drawn.
        lines = """() => ['.tables .pair', '.rows .pair > span:not(.tname)'].map(part =>
            [...document.querySelectorAll('tr[data-id=pair] ' + part)].map(e => {
              const range = document.createRange(); range.selectNodeContents(e);
              return Math.round(range.getClientRects()[0].y); }))"""
        for width in (1440, 1280, 1000, 880):
            page.set_viewport_size({"width": width, "height": 720})
            page.wait_for_function(
                f"() => {{ const [a, b] = ({lines})(); return String(a) === String(b); }}"
            )
            assert len(page.evaluate(lines)[0]) == 2


def test_list_reasons_are_plain():
    for lang in ("en", "ko"):
        t = i18n.strings(lang)
        for message, key in (
            ("Step failed", "listReasonStepFailed"),
            ("Duplicate key", "listReasonDuplicateKey"),
            ("Null key", "listReasonNullKey"),
            ("Publication conflict", "listReasonPublicationConflict"),
            ("missing input", "listReasonMissingInput"),
            ("Incompatible join key types", "listReasonIncompatibleJoinKeyTypes"),
            ("Interrupted", "interruptedReason"),
        ):
            assert server.list_failure(message, lang) == t[key]
        assert server.list_failure("Unknown column amout", lang) == t[
            "listColumn"
        ].format(column="amout")
        assert "1" + t["row"] in server.list_failure(
            "Expected at least 2000 rows, found 1", lang
        )


def test_history_shapes_labels_keys_and_link(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    path = tmp_path / "job.yaml"
    path.write_text(definition(["d.t"]))
    (tmp_path / "a.csv").write_text("id\n1\n")
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "job", run_id="a" * 32)
    for n, status in enumerate(["partial", "failed", "interrupted", "success"]):
        record(tmp_path, "job", status, 4 - n)
    with editor(tmp_path, browser, "en") as page:
        open_jobs(page)
        marks = row(page, "job").locator(".history a")
        assert marks.count() == 5
        shapes = marks.locator("i").evaluate_all(
            """nodes => nodes.map(n => { const s = getComputedStyle(n);
               return [s.width, s.height, s.borderRadius, s.borderTopWidth,
                       s.backgroundImage === 'none'].join(); })"""
        )
        assert len(set(shapes[:4])) == 4
        label = marks.nth(2).get_attribute("aria-label")
        assert label.startswith(t["failed"]) and "1.25" + t["sec"] in label
        assert marks.evaluate_all("n => n.map(e => e.tabIndex)") == [-1, -1, -1, -1, 0]
        marks.last.focus()
        page.keyboard.press("Home")
        assert marks.first.evaluate("e => e === document.activeElement")
        assert page.inner_text("#tip") == marks.first.get_attribute("aria-label")
        page.keyboard.press("Escape")
        assert page.locator("#tip").is_hidden()
        time = row(page, "job").locator("time")
        time.focus()
        year = time.evaluate("e => String(new Date(e.dateTime).getFullYear())")
        assert year in page.inner_text("#tip")
        time.blur()
        time.hover()
        assert page.locator("#tip").is_visible()
        href = marks.first.get_attribute("href")
        assert href == "/history?job=job&run=" + "a" * 32
        marks.first.click()
        page.locator("#runView").wait_for()
        assert page.url.endswith(href)


def test_run_a_file_registers_it_in_one_click(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    (tmp_path / "fresh.yaml").write_text(definition(["d.fresh"]))
    (tmp_path / "later.yaml").write_text(definition(["d.later"]))
    with editor(tmp_path, browser, "en") as page:
        open_jobs(page)
        fresh = row(page, "fresh")
        assert t["notRunYet"] in fresh.inner_text()
        fresh.locator(".run").click()
        fresh.locator(".state.success").wait_for(timeout=15000)
        assert t["rowsCount"].format(count=2) in fresh.inner_text()
        assert storage.catalog(tmp_path).load_table("d.fresh").scan().count() == 2

        later = row(page, "later")
        later.locator(".more").click()
        later.get_by_role("button", name=t["registerOnly"]).click()
        page.wait_for_function(
            "() => !!document.querySelector('tr[data-id=later] .remove')"
        )
        assert t["notRunYet"] in later.inner_text()
        assert jobs.logs(tmp_path, "later") == []

        later.locator(".more").click()
        page.keyboard.press("Escape")
        assert later.locator(".more:focus").count() == 1
        page.on("dialog", lambda dialog: dialog.accept())
        later.locator(".more").click()
        later.locator(".remove").click()
        # Unregistered again, it is a project file in the same table.
        page.wait_for_function(
            "() => !!document.querySelector('tr[data-id=later] [data-op=run-file]')"
        )


def test_a_made_up_job_id_is_not_shown(tmp_path, browser):  # noqa: F811
    for name, title in (("주문 적재", "주문 적재"), ("월간 집계", "Monthly")):
        path = tmp_path / f"{name}.yaml"
        path.write_text(definition(["d.t"], title=title))
        key = project_files.job_id(path)
        with jobs.database(tmp_path) as db:
            db.execute(
                "INSERT INTO jobs VALUES (?,?,?)",
                (key, str(path.resolve()), path.read_text()),
            )
    with editor(tmp_path, browser, "ko") as page:
        open_jobs(page)
        assert "job_" not in page.locator("#items").inner_text()
        # orders.yaml is the file the editor fixture brings.
        assert page.locator("#items .ident").all_inner_texts() == ["월간 집계", "orders"]


def test_columns_drop_in_order_and_long_content_fits(tmp_path, browser):  # noqa: F811
    wide = [f"mart.wide_{i:02}" for i in range(30)]
    title = "very_long_unbroken_job_name_" * 6
    define(tmp_path, "wide", wide, title=title)
    record(tmp_path, "wide", tables=wide, rows=5)
    with editor(tmp_path, browser, "en") as page:
        open_jobs(page, 1280)
        item = row(page, "wide")

        def shown():
            return tuple(
                item.locator(selector).first.is_visible()
                for selector in (".history", ".duration", ".tables")
            )

        for width, expected in (
            (1280, (True, True, True)),
            (1040, (False, True, True)),
            (1024, (False, True, True)),  # 1040 less a scrollbar
            (1009, (False, True, True)),  # 1024 less one, as on Linux
            (900, (False, False, True)),
            (780, (False, False, False)),
            (720, (False, False, False)),
            (390, (False, True, False)),
        ):
            page.set_viewport_size({"width": width, "height": 720})
            assert shown() == expected, width
            assert no_sideways_scroll(page), width
            assert item.locator(".state").is_visible()
            assert item.locator(".run").is_visible()
        page.set_viewport_size({"width": 1280, "height": 720})
        assert item.locator(".tables .pair").count() == 3
        fold = item.locator(".tables .fold")
        assert "27" in fold.inner_text()
        fold.focus()
        page.keyboard.press("Enter")
        assert item.locator(".tables .pair").count() == 30
        assert item.locator(".rows .pair").count() == 30
        assert fold.get_attribute("aria-expanded") == "true"
        assert fold.evaluate("e => e === document.activeElement")
        assert no_sideways_scroll(page)


def test_running_row_updates_without_moving(tmp_path, browser):  # noqa: F811
    define(tmp_path, "live")
    record(tmp_path, "live", "running")
    define(tmp_path, "next")
    with jobs.lock(tmp_path, "live"), editor(tmp_path, browser, "en") as page:
        open_jobs(page)
        boxes = """() => [...document.querySelectorAll('#items tr, #items td, thead th')]
            .map(e => { const b = e.getBoundingClientRect();
                        return [b.x, b.y, b.width, b.height].join(); })"""
        before = page.evaluate(boxes)
        time = row(page, "live").locator(".duration")
        first = time.inner_text()
        page.wait_for_function(
            "old => document.querySelector('tr[data-id=live] .duration').textContent !== old",
            arg=first,
        )
        assert page.evaluate(boxes) == before

        def long_step(route):
            reply = route.fetch().json()
            last = next(j for j in reply["jobs"] if j["id"] == "live")["last"]
            title = "long step title " * 20
            last.update(steps={"a": {"status": "running", "title": title}},
                        current="a", completed=3, total=40)
            route.fulfill(json=reply)

        page.route("**/list", long_step)
        row(page, "live").locator(".sub.line").filter(has_text="long step title").wait_for()
        assert page.evaluate(boxes) == before
        page.unroute("**/list")
        # At 200% zoom the step count is still on screen.
        page.set_viewport_size({"width": 720, "height": 450})
        page.reload()
        progress = row(page, "live").locator(".sub.line")
        progress.wait_for()
        fits = """e => e.scrollHeight <= e.clientHeight && (() => {
            const box = e.getBoundingClientRect();
            const count = e.querySelector('.count').getBoundingClientRect();
            return count.width > 0 && count.top >= box.top && count.bottom <= box.bottom
              && count.left >= box.left && count.right <= box.right + .5;
        })()"""
        assert progress.evaluate(fits)
        # Whatever the letters of this computer are, also much wider ones.
        page.add_style_tag(content=".sub.line{letter-spacing:.2em}")
        assert progress.evaluate(fits)


# Every word about a tenth wider, as the letters of another computer are.
WIDER = "*{letter-spacing:.055em !important}"
# A scrollbar of 15px which takes room, as on Linux: not hidden, as a headless
# browser would have it, nor lying over the page, as a Mac's does.
SCROLLBAR = dict(
    ignore_default_args=["--hide-scrollbars"],
    args=["--disable-features=OverlayScrollbar"],
)
# What is cut off or stands out of its cell. An ellipsis says itself that a
# text goes on, and the whole of it is a hover away.
CUT = """() => {
  const found = [];
  const shown = e => e.getClientRects().length && !e.closest('.sr, [hidden]');
  for (const cell of document.querySelectorAll('.wrap th, .wrap td')) {
    if (!shown(cell) || cell.closest('thead')?.offsetWidth === 1) continue;
    const box = cell.getBoundingClientRect();
    for (const e of cell.querySelectorAll('*')) {
      if (!shown(e) || e.closest('.menu, svg')) continue;
      const own = e.getBoundingClientRect(), style = getComputedStyle(e);
      const out = own.right > box.right + 1 || own.left < box.left - 1;
      const cut = style.overflowX !== 'visible' && style.textOverflow !== 'ellipsis'
        && e.scrollWidth > e.clientWidth + 1;
      const low = style.overflowY === 'hidden' && e.scrollHeight > e.clientHeight + 1;
      if (out || cut || low) found.push([e.className || e.tagName, e.textContent.slice(0, 40)]);
    }
  }
  return found;
}"""


@pytest.mark.parametrize("bar", [False, True], ids=["overlay", "scrollbar"])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_with_wider_letters_columns_drop_in_order_and_nothing_is_cut(
    tmp_path, browser, lang, bar  # noqa: F811
):
    wide = [f"mart.wide_{i:02}" for i in range(4)]
    define(tmp_path, "wide", wide, title="very_long_unbroken_job_name_" * 4)
    record(tmp_path, "wide", tables=wide, rows=1234567, added=1234567)
    define(tmp_path, "broke", title="아침 매출 보고서 만들기")
    record(tmp_path, "broke", "failed", error="Column order_date is missing " * 3)
    own = browser.browser_type.launch(**SCROLLBAR) if bar else None
    with closing(own) if own else nullcontext(), editor(tmp_path, own or browser, lang) as page:
        open_jobs(page, 1500)
        # On a page too short to scroll, the room is taken only when asked for.
        page.add_style_tag(content=WIDER + "html{overflow-y:scroll}" * bar)
        seen = []
        for width in range(1500, 899, -15):
            page.set_viewport_size({"width": width, "height": 720})
            taken = page.evaluate("innerWidth - document.documentElement.clientWidth")
            assert taken == 15 * bar, width
            shown = tuple(
                row(page, "wide").locator(selector).first.is_visible()
                for selector in (".history", ".duration", ".tables")
            )
            seen.append((page.evaluate("document.querySelector('.wrap').clientWidth"), shown))
            assert no_sideways_scroll(page), width
            assert page.evaluate(CUT) == [], width
        # A column which has gone does not come back in a narrower table. Its box,
        # not the window: where the side rail turns into a top bar, it grows.
        seen.sort(reverse=True)
        for (wider, more), (narrower, fewer) in zip(seen, seen[1:]):
            assert all(a >= b for a, b in zip(more, fewer)), (wider, narrower)


# Every state a row can have, as the server says it.
def every_state(reply, waits):
    long = "Order import of the whole week"
    running, waiting = [], []
    for job in reply["jobs"]:
        key = job["id"]
        if key in ("single", "night", "stopping"):
            job["last"]["status"] = "running"  # So that it can be shown.
            running.append(dict(
                queued(key, stoppable=True, left="about 3 minutes left", done=0.4),
                id="run-" + key, night=key == "night", stopping=key == "stopping",
            ))
        if key in ("waiting", "behind") and waits:
            waiting.append(dict(
                queued(key, place=1 if key == "waiting" else 2, where="2nd in line",
                       why="After " + long),
                id="wait-" + key,
            ))
        if key == "failed":
            job["run_date"] = {"days_ago": 1}
            job["failure_reason"] = "Column order_date is missing from the file " * 2
        if key == "range":
            job["range"] = dict(first="2026-01-01", last="2026-01-31")
    reply["jobs"].append(dict(
        id="d" * 16, draft_only=True, name=long, path=None, tables=["mart.drafted"],
        saved_at="2026-01-01T00:00:00+00:00",
    ))
    reply["line"] = dict(running=running, waiting=waiting, room="", jobs=4)
    return reply


@pytest.mark.parametrize("bar", [False, True], ids=["overlay", "scrollbar"])
# With nobody waiting, as in a run of all jobs, the column of the buttons is narrower.
@pytest.mark.parametrize("waits", [True, False], ids=["line", "run_all"])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_nothing_of_a_row_lies_outside_in_any_state(
    tmp_path, browser, lang, waits, bar  # noqa: F811
):
    runs = dict(
        single="running", night="running", stopping="running", waiting="success",
        behind="success", failed="failed", range="success", partial="partial",
        never=None, changed="success",
    )
    for name, status in runs.items():
        path = define(tmp_path, name, tables=(f"mart.{name}_daily_totals",))
        if status:
            record(tmp_path, name, status, tables=(f"mart.{name}_daily_totals",), rows=1234567)
    # A file which differs from what is registered, and one which never was.
    path.write_text(definition(["mart.changed_again"]))
    (tmp_path / "unregistered.yaml").write_text(definition(["mart.new"]))

    def answer(route):
        route.fulfill(json=every_state(route.fetch().json(), waits))

    own = browser.browser_type.launch(**SCROLLBAR) if bar else None
    with closing(own) if own else nullcontext(), editor(tmp_path, own or browser, lang) as page:
        page.route("**/list", answer)
        open_jobs(page, 1920)
        page.add_style_tag(content="html{overflow-y:scroll}" * bar or "html{}")
        page.locator('#items tr[data-id="night"] [data-f="view"]').wait_for()
        for name in ("Update", "unregistered"):
            page.locator("#items tr", has_text=name.lower() if name != "Update" else "changed").first.wait_for()
        outside = """() => [...document.querySelectorAll('#items button, #items a, #items [role=status]')]
          .filter(e => e.getClientRects().length && !e.closest('.menu'))
          .filter(e => { const r = e.getBoundingClientRect();
            return r.left < 0 || r.right > document.documentElement.clientWidth + .5; })
          .map(e => e.textContent)"""
        for width in [*range(1920, 899, -20), 1440, 1280, 1024, 900]:
            page.set_viewport_size({"width": width, "height": 900})
            assert no_sideways_scroll(page), width
            assert page.evaluate(outside) == [], width
            assert page.evaluate(CUT) == [], width


def test_first_paint_waits_for_both_lists(tmp_path, browser):  # noqa: F811
    define(tmp_path, "job")
    delay = """
import time
from icebrewer import server
original = server.project_listing
def slow(*args, **kwargs):
    time.sleep(.5)
    return original(*args, **kwargs)
server.project_listing = slow
"""
    with editor(tmp_path, browser, "en", delay) as page:
        open_jobs(page)
        assert names(page) == ["job", "Order import"]


def test_guides_describe_the_table():
    root = Path(__file__).resolve().parents[1]
    for lang, guide in (("en", "guide.md"), ("ko", "guide.ko.md")):
        text = (root / "docs" / guide).read_text()
        t = i18n.strings(lang)
        for key in ("filterAttention", "registerOnly", "lastSeven", "notSaved"):
            assert t[key] in text, (lang, key)


@pytest.mark.parametrize("cause", ["a file in the way", "a folder not writable"])
def test_why_the_example_was_not_made_stays(tmp_path, browser, cause):  # noqa: F811
    if cause == "a folder not writable" and getattr(os, "geteuid", lambda: 1)() == 0:
        pytest.skip("needs a folder that cannot be written")
    from playwright.sync_api import expect

    project = tmp_path / "project"
    project.mkdir()
    if cause == "a file in the way":
        (project / "example").write_text("mine")
        said = "Refusing to overwrite example"
    else:
        (project / ".icebrewer").mkdir()
        project.chmod(0o500)
        said = "Permission denied"
    try:
        setup = f"import sys; sys.argv[1:1] = ['--root', {str(project)!r}]"
        with editor(tmp_path, browser, "en", setup) as page:
            page.goto(page.url.split("?")[0].removesuffix("jobs") + "jobs")
            button = page.locator("#startExample")
            button.focus()
            button.press("Enter")
            error = page.locator("#error")
            expect(error).to_contain_text(said)
            # Past the next two refreshes of the list.
            for _ in range(2):
                with page.expect_response(lambda r: r.url.endswith("/list")):
                    pass
            page.wait_for_timeout(300)
            expect(error).to_contain_text(said)
            expect(button).to_be_focused()
    finally:
        project.chmod(0o700)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("width", [860, 900])
def test_narrow_job_column_keeps_words_whole(tmp_path, browser, lang, width):  # noqa: F811
    define(tmp_path, "unreg", ("s.unreg",), title="Never registered")
    record(tmp_path, "unreg", tables=("s.unreg",), rows=2)
    with editor(tmp_path, browser, lang) as page:
        open_jobs(page, width)
        # A scrollbar which takes room, as on Linux, may put the words of the
        # title on two lines. Each word, and the ID, stays on one.
        for part in (".title", ".ident"):
            cut = row(page, "unreg").locator(part).first.evaluate(
                """e => {
                  const text = e.firstChild, range = document.createRange();
                  return [...text.data.matchAll(/\\S+/g)].filter(word => {
                    range.setStart(text, word.index);
                    range.setEnd(text, word.index + word[0].length);
                    return range.getClientRects().length !== 1;
                  }).map(word => word[0]);
                }"""
            )
            assert cut == [], part
        assert no_sideways_scroll(page)


def queued(job, **more):
    """An entry of the line, as the server says it."""
    return dict(id="e1", job=job, name=job, scheduled=False, checks=False, **more)


def test_focus_follows_a_waiting_row_which_becomes_the_job(tmp_path, browser):  # noqa: F811
    define(tmp_path, "a")
    define(tmp_path, "late")
    listed = []

    def answer(route):
        reply = route.fetch().json()
        entry = queued("late", place=1, where="1st in line", why="")
        reply["line"] = dict(running=[], waiting=[entry], room="", jobs=1)
        # The line knows the job before the list of jobs does.
        if not listed:
            reply["jobs"] = [j for j in reply["jobs"] if j["id"] != "late"]
        route.fulfill(json=reply)

    with editor(tmp_path, browser, "en") as page:
        page.route("**/list", answer)
        open_jobs(page)
        row(page, "line:e1").locator("[data-line=cancel]").focus()
        listed.append(True)
        row(page, "late").locator("[data-line=cancel]").wait_for()
        page.wait_for_function(
            "() => document.activeElement.matches('#items tr[data-id=late] [data-line=cancel]')"
        )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_run_all_is_said_before_any_row_shows_it(tmp_path, browser, lang):  # noqa: F811
    words = i18n.strings(lang)
    define(tmp_path, "first", tables=("d.first",))
    define(tmp_path, "then", tables=("d.then",), after=["first"])
    record(tmp_path, "first", "failed", tables=("d.first",))
    # The job which waits for it was held back, which the banner is about.
    held_back = {"icebrewer:not_run": {"job": "first", "name": "first"}}
    with jobs.database(tmp_path) as db:
        db.execute(
            "INSERT INTO runs(job,run_id,started,status,duration,steps,sources)"
            " VALUES ('then','held',?,'not_run',0,'{}',?)",
            (datetime.now(timezone.utc).isoformat(), json.dumps(held_back)),
        )
    with editor(tmp_path, browser, lang) as page:
        open_jobs(page)
        page.locator("#held button").wait_for()
        held = []
        page.route("**/run_all", lambda route: held.append(route))
        page.on("dialog", lambda dialog: dialog.accept())
        page.click("#runAll")
        until(page, lambda: held)
        # Nothing has started, so nothing is said to run.
        assert page.locator("#skipped").inner_text() == ""
        assert page.locator("#held button").is_disabled()
        page.route("**/night", lambda route: None)
        held[0].fulfill(json={"run_id": "started"})
        page.locator(f"#skipped:text-is('{words['runAllGoing']}')").wait_for()
        # The list is read every second, as for a row which runs.
        with page.expect_request("**/list", timeout=3000):
            pass
        with page.expect_request("**/list", timeout=3000):
            pass


def test_other_jobs_are_named_not_numbered(tmp_path, browser):  # noqa: F811
    define(tmp_path, "first", title="Load orders")
    define(tmp_path, "then", title="Sum sales", after=["first"])
    with pytest.raises(ValueError, match="Cannot delete Load orders. Job Sum sales depends"):
        jobs.delete(tmp_path, "first")
    with editor(tmp_path, browser, "en") as page:
        open_jobs(page)
        said = i18n.strings("en")["runsNext"].format(jobs="Sum sales")
        assert said in row(page, "first").inner_text()
