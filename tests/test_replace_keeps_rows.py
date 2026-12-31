"""Whether a full replace keeps the rows of its table, counted by the engine."""

import pyarrow as pa

from icebrewer.preview import keeps

HAVE = pa.table({"a": [1, 1, None], "b": ["x", "x", "y"]})


def test_each_row_is_counted_as_often_as_it_stands():
    assert keeps(HAVE, HAVE)
    assert keeps(HAVE, pa.concat_tables([HAVE, HAVE]))
    assert not keeps(HAVE, HAVE.slice(1))
    assert not keeps(HAVE, HAVE.take([0, 2, 2]))
    assert not keeps(HAVE, HAVE.select(["a"]))
    assert keeps(HAVE.slice(0, 0), HAVE)
    assert not keeps(HAVE, HAVE.slice(0, 0))


def test_nested_values_are_counted_too():
    nested = pa.table({"l": [[1, 2], [3]], "s": [{"x": 1}, {"x": 2}]})
    assert keeps(nested, nested)
    assert not keeps(nested, nested.slice(1))
