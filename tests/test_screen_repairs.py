"""The schedule tab and the panel of a collect step, as they look."""

# ruff: noqa: F811

from datetime import timedelta
from urllib.parse import urljoin

from editor_core import browser, editor  # noqa: F401

from icebrewer import jobs, schedule, schedule_state


def scheduled(root):
    """A job which runs by hand and by the schedule, and one which the schedule
    stopped."""
    for name, table in (("orders", "shop.a"), ("feed", "shop.b")):
        (root / f"{name}.csv").write_text("order_id\n1\n")
        (root / f"{name}.yaml").write_text(
            f"collect:\n  s: {name}.csv\nserve:\n  {table}: {{from: s, mode: overwrite}}\n"
        )
        jobs.apply(root, root / f"{name}.yaml")
    jobs.run(root, "orders")  # By hand, after the schedule's last run failed.
    (root / "icebrewer-schedule.yaml").write_text(
        'timezone: UTC\njobs:\n  orders: {every: "5m"}\n  feed: {every: "5m"}\n'
    )
    now = schedule.utcnow()
    at = (now - timedelta(minutes=1)).isoformat()
    with schedule_state.edit(root) as data:
        data["tick"] = at
        data["failures"] = {"orders": 3}
        data["paused"] = {
            "orders": dict(
                code="scheduleFailed",
                values=dict(job="orders", reason="x"),
                since=at,
            )
        }
        data["entries"] = {
            "job.orders": dict(
                last=dict(
                    id="gone", at=at, finished=at, status="failed",
                    error="orders: unique failed: order_id",
                )
            )
        }


def tab(page):
    page.goto(urljoin(page.url, "/jobs?tab=schedule"))
    page.locator(".scTable tbody tr").first.wait_for()


def test_the_schedule_tab(tmp_path, browser, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    scheduled(tmp_path)
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        tab(page)
        orders = page.locator('.scTable tr[data-job="orders"]')
        assert orders.locator("td").first.inner_text() == "실패"
        assert "3번 연속 실패" in orders.inner_text()
        assert "중복 없음 order_id 검사" in orders.inner_text()
        # It ticks with no switch: a command does, and nothing is to turn on.
        head = page.locator(".scHead")
        assert "icebrewer schedule run" in head.inner_text()
        assert head.locator('[data-f="sched:turnOn"]').inner_text() == "계속 켜 두기"
        assert page.locator(".scHead .bt.p").count() == 0

        # Run and Stop stand in the panel: a row does not move when its job runs.
        assert page.locator(
            '.scTable [data-f^="sched:run:"], .scTable [data-f^="sched:stop:"]').count() == 0

        # Switched on and not woken: the menu offers to turn it off too.
        now = schedule.utcnow()
        schedule_state.set_switch(tmp_path, dict(since=(now - timedelta(hours=1)).isoformat()))
        with schedule_state.edit(tmp_path) as data:
            data["tick"] = (now - timedelta(minutes=40)).isoformat()
        tab(page)
        page.locator('[data-f="sched:menu"]').click()
        assert page.locator('.scMenu [data-f="sched:turnOff"]').is_visible()


def test_the_panel_of_a_collect_step(tmp_path, browser):
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "a.py").write_text("def collect(position=None):\n    yield\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  s: {python: code/a.py, tables: [a, b]}\nserve:\n"
        "  d.a: {from: s.a, mode: overwrite}\n  d.b: {from: s.b, mode: overwrite}\n"
    )
    jobs.apply(tmp_path, tmp_path / "orders.yaml", validate=False)
    (tmp_path / "icebrewer-schedule.yaml").write_text(
        'timezone: UTC\njobs:\n  orders: {every: "5m"}\n'
    )
    with editor(tmp_path, browser, "ko") as page:
        page.locator("#cv .n").first.click()
        page.locator(".colNote").first.wait_for()
        assert page.locator(".colKind").count() == 0
        note = page.locator(".colNote").first
        assert note.evaluate("e => parseFloat(getComputedStyle(e).marginTop)") >= 8
        page.locator("#railSchedule").click()
        save = page.locator('[data-f="sched:save"]')
        save.wait_for()
        assert save.is_disabled()
        unit = page.locator(".scFields select").first
        assert "gradient" in unit.evaluate("e => getComputedStyle(e).backgroundImage")
        page.locator(".scFields input[type=number]").fill("7")
        page.wait_for_function("""() => !document.querySelector('[data-f="sched:save"]').disabled""")


def test_a_step_which_appends_says_why_it_cannot_be_read_again(tmp_path, browser):
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  orders:\n    connection: shop\n    table: shop.orders\n"
        "    incremental: updated_at\n"
        "serve:\n  shop.db_orders: {from: orders, mode: append}\n"
    )
    read = dict(
        columns=[dict(name="updated_at", kind="time")],
        until="2026-03-01T09:00:00", type="timestamp", mode="append", overlap=0,
    )
    with editor(tmp_path, browser, "en") as page:
        page.route("**/incremental", lambda route: route.fulfill(json=read))
        page.locator('#cv .n[data-k="orders"]').click()
        page.locator("#incColumn").focus()
        see = page.locator("#incSee")
        if see.count():
            see.click()
        page.locator("#incNoAgain").wait_for()
        assert page.locator("#incAgain").count() == 0
