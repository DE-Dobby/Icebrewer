"""What every calculation part must do, whichever engine it runs.

A new part subclasses :class:`Contract` and gives ``make``. Nothing here asks
for a result on which SQL dialects differ, such as ``1/2`` or the type of a
sum: the user's SQL is never translated. It asks for what the rest of
Icebrewer relies on.
"""

import gc
import weakref
from datetime import date, datetime, timedelta, timezone

import pyarrow as pa
import pytest

from icebrewer import calculation, memory, run_date
from icebrewer.calculation_errors import Errors
from icebrewer.datafusion_part import DataFusion
from icebrewer.state import SettingsError

BIG = 2**63 - 1
SEOUL = {"days_ago": 0, "timezone": "Asia/Seoul"}


def values(table):
    """Rows as plain values. A whole number is equal in any numeric type."""
    return [tuple(row.values()) for row in table.to_pylist()]


def step(kind, inputs=("a",), **settings):
    return dict(type=kind, inputs=list(inputs), **settings)


def run(s, *tables, stats=None):
    return calculation.transform(s, dict(zip(s["inputs"], tables)), stats)


ORDERS = pa.table(
    {
        "id": [1, 2, 3, 4],
        "name": ["ann", "bo", "ann", None],
        "amount": [10, 20, None, 40],
    }
)


