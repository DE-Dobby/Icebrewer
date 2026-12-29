"""Faults of the Python step with pandas found in the second review. Each test
says what should happen and failed while the fault was there."""

import datetime
import math
from decimal import Decimal

import pyarrow as pa
import pytest

from icebrewer import python_consent, python_step


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


def through_pandas(tmp_path, body, table, name="step", typed=True, notes=None):
    """Run ``body`` as a function which takes and gives a DataFrame."""
    pytest.importorskip("pandas")
    root = tmp_path.resolve() / name
    (root / "code").mkdir(parents=True)
    (root / "code/step.py").write_text(
        "import pandas as pd\n"
        f"def run(t{': pd.DataFrame' if typed else ''}):\n{body}",
        encoding="utf-8",
    )
    python_consent.enable(
        root, python_step.code_files(root / "code/step.py", root)
    )
    return python_step.run(
        dict(code="code/step.py"),
        [("t", table)],
        base=root,
        project=root,
        notes=notes,
    )[0]


SAME = "    return t\n"


def test_a_number_which_is_no_number_stays_one(tmp_path):
    table = pa.table({"v": pa.array([float("nan"), None])})
    nan, empty = through_pandas(tmp_path, SAME, table)["v"].to_pylist()
    assert empty is None
    assert nan is not None and math.isnan(nan)


@pytest.mark.parametrize(
    "kind, value",
    [
        (pa.list_(pa.int64()), [2**60 + 1, None]),
        (pa.struct([("id", pa.int64())]), {"id": 2**60 + 1}),
    ],
    ids=["list", "struct"],
)
def test_whole_numbers_inside_a_value_keep_their_digits(tmp_path, kind, value):
    empty = [None] if pa.types.is_list(kind) else {"id": None}
    table = pa.table({"v": pa.array([value, empty], kind)})
    result = through_pandas(tmp_path, SAME, table)
    assert result["v"].to_pylist() == table["v"].to_pylist()


def test_labels_in_the_index_are_not_dropped(tmp_path):
    table = pa.table({"n": [1, 2, 3]})
    try:
        result = through_pandas(tmp_path, "    return t.describe()\n", table)
    except python_step.PythonError as exc:
        assert "index" in str(exc)  # Refused, as a named index is.
        return
    assert "mean" in str(result.to_pylist())


def test_a_map_column_which_is_not_touched_does_not_fail(tmp_path):
    table = pa.table(
        {"v": pa.array([[("k", 1)]], pa.map_(pa.string(), pa.int64()))}
    )
    result = through_pandas(tmp_path, SAME, table)
    assert result["v"].to_pylist() == table["v"].to_pylist()


def test_the_type_of_a_column_does_not_depend_on_its_values(tmp_path):
    half = "    t['n'] = t.n / 2\n    return t\n"
    even = through_pandas(tmp_path, half, pa.table({"n": [2, 4, None]}), "even")
    odd = through_pandas(tmp_path, half, pa.table({"n": [3, 4, None]}), "odd")
    assert even.schema == odd.schema


def every_kind():
    day = datetime.date
    big = 2**60 + 1
    return pa.table(
        {
            "k": pa.array([3, 1, 2]),
            "nan": pa.array([float("nan"), None, 1.5]),
            "list": pa.array([[big, None], None, []], pa.list_(pa.int64())),
            "struct": pa.array(
                [{"id": big, "x": float("nan")}, None, {"id": None, "x": 1.0}],
                pa.struct([("id", pa.int64()), ("x", pa.float64())]),
            ),
            "map": pa.array([[("a", 1)], None, []], pa.map_(pa.string(), pa.int64())),
            "category": pa.array(["a", "b", None]).dictionary_encode(),
            "view": pa.array(["a", "b", None], pa.string_view()),
            "zone": pa.array(
                [datetime.datetime(2026, 1, 1), None, datetime.datetime(1, 1, 1)],
                pa.timestamp("us", tz="Asia/Seoul"),
            ),
            "decimals": pa.array(
                [[Decimal("1.25")], None, []], pa.list_(pa.decimal128(20, 2))
            ),
            "day": pa.array([day(2026, 1, 1), None, day(1, 1, 1)], pa.date64()),
            "large": pa.array([2**63 - 1, None, 1], pa.int64()),
        }
    )


def rows(table, order):
    """The rows in ``order``, as text, so that NaN is equal to NaN."""
    found = table.to_pylist()
    return repr([found[i] for i in order])


