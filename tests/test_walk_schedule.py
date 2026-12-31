"""The schedule tab as a viewer, an editor, the administrator and a role which
may edit but not run: a control is there exactly where the server takes what
it sends."""

import json

import pytest
import test_gate_lists as lists
from editor_core import browser  # noqa: F401
from test_walk_live import Live, account, project  # noqa: F401

from icebrewer import access, i18n

OWN = "edit_no_run"
TIMING = {"changes": {"orders": {"daily": "05:00"}}}
CARE = {"changes": {"maintain": {"daily": "04:00"}}}


def post(walk, route, body):
    return walk.context.request.post(
        walk.origin + "/" + route,
        data=json.dumps(body),
        headers={"Origin": walk.origin, "Content-Type": "application/json"},
    )


@pytest.fixture(params=["viewer", "editor", "admin", OWN])
def role(request, project, monkeypatch):  # noqa: F811
    name = request.param
    if name == OWN:
        monkeypatch.setitem(lists.ROLES, name, access.closed(["jobs.edit"]))
    return name


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_schedule_tab_and_the_server_agree(project, browser, role, lang):  # noqa: F811
    t = i18n.strings(lang)
    name = f"tab_{role}_{lang}"
    given = role
    if role == OWN:
        ticks = sorted(access.closed(["jobs.edit"]))
        given = project.store.save_role(None, f"{role} {lang}", ticks)
    account(project.store, name, given)
    walk = Live(browser, project.server, role, name)
    page = walk.page
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    walk.context.add_cookies([{"name": "lang", "value": lang, "url": walk.origin}])
    try:
        walk.open("/jobs", "#items tr[data-id]")
        page.get_by_role("button", name=t["schedTitle"], exact=True).click()
        page.locator(".scTable").wait_for()
        page.wait_for_timeout(700)

        may = {
            "timing": lists.allows(role, "schedule_save", TIMING),
            "care": lists.allows(role, "schedule_save", CARE),
            "place": lists.allows(role, "schedule_place"),
        }
        edit = page.locator('[data-f="sched:edit:orders"]')
        words = edit.all_inner_texts()
        assert (t["schedEdit"] in words) == may["timing"], words
        assert walk.shown('[data-f="sched:careToggle"]') == may["care"]
        assert walk.shown('[data-f="sched:place:airflow"]') == may["place"]
        assert walk.shown('[data-f="sched:place:here"]')
        assert page.locator(".scPlace button:disabled").count() == 0

        # The server, asked directly. A stale revision changes nothing.
        stale = dict(revision="stale")
        for route, body in (
            ("schedule_save", dict(TIMING, **stale)),
            ("schedule_save", dict(CARE, **stale)),
            ("schedule_place", dict(place="airflow", **stale)),
            ("schedule_on", {}),
            ("schedule_airflow_taken", dict(job=None, fingerprint="x")),
        ):
            refused = post(walk, route, body).status == 403
            assert refused != lists.allows(role, route, body), (route, body)

        # Taking the Airflow file is noted only for whoever may note it, and
        # nobody is told of a refusal.
        sent = []
        page.on("request", lambda r: sent.append(r.url.rsplit("/", 1)[-1]))
        walk.refused.clear()
        page.locator('[data-f="sched:menu"]').click()
        page.locator('[data-f="sched:airflow"]').click()
        page.locator('[data-f="sched:copy"]:enabled').click()
        page.wait_for_timeout(1000)
        assert ("schedule_airflow_taken" in sent) == lists.allows(
            role, "schedule_airflow_taken"
        )
        assert not walk.refused and not walk.errors, (walk.refused, walk.errors)
    finally:
        walk.close()
