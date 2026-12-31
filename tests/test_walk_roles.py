"""Roles which an administrator makes or changes, against the real server: what
a screen shows is what a direct call to the server is answered with."""

import json

import pytest
import test_gate_lists as lists
import yaml
from editor_core import add_step, browser  # noqa: F401
from test_editor_models import encode, tokenizer  # noqa: F401
from test_walk_live import (
    Live,
    account,
    project,  # noqa: F401
    refusals,
    walk_search,
)

from icebrewer import access, i18n

EDITOR, VIEWER = access.ROLES["editor"], access.ROLES["viewer"]
# name: (the built-in role which is changed, or None for an own one, the ticks)
VARIANTS = {
    "edit_no_maintain": (None, access.closed(["jobs.edit"])),
    "edit_run_no_maintain": (None, access.closed(["jobs.edit", "jobs.run"])),
    "editor_no_download": ("editor", EDITOR - {"tables.download"}),
    "editor_python": ("editor", access.closed(EDITOR | {"python.write"})),
    "viewer_run": ("viewer", access.closed(VIEWER | {"jobs.run"})),
}
CARE = {"changes": {"maintain": {"daily": "04:00"}}}
CODE = "def run(orders):\n    return orders\n"
CODED = """collect:
  orders: orders.csv
transform:
  made: {python: code/step.py, from: orders}
serve:
  shop.coded: {from: made, mode: overwrite}
"""


class Admin:
    """What the administrator does, on the server's own address."""

    def __init__(self, browser, project):  # noqa: F811
        self.walk = Live(browser, project.server, "admin", "setup")

    def post(self, route, body):
        said = self.walk.context.request.post(
            self.walk.origin + "/" + route,
            data=json.dumps(body),
            headers={"Origin": self.walk.origin, "Content-Type": "application/json"},
        ).json()
        assert not said.get("error"), (route, said)
        return said

    def role(self, ident):
        return next(r for r in self.post("roles_list", {})["roles"] if r["id"] == ident)

    def ticks(self, builtin, permissions):
        self.post(
            "roles_save",
            {
                "id": builtin,
                "permissions": sorted(permissions),
                "version": self.role(builtin)["version"],
            },
        )

    def back(self, builtin):
        self.post(
            "roles_reset", {"id": builtin, "version": self.role(builtin)["version"]}
        )


@pytest.fixture(scope="module")
def admin(browser, project):  # noqa: F811
    (project.root / "code").mkdir(exist_ok=True)
    (project.root / "code" / "step.py").write_text(CODE)
    (project.root / "coded.yaml").write_text(CODED)
    found = Admin(browser, project)
    # A timing this often, without table care, has the panel offer it.
    listed = found.post("schedule_list", {})
    found.post(
        "schedule_save",
        {"revision": listed["revision"], "changes": {"orders": {"every": "30m"}}},
    )
    yield found
    found.walk.close()


@pytest.fixture(params=["en", "ko"])
def lang(request):
    return request.param


@pytest.fixture(params=VARIANTS)
def variant(request, lang, admin, project, monkeypatch):  # noqa: F811
    name = request.param
    builtin, ticks = VARIANTS[name]
    ticks = ticks & set(access.permissions())  # The server takes no other tick.
    monkeypatch.setitem(lists.ROLES, name, ticks)
    if builtin:
        admin.ticks(builtin, ticks)
        role = builtin
    else:
        role = project.store.save_role(None, f"{name} {lang}", sorted(ticks))
    account(project.store, f"{name}_{lang}", role)
    yield name
    if builtin:
        admin.back(builtin)


def status(walk, route, body):
    return walk.context.request.post(
        walk.origin + "/" + route,
        data=json.dumps(body),
        headers={"Origin": walk.origin, "Content-Type": "application/json"},
    ).status


def agrees(walk, project, selector, route, body):  # noqa: F811
    """The control is on the screen exactly where the server takes the request."""
    may = lists.allows(walk.role, route, body)
    direct = status(walk, route, body) != 403
    # A run which an earlier press began takes the Run buttons while it lasts.
    if may and route == "start":
        walk.page.locator(selector).first.wait_for(timeout=60000)
    shown = walk.shown(selector)
    walk.probed.append((route, selector, may, direct, shown))


