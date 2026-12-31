"""A new table's name which another job loads is said before the first write."""

from icebrewer import engine, table_owners
from icebrewer.pipeline import compile_graph, parse

JOB = """name: {name}
collect:
  orders: orders.csv
serve:
  sales.daily:
    from: orders
    mode: overwrite
"""


def test_who_loads_a_table_and_whether_this_job_has_written_it(tmp_path):
    (tmp_path / "orders.csv").write_text("day,amount\n1,10\n")
    (tmp_path / "daily.yaml").write_text(JOB.format(name="daily"))
    ask = lambda job: table_owners.request(
        tmp_path, {"table": "sales.daily", "job": {"filename": job}}
    )
    assert ask("other.yaml") == {"exists": False, "mine": False, "writers": []}
    doc = compile_graph(parse(JOB.format(name="daily")))
    engine.execute(
        dict(doc, steps=doc["steps"]), tmp_path, catalog_root=tmp_path
    )
    found = ask("other.yaml")
    assert (found["exists"], found["mine"], found["writers"]) == (True, False, ["daily"])
