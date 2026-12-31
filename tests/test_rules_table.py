"""What each request needs, written out by hand from what its code does.

The other tests of the gate ask ``access.needed`` what to expect, and so agree
with any rule. Nothing here is taken from the list under test: a new request,
and a rule which changes, have to be written here as well.
"""

import itertools

import pytest

from icebrewer import access, signin
from test_access import served

JOB_AI = True  # With the tick and the requests of the job AI.


def ticks(*names):
    return (frozenset(names),)


def any_of(*names):
    return tuple(frozenset([name]) for name in names)


SEE = ticks("jobs.view")
RUN = ticks("jobs.run")
EDIT = ticks("jobs.edit")
EDIT_AND_RUN = ticks("jobs.edit", "jobs.run")
CODE = ticks("python.write")
AI = ticks("ai.use")
DATA = ticks("tables.view")
DOWNLOAD = ticks("tables.download")
CARE = ticks("tables.maintain")
CONNECT = ticks("connections.manage")
EDIT_OR_CONNECT = any_of("jobs.edit", "connections.manage")
RECORD = ticks("audit.view")
ADMIN = ticks("admin")


def one(want, *names):
    """Requests whose need does not depend on what they send."""
    return [(name, {}, want) for name in names]


TABLE = [
    # Before anybody is known, and about one's own account.
    *one("open", "login_options", "login", "join_info", "join"),
    *one("self", "logout", "signout_all", "me", "password", "link_company"),
    # Looking at jobs, their runs, the schedule and the change history.
    *one(SEE, "list", "files", "open", "progress", "revision", "differs", "yaml"),
    *one(SEE, "busy", "table_lineage", "past", "history_week", "history_run"),
    *one(SEE, "night", "range_status"),
    *one(SEE, "changes_status", "changes_list", "changes_read", "changes_compare"),
    *one(SEE, "changes_restore_preview"),
    *one(SEE, "schedule_list", "schedule_job", "schedule_next", "schedule_file"),
    *one(SEE, "schedule_check", "schedule_airflow"),
    # What changed since the last success: facts of the run history.
    *one(SEE, "api/run-changes"),
    # Which AI is saved: the search screen and the connections screen ask.
    ("ai", {}, any_of("jobs.view", "connections.manage")),
    # Running what is registered, and ending or holding what runs.
    *one(RUN, "run_all", "resume_all", "resume_run", "range_plan", "range_stop"),
    *one(RUN, "retry_now", "retry_stop", "schedule_pause", "schedule_resume"),
    *one(RUN, "ran"),
    # A held run which a person says to load.
    *one(RUN, "accept_run"),
    # Reading the dropped rows of a held run again, and the check of its job.
    *one(EDIT, "held_rows", "hold_setting"),
    # Writing job files and drafts, and reading data to build a step.
    *one(EDIT, "save", "register", "delete", "example", "suggest", "table_name", "owners"),
    *one(EDIT, "draft_list", "draft_get", "draft_put", "draft_drop"),
    *one(EDIT, "conditions", "keep", "keep_undo", "kept_list", "eval", "doc_folder"),
    *one(EDIT, "changes_record", "changes_restore", "changes_rows"),
    # It notes for everybody which DAG file Airflow was given.
    *one(EDIT, "schedule_airflow_taken"),
    # The one webhook of the project is kept as a connection is.
    *one(SEE, "notify_get"),
    *one(any_of("connections.manage"), "notify_set", "notify_test", "notify_remove"),
    *one(EDIT, "flow", "flow_state", "flow_stop", "flow_rows", "step", "step_input"),
    *one(EDIT, "schema", "incremental", "incoming", "header", "lineage"),
    *one(EDIT, "db_tables"),  # The tables of a database, to make steps of them.
    *one(EDIT, "validate-insert", "browse", "paths", "folder", "dated_file"),
    *one(EDIT, "outline", "read-parts", "part-files", "page-image"),
    ("run", {}, EDIT_AND_RUN),
    # A file which is not registered becomes a job, which changes the jobs.
    # A time makes a job run: who may only change jobs sets none.
    ("schedule_save", {}, ticks("jobs.edit", "jobs.run")),
    ("schedule_save", {"changes": {"daily": {}}}, ticks("jobs.edit", "jobs.run")),
    ("schedule_save", {"changes": {"daily": None}}, ticks("jobs.edit", "jobs.run")),
    ("schedule_save", {"text": "timezone: UTC"}, ticks("jobs.edit", "jobs.run")),
    ("schedule_save", {"timezone": "UTC"}, ticks("jobs.edit", "jobs.run")),
    ("schedule_save", {"changes": {"maintain": None}}, ticks("jobs.edit", "tables.maintain")),
    (
        "schedule_save",
        {"changes": {"maintain": None, "daily": {}}},
        ticks("jobs.edit", "jobs.run", "tables.maintain"),
    ),
    (
        "schedule_save",
        {"changes": {"maintain": None}, "timezone": "UTC"},
        # The write refuses it where the zone would move a time of a job.
        ticks("jobs.edit", "tables.maintain"),
    ),
    ("schedule_save", {"changes": {"maintain": None}, "text": ""}, ticks("jobs.edit", "jobs.run", "tables.maintain")),
    ("start", {"job": "daily"}, RUN),
    ("start", {"filename": "daily.yaml"}, EDIT_AND_RUN),
    ("range_start", {"job": "daily"}, RUN),
    ("range_start", {"job": {"filename": "daily.yaml"}}, EDIT_AND_RUN),
    ("range_start", {}, EDIT_AND_RUN),
    # Of the registered version alone nothing of the request is calculated.
    ("append-risk", {"job": "daily", "registered": True}, RUN),
    ("append-risk", {"filename": "daily.yaml", "registered": True}, EDIT),
    ("append-risk", {"job": "daily", "steps": {}}, EDIT),
    # Reading the line and the settings of the computer, or changing them.
    ("line", {}, SEE),
    ("line", {"op": "stop", "id": "x"}, RUN),
    ("memory", {}, SEE),
    ("memory", {"value": "4GB"}, ADMIN),
    ("parallel", {}, SEE),
    ("parallel", {"value": 2}, ADMIN),
    ("budget", {}, SEE),
    ("budget", {"choice": "light"}, ADMIN),
    # Python of a project: what runs code, or allows it to run, writes Python.
    *[("python", {"op": op}, EDIT) for op in ("inspect", "positions", "state", "read")],
    *[
        ("python", {"op": op}, CODE)
        for op in ("try", "save", "enable", "disable", "interpreter", "complete", "stop")
    ],
    # A test connects with the saved secret. Everything else changes connections.
    ("connections", {}, EDIT_OR_CONNECT),
    ("connections", {"action": "list"}, EDIT_OR_CONNECT),
    ("connections", {"action": "test"}, EDIT_OR_CONNECT),
    *[
        ("connections", {"action": a}, CONNECT)
        for a in ("add", "edit", "remove", "use", "noai")
    ],
    *one(CONNECT, "ai_models"),
    # What sends something to the AI, or works on what it sent back.
    *one(AI, "answer", "answer_stop", "ai_tools"),
    *one(AI, "ai_job_sources", "ai_job_preview", "ai_job_start", "ai_job_poll"),
    *one(AI, "ai_job_cancel", "ai_job_pick", "ai_job_choose", "ai_job_drop"),
    *one(AI, "ai_job_mend", "ai_job_unproven"),
    *one(AI, "ai_job_history", "ai_job_examples"),
    ("ai_job_history", {"clear": True}, AI),
    ("ai_job_apply", {}, ticks("ai.use", "jobs.edit")),
    *one(AI, "ai_job_open", "api/ai/talk"),
    ("api/ai/about", {}, ticks("jobs.view")),
    # Tables.
    *one(DATA, "tables", "table", "table_tree", "table_view", "snapshot_rows"),
    *one(DATA, "table_state", "table_rows", "table_rows_stop"),
    *one(DATA, "table_back_plan", "table_dropped"),
    *one(DATA, "vector_table", "search", "care_list", "care_table"),
    *one(DOWNLOAD, "export"),
    *one(CARE, "care_start", "care_stop", "table_rollback", "rollback"),
    # What holds for everybody who works here, or reaches outside.
    *one(ADMIN, "changes_settings", "changes_remote", "changes_check"),
    *one(ADMIN, "changes_preview", "changes_send", "changes_receive"),
    *one(ADMIN, "schedule_entry", "schedule_on", "schedule_off", "schedule_place"),
    *one(ADMIN, "users_list", "users_add", "users_role", "users_link"),
    *one(ADMIN, "users_signout", "users_schedules", "users_disable", "users_merge"),
    *one(ADMIN, "roles_list", "roles_save", "roles_delete", "roles_reset"),
    *one(ADMIN, "signin_get", "signin_save", "signin_test", "signin_enable"),
    *one(ADMIN, "signin_off", "signin_rules", "signin_passwords"),
    *one(RECORD, "audit_people", "audit_list"),
]

