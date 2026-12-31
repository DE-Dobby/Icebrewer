"""The talk with the AI: sentences sorted by the model, drafts which go on from
a chosen one, answers without a change, and what of it is kept."""

# ruff: noqa: F811

import json

import multiprocessing

import pyarrow as pa
import pytest
from test_ai_job import (  # noqa: F401  (fixtures)
    CUSTOMERS,
    JOB,
    ORDERS,
    SERVE,
    TRANSFORM,
    block,
    call,
    create,
    fake,
    finish,
    graph_of_job,
    job_body,
    run_job,
    sent,
    shop,
    tree,
)

from icebrewer import pipeline
from icebrewer import ai_choices, ai_edit, ai_history, ai_job, ai_kinds, ai_merge, ai_receipt, ai_sums, memory

FILE = dict(filename="daily.yaml")
AVERAGE = TRANSFORM.replace("SUM(amount)", "SUM(amount), mean: AVG(amount)")
LARGE = AVERAGE.replace("status = 'paid'", "status = 'paid' AND amount > 40")


def say_to(root, text, lang="en", text_of_job=JOB, **more):
    body = job_body(root, "change_job", "x", text_of_job)
    del body["mode"], body["request"]
    return dict(body, text=text, **more)


def ask(root, fake, reply, text="anything", lang="en", **more):
    fake.say(reply)
    return finish(root, say_to(root, text, **more), lang)


def talk(root, lang="en", action="talk", **more):
    return ai_job.request(root, f"api/ai/{action}", dict(job=FILE, **more), lang)


def test_a_further_sentence_goes_on_from_the_chosen_draft(shop, fake):
    first = ask(shop, fake, block(AVERAGE, SERVE), "add the zebra mean")
    assert (first["kind"], first["base"], first["number"]) == ("change", None, 1)
    second = ask(shop, fake, block(LARGE, SERVE), "only over forty", **{"from": first["id"]})
    assert second["state"] == "ready", second
    assert (second["base"], second["number"]) == (first["id"], 2)
    asked = sent(fake)
    assert "AVG(amount)" in asked and "only over forty" in asked
    assert "zebra" not in asked, "earlier sentences are not sent"
    # Compared with the job as the editor holds it.
    assert second["draft"]["yaml_before"].count("AVG") == 0


def test_a_failed_request_leaves_the_earlier_draft_whole(shop, fake):
    first = ask(shop, fake, block(AVERAGE, SERVE), "add the mean")
    failed = ask(shop, fake, "no idea", "and then", **{"from": first["id"]})
    assert failed["state"] == "refused", failed
    body = say_to(shop, "x")
    found = call(shop, "apply", dict(id=first["id"], job=body["job"], steps=body["steps"]))
    assert found["state"] == "applied", found


def test_averages_are_not_added_up(shop, fake, monkeypatch):
    (shop / "daily.yaml").write_text(JOB)
    run_job(shop, monkeypatch)
    found = ask(shop, fake, block(AVERAGE, SERVE))
    (target,) = found["draft"]["targets"]
    assert "mean" in [c["name"] for c in target["columns"]]
    assert "mean" not in target["totals"] and "sales" in target["totals"]
    (table,) = found["receipt"]["tables"]
    assert [s["column"] for s in table["sums"]] == ["sales", "orders_count"]
    assert table["sums"][0]["before"] == table["sums"][0]["after"] == "290"


@pytest.mark.parametrize(
    "step, column, added",
    [
        ({"type": "aggregate", "metrics": {"a": "SUM(amount) / COUNT(*)"}}, "a", False),
        ({"type": "aggregate", "metrics": {"a": "MAX(amount)"}}, "a", False),
        ({"type": "aggregate", "metrics": {"a": "COUNT(DISTINCT c)"}}, "a", False),
        ({"type": "aggregate", "metrics": {"a": "SUM(price)"}}, "a", True),
        ({"type": "tidy", "columns": {"a": {"sql": "x / y"}}}, "a", False),
        ({"type": "sql", "query": "SELECT avg(x) AS a, sum(x) AS b FROM s"}, "a", False),
        ({"type": "sql", "query": "SELECT avg(x) b, sum(x) a FROM s"}, "a", True),
        ({"type": "sql", "query": "SELECT avg(x) a FROM s"}, "a", False),
        ({"type": "sql", "query": "SELECT count(*) over () AS a FROM s"}, "a", False),
        ({"type": "sql", "query": "SELECT sum(sum(x)) over (order by c) AS a FROM s group by c"}, "a", False),
        ({"type": "sql", "query": "SELECT sum(price * amount) AS a FROM s"}, "a", True),
        ({"type": "sql", "query": "SELECT coalesce(sum(case when c = 'p' then x else 0 end), 0) a FROM s"}, "a", True),
        ({"type": "sql", "query": "WITH w AS (SELECT c, sum(x) n FROM s GROUP BY c) SELECT sum(n) a FROM w"}, "a", True),
        ({"type": "sql", "query": "SELECT sum(x) * sum(y) AS a FROM s"}, "a", False),
        ({"type": "sql", "query": "SELECT first_value(x) over () AS a FROM s"}, "a", False),
        ({"type": "python"}, "a", False),
    ],
)
def test_what_is_added_up(step, column, added):
    graph = dict(s=dict(type="file", path="f.csv"), x=dict(step, inputs=["s"]))
    rows = pa.table(dict(
        amount=[10, 20, 5], price=[2, 3, 4], x=[5, 1, 5], y=[1, 1, 2], c=["p", "q", "p"],
    ))
    assert ai_sums.additive(graph, "x", column, dict(s=rows)) is added


@pytest.mark.parametrize(
    "reply, go, fill",
    [
        ("SCHEDULE: daily 09:00", "schedule", {"schedule": "daily 09:00"}),
        ("SCHEDULE: every day at 9:00", "schedule", {"schedule": "daily 09:00"}),
        ("SCHEDULE: now and then", "schedule", {}),
        ("**DELETE:** sales.daily", "table", {"table": "sales.daily"}),
        ("CODE", "code", {}),
        ("CONNECT", "connections", {}),
    ],
)
def test_what_the_ai_does_not_do_is_answered_at_once(shop, fake, reply, go, fill):
    found = ask(shop, fake, reply)
    assert (found["state"], found["kind"]) == ("ready", "elsewhere"), found
    assert (found["elsewhere"]["go"], found["elsewhere"]["fill"]) == (go, fill)
    assert len(fake.seen) == 1 and "draft" not in found


def test_as_a_change_the_sentence_is_not_sorted(shop, fake):
    ask(shop, fake, block(AVERAGE, SERVE), "add the mean", **{"as": "change"})
    assert "SCHEDULE:" not in sent(fake)
    ask(shop, fake, block(AVERAGE, SERVE), "add the mean")
    assert "SCHEDULE:" in sent(fake)
    # Nor by the old address, which only ever changes.
    fake.say(block(AVERAGE, SERVE))
    finish(shop, job_body(shop, "change_job", "add the mean"))
    assert "SCHEDULE:" not in sent(fake)


