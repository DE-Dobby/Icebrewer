# ruff: noqa: F811  (fixtures of test_ai_job)
"""Hidden values which are put back, secrets typed into a request, a request to
delete stored rows, and the examples which are offered."""

import json

import pytest
from test_ai_job import (  # noqa
    ANSWER, SERVE, TRANSFORM, block, call, create, fake, finish, job_body, sent, shop,
)

from icebrewer import ai_history
from icebrewer.ai_privacy import Hidden


def test_a_hidden_value_which_is_put_back_is_not_sent(shop, fake):
    found = call(shop, "start", create("Leave out HIDDEN_1 and HIDDEN_2"), "ko")
    assert found["state"] != "waiting" and not fake.seen, found
    assert "HIDDEN_1, HIDDEN_2" in found["message"], found


def test_a_draft_with_a_name_nothing_stands_for_is_not_ready(shop, fake):
    fake.say(ANSWER.replace("'paid'", "'HIDDEN_1'"))
    found = finish(shop, create())
    assert found["state"] == "refused", found
    assert found["why"]["code"] == "hiddenLeft", found


def test_a_job_which_holds_such_a_name_is_not_offered_again(shop, fake):
    fake.say(block(TRANSFORM.replace("'paid'", "'HIDDEN_3'").replace("SUM(amount)", "MAX(amount)"), SERVE))
    text = """name: Daily
collect:
  orders: orders.csv
transform:
  paid: {from: orders, filter: "status = 'HIDDEN_3'"}
serve:
  sales.daily: {from: paid, mode: overwrite}
"""
    found = finish(shop, job_body(shop, "change_job", "Sum by day", text=text))
    assert found["state"] != "ready", found


@pytest.mark.parametrize("request_, value", [
    ("password=hunter2abc and total by day", "hunter2abc"),
    ("PASSWD: 'two words here' total by day", "two words here"),
    ("pwd = s3cr3t; total by day", "s3cr3t"),
    ('"client_secret": "abc-def" total by day', "abc-def"),
    ("api key: k9k9k9 total by day", "k9k9k9"),
    ("API_KEY=k9k9k9 total by day", "k9k9k9"),
    ("access_token=zzz111 total by day", "zzz111"),
    ("비밀번호: qwer1234 total by day", "qwer1234"),
    ("암호=qwer1234 total by day", "qwer1234"),
    ("토큰：qwer1234 total by day", "qwer1234"),
])
def test_a_typed_secret_reaches_neither_the_model_nor_the_history(shop, fake, request_, value):
    fake.say(block(TRANSFORM.replace("SUM(amount)", "SUM(amout_x)"), SERVE), ANSWER)
    finish(shop, create(request_))
    assert len(fake.seen) == 2
    for number in (0, 1):
        assert value not in sent(fake, number) and "HIDDEN_1" in sent(fake, number)
    kept = (shop / ai_history.FILE).read_text(encoding="utf-8")
    assert value not in kept and "HIDDEN_1" in kept


@pytest.mark.parametrize("words", [
    "비밀번호 열 빼줘", "token 별로 합계", "password 열은 빼고", "암호: 열 빼줘",
    "Count the tokens: by day", "secret santa list by day",
])
def test_ordinary_words_are_sent_as_they_are(words):
    hidden = Hidden()
    hidden.typed(words)
    assert hidden.hide(words) == words


NO_TABLE = block("transform:\n", "  x: {from: orders, filter: \"amount < 0\"}\n")


@pytest.mark.parametrize("request_", [
    "테이블에 있는 거 다 지워줘", "저장된 데이터 전부 삭제해줘", "Delete all rows in the sales.daily table",
])
def test_deleting_stored_rows_is_said_to_be_impossible(shop, fake, request_):
    fake.say(NO_TABLE)
    found = finish(shop, job_body(shop, "change_job", request_), "ko")
    assert found["why"]["code"] == "cannotDelete", found
    assert "지우지 못해요" in found["why"]["what"] and len(found["why"]["guide"]) == 2
    assert found["why"]["actions"][0]["kind"] == "open"


@pytest.mark.parametrize("request_", ["테이블에서 열 하나 지워줘", "중복 행 지워줘", "Remove the city column from the table"])
def test_taking_something_out_of_the_rows_is_another_thing(shop, fake, request_):
    fake.say(NO_TABLE)
    found = finish(shop, job_body(shop, "change_job", request_))
    assert found["why"]["code"] != "cannotDelete", found


def test_examples_are_of_the_files_of_the_job(shop, fake):
    (shop / "seen.csv").write_text("updated_at,price\n2026-01-01 10:00:00,3\n")
    (shop / "daily.yaml").write_text("name: x\ncollect:\n  orders: orders.csv\n")
    body = job_body(shop, "change_job", "", text="""name: Daily
collect:
  orders: orders.csv
  seen: seen.csv
serve:
  sales.daily: {from: orders, mode: overwrite}
""")
    found = call(shop, "examples", body)["examples"]
    said = json.dumps(found)
    assert found and "city" not in said and "updated_at" not in said, found
    # A total takes both of its columns from one file.
    assert not any("amount by price" in x or "price by status" in x for x in found), found