@pytest.mark.parametrize(
    "body, order",
    [
        ("    return t\n", [0, 1, 2]),
        ("    return t.sort_values('k')\n", [1, 2, 0]),
        ("    return t[t.k > 1]\n", [0, 2]),
        ("    return t[t.k > 9]\n", []),
    ],
    ids=["same", "sorted", "filtered", "none"],
)
def test_columns_which_were_not_touched_come_back_exactly(tmp_path, body, order):
    table = every_kind()
    result = through_pandas(tmp_path, body, table)
    assert result.schema == table.schema
    assert rows(result, range(len(order))) == rows(table, order)


def test_a_frame_the_code_made_keeps_what_was_not_touched(tmp_path):
    table = every_kind()
    body = "    frame = t.to_pandas()\n    return frame[frame.k > 1]\n"
    result = through_pandas(tmp_path, body, table, typed=False)
    assert result.schema == table.schema
    assert rows(result, [0, 1]) == rows(table, [0, 2])


def test_a_column_which_cannot_be_matched_says_that_nan_is_empty(tmp_path):
    table = pa.table({"k": [2, 1], "v": pa.array([float("nan"), 1.0])})
    notes = []
    body = "    return t.sort_values('k').reset_index(drop=True)\n"
    result = through_pandas(tmp_path, body, table, notes=notes)
    assert result["v"].to_pylist() == [1.0, None]
    assert notes == [
        "Column v: pandas cannot tell NaN from an empty value, so both are empty"
    ]


def test_a_changed_column_keeps_the_type_the_code_gave_it(tmp_path):
    table = pa.table(
        {"n": [1, 2], "d": pa.array([Decimal("1.50"), None], pa.decimal128(10, 2))}
    )
    body = (
        "    t['n'] = t.n.astype(float)\n"
        "    t['new'] = t.d.map(lambda v: v, na_action='ignore')\n"
        "    return t\n"
    )
    result = through_pandas(tmp_path, body, table)
    assert result.schema.field("n").type == pa.float64()
    assert result.schema.field("d").type == pa.decimal128(10, 2)
    assert result.schema.field("new").type == pa.decimal128(38, 2)


def test_digits_lost_by_to_pandas_in_a_changed_column_are_refused(tmp_path):
    table = pa.table({"v": pa.array([[2**60 + 1, None]], pa.list_(pa.int64()))})
    body = "    frame = t.to_pandas()\n    frame['v'] = frame.v.map(lambda v: v[:1])\n    return frame\n"
    with pytest.raises(python_step.PythonError, match="too large to keep their digits"):
        through_pandas(tmp_path, body, table, typed=False)


NANS = {"k": [1, 2, 3], "v": pa.array([float("nan"), None, 1.5])}


@pytest.mark.parametrize("typed", [True, False], ids=["given", "made"])
@pytest.mark.parametrize(
    "line",
    [
        "t['v'] = t.v.astype(object).where(t.v.notna(), None)",
        "t = t.astype(object).where(t.notna(), None)",
        "t = t.convert_dtypes()",
        "t['v'] = t.v.replace({float('nan'): None})",
        "t = t.replace({float('nan'): None})",
        "t['v'] = t.v.astype('Float64')",
        "t['v'] = t.v.astype('double[pyarrow]')",
    ],
    ids=["where", "frame-where", "convert", "replace", "frame-replace", "Float64", "arrow"],
)
def test_nan_which_the_code_turned_into_empty_stays_empty(tmp_path, line, typed):
    start = "" if typed else "    t = t.to_pandas()\n"
    body = f"{start}    {line}\n    return t\n"
    result = through_pandas(tmp_path, body, pa.table(NANS), typed=typed)
    assert result["v"].to_pylist() == [None, None, 1.5]


def test_nan_which_the_code_wrote_stays_nan(tmp_path):
    body = (
        "    import pyarrow as pa\n"
        "    values = pa.array([None, float('nan'), 1.5])\n"
        "    t['v'] = pd.arrays.ArrowExtensionArray(values)\n"
        "    return t\n"
    )
    first, second, _ = through_pandas(tmp_path, body, pa.table(NANS))["v"].to_pylist()
    assert first is None and math.isnan(second)


@pytest.mark.parametrize(
    "line",
    [
        "t['v'] = t.v.astype(object)",
        "t['v'] = t.v.astype(object).where(t.k != 3, None)",
        # A plain float column writes None as NaN: it says nothing.
        "t.loc[t.v.isna(), 'v'] = None",
    ],
    ids=["object", "object-with-none", "float"],
)
def test_nan_pandas_wrote_itself_is_no_change(tmp_path, line):
    result = through_pandas(tmp_path, f"    {line}\n    return t\n", pa.table(NANS))
    first, second, _ = result["v"].to_pylist()
    assert math.isnan(first) and second is None