QUESTION = """DATA
```yaml
transform:
  top: {from: paid, sql: 'SELECT customer_id, SUM(amount) AS total FROM paid GROUP BY customer_id ORDER BY total DESC LIMIT 2'}
serve:
  answer.result: {from: top, mode: overwrite}
```
"""


def test_a_question_about_data_is_worked_out_and_never_saved(shop, fake):
    before = tree(shop)
    found = ask(shop, fake, QUESTION, "who bought the most?")
    assert (found["state"], found["kind"]) == ("ready", "answer"), found
    table = found["answer"]["table"]
    assert table["columns"] == ["customer_id", "total"]
    assert table["rows"] == [["1", "130"], ["2", "90"]]
    assert "status is paid" in table["how"]
    assert "draft" not in found
    job = say_to(shop, "x")["job"]
    refused = call(shop, "apply", dict(id=found["id"], job=job, steps={}))
    assert refused["state"] != "applied", refused
    changed = {k for k in tree(shop) if before.get(k) != tree(shop)[k]}
    assert changed <= {"daily.yaml", ".icebrewer/ai_talk.json"}
    # No row is kept; asked again it is worked out by code.
    kept = (shop / ".icebrewer" / "ai_talk.json").read_text()
    assert '"rows"' not in kept
    again = call(shop, "open", dict(id=found["id"], job=job, steps=say_to(shop, "x")["steps"]))
    assert again["answer"]["table"]["rows"] == table["rows"]
    assert len(fake.seen) == 1


def test_a_question_reads_no_more_than_a_draft_may(shop, fake):
    reply = QUESTION.replace("SELECT customer_id", "SELECT * FROM range(0, 100000000000) --")
    found = ask(shop, fake, reply)
    assert found["state"] == "refused", found
    assert len(fake.seen) == 2, "told once"


def test_what_a_step_does_is_said_from_the_job(shop, fake):
    found = ask(shop, fake, "WHAT: paid", "what does paid leave out?")
    assert found["kind"] == "answer", found
    assert "status is paid" in found["answer"]["text"]


def test_the_description_needs_no_model(shop, monkeypatch):
    monkeypatch.delenv("ICEBREWER_AI_URL", raising=False)
    (shop / "daily.yaml").write_text(JOB)
    found = talk(shop, action="about")
    assert "status is paid" in found["text"] and "sales.daily" in found["text"]
    assert len(found["can"]) == 3 and len(found["ask"]) == 2
    assert found["model"] is None


def test_the_preview_is_what_is_sent_on_from_a_draft(shop, fake):
    first = ask(shop, fake, block(AVERAGE, SERVE), "add the mean")
    body = say_to(shop, "only over forty", **{"from": first["id"]})
    shown = call(shop, "preview", body)
    fake.say(block(LARGE, SERVE))
    finish(shop, dict(body, expect=shown["digest"]))
    assert fake.seen[-1]["messages"] == shown["messages"]


def test_the_preview_of_recommendations_is_what_is_sent(shop, fake):
    body = dict(create(""), mode="suggest", avoid=["Sales by day"])
    shown = call(shop, "preview", body)
    finish(shop, dict(body, expect=shown["digest"]))
    assert fake.seen[0]["messages"] == shown["messages"]


def test_a_picked_recommendation_can_be_opened_again(shop, fake):
    card = "# about: Money each day\nname: Sales by day\n" + TRANSFORM + SERVE
    fake.say("```yaml\n" + card + "```")
    body = dict(create(""), mode="suggest")
    found = finish(shop, body)
    picked = call(shop, "pick", dict(id=found["id"], n=0))
    assert picked["kind"] == "change", picked
    again = call(shop, "open", dict(id=found["id"], job=body["job"], steps={}))
    assert again["state"] == "ready" and again["draft"]["steps"]["daily"], again
    fake.say(block(AVERAGE, SERVE))
    further = finish(shop, dict(
        text="and the mean", job=body["job"], steps={}, sources=body["sources"],
        **{"from": found["id"]},
    ))
    assert further["base"] == found["id"], further


def test_the_talk_is_kept_marked_and_cleared(shop, fake):
    first = ask(shop, fake, block(AVERAGE, SERVE), "add the mean")
    ask(shop, fake, "SCHEDULE: daily 09:00", "every morning")
    turns = talk(shop)["turns"]
    assert [(t["who"], t["kind"]) for t in turns] == [
        ("me", None), ("ai", "change"), ("me", None), ("ai", "elsewhere")
    ]
    assert turns[1]["id"] == first["id"] and not turns[1]["applied"]
    body = say_to(shop, "x")
    call(shop, "apply", dict(id=first["id"], job=body["job"], steps=body["steps"]))
    assert talk(shop)["turns"][1]["applied"]
    assert not talk(shop, id=first["id"], applied=False)["turns"][1]["applied"]
    # By the old address they are the past requests.
    past = call(shop, "history", dict(job=body["job"]))["items"]
    assert [p["request"] for p in past] == ["every morning", "add the mean"]
    assert talk(shop, action="clear")["turns"] == []
    assert call(shop, "history", dict(job=body["job"]))["items"] == []


def test_a_person_reads_only_their_own_turns_and_thirty_are_kept(shop):
    def add(owner, n):
        ai_history.add(
            shop, "daily.yaml", request=f"{owner} {n}", mode="change_job", model="m",
            state="ready", reason={}, owner=owner,
        )

    for n in range(20):
        add("ann", n)
    add("bo", 0)
    ann = type("P", (), dict(id="ann", admin=False))()
    found = ai_history.turns(shop, "daily.yaml", "en", ann)
    assert len(found) == ai_history.TURNS
    assert found[0]["text"] == "ann 5" and all("bo" not in t["text"] for t in found)
    ai_history.clear(shop, "daily.yaml", ann)
    assert [t["who"] for t in ai_history.turns(shop, "daily.yaml", "en")] == ["me", "ai"]


def test_the_requests_of_before_are_the_first_of_the_talk(shop):
    (shop / ".icebrewer").mkdir()
    old = {"daily.yaml": [dict(
        time="2026-01-01T00:00:00+00:00", request="an old one", mode="change_job",
        model="m", state="refused", reason={"en": "why not", "ko": "이유"},
    )]}
    (shop / ".icebrewer" / "ai_history.json").write_text(json.dumps(old))
    (shop / "daily.yaml").write_text(JOB)
    turns = talk(shop)["turns"]
    assert [t["text"] for t in turns] == ["an old one", "why not"] and turns[1]["failed"]
    talk(shop, action="clear")
    assert talk(shop)["turns"] == []


# A column which is gone

SHOP = """order_id,customer_id,order_date,status,paid_amount
101,1,2026-03-01,paid,100
102,2,2026-03-01,refunded,40
103,9,2026-03-02,paid,70
104,2,2026-03-02,pending,5
105,1,2026-03-02,paid,30
106,2,2026-03-03,paid,90
"""


@pytest.fixture
def renamed(shop, monkeypatch):
    """The job ran; then ``amount`` became ``paid_amount``."""
    (shop / "daily.yaml").write_text(JOB)
    run_job(shop, monkeypatch)
    (shop / "orders.csv").write_text(SHOP)
    return shop


