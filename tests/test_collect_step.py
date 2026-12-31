"""The collect step: the job file, the code read as text, and the process which
calls the function. Nothing here writes a table."""

from datetime import date

import pyarrow as pa
import pytest

from icebrewer import collect, connections, privacy, python_consent, python_step
from icebrewer.i18n import translate_error
from icebrewer.pipeline import compile_graph, encode, parse, render

KEY = "Ab3xSecretKeyOfTheNode0123456789"
NODE = f"https://node.example.com/v2/{KEY}?token=tok_{KEY[:12]}"


@pytest.fixture(autouse=True)
def own_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_CONNECTION_NODE", NODE)


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "project"
    (folder / "code").mkdir(parents=True)
    return folder


JOB = """
collect:
  chain:
    python: code/c.py
    tables: [blocks, txs]
    connections: [node]
    settings: {per_run: 5}
serve:
  chain.blocks: {from: chain.blocks, mode: append}
  chain.txs: {from: chain.txs, mode: upsert, key: id}
"""


def graph(text):
    return compile_graph(parse(text))["steps"]


def test_a_step_gives_one_node_for_each_table():
    steps = graph(JOB)
    assert [k for k, s in steps.items() if s["type"] == "collect"] == [
        "chain.blocks",
        "chain.txs",
    ]
    node = steps["chain.txs"]
    assert (node["collect"], node["output"], node["inputs"]) == ("chain", "txs", [])
    assert node["connections"] == ["node"] and node["settings"] == {"per_run": 5}
    one = graph(
        "collect:\n  feed: {python: code/f.py}\n"
        "serve:\n  a.b: {from: feed, mode: upsert, key: id}\n"
    )
    assert one["feed"]["output"] is None


def test_the_job_file_is_written_back_as_it_was():
    assert render(JOB, graph(JOB)) == JOB
    again = encode(graph(JOB), parse(JOB))
    assert dict(again["collect"]["chain"])["tables"] == ["blocks", "txs"]


@pytest.mark.parametrize(
    "change, said",
    [
        ("from: chain.blocks, mode: append", None),
        ("from: chain, mode: append", "chain gives the tables blocks, txs. Name one, such as from: chain.blocks"),
        ("from: chain.other, mode: append", "missing input chain.other"),
        ("from: chain.blocks, mode: replace_date, date_column: d", None),
    ],
)
def test_from_names_one_table(change, said):
    text = JOB.replace("from: chain.blocks, mode: append", change)
    if said is None:
        graph(text)
    else:
        with pytest.raises(ValueError, match=said):
            graph(text)


@pytest.mark.parametrize(
    "line, said",
    [
        ("tables: [blocks, blocks]", "tables must be a list of different names"),
        ("tables: blocks", "tables must be a list of different names"),
        ("save_raw: a.b", "Unexpected field 'save_raw'"),
        ("from: x", "Unexpected field 'from'"),
    ],
)
def test_what_a_collect_step_does_not_take(line, said):
    text = JOB.replace("    connections: [node]\n", f"    {line}\n")
    if line.startswith("tables"):
        text = JOB.replace("tables: [blocks, txs]", line)
    with pytest.raises(ValueError, match=said):
        graph(text)


def test_min_rows_is_refused_after_a_step_which_adds_rows():
    text = JOB.replace("mode: append}", "mode: append, check: {min_rows: 1}}")
    with pytest.raises(ValueError, match="min_rows counts the rows of one run"):
        graph(text)


def test_replace_from_needs_a_collect_step():
    # The mode itself is the storage's; this is what the graph refuses.
    steps = {
        "a": dict(type="file", path="a.csv", inputs=[]),
        "p": dict(type="load", table="a.b", mode="replace_from", inputs=["a"]),
    }
    with pytest.raises(ValueError, match="needs a Python collect step"):
        collect.check_graph(steps)


# The code, read as text


def read(body, listed=("node",)):
    return collect.read_function(body.encode(), "code/c.py", listed)


