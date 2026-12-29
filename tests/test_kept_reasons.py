"""What history keeps of a failed step, which a reload shows: names of columns
and the kind of an error, and no value of the data."""

import pytest

from icebrewer import i18n, reasons
from icebrewer.server import list_failure

STEP = {"type": "tidy", "columns": [{"from": "v"}]}
INPUTS = "Inputs: orders (2 rows, 3 columns)"


@pytest.mark.parametrize("where", ["in the table columns", "in the step columns", "in take"])
def test_the_names_of_the_columns_which_there_are_stay(where):
    said = f"Unknown column v {where}, available id, amount"
    assert reasons.reason(STEP, said) == said
    assert "id, amount" in list_failure(said, "ko")


def test_a_first_row_which_stands_for_the_names_is_left_out():
    said = "Unknown column v in the table columns, available 1001, kim@example.com"
    assert reasons.reason(STEP, said) == "Unknown column v"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_kind_of_a_python_error_and_its_inputs_stay(lang):
    kept = reasons.reason({}, f"Python error in code/a.py line 6: IndexError: list index out of range. {INPUTS}")
    assert kept == f"Python error in code/a.py line 6: IndexError: list index out of range. {INPUTS}"
    said = i18n.translate_error(kept, lang)
    assert "IndexError" in said and "orders" in said


def test_the_free_text_of_a_python_error_is_not_kept():
    for text in ("KeyError: 'secret-value'", "ValueError: bad amount 4111-1111 for kim"):
        kept = reasons.reason({}, f"Python error in code/a.py line 3: {text}. {INPUTS}")
        kind = text.split(":")[0]
        assert kept == f"Python error in code/a.py line 3: {kind}. {INPUTS}"
    # A text which only looks like the end of the sentence.
    forged = f"Python error in code/a.py: ValueError: x. Inputs: hunter2. {INPUTS}"
    assert "hunter2" not in reasons.reason({}, forged)


def test_a_few_of_the_names_are_kept_and_no_key_among_them():
    said = "Unknown column v in take, available a, b, sk_live_abcdefgh12345, c, d, e, f"
    kept = reasons.reason(STEP, said)
    assert kept == "Unknown column v in take, available a, b, c, d, e, (+2)"