def repair(root):
    return job_body(root, "repair")


def test_a_row_number_is_never_offered_in_place_of_an_amount(renamed, fake):
    fake.say("MISSING: amount")
    found = finish(renamed, repair(renamed))
    assert found["state"] == "refused", found
    used = [o["column"] for o in found["gone"]["options"] if o["how"] == "use"]
    assert used == ["paid_amount"], used


def test_a_draft_which_adds_up_row_numbers_is_refused(renamed, fake):
    fake.say(block(TRANSFORM.replace("SUM(amount)", "SUM(order_id)"), SERVE))
    found = finish(renamed, repair(renamed))
    assert found["state"] == "refused", found
    assert len(fake.seen) == 2


@pytest.mark.parametrize("how", ["model", "mend"])
def test_a_guess_is_applied_and_never_run_at_once(renamed, fake, how):
    if how == "model":
        own = TRANSFORM.replace(", orders_count: COUNT(*)", "")
        fake.say(block(own.replace("SUM(amount)", "SUM(paid_amount)"), SERVE))
        found = finish(renamed, repair(renamed))
    else:
        fake.say("MISSING: amount")
        refused = finish(renamed, repair(renamed))
        found = call(renamed, "mend", dict(id=refused["id"], n=0))
    assert found["state"] == "ready", found
    assert found["receipt"]["guessed"] == ["paid_amount"]
    assert found["draft"]["rerun"] is False and found["draft"]["careful"] is True


def test_why_it_failed_is_answered_without_a_model(renamed, monkeypatch):
    monkeypatch.delenv("ICEBREWER_AI_URL", raising=False)
    with pytest.raises(SystemExit):
        run_job(renamed, monkeypatch)
    body = say_to(renamed, "why did it fail?", **{"as": "why"})
    found = call(renamed, "start", body)
    assert (found["state"], found["kind"]) == ("ready", "answer"), found
    text = found["answer"]["text"]
    assert "amount" in text and "orders" in text and "sales.daily" in text
    assert "draft" not in found and "chosen" not in found["gone"], "a guess is not chosen"
    assert [o["column"] for o in found["gone"]["options"] if o["how"] == "use"] == ["paid_amount"]
    mended = call(renamed, "mend", dict(id=found["id"], n=0))
    assert mended["receipt"]["guessed"] == ["paid_amount"] and mended["draft"]["rerun"] is False
    # What the table holds stands for what the failed job cannot calculate.
    (table,) = mended["receipt"]["tables"]
    assert table["rows"][0] == 3 and table["sums"][0]["before"] == "290"
    assert [t["kind"] for t in talk(renamed)["turns"]] == [None, "answer"]


def test_the_model_may_say_that_the_sentence_asks_why(renamed, fake):
    with pytest.raises(SystemExit):
        run_job(renamed, pytest.MonkeyPatch())
    fake.say("WHY")
    found = finish(renamed, say_to(renamed, "what happened last night?"))
    assert found["kind"] == "answer" and found["gone"]["column"] == "amount", found
    assert "draft" not in found and len(fake.seen) == 1


def test_the_engines_sentence_is_shown_and_not_kept(shop, monkeypatch):
    """It may quote a value of a row."""
    (shop / "daily.yaml").write_text(JOB.replace("SUM(amount)", "SUM(CAST(status AS INT))"))
    with pytest.raises((SystemExit, Exception)):
        run_job(shop, monkeypatch)
    text = (shop / "daily.yaml").read_text()
    body = dict(text="why?", job=FILE, steps=graph_of_job(text), **{"as": "why"})
    found = call(shop, "start", body)
    assert found["kind"] == "answer", found
    assert "refunded" in found["answer"]["text"] or "paid" in found["answer"]["text"]
    kept = json.dumps(talk(shop)["turns"])
    assert "Cannot cast" not in kept and "cannot cast" not in kept.lower()


# The addresses of the server


def test_the_talk_by_get_and_delete_on_the_server(tmp_path):
    from test_signin import PASSWORD, serving, signed_in

    (tmp_path / "daily.yaml").write_text(JOB)
    (tmp_path / "orders.csv").write_text(ORDERS)
    ai_history.add(
        tmp_path, "daily.yaml", request="said before sign-in", mode="change_job",
        model="m", state="ready", reason={},
    )
    with serving(
        tmp_path, "--url", "http://127.0.0.1:{port}", ICEBREWER_ADMIN_PASSWORD=PASSWORD
    ) as server:
        asks = signed_in(tmp_path, "asks", ["ai.use"])
        looks = signed_in(tmp_path, "looks", "viewer")
        status, _, _ = server.ask("GET", "/api/ai/talk?file=daily.yaml", None, None)
        assert status == 401
        status, _, _ = server.ask("GET", "/api/ai/talk?file=daily.yaml", None, looks)
        assert status == 403
        status, _, data = server.ask("GET", "/api/ai/about?file=daily.yaml", None, looks)
        assert status == 200 and b"sales.daily" in data
        status, _, data = server.ask("GET", "/api/ai/talk?file=daily.yaml", None, asks)
        assert status == 200 and json.loads(data)["turns"] == [], "another's is not theirs"
        origin = {"Origin": f"http://{server.host}"}
        status, _, _ = server.ask("DELETE", "/api/ai/talk?file=daily.yaml", None, asks)
        assert status == 403, "from no page"
        status, _, _ = server.ask("DELETE", "/api/ai/talk?file=daily.yaml", None, looks, headers=origin)
        assert status == 403
        status, _, _ = server.ask("DELETE", "/api/ai/talk?file=daily.yaml", None, asks, headers=origin)
        assert status == 200
        assert ai_history.turns(tmp_path, "daily.yaml", "en"), "what another wrote stays"


# What the hunt for faults found


MORE = AVERAGE.replace("mean: AVG(amount)", "mean: AVG(amount), top: MAX(amount)")
CITY = JOB.replace(
    "serve:", "  city: {from: paid, group_by: customer_id, metrics: {n: COUNT(*)}}\n\nserve:"
).replace("mode: overwrite}\n", "mode: overwrite}\n  sales.city: {from: city, mode: overwrite}\n")


def ran(root, monkeypatch, job=JOB):
    (root / "daily.yaml").write_text(job)
    run_job(root, monkeypatch)


def why(root, text=JOB):
    return call(root, "start", dict(say_to(root, "why?", text_of_job=text), **{"as": "why"}))


def tables_of(found):
    return [s.get("table") for s in found["draft"]["steps"].values() if s["type"] == "load"]


@pytest.mark.parametrize("name", ["order_number", "row_num", "ordernum", "nth"])
def test_numbers_of_rows_are_never_offered_for_an_amount(shop, fake, monkeypatch, name):
    ran(shop, monkeypatch)
    (shop / "orders.csv").write_text(
        ORDERS.replace("order_id", name).replace(",amount", ",paid_amount")
    )
    found = why(shop)
    assert "draft" not in found
    assert [o["column"] for o in found["gone"]["options"] if o["how"] == "use"] == ["paid_amount"]
    fake.say(block(TRANSFORM.replace("SUM(amount)", f"SUM({name})"), SERVE))
    refused = finish(shop, job_body(shop, "repair", ""))
    assert refused["state"] == "refused", refused


