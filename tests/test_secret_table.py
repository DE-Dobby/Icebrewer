"""One table of what a job may say near the name of a secret, through a draft,
Save, the change history, the kept versions and the YAML beside the flow. The
history can be sent to another computer, so it is the strictest of these."""

import pytest

from history_fake import git, isolate, project, save
from icebrewer import drafts, job_history, job_versions
from icebrewer.yaml_view import shown

V = "Zq9xKw7Lm2"
ADDRESS = "0x" + "a1B2c3D4e5" * 4


def query(text):
    return (
        "collect:\n  a:\n    connection: shop\n    query: |-\n"
        f"      {text}\nserve:\n  s.t: {{from: a, mode: overwrite}}\n"
    )


def filtered(text):
    return (
        "collect:\n  a: a.csv\ntransform:\n  p:\n    from: a\n    filter: |-\n"
        f"      {text}\nserve:\n  s.t: {{from: p, mode: overwrite}}\n"
    )


PYTHON = "collect:\n  a: a.csv\ntransform:\n  p:\n    from: a\n    python: code/s.py\n"

# What the history refuses; then whether Save keeps the draft and the version.
REFUSED = {
    # A text in double quotes, as MySQL reads it.
    "mysql password": (query(f'select * from u where password = "{V}"'), False),
    "mysql connection": (query(f'select * from t where dsn = "host=h password={V}"'), False),
    # Where the reading of SQL is not certain, or the word stands in a text.
    "apostrophe in a name": (query(f"""select "it's" from a where c = 'password={V}'"""), False),
    "backslash quote": (query(f"""select 1 from t where a = 'x\\'y' and b = 'password={V}'"""), False),
    "hash comment": (query(f"select 1 from t where 1=1 # password={V}"), False),
    "nested comment": (query(f"select 1 /* /* */ password={V} */ from t"), False),
    "nested comment in a filter": (filtered(f"id > 0 /* /* */ password={V} */"), False),
    "text in a yaml quote": (
        "collect:\n  a: a.csv\ntransform:\n  p:\n    from: a\n"
        f"    filter: 'c = ''password={V}'''\n",
        False,
    ),
    # A quoted text compared with a name which is not "token". Save never
    # refused most of these names.
    "secret_key": (filtered(f"secret_key = '{V}'"), True),
    "private_key": (filtered(f"private_key = '{V}'"), True),
    "access_key": (filtered("access_key = 'x'"), True),
    "apiToken": (filtered("apiToken = 'x'"), True),
    "user_password": (filtered(f"user_password = '{V}'"), True),
    "other than": (filtered(f"secret <> '{V}'"), True),
    "one of": (filtered(f"secret in ('{V}')"), True),
    "like": (filtered(f"passwd like '{V}%'"), True),
    # Double quotes may hold a text, so this is one compared with "access_key".
    "quoted before a column": (query('select 1 from t where "password" = access_key'), True),
    "text first": (filtered(f"'{V}' = a.secret"), True),
    "a quote in the text": (filtered(f"""secret = '{V}"x'"""), True),
    # A column "token" compared with what looks like a key.
    "token": (filtered(f"token = '{V}'"), True),
    "api_token": (filtered(f"api_token = '{V}'"), True),
    "long token": (filtered(f"token = '{'a' * 21}'"), True),
    "token with other signs": (filtered("token = 'sk_live_1'"), True),
    "token among words": (filtered(f"token in ('USDT', '{V}')"), True),
    "token in a query": (query(f"update a set token='{V}'"), True),
}
# Names of credentials, not of columns: refused however short the value is.
REFUSED.update(
    {
        f"{name} is a credential": (filtered(f"{name} = 'USDT'"), name != "access_token")
        for name in (
            "access_token", "refresh_token", "auth_token", "api_token", "bearer_token",
            "session_token", "id_token", "secret_token", "shop_access_token",
            "private_token", "personal_token", "deploy_token", "bot_token",
            "csrf_token", "jwt_token", "oauth_token", "client_token",
        )
    }
)
REFUSED["a credential among the tokens"] = (filtered("auth_token in ('a1')"), True)

def written(value):
    """A job whose filter YAML writes as ``value``."""
    return (
        "collect:\n  a: a.csv\ntransform:\n  p:\n    from: a\n"
        f"    filter: {value}\nserve:\n  s.t: {{from: p, mode: overwrite}}\n"
    )


def twice(text):
    """In single quotes of YAML, where a quote is written twice."""
    return "'" + text.replace("'", "''") + "'"