def test_what_the_function_takes():
    found = read(
        "def collect(position=None, *, node, run_date=None, per_run: int = 100): pass"
    )
    assert (found.connections, found.position, found.run_date) == (("node",), True, True)
    assert [s.name for s in found.settings] == ["per_run"]
    assert not read("def collect(*, node): pass").position


@pytest.mark.parametrize(
    "body, said",
    [
        ("def run(): pass", r"write a function def collect\(\) in the file"),
        ("async def collect(*, node): pass", "write a function def collect"),
        ("def collect(*, node, other): pass", "takes other, which is not in connections"),
        ("def collect(): pass", "has no parameter node for the connection"),
        ("def collect(*, node, x: object = 1): pass", "needs a type and a default"),
    ],
)
def test_functions_which_are_refused(body, said):
    with pytest.raises(ValueError, match=said):
        read(body)


def test_the_sentences_are_said_in_korean():
    for said in (
        "code/c.py: write a function def collect() in the file",
        "chain: rows were given and no Position. Yield Position(value) after them",
        "a.b: collect() takes no position, so append would add the same rows on "
        "every run. Use upsert",
        "chain gives the tables blocks, txs. Name one, such as from: chain.blocks",
    ):
        assert any("가" <= c <= "힣" for c in translate_error(said, "ko")), said


# The process


def call(root, body, *, tables=("blocks",), position=None, settings=None, preview=0,
         limit=30, listed=("node",)):
    (root / "code" / "c.py").write_text(body)
    step = dict(
        collect="chain",
        code="code/c.py",
        tables=list(tables) if tables else None,
        connections=list(listed),
        settings=settings or {},
        time_limit=limit,
    )
    path, name, content, files = collect.code_of(step, root, root)
    python_consent.enable(root, files, {name: list(listed)})
    function = collect.read_function(content, name, listed)
    values, hidden = collect.values_of(listed, root)
    return collect.call(
        step, name, path, content, function, project=root, position=position,
        values=values, hidden=hidden, preview=preview,
    )


GOOD = """
import os, sys
from icebrewer import Position, ReplaceFrom

def collect(position=None, *, node, per_run: int = 2):
    assert node.startswith("https://") and sys.stdin.read() == ""
    assert not any(k.startswith("ICEBREWER_CONNECTION") for k in os.environ)
    assert node not in " ".join(sys.argv)
    start = (position or {"next": 0})["next"]
    yield ReplaceFrom(start)
    for i in range(start, start + per_run):
        yield {"blocks": [{"height": i, "hash": None}], "txs": []}
    yield {"blocks": [{"height": start + per_run, "hash": "x"}]}
    yield Position({"next": start + per_run + 1}, label="block\\n9", more=True)
"""


def test_batches_position_and_replace_from(root):
    found = call(root, GOOD, tables=("blocks", "txs"), position='{"next": 7}')
    assert found.replace_from == 7 and found.rows == 3 and found.after == 0
    assert found.position == dict(value='{"next":10}', label="block 9", more=True)
    assert found.batches["txs"] == []
    one = collect.joined("chain", "blocks", found.batches["blocks"])
    assert one["height"].to_pylist() == [7, 8, 9]
    assert one.schema.field("hash").type == pa.string()


def test_nothing_and_dates_and_a_table(root):
    found = call(root, "def collect(*, node):\n    return\n    yield\n")
    assert (found.rows, found.position, found.replace_from) == (0, None, None)
    found = call(
        root,
        "from datetime import date\nimport pyarrow as pa\n"
        "from icebrewer import ReplaceFrom\n"
        "def collect(*, node):\n"
        "    yield ReplaceFrom(date(2026, 1, 2))\n"
        "    yield pa.table({'a': [1]})\n",
        tables=None,
    )
    assert found.replace_from == date(2026, 1, 2) and found.rows == 1


def test_a_preview_stops_after_the_batch_which_is_enough(root):
    body = """
from icebrewer import Position
def collect(position=None, *, node):
    try:
        for i in range(100):
            yield [{"a": i}] * 40
        yield Position(1)
    finally:
        print("closed")
"""
    found = call(root, body, tables=None, preview=100)
    assert found.stopped and found.rows == 120 and found.position is None
    assert "closed" in found.output


