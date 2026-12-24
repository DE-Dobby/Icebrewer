"""Arrow raises the scale of a decimal in 128 bits and wraps without an error."""

from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import engine, storage

# With six or more places these pass 38 digits, and wrapped they looked like numbers.
LONG = Decimal("1" * 37)
WHOLE = Decimal("9" * 30)


def load(root, sources, transform=None, **target):
    steps = {k: dict(type="file", path=p) for k, p in sources.items()}
    steps.update(transform or {})
    last = list(steps)[-1]
    target.setdefault("mode", "overwrite")
    steps["t"] = dict(type="load", inputs=[last], table="d.t", **target)
    return engine.execute({"steps": steps}, root)


def numbers(path, value, kind):
    pq.write_table(pa.table({"x": pa.array([Decimal(value)], kind)}), path)


def test_csv_files_of_one_pattern(tmp_path):
    (tmp_path / "p1.csv").write_text(f"x\n{LONG}\n")
    (tmp_path / "p2.csv").write_text("x\n0.000001\n")
    steps = {
        "a": dict(type="file", path="p?.csv", types={"x": "decimal"}),
        "t": dict(type="load", inputs=["a"], table="d.t", mode="overwrite"),
    }
    with pytest.raises(ValueError, match="Column x exceeds decimal range"):
        engine.execute({"steps": steps}, tmp_path)


def test_typed_files_of_one_pattern(tmp_path):
    numbers(tmp_path / "p1.parquet", WHOLE, pa.decimal128(30, 0))
    numbers(tmp_path / "p2.parquet", "0.5", pa.decimal128(38, 18))
    with pytest.raises(ValueError, match="Column x in .*p1.parquet has values"):
        load(tmp_path, {"a": "p?.parquet"})


def test_union(tmp_path):
    numbers(tmp_path / "p1.parquet", WHOLE, pa.decimal128(30, 0))
    numbers(tmp_path / "p2.parquet", "0.5", pa.decimal128(38, 18))
    union = {"u": dict(type="union", inputs=["a", "b"])}
    with pytest.raises(ValueError, match="does not fit"):
        load(tmp_path, {"a": "p1.parquet", "b": "p2.parquet"}, union)


@pytest.mark.parametrize(
    "value, kind",
    [(WHOLE, pa.decimal128(30, 0)), (10**18, pa.int64())],
)
def test_a_column_of_the_table(tmp_path, value, kind):
    scale = 18 if kind != pa.int64() else 30
    numbers(tmp_path / "old.parquet", "0.5", pa.decimal128(38, scale))
    load(tmp_path, {"a": "old.parquet"})
    pq.write_table(pa.table({"x": pa.array([value], kind)}), tmp_path / "new.parquet")
    with pytest.raises(ValueError, match="Cannot convert value in column x"):
        load(tmp_path, {"a": "new.parquet"}, mode="append")
    table = storage.catalog(tmp_path).load_table("d.t").scan().to_arrow()
    assert table["x"].to_pylist() == [Decimal("0.5")]


def test_what_fits_is_still_exact(tmp_path):
    numbers(tmp_path / "p1.parquet", "9" * 20, pa.decimal128(20, 0))
    numbers(tmp_path / "p2.parquet", "0.5", pa.decimal128(38, 18))
    load(tmp_path, {"a": "p?.parquet"})
    table = storage.catalog(tmp_path).load_table("d.t").scan().to_arrow()
    assert sorted(table["x"].to_pylist()) == [Decimal("0.5"), Decimal("9" * 20)]
