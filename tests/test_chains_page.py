"""Held jobs and the run of all jobs on the pages."""

import re
from contextlib import contextmanager
from urllib.parse import urljoin

import pytest
from editor_core import browser, editor, until  # noqa: F401

from icebrewer import chains, i18n, jobs, storage, turns


def write(root, name, title, after=(), rows=(1, 2), mode="append"):
    path = root / f"{name}.yaml"
    path.write_text(
        f"name: {title}\nafter: {list(after)}\ncollect:\n  source: {name}.csv\n"
        f"serve:\n  shop.{name}: {{from: source, mode: {mode}}}\n",
        encoding="utf-8",
    )
    data(root, name, rows)
    jobs.apply(root, path, validate=False)


def data(root, name, ids):
    (root / f"{name}.csv").write_text("id\n" + "".join(f"{i}\n" for i in ids))


def table(root, name):
    cat = storage.catalog(root)
    if not cat.table_exists(f"shop.{name}"):
        return None
    scan = cat.load_table(f"shop.{name}").scan(selected_fields=("id",))
    return sorted(scan.to_arrow()["id"].to_pylist())


NAMES = ("orders", "customers", "sales", "report", "payments")


def tables(root):
    return {k: table(root, k) for k in NAMES}


FULL = {k: [1, 2] for k in NAMES}


def night(root):
    """A night in which the orders file was missing."""
    write(root, "orders", "주문 가져오기")
    write(root, "customers", "고객 가져오기")
    write(root, "sales", "매출 합치기", after=["orders", "customers"])
    write(root, "report", "아침 보고서", after=["sales"])
    write(root, "payments", "결제 가져오기")
    (root / "orders.csv").unlink()
    return chains.run_all(root)


# Holds the load of one job while the file "pause" is there.
SLOW = """
import time
from pathlib import Path
from icebrewer import engine
original = engine.execute
def slow(doc, *a, **kw):
    if "shop.report" in str(doc.get("locations")) and Path("pause").exists():
        for _ in range(1200):
            if not Path("pause").exists():
                break
            time.sleep(.05)
    return original(doc, *a, **kw)
engine.execute = slow
"""


def jobs_page(page):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(urljoin(page.url, "/jobs"))
    page.locator("#items tr").first.wait_for()


def open_run(page, job, nth=-1):
    """A run of a job from its mark in the list, the newest one unless told."""
    jobs_page(page)
    page.locator(f'#items tr[data-id="{job}"] .history a').nth(nth).click()
    page.locator("#runView").wait_for()


def rows_of(page):
    return {
        row.get_attribute("data-job"): row.get_attribute("data-status")
        for row in page.locator("#night tr[data-job]").all()
    }


