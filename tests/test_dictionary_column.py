import pyarrow as pa
import pytest

from icebrewer import storage


@pytest.mark.parametrize("order", [("plain", "dictionary"), ("dictionary", "plain")])
def test_append_both_ways(tmp_path, order):
    cat = storage.catalog(tmp_path)
    step = {"table": "shop.kinds", "mode": "append"}
    for run, form in enumerate((*order, order[0])):
        values = pa.array([f"k{run}"])
        if form == "dictionary":
            values = values.dictionary_encode()
        data = pa.table({"kind": values})
        storage.load(cat, dict(step), data, str(run), {}, lambda *_: None)
    found = cat.load_table("shop.kinds").scan().to_arrow()["kind"].to_pylist()
    assert sorted(found) == ["k0", "k1", "k2"]
