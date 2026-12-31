"""The pages ask the list as the server does: web/src/core/can.ts beside access.py."""

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from icebrewer import access

JOB_AI = True  # With the tick and the requests of the job AI.

WEB = Path(__file__).resolve().parents[1] / "web"
ASK = """
import { can } from "./src/core/can.ts";
const { people, asked } = JSON.parse(await new Response(process.stdin).text());
const said = people.map((person) => {
  globalThis.document = { getElementById: () => ({ textContent: JSON.stringify(person) }) };
  return asked.map(([operation, body]) => can(operation, body));
});
process.stdout.write(JSON.stringify(said));
"""


def bodies(rule):
    """Bodies which reach every branch of a rule."""
    found = [{}, {"job": "a"}, {"job": 1}, {"filename": "a"}, {"registered": True}]
    found.append({"registered": True, "filename": "a"})
    if isinstance(rule, dict) and "if" in rule:
        found.append({rule["if"]: "x"})
    if isinstance(rule, dict) and "by" in rule:
        found += [{rule["by"]: value} for value in [*rule["cases"], "unknown"]]
    return found


@pytest.mark.skipif(
    not shutil.which("node") or not (WEB / "node_modules").exists(),
    reason="needs node and the packages of web/",
)
def test_the_page_and_the_server_refuse_the_same():
    ticks = [access.closed([name]) for name in access.PERMISSIONS]
    people = [
        # The rules come to a page with the person.
        {"permissions": sorted(found), "admin": admin, "rules": access.RULES}
        for found, admin in [
            (frozenset(), False),
            *((found, False) for found in ticks),
            *((access.ROLES[name], name == "admin") for name in access.ROLES),
        ]
    ]
    asked = [
        [name, body]
        for name, rule in access.OPERATIONS.items()
        for body in bodies(rule)
    ]
    said = subprocess.run(
        ["node", "--input-type=module", "-e", ASK],
        cwd=WEB,
        input=json.dumps({"people": people, "asked": asked}),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    for person, answers in zip(people, json.loads(said), strict=True):
        who = SimpleNamespace(**person, must_change=False)
        for (name, body), answer in zip(asked, answers, strict=True):
            server = access.holds(who, access.needed(name, body))
            # A page asks about "start" without a body for a registered job.
            assert answer == server, (name, body, person)