def test_a_screen_and_a_direct_call_agree(
    project, browser, admin, variant, lang  # noqa: F811
):
    t = i18n.strings(lang)
    name = f"{variant}_{lang}"
    walk = Live(browser, project.server, variant, name)
    walk.context.add_cookies([{"name": "lang", "value": lang, "url": walk.origin}])
    walk.probed, page = [], walk.page
    found = []
    try:
        for path, screen in (
            ("/jobs", lists.walk_jobs),
            ("/history", lists.walk_history),
            ("/care", lists.walk_tables),
            ("/connections", lists.walk_connections),
            ("/", lists.walk_changes),
            ("/search", walk_search),
        ):
            if not lists.opens(variant, "/" if path == "/search" else path):
                assert page.goto(walk.origin + path).status == 403, path
                continue
            try:
                screen(walk, project, t)
            except Exception as error:
                walk.look(f"{name}{path.replace('/', '-')}-failed")
                found.append((path, str(error)[:500]))
        walked = sorted(set(refusals(project.store, name)))

        walk.open("/jobs", "#items tr[data-id]")
        agrees(walk, project, '#items tr[data-id="orders"] .run', "start", {"job": "orders-no"})
        agrees(walk, project, "#newJob", "suggest", {})
        page.get_by_role("button", name=t["schedTitle"], exact=True).click()
        page.locator(".scTable").wait_for()
        agrees(walk, project, '[data-f="sched:careToggle"]', "schedule_save", CARE)
        walk.look(f"{name}-schedule")
        # Nobody is asked to turn on what they may not.
        asks = page.get_by_text(t["schedCareWhy"]).count()
        assert bool(asks) == lists.allows(variant, "schedule_save", CARE)

        walk.open("/?job=orders", ".n:visible, #overview:not([hidden])")
        agrees(walk, project, "#save", "save", {})
        agrees(walk, project, "#go", "start", {"job": "orders-no"})
        page.get_by_role("button", name=t["schedTitle"]).first.click()
        page.locator(".scPanel .scSwitch, .scPanel .scSub").first.wait_for()
        page.wait_for_timeout(700)
        agrees(walk, project, '[data-f="sched:care"]', "schedule_save", CARE)
        walk.look(f"{name}-panel")
        walk.open("/?job=orders", ".n:visible")
        page.locator("#cv .n").last.click()
        page.wait_for_timeout(1500)
        # Without the edit right nothing of the data is asked for in the editor.
        if lists.allows(variant, "save"):
            agrees(walk, project, "#exportTable", "export", {"table": "no.table"})
        walk.look(f"{name}-export")
        walk.open("/?file=coded.yaml", ".n:visible")
        page.locator('#cv .n[data-k="made"]').click()
        # Without the edit right the step's code is not read at all.
        if lists.allows(variant, "python", {"op": "read"}):
            page.locator('[data-f="pyStep:code"]').wait_for()
        page.wait_for_timeout(1200)
        agrees(walk, project, '[data-f="pyStep:run"]', "python", {"op": "try"})
        walk.look(f"{name}-python")

        walk.open("/care?table=sales.orders&tab=data", "table#data")
        walk.look(f"{name}-data")
        # The rows are taken here by everyone who may export.
        agrees(walk, project, "#exportTable", "export", {"table": "no.table"})
        if walk.shown("#exportTable"):
            with page.expect_download() as taken:
                page.click("#exportTable")
            assert taken.value.suggested_filename == "sales.orders.csv"

        walk.open("/care?table=sales.orders&tab=care", "#pageTitle")
        page.wait_for_timeout(700)
        agrees(walk, project, "#allAtOnce", "care_start", {})

        wrong = [p for p in walk.probed if not p[2] == p[3] == p[4]]
        assert not found and not wrong and not walked, (found, wrong, walked, walk.refused)
        assert not walk.errors, walk.errors
    finally:
        walk.close()


def becomes(walk, role, store, ident):
    store.set_role(ident, role)
    walk.focus()


