"""Small faults of the second review: what a preview says of keys and sums, the
note on dividing, the names of rules and the targets of the icon view."""
# ruff: noqa: F811

import pyarrow as pa
import pytest

from icebrewer import i18n, upsert
from icebrewer.comparison_view import blocks
from editor_core import browser, editor  # noqa: F401  (browser is a fixture)
from test_editor_icons_find import large_job
from test_editor_tidy import field, project, put, settings


def test_an_empty_key_is_named_without_the_engine_value():
    with pytest.raises(ValueError) as refused:
        upsert.validate_keys(pa.table({"region": ["a", None]}), ["region"], "existing")
    said = str(refused.value)
    assert said == "Null key in existing column region. Supply a value for every key"
    assert "region" in i18n.translate_error(said, "ko")
    assert i18n.translate_error(said, "ko") != said


def test_sums_before_and_incoming_are_rounded_alike():
    def side(value):
        return {"amount": {"non_null": 3, "sum": value}}

    record = {"comparison": dict(
        scope="overwrite", tolerance=0, before=3, incoming=3, schema={},
        totals=dict(before=side(495040.4799999999), incoming=side(495040.48)),
    )}
    (table,) = blocks(record, "en")[0]["tables"]
    assert table[1] == [["amount", "3 / 495,040.48", "3 / 495,040.48"]]


def test_the_note_on_dividing_by_zero_is_for_a_column(tmp_path, browser):
    note = i18n.strings("en")["tidyDivideNote"]
    project(tmp_path, tidy="    columns: {amount: {type: long}}\n")
    with editor(tmp_path, browser, "en") as page:
        settings(page)
        page.click('#tidy [data-f="new"]')
        put(page, "form:kind", "math")
        put(page, "form:op", "/")
        put(page, "form:bk", "col")
        assert note in page.inner_text("#tidy")
        put(page, "form:bk", "num")
        put(page, "form:number", "0")
        field(page, "form:number").press("Tab")
        assert note not in page.inner_text("#tidy")


def test_the_cells_of_the_icon_view_are_large_enough_to_press(tmp_path, browser):
    large_job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.click("#switchView")
        box = page.locator("#overview .cells [data-step='s2']").bounding_box()
        assert min(box["width"], box["height"]) >= 24
