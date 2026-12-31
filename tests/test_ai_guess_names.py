"""A word of a request becomes a table name only beyond doubt, and a column
chosen in place of another leaves the names of the result."""

import pytest
from datafusion import SessionContext
import pyarrow as pa

from icebrewer import ai_edit, ai_guess, ai_sources


def orders():
    source = ai_sources.Source("orders", dict(type="file", path="data/orders.csv"), "chosen")
    source.columns = [("amount", "int64"), ("day", "date32[day]")]
    return [source]


@pytest.mark.parametrize("request_", [
    "Total amount per day, e.g. for a report",
    "Total of orders.amount per day",
    "i.e. the totals",
    "Compare with finance.ledger",
    "Save the table of orders.amount",
    "Read totals into orders.csv",
])
def test_words_which_name_no_table(request_):
    assert ai_guess.named_tables(request_, orders()) == []


@pytest.mark.parametrize("request_", [
    "Save it into shop.totals",
    "Append to shop.totals",
    "a table called shop.totals",
    'Fill "shop.totals" each day',
    "shop.totals table",
    "shop.totals 테이블로 만들어 줘",
    "테이블 이름은 shop.totals",
    "shop.totals에 저장해 줘",
])
def test_names_beyond_doubt(request_):
    assert ai_guess.named_tables(request_, orders()) == ["shop.totals"]


def test_a_table_of_the_job_needs_no_word():
    request = "Make shop.totals by day"
    assert ai_guess.named_tables(request, orders(), {"shop.totals"}) == ["shop.totals"]


def test_a_changed_name_is_asked():
    graph = dict(
        orders=dict(type="file", path="data/orders.csv"),
        publish=dict(type="load", inputs=["orders"], table="sales.daily", mode="append"),
    )
    found, asked = ai_guess.fixes(graph, {}, "Save into shop.totals", orders(), None)
    assert found["publish"]["table"] == "shop.totals"
    [item] = asked
    assert item["selected"] == "named"
    assert [o["label"] for o in item["options"]] == ["shop.totals", "sales.daily"]
    back = ai_guess.apply(found, asked, {item["id"]: ("drafted", None)})
    assert back["publish"]["table"] == "sales.daily"
    kept, asked = ai_guess.fixes(graph, {}, "Totals, e.g. by day", orders(), None)
    assert kept["publish"]["table"] == "sales.daily" and not asked


def columns_of(query):
    ctx = SessionContext()
    ctx.from_arrow(pa.table(dict(day=[1], amount=[2], total_amount=[3])), name="o")
    return ctx.sql(query).to_arrow_table().to_pylist()


@pytest.mark.parametrize("query", [
    "SELECT day, SUM(amount) AS amount FROM o GROUP BY day",
    "SELECT day, SUM(amount) amount FROM o GROUP BY day ORDER BY amount",
    "SELECT amount, day FROM o",
    "SELECT o.amount FROM o",
    "SELECT amount + 1 AS more, amount FROM o ORDER BY amount",
    "SELECT day, amount FROM o WHERE amount > 0",
    "SELECT coalesce(amount, 0, total_amount) AS x FROM o",
])
def test_the_result_keeps_its_names(query):
    graph = dict(
        o=dict(type="file", path="o.csv"),
        q=dict(type="sql", inputs=["o"], query=query),
    )
    changed = ai_edit.rename_column(graph, "amount", "total_amount", True)["q"]["query"]
    assert "total_amount" in changed
    before, after = columns_of(query), columns_of(changed)
    assert list(before[0]) == list(after[0])
    assert before != after  # It reads the other column.


def test_groups_and_later_steps_keep_the_names():
    graph = dict(
        o=dict(type="file", path="o.csv"),
        sum=dict(type="aggregate", inputs=["o"], group_by="amount",
                 metrics=dict(amount="SUM(amount)")),
        more=dict(type="filter", inputs=["sum"], condition="amount > 1"),
        check=dict(type="check", inputs=["more"], not_null=["amount"]),
    )
    found = ai_edit.rename_column(graph, "amount", "total_amount", True)
    assert found["sum"]["group_by"] == dict(amount="total_amount")
    assert found["sum"]["metrics"] == dict(amount="SUM(total_amount)")
    assert found["more"] == graph["more"] and found["check"] == graph["check"]
