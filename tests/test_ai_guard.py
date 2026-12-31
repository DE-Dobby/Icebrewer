"""What a draft writes: a table which is not plainly the job's own, written as
before, is left alone until the person says otherwise, in every mode."""

# ruff: noqa: F811  (fixtures of test_ai_job)
import subprocess
import sys

import pytest

from icebrewer import ai_job, ai_privacy, pipeline, preview
from test_ai_job import block, call, fake, finish, graph_of_job, shop  # noqa

JOB = (
    "name: daily\ncollect:\n  orders: orders.csv\n"
    "serve:\n  shop.orders: {from: orders, mode: append}\n"
)
LEDGER = (
    "name: pub\ncollect:\n  ledger: ledger.csv\n"
    "serve:\n  finance.ledger: {from: ledger, mode: overwrite}\n"
)
REPOINT = block("serve:\n  finance.ledger: {from: orders, mode: overwrite}\n")


def run(root, job):
    code = "import sys; from icebrewer.cli import main; sys.argv[0] = 'icebrewer'; main()"
    done = subprocess.run(
        [sys.executable, "-B", "-c", code, "run", job],
        cwd=root, capture_output=True, text=True, timeout=120,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def ledger(root):
    return preview.readonly(root).load_table("finance.ledger").scan().to_arrow().to_pylist()


@pytest.fixture
def books(shop):
    (shop / "ledger.csv").write_text("order_id,amount\n1,100\n2,200\n3,300\n")
    (shop / "orders.csv").write_text("order_id,amount\n9,1\n")
    (shop / "pub.yaml").write_text(LEDGER)
    (shop / "daily.yaml").write_text(JOB)
    run(shop, "pub.yaml")
    return shop


def change(step, request):
    return dict(
        mode="change_step", request=request, step=step,
        job=dict(filename="daily.yaml"), steps=graph_of_job(JOB),
    )


def held(draft):
    return [q for q in draft["questions"] if q["id"].startswith("held:")]


def publish():
    return next(k for k, s in graph_of_job(JOB).items() if s["type"] == "load")


# The words of the request preselect nothing.
@pytest.mark.parametrize("request_", [
    "Sort the rows by amount",
    "Overwrite the table finance.ledger",
])
def test_a_change_of_a_card_cannot_repoint_its_table(books, fake, request_):
    fake.say(REPOINT)
    before = ledger(books)
    found = finish(books, change(publish(), request_))
    assert found["state"] == "ready", found
    draft = found["draft"]
    (question,) = held(draft)
    # Keeping the table would leave the job as it is: the person chooses, and
    # nothing can be applied before.
    assert question["selected"] is None and draft["careful"]
    assert "3" in str(question), question  # What would be lost, in rows.
    early = call(books, "apply", dict(id=found["id"], steps=graph_of_job(JOB)))
    assert early["state"] == "refused", early
    draft = call(books, "choose", dict(id=found["id"], question=question["id"], choice="old"))["draft"]
    step = draft["steps"][publish()]
    assert (step["table"], step["mode"]) == ("shop.orders", "append")
    done = call(books, "apply", dict(id=found["id"], steps=graph_of_job(JOB)))
    text = pipeline.render(JOB, {
        k: {n: v for n, v in s.items() if n not in ("x", "y")}
        for k, s in done["steps"].items()
    }, pipeline.KEEP)
    (books / "daily.yaml").write_text(text)
    run(books, "daily.yaml")
    assert ledger(books) == before


def test_the_person_may_still_choose_it(books, fake):
    fake.say(REPOINT)
    found = finish(books, change(publish(), "Write into finance.ledger"))
    (question,) = held(found["draft"])
    draft = call(books, "choose", dict(
        id=found["id"], question=question["id"], choice="new"
    ))["draft"]
    assert draft["steps"][publish()]["table"] == "finance.ledger"
    assert draft["careful"]


def test_a_new_job_does_not_take_a_table_which_is_there(books, fake):
    fake.say(block(
        "name: copy\n", "serve:\n  finance.ledger: {from: orders, mode: overwrite}\n"
    ))
    found = finish(books, dict(
        mode="create", request="Keep the orders in finance.ledger",
        sources=[dict(kind="file", path="orders.csv")],
        job=dict(filename="copy.yaml", fresh=True),
    ))
    assert found["state"] == "ready", found
    (question,) = held(found["draft"])
    assert question["selected"] == "old"
    assert found["draft"]["targets"][0]["table"] == "finance.ledger_2"


@pytest.mark.parametrize("extra", [
    "save_raw: finance.ledger, overwrite_raw: true",
    "save_raw: shop.raw",
    "only_new: true",
])
def test_a_reply_may_not_set_what_a_source_keeps(books, fake, extra):
    fake.say(block(f"collect:\n  orders: {{path: orders.csv, {extra}}}\n"))
    found = finish(books, change("orders", "Read the amount as a whole number"))
    assert found["state"] == "refused", found
    assert ledger(books)[0]["amount"] == 100
    assert not ai_job._jobs[found["id"]].draft


SECRET = "tok-abcdefgh12345678"


def filtered(request_, *reply):
    text = (
        "name: daily\ncollect:\n  orders: orders.csv\ntransform:\n"
        f"  kept: {{from: orders, filter: \"note <> '{SECRET}'\"}}\n"
        "serve:\n  shop.orders: {from: kept, mode: append}\n"
    )
    return text, dict(
        mode="change_job", request=request_, job=dict(filename="daily.yaml"),
        steps=graph_of_job(text),
    )


@pytest.mark.parametrize("filter_, state", [
    ('kept: {from: orders, filter: "note <> \'HIDDEN_1\' AND amount > 0"}', "ready"),
    ('kept: {from: orders, filter: "amount > 0"}\n'
     '  more: {from: kept, filter: "note <> \'HIDDEN_1\'"}', "refused"),
])
def test_a_hidden_text_goes_back_only_where_it_stood(
    books, fake, monkeypatch, filter_, state
):
    monkeypatch.setenv("SHOP_API_TOKEN", SECRET)
    (books / "orders.csv").write_text("order_id,amount,note\n9,1,x\n")
    text, body = filtered("Leave out rows without an amount")
    (books / "daily.yaml").write_text(text)
    load = "more" if "more:" in filter_ else "kept"
    fake.say(block(
        f"transform:\n  {filter_}\n",
        f"serve:\n  shop.orders: {{from: {load}, mode: append}}\n",
    ))
    found = finish(books, body)
    assert SECRET not in str(fake.seen)
    assert found["state"] == state, found


def test_a_short_secret_is_hidden_as_a_word(monkeypatch):
    monkeypatch.setenv("SHOP_PASSWORD", "pw5ch")
    hidden = ai_privacy.Hidden()
    assert hidden.hide("the pw5ch and pw5chx") == "the HIDDEN_1 and pw5chx"


@pytest.mark.parametrize("request_, mode, chosen", [
    ("Append the rows to finance.ledger", "append", "new"),
    ("Do not append to finance.ledger", "append", "old"),
    ("Append the rows to finance.ledger", "overwrite", "old"),
    ("Save to the table sales.other", "overwrite", "new"),
    ("Save it to finance.ledger", "overwrite", "old"),
])
def test_what_is_asked_beyond_doubt_is_chosen_and_still_shown(
    books, fake, request_, mode, chosen
):
    table = "sales.other" if "sales.other" in request_ else "finance.ledger"
    fake.say(block(f"serve:\n  {table}: {{from: orders, mode: {mode}}}\n"))
    found = finish(books, change(publish(), request_))
    assert found["state"] == "ready", found
    (question,) = held(found["draft"])
    # "old" would leave the job as it is here: then nothing is preselected, and
    # the draft shows what the AI wrote.
    assert question["selected"] == (None if chosen == "old" else chosen)
    step = found["draft"]["steps"][publish()]
    assert step["table"] == table
    other = "old" if chosen == "new" else "new"
    draft = call(books, "choose", dict(
        id=found["id"], question=question["id"], choice=other
    ))["draft"]
    assert draft["steps"][publish()]["table"] == ("shop.orders" if other == "old" else table)
