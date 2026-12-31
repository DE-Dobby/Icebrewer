"""The list screens walked in a browser against the real server with real
accounts. What the server refused is read from its own record."""

import json
import os
import secrets
import shutil
import subprocess
import sys
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
from editor_core import add_step, browser  # noqa: F401
from test_editor_models import encode, tokenizer  # noqa: F401
from test_gate_lists import (
    EXAMPLES,
    ROLES,
    Walk,
    allows,
    opens,
    walk_changes,
    walk_connections,
    walk_history,
    walk_jobs,
    walk_tables,
)
from test_signin import free_port, serving

from icebrewer import accounts, i18n

# Fake, made anew for each run.
PASSWORD = "test-only-" + secrets.token_hex(8)
SHOTS = os.environ.get("ICEBREWER_SHOTS")
SEARCH = """collect:
  docs: docs/*.md
transform:
  pieces: {from: docs, split: 500}
  vectors: {from: pieces, embed: text}
serve:
  help.documents: {from: vectors, mode: overwrite}
"""
DAILY = """run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  orders: orders_{run_date}.csv
serve:
  shop.daily: {from: orders, mode: replace_date, date_column: order_date}
"""
# A day of a range takes long enough to be seen running, and nothing is fetched.
SETUP = f"""
import sys, time
sys.path.insert(0, {str(Path(__file__).parent)!r})
from icebrewer import jobs, vectors
from test_editor_models import encode, tokenizer
vectors.encode, vectors.tokenizer = encode, tokenizer
real = jobs.execute_one
def slow(*args, **kwargs):
    time.sleep(3 if __import__('os').path.exists('slow') else 0)
    return real(*args, **kwargs)
jobs.execute_one = slow
"""
# A press which would change this computer, or take away what later walks need.
NOT_PRESSED = (
    '[data-op="delete"], [data-back], [data-f^="sched:remove"], '
    '[data-f="sched:turnOn"], [data-f="sched:turnOff"], [data-f="sched:on"]'
)


def day(ago):
    return str(datetime.now(ZoneInfo("Asia/Seoul")).date() - timedelta(ago))


class Live(Walk):
    """A browser signed in as the account of a role."""

    def __init__(self, browser, server, role, name=None):  # noqa: F811
        self.role, self.name = role, name or role
        self.origin = "http://" + server.host
        self.refused, self.sent, self.errors = [], [], []
        self.context = browser.new_context(viewport={"width": 1280, "height": 900})
        said = self.context.request.post(
            self.origin + "/login",
            data=json.dumps({"name": self.name, "password": PASSWORD}),
            headers={"Origin": self.origin, "Content-Type": "application/json"},
        )
        assert said.ok, said.text()
        self.page = self.context.new_page()
        self.page.set_default_timeout(60_000)
        self.page.on("dialog", lambda dialog: dialog.accept())
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.on("response", self.heard)

    def heard(self, response):
        if response.request.method == "POST" and response.status in (401, 403):
            path = urlsplit(response.url).path
            self.refused.append(
                (urlsplit(self.page.url).path, path[1:], response.status)
            )

    def press(self, selector):
        for i in range(self.page.locator(selector).count()):
            with suppress(Exception):
                control = self.page.locator(selector).nth(i)
                if (
                    control.is_visible()
                    and control.is_enabled()
                    and not control.evaluate("(e, s) => e.matches(s)", NOT_PRESSED)
                ):
                    control.click(timeout=2000)
                    self.page.wait_for_timeout(250)
                    self.page.keyboard.press("Escape")

    def look(self, name):
        if SHOTS:
            self.page.screenshot(path=Path(SHOTS) / f"{name}.png")

    def focus(self):
        """Come back to the window: the page asks who one is."""
        self.page.evaluate("dispatchEvent(new Event('focus'))")


def refusals(store, name):
    """What the record says this person was refused, page addresses apart."""
    rows = store.audit_list(days=1, kind="fail", limit=1000)["rows"]
    return sorted(
        {
            row["detail"]
            for row in rows
            if row["name"] == name
            and row["action"] == "refused"
            and not str(row["detail"]).startswith("/")
        }
    )


def account(store, name, role):
    ident = store.add_user(name, role or "viewer")
    if role is None:
        store.set_role(ident, None)
    store.reset_password(name, PASSWORD)
    return ident


