# ruff: noqa: F811  (the fixtures of test_ai_job)
"""A change which makes the rows of a table another thing asks once where the
result goes, and what is chosen beforehand runs and keeps what is stored."""

import pytest
from test_ai_job import (  # noqa: F401
    JOB, call, fake, finish, job_body, run_job, shop, whole,
)

from icebrewer import pipeline, preview

PAID = "paid: {from: orders, filter: \"status = 'paid'\"}"
MONTHLY = (
    "monthly: {from: paid, group_by: {month: \"date_trunc('month', CAST(order_date AS DATE))\"}, "
    "metrics: {sales: SUM(amount)}}"
)
CITY = [
    PAID, "latest: {from: customers, dedupe: customer_id}",
    "joined: {join: [paid, latest], by: customer_id, take: [city]}",
    "daily: {from: joined, group_by: city, metrics: {sales: SUM(amount)}}",
]


def stored(shop, table):
    return preview.readonly(shop).load_table(table).scan().to_arrow().to_pylist()


def ran(shop, monkeypatch, request_, **more):
    """The job run once, then the draft of the request."""
    (shop / "daily.yaml").write_text(JOB)
    run_job(shop, monkeypatch)
    before = stored(shop, "sales.daily")
    body = job_body(shop, "change_job", request_, **more)
    found = finish(shop, body)
    assert found["state"] == "ready", found
    return before, body, found


def applied(shop, monkeypatch, body, found):
    done = call(shop, "apply", dict(id=found["id"], steps=body["steps"], job=body["job"]))
    assert done["state"] == "applied", done
    (shop / "daily.yaml").write_text(pipeline.render(JOB, done["steps"]))
    run_job(shop, monkeypatch)


def where(found):
    ids = [q["id"] for q in found["draft"]["questions"]]
    (asked,) = [q for q in found["draft"]["questions"] if q["id"] == "where:publish"]
    assert not [i for i in ids if i.split(":")[-1] == "publish" and i != "where:publish"], ids
    return asked


def stopping(found):
    return [k for k, n in found["draft"]["nodes"].items() if n.get("state") in ("error", "check_failed")]


@pytest.mark.parametrize("table", ["sales.monthly", "sales.daily"])
def test_another_grouping_goes_to_a_new_table_and_runs(shop, fake, monkeypatch, table):
    fake.say(whole(PAID, MONTHLY, serve="{from: monthly, mode: overwrite}", table=table))
    before, body, found = ran(shop, monkeypatch, "월별로 바꿔줘")
    if table == "sales.daily":
        asked = where(found)
        assert asked["selected"] == "new" and [o["id"] for o in asked["options"]] == ["new"]
    else:  # The reply left the job's table out: it stays, and where is asked.
        (asked,) = [q for q in found["draft"]["questions"] if q["id"] == "left:publish"]
        assert asked["selected"] == "add" and [o["id"] for o in asked["options"]] == ["add", "drop"]
    assert not stopping(found)
    name = found["draft"]["targets"][0]["table"]
    assert name != "sales.daily" or table != "sales.daily"
    name = next(t["table"] for t in found["draft"]["targets"] if t["table"] != "sales.daily")
    applied(shop, monkeypatch, body, found)
    by_day = lambda rows: sorted(rows, key=lambda row: row["order_date"])
    assert by_day(stored(shop, "sales.daily")) == by_day(before)
    assert stored(shop, name)


def test_a_change_of_the_table_which_runs_is_offered_and_taken(shop, fake, monkeypatch):
    fake.say(whole("daily: {from: paid, metrics: {sales: SUM(amount)}}", PAID,
                   serve="{from: daily, mode: overwrite}"))
    before, body, found = ran(shop, monkeypatch, "다 더한 값 하나만")
    asked = where(found)
    assert asked["selected"] == "new" and [o["id"] for o in asked["options"]] == ["new", "replace"]
    chosen = call(shop, "choose", dict(id=found["id"], question="where:publish", choice="replace"))
    assert chosen["draft"]["targets"][0]["table"] == "sales.daily" and not stopping(chosen)
    applied(shop, monkeypatch, body, chosen)
    (row,) = stored(shop, "sales.daily")
    assert row["order_date"] is None and row["sales"]


def test_a_new_source_and_another_grouping_leave_the_table(shop, fake, monkeypatch):
    fake.say(whole(*CITY, serve="{from: daily, mode: overwrite}"))
    before, body, found = ran(
        shop, monkeypatch, "도시별로 보고 싶어",
        sources=[dict(kind="file", path="customers.csv")],
    )
    assert where(found)["selected"] == "new" and not stopping(found)
    applied(shop, monkeypatch, body, found)
    assert stored(shop, "sales.daily") == before


def test_a_table_named_in_the_request_is_the_one_changed(shop, fake, monkeypatch):
    fake.say(whole("daily: {from: paid, metrics: {sales: SUM(amount)}}", PAID,
                   serve="{from: daily, mode: overwrite}"))
    _, _, found = ran(shop, monkeypatch, "sales.daily 를 다 더한 값 하나로 바꿔")
    assert where(found)["selected"] == "replace"


def test_the_preview_keeps_the_order_which_the_last_step_asked_for(shop, fake):
    fake.say(whole(PAID, "daily: {from: paid, sql: 'SELECT order_id, amount FROM paid "
                   "ORDER BY order_id LIMIT 3'}", serve="{from: daily, mode: overwrite}"))
    found = finish(shop, job_body(shop, "change_job", "The first three"))
    sample = found["draft"]["targets"][0]["sample"]
    assert [int(row[0]) for row in sample] == [1, 3, 5]
