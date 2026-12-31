"""An input of a step may be named anything a job can name it: a table of a
collect step has a dot, and SQL would read that as schema.table."""

import pyarrow as pa
import pytest

from icebrewer import calculation
from icebrewer.step_keys import quote

NAMES = ["chain.txs", "a.b.c", "Orders", "my table", 'say "hi"', "거래.목록", "select"]
ROWS = pa.table({"id": [1, 2, 2], "amount": [10, None, 30]})


def run(kind, names, **settings):
    step = dict(type=kind, inputs=names, **settings)
    return calculation.transform(step, {name: ROWS for name in names})


@pytest.mark.parametrize("name", NAMES)
def test_every_kind_of_step_reads_an_input_of_any_name(name):
    assert len(run("filter", [name], condition="amount IS NOT NULL")) == 2
    assert len(run("sql", [name], query=f"SELECT * FROM {quote(name)}")) == 3
    total = run("aggregate", [name], group_by="id", metrics={"total": "SUM(amount)"})
    assert sorted(total["id"].to_pylist()) == [1, 2]
    assert len(run("dedupe", [name], key="id", keep={"latest": "amount"})) == 2
    assert len(run("dedupe", [name], key="id")) == 2
    tidied = run("tidy", [name], columns={"double": {"sql": "amount * 2"}}, skip=[])
    assert tidied["double"].to_pylist() == [20, None, 60]
    joined = run("join", [name, "other.one"], key="id", how="inner", take=[])
    assert len(joined) == 5


@pytest.mark.parametrize("name", NAMES)
def test_the_checks_of_a_query_see_an_input_of_any_name(name):
    big = pa.table({"n": [2**62, 2**62]})
    step = dict(type="sql", inputs=[name], query=f"SELECT sum(n) AS s FROM {quote(name)}")
    with pytest.raises(Exception, match="(?i)integer|overflow"):
        calculation.transform(step, {name: big})
    part = calculation.part()
    schemas = {name: ROWS.schema}
    query = f"SELECT amount FROM {quote(name)}"
    assert part.columns(query, schemas).names == ["amount"]
    assert part.lineage(query, schemas)[1]["amount"].value == frozenset([(name, "amount")])
    crossed = f"SELECT 1 FROM {quote(name)} a, {quote(name)} b"
    assert part.crossed(crossed, schemas, {name: 5000}, 1000) == 25_000_000


def test_a_dotted_name_without_quotes_is_said_with_what_to_write():
    with pytest.raises(Exception, match='"chain.txs"'):
        run("sql", ["chain.txs"], query="SELECT * FROM chain.txs")


BIG = 2**63 - 1


@pytest.mark.parametrize(
    "query",
    [
        "SELECT p.x + q.x AS r FROM {t} p, {t} q",
        "WITH w AS (SELECT x + 0 AS v FROM {t}) SELECT v + v AS r FROM w",
        "SELECT sum(x) OVER (ORDER BY y) AS r FROM {t}",
        "SELECT sum(v) AS r FROM (SELECT x AS v FROM {t} UNION ALL SELECT x FROM {t})",
        "SELECT x FROM {t} WHERE x IN (SELECT x + y FROM {t})",
        "SELECT x + y AS r FROM {t}",
        "SELECT max(x) OVER () + 1 AS r FROM {t}",
    ],
)
@pytest.mark.parametrize("name", ["chain.txs", "my table"])
def test_overflow_is_found_under_any_name(name, query):
    data = pa.table({"x": [BIG, 1], "y": [1, 1]})
    step = dict(type="sql", inputs=[name], query=query.format(t=quote(name)))
    with pytest.raises(ValueError, match="(?i)overflow"):
        calculation.transform(step, {name: data})