@pytest.fixture(scope="module")
def project(tmp_path_factory, browser):  # noqa: F811
    root = tmp_path_factory.mktemp("walk")
    shutil.copy(EXAMPLES / "orders.csv", root / "orders.csv")
    shutil.copy(EXAMPLES / "orders.yaml", root / "orders.yaml")
    shutil.copy(EXAMPLES / "orders.yaml", root / "other.yaml")
    (root / "docs").mkdir()
    (root / "docs" / "refund.md").write_text(
        "# Refunds\n\nA refund is paid in a week.\n"
    )
    (root / "docs.yaml").write_text(SEARCH)
    (root / "daily.yaml").write_text(DAILY)
    for ago in range(1, 8):
        (root / f"orders_{day(ago)}.csv").write_text(
            f"order_id,order_date\n{ago},{day(ago)}\n"
        )
    patched = root / ".patched"
    patched.mkdir()
    (patched / "sitecustomize.py").write_text(SETUP, encoding="utf-8")
    path = os.pathsep.join((str(patched), str(EXAMPLES.parent)))
    env = dict(
        os.environ,
        HOME=str(root),
        PYICEBERG_HOME=str(root),
        ICEBREWER_CATALOG="local",
        PYTHONPATH=path,
    )
    command = "from icebrewer.cli import main; main()"
    for words in (
        ["apply", "orders.yaml"],
        ["run", "orders"],
        ["apply", "docs.yaml"],
        ["run", "docs"],
        ["apply", "daily.yaml"],
    ):
        done = subprocess.run(
            [sys.executable, "-c", command, *words],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
        )
        assert not done.returncode, done.stderr
    port = free_port()
    with serving(
        root,
        "--url",
        "http://127.0.0.1:{port}",
        port=port,
        PYTHONPATH=path,
        PYICEBERG_HOME=str(root),
        ICEBREWER_CATALOG="local",
        ICEBREWER_ADMIN_PASSWORD=PASSWORD,
    ) as server:
        store = accounts.Store(root)
        for role, permissions in ROLES.items():
            given = role
            if role not in ("viewer", "editor", "admin"):
                given = store.save_role(None, role, sorted(permissions))
            if role == "admin":
                store.reset_password("admin", PASSWORD)
            else:
                account(store, role, given)
        account(store, "waiting", None)
        account(store, "setup", "admin")

        setup = Live(browser, server, "admin", "setup")

        def post(route, body):
            said = setup.context.request.post(
                setup.origin + "/" + route,
                data=json.dumps(body),
                headers={"Origin": setup.origin, "Content-Type": "application/json"},
            ).json()
            assert not said.get("error"), (route, said)
            return said

        post("budget", {"choice": "light"})
        post("changes_settings", {"mode": "auto"})
        rows = {row["id"]: row for row in post("list", {})["jobs"]}
        post("changes_record", {"ids": ["orders"]})
        post(
            "schedule_save",
            {
                "revision": post("schedule_list", {})["revision"],
                "changes": {"orders": {"daily": "03:00"}},
                "timezone": "UTC",
            },
        )
        # A job which was never saved, only drafted.
        setup.open("/?file=fresh.yaml&new", ".app")
        add_step(setup.page, "file")
        setup.page.wait_for_timeout(2500)
        assert any(r.get("draft_only") for r in post("list", {})["jobs"])
        setup.close()
        yield SimpleNamespace(
            server=server,
            store=store,
            root=root,
            job="orders",
            run=rows["orders"]["history"][-1]["run_id"],
        )


def walk_admin(walk, project):
    page = walk.page
    walk.open("/admin", "main button, main a")
    walk.look(f"{walk.role}-admin")
    for tab in ("roles", "signin", "audit"):
        walk.open(f"/admin?tab={tab}", "main")
    walk.press("main table tbody tr:first-child")
    page.wait_for_timeout(300)


def walk_search(walk, project, t):
    """Try search and the document search, both in the editor."""
    page, role = walk.page, walk.role
    walk.open("/?job=docs", ".n:visible, #overview:not([hidden])")
    page.locator('#cv .n[data-k="help.documents"], #cv .n').last.click()
    page.wait_for_timeout(500)
    tab = page.locator('#ins [data-b="search"]')
    if tab.count() and tab.is_visible():
        tab.click()
        if page.locator("#searchForm input").count():
            page.fill("#searchForm input", "refund")
            page.click("#searchForm button")
            page.locator("#hits .hit").first.wait_for()
            page.wait_for_timeout(700)
            walk.look(f"{role}-search")
            assert walk.shown("#hits .keepRight") == allows(role, "keep"), role
            walk.press("#hits .hitText, .aiTools summary")
            walk.press("#hits .keepRight")
    walk.open("/?file=search.yaml&new&docsearch=1", "#cv, #overview, .app")
    page.wait_for_timeout(700)
    dialog = page.locator("#dsDialog[open]")
    assert dialog.count() == int(allows(role, "doc_folder")), role
    if dialog.count():
        page.fill("#dsFolder", "docs")
        page.wait_for_timeout(1200)
        walk.look(f"{role}-docsearch")


