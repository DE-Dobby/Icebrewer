"""A way without a column which takes a filter out is asked, with the numbers."""

import pyarrow as pa
import pyarrow.compute as pc

from icebrewer import ai_calc, ai_gone, ai_guess

GRAPH = dict(
    orders=dict(type="file", path="orders.csv"),
    paid=dict(type="filter", inputs=["orders"], condition="status = 'paid'"),
    publish=dict(type="load", inputs=["paid"], table="sales.paid", mode="overwrite"),
)


def calculate_over(table):
    def calculate(graph):
        calc = ai_calc.Calculation()
        calc.data["orders"] = table
        if "paid" in graph:
            column = graph["paid"]["condition"].split()[0]
            calc.data["paid"] = table.filter(pc.equal(table[column], "paid"))
        return calc

    return calculate


def ask(table):
    mended = ai_gone.without(GRAPH, "status")
    return ai_gone.asked(GRAPH, "status", mended, calculate_over(table))


def test_the_filter_moves_to_a_column_which_holds_its_value():
    graph, calc, [item] = ask(pa.table(dict(state=["paid", "cancelled", "refund"],
                                            amount=[100, 900, 50])))
    assert graph["paid"]["condition"] == "state = 'paid'"
    assert item["selected"] == "with" and item["important"]
    assert [o["label"][1]["totals"] for o in item["options"]] == ["amount 100", "amount 1,050"]
    assert [o["label"][1]["rows"] for o in item["options"]] == ["1", "3"]
    assert "paid" not in ai_guess.apply(graph, [item], {item["id"]: ("without", None)})


def test_with_no_such_column_nothing_is_chosen_for_the_person():
    graph, calc, [item] = ask(pa.table(dict(city=["a", "b"], amount=[100, 900])))
    assert "paid" not in graph
    assert item["selected"] is None
    assert [o["id"] for o in item["options"]] == ["without"]
    assert item["options"][0]["label"][1] == dict(rows="2", totals="amount 1,000")
    assert calc.data.keys() == {"orders"}


def test_no_question_where_no_filter_goes():
    mended = ai_guess.ai_edit.rename_column(GRAPH, "status", "state")
    table = pa.table(dict(state=["paid"], amount=[1]))
    assert ai_gone.asked(GRAPH, "status", mended, calculate_over(table))[2] == []
