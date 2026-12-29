"""What the editor sends for every example job when one step is renamed: the
body of the draft request and of the save request. The files in tests/golden
were written by the pages of 0.2.0, and pages built another way have to send
the same. To write them anew, set ICEBREWER_GOLDEN=update and say why.
"""

import json
import os
import re
import shutil
from pathlib import Path

import pytest

from icebrewer import jobs, start
from editor_core import browser, editor, saved  # noqa: F401  (browser is a fixture)

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden"
JOBS = ["orders", "daily", "raw", "summaries", "start/job"]
# New on every run.
CHANGING = {"revision", "token", "id", "run_id"}


def same_every_time(value):
    if isinstance(value, dict):
        return {
            key: "…" if key in CHANGING else same_every_time(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [same_every_time(item) for item in value]
    return value


def project(root, job, monkeypatch):
    """An example job as the file of a project which can run it."""
    if job == "start/job":
        # The job of a new project is made from a template, in a language.
        start.create(root, "en")
        shutil.copyfile(root / start.JOB, root / "orders.yaml")
        return
    shutil.copytree(ROOT / "examples", root, dirs_exist_ok=True)
    if job == "summaries":
        # It reads the tables which the raw job loads.
        monkeypatch.setenv("ICEBREWER_CATALOG", "local")
        jobs.apply(root, root / "raw.yaml")
        jobs.run(root, "raw")
    if job != "orders":
        shutil.copyfile(root / f"{job}.yaml", root / "orders.yaml")


@pytest.mark.parametrize("job", JOBS)
def test_the_requests_of_an_example_job(tmp_path, browser, monkeypatch, job):  # noqa: F811
    project(tmp_path, job, monkeypatch)
    with editor(tmp_path, browser, "en") as page:
        first = page.locator("#cv .n").first
        first.click()
        with page.expect_request("**/draft_put") as draft:
            page.fill("#nm", "Golden")
        with page.expect_response("**/save") as save:
            page.click("#save")
        assert save.value.ok, save.value.text()
        saved(page)
    # Since 0.4.0 both requests also say which browser and tab sent them, so
    # that another page can be told who changed the job. It is no part of the
    # job: it is checked here, and the rest is still what 0.2.0 sent.
    bodies = draft.value.post_data_json, save.value.request.post_data_json
    client = bodies[1]["client"]
    assert re.fullmatch(r"[0-9a-f-]{36}/[0-9a-f-]{36}", client)
    assert bodies[0]["state"]["client"] == client
    assert client not in (tmp_path / "orders.yaml").read_text()
    sent = {
        "draft_put": same_every_time(bodies[0]),
        "save": same_every_time(bodies[1]),
    }
    del sent["draft_put"]["state"]["client"], sent["save"]["client"]
    # A draft also says where the cards stood in the file which the page opened,
    # so that a move made only by a new registration asks nothing.
    cards = sent["draft_put"]["state"].pop("cards")
    assert set(cards) == set(sent["draft_put"]["state"]["steps"])
    assert all(len(place) == 2 for place in cards.values())
    # The order of the steps is the order of the YAML file.
    order = {
        "draft_put": list(sent["draft_put"]["state"]["steps"]),
        "save": list(sent["save"]["steps"]),
    }
    kept = GOLDEN / f"{job.replace('/', '-')}.json"
    if os.environ.get("ICEBREWER_GOLDEN") == "update":
        GOLDEN.mkdir(exist_ok=True)
        kept.write_text(
            json.dumps(dict(order=order, sent=sent), indent=1, sort_keys=True,
                       ensure_ascii=False) + "\n"
        )
    expected = json.loads(kept.read_text())
    assert order == expected["order"]
    assert sent == expected["sent"]