@pytest.mark.parametrize("role", ROLES)
def test_a_role_walks_every_list_screen(project, browser, role):  # noqa: F811
    t = i18n.strings("en")
    walk = Live(browser, project.server, role)
    found = []
    try:
        for path, screen in (
            ("/jobs", walk_jobs),
            ("/history", walk_history),
            ("/care", walk_tables),
            ("/connections", walk_connections),
            ("/admin", None),
        ):
            link = walk.page.locator(f'#rail a[href="{path}"]:not(.home, .gear)')
            if not opens(role, path):
                response = walk.page.goto(walk.origin + path)
                assert response.status == 403, (path, response.status)
                walk.page.locator("main h1, main h2").first.wait_for()
                walk.look(f"{role}-denied{path.replace('/', '-')}")
                continue
            try:
                if screen:
                    screen(walk, project, t)
                    walk.look(f"{role}{path.replace('/', '-')}")
                else:
                    walk_admin(walk, project)
                assert link.count() == 1 and link.is_visible(), (path, "rail")
            except Exception as error:
                walk.look(f"{role}{path.replace('/', '-')}-failed")
                found.append((path, str(error)[:600]))
        for name, screen in (("changes", walk_changes), ("search", walk_search)):
            if not (opens(role, "/") and allows(role, "tables")):
                continue
            try:
                screen(walk, project, t)
            except Exception as error:
                walk.look(f"{role}-{name}-failed")
                found.append((name, str(error)[:600]))
        assert not found, found
        assert not refusals(project.store, role), (refusals(project.store, role), walk.refused)
        assert not walk.errors, walk.errors
    finally:
        walk.close()


def test_who_waits_for_a_role_sees_only_that(project, browser):  # noqa: F811
    walk = Live(browser, project.server, "waiting")
    try:
        for path in ("/jobs", "/history", "/care", "/connections", "/admin", "/"):
            walk.page.goto(walk.origin + path)
            walk.page.get_by_text("Waiting for a role").first.wait_for()
        walk.look("waiting")
        assert not refusals(project.store, "waiting")
        assert not walk.errors, walk.errors
    finally:
        walk.close()


def type_connection(walk):
    walk.open("/connections", "#locations section")
    walk.page.click("#open")
    walk.page.click("#manual")
    walk.page.fill("#name", "typed_here")


def test_a_role_which_changes_while_the_page_is_open(project, browser):  # noqa: F811
    store = project.store
    ident = account(store, "changes", "admin")
    walk = Live(browser, project.server, "admin", "changes")
    page = walk.page
    admin_link = page.locator('#rail a[href="/admin"]')
    try:
        type_connection(walk)
        assert admin_link.is_visible()
        store.set_role(ident, "editor")
        walk.focus()
        page.locator("#form").wait_for(state="hidden")
        admin_link.wait_for(state="hidden")
        store.set_role(ident, "admin")
        walk.focus()
        page.locator("#form").wait_for()
        admin_link.wait_for()
        assert page.input_value("#name") == "typed_here"
        # The screen itself is lost: the typed text is not dropped unasked.
        store.set_role(ident, "viewer")
        walk.focus()
        page.locator("#roleLost").wait_for()
        walk.look("role-lost-typed")
        assert page.input_value("#roleLost textarea") == "typed_here"
        with page.expect_navigation():
            page.click("#roleLost button")
        walk.look("role-lost-reloaded")
        # With nothing typed the page goes to what the server says at once.
        store.set_role(ident, "admin")
        walk.open("/care", "#items tr[data-table]")
        with page.expect_navigation():
            store.set_role(ident, None)
            walk.focus()
        page.get_by_text("Waiting for a role").first.wait_for()
        assert not walk.errors, walk.errors
    finally:
        walk.close()


def test_typed_text_of_a_setting_stays_without_the_tick(project, browser):  # noqa: F811
    store = project.store
    ident = account(store, "settles", "admin")
    walk = Live(browser, project.server, "admin", "settles")
    page = walk.page
    address = "git@example.com:typed/here.git"
    try:
        walk.open("/?job=" + project.job, ".n:visible, #overview:not([hidden])")
        page.locator("#railChanges").click()
        page.locator(".hsPane aside header button.bt").click()
        page.locator(".hsAddress input").fill(address)
        store.set_role(ident, "editor")
        walk.focus()
        page.locator(".hsAddress input").wait_for(state="hidden")
        assert not page.locator("#roleLost").count()
        store.set_role(ident, "admin")
        walk.focus()
        page.locator(".hsAddress input").wait_for()
        assert page.input_value(".hsAddress input") == address
        assert not walk.errors, walk.errors
    finally:
        walk.close()


def test_the_admin_link_comes_with_the_role(project, browser):  # noqa: F811
    store = project.store
    ident = account(store, "rises", "editor")
    walk = Live(browser, project.server, "editor", "rises")
    link = walk.page.locator('#rail a[href="/admin"]')
    try:
        walk.open("/jobs", "#items tr[data-id]")
        assert not link.is_visible()
        store.set_role(ident, "admin")
        walk.focus()
        link.wait_for()
        walk.page.locator("#rail a[href='/connections']:not(.gear)").wait_for()
        walk.look("role-gained")
    finally:
        walk.close()


