"""The screens of the lists, walked as each role: no tool which the role lacks is
there, and no request which the server would refuse is sent, also none which a
page sends by itself.

The server here asks nobody to sign in. The person is put into each page as the
server does it, and every request is judged by the server's own list.
"""

import json
import os
import shutil
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from editor_core import browser, editor  # noqa: F401

from icebrewer import access, i18n

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
ROLES = {
    "viewer": access.ROLES["viewer"],
    "editor": access.ROLES["editor"],
    "admin": access.ROLES["admin"],
    "run_without_edit": access.closed(["jobs.run"]),
    "audit_only": access.closed(["audit.view"]),
    "download_without_jobs": access.closed(["tables.download"]),
    "connections_only": access.closed(["connections.manage"]),
    "maintain_only": access.closed(["tables.maintain"]),
}


def person(role):
    return SimpleNamespace(
        permissions=ROLES[role], admin=role == "admin", must_change=False
    )


def block(role):
    who = person(role)
    return dict(
        signIn=True,
        name="pat",
        role=role,
        roleName=None,
        permissions=[p for p in access.PERMISSIONS if p in who.permissions],
        admin=who.admin,
        company=False,
        mustChange=False,
        waiting=False,
        admins=["admin"],
        view=None,
        rules=access.RULES,
    )


def allows(role, operation, body=None):
    return access.holds(person(role), access.needed(operation, body or {}))


def opens(role, path):
    return access.holds(person(role), access.page_needed(path))


class Walk:
    """A page of the role ``walk.role``. ``walk.refused`` collects what the
    server would not have taken."""

    def __init__(self, browser, origin, role):  # noqa: F811
        self.role, self.origin = role, origin
        self.refused, self.sent, self.errors = [], [], []
        self.context = browser.new_context(viewport={"width": 1280, "height": 900})
        self.context.route("**/*", self.answer)
        self.page = self.context.new_page()
        self.page.set_default_timeout(60_000)
        self.page.on("dialog", lambda dialog: dialog.accept())
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))

    def answer(self, route):
        request = route.request
        path = urlsplit(request.url).path
        if request.resource_type == "document":
            response = route.fetch()
            script = '<script type="application/json" id="me">%s</script>' % json.dumps(
                block(self.role)
            )
            text = response.text().replace(
                '<meta charset="utf-8">', '<meta charset="utf-8">' + script, 1
            )
            return route.fulfill(response=response, body=text)
        if request.method != "POST":
            return route.continue_()
        if path == "/me":
            return route.fulfill(json=block(self.role))
        operation = path[1:]
        body = request.post_data_json or {}
        self.sent.append(operation)
        if access.OPERATIONS.get(operation) != "self" and not allows(
            self.role, operation, body
        ):
            self.refused.append((urlsplit(self.page.url).path, operation, body))
            return route.fulfill(status=403, json={"denied": None, "permissions": []})
        # Whatever would change the project is judged and not carried out.
        if access.recorded(operation, body) or operation in (
            "draft_put",
            "draft_drop",
        ):
            return route.fulfill(json={"error": "not in this test"})
        return route.continue_()

    def open(self, address, ready):
        self.page.goto(self.origin + address)
        self.page.locator(ready).first.wait_for()
        self.page.wait_for_timeout(700)

    def press(self, selector):
        """Press each control of a kind which is on the screen."""
        for i in range(self.page.locator(selector).count()):
            with suppress(Exception):
                control = self.page.locator(selector).nth(i)
                if control.is_visible() and control.is_enabled():
                    control.click(timeout=2000)
                    self.page.wait_for_timeout(250)
                    self.page.keyboard.press("Escape")

    def shown(self, selector):
        return self.page.locator(selector + ":visible").count() > 0

    def close(self):
        with suppress(Exception):
            self.context.unroute_all(behavior="ignoreErrors")
        self.context.close()