# Every way in which YAML writes a text, with the line which holds the value.
QUOTING = {
    "single quotes": (written(twice(f"secret = '{V}'")), 6),
    "single quotes, a token": (written(twice(f"token = '{V}'")), 6),
    "double quotes": (written('"secret = \\"' + V + '\\""'), 6),
    "a coded quote": (written('"secret = \\x27' + V + '\\x27"'), 6),
    "over two lines": (written(twice(f"id > 0 and\n      secret = '{V}'")), 7),
    "literal block": (written(f"|\n      id > 0 and\n      secret = '{V}'"), 8),
    "folded block": (written(f">-\n      id > 0 and secret\n      = '{V}'"), 8),
    "plain": (written(f"secret = '{V}'"), 6),
}


# What is a name of a column or plain data: recorded, and saved.
RECORDED = {
    "two columns": filtered("a.password = b.password"),
    "another column": filtered("password = password_hash"),
    "two columns in a query": query('select 1 from t where password = access_key'),
    "a coin": filtered("token = 'USDT'"),
    "coins": filtered("from_token in ('WETH', 'usdc.e')"),
    "other token columns": filtered("base_token = 'USDT' and reward_token = 'ARB' and paid_token = 'x'"),
    "a contract": filtered(f"token = '{ADDRESS}'"),
    "a name as a key": "collect:\n  a: {path: a.csv, types: {password: text, secret_key: text}}\n",
    "a step as a key": "collect:\n  password: a.csv\nserve:\n  token.secret: {from: password, mode: overwrite}\n",
    "data in quotes of YAML": written(twice("token = 'USDT' and a.password = b.password")),
    "data in double quotes of YAML": written('"from_token in (\\"WETH\\")"'),
    "metrics": (
        "collect:\n  a: a.csv\ntransform:\n  p:\n    from: a\n    group_by: n\n"
        "    metrics: {password: count(*), secret: max(token)}\n"
    ),
}
# Settings and comments which the panel once showed.
HIDDEN_ONLY = {
    "settings columns": PYTHON + f"    settings:\n      columns:\n        token: {V}\n",
    "commented block": f"collect:\n  a: a.csv\n#  password: |\n#    {V}\n",
}


@pytest.mark.parametrize("text, kept", REFUSED.values(), ids=REFUSED)
def test_the_history_refuses_and_the_panel_hides(text, kept, tmp_path, monkeypatch):
    assert job_history.secret_line("job.yaml", text) is not None
    view = shown(text)[0]
    for value in (V, "'x'", "'USDT'", "'a1'", "a" * 21, "sk_live_1"):
        assert value not in view or value not in text, view
    assert job_versions.keep(tmp_path, text) == ("kept" if kept else "secret")
    if kept:
        drafts.inspect({"base": text})
    else:
        with pytest.raises(drafts.Error):
            drafts.inspect({"base": text})
    isolate(monkeypatch, tmp_path)
    root = project(tmp_path / "project", text=text)
    save(root)
    assert job_history.status(root)["refused"] == {"daily": "daily.yaml"}
    if (root / ".git").exists():
        assert text not in git(root, "log", "--all", "-p", check=False)


@pytest.mark.parametrize("text", RECORDED.values(), ids=RECORDED)
def test_a_name_and_plain_data_are_recorded(text, tmp_path, monkeypatch):
    assert job_history.secret_line("job.yaml", text) is None
    assert job_versions.keep(tmp_path, text) == "kept"
    drafts.inspect({"base": text})
    isolate(monkeypatch, tmp_path)
    root = project(tmp_path / "project", text=text)
    save(root)
    assert "daily.yaml" in git(root, "log", "--all", "-p")


@pytest.mark.parametrize("text", HIDDEN_ONLY.values(), ids=HIDDEN_ONLY)
def test_the_panel_hides_it(text):
    assert V not in shown(text)[0]


@pytest.mark.parametrize("path", ["code/step.py", "code/step.sql"])
def test_a_password_which_starts_with_a_bracket(path):
    assert job_history.secret_line(path, f'c = "host=h password=[{V}"\n')


@pytest.mark.parametrize("text, line", QUOTING.values(), ids=QUOTING)
def test_a_value_as_yaml_reads_it_is_refused_with_its_line(text, line):
    assert job_history.secret_line("job.yaml", text) == line
    assert V not in shown(text)[0]
    # Saving reads the file as it did, so no job of 0.3.0 is refused anew.
    if not drafts.SECRET.search(text):
        drafts.inspect({"base": text})


