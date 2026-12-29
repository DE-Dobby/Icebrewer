"""Nothing which saving or the change history refuses is in the YAML beside the
flow or in what is copied from it. The texts are those of the tests of the
refusals themselves, each written into the places a job has for a text. Those of the drafts and of
the kept versions are listed here, as they stand inside their tests."""

import json

import pytest

import test_history_repairs
import test_job_history
import test_review_inside
import test_secret_forms
from icebrewer import drafts
from icebrewer.pipeline import codec
from icebrewer.privacy import HIDDEN
from icebrewer.secret_forms import SECRET, blind_job, places
from icebrewer.yaml_view import shown

# The values which those texts keep secret.
SECRETS = [
    "hunter2", "hunter22", "sensitive", "a b c d", "correct horse battery", "abcd1234",
    "abc123", "abcdefgh12345678", "s3cr3t-value", "open sesame", "abcd1234efgh",
    "ghp_abcdefghijklmnopqrstuvwxyz0123", "AKIAABCDEFGHIJKLMNOP", "me:pw@",
]


def cases(test):
    mark = next(m for m in test.pytestmark if m.name == "parametrize")
    return [c[0] if isinstance(c, tuple) else c for c in mark.args[1]]


LINES = [
    *cases(test_history_repairs.test_where_a_secret_is),
    *cases(test_review_inside.test_a_password_written_into_code_is_not_recorded),
    *(line.strip() for line in cases(test_job_history.test_no_secret_gets_into_a_record)),
    *(code for code in cases(test_job_history.test_secrets_in_code_files) if "os.environ[" not in code and "{user}" not in code),
    # Those of the drafts, the kept versions and a review.
    "password=sensitive",
    "SELECT 'postgres://me:sensitive@here'",
    "mysql://me:sensitive@here",
    "s3://me:sensitive@bucket/object",
    "# password: hunter2",
    "password=hunter2",
    "password: hunter2",
    "api_key = abcd1234efgh",
    "apiToken: abcd1234efgh",
    "password='open sesame'",
    "password: correct horse battery",
    "sig=abcd1234",
]
A = "collect:\n  a: x.csv\n"
STEP = A + "transform:\n  s:\n    from: a\n"


def block(text, first, last=""):
    return "".join(f"      {first}{line}{last}\n" for line in text.strip().split("\n"))


def quoted(text):
    return json.dumps(text)


PLACES = {
    "a line comment of SQL": lambda t: STEP + "    sql: |\n      SELECT 1 FROM a\n" + block(t, "-- "),
    "a block comment of SQL": lambda t: STEP + "    sql: |\n      SELECT 1 FROM a\n" + block(t, "/* ", " */"),
    "a comment on one line": lambda t: STEP + f"    sql: {quoted('SELECT 1 FROM a -- ' + ' '.join(t.split()))}\n",
    "a filter": lambda t: STEP + f"    filter: {quoted('n > 0 -- ' + ' '.join(t.split()))}\n",
    "a comment of the file": lambda t: A + "".join(f"# {line}\n" for line in t.strip().split("\n")),
}
FILES = {
    **{f"form {name}": text for name, text in test_secret_forms.FORMS.items()},
    **{
        f"{place} {number}": make(line)
        for number, line in enumerate(LINES)
        for place, make in PLACES.items()
    },
    "settings sig": STEP + "    settings: {sig: abcd1234}\n",
    "value on the next line": STEP + "    sql: |\n      SELECT 1 -- password:\n      hunter2\n",
}


@pytest.mark.parametrize("text", FILES.values(), ids=FILES)
def test_no_secret_is_shown_or_copied(text):
    view, _, hidden = shown(text)
    # The page copies this very text.
    for secret in SECRETS:
        assert secret not in view, view
    assert hidden or not any(secret in text for secret in SECRETS), view
    assert not list(places(view, HIDDEN, blind_job)), view
    codec().load(view)


def test_what_saving_allows_stays():
    text = (
        STEP
        + "    sql: |\n      -- the password is in the settings\n"
        "      SELECT s.password FROM a s WHERE s.password = s.password_hash\n"
        "  q:\n    from: s\n    filter: password = other_column\n"
    )
    assert not SECRET.search(blind_job(text))
    drafts.inspect({"base": text})
    assert shown(text)[::2] == (text, 0)
