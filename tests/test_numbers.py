"""Computed counts reach people with thousands separators. Data does not."""

from decimal import Decimal

import pytest

from icebrewer.comparison_view import blocks
from icebrewer.i18n import display, number, translate_error
from icebrewer.server import short_failure


def test_number_keeps_every_digit():
    assert number(1234567) == "1,234,567"
    assert number("18446744073709551616") == "18,446,744,073,709,551,616"
    assert number(Decimal("1234567.500")) == "1,234,567.500"
    assert number("-1234.5678901") == "-1,234.5678901"
    assert number("2026-01-01") == "2026-01-01"


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize(
    "message",
    [
        "CSV line 1234567 has 1000 fields instead of 2000. "
        "Check the delimiter and quotes.",
        "CSV line 1234567 has invalid quoting. "
        "Check the opening and closing quotes.",
        "Invalid CSV quote on line 1234567. "
        "Close the field and double embedded quotes",
        "Expected at least 2000000 rows, found 1234567",
        "Committed snapshot 8412345678901234567 has 1234567 rows, expected 2000000",
        "Staged upsert has 1234567 rows, expected 2000000",
        "Invalid document at row 1234567",
        "More than 512 tokens at row 1234567",
    ],
)
def test_counts_in_errors(lang, message):
    text = translate_error(message, lang)
    assert "1,234,567" in text and " 1234567" not in text
    if "snapshot" in message:
        assert "8412345678901234567" in text


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_short_failures(lang):
    text = short_failure("Expected at least 2000000 rows, found 1234567", lang)
    assert "2,000,000" in text and "1,234,567" in text
    assert "1,234,567" in short_failure("CSV line 1234567 has invalid quoting.", lang)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_command_output(capsys, lang):
    totals = {"id": {"non_null": 1234567, "sum": 762078456028}}
    record = dict(
        table="qa.big",
        mode="overwrite",
        current=1234567,
        incoming=1234567,
        after=1234567,
        replaced=1234567,
        comparison=dict(
            scope="overwrite",
            tolerance=0,
            totals={"before": totals, "incoming": totals},
            before=1234567,
            incoming=1234567,
            schema={},
        ),
    )
    assert blocks(record, lang)[0]["tables"][0][2] == (1, 2)
    display({"ok": True, "targets": {}, "steps": {"load": record}}, "verify", lang)
    text = capsys.readouterr().out
    assert "1,234,567 / 762,078,456,028" in text
    assert "1234567" not in text
    display(
        [
            dict(
                snapshot="8412345678901234567",
                timestamp_ms=0,
                rows="1234567",
                run_id="r",
                current=True,
            )
        ],
        "history",
        lang,
    )
    text = capsys.readouterr().out
    assert "1,234,567" in text and "8412345678901234567" in text