STEP = "collect:\n  a: a.csv\ntransform:\n  p:\n    from: a\n    python: code/s.py\n"
OUT = "serve:\n  s.t: {from: p, mode: overwrite}\n"
# Where a job file gives a value to a setting, with the name of the setting.
SETTINGS = {
    **{
        f"a step, {name}": STEP + "    settings:\n      %s: VALUE\n" + OUT
        for name in (
            "password", "api_token", "secret_key", "private_key", "deploy_token",
            "access_key", "clientSecret", "apiKey", "db_password", "credentials",
        )
    },
    "a step, flow": STEP + "    settings: {%s: VALUE}\n" + OUT,
    "a step, a list": STEP + "    settings:\n      %s: [VALUE]\n" + OUT,
    "a step, a map": STEP + "    settings:\n      %s:\n        value: VALUE\n" + OUT,
    "a step, a map named columns": STEP + "    settings:\n      columns:\n        %s: VALUE\n" + OUT,
    "a step, a key": STEP + "    settings:\n      %s: VALUE\n" + OUT,
    "options of a file": "collect:\n  a:\n    path: a.csv\n    %s: VALUE\n",
    "headers": "collect:\n  a:\n    path: a.csv\n    headers:\n      %s: VALUE\n",
    "a connection": "collect:\n  a:\n    connection:\n      %s: VALUE\n    query: select 1\n",
    "notify": "notify:\n  to: hook\n  %s: VALUE\n",
    "retry": "retry:\n  times: 1\n  %s: VALUE\n",
}
NAMED = {
    "a step, flow": "secret_key", "a step, a list": "api_token", "a step, a map": "secret",
    "a step, a map named columns": "api_token", "a step, a key": "private_key",
    "options of a file": "api_token", "headers": "X-Api-Key", "a connection": "secret_key",
    "notify": "deploy_token", "retry": "private_key",
}


@pytest.mark.parametrize("quote", ["", "'"], ids=["plain", "quoted"])
@pytest.mark.parametrize("case", SETTINGS)
def test_a_setting_is_refused_and_hidden(case, quote):
    name = NAMED.get(case) or case.split(", ")[1]
    text = (SETTINGS[case] % name).replace("VALUE", f"{quote}{V}{quote}")
    line = next(n for n, found in enumerate(text.split("\n"), 1) if V in found)
    assert job_history.secret_line("job.yaml", text) == line, text
    view = shown(text)[0]
    assert V not in view, view
    # Draft and Save go on as before.
    if not drafts.SECRET.search(text):
        drafts.inspect({"base": text})


def test_settings_which_are_no_secret_are_recorded():
    text = (
        STEP
        + "    settings: {token: USDT, max_tokens: 500, token_limit: 100, "
        "password_column: pw, api_token: null, secret: false, key: id}\n"
        + OUT
        + "notify:\n  to: hook\n  on: [failure]\nretry: {times: 3}\n"
    )
    assert job_history.secret_line("job.yaml", text) is None


def test_an_address_to_notify_is_refused():
    text = "notify:\n  to: https://hooks.example/T0/B0/Zq9xKw7Lm2\n  on: [failure]\n"
    assert job_history.secret_line("job.yaml", text) == 2
    assert V not in shown(text)[0]


def test_a_text_named_like_a_secret_is_refused():
    text = query(f"SELECT '{V}' AS password FROM t")
    assert job_history.secret_line("job.yaml", text) == 5
    assert V not in shown(text)[0]


R = "T0ABCD123/B0EFGH456/Zq9xKw7Lm2Zq9xKw7Lm2abcd"
# Forms which say nothing by the name alone, written plain or in quotes.
MORE = {
    "a slack hook": ("webhook_url", f"https://hooks.slack.com/services/{R}"),
    "a hook under any name": ("target", f"https://hooks.slack.com/services/{R}"),
    "another hook": ("webhook", f"https://example.invalid/in/{V}{V}"),
    "an account key": ("storage", f"AccountName=a;AccountKey={V}{V}==;x=1"),
    "a shared access key": ("bus", f"Endpoint=sb://h/;SharedAccessKey={V}{V}="),
    "pass": ("pass", V),
    "smtp_pass": ("smtp_pass", V),
    "passphrase": ("passphrase", V),
    "a number as pass": ("pass", "12345678"),
    "auth": ("auth", V),
}


@pytest.mark.parametrize("quote", ["", "'"], ids=["plain", "quoted"])
@pytest.mark.parametrize("name, value", MORE.values(), ids=MORE)
def test_more_forms_of_a_setting(name, value, quote):
    text = STEP + f"    settings:\n      {name}: {quote}{value}{quote}\n" + OUT
    assert job_history.secret_line("job.yaml", text) == 8
    view = shown(text)[0]
    assert value not in view and V not in view, view
    if not drafts.SECRET.search(text):
        drafts.inspect({"base": text})


def test_names_and_values_like_them_are_recorded():
    text = (
        "collect:\n  pass: a.csv\n  auth: {path: a.csv, types: {passphrase: text}}\n"
        "transform:\n  p:\n    from: pass\n    python: code/s.py\n"
        "    settings: {auth: basic, use_auth: true, proxy_auth: none, first_pass: false, "
        "compass: north, bypass: all, oauth: google, docs: 'https://example.invalid/webhooks/guide', "
        "file: 'https://example.invalid/data/2026-01-01-orders-export.csv'}\n"
        "serve:\n  auth.pass: {from: p, mode: overwrite}\n"
    )
    assert job_history.secret_line("job.yaml", text) is None
    assert shown(text)[0] == text
