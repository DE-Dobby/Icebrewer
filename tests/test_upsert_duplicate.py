"""A key which stands twice: preview says how many rows one per key would drop,
and whether the table itself holds it twice."""

from icebrewer import engine, preview
from icebrewer.pipeline import compile_graph, parse

JOB = """name: daily
collect:
  orders: orders.csv
serve:
  sales.orders:
    from: orders
    mode: %s
"""


def test_it_says_the_rows_which_would_go_and_where_the_key_stands_twice(tmp_path):
    orders = tmp_path / "orders.csv"
    orders.write_text("id,amount\n1,10\n2,20\n")
    engine.execute(compile_graph(parse(JOB % "append")), tmp_path, catalog_root=tmp_path)
    upsert = compile_graph(parse(JOB % "upsert\n    key: id"))

    def said(text):
        orders.write_text(text)
        return preview.verify(upsert, tmp_path, tmp_path)["targets"]["sales.orders"]["duplicate"]

    assert said("id,amount\n1,10\n1,11\n1,12\n2,20\n") == {"extra": 2, "table": False}
    # The same rows once more: the table holds each key twice from here on.
    orders.write_text("id,amount\n1,10\n2,20\n")
    engine.execute(compile_graph(parse(JOB % "append")), tmp_path, catalog_root=tmp_path)
    assert said("id,amount\n3,30\n3,31\n") == {"extra": 1, "table": True}
    assert said("id,amount\n3,30\n") == {"extra": 0, "table": True}
