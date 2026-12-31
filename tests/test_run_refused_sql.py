"""Running does not write SQL into the job's file which saving refuses."""

import pytest

from icebrewer import server
from icebrewer.pipeline import compile_graph, parse

JOB = """name: daily
collect:
  orders: orders.csv
transform:
  big:
    from: orders
    sql: SELECT day, {column} FROM orders
serve:
  sales.daily:
    from: big
    mode: overwrite
"""


def test_a_run_with_refused_sql_leaves_the_file(tmp_path):
    (tmp_path / "orders.csv").write_text("day,amount\n1,10\n")
    path = tmp_path / "daily.yaml"
    path.write_text(JOB.format(column="amount"))
    server.request(path, "run", _body(path, "amount", tmp_path), tmp_path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="amout"):
        server.request(path, "run", _body(path, "amout", tmp_path), tmp_path)
    assert path.read_bytes() == before
    # What saving accepts still runs.
    done = server.request(path, "run", _body(path, "day AS amount", tmp_path), tmp_path)
    assert "error" not in done and "day AS amount" in path.read_text()


def _body(path, column, root):
    steps = compile_graph(parse(JOB.format(column=column)), editor=True)["steps"]
    opened = server.request(path, "open", {}, root)
    return {"steps": steps, "revision": opened["revision"], "run_id": None}


BELOW_EMBED = """name: daily
collect:
  orders: orders.csv
transform:
  said:
    from: orders
    embed: body
  big:
    from: said
    sql: SELECT {column} FROM said
serve:
  sales.daily:
    from: big
    mode: overwrite
"""


def test_refused_sql_below_an_embed_step_is_not_written(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from icebrewer import run_check, vectors

    # One token for each word: nothing is downloaded.
    words = SimpleNamespace(encode=lambda text: SimpleNamespace(ids=text.split()))
    monkeypatch.setattr(vectors, "tokenizer", lambda model, preview=False: words)

    (tmp_path / "orders.csv").write_text("id,body\n1,hello\n")
    path = tmp_path / "daily.yaml"
    before = BELOW_EMBED.format(column="id").encode()
    with pytest.raises(ValueError, match="nope"):
        run_check.refuse(tmp_path, path, BELOW_EMBED.format(column="nope"), before)
    run_check.refuse(tmp_path, path, BELOW_EMBED.format(column="body"), before)
