"""The one list of permissions, over every set of them which a role can hold."""

import ast
import itertools
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from icebrewer import access

JOB_AI = True  # Every tick, the one of the job AI too.

PACKAGE = Path(access.__file__).parent


@dataclass
class Person:
    permissions: frozenset = frozenset()
    admin: bool = False
    must_change: bool = False


SETS = sorted(
    {
        access.closed(ticks)
        for size in range(len(access.PERMISSIONS) + 1)
        for ticks in itertools.combinations(access.PERMISSIONS, size)
    },
    key=sorted,
)


def requests():
    """Every operation, once for each way in which its body changes its rule."""
    for name, rule in access.OPERATIONS.items():
        if isinstance(rule, dict) and "by" in rule:
            for value in rule["cases"]:
                yield name, {rule["by"]: value}
        elif isinstance(rule, dict) and "if" in rule:
            yield name, {}
            yield name, {rule["if"]: "x"}
        elif name == "start":
            yield name, {"job": "daily"}
            yield name, {"filename": "daily.yaml"}
        elif name == "range_start":
            yield name, {"job": "daily"}
            yield name, {"job": {"filename": "daily.yaml"}}
            yield name, {}
        elif name == "append-risk":
            yield name, {"job": "daily", "registered": True}
            yield name, {"filename": "daily.yaml", "registered": True}
            yield name, {"job": "daily", "steps": {}}
        else:
            yield name, {}


REQUESTS = list(requests())


def allowed(person):
    return {
        i
        for i, (name, body) in enumerate(REQUESTS)
        if access.holds(person, access.needed(name, body))
    }


def test_there_are_188_sets():
    assert len(access.PERMISSIONS) == 10
    assert len(SETS) == 188


def test_every_request_has_a_rule_and_no_set_at_all_opens_one():
    nobody = Person()
    for name, body in REQUESTS:
        found = access.needed(name, body)
        assert found is not None, (name, body)
        if found not in ("open", "self"):
            assert not access.holds(nobody, found), (name, body)


@pytest.mark.parametrize("ticks", SETS, ids=lambda s: "+".join(sorted(s)) or "none")
def test_a_set_allows_exactly_what_names_it_and_a_tick_takes_nothing(ticks):
    have = allowed(Person(ticks))
    for i, (name, body) in enumerate(REQUESTS):
        found = access.needed(name, body)
        if found == "open":
            want = True
        elif found == "self":
            want = True
        else:
            want = any(wanted <= ticks for wanted in found)
        assert (i in have) is want, (name, body)
    for more in access.PERMISSIONS:
        assert have <= allowed(Person(access.closed({*ticks, more})))
    # What only an administrator does, no set of ticks reaches.
    for i in have:
        found = access.needed(*REQUESTS[i])
        assert isinstance(found, str) or found != (frozenset([access.ADMIN]),)


def test_every_tick_opens_something_and_the_administrator_everything():
    for tick in access.PERMISSIONS:
        beneath = access.closed(access.NEEDS.get(tick, ()))
        assert allowed(Person(access.closed({tick}))) - allowed(Person(beneath)), tick
    everything = Person(frozenset(access.PERMISSIONS), admin=True)
    assert allowed(everything) == set(range(len(REQUESTS)))


@pytest.mark.parametrize(
    "operation, body",
    [
        ("nothing", {}),
        ("", {}),
        ("run/", {}),
        ("RUN", {}),
        ("flow?x=1", {}),
        ("draft_other", {}),
        ("care_other", {}),
        ("changes_", {}),
        ("python", {}),
        ("python", {"op": "other"}),
        ("python", {"op": ["try"]}),
        ("connections", {"action": "other"}),
        ("connections", {"action": None}),
    ],
)
def test_what_has_no_rule_is_refused(operation, body):
    everything = Person(frozenset(access.PERMISSIONS), admin=True)
    assert access.needed(operation, body) is None
    assert not access.holds(everything, access.needed(operation, body))


def test_a_password_to_change_and_no_person_open_nothing():
    everything = frozenset(access.PERMISSIONS)
    for person in (None, Person(everything, admin=True, must_change=True)):
        for name, body in REQUESTS:
            found = access.needed(name, body)
            if not isinstance(found, str):
                assert not access.holds(person, found)


def test_the_roles_are_closed_and_nested():
    viewer, editor, admin = (access.ROLES[n] for n in ("viewer", "editor", "admin"))
    assert all(access.closed(r) == r for r in (viewer, editor, admin))
    assert viewer < editor < admin == frozenset(access.PERMISSIONS)
    assert "python.write" not in editor and "audit.view" not in editor


def served():
    """The names which the server's own code answers to."""
    found = set()
    source = (PACKAGE / "server.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Compare) and isinstance(node.left, (ast.Name, ast.Attribute)):
            left = getattr(node.left, "id", getattr(node.left, "attr", None))
            if left not in ("action", "route", "path"):
                continue
            for side in node.comparators:
                for item in ast.walk(side):
                    if isinstance(item, ast.Constant) and isinstance(item.value, str):
                        found.add(item.value.lstrip("/"))
    from icebrewer import ai_job, history_api, night_server, range_server, schedule_api

    for module in (ai_job, night_server, range_server, schedule_api):
        found.update(r.lstrip("/") for r in module.ROUTES)
    found.update("changes_" + name for name in history_api.ACTIONS)
    for module, prefix in (("drafts", "draft_"), ("care_api", "care_"), ("table_view", "table_")):
        text = (PACKAGE / f"{module}.py").read_text(encoding="utf-8")
        found.update(re.findall(rf'action == "({prefix}\w+)"', text))
    # Beginnings which the server asks about, and the pages.
    return {
        n
        for n in found
        if n and not n.endswith("_") and "." not in n
    } - {"connections_", "healthz"} - {page.lstrip("/") for page in access.PAGES}


def test_every_address_which_is_served_has_a_rule():
    missing = served() - set(access.OPERATIONS)
    assert not missing
