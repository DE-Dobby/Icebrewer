# ruff: noqa: F811  (fixtures of test_ai_job)
"""What a draft takes away or loosens unasked is asked by its effect, whatever
made the draft, and a repair which would change stored values is not applied and
run by one press."""

import pytest
from test_ai_job import block, call, fake, finish, graph_of_job, shop  # noqa

from icebrewer import ai_removed
from test_ai_guard import run

ORDERS = "order_id,day,status,amount\n1,d1,paid,100\n2,d1,refunded,40\n3,d2,paid,100\n"
JOB = (
    "name: daily\ncollect:\n  orders: orders.csv\ntransform:\n"
    "  paid: {from: orders, filter: \"status = 'paid'\"}\n"
    "  daily: {from: paid, group_by: day, metrics: {total: SUM(amount)}}\n"
    "serve:\n  sales.daily: {from: daily, mode: overwrite}\n"
)
DROPPED = block(
    "transform:\n  daily: {from: orders, group_by: day, metrics: {total: SUM(amount)}}\n",
    "serve:\n  sales.daily: {from: daily, mode: overwrite}\n",
)


@pytest.mark.parametrize("old, new, same", [
    ("status = 'paid'", "status = 'paid' AND amount > 1", True),
    ("a = 1 AND b = 2", "b = 2 and a = 1 and c = 3", True),
    ("status = 'paid'", "status = 'paid' OR status = 'new'", False),
    ("status = 'paid'", "status = 'paid' AND x OR y", False),
    ("amount > 100", "amount > 10", False),
])
def test_which_condition_is_plainly_narrower(old, new, same):
    assert ai_removed.narrower(old, new) is same


@pytest.fixture
def ran(shop):
    (shop / "orders.csv").write_text(ORDERS)
    (shop / "daily.yaml").write_text(JOB)
    run(shop, "daily.yaml")
    return shop


def repair(root):
    return dict(
        mode="repair", request="", job=dict(filename="daily.yaml"),
        steps=graph_of_job(JOB),
    )


def test_a_repair_of_the_model_which_drops_a_filter(ran, fake):
    (ran / "orders.csv").write_text(
        "order_id,day,amount\n1,d1,100\n2,d1,40\n3,d2,100\n"
    )
    fake.say(DROPPED)
    found = finish(ran, repair(ran))
    assert found["state"] == "ready", found
    draft = found["draft"]
    (kept,) = [q for q in draft["questions"] if q["id"] == "keep:paid"]
    assert kept["selected"] == "keep" and "status" in kept["note"]
    assert not draft["rerun"] and draft["careful"], draft
    done = call(ran, "apply", dict(id=found["id"], steps=graph_of_job(JOB)))
    assert done["steps"]["paid"]["condition"] == "status = 'paid'"


@pytest.mark.parametrize("condition", [
    "status <> 'x'", "status = 'paid' OR status = 'refunded'",
])
def test_a_loosened_filter_of_a_change_is_asked_with_numbers(ran, fake, condition):
    fake.say(block(f'transform:\n  paid: {{from: orders, filter: "{condition}"}}\n'))
    step = dict(
        mode="change_step", request="Tidy it up", step="paid",
        job=dict(filename="daily.yaml"), steps=graph_of_job(JOB),
    )
    found = finish(ran, step)
    assert found["state"] == "ready", found
    (kept,) = [q for q in found["draft"]["questions"] if q["id"] == "keep:paid"]
    # Changed, not missing: both are said, neither is chosen, and none by apply.
    assert kept["selected"] is None and found["draft"]["careful"], kept
    assert found["draft"]["steps"]["paid"]["condition"] == condition
    body = dict(id=found["id"], steps=graph_of_job(JOB))
    assert call(ran, "apply", body)["state"] == "refused"
    old = call(ran, "choose", dict(id=found["id"], question="keep:paid", choice="keep"))
    assert old["draft"]["steps"]["paid"]["condition"] == "status = 'paid'"
    assert call(ran, "apply", body)["steps"]["paid"]["condition"] == "status = 'paid'"


def test_values_which_would_change_are_not_run_by_one_press(ran, fake):
    (ran / "orders.csv").write_text(ORDERS.replace("amount", "price").replace("100", "70"))
    fake.say(block(
        "transform:\n  paid: {from: orders, filter: \"status = 'paid'\"}\n",
        "  daily: {from: paid, group_by: day, metrics: {total: SUM(price)}}\n",
        "serve:\n  sales.daily: {from: daily, mode: overwrite}\n",
    ))
    found = finish(ran, repair(ran))
    assert found["state"] == "ready", found
    (asked,) = [q for q in found["draft"]["questions"] if q["id"] == "differs"]
    assert asked["selected"] == "no" and not found["draft"]["rerun"]
    draft = call(ran, "choose", dict(id=found["id"], question="differs", choice="yes"))["draft"]
    # A column taken in place of a lost one is a guess: the run is the person's.
    assert not draft["rerun"]


def test_a_repair_with_a_guessed_column_is_never_one_press(ran, fake):
    (ran / "orders.csv").write_text(ORDERS.replace("amount", "price"))
    fake.say(block(
        "transform:\n  paid: {from: orders, filter: \"status = 'paid'\"}\n",
        "  daily: {from: paid, group_by: day, metrics: {total: SUM(price)}}\n",
        "serve:\n  sales.daily: {from: daily, mode: overwrite}\n",
    ))
    found = finish(ran, repair(ran))
    assert found["state"] == "ready", found
    assert not found["draft"]["rerun"] and found["receipt"]["guessed"] == ["price"]


@pytest.mark.parametrize("old, new, columns, same", [
    ("status = 'paid'", "state = 'paid'", {"state", "amount"}, True),
    ("status = 'paid'", "state = 'new'", {"state"}, False),
    # The old name is still there: another column, not a new name.
    ("status = 'paid'", "region = 'paid'", {"status", "region"}, False),
])
def test_a_renamed_column_is_no_looser_condition(old, new, columns, same):
    assert ai_removed.renamed(old, new, columns) is same


def test_a_filter_a_query_decides_itself_has_moved(ran, fake):
    fake.say(block(
        "transform:\n  daily: {from: orders, sql: \"SELECT day, SUM(CASE WHEN status = 'paid' "
        "THEN amount ELSE -amount END) AS total FROM orders GROUP BY day\"}\n",
        "serve:\n  sales.daily: {from: daily, mode: overwrite}\n",
    ))
    found = finish(ran, dict(
        mode="change_job", request="Take refunds off", job=dict(filename="daily.yaml"),
        steps=graph_of_job(JOB),
    ))
    assert found["state"] == "ready", found
    assert not [q for q in found["draft"]["questions"] if q["id"].startswith("keep:")]
