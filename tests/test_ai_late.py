# ruff: noqa: F811  (fixtures of test_ai_job)
"""A draft which was not calculated: said, asked before Apply, and said on the
job until a run has succeeded."""

import pytest
from test_ai_job import block, call, fake, finish, shop  # noqa

from icebrewer import ai_bounded, ai_late
from test_ai_guard import run

BIG = "order_id,amount\n" + "".join(f"{i},{i % 9}\n" for i in range(3000))
CROSS = (
    "SELECT a.order_id % 10 AS k, SUM(b.amount + c.amount) AS total"
    " FROM orders a, orders b, orders c GROUP BY 1"
)


def reply(sql):
    return block(
        "name: daily\n", "collect:\n  orders: orders.csv\n",
        f'transform:\n  t: {{from: orders, sql: "{sql}"}}\n',
        "serve:\n  sales.totals: {from: t, mode: overwrite}\n",
    )


def body():
    return dict(
        mode="create", request="totals by group",
        sources=[dict(kind="file", path="orders.csv")],
        job=dict(filename="daily.yaml", fresh=True),
    )


@pytest.mark.parametrize("sql, rows", [
    (CROSS, "27,000,000,000"),
    ("SELECT a.amount FROM orders a, orders b WHERE a.order_id = b.order_id", None),
    ("SELECT SUM(amount) AS total FROM orders", None),
])
def test_a_join_with_no_condition_is_known(sql, rows):
    import pyarrow as pa

    table = pa.table({"order_id": range(3000), "amount": range(3000)})
    graph = {
        "orders": dict(type="file", path="orders.csv"),
        "t": dict(type="sql", query=sql, inputs=["orders"]),
    }
    found = ai_late.endless(graph, {"orders": table})
    assert [f"{n:,}" for _, n in found] == ([rows] if rows else [])


def test_a_draft_which_was_not_calculated_is_said_until_a_run_succeeds(
    shop, fake, monkeypatch
):
    (shop / "orders.csv").write_text(BIG)
    # The start of the process and the reading are in it, a few seconds each on a
    # busy machine; the query itself would take hours.
    monkeypatch.setattr(ai_bounded, "SECONDS", 15)
    fake.say(reply(CROSS))
    found = finish(shop, body())
    assert found["state"] == "ready", found
    draft = found["draft"]
    assert draft["not_calculated"] and draft["careful"]
    assert any("27,000,000,000" in note for note in draft["notes"]), draft["notes"]
    job = dict(filename="daily.yaml", fresh=True)
    assert not call(shop, "unproven", dict(job=job))["unproven"]
    done = call(shop, "apply", dict(id=found["id"], job=job))
    assert done["state"] == "applied"
    assert call(shop, "unproven", dict(job=job))["unproven"]
    # Another, ordinary run of the file: the note goes.
    (shop / "daily.yaml").write_text(
        "name: daily\ncollect:\n  orders: orders.csv\nserve:\n  s.out: {from: orders, mode: overwrite}\n"
    )
    run(shop, "daily.yaml")
    saved = dict(filename="daily.yaml")
    assert not call(shop, "unproven", dict(job=saved))["unproven"]
