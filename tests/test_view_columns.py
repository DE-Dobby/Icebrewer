import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import formats, step_action, step_keys


@pytest.mark.parametrize("key", ["id", ["s"]])
def test_dedupe_of_view_columns(tmp_path, key):
    written = pa.table(
        dict(
            id=[1, 1, 2],
            s=pa.array(["a", "a", "c"], pa.string_view()),
            b=pa.array([b"x", b"y", b"z"], pa.binary_view()),
            v=pa.array([["p"], ["q"], ["r"]], pa.list_(pa.string_view())),
        )
    )
    pq.write_table(written, tmp_path / "a.parquet")
    data = formats.read_file(tmp_path / "a.parquet")
    step = dict(type="dedupe", key=key, keep={"latest": "b"})
    output = step_keys.keep(step, data)
    assert output["b"].to_pylist() == [b"y", b"z"]
    shown = step_action.example_rows(step, data, output)[2]
    assert shown["kept"] == 1
    # The same without keep, where any one row remains.
    any_row = dict(type="dedupe", key=key)
    assert step_action.example_rows(any_row, data, output)[2]["kept"] == 1