@contextmanager
def watched(page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    yield
    assert errors == []


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_list_says_which_jobs_did_not_run(tmp_path, browser, lang):  # noqa: F811
    night(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page, watched(page):
        jobs_page(page)
        held = page.locator('#items tr[data-id="sales"]')
        assert held.locator(".state").inner_text() == t["not_run"]
        assert i18n.held_because("주문 가져오기", lang) in held.inner_text()
        assert held.locator("button.run").inner_text() == t["run"]
        assert not held.locator("a.primary").is_visible()
        assert held.locator('.history a[data-run="not_run"]').count() == 1
        failed = page.locator('#items tr[data-id="orders"]')
        assert t["listNoFile"].format(file="orders.csv") in failed.inner_text()
        assert page.locator("#attention b").inner_text() == "3"
        assert page.locator("#items tr").evaluate_all(
            "rows => rows.slice(0, 3).map(r => r.dataset.id)"
        ) == ["orders", "sales", "report"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_night_is_resumed_from_its_history(tmp_path, browser, lang):  # noqa: F811
    night(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page, watched(page):
        sent = []
        page.on("request", lambda r: r.url.endswith("/resume_all") and sent.append(1))
        open_run(page, "orders")
        summary = t["nightSummary"].format(total=5, failed=1, not_run=2)
        assert page.locator("main section [role=status]").inner_text() == summary
        assert rows_of(page) == dict(
            orders="failed",
            sales="not_run",
            report="not_run",
            customers="success",
            payments="success",
        )
        why = t["heldShort"].format(job="주문 가져오기")
        assert why in page.locator('#night tr[data-job="report"]').inner_text()
        data(tmp_path, "orders", [1, 2])
        page.locator("#resumeNight").dblclick()
        page.locator("#resumeNight").wait_for(state="detached")
        assert len(sent) == 1
        assert set(rows_of(page).values()) == {"success"}
        assert page.locator("main section [role=status]").inner_text() == t[
            "nightDone"
        ].format(total=5)
        assert tables(tmp_path) == FULL
        # A reload shows the earlier attempt of the job.
        open_run(page, "orders")
        attempts = page.locator("#attempts").inner_text()
        assert t["attemptAgain"] in attempts and "orders.csv" in attempts
        assert page.locator("#attempts .stopped").count() == 1
        # The whole run of all jobs stays in view under this one.
        together = page.locator("#night").inner_text()
        assert "매출 합치기" in together
        open_run(page, "sales")
        assert t["not_run"] in page.locator("#attempts").inner_text()


def test_a_reload_and_a_second_tab_while_the_night_goes_on(tmp_path, browser):  # noqa: F811
    night(tmp_path)
    data(tmp_path, "orders", [1, 2])
    t = i18n.strings("en")
    with editor(tmp_path, browser, "en", SLOW) as page, watched(page):
        open_run(page, "orders")
        second = page.context.new_page()
        second.goto(page.url)
        open_run(second, "orders")
        (tmp_path / "pause").touch()
        page.locator("#resumeNight").click()
        until(page, lambda: chains.running(tmp_path))
        # The second tab still offers it, and is told why nothing starts.
        second.locator("#resumeNight").click()
        second.get_by_role("alert").filter(has_text=i18n.raised("en")["allRunning"]).wait_for()
        # Reloaded, the page follows the run which goes on.
        open_run(page, "orders")
        assert page.locator("#resumeNight").is_disabled()
        assert page.locator("#resumeNight").inner_text() == t["running"]
        (tmp_path / "pause").unlink()
        until(page, lambda: not chains.running(tmp_path))
        page.locator("#resumeNight").wait_for(state="detached")
        assert set(rows_of(page).values()) == {"success"}
        assert tables(tmp_path) == FULL


def test_a_failed_night_keeps_its_own_outcome(tmp_path, browser):  # noqa: F811
    first = night(tmp_path)["run_id"]
    data(tmp_path, "orders", [1, 2])
    chains.run_all(tmp_path)
    t = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page, watched(page):
        open_run(page, "orders", nth=-2)
        assert page.url.endswith(first)
        summary = t["nightSummary"].format(total=5, failed=1, not_run=2)
        assert page.locator("main section [role=status]").inner_text() == summary
        assert rows_of(page) == dict(
            orders="failed",
            sales="not_run",
            report="not_run",
            customers="success",
            payments="success",
        )
        later = t["nightLater"].split("{")[0]
        for job in ("orders", "sales", "report"):
            assert later in page.locator(f'#night tr[data-job="{job}"]').inner_text()
        assert later not in page.locator('#night tr[data-job="customers"]').inner_text()
        assert page.locator("#resumeNight").count() == 0


@pytest.mark.parametrize("press", ["#runAll", "#resumeNight"])
def test_runs_of_all_jobs_from_a_page_are_not_scheduled(tmp_path, browser, press):  # noqa: F811
    night(tmp_path)
    data(tmp_path, "orders", [1, 2])
    with editor(tmp_path, browser, "en", SLOW) as page, watched(page):
        page.on("dialog", lambda d: d.accept())
        if press == "#runAll":
            jobs_page(page)
        else:
            open_run(page, "orders")
        (tmp_path / "pause").touch()
        page.locator(press).click()
        try:
            until(page, lambda: turns.look()["running"])
            assert {e["origin"] for e in turns.look()["running"]} == {"app"}
        finally:
            (tmp_path / "pause").unlink()
        until(page, lambda: not chains.running(tmp_path))


def test_a_lost_answer_is_followed(tmp_path, browser):  # noqa: F811
    night(tmp_path)
    data(tmp_path, "orders", [1, 2])
    with editor(tmp_path, browser, "en") as page, watched(page):
        open_run(page, "orders")

        def lose(route):
            route.fetch()  # The server does it, and the answer is lost.
            route.abort()

        page.route("**/resume_all", lose)
        page.locator("#resumeNight").click()
        page.locator("#resumeNight").wait_for(state="detached")
        assert set(rows_of(page).values()) == {"success"}
        assert tables(tmp_path) == FULL


def test_nothing_left_to_resume_says_what_to_do_instead(tmp_path, browser):  # noqa: F811
    night(tmp_path)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, "orders")  # Fails again, by hand.
    data(tmp_path, "orders", [1, 2])
    t = i18n.strings("ko")
    with editor(tmp_path, browser, "ko") as page, watched(page):
        open_run(page, "orders", -2)
        said = page.locator("#leftOut")
        said.wait_for()
        assert t["allLeftRunAfter"].format(job="주문 가져오기") in said.inner_text()
        assert t["nightNothingLeft"] in said.inner_text()
        assert page.locator("#resumeNight").count() == 0
        assert table(tmp_path, "orders") is None and table(tmp_path, "sales") is None


def test_a_run_from_the_editor_goes_on_past_a_branch_which_fails(tmp_path, browser):  # noqa: F811
    write(tmp_path, "orders", "Orders")
    for name in ("a", "b", "c"):
        write(tmp_path, name, name.upper(), after=["orders"])
    for name in ("a", "c"):
        (tmp_path / f"{name}.csv").unlink()
    t = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page, watched(page):
        page.locator("#go").click()
        page.locator("#alert").filter(
            has_text=t["downstreamResume"].format(job="a")
        ).wait_for()
        page.get_by_text(re.compile("c also failed")).wait_for()
        assert table(tmp_path, "b") == [1, 2]


NEUTRAL, GREEN, RED = "rgb(109, 98, 90)", "rgb(35, 121, 74)", "rgb(194, 26, 71)"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_head_of_the_editor_colours_a_status_like_the_list(
    tmp_path,
    browser,  # noqa: F811
    lang,
):
    from playwright.sync_api import expect

    night(tmp_path)
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        address = page.url.split("?")[0].removesuffix("jobs")
        for job, word, colour in (
            ("orders", "failed", RED),
            ("report", "not_run", NEUTRAL),
            ("payments", "success", GREEN),
        ):
            page.goto(f"{address}?job={job}")
            head = page.locator("#st")
            expect(head).to_have_text(words[word])
            expect(head).to_have_css("color", colour)
