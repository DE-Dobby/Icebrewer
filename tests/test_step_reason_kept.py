"""What history keeps of a SQL step which failed. An error of planning is made
from names and types before a row is read, so it is kept, without the texts it
quotes. An error of a row's value is not kept: it is shown at the run."""

import pytest

from icebrewer import reasons
from icebrewer.i18n import translate_error

STEP = dict(type="filter", inputs=["chain.txs"], condition="height > name")


def planning(text):
    return f"DataFusion error: Error during planning: {text}"


def test_a_planning_error_is_kept_with_its_reason():
    kept = reasons.reason(STEP, planning("failed to resolve schema: chain"))
    assert kept == "SQL error in this step: failed to resolve schema: chain"
    assert translate_error(kept, "ko") == "이 단계의 SQL 오류: failed to resolve schema: chain"


def test_a_planning_error_keeps_types_and_drops_literals():
    kept = reasons.reason(
        STEP,
        planning(
            "Cannot infer common argument type for comparison operation "
            'Int64 > Utf8("4111 1111 1111 1111") or Int64(42) with \'ann@example.com\''
        ),
    )
    assert "Int64 > " in kept and "comparison operation" in kept
    for value in ("4111", "42)", "ann@"):
        assert value not in kept


def test_a_name_with_a_dot_is_said_as_it_is_kept():
    said = 'A name with a dot needs double quotes. Write "chain.txs"'
    assert reasons.reason(STEP, said) == said
    assert "큰따옴표" in translate_error(said, "ko")


@pytest.mark.parametrize(
    "error",
    [
        "Arrow error: Cast error: Cannot cast string 'secret row' to value of Int64 type",
        "DataFusion error: Execution error: something about 'secret row'",
    ],
)
def test_an_error_of_the_values_of_a_row_is_not_kept(error):
    kept = reasons.reason(STEP, error)
    assert "secret row" not in (kept or "")