PAGES = {
    "/": SEE,
    "/jobs": SEE,
    "/history": SEE,
    "/care": DATA,
    "/connections": EDIT_OR_CONNECT,
    "/admin": any_of("admin", "audit.view"),
}

# A tick switches on what it needs, as the guide says.
NEEDED_WITH = {
    "jobs.run": {"jobs.view"},
    "jobs.edit": {"jobs.view", "tables.view"},
    "python.write": {"jobs.edit", "jobs.view", "tables.view"},
    "ai.use": {"jobs.edit", "jobs.view", "tables.view"},
    "tables.download": {"tables.view"},
    "tables.maintain": {"tables.view"},
}
NAMES = (
    "jobs.view jobs.run jobs.edit python.write ai.use tables.view tables.download "
    "tables.maintain connections.manage audit.view"
).split()


class Person:
    must_change = False

    def __init__(self, permissions, admin=False):
        self.permissions, self.admin = frozenset(permissions), admin


def people():
    """Every set of ticks a role can hold, and the administrator."""
    found = set()
    for size in range(len(NAMES) + 1):
        for chosen in itertools.combinations(NAMES, size):
            found.add(
                frozenset(chosen).union(*(NEEDED_WITH.get(n, set()) for n in chosen))
            )
    return [Person(t) for t in sorted(found, key=sorted)] + [Person(NAMES, admin=True)]


