"""Completion in the code of a Python step, for names made from table methods."""

import threading
import time

import pytest

from icebrewer import python_assist

HEAD = """import pyarrow as pa
import pyarrow.compute as pc


def run(refunds, orders):
"""


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


def complete(root, body, head=HEAD):
    lines = (head + body).split("\n")
    return python_assist.complete(root, head + body, len(lines), len(lines[-1]))


def offered(found):
    return {i["name"]: i.get("owner") for i in found["items"]}


@pytest.mark.parametrize(
    "body, name, owner",
    [
        ("    t = refunds.filter(pc.field('a') > 1)\n    t.sel", "select", "Table"),
        ("    t = (refunds\n         .filter(x)\n         .sel", "select", "Table"),
        ("    a, b = refunds, orders.sort_by('a')\n    b.sli", "slice", "Table"),
        ("    refunds.filter(x).sort_by('a').sli", "slice", "Table"),
        ("    c = refunds['a']\n    c.cas", "cast", "ChunkedArray"),
        ("    g = refunds.group_by('a')\n    g.aggr", "aggregate", "TableGroupBy"),
        ("    u = pc.fill_null(refunds['a'], 0)\n    u.cas", "cast", "ChunkedArray"),
    ],
)
def test_names_made_from_table_methods(tmp_path, monkeypatch, body, name, owner):
    # Arrow is asked itself, so a long file costs nothing more.
    monkeypatch.setattr(python_assist, "_jedi", None)
    assert offered(complete(tmp_path, body))[name] == f"pyarrow.{owner}"


def test_a_name_is_known_where_it_stands(tmp_path):
    inside = "    t = refunds\n\ndef other(t):\n    t.sel"
    assert "select" not in offered(complete(tmp_path, inside))
    again = "    t = refunds\n    t = 'x'\n    t.upp"
    assert offered(complete(tmp_path, again))["upper"] == "str"


def test_nothing_of_the_file_is_run(tmp_path):
    mark = tmp_path / "ran"
    head = f"open({str(mark)!r}, 'w').close()\n" + HEAD
    complete(tmp_path, "    t = refunds.filter(x)\n    t.sel", head)
    complete(tmp_path, "    t = refunds.filter(x)\n    pc.cas", head)
    complete(tmp_path, "    tot", head)
    assert not mark.exists()


@pytest.mark.parametrize(
    "body, name, owner",
    [
        ("    df = refunds.to_pandas()\n    df.drop_dup", "drop_duplicates", "DataFrame"),
        ("    refunds.to_pandas().drop_dup", "drop_duplicates", "DataFrame"),
        ("    df = refunds.to_pandas()\n    df['a'].value_c", "value_counts", "Series"),
        ("    df = refunds.to_pandas()\n    df.a.value_c", "value_counts", "Series"),
        (
            "    df = refunds.to_pandas()\n    g = df.groupby('a')\n    g.aggr",
            "aggregate",
            "DataFrameGroupBy",
        ),
        ("    s = refunds['a'].to_pandas()\n    s.value_c", "value_counts", "Series"),
    ],
)
def test_names_made_from_to_pandas(tmp_path, body, name, owner):
    pytest.importorskip("pandas")
    assert offered(complete(tmp_path, body))[name] == f"pandas.{owner}"


def test_the_text_methods_of_a_column_of_pandas(tmp_path):
    pytest.importorskip("pandas")
    body = "    df = refunds.to_pandas()\n    df['a'].str.upp"
    assert "upper" in offered(complete(tmp_path, body))


def test_a_request_overtaken_while_it_waits_is_dropped(tmp_path):
    found = {}

    def ask(key):
        found[key] = complete(tmp_path, "    import json\n    json.du")

    with python_assist._completing:
        first = threading.Thread(target=ask, args=("first",))
        first.start()
        time.sleep(0.2)
        second = threading.Thread(target=ask, args=("second",))
        second.start()
        time.sleep(0.2)
    first.join(30)
    second.join(30)
    assert found["first"] == {"items": [], "stale": True}
    assert "dumps" in offered(found["second"])
