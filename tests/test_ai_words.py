# ruff: noqa: F811  (the fixtures of test_ai_job)
"""What a question says is what its chosen answer does, and nothing is claimed
or chosen which is not known."""

from test_ai_job import (  # noqa: F401
    JOB, block, call, fake, finish, job_body, shop, whole,
)

PAID = "paid: {from: orders, filter: \"status = 'paid'\"}"
DAILY = "daily: {from: paid, group_by: order_date, metrics: {sales: SUM(amount)}}"


def question(found, kind):
    (asked,) = [q for q in found["draft"]["questions"] if q["id"].startswith(kind)]
    return asked


def change(shop, fake, request_, *steps, **more):
    fake.say(whole(*steps, **more))
    found = finish(shop, job_body(shop, "change_job", request_))
    assert found["state"] == "ready", found
    return found


def test_the_sentence_of_a_held_table_is_that_of_the_chosen_answer(shop, fake):
    fake.say(block("serve:\n  sales.by_day: {from: daily, mode: append}\n"))
    found = finish(shop, job_body(shop, "change_step", "Save into sales.by_day", step="publish"))
    asked = question(found, "held:table:")
    assert asked["selected"] == "new" and "sales.by_day" in asked["text"]
    assert "keeps its name" not in asked["text"]
    old = call(shop, "choose", dict(id=found["id"], question=asked["id"], choice="old"))
    assert "keeps its name" in question(old, "held:table:")["text"]


def test_every_value_asked_for_is_not_asked_about(shop, fake):
    found = change(
        shop, fake, "Group by status instead, with every status",
        "daily: {from: orders, group_by: status, metrics: {sales: SUM(amount)}}",
    )
    assert not [q for q in found["draft"]["questions"] if q["id"].startswith("keep:")]
    assert any("Every value was asked for" in n for n in found["draft"]["notes"])


def test_a_filter_is_not_asked_of_what_the_job_already_says(shop, fake):
    found = change(
        shop, fake, "Only 50 and above",
        "paid: {from: orders, filter: \"status = 'paid' AND amount >= 50\"}", DAILY,
    )
    assert not [q for q in found["draft"]["questions"] if q["id"].startswith("filter:")]


def test_nobody_is_told_that_they_did_not_ask(shop, fake):
    found = change(shop, fake, "Twice", "daily: {from: orders, group_by: order_date, metrics: {sales: SUM(amount)}}")
    text = question(found, "keep:")["text"]
    assert "asked" not in text and "status = 'paid'" in text


def test_the_step_is_offered_to_be_opened_only_where_that_repairs(shop, fake):
    fake.say("no job at all")
    found = finish(shop, job_body(shop, "change_job", "Group the rows by their status"))
    assert found["state"] == "refused", found
    assert "open" not in [a["kind"] for a in found["why"]["actions"]]