@pytest.mark.parametrize("mode", ["append", "upsert, key: order_date"])
def test_a_load_which_adds_is_compared_with_what_the_last_one_added(
    shop, fake, monkeypatch, mode
):
    job = JOB.replace("mode: overwrite}", f"mode: {mode}}}")
    for _ in range(3 if mode == "append" else 1):
        ran(shop, monkeypatch, job)
    (shop / "orders.csv").write_text(ORDERS.replace(",amount", ",paid_amount"))
    found = why(shop, job)
    mended = call(shop, "mend", dict(id=found["id"], n=0))
    (table,) = mended["receipt"]["tables"]
    assert table["compares"] == "added"
    # The last load added 3 rows; this one would add 3, or none of a key twice.
    assert table["rows"] == ([3, 3] if mode == "append" else [3, 0]), table
    assert table["sums"][0]["before"] == "290", table


def test_before_is_what_the_table_holds_and_says_that_the_data_moved(shop, fake, monkeypatch):
    ran(shop, monkeypatch)
    (shop / "orders.csv").write_text(ORDERS + "7,1,2026-03-04,paid,500\n")
    (table,) = ask(shop, fake, block(AVERAGE, SERVE))["receipt"]["tables"]
    assert (table["rows"], table["compares"], table["data_moved"]) == ([3, 4], "table", True)
    assert (table["sums"][0]["before"], table["sums"][0]["after"]) == ("290", "790")


def test_a_table_which_was_never_written_has_no_before(shop, fake):
    (table,) = ask(shop, fake, block(AVERAGE, SERVE))["receipt"]["tables"]
    assert table["rows"][0] is None and table["sums"][0]["before"] is None


@pytest.mark.parametrize("way", ["from", "open"])
def test_what_was_added_in_the_editor_since_a_draft_is_kept(shop, fake, way):
    first = ask(shop, fake, block(AVERAGE, SERVE), "add the mean")
    if way == "from":
        fake.say(block(MORE, SERVE))
        found = finish(shop, say_to(shop, "and the largest", text_of_job=CITY, **{"from": first["id"]}))
        assert "sales.city" in tables_of(found), found["draft"]
        return
    (shop / "daily.yaml").write_text(CITY)
    steps = graph_of_job(CITY)
    found = call(shop, "open", dict(id=first["id"], job=FILE, steps=steps))
    assert tables_of(found) == ["sales.daily"], "shown as it was made"
    done = call(shop, "apply", dict(id=found["id"], job=FILE, steps=steps))
    assert sorted(s["table"] for s in done["steps"].values() if s["type"] == "load") == [
        "sales.city", "sales.daily",
    ]
    assert "city" in done["steps"] and "mean" in done["steps"]["daily"]["metrics"]


def test_a_step_which_both_changed_is_asked_and_stays_as_it_is(shop, fake):
    first = ask(shop, fake, block(AVERAGE, SERVE), "add the mean")
    mine = JOB.replace("SUM(amount)}", "SUM(amount), mean: MIN(amount)}")
    fake.say(block(MORE, SERVE))
    found = finish(shop, say_to(shop, "and the largest", text_of_job=mine, **{"from": first["id"]}))
    (asked,) = [q for q in found["draft"]["questions"] if q["id"] == "clash:daily:metrics:mean"]
    assert asked["selected"] == "present"
    assert "mean: MIN(amount)" in found["draft"]["steps"]["daily"]["metrics"]
    assert "MIN(amount)" in str(asked) and "AVG(amount)" in str(asked), asked
    other = call(shop, "choose", dict(id=found["id"], question=asked["id"], choice="draft"))
    assert "mean: AVG(amount)" in other["draft"]["steps"]["daily"]["metrics"], other


def test_a_table_is_never_taken_away_without_the_question(shop, fake):
    (shop / "daily.yaml").write_text(CITY)
    fake.say(block(AVERAGE, SERVE))
    found = finish(shop, say_to(shop, "drop the city table", text_of_job=CITY))
    (asked,) = [q for q in found["draft"]["questions"] if q["id"].endswith(":table")]
    assert asked["selected"] == "keep" and "sales.city" in tables_of(found), found["draft"]


def test_a_chosen_new_table_stays_chosen(shop, fake, monkeypatch):
    ran(shop, monkeypatch)
    moved = SERVE.replace("sales.daily", "sales.monthly")
    first = ask(shop, fake, block(AVERAGE, moved), "make it averages")
    call(shop, "choose", dict(id=first["id"], question="left:publish", choice="drop"))
    for word in ("and the largest", "once more"):
        fake.say(block(MORE if word == "and the largest" else AVERAGE, moved))
        first = finish(shop, say_to(shop, word, **{"from": first["id"]}))
        assert tables_of(first) == ["sales.monthly"], first["draft"]["questions"]


@pytest.mark.parametrize("said, table", [
    ("sales.daily_city", "sales.daily_city"),
    ("sales.daily.", "sales.daily"),
    ("daily_city", "sales.daily_city"),
    ("sales.daily_city_old", None),
    ("sales", None),
    ("", None),
])
def test_a_table_to_delete_from_is_said_by_its_whole_name(said, table):
    graph = {k: dict(type="load", table=t) for k, t in (("a", "sales.daily"), ("b", "sales.daily_city"))}
    found = ai_kinds.elsewhere("DELETE", said, graph, "en")
    assert found["fill"] == ({"table": table} if table else {})


@pytest.mark.parametrize("value, found", [
    ("every 25h", None), ("every 0m", None), ("cron 99 99 99 99 99", None),
    ("cron 0 0 30 2 *", None), ("every 90m", "every 90m"), ("cron 0 9 * * 1", "cron 0 9 * * 1"),
])
def test_only_a_timing_which_the_scheduler_takes_is_filled_in(value, found):
    assert ai_kinds.timing(value) == found


def test_a_job_never_run_is_not_said_to_have_stopped(shop):
    bad = JOB.replace("SUM(amount)", "SUM(CAST(status AS INT))")
    (shop / "daily.yaml").write_text(bad)
    text = why(shop, bad)["answer"]["text"]
    assert "not been run" in text and "would fail" in text, text
    assert "stopped" not in text and "not changed" not in text


def test_a_keyword_with_a_job_is_asked_once_more_and_then_of_the_person(shop, fake):
    less = TRANSFORM.replace("status = 'paid'", "status = 'paid' AND order_date < '2026-03-03'")
    both = "DELETE: sales.daily\n" + block(less, SERVE)
    found = ask(shop, fake, both, "delete old rows")
    assert (found["state"], found["kind"]) == ("refused", "ask"), found
    assert len(fake.seen) == 2 and "draft" not in found
    change, other = found["readings"]
    assert change["as"] == "change" and other["elsewhere"]["go"] == "table"
    assert found["why"]["what"] == "I did not understand. Choose what you meant."


