"""A full replace which leaves a column of its table empty changes its rows."""

import pyarrow as pa

from icebrewer import engine, preview
from icebrewer.compare import compare
from icebrewer.comparison_view import blocks
from icebrewer.pipeline import parse, compile_graph


def test_a_column_which_the_new_rows_lack_counts_as_changed():
    old = pa.table({"day": [1, 2], "amount": [10, 20], "gone": [None, "x"]})
    new = pa.table({"day": [1, 2]})
    d = compare(old, new, "overwrite", "day", emptied=True, rows=(5, {}))
    assert (d["changed"], d["unchanged"]) == (2, 0)
    assert d["columns"] == {"amount": 2, "gone": 1}
    # What arrives still lacks them.
    assert d["schema"]["amount"] == {"before": "int64", "after": None}
    assert d["samples"][0]["cells"]["amount"] == {"before": 10, "after": None}
    # Without a key the column has no value left, and no sum.
    d = compare(old, new, "overwrite", emptied=True)
    assert d["totals"]["incoming"]["amount"] == {"non_null": 0, "sum": None}
    # A missing key is said as it was, and not as keys which are NULL.
    d = compare(old, pa.table({"amount": [10]}), "overwrite", "day", emptied=True)
    assert "day" in d["warning"] and "NULL" not in d["warning"].upper()


def test_the_preview_of_a_full_replace_says_what_turns_null(tmp_path):
    (tmp_path / "orders.csv").write_text("day,amount\n1,10\n2,20\n")
    job = """name: daily
collect:
  orders: orders.csv
serve:
  sales.daily:
    from: orders
    mode: overwrite
"""
    doc = compile_graph(parse(job))
    engine.execute(doc, tmp_path, catalog_root=tmp_path)
    (tmp_path / "orders.csv").write_text("day\n1\n2\n")
    report = preview.verify(doc, tmp_path, tmp_path, key="day")
    record = report["targets"]["sales.daily"]
    assert record["comparison"]["changed"] == 2
    said = [t for b in blocks(record, "ko") for t in b["tables"]]
    assert ["amount", "int64", "적재 후 NULL"] in next(
        rows for head, rows, *_ in said if head[-1] == "적재 후"
    )


def test_a_column_which_does_not_go_in_and_one_which_is_added():
    record = dict(
        new_table=False,
        new_columns=[{"name": "kept", "type": "string"}],
        comparison=dict(
            scope="append",
            tolerance=0,
            before=0,
            incoming=1,
            totals=dict(before={}, incoming={}),
            schema={
                "city": {"before": None, "after": "string"},
                "kept": {"before": None, "after": "string"},
            },
        ),
    )
    tables = blocks(record, "en")[0]["tables"]
    assert tables[-1][1] == [
        ["city", "—", "Not loaded"],
        ["kept", "—", "Added · string"],
    ]


def test_a_full_replace_says_whether_the_rows_of_the_table_stay(tmp_path):
    (tmp_path / "orders.csv").write_text("day,amount\n1,10\n2,20\n")
    job = """name: daily
collect:
  orders: orders.csv
serve:
  sales.daily:
    from: orders
    mode: overwrite
"""
    doc = compile_graph(parse(job))
    engine.execute(doc, tmp_path, catalog_root=tmp_path)

    def keeps(text):
        (tmp_path / "orders.csv").write_text(text)
        return preview.verify(doc, tmp_path, tmp_path)["targets"]["sales.daily"]["keeps"]

    assert keeps("day,amount\n1,10\n2,20\n3,30\n")
    assert not keeps("day,amount\n1,10\n2,21\n")
    assert not keeps("day,amount\n1,10\n")
