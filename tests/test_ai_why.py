"""Why a request ended without a draft: every way has its own sentence in both
languages, and no sentence of an engine or of a parser gets to the person."""

import json
import re
from pathlib import Path

import pytest

from icebrewer import ai_draft, ai_history, ai_mend, ai_why
from icebrewer.i18n import strings

CODE = Path(__file__).resolve().parents[1] / "icebrewer"
WORDS = dict(
    step="paid", name="orders", what="city", mode="upsert", word="CROSS", table="sales.x",
    steps="a, b", band="transform", place="x", left="a", lefts="b", right="c", rights="d",
    limit=8, seconds=180, status=503, host="h:1", model="m", file="x.csv", source="x.csv",
    column="city", error="Traceback: ValueError", text="raw words", count=3,
)


def used(prefixes):
    found = set()
    for path in CODE.glob("*.py"):
        if path.name != "ai_why.py":
            found |= set(re.findall(rf'"((?:{prefixes})\w*)"', path.read_text(encoding="utf-8")))
    return found


def test_every_way_of_the_code_has_an_entry():
    # A new end or refusal fails here until it has a sentence.
    keys = strings("en")
    refusals = {k for k in used("aiWhy") if k in keys} | {k for k in keys if k.startswith("aiWhy")}
    refusals -= {"aiWhyTitle", "aiWhyRows", "aiWhyResult", "aiWhyAnswer", "aiWhyTried"}  # Words of a draft.
    refusals = {k for k in refusals if not k.endswith("_")}
    assert refusals - set(ai_why.REFUSALS) == set()
    ends = {k for k in used("aiJob") if k in keys} | set(re.findall(
        r'"(connAI\w+)"', (CODE / "ai_client.py").read_text(encoding="utf-8")))
    assert ends - set(ai_why.ENDS) == set()


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_every_way_says_its_four_answers(lang):
    for key in ai_why.ENDS:
        words = {k: v for k, v in WORDS.items() if k != "what"}
        found = ai_why.explain(lang, key, words)
        # A draft which changes nothing has Apply and Discard beside it.
        assert found["what"] and found["whose_text"], key
        assert found["actions"] or key == "aiJobUnchanged", key
        assert not re.search(r"\{|Traceback|raw words", found["what"]), (key, found["what"])
    for key in ai_why.REFUSALS:
        reason = ai_draft.Rejected("x", key, **WORDS)
        found = ai_why.explain(lang, "aiJobRefused", {}, tries=[dict(answer="a", reasons=[reason])])
        assert found["what"] == found["tries"][0]["reason"] or found["what"].rstrip(".") == found["tries"][0]["reason"]
        assert "{" not in found["what"], (key, found["what"])


ENGINE_SENTENCES = [
    "paid: Schema error: No field named city. Valid fields are orders.amount, orders.status.",
    "paid: Error during planning: Invalid function 'strftime'.\nDid you mean 'to_char'?",
    "paid: Arrow error: Cast error: Cannot cast string 'SECRETVALUE' to value of Int64 type",
    "daily: transform.combined: Expected exactly one of filter, dedupe, join, union, sql, group_by, split, embed, python",
    "Block 1: transform.x: Expected exactly one of filter, dedupe",
    "paid: Execution error: SECRETVALUE something nobody has thought of",
    "joined: Unknown key: customer_id",
    "paid: External error: Divide by zero error",
    "out: Duplicate key in upsert: ['SECRETVALUE']",
    "serve.a.b: mode must be one of append, overwrite",
]


@pytest.mark.parametrize("lang", ["ko", "en"])
@pytest.mark.parametrize("sentence", ENGINE_SENTENCES)
def test_no_sentence_of_an_engine_gets_through(lang, sentence):
    reason = ai_draft.Rejected(sentence)
    if sentence.startswith("Block"):
        reason.block, reason.inner = 0, ai_draft.Rejected(sentence.partition(": ")[2])
    found = ai_why.explain(lang, "aiJobRefused", {}, tries=[dict(answer="", reasons=[reason])])
    said = " ".join([found["what"], *(t["reason"] for t in found["tries"])])
    assert not re.search(
        r"SECRETVALUE|Expected|Block|transform\.|serve\.|(?i:error|field named|schema)|Did you mean|[`\[]", said
    ), said
    # Nothing is known of a step the person has not seen.
    assert not re.search(r"\b(paid|daily|combined|joined|out)\b", said), said


def test_the_last_ten_requests_are_kept_hidden_and_cleared(tmp_path):
    secret = "ghp_" + "a1B2c3D4" * 5
    for i in range(12):
        ai_history.add(tmp_path, "job.yaml", request=f"{i} {secret}", mode="change_job",
                       model="m", state="refused", reason=dict(ko="이유", en="why"))
    items = ai_history.items(tmp_path, "job.yaml", "ko")
    assert len(items) == 10 and items[0]["request"].startswith("11") and items[0]["reason"] == "이유"
    assert secret not in (tmp_path / ai_history.FILE).read_text(encoding="utf-8")
    ai_history.clear(tmp_path, "job.yaml")
    assert ai_history.items(tmp_path, "job.yaml", "ko") == []
    assert json.loads((tmp_path / ai_history.FILE).read_text()) == {}


@pytest.mark.parametrize("written, read", [
    ("strftime(order_date, '%Y-%m')", "to_char(CAST(order_date AS TIMESTAMP), '%Y-%m')"),
    ("DATE_FORMAT(o.day, '%Y')", "to_char(CAST(o.day AS TIMESTAMP), '%Y')"),
    ("monthof(order_date)", "date_trunc('month', CAST(order_date AS TIMESTAMP))"),
    ("year(order_date)", "date_trunc('year', CAST(order_date AS TIMESTAMP))"),
    ("left(order_date, 7)", "to_char(CAST(order_date AS TIMESTAMP), '%Y-%m')"),
    ("left(name, 7)", "left(name, 7)"),
])
def test_a_date_function_of_another_database_is_read_and_said(written, read):
    reply = f"```yaml\ntransform:\n  a:\n    from: orders\n    group_by: {{m: \"{written}\"}}\n    metrics: {{n: COUNT(*)}}\n```"
    text, said = ai_mend.reply(reply, True)
    assert read in text.replace("\n", " ").replace("''", "'")
    assert bool(said) is (read != written)


def test_two_things_in_one_step_are_two_steps_only_in_a_whole_job():
    reply = "```yaml\ntransform:\n  a: {from: orders, filter: 'x > 1', metrics: {n: COUNT(*)}}\n```"
    text, said = ai_mend.reply(reply, True)
    assert "a_rows" in text and [k for k, _ in said] == ["aiMendTotal", "aiMendSplit"]
    text, said = ai_mend.reply(reply, False)
    assert "a_rows" not in text and [k for k, _ in said] == ["aiMendTotal"]


def test_no_sentence_hangs_a_particle_on_a_name():
    for key, text in strings("ko").items():
        if key.startswith(("aiY", "aiAsk", "aiMend", "aiNear", "aiJobAlready")):
            assert not re.search(r"\((은|는|이|가|을|를)\)|\}(은|는|이|가|을|를|와|과)(?![가-힣])", text), (key, text)
