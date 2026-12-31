# ruff: noqa: F811  (fixtures of test_ai_job)
"""Forms in which models write what is beyond doubt, a change which adds a table
in place of changing its own, and suggestions which leave two files apart."""

import pytest
from test_ai_job import block, call, fake, finish, graph_of_job, job_body, shop  # noqa

SERVE = "serve:\n  s.t: {from: j, mode: overwrite}\n"


def created(shop, fake, step):
    fake.say(block("name: x\n", f"transform:\n  j: {step}\n", SERVE))
    return finish(shop, dict(
        mode="create", request="join them",
        sources=[dict(kind="file", path=p) for p in ("orders.csv", "customers.csv")],
        job=dict(filename="daily.yaml", fresh=True),
    ))


@pytest.mark.parametrize("step", [
    "{from: [orders, customers], join: [orders, customers], how: inner, by: customer_id, take: [name]}",
    "{from: [orders, customers], how: inner, take: [name], by: customer_id}",
    # A key and a column of the left are there once.
    "{join: [orders, customers], by: customer_id, take: [customer_id, amount, name]}",
])
def test_a_join_written_another_way(shop, fake, step):
    found = created(shop, fake, step)
    assert found["state"] == "ready", found
    join = found["draft"]["steps"]["j"]
    assert (join["type"], join["inputs"], join["take"]) == ("join", ["orders", "customers"], ["name"])


def test_two_lists_which_differ_are_refused(shop, fake):
    found = created(
        shop, fake,
        "{from: [customers, orders], join: [orders, customers], by: customer_id}",
    )
    assert found["state"] == "refused", found


BESIDE = block(
    "transform:\n",
    "  paid: {from: orders, filter: \"status = 'paid'\"}\n",
    "  daily:\n    from: paid\n    group_by: order_date\n",
    "    metrics: {sales: SUM(amount)}\n",
    "  by_status:\n    from: orders\n    group_by: status\n",
    "    metrics: {sales: SUM(amount)}\n",
    "serve:\n  sales.daily: {from: daily, mode: overwrite}\n",
    "  sales.by_status: {from: by_status, mode: overwrite}\n",
)


def test_a_table_added_beside_the_job_is_corrected_once_and_then_asked(shop, fake):
    fake.say(BESIDE, BESIDE)
    found = finish(shop, job_body(shop, "change_job", "By status instead of date"))
    assert found["state"] == "ready" and len(fake.seen) == 2, found
    draft = found["draft"]
    (asked,) = [q for q in draft["questions"] if q["id"].startswith("beside:")]
    draft = call(shop, "choose", dict(id=found["id"], question=asked["id"], choice="change"))
    assert draft["state"] == "ready", draft
    steps = draft["draft"]["steps"]
    tables = [s["table"] for s in steps.values() if s["type"] == "load"]
    assert tables == ["sales.daily"] and "daily" not in steps and "by_status" in steps


def test_a_table_which_was_asked_for_is_not_questioned(shop, fake):
    fake.say(BESIDE)
    found = finish(shop, job_body(shop, "change_job", "Add a new table by status"))
    assert found["state"] == "ready" and len(fake.seen) == 1, found
    assert not [q for q in found["draft"]["questions"] if q["id"].startswith("beside:")]


def card(name, source, column):
    return block(
        f"# about: {name}\nname: {name}\n",
        f"transform:\n  x_{name}: {{from: {source}, group_by: {column}, metrics: {{n: COUNT(*)}}}}\n",
        f"serve:\n  s.{name}: {{from: x_{name}, mode: overwrite}}\n",
    )


def test_suggestions_which_leave_two_files_apart_ask_for_one_with_both(shop, fake):
    apart = "\n".join([
        card("a", "orders", "status"), card("b", "orders", "order_date"),
        card("c", "customers", "city"),
    ])
    both = block(
        "# about: both\nname: both\ntransform:\n",
        "  j: {join: [orders, customers], by: customer_id, take: [city]}\n",
        "serve:\n  s.both: {from: j, mode: overwrite}\n",
    )
    fake.say(apart, both)
    found = finish(shop, dict(
        mode="suggest", request="",
        sources=[dict(kind="file", path=p) for p in ("orders.csv", "customers.csv")],
        job=dict(filename="daily.yaml", fresh=True),
    ))
    assert found["state"] == "ready" and len(fake.seen) == 2, found
    assert [c.get("title") or c.get("name") for c in found["suggestions"]] == ["a", "b", "both"], found