@pytest.mark.parametrize("reply, word", [
    ("CODE", "CODE"),
    ("Sorry, I cannot write that code for you.\nCODE", "CODE"),
    ("I am not sure.\nSCHEDULE: daily 09:00", "SCHEDULE"),
    ("CODE is what you need, but here is some more talk.\nBye.", "CODE"),
    ("Let me think.\nDELETE rows is a thing\nnever mind", None),
    ("Sorry.\nCODE\nor maybe not", None),
    ("DELETE: sales.daily\ntransform:\n  a: {from: b}", "BOTH"),
    ("```yaml\nserve: {}\n```\nCONNECT", "BOTH"),
])
def test_when_a_reply_is_a_keyword(reply, word):
    found = ai_kinds.read(reply)
    assert (found and found[0]) == word


def turns_of(root, job):
    for n in range(12):
        ai_history.add(
            root, job, request=f"{job} {n}", mode="change_job", model="m",
            state="ready", reason={},
        )


def test_two_processes_lose_no_turn(tmp_path):
    started = [
        multiprocessing.Process(target=turns_of, args=(tmp_path, job))
        for job in ("a.yaml", "b.yaml")
    ]
    [p.start() for p in started]
    [p.join(60) for p in started]
    for job in ("a.yaml", "b.yaml"):
        assert len(ai_history.turns(tmp_path, job, "en")) == 24


def test_a_damaged_file_is_put_aside_and_not_written_over(tmp_path):
    turns_of(tmp_path, "a.yaml")
    ai_choices.change(tmp_path, "a.yaml", dict(names_only=False))
    for name in (ai_history.FILE, ai_choices.FILE):
        path = tmp_path / name
        path.write_text(path.read_text()[:20])
    turns_of(tmp_path, "b.yaml")
    ai_choices.change(tmp_path, "b.yaml", dict(names_only=False))
    kept = [p.read_text() for p in (tmp_path / ".icebrewer").iterdir() if "damaged" in p.name]
    assert len(kept) == 2 and all(len(text) == 20 for text in kept)
    # What could not be read is still not sent, of jobs which chose nothing new.
    assert ai_choices.load(tmp_path, "a.yaml")["names_only"] is True


# Replies of a real small model, as they were written


def fenced(text):
    return "```yaml\n" + text + "```"


BY_CITY = fenced("""transform:
  paid:
    title: 결제된 주문
    from: orders
    filter: "status = 'paid'"
  daily_city:
    from: paid
    group_by: [order_date, city]
    metrics:
      sales: SUM(amount)
      orders_count: COUNT(*)
serve:
  sales.daily_city:
    from: daily_city
    mode: overwrite
""")
TOP = fenced("""transform:
  customer_spending:
    from: orders
    group_by: customer_id
    metrics:
      total_spent: SUM(amount)
  top_customers:
    from: customer_spending
    sql: 'SELECT customer_id, total_spent FROM customer_spending ORDER BY total_spent DESC LIMIT 5'
serve:
  sales.top_customers:
    from: top_customers
    mode: overwrite
""")


@pytest.mark.parametrize("reply, about", [
    (
        "WHAT: paid step filters the orders to include only those where the status is"
        " 'paid', effectively removing 'refunded' and 'cancelled' orders.",
        "status is paid",
    ),
    (
        "WHY: The job failed because the `orders` data likely contained a value that"
        " violated a constraint, or the `orders.csv` file was missing or inaccessible"
        " during the last run.",
        None,
    ),
])
def test_what_a_model_explains_is_neither_shown_nor_kept(shop, fake, reply, about):
    found = ask(shop, fake, reply, "paid는 뭘 빼는 거야?")
    assert (found["state"], found["kind"]) == ("ready", "answer"), found
    assert len(fake.seen) == 1
    said = found["answer"]["text"] + json.dumps(talk(shop), ensure_ascii=False)
    assert "cancelled" not in said and "constraint" not in said
    if about:  # The one step which was named.
        assert about in found["answer"]["text"] and "SUM" not in found["answer"]["text"]


def test_only_new_steps_into_another_table_are_an_answer(shop, fake):
    found = ask(shop, fake, TOP, "가장 많이 산 고객 5명 알려줘")
    assert (found["state"], found["kind"]) == ("ready", "answer"), found
    assert found["answer"]["table"]["columns"] == ["customer_id", "total_spent"]
    assert "draft" not in found and len(fake.seen) == 1
    # Asked for as a change, it takes no table away unasked.
    other = ask(shop, fake, TOP, "가장 많이 산 고객 5명 알려줘", **{"as": "change"})
    assert "sales.daily" in tables_of(other), other["draft"]["questions"]


def test_a_table_beside_the_jobs_own_does_not_drop_it(shop, fake, monkeypatch):
    (shop / "orders.csv").write_text(
        "\n".join(
            line + ("," + ("city" if not n else "Seoul" if n % 2 else "Busan"))
            for n, line in enumerate(ORDERS.strip().splitlines())
        ) + "\n"
    )
    ran(shop, monkeypatch)
    fake.say(BY_CITY)
    found = finish(shop, say_to(shop, "도시별로도 볼 수 있어?"))
    assert found["state"] == "ready", found
    assert sorted(tables_of(found)) == ["sales.daily", "sales.daily_city"], (
        found["draft"]["questions"]
    )


@pytest.mark.parametrize("sent_so_far", [
    b'data: {"choices": [{"index": 0, "delta": {"role": "assistant"}}]}\n\n',
    b'data: {"choices": [{"index": 0, "delta": {"content": "```ya',
    b'data: {"choices": [{"index": 0, "delta": {"content": "```yaml"}}]}\n\n',
])
def test_a_server_which_goes_away_mid_reply_is_a_lost_line(shop, fake, sent_so_far):
    found = ask(shop, fake, ("raw", sent_so_far))
    assert found["why"]["code"] == "cutLine", found
    assert "again" in [a["kind"] for a in found["why"]["actions"]], found["why"]


def test_an_answer_says_whether_it_is_about_the_job_or_a_draft(shop, fake):
    (shop / "daily.yaml").write_text(JOB)
    first = ask(shop, fake, TOP, "top five", **{"as": "change"})
    assert "sales.top_customers" in tables_of(first)
    on = {"from": first["id"]}
    for reply in ("DELETE: sales.top_customers", "DELETE: sales.daily"):
        found = ask(shop, fake, reply, "delete it all", **on)
        said = found["elsewhere"]
        assert (said["about"], said["number"]) == ("draft", 1)
        # Only a table which the saved job writes is offered.
        assert said["fill"] == ({"table": "sales.daily"} if reply.endswith("daily") else {})
    found = ask(shop, fake, "WHAT: paid", "what does paid do?", **on)
    assert found["answer"]["about"] == "draft"
    assert talk(shop)["turns"][-1]["answer"]["about"] == "draft"
    assert ask(shop, fake, "WHAT", "what does it do?")["answer"]["about"] == "job"


