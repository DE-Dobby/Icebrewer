"""The table panel judges column types as a load does."""

import uuid
from datetime import date
from decimal import Decimal

import pyarrow as pa
import pytest
from editor_core import open_step

from icebrewer import engine, pipeline, storage, table_step
from test_editor_menus import browser, editor  # noqa: F401 - shared fixture
from test_vectors import JOB, calls  # noqa: F401 - the fake encoder

# The editor runs apart from this process: its preview counts tokens without the model.
NO_MODEL = (
    "from types import SimpleNamespace as N; from icebrewer import vectors; "
    "vectors.tokenizer = lambda model, preview=False: N(encode=lambda t: N(ids=t))"
)

TYPES = [
    (pa.int32(), 1),
    (pa.int64(), 1),
    (pa.uint64(), 1),
    (pa.float64(), 1.0),
    (pa.decimal128(10, 2), Decimal("1.00")),
    (pa.date32(), date(2026, 1, 2)),
    (pa.string(), "1"),
    (pa.binary(4), b"abcd"),
    (pa.list_(pa.float32()), [1.0]),
    (pa.large_list(pa.float32()), [1.0]),
    (pa.list_(pa.float32(), 2), [1.0, 2.0]),
    (pa.list_(pa.int64()), [1]),
    (pa.list_(pa.field("item", pa.float32(), False)), [1.0]),
    (pa.struct([("a", pa.int64())]), {"a": 1}),
    (pa.struct([("a", pa.int32())]), {"a": 1}),
    (pa.map_(pa.string(), pa.int64()), [("a", 1)]),
]


@pytest.mark.parametrize("converting", [False, True])
def test_the_panel_and_a_load_agree(tmp_path, converting):
    cat = storage.catalog(tmp_path)
    cat.create_namespace_if_not_exists("s")

    def load(name, dtype, value, **step):
        step = dict(table=name, mode="append", **step)
        data = pa.table({"v": pa.array([value], dtype)})
        run = uuid.uuid4().hex if not cat.table_exists(name) else None
        storage.load(cat, step, data, run, {}, lambda *args: None)

    differ = []
    for i, (table_type, sample) in enumerate(TYPES):
        name = f"s.t{i}"
        load(name, table_type, sample)
        field = cat.load_table(name).schema().fields[0]
        for dtype, value in [*TYPES, (table_type, None)]:
            said = table_step.takes(pa.chunked_array([[value]], dtype), field)
            try:
                load(name, dtype, value, **({"skip": []} if converting else {}))
                ran = True
            except ValueError as exc:
                # A value which does not convert is no matter of the type.
                if "Cannot convert value" in str(exc):
                    continue
                ran = False
            if said[converting] != ran:
                differ.append((str(table_type), str(dtype), value, ran))
    assert not differ


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_an_embed_table_loaded_by_its_job_matches(tmp_path, browser, calls, lang):  # noqa: F811
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("환불 안내입니다.", encoding="utf-8")
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    engine.execute(pipeline.read_pipeline(tmp_path / "orders.yaml"), tmp_path)
    # A second file, whose vector the preview does not have.
    (tmp_path / "docs" / "b.md").write_text("배송 안내입니다.", encoding="utf-8")
    with editor(tmp_path, browser, lang, NO_MODEL) as page:
        open_step(page, "publish")
        page.locator("#tsStatus .tsOk").wait_for()
        assert not page.locator("#tsStatus .tsWarn").count()
        page.click("#openColumns")
        page.locator("#columnsDlg[open] tr[data-row]").first.wait_for()
        assert not page.locator("#cdBody [data-f=convert]").count()
