"""The forms of a secret through the three places which must agree: saving a
draft, the change history and the YAML beside the flow."""

import pytest

from icebrewer import drafts, job_history
from icebrewer.yaml_view import shown

S = "s3cr3t-value"
SOURCE = "collect:\n  a: x.csv\n"
SETTING = "transform:\n  p:\n    from: a\n    settings: {%s: s3cr3t-value}\n"
FORMS = {
    "quoted in a connection": "collect:\n  a: {db: \"host=h password='%s'\", query: select 1}\n" % S,
    "bare in a connection": "collect:\n  a: {db: 'host=h password=%s', query: select 1}\n" % S,
    "in an address": "collect:\n  a: {db: 'postgres://me:%s@h/x', query: select 1}\n" % S,
    "comment with a note": SOURCE + "# api_key: %s  # the old one\n" % S,
    "comment in a list": SOURCE + "# - password: %s\n" % S,
    "comment after a value": "collect:\n  a: x.csv  # password: %s\n" % S,
    "in a $$ text of SQL": (
        "transform:\n  p:\n    from: a\n    sql: |\n      SELECT * FROM dblink($$\n"
        "        host=h password=%s\n      $$, 'select 1') t\n" % S
    ),
    "in SQL": "transform:\n  p:\n    from: a\n    sql: |\n      SELECT * FROM a WHERE password = '%s'\n" % S,
}


# Settings which may hold a key, though a column may well have such a name.
# Saving and the history refuse what they did before, and showing hides all.
@pytest.mark.parametrize(
    "name", ["apiToken", "access_key", "clientSecret", "api-key", "DbPassword", "secretAccessKey"]
)
def test_settings_which_name_a_key_are_hidden(name):
    text = SETTING % name
    view, _, hidden = shown(text)
    assert S not in view and hidden == 1, view
    settings = {"settings": {name: S}}
    if name in ("clientSecret", "api-key", "secretAccessKey"):
        with pytest.raises(drafts.Error):
            drafts.inspect(settings)
    else:
        drafts.inspect(settings)


@pytest.mark.parametrize("text", FORMS.values(), ids=FORMS)
def test_what_is_refused_is_not_shown(text):
    from icebrewer.pipeline import codec

    # Saving: the text as it was opened, or the settings of the steps.
    read = codec().load(text)
    refused = bool(drafts.SECRET.search(text))
    if not refused:
        with pytest.raises(drafts.Error):
            drafts.inspect({"settings": read["transform"]["p"]["settings"]})
    assert job_history.holds_secret("orders.yaml", text)
    view, _, hidden = shown(text)
    assert S not in view and hidden == 1, view
    codec().load(view)


def test_names_of_columns_and_metrics_and_parts_of_sql_stay():
    text = (
        "collect:\n  a: x.csv\n"
        "transform:\n"
        "  s:\n    from: a\n    group_by: token\n"
        "    metrics: {password: sum(n), api_key: count(*), max_tokens: max(n)}\n"
        "  q:\n    from: s\n"
        "    settings: {max_tokens: 5, password_column: pw}\n"
        "    sql: SELECT s.password, s.token FROM s JOIN a ON a.token = s.token\n"
        "# the password is read from the environment\n"
        "serve:\n  qa.out: {from: q, mode: upsert, key: password}\n"
    )
    assert shown(text)[::2] == (text, 0)


@pytest.mark.parametrize(
    "written",
    [
        "secret = lower('hunter2')",
        "token = ('hunter2abc9')",
        "secret = CAST('hunter2' AS VARCHAR)",
        "secret = upper(trim('hunter2'))",
        "api_key IN (lower('hunter2'))",
        "secret = /* the key */ 'hunter2'",
        "secret = -- the key\n  'hunter2'",
        "secret /* a */ = 'hunter2'",
        "lower(secret) = 'hunter2'",
        "cast(secret as varchar) = 'hunter2'",
        "lower('hunter2') = secret",
    ],
)
def test_a_secret_behind_a_function_or_a_comment_is_not_recorded(written):
    query = f"SELECT * FROM a WHERE {written}\n"
    assert job_history.holds_secret("q.sql", query)
    block = "".join(f"      {line}\n" for line in written.split("\n"))
    job = "collect: {a: a.csv}\ntransform:\n  f:\n    from: a\n    filter: |\n" + block
    assert job_history.holds_secret("job.yaml", job)


@pytest.mark.parametrize(
    "written",
    [
        "secret = lower(other)",
        "secret = replace(other, ' ', '')",
        "token = lower('BTC')",
        "secret = cast(x as text)",
        "secret = (select x from t where y = 'abc')",
        "secret = /* c */ other",
    ],
)
def test_a_column_behind_a_function_is_still_recorded(written):
    assert not job_history.holds_secret("q.sql", f"SELECT * FROM a WHERE {written}\n")


@pytest.mark.parametrize("name", ["notify_url", "alert", "callback_url", "on_alert_to"])
def test_an_address_which_is_sent_to_is_not_recorded(name):
    # Neither a known host nor "hook": the name of the setting says what it is.
    text = SETTING.replace("%s: s3cr3t-value", "%s: '%s'")
    address = "https://bus.example.invalid/in/T0aB9/Zq9xKw7Lm2Pd4Rt8Vy1Nc"
    assert job_history.holds_secret("job.yaml", SOURCE + text % (name, address))
    plain = "https://bus.example.invalid/notify/guide"
    assert not job_history.holds_secret("job.yaml", SOURCE + text % (name, plain))
    assert not job_history.holds_secret("job.yaml", SOURCE + text % ("source", address))


@pytest.mark.parametrize(
    "name", ["password_field", "passwordField", "passwordColumn", "tokenFields"]
)
def test_a_setting_which_names_a_column_is_no_secret(name):
    text = SOURCE + SETTING.replace(S, "user_pw") % name
    assert not job_history.holds_secret("job.yaml", text)
    assert shown(text)[0] == text


@pytest.mark.parametrize(
    "written",
    ["'abc' as api_key", "'hunter2' AS \"password\"", "lower('abc') as client_secret"],
)
def test_a_text_which_is_named_as_a_secret_is_not_recorded(written):
    query = f"SELECT {written} FROM a\n"
    assert job_history.holds_secret("q.sql", query)
    job = "collect: {a: a.csv}\ntransform:\n  f:\n    from: a\n    sql: |\n      "
    assert job_history.holds_secret("job.yaml", job + query)


@pytest.mark.parametrize(
    "written",
    [
        "key_col as api_key",
        "lower(key_col) as api_key",
        "cast('abc' as varchar) as label",
        "'BTC' as token",
        "'***' as password",
        "'' as password",
    ],
)
def test_a_column_which_is_named_as_a_secret_is_recorded(written):
    assert not job_history.holds_secret("q.sql", f"SELECT {written} FROM a\n")