class Contract:
    def make(self):
        raise NotImplementedError

    @pytest.fixture(autouse=True)
    def part(self):
        before = calculation.part()
        calculation.use(self.make())
        yield calculation.part()
        calculation.use(before)

    # The steps

    def test_sql(self):
        query = "SELECT id, upper(name) AS name FROM a WHERE amount > 15 ORDER BY id"
        out = run(step("sql", query=query), ORDERS)
        assert out.column_names == ["id", "name"]
        assert values(out) == [(2, "BO"), (4, None)]

    def test_sql_over_two_inputs(self):
        query = "SELECT count(*) AS n FROM a, b"
        out = run(step("sql", ("a", "b"), query=query), ORDERS, ORDERS)
        assert values(out) == [(16,)]

    def test_a_renamed_input_keeps_its_name_in_sql(self):
        s = step("sql", ("new",), query="SELECT id FROM old WHERE id = 1")
        s["_original"] = ["old"]
        assert values(run(s, ORDERS)) == [(1,)]

    def test_filter_keeps_order_and_counts_what_null_removed(self):
        stats = {}
        out = run(step("filter", condition="amount >= 20"), ORDERS, stats=stats)
        assert out.column_names == ORDERS.column_names
        assert out["id"].to_pylist() == [2, 4]
        assert stats["null_removed"] == 1

    def test_aggregate(self):
        s = step("aggregate", group_by={"who": "name"}, metrics="sum(amount) AS total")
        out = run(s, ORDERS)
        assert out.column_names == ["who", "total"]
        assert sorted(values(out), key=repr) == sorted(
            [("ann", 10), ("bo", 20), (None, 40)], key=repr
        )

    def test_aggregate_refuses_a_group_of_several_expressions(self):
        s = step("aggregate", group_by={"g": "id, name"}, metrics="count(*) AS n")
        with pytest.raises(ValueError):
            run(s, ORDERS)

    def test_aggregate_refuses_names_which_differ_by_case_only(self):
        s = step("aggregate", group_by="name", metrics='count(*) AS "NAME"')
        with pytest.raises(ValueError):
            run(s, ORDERS)

    @pytest.mark.parametrize(
        "how,ids", [("inner", [1, 2]), ("left", [1, 2, 3, 4]), ("full", [1, 2, 3, 4, 9])]
    )
    def test_join(self, how, ids):
        right = pa.table(
            {"id": pa.array([1, 2, 9], pa.int32()), "name": ["x", "y", "z"]}
        )
        stats = {}
        s = step("join", ("a", "b"), key="id", how=how)
        out = run(s, ORDERS, right, stats=stats)
        assert out.column_names == ["id", "name", "amount", "b_name"]
        assert sorted(out["id"].to_pylist()) == ids
        assert stats["renamed"] == {"name": "b_name"}

    def test_join_of_an_input_with_itself(self):
        out = run(step("join", ("a", "a"), key="id", take=[]), ORDERS, ORDERS)
        assert sorted(out["id"].to_pylist()) == [1, 2, 3, 4]

    def test_dedupe(self):
        out = run(step("dedupe", key="name"), ORDERS)
        assert sorted(out["name"].to_pylist(), key=repr) == sorted(
            ["ann", "bo", None], key=repr
        )

    def test_dedupe_keep_and_union(self):
        kept = run(step("dedupe", key=["name"], keep={"latest": "id"}), ORDERS)
        assert kept["id"].to_pylist() == [2, 3, 4]
        both = run(step("union", ("a", "b")), ORDERS, ORDERS)
        assert len(both) == 8

    def test_tidy(self):
        s = step(
            "tidy",
            columns={
                "number": {"from": "id"},
                "twice": {"sql": "amount * 2"},
                "who": {"sql": "coalesce(name, '?') -- a comment"},
            },
            skip=["amount", "name"],
        )
        out = run(s, ORDERS)
        assert out.column_names == ["number", "twice", "who"]
        assert values(out) == [
            (1, 20, "ann"),
            (2, 40, "bo"),
            (3, None, "ann"),
            (4, 80, "?"),
        ]

    @pytest.mark.parametrize(
        "expression",
        [
            "sum(id)",
            "row_number() OVER ()",
            "(SELECT max(id) FROM a)",
            "id, name",
            "random()",
            "no_such_column",
        ],
    )
    def test_tidy_takes_one_value_per_row(self, expression):
        with pytest.raises(SettingsError):
            run(step("tidy", columns={"x": {"sql": expression}}), ORDERS)

    def test_a_result_can_be_stored_and_calculated_again(self):
        data = pa.table(
            {
                "s": ["a long text which no view holds inline"],
                "t": pa.array([datetime(2024, 1, 1)], pa.timestamp("us")),
            }
        )
        out = run(step("sql", query="SELECT s, t, lower(s) AS l FROM a"), data)
        for field in out.schema:
            assert not pa.types.is_string_view(field.type)
            assert not (pa.types.is_timestamp(field.type) and field.type.unit == "ns")
        assert values(run(step("sql", query="SELECT l FROM a"), out))

    def test_column_names_are_quoted(self):
        data = pa.table({'a "b" c': [1, 1], "순번": [1, 2]})
        assert len(run(step("dedupe", key=['a "b" c']), data)) == 1
        s = step("aggregate", group_by={"g h": '"순번"'}, metrics="count(*) AS n")
        assert run(s, data).column_names == ["g h", "n"]

    def test_an_empty_column_does_not_fail_what_works_with_values(self):
        data = pa.table({"v": pa.nulls(2), "id": [1, 2]})
        out = run(step("sql", query="SELECT sum(v) AS s FROM a"), data)
        assert out["s"].to_pylist() == [None]
        assert len(run(step("filter", condition="v > 0"), data)) == 0

    # Right or refused

    @pytest.mark.parametrize(
        "query,exact",
        [
            ("SELECT v + v AS x FROM a", [2 * BIG, 2]),
            ("SELECT v * 3 AS x FROM a", [3 * BIG, 3]),
            ("SELECT sum(v) AS x FROM a", [BIG + 1]),
        ],
    )
    def test_no_number_wraps_around(self, query, exact):
        try:
            out = run(step("sql", query=query), pa.table({"v": [BIG, 1]}))
        except ValueError:
            return
        assert out["x"].to_pylist() == pytest.approx(exact, rel=1e-15)

    @pytest.mark.parametrize("year", [1500, 2500])
    def test_dates_far_from_today(self, year):
        data = pa.table({"d": pa.array([date(year, 5, 17)])})
        query = "SELECT date_trunc('month', d) AS m FROM a"
        try:
            out = run(step("sql", query=query), data)
        except ValueError:
            return
        found = out["m"][0].as_py()
        assert (found.year, found.month, found.day) == (year, 5, 1)

    # Only the given tables, and only reading

    @pytest.mark.parametrize(
        "query",
        [
            "CREATE TABLE b AS SELECT * FROM a",
            "INSERT INTO a SELECT * FROM a",
            "DROP TABLE a",
            "SET x = 1",
            "COPY a TO '{folder}/out.csv'",
            "SELECT * FROM '{folder}/secret.csv'",
            "SELECT * FROM read_csv('{folder}/secret.csv')",
            "SELECT 1 AS x; SELECT 2 AS y",
            "SELECT * FROM no_such_table",
            "SELEC id FROM a",
        ],
    )
    def test_refused_sql(self, tmp_path, query):
        (tmp_path / "secret.csv").write_text("x\n1\n")
        with pytest.raises(ValueError):
            run(step("sql", query=query.format(folder=tmp_path)), ORDERS)
        assert sorted(p.name for p in tmp_path.iterdir()) == ["secret.csv"]

    def test_a_step_without_a_rule_takes_no_run_date(self):
        s = step("tidy", columns={"d": {"sql": "$run_date"}})
        with pytest.raises(ValueError, match="Column d: .*needs run_date"):
            run(s, ORDERS)

    # The run date

    def test_run_date_is_a_date_of_the_jobs_time_zone(self):
        start = datetime(2024, 6, 1, 15, tzinfo=timezone.utc)  # 2 June in Seoul
        tick = timedelta(microseconds=1)
        times = [start - tick, start, start + timedelta(1) - tick, start + timedelta(1)]
        data = pa.table(
            {"id": range(4), "t": pa.array(times, pa.timestamp("us", "UTC"))}
        )
        with run_date.bound(SEOUL, "2024-06-02"):
            for condition in (
                "CAST(t AS DATE) = $run_date",
                "t >= $run_date AND t < $run_date + INTERVAL '1 day'",
            ):
                out = run(step("filter", condition=condition), data)
                assert out["id"].to_pylist() == [1, 2], condition
                assert out.schema.field("t").type == pa.timestamp("us", "UTC")
            out = run(step("sql", query="SELECT $run_date AS d FROM a"), data)
            assert out["d"][0].as_py() == date(2024, 6, 2)
            out = run(step("tidy", columns={"d": {"sql": "$run_date"}}), data)
            assert out["d"][0].as_py() == date(2024, 6, 2)

    def test_run_date_needs_a_rule(self):
        with pytest.raises(ValueError, match="run_date"):
            run(step("sql", query="SELECT $run_date AS d FROM a"), ORDERS)

    # Questions before a run

    def test_columns(self, part):
        schemas = {"a": ORDERS.schema}
        found = part.columns("SELECT id, name AS who FROM a", schemas)
        assert found.names == ["id", "who"]
        with pytest.raises(SettingsError):
            part.columns("SELECT nothing FROM a", schemas)

    def test_lineage(self, part):
        schema, flows, rows = part.lineage(
            "SELECT id, amount + 1 AS more FROM a WHERE name IS NOT NULL",
            {"a": ORDERS.schema},
        )
        assert schema.names == ["id", "more"]
        for column, source in (("id", "id"), ("more", "amount")):
            flow = flows[column]
            # What a part cannot follow it says so, and leaves nothing out.
            assert ("a", source) in flow.value or flow.unknown
            assert ("a", "name") in flow.influence or flow.unknown

    @pytest.mark.parametrize(
        "query,expected",
        [
            ("SELECT id FROM a", False),
            ("SELECT id FROM a WHERE amount > 1", False),
            ("SELECT sum(amount) FROM a", True),
            ("SELECT DISTINCT name FROM a", True),
            ("SELECT name, count(*) FROM a GROUP BY name", True),
        ],
    )
    def test_summarizes(self, part, query, expected):
        assert part.summarizes(query, {"a": ORDERS.schema}) is expected

    def test_errors(self, part):
        """How a part's texts are put into words. It may recognise none."""
        assert isinstance(part.errors, Errors)

    def test_functions(self, part):
        names = part.functions()
        assert names == sorted(set(names))
        assert {"sum", "lower"} <= set(names)

    # Memory

    @pytest.mark.parametrize(
        "s",
        [
            step("sql", query="SELECT * FROM a"),
            step("tidy", columns={"x": {"sql": "id + 1"}}),
        ],
    )
    def test_the_memory_limit_is_asked_and_passed_on(self, monkeypatch, s):
        def reached():
            raise memory.LimitExceeded("Memory limit")

        monkeypatch.setattr(memory, "allowance", reached)
        with pytest.raises(memory.LimitExceeded):
            run(s, ORDERS)

    def test_no_input_is_held_after_the_step(self):
        data = pa.table({"v": list(range(1000))})
        held = weakref.ref(data)
        out = run(step("sql", query="SELECT v + 1 AS w FROM a"), data)
        del data
        gc.collect()
        assert held() is None and len(out) == 1000


class TestDataFusion(Contract):
    def make(self):
        return DataFusion()