@pytest.mark.parametrize("sentence, condition", [
    ("5만 원 이상만 남겨줘", "amount >= 50000"),
    ("1만 5천원 이상만", "amount >= 15000"),
    ("50,000 이상만", "amount >= 50000"),
    ("only over 2k", "amount > 2000"),
])
def test_what_the_sentence_said_is_not_asked_back(shop, fake, sentence, condition):
    steps = TRANSFORM.replace("status = 'paid'\"", f"status = 'paid' AND {condition}\"")
    (shop / "orders.csv").write_text(ORDERS.replace(",100\n", ",90000\n"))
    (shop / "daily.yaml").write_text(JOB)
    found = ask(shop, fake, block(steps, SERVE), sentence)
    assert found["state"] == "ready", found
    assert not [q for q in found["draft"]["questions"] if q["id"].startswith("filter:")]
    assert found["receipt"]["changes"][0].startswith("paid: added the condition amount")


def test_the_job_is_described_in_a_sentence(shop):
    (shop / "daily.yaml").write_text(JOB)
    for lang, said in (
        ("ko", "이 작업은 orders.csv에서 status 값이 paid인 행만 남기고, order_date별로 amount를 더하고, sales.daily에 새로 써요."),
        ("en", "This job reads orders.csv, keeps the rows where status is paid, adds up amount for each order_date, and writes to sales.daily anew."),
    ):
        found = ai_job.request(shop, "api/ai/about", dict(job=FILE), lang)
        assert found["text"] == said


# A reply which leaves a table of the job out

BY_CUSTOMER = "transform:\n  paid: {from: orders, filter: \"status = 'paid'\"}\n  city: {from: paid, group_by: customer_id, metrics: {sales: SUM(amount)}}\n"
BY_CUSTOMER_SERVE = "serve:\n  sales.by_customer: {from: city, mode: overwrite}\n"


def written(steps):
    return sorted(s["table"] for s in steps.values() if s["type"] == "load")


def put(root, body, found, choice=None):
    """The job after a draft is applied, with ``choice`` of where it goes."""
    if choice:
        (asked,) = [q for q in found["draft"]["questions"] if q["id"].startswith("left:")]
        call(root, "choose", dict(id=found["id"], question=asked["id"], choice=choice))
    return call(root, "apply", dict(id=found["id"], job=body["job"], steps=body["steps"]))["steps"]


@pytest.mark.parametrize("ran", [False, True])
@pytest.mark.parametrize(
    "sentence",
    [
        "don't change the daily table, also add one by city",
        "일별 테이블은 바꾸지 말고 도시별 테이블도 추가해줘",
        "swap the daily table for one by city",
        "월별로 해줘",
    ],
)
def test_a_table_left_out_stays_and_where_is_asked(shop, fake, monkeypatch, sentence, ran):
    if ran:
        (shop / "daily.yaml").write_text(JOB)
        run_job(shop, monkeypatch)
    body = say_to(shop, sentence)
    fake.say(block(BY_CUSTOMER, BY_CUSTOMER_SERVE))
    found = finish(shop, body)
    (asked,) = [q for q in found["draft"]["questions"] if q["id"].startswith(("left:", "held:", "where:", "beside:"))]
    assert asked["selected"] == "add"
    # A run would not take other columns into a table which holds rows.
    assert [o["id"] for o in asked["options"]] == ["add", *([] if ran else ["replace"]), "drop"]
    assert found["draft"]["careful"] is True
    steps = put(shop, body, found)
    assert written(steps) == ["sales.by_customer", "sales.daily"]
    (daily,) = [s for s in steps.values() if s.get("table") == "sales.daily"]
    assert steps[daily["inputs"][0]]["group_by"] == "order_date"


@pytest.mark.parametrize(
    "choice, tables, grouped",
    [("replace", ["sales.daily"], "customer_id"), ("drop", ["sales.by_customer"], "customer_id")],
)
def test_the_other_places_of_a_left_out_table(shop, fake, choice, tables, grouped):
    body = say_to(shop, "by customer")
    fake.say(block(BY_CUSTOMER, BY_CUSTOMER_SERVE))
    steps = put(shop, body, finish(shop, body), choice)
    assert written(steps) == tables
    (load,) = [s for s in steps.values() if s["type"] == "load"]
    assert steps[load["inputs"][0]]["group_by"] == grouped


# A draft gone on from, after others were applied

LARGEST = AVERAGE.replace("mean: AVG(amount)", "mean: AVG(amount), top: MAX(amount)")
SMALLEST = AVERAGE.replace("COUNT(*)", "COUNT(*), low: MIN(amount)")


def names(found):
    return set(ai_edit.metric_lines(found["draft"]["steps"]["daily"]["metrics"]))


def two_applied(shop, fake):
    first = ask(shop, fake, block(AVERAGE, SERVE), "add the mean")
    now = put(shop, say_to(shop, "x"), first)
    fake.say(block(LARGEST, SERVE))
    body = dict(text="and the largest", job=FILE, steps=now, **{"from": first["id"]})
    return first, put(shop, body, finish(shop, body))


def test_an_applied_draft_is_not_the_persons_edit(shop, fake, monkeypatch):
    (shop / "daily.yaml").write_text(JOB)
    run_job(shop, monkeypatch)
    first, now = two_applied(shop, fake)
    shown = call(shop, "open", dict(id=first["id"], job=FILE, steps=now))
    assert "top" not in shown["draft"]["steps"]["daily"]["metrics"]
    assert not [q for q in shown["draft"]["questions"] if q["id"].startswith(("clash:", "keep:"))]
    # A change by hand since is the person's, and stays.
    now["daily"]["metrics"] += "\nbig: MAX(amount)"
    fake.say(block(SMALLEST, SERVE))
    found = finish(shop, dict(text="and the smallest", job=FILE, steps=now, **{"from": first["id"]}))
    asked = sent(fake)
    assert "MAX(amount)" in asked and "top: MAX" not in asked
    assert names(found) >= {"mean", "big", "low"}
    assert "top" not in found["draft"]["steps"]["daily"]["metrics"]


def test_a_change_by_hand_and_the_new_request_both_stay(shop, fake):
    first = ask(shop, fake, block(AVERAGE, SERVE), "add the mean")
    mine = JOB.replace("SUM(amount)}", "SUM(amount), big: MAX(amount)}")
    fake.say(block(SMALLEST, SERVE))
    found = finish(shop, say_to(shop, "and the smallest", text_of_job=mine, **{"from": first["id"]}))
    assert names(found) >= {"big", "low", "mean"}
    (asked,) = [q for q in found["draft"]["questions"] if q["id"].startswith("clash:")]
    assert asked["selected"] == "present"
    assert "big = MAX(amount)" in str(asked), asked
    # Shown again, after it was saved too, it is the same.
    again = call(shop, "open", dict(id=found["id"], job=FILE, steps=graph_of_job(mine)))
    assert names(again) >= {"big", "low", "mean"}


@pytest.mark.parametrize(
    "was, mine, theirs, merged, asked",
    [
        ("a > 1", "a > 2", "a > 1 AND b = 1", "b = 1 AND a > 2", False),
        ("a > 1", "a > 2", "a > 3", "a > 2", True),
        ("a > 1 AND b = 1", "a > 1", "a > 1 AND b = 1 AND c = 2", "a > 1 AND c = 2", False),
    ],
)
def test_a_condition_is_put_together_part_by_part(was, mine, theirs, merged, asked):
    step = lambda c: dict(f=dict(type="filter", condition=c, inputs=[]))
    graph, clashes = ai_merge.merge(step(was), step(theirs), step(mine))
    assert sorted(graph["f"]["condition"].split(" AND ")) == sorted(merged.split(" AND "))
    assert bool(clashes) is asked


