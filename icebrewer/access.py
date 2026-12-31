"""Who may ask the server for what.

``permissions.json`` is the one list of it: the server reads it here and the
pages import it. A request which has no rule there is refused.
"""

import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from . import job_ai

_DATA = json.loads(
    Path(__file__).with_name("permissions.json").read_text(encoding="utf-8")
)
PERMISSIONS = tuple(p["name"] for p in _DATA["permissions"])
NEEDS = {name: tuple(needed) for name, needed in _DATA["needs"].items()}
ROLES = {name: frozenset(ticks) for name, ticks in _DATA["roles"].items()}
OPERATIONS = _DATA["operations"]
PAGES = _DATA["pages"]
RECORD = _DATA["record"]
# What a signed-in page needs to show only what its person may do.
RULES = {key: _DATA[key] for key in ("needs", "operations", "pages")}
# Not a tick: what only the role "admin" has. Whoever may change how people sign
# in could make themselves anything.
ADMIN = "admin"

_person = ContextVar("icebrewer_person", default=None)


# Without the job AI its tick is nowhere, and what else it guards, the answers of
# a search, asks for the change of jobs, which everybody who had the tick has.
_AI_TICK = "ai.use"


def permissions():
    """The ticks which there are now."""
    return tuple(p for p in PERMISSIONS if job_ai.on() or p != _AI_TICK)


def roles():
    there = frozenset(permissions())
    return {name: ticks & there for name, ticks in ROLES.items()}


def _rule(operation):
    if job_ai.withheld(operation):
        return None
    rule = OPERATIONS.get(operation)
    return ["jobs.edit"] if not job_ai.on() and rule == [_AI_TICK] else rule


def rules():
    """``RULES`` as they apply now."""
    if job_ai.on():
        return RULES
    return dict(
        RULES,
        needs={name: needed for name, needed in NEEDS.items() if name != _AI_TICK},
        operations={
            name: _rule(name) for name in OPERATIONS if _rule(name) is not None
        },
    )


def closed(ticks):
    """``ticks`` with everything they need switched on. Unknown names are left out."""
    there = permissions()
    found, wanted = set(), [t for t in ticks if t in there]
    while wanted:
        name = wanted.pop()
        if name not in found:
            found.add(name)
            wanted += NEEDS.get(name, ())
    return frozenset(found)


def _alternatives(rule, body):
    """The sets of permissions of which one is needed, or None for no rule."""
    if isinstance(rule, list):
        return (frozenset(rule),)
    if "any" in rule:
        return tuple(frozenset([name]) for name in rule["any"])
    if "if" in rule:
        return _alternatives(rule["then" if rule["if"] in body else "else"], body)
    if "by" in rule:
        value = body.get(rule["by"], rule.get("default"))
        case = rule["cases"].get(value) if isinstance(value, str) else None
        return None if case is None else _alternatives(case, body)
    special = rule.get("special")
    # A time makes a job run; the entry of table care removes old snapshots.
    if special == "schedule_save":
        changes = body.get("changes")
        changes = changes if isinstance(changes, dict) else {}
        # A time zone may come along: the write refuses one which moves a job.
        care_only = set(changes) == {"maintain"} and "text" not in body
        wanted = {"jobs.edit"} if care_only else {"jobs.edit", "jobs.run"}
        if "maintain" in changes:
            wanted.add("tables.maintain")
        return (frozenset(wanted),)
    # A file which is not registered yet becomes a job, which changes jobs.
    if special == "start":
        new = "filename" in body
    elif special == "range_start":
        new = not isinstance(body.get("job"), str)
    elif special == "append-risk":
        # Of the registered version nothing of the request is read or calculated.
        registered = body.get("registered") and "filename" not in body
        return (frozenset(["jobs.run" if registered else "jobs.edit"]),)
    else:
        return None
    return (frozenset(["jobs.run", "jobs.edit"] if new else ["jobs.run"]),)


def needed(operation, body):
    """What a request needs: "open", "self", the sets of permissions of which
    one is enough, or None where it has no rule and is refused."""
    rule = _rule(operation)
    if rule is None or rule in ("open", "self"):
        return rule
    return _alternatives(rule, body)


def holds(person, requirement):
    """Whether this person has what ``needed`` or a page asks for."""
    if requirement is None:
        return False
    if requirement in ("open", "self"):
        return requirement == "open" or person is not None
    if person is None or person.must_change:
        return False
    have = set(person.permissions) | ({ADMIN} if person.admin else set())
    return any(wanted <= have for wanted in requirement)


def page_needed(path):
    rule = PAGES.get(path)
    return None if rule is None else _alternatives(rule, {})


def recorded(operation, body):
    """``(action, kind)`` under which a request is kept in the record, or None."""
    rule = OPERATIONS.get(operation)
    if isinstance(rule, dict) and "if" in rule and rule["if"] not in body:
        return None
    action = operation
    if operation in ("connections", "python", "line"):
        field = "action" if operation == "connections" else "op"
        action = f"{operation}:{body.get(field)}"
    kind = RECORD.get(action) or RECORD.get(operation)
    return (action, kind) if kind else None


def person():
    """The signed-in person of this request or run, None without sign-in."""
    return _person.get()


def actor():
    found = _person.get()
    return found and found.name


@contextmanager
def acting(found):
    token = _person.set(found)
    try:
        yield
    finally:
        _person.reset(token)