@pytest.mark.parametrize(
    "items, said",
    [
        ('{"other": []}', "gave the table other, which is not in tables"),
        ("[{'a': 1}]", "with tables, collect\\(\\) yields a mapping"),
        ('{"blocks": [{"a": 2**70}]}', "the column a holds values which one type"),
        ('{"blocks": "x"}', "rows are a pyarrow Table"),
        ('Position({1: 2})', "the position must be text, numbers"),
        ('Position(float("nan"))', "the position must be text, numbers"),
        ('Position("x" * 5000)', "larger than 4 KB"),
        ('Position(node.split("/")[-1])', "holds part of the connection node"),
        ('Position(1, label="at " + node)', "holds part of the connection node"),
        ('ReplaceFrom("a")', "ReplaceFrom takes a whole number"),
    ],
)
def test_what_is_refused_of_what_is_yielded(root, items, said):
    body = (
        "from icebrewer import Position, ReplaceFrom\n"
        f"def collect(*, node):\n    yield {items}\n"
    )
    with pytest.raises(python_step.PythonError, match=said) as found:
        call(root, body)
    assert KEY not in str(found.value)


def test_several_tables_from_a_step_which_names_none(root):
    body = "def collect(*, node):\n    yield {'blocks': [{'a': 1}], 'txs': []}\n"
    with pytest.raises(python_step.PythonError) as found:
        call(root, body, tables=None)
    said = str(found.value)
    assert "Tables it gives (tables in the job file): blocks, txs" in said
    assert "만드는 테이블" in translate_error(said, "ko")


def test_batches_must_agree():
    text = pa.table({"a": ["x"]})
    with pytest.raises(python_step.PythonError, match="is int64 in one batch and string"):
        collect.joined("chain", "t", [pa.table({"a": [1]}), text])
    with pytest.raises(python_step.PythonError, match="missing in one batch"):
        collect.joined("chain", "t", [text, pa.table({"b": [1]})])
    with pytest.raises(python_step.PythonError, match="no columns are known"):
        collect.joined("chain", "t", [])
    known = pa.schema([("a", pa.decimal128(10, 2))])
    nulls = pa.table({"a": pa.nulls(1)})
    assert collect.joined("chain", "t", [nulls], known).schema == known
    assert collect.joined("chain", "t", [], known).num_rows == 0


def test_time_limit(root):
    with pytest.raises(python_step.PythonError, match="ran longer than 1 seconds. Nothing was saved"):
        call(root, "import time\ndef collect(*, node):\n    time.sleep(30)\n    yield\n", limit=1)


# Secrets


def nowhere(error):
    """No part of the key in anything the error tells."""
    said = [str(error), repr(error.details)]
    for part in (KEY, KEY[:20], KEY[-20:], f"tok_{KEY[:12]}"):
        assert not any(part in text for text in said), part


def test_secrets_are_redacted_before_they_are_cut(root):
    body = """
def collect(*, node):
    url = "x" * 60 + node          # cut at 100 characters, inside the key
    body = {"u": node}["u"]
    print(node, node.split("/")[-1])
    print("y" * 31990 + node)      # cut where the output is cut, inside the key
    print("z" * 70000)
    raise ValueError("no answer from " + "w" * 1975 + node)
    yield
"""
    with pytest.raises(python_step.PythonError) as found:
        call(root, body)
    nowhere(found.value)
    assert "[redacted]" in found.value.details["locals"]["url"]
    assert "[redacted]" in found.value.details["output"]


def test_the_parts_of_an_address():
    parts = privacy.connection_secrets(
        "https://user:pw@node.example.com/v2/abcdefgh?key=12345678&short=1"
    )
    assert {"abcdefgh", "12345678", "pw"} <= parts
    assert "v2" not in parts and "1" not in parts