# What a receipt says of days, rows and data


def test_a_change_which_drops_rows_is_said_and_never_one_press(shop, fake, monkeypatch):
    (shop / "daily.yaml").write_text(JOB)
    run_job(shop, monkeypatch)
    fewer = TRANSFORM.replace("status = 'paid'", "status = 'paid' AND order_date < DATE '2026-03-03'")
    found = ask(shop, fake, block(fewer, SERVE), "delete last week's rows from the table")
    (table,) = found["receipt"]["tables"]
    assert table["rows"][1] < table["rows"][0]
    assert table["days"]["column"] == "order_date"
    assert table["days"]["after"][1] < table["days"]["before"][1]
    assert found["draft"]["careful"] is True and found["draft"]["rerun"] is False


@pytest.mark.parametrize("mode", ["upsert, key: order_date", "overwrite"])
def test_data_moved_only_when_the_data_did(shop, fake, monkeypatch, mode):
    job = JOB.replace("mode: overwrite}", f"mode: {mode}}}")
    (shop / "daily.yaml").write_text(job)
    run_job(shop, monkeypatch)
    reply = block(AVERAGE, "serve:\n  sales.daily: {from: daily, mode: %s}\n" % mode)
    (table,) = ask(shop, fake, reply, "add the mean", text_of_job=job)["receipt"]["tables"]
    assert table["data_moved"] is False, table
    with open(shop / "orders.csv", "a") as file:
        file.write("\n")
    (table,) = ask(shop, fake, reply, "add the mean", text_of_job=job)["receipt"]["tables"]
    assert table["data_moved"] is True, table


def test_a_total_row_is_not_added_to_its_parts(shop, fake):
    query = (
        "SELECT order_date, sum(amount) AS sales FROM paid GROUP BY order_date "
        "UNION ALL SELECT DATE ''2099-01-01'', sum(amount) FROM paid"
    )
    steps = "transform:\n  paid: {from: orders, filter: \"status = 'paid'\"}\n  daily: {from: paid, sql: '%s'}\n" % query
    (table,) = ask(shop, fake, block(steps, SERVE))["receipt"]["tables"]
    assert not table["sums"], table


@pytest.mark.parametrize("limit", ["ROWS", "BYTES"])
def test_a_table_too_large_is_not_read_for_a_receipt(shop, fake, monkeypatch, limit):
    (shop / "daily.yaml").write_text(JOB)
    run_job(shop, monkeypatch)
    monkeypatch.setattr(ai_receipt, limit, 0)
    found = ask(shop, fake, block(AVERAGE, SERVE), "add the mean")
    (table,) = found["receipt"]["tables"]
    assert found["state"] == "ready" and table["rows"][0] is None


def test_a_receipt_which_cannot_be_counted_fails_nothing(shop, fake, monkeypatch):
    def broken(*args):
        raise memory.LimitExceeded("x")

    monkeypatch.setattr(ai_receipt, "tables", broken)
    found = ask(shop, fake, block(AVERAGE, SERVE), "add the mean")
    assert found["state"] == "ready" and found["receipt"]["tables"] == []


# Literal replies of a small model

WHOLE_JOB_AND_AN_ANSWER = '```yaml\ntransform:\n  paid:\n    title: 결제된 주문\n    from: orders\n    filter: "status = \'paid\'"\n  daily:\n    from: paid\n    group_by: order_date\n    metrics:\n      sales: SUM(amount)\n      orders_count: COUNT(*)\n  top5:\n    title: 가장 많이 산 고객 5명\n    from: paid\n    sql: |\n      SELECT customer_id, SUM(amount) AS total_amount\n      FROM paid\n      GROUP BY customer_id\n      ORDER BY total_amount DESC\n      LIMIT 5\nserve:\n  sales.daily:\n    from: daily\n    mode: overwrite\n  answer.result:\n    from: top5\n    mode: overwrite\n```\n'


def test_an_answer_table_beside_the_whole_job_is_only_an_answer(shop, fake):
    found = ask(shop, fake, WHOLE_JOB_AND_AN_ANSWER, "가장 많이 산 고객 5명 알려줘")
    assert (found["state"], found["kind"]) == ("ready", "answer"), found
    assert "draft" not in found and len(fake.seen) == 1
    assert found["answer"]["table"]["columns"] == ["customer_id", "total_amount"]


@pytest.mark.parametrize("reply", ["WHAT: job", "WHAT: the whole thing", "WHAT: paid", "WHY"])
def test_a_bare_word_of_a_reply_is_taken_at_once(shop, fake, reply):
    found = ask(shop, fake, reply, "paid는 뭘 빼는 거야?")
    assert found["state"] == "ready" and len(fake.seen) == 1, found


# What is said of a job is whole sentences, with counts of one run only


@pytest.mark.parametrize("reply", ["WHAT: paid", "WHAT: orders", "WHAT: daily"])
def test_what_a_step_does_is_a_whole_sentence(shop, fake, reply):
    text = ask(shop, fake, reply, "paid는 뭘 빼는 거야?", lang="ko")["answer"]["text"]
    assert text.endswith("요.") and "이렇게 해요" not in text, text


def test_counts_of_a_run_which_failed_are_not_said(shop, monkeypatch):
    (shop / "daily.yaml").write_text(JOB)
    run_job(shop, monkeypatch)
    about = lambda: ai_job.request(shop, "api/ai/about", dict(job=FILE), "en")["text"]
    assert "rows" in about()
    (shop / "orders.csv").write_text(ORDERS.replace("status", "state"))
    with pytest.raises(BaseException):
        run_job(shop, monkeypatch)
    assert "rows" not in about().replace("keeps the rows", ""), about()


def test_counts_are_not_said_where_a_run_would_stop(shop, fake):
    (shop / "orders.csv").write_text(ORDERS.replace("amount", "paid_amount"))
    found = ask(shop, fake, "WHAT: paid", "what does paid do?")
    assert "3" not in found["answer"]["text"] and "4" not in found["answer"]["text"], found


# What counts as a change by hand: apply, undo, leave, save and edit, then a
# draft is shown, gone on from, and a new sentence is said.

LARGE_TOO = AVERAGE.replace("mean: AVG(amount)", "mean: AVG(amount), top: MAX(amount)")
SMALL_TOO = AVERAGE.replace("COUNT(*)", "COUNT(*), low: MIN(amount)")
HANDS = "\nbig: MAX(amount)"


def metrics_of(steps):
    return set(ai_edit.metric_lines(steps["daily"]["metrics"]))


def saved_as(shop, steps):
    (shop / "daily.yaml").write_text(pipeline.render(JOB, steps))


