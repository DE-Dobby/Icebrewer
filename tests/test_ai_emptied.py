# ruff: noqa: F811  (fixtures of test_ai_job)
"""A column of a stored table which the draft would leave without values."""

import pytest
from test_ai_job import block, call, fake, finish, graph_of_job, shop  # noqa

from icebrewer import pipeline, preview
from test_ai_guard import run

JOB = (
    "name: daily\ncollect:\n  orders: orders.csv\ntransform:\n"
    '  kept: {from: orders, sql: "SELECT order_id, amount FROM orders"}\n'
    "serve:\n  s.out: {from: kept, mode: overwrite}\n"
)


def stored(root, table="s.out"):
    return preview.readonly(root).load_table(table).scan().to_arrow().to_pylist()


def saved(root, done):
    text = pipeline.render(JOB, {
        k: {n: v for n, v in s.items() if n not in ("x", "y")}
        for k, s in done["steps"].items()
    }, pipeline.KEEP)
    (root / "daily.yaml").write_text(text)
    return text


@pytest.fixture
def filled(shop, fake):
    (shop / "orders.csv").write_text("order_id,amount\n1,100\n2,200\n3,\n")
    (shop / "daily.yaml").write_text(JOB)
    run(shop, "daily.yaml")
    return shop


@pytest.mark.parametrize("query", [
    "SELECT order_id FROM orders",
    "SELECT order_id, CAST(NULL AS BIGINT) AS amount FROM orders",
])
@pytest.mark.parametrize("choice", [None, "replace", "new"])
def test_stored_values_are_not_emptied_unasked(filled, fake, query, choice):
    fake.say(block(f'transform:\n  kept: {{from: orders, sql: "{query}"}}\n'))
    found = finish(filled, dict(
        mode="change_step", request="Without the amount", step="kept",
        job=dict(filename="daily.yaml"), steps=graph_of_job(JOB),
    ))
    assert found["state"] == "ready", found
    draft = found["draft"]
    # What is chosen beforehand runs and leaves the stored values alone.
    (asked,) = [q for q in draft["questions"] if q["id"] == "where:publish"]
    assert not [q for q in draft["questions"] if q["id"].startswith("emptied:")]
    assert asked["selected"] == "new" and "3" in asked["note"] and "amount" in asked["note"]
    assert draft["careful"]
    if choice:
        draft = call(filled, "choose", dict(
            id=found["id"], question=asked["id"], choice=choice
        ))["draft"]
        note = [n for n in draft["notes"] if "would be emptied" in n]
        assert not note, note
    before = stored(filled)
    done = call(filled, "apply", dict(id=found["id"], steps=graph_of_job(JOB)))
    saved(filled, done)
    run(filled, "daily.yaml")
    if choice == "replace":
        assert all(r["amount"] is None for r in stored(filled))
    else:
        assert stored(filled) == before
        assert len(stored(filled, "s.out_2")) == 3