@pytest.fixture(scope="module")
def project(tmp_path_factory, browser):  # noqa: F811
    """A project with a job which ran, a file which never did, a draft, a
    schedule and two records of the change history."""
    root = tmp_path_factory.mktemp("lists")
    shutil.copy(EXAMPLES / "orders.csv", root / "orders.csv")
    shutil.copy(EXAMPLES / "orders.yaml", root / "other.yaml")
    env = dict(os.environ, HOME=str(root), ICEBREWER_CATALOG="local")
    env["PYICEBERG_HOME"] = str(root)
    env["PYTHONPATH"] = str(EXAMPLES.parent)
    shutil.copy(EXAMPLES / "orders.yaml", root / "orders.yaml")
    command = "from icebrewer.cli import main; main()"
    for words in (["apply", "orders.yaml"], ["run", "orders"]):
        subprocess.run(
            [sys.executable, "-c", command, *words],
            cwd=root,
            env=env,
            check=True,
            capture_output=True,
        )
    with editor(root, browser, "en") as page:

        def post(path, body):
            return page.evaluate(
                """async ([path, body]) => (await fetch(path, {method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(body)})).json()""",
                [path, body],
            )

        post("/changes_settings", {"mode": "auto"})
        rows = post("/list", {})["jobs"]
        assert rows[0]["last"]["status"] == "success", rows
        # One schedule, so that the tab of them has a row to change and switch.
        saved = post(
            "/schedule_save",
            {
                "revision": post("/schedule_list", {})["revision"],
                "changes": {rows[0]["id"]: {"daily": "03:00"}},
                "timezone": "Asia/Seoul",
            },
        )
        assert not saved.get("error"), saved
        path = root / "orders.yaml"
        path.write_text(path.read_text().replace("Order import", "Orders"))
        post("/changes_record", {"ids": [rows[0]["id"]]})
        url = page.url
        split = urlsplit(url)
        yield SimpleNamespace(
            origin=f"{split.scheme}://{split.netloc}",
            job=rows[0]["id"],
            run=rows[0]["history"][-1]["run_id"],
            root=root,
        )


def walk_jobs(walk, project, t):
    page = walk.page
    walk.open("/jobs", "#items tr[data-id]")
    role = walk.role
    assert walk.shown("#newJob") == allows(role, "suggest")
    assert walk.shown("#items .run") == (
        allows(role, "start", {"job": project.job})
    ), role
    walk.press("#items .more")
    walk.press("#items .menu button")
    walk.press("#items .run")
    walk.press("#count button")
    page.get_by_role("button", name=t["schedTitle"], exact=True).click()
    page.locator(".scTable").wait_for()
    assert walk.shown('[data-f="sched:turnOn"]') == allows(role, "schedule_on")
    care = {"changes": {"maintain": None}}
    # A schedule is a run: changing one needs both rights.
    runs = allows(role, "schedule_resume")
    may = runs and allows(role, "schedule_save")
    assert walk.shown('[data-f="sched:careToggle"]') == (
        runs and allows(role, "schedule_save", care)
    ), role
    # Who may only look sees the times, and no buttons in the rows.
    assert walk.shown(".scTable td.actions button") == runs, role
    assert walk.shown('.scTable [role="switch"]') == allows(role, "schedule_pause"), role
    walk.press('[data-f="sched:menu"]')
    walk.press(".scTable td.actions button")
    if runs:
        page.locator(".scTable td.actions button").first.click()
        page.locator(".scSide .scSub").first.wait_for()
        for name in ("save", "remove"):
            assert walk.shown(f'.scSide [data-f="sched:{name}"]') == may, (role, name)
        page.keyboard.press("Escape")


def walk_history(walk, project, t):
    walk.open("/history", "#runs tbody tr, .blank")
    walk.open(f"/history?job={project.job}&run={project.run}", "#runView")
    assert walk.shown("#steps a.bt") is False or allows(walk.role, "flow")
    walk.press("#runView button")


def walk_tables(walk, project, t):
    page, role = walk.page, walk.role
    walk.open("/care", "#items tr[data-table]")
    walk.open("/care?table=sales.orders&tab=care", "#items tr[data-part]")
    assert walk.shown("#loadNow") == allows(role, "start", {"job": project.job})
    assert walk.shown('[data-tab="trace"]') == allows(role, "table_lineage")
    assert walk.shown("#allAtOnce") <= allows(role, "care_start")
    assert walk.shown("[data-back]") <= allows(role, "table_rollback")
    for tab in ("data", "snapshots", "trace", "checks", "care"):
        walk.open(f"/care?table=sales.orders&tab={tab}", "#pageTitle")
        # Who may export takes the rows here.
        if tab == "data":
            page.locator("table#data").wait_for()
            assert walk.shown("#exportTable") == allows(role, "export"), role
        walk.press(".pane .card button:not(#exportTable)")
    walk.press("#loadNow")
    page.wait_for_timeout(500)
    # Until its run is over: one which begins later closes the history of the job.
    if allows(role, "start", {"job": project.job}):
        page.locator("#loadNow:enabled").wait_for()