@pytest.mark.parametrize(
    "raised, passes",
    [
        ("TryLater('busy')", True),
        ("ConnectionRefusedError()", True),
        ("TimeoutError()", True),
        ("urllib.error.HTTPError('u', 429, 'x', {}, None)", True),
        ("urllib.error.HTTPError('u', 503, 'x', {}, None)", True),
        ("urllib.error.HTTPError('u', 401, 'x', {}, None)", False),
        ("urllib.error.URLError(ConnectionRefusedError())", True),
        ("urllib.error.URLError(ssl.SSLCertVerificationError())", False),
        ("ssl.SSLError()", False),
        ("ValueError()", False),
    ],
)
def test_which_errors_may_pass(root, raised, passes):
    body = (
        "import ssl, urllib.error\nfrom icebrewer import TryLater\n"
        f"def collect(*, node):\n    raise {raised}\n    yield\n"
    )
    with pytest.raises(collect.CollectError) as found:
        call(root, body)
    assert found.value.transient is passes


# Consent and connections


def test_a_new_connection_name_asks_again(root):
    (root / "code" / "c.py").write_text("def collect(*, node, other): pass\n")
    steps = graph(JOB)
    with pytest.raises(python_step.NotAllowedError, match="switched off"):
        collect.allow(steps, root, root)
    _, name, _, files = collect.code_of(steps["chain.txs"], root, root)
    python_consent.enable(root, files, {name: []})
    with pytest.raises(python_step.NotAllowedError, match="asks for the connection node") as found:
        collect.allow(steps, root, root)
    assert found.value.needs_person
    python_consent.enable(root, files, {name: ["node"]})
    collect.allow(steps, root, root)


def test_the_value_of_a_connection(root, monkeypatch):
    assert connections.api_value("node", root) == NODE
    monkeypatch.delenv("ICEBREWER_CONNECTION_NODE")
    with pytest.raises(ValueError, match="The connection node is not set"):
        connections.api_value("node", root)
    assert connections.validate(dict(kind="api", name="Node")) == dict(
        name="node", kind="api"
    )


def test_the_host_is_part_of_the_source_and_the_key_is_not():
    first = collect.source_of("j", "s", {"node": "https://a.example/v2/" + KEY})
    other_key = collect.source_of("j", "s", {"node": "https://a.example/v2/other-key"})
    moved = collect.source_of("j", "s", {"node": "https://b.example/v2/" + KEY})
    assert first == other_key != moved
    assert "another connection or host" in str(
        collect.changed_source(first, moved, "s")
    )


def test_saving_from_the_page_keeps_what_replace_from_needs():
    text = (
        "collect:\n"
        "  chain: {python: code/a.py, tables: [blocks]}\n"
        "serve:\n"
        "  btc.blocks: {from: chain.blocks, mode: replace_from, column: height, "
        "max_back: 50}\n"
    )
    steps = compile_graph(parse(text))["steps"]
    for written in (render("{}", steps), render(text, steps)):
        load = compile_graph(parse(written))["steps"]["publish"]
        assert load["column"] == "height" and load["max_back"] == 50


@pytest.mark.parametrize(
    "lines",
    [
        "serve:\n  a.b: {from: chain, mode: append}\n",
        "serve:\n  a.b: {from: chain, mode: append, check: {not_null: [id]}}\n",
        "transform:\n  f: {from: chain, filter: id > 0}\nserve:\n  a.b: {from: f, mode: append}\n",
        "transform:\n  j: {join: [chain.blocks, chain], by: id}\nserve:\n  a.b: {from: j, mode: append}\n",
        "transform:\n  u: {union: [chain.txs, chain]}\nserve:\n  a.b: {from: u, mode: append}\n",
        'transform:\n  q: {from: chain, sql: "SELECT * FROM chain"}\nserve:\n  a.b: {from: q, mode: append}\n',
    ],
)
def test_nothing_reads_a_step_of_several_tables_without_naming_one(lines):
    text = JOB.split("serve:")[0] + lines
    with pytest.raises(ValueError, match="chain gives the tables blocks, txs. Name one"):
        graph(text)