@pytest.mark.parametrize("how", ["disabled", "signed_out"])
def test_an_account_which_ends_while_the_page_is_open(project, browser, how):  # noqa: F811
    store = project.store
    ident = account(store, how, "admin")
    walk = Live(browser, project.server, "admin", how)
    page = walk.page
    try:
        type_connection(walk)
        jobs = walk.context.new_page()
        jobs.on("pageerror", lambda error: walk.errors.append(str(error)))
        jobs.goto(walk.origin + "/jobs")
        jobs.locator("#items tr[data-id]").first.wait_for()
        if how == "disabled":
            store.disable(ident, True)
        else:
            store.sign_out_all(ident)
        walk.focus()
        page.locator("#signedOut").wait_for()
        assert page.input_value("#name") == "typed_here"
        walk.look(f"{how}-connections")
        jobs.locator("#signedOut").wait_for()
        # Said once, with the way back, though the list says why it was not read.
        said = jobs.get_by_text(i18n.strings("en")["signedOut"])
        jobs.locator("#error[data-told]").wait_for(state="attached")
        assert said.filter(visible=True).count() == 1
        if SHOTS:
            jobs.screenshot(path=Path(SHOTS) / f"{how}-jobs.png")
        assert not walk.errors, walk.errors
    finally:
        walk.close()


def test_draft_rows_are_an_editors(project, browser):  # noqa: F811
    for role in ("viewer", "run_without_edit", "editor"):
        walk = Live(browser, project.server, role)
        try:
            walk.open("/jobs", "#items tr[data-id]")
            drafts = walk.page.locator('#items tr[data-id^="draft:"]')
            assert bool(drafts.count()) == allows(role, "draft_get"), role
            walk.look(f"{role}-drafts")
        finally:
            walk.close()


def test_a_range_which_runs_keeps_its_tools_to_who_may(project, browser):  # noqa: F811
    store = project.store
    ident = account(store, "ranger", "editor")
    slow = project.root / "slow"
    walk = Live(browser, project.server, "editor", "ranger")
    page = walk.page
    slow.write_text("")
    try:
        walk.open("/jobs", "#items tr[data-id]")
        row = page.locator('#items tr[data-id="daily"]')
        row.locator(".run").click()
        page.click("#rgToggle")
        page.fill("#rdRunDate", day(7))
        page.fill("#rgLast", day(1))
        page.wait_for_timeout(700)
        page.click("#rdRun .rdGo")
        page.locator("#range #rgStop").wait_for()
        walk.look("range-editor")
        store.set_role(ident, "viewer")
        walk.focus()
        page.locator("#range #rgStop").wait_for(state="hidden")
        assert not walk.shown("#range #rgResume") and not walk.shown("#range #rgNow")
        walk.look("range-viewer")
        walk.page.click("#rgClose")
        row.locator(".rangeLink").click()
        page.locator("#range[open]").wait_for()
        assert not walk.shown("#range #rgStop")
        store.set_role(ident, "editor")
        walk.focus()
        page.locator("#range #rgStop").wait_for()
        page.click("#rgStop")
        page.locator("#range #rgResume").wait_for(timeout=60000)
        walk.look("range-stopped")
        assert not refusals(store, "ranger"), refusals(store, "ranger")
        assert not walk.errors, walk.errors
    finally:
        slow.unlink()
        walk.close()


def test_the_schedule_names_and_runs_a_job_which_the_list_hides(project, browser):  # noqa: F811
    account(project.store, "planner", "editor")
    walk = Live(browser, project.server, "editor", "planner")
    page = walk.page
    try:
        walk.open("/jobs", "#items tr[data-id]")
        page.fill("#jobSearch", "nothing holds this")
        page.locator("#items tr[data-id]").first.wait_for(state="detached")
        page.get_by_role(
            "button", name=i18n.strings("en")["schedTitle"], exact=True
        ).click()
        # One search for both tabs: it hides the row here too, until it goes.
        row = page.locator('.scTable tr[data-job="orders"]')
        page.get_by_role("cell", name=i18n.strings("en")["noMatchJob"]).wait_for()
        assert not row.count()
        page.fill("#jobSearch", "")
        row.wait_for()
        assert row.locator("th").inner_text().split("\n")[0].strip() == "Order import"
        assert row.locator("td").first.inner_text().strip()
        # A job without a schedule runs from the panel of its row.
        row.locator("td.actions button").click()
        with page.expect_request("**/start"):
            page.locator('[data-f="sched:run:orders"]').click()
        walk.look("schedule-hidden-row")
        assert not walk.errors, walk.errors
    finally:
        walk.close()