@pytest.mark.parametrize("second", [False, True])
@pytest.mark.parametrize("did", ["apply", "undo", "leave", "save", "hand", "hand, save", "leave, hand"])
def test_drafts_after_apply_undo_leave_save_and_hand_edits(shop, fake, did, second):
    (shop / "daily.yaml").write_text(JOB)
    start = graph_of_job(JOB)
    drafts, editor = [], start

    def made(reply, sentence):
        body = dict(text=sentence, job=FILE, steps=editor)
        if drafts:
            body["from"] = drafts[-1][0]["id"]
        fake.say(block(reply, SERVE))
        return finish(shop, body)

    first = made(AVERAGE, "add the mean")
    drafts.append((first, {"sales", "orders_count", "mean"}))
    editor = call(shop, "apply", dict(id=first["id"], job=FILE, steps=editor))["steps"]
    if second:
        two = made(LARGE_TOO, "and the largest")
        drafts.append((two, {"sales", "orders_count", "mean", "top"}))
        editor = call(shop, "apply", dict(id=two["id"], job=FILE, steps=editor))["steps"]
    mine = set()
    if did == "undo":
        ai_job.request(shop, "api/ai/talk", dict(job=FILE, id=drafts[-1][0]["id"], applied=False), "en")
        editor = start
    if did.startswith("leave"):
        editor = start
    if did == "save":
        saved_as(shop, editor)
    if did.endswith("hand") or did.startswith("hand"):
        editor = {**editor, "daily": dict(editor["daily"], metrics=editor["daily"]["metrics"] + HANDS)}
        mine = {"big"}
    if did == "hand, save":
        saved_as(shop, editor)

    for draft, wanted in drafts:
        shown = call(shop, "open", dict(id=draft["id"], job=FILE, steps=editor))
        assert metrics_of(shown["draft"]["steps"]) - {"big"} == wanted, "as it was made"
        fake.say(block(SMALL_TOO, SERVE))
        gone_on = finish(shop, dict(text="and the smallest", job=FILE, steps=editor, **{"from": draft["id"]}))
        # The reply holds no "top": what it leaves out of the draft gone on
        # from is the reply's doing.
        assert metrics_of(gone_on["draft"]["steps"]) == {"sales", "orders_count", "mean", "low"} | mine, did
        asked = sent(fake)
        assert ("top: MAX" in asked) == ("top" in wanted), did
        assert ("big: MAX" in asked) == bool(mine), did
    fake.say(block(SMALL_TOO, SERVE))
    finish(shop, dict(text="the smallest", job=FILE, steps=editor))
    asked = sent(fake)
    assert ("AVG(amount)" in asked) == ("mean" in metrics_of(editor)), did
    assert ("big: MAX" in asked) == bool(mine), did


# Two sentences a real small model answered with the job itself and with the
# job without its filter.

COUNTED = JOB.replace("metrics: {sales: SUM(amount)}", "metrics: {sales: SUM(amount), orders_count: COUNT(*)}")
AS_IT_IS = block("name: Sales by day\n", TRANSFORM.replace(", title: Paid only", ""), SERVE)
UNFILTERED = block("name: Sales by day\n", """transform:
  daily:
    from: orders
    group_by: order_date
    metrics: {sales: SUM(amount), orders_count: COUNT(*)}
""", SERVE)


def counted(root, fake, reply, text, lang="en", **more):
    return ask(root, fake, reply, text, lang, text_of_job=COUNTED, **more)


@pytest.mark.parametrize("lang, head, tail", [
    ("ko", "AI가 바꾸지 않았어요. 지금 작업이 이미 이렇게 해요:", "다르게 바꾸려면 어떤 단계인지 적어 주세요."),
    ("en", "The AI made no change. This is what the job does now:", "To change it in another way, write which step."),
])
def test_the_job_given_back_is_no_failure_and_is_asked_for_once(shop, fake, lang, head, tail):
    found = counted(shop, fake, AS_IT_IS, "건수도 넣어줘", lang)
    assert (found["state"], found["kind"]) == ("ready", "same"), found
    assert len(fake.seen) == 1
    assert not {"why", "message", "draft"} & set(found)
    text = found["answer"]["text"]
    assert text.startswith(head) and text.endswith(tail), text
    assert "orders_count" in text and "sales.daily" in text
    kept = talk(shop, lang, "talk")["turns"][-1]
    assert (kept["kind"], kept["failed"], kept["answer"]["text"]) == ("same", False, text)


def test_the_draft_given_back_is_said_of_the_draft(shop, fake):
    first = ask(shop, fake, block(AVERAGE, SERVE), "add the mean")
    again = ask(shop, fake, block(AVERAGE, SERVE), "add the mean", **{"from": first["id"]})
    assert again["kind"] == "same", again
    assert "what the draft does now" in again["answer"]["text"] and "mean" in again["answer"]["text"]
    assert again["answer"]["about"] == "draft"


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_careful_default_which_undoes_the_sentence_is_not_preselected(shop, fake, lang):
    found = counted(shop, fake, UNFILTERED, "취소된 주문도 포함해줘", lang)
    assert found["state"] == "ready", found
    draft = found["draft"]
    (asked,) = [q for q in draft["questions"] if q["id"].startswith("keep:")]
    assert asked["selected"] is None and asked["must"] is True
    assert "290" in asked["note"] and "335" in asked["note"], asked["note"]
    assert not draft["unchanged"] and "why" not in found and "no_result" not in draft
    assert draft["changes"]["removed"] and draft["careful"] and not draft["rerun"]
    body = say_to(shop, "x", text_of_job=COUNTED)
    send = dict(id=found["id"], job=body["job"], steps=body["steps"])
    try:
        refused = call(shop, "apply", send)
    except ai_job.State as end:
        refused = dict(state=end.state, message=end.key)
    assert refused["state"] == "refused", refused
    # The talk still has it as a draft which waits after a reload.
    shown = talk(shop, lang, "open", id=found["id"], steps=body["steps"])
    (again,) = [q for q in shown["draft"]["questions"] if q["id"].startswith("keep:")]
    assert again["selected"] is None and again["must"] is True
    kept = call(shop, "choose", dict(id=shown["id"], question=asked["id"], choice="keep"))
    assert kept["draft"]["unchanged"]
    dropped = call(shop, "choose", dict(id=shown["id"], question=asked["id"], choice="drop"))
    assert dropped["draft"]["changes"]["removed"] and not dropped["draft"]["unchanged"]
    assert call(shop, "apply", dict(send, id=shown["id"]))["state"] == "applied"


def test_the_careful_default_stays_where_the_draft_changes_something_else(shop, fake):
    reply = UNFILTERED.replace("COUNT(*)}", "COUNT(*), mean: AVG(amount)}")
    draft = counted(shop, fake, reply, "add the mean")["draft"]
    (asked,) = [q for q in draft["questions"] if q["id"].startswith("keep:")]
    assert asked["selected"] == "keep" and "must" not in asked


def test_a_question_left_open_is_asked_again_by_the_next_sentence(shop, fake):
    first = counted(shop, fake, UNFILTERED, "include the cancelled ones")
    reply = UNFILTERED.replace("COUNT(*)}", "COUNT(*), mean: AVG(amount)}")
    second = counted(shop, fake, reply, "and the mean", **{"from": first["id"]})
    (asked,) = [q for q in second["draft"]["questions"] if q["id"].startswith("keep:")]
    assert asked["selected"] is None and asked["must"] is True, asked
