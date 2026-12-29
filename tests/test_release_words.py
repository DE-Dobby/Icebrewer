"""Words of the pages and messages which a reader would trip over."""

import re
from pathlib import Path

import pytest

from icebrewer import i18n

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "page", sorted(ROOT.glob("docs/*.md")) + sorted(ROOT.glob("*.md")), ids=lambda page: page.name
)
def test_no_written_out_line_break_in_the_text(page):
    """``\\n`` belongs in code. In a sentence it is shown as it is."""
    text = re.sub(r"```.*?```", "", page.read_text(encoding="utf-8"), flags=re.S)
    text = re.sub(r"`[^`]*`", "", text)
    assert "\\n" not in text


def test_one_row_which_went_is_not_called_rows():
    said = i18n.strings("en")["emptied"].format(table="a.b", rows=1, snapshot="7")
    assert "1 rows" not in said
    assert "Rows before: 1." in said and "icebrewer rollback a.b 7" in said


@pytest.mark.parametrize("wanted", ["an expression", "identifier"])
def test_unfinished_sql_reads_as_korean(wanted):
    error = f'SQL error: ParserError("Expected: {wanted}, found: EOF")'
    said = i18n.translate_error(error, "ko")
    assert wanted in said and "이(가)" not in said