def test_unsaved_steps_stay_and_are_said_when_the_right_to_change_goes(
    project, browser, admin, lang  # noqa: F811
):
    t = i18n.strings(lang)
    ident = account(project.store, "loses_edit_" + lang, "editor")
    walk = Live(browser, project.server, "editor", "loses_edit_" + lang)
    page = walk.page
    walk.context.add_cookies([{"name": "lang", "value": lang, "url": walk.origin}])
    try:
        walk.open("/?job=orders", ".n:visible")
        add_step(page, "filt")
        page.wait_for_timeout(2000)
        steps = page.locator("#cv .n").count()
        becomes(walk, "viewer", project.store, ident)
        page.locator("#viewOnly").wait_for()
        page.wait_for_timeout(1000)
        walk.look(f"lost-edit-{lang}")
        said = page.get_by_text(t["roleUnsaved"])
        assert said.is_visible()
        assert page.locator("#cv .n").count() == steps
        becomes(walk, "editor", project.store, ident)
        page.locator("#save").wait_for()
        assert not said.count() or not said.is_visible()
        assert page.locator("#cv .n").count() == steps
        assert not walk.errors, walk.errors
    finally:
        walk.close()


def test_typed_code_stays_and_is_said_when_the_right_to_write_it_goes(
    project, browser, admin, lang  # noqa: F811
):
    t = i18n.strings(lang)
    name = "loses_python_" + lang
    account(project.store, name, "editor")
    admin.ticks("editor", access.closed(EDITOR | {"python.write"}))
    walk = Live(browser, project.server, "editor", name)
    page = walk.page
    walk.context.add_cookies([{"name": "lang", "value": lang, "url": walk.origin}])
    try:
        walk.open("/?file=coded.yaml", ".n:visible")
        page.locator('#cv .n[data-k="made"]').click()
        code = page.locator('[data-f="pyStep:code"]')
        code.wait_for()
        page.wait_for_function(
            """() => document.querySelector('[data-f="pyStep:code"]').value"""
        )
        typed = CODE + "# typed here\n"
        code.fill(typed)
        admin.back("editor")
        walk.focus()
        page.locator('[data-f="pyStep:save"]').wait_for(state="detached")
        page.wait_for_timeout(1000)
        walk.look(f"lost-python-{lang}")
        said = page.get_by_text(t["roleUnsaved"])
        assert said.is_visible()
        assert code.input_value() == typed
        admin.ticks("editor", access.closed(EDITOR | {"python.write"}))
        walk.focus()
        page.locator('[data-f="pyStep:save"]').wait_for()
        assert not said.is_visible()
        assert code.input_value() == typed
        assert (project.root / "code" / "step.py").read_text() == CODE
        assert not walk.errors, walk.errors
    finally:
        walk.close()
        admin.back("editor")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_time_of_a_job_is_read_only_without_the_right_to_run(
    project, browser, lang  # noqa: F811
):
    t = i18n.strings(lang)
    name = f"keeps_no_run_{lang}"
    ticks = access.closed(["jobs.edit", "tables.maintain"])
    account(project.store, name, project.store.save_role(None, name, sorted(ticks)))
    path = project.root / "icebrewer-schedule.yaml"
    before = path.read_text() if path.exists() else None
    # Often enough for the panel to offer table care, and no time zone yet.
    path.write_text('jobs:\n  orders: {every: "30m"}\n')
    walk = Live(browser, project.server, name)
    walk.context.add_cookies([{"name": "lang", "value": lang, "url": walk.origin}])
    page = walk.page
    try:
        walk.open("/?job=orders", ".n:visible, #overview:not([hidden])")
        page.locator("#railSchedule").click()
        panel = page.locator(".scPanel")
        need = t["needsPermission"].format(permission=t["permJobsRun"])
        panel.get_by_text(need).wait_for()
        for selector in ('[data-f="sched:daily"]', '[data-f="sched:save"]', "input"):
            assert panel.locator(selector).count() == 0, selector
        walk.look(f"{name}-panel")
        panel.locator('[data-f="sched:care"]').click()
        panel.locator('[data-f="sched:care"]').wait_for(state="detached")
        held = yaml.safe_load(path.read_text())
        assert held["jobs"] == {"orders": {"every": "30m"}}
        assert held["maintain"] == {"daily": "04:00"} and held["timezone"]
        assert not walk.errors and not walk.refused
    finally:
        walk.context.close()
        if before is None:
            path.unlink()
        else:
            path.write_text(before)