def walk_connections(walk, project, t):
    role = walk.role
    walk.open("/connections", "#locations section")
    manages = allows(role, "connections", {"action": "add"})
    assert walk.shown("#open") == manages
    assert walk.shown("#pickAi") == (allows(role, "ai_models") and allows(role, "ai"))
    assert walk.shown("#setMemory") == allows(role, "budget", {"choice": "light"})
    assert walk.shown("#parallelSettings") == allows(role, "parallel", {"value": 1})
    walk.press("#items button, #locations button")
    walk.press("#pickAi, #setMemory")


def walk_changes(walk, project, t):
    """The history stands in the editor, whose own requests are not ours."""
    page, role = walk.page, walk.role
    walk.open("/?job=" + project.job, ".n:visible, #overview:not([hidden])")
    walk.refused.clear()
    page.locator("#railChanges").click()
    page.locator(".hsPane .hsEntry").first.wait_for()
    # The version which is open is read after the list: its button comes then.
    if allows(role, "changes_restore"):
        page.locator(".hsPane button", has_text=t["histRestoreThis"]).first.wait_for()
    page.wait_for_timeout(700)
    assert walk.shown(".hsPane aside header button.bt") == allows(
        role, "changes_settings"
    )
    assert walk.shown(f'.hsPane button:has-text("{t["histRestoreThis"]}")') == allows(
        role, "changes_restore"
    )
    walk.press(".hsPane .hsList .hsEntry")
    walk.press(".hsPane .hsActions button")
    walk.refused[:] = [
        found for found in walk.refused if found[1].startswith("changes_")
    ]


SCREENS = [
    ("/jobs", walk_jobs),
    ("/history", walk_history),
    ("/care", walk_tables),
    ("/connections", walk_connections),
    ("/", walk_changes),
]


@pytest.mark.parametrize("role", ROLES)
def test_a_role_is_offered_and_asks_only_what_it_may(project, browser, role):  # noqa: F811
    t = i18n.strings("en")
    walk = Walk(browser, project.origin, role)
    try:
        for path, screen in SCREENS:
            if not opens(role, path):
                continue
            walk.refused.clear()
            screen(walk, project, t)
            assert not walk.refused, (path, walk.refused)
            for other in ("/jobs", "/care", "/history", "/connections"):
                link = walk.page.locator(f'#rail a[href="{other}"]:not(.home, .gear)')
                if path != "/":
                    assert link.is_visible() == opens(role, other), (path, other)
        assert not walk.errors, walk.errors
    finally:
        walk.close()


def test_a_role_which_changes_redraws_the_page_and_keeps_what_was_typed(
    project, browser  # noqa: F811
):
    walk = Walk(browser, project.origin, "admin")
    page = walk.page

    def becomes(role):
        walk.role = role
        page.evaluate("dispatchEvent(new Event('focus'))")

    try:
        walk.open("/connections", "#locations section")
        page.click("#open")
        page.click("#manual")
        page.fill("#name", "typed_here")
        becomes("editor")
        page.locator("#form").wait_for(state="hidden")
        assert not walk.shown("#open") and not walk.shown("#setMemory")
        becomes("admin")
        page.locator("#form").wait_for()
        assert page.input_value("#name") == "typed_here"

        walk.open("/jobs", "#items tr[data-id]")
        page.locator("#items .run:visible").first.wait_for()
        becomes("viewer")
        page.locator("#items .run").first.wait_for(state="hidden")
        assert not walk.shown("#newJob")
        assert page.locator('#rail a[href="/connections"]:not(.gear)').is_hidden()
        # A screen which is gone altogether is asked of the server again.
        with page.expect_navigation():
            becomes("audit_only")
        assert not walk.errors, walk.errors
    finally:
        walk.close()


def test_without_sign_in_every_tool_is_there(project, browser):  # noqa: F811
    context = browser.new_context()
    page = context.new_page()
    try:
        page.goto(project.origin + "/connections")
        page.locator("#setMemory").wait_for()
        page.goto(project.origin + "/care?table=sales.orders&tab=data")
        page.locator("table#data").wait_for()
        page.locator("#exportTable").wait_for()
        page.goto(project.origin + "/connections")
        for selector in ("#open", "#pickAi", "#parallelSettings"):
            page.locator(selector).wait_for()
        page.goto(project.origin + "/jobs")
        page.locator("#newJob").wait_for()
        page.locator("#items .run").first.wait_for()
    finally:
        context.close()