PEOPLE = people()


def wrong(found, want):
    """The sets of ticks which the gate treats unlike ``want``."""
    result = []
    for person in PEOPLE:
        have = person.permissions | ({"admin"} if person.admin else set())
        expected = isinstance(want, str) or any(w <= have for w in want)
        if access.holds(person, found) != expected:
            result.append((sorted(have), "refused" if expected else "allowed"))
    return result


def said(row):
    name, body, _ = row
    return f"{name}{body if body else ''}"


@pytest.mark.parametrize("row", TABLE, ids=said)
def test_a_request_needs_what_it_does(row):
    operation, body, want = row
    found = access.needed(operation, body)
    if isinstance(want, str):
        assert found == want
    else:
        assert not wrong(found, want)[:3]


@pytest.mark.parametrize("path", PAGES)
def test_a_screen_needs_what_it_shows(path):
    assert not wrong(access.page_needed(path), PAGES[path])[:3]


def test_the_table_names_every_request():
    named = {name for name, _, _ in TABLE}
    assert not (served() | set(signin.SignIn.ROUTES)) - named
    assert set(access.OPERATIONS) == named
    assert set(access.PAGES) == set(PAGES)


# A schedule of table care removes old snapshots and files of every table.
def test_scheduling_table_care_needs_the_right_to_clean_up_tables():
    body = {"changes": {"maintain": {"daily": "03:00", "keep_days": 1}}}
    want = ticks("jobs.edit", "tables.maintain")
    assert not wrong(access.needed("schedule_save", body), want)


def test_what_changes_who_runs_the_schedule_is_recorded():
    assert access.recorded("schedule_place", {}) == ("schedule_place", "change")
    taken = access.recorded("schedule_airflow_taken", {})
    assert taken == ("schedule_airflow_taken", "download")
