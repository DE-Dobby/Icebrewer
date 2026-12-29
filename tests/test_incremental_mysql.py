"""Reading the changed rows of MySQL.

The first tests look at what is sent to a server. The others need --mysql and
compare with a full read of a real MySQL 8.4.
"""

import os
import random
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import pytest

from icebrewer import incremental

from incremental_source import loaded, mark, run, write

KEY = "ICEBREWER_CONNECTION_LIVE"


def plan(column="at", mode="upsert", found=None):
    steps = {
        "orders": {"type": "database", "connection": "live", "incremental": column},
        "out": {"type": "load", "inputs": ["orders"], "table": "a.b", "mode": mode},
    }
    steps["orders"]["query"] = "SELECT * FROM t WHERE v LIKE 'a%'"
    catalog = SimpleNamespace(table_exists=lambda name: False)
    made = incremental.Plan(
        catalog, steps, "orders", "out", from_start=False, lenient=False
    )
    if found:
        made.mark = dict(
            source=made.source, column=column, type=found[0], value=found[1]
        )
    return made, steps["orders"]


@pytest.mark.parametrize(
    "code,found,high,where,params",
    [
        ("DATETIME", None, datetime(2025, 1, 2), "`at` <= CAST(%s AS DATETIME(6))",
         ["2025-01-02T00:00:00.000000"]),
        ("TIMESTAMP", ("zoned", "2025-01-01T12:00:00.000000+00:00"),
         datetime(2025, 1, 2),
         "`at` >= CAST(%s AS DATETIME(6)) AND `at` <= CAST(%s AS DATETIME(6))",
         ["2025-01-01T11:50:00.000000", "2025-01-02T00:00:00.000000"]),
        ("DATE", ("date", "2025-01-02"), date(2025, 1, 2),
         "`at` >= CAST(%s AS DATE) AND `at` <= CAST(%s AS DATE)",
         ["2025-01-01", "2025-01-02"]),
        ("LONGLONG", ("int", "5"), 9, "`at` >= %s AND `at` <= %s", [5, 9]),
    ],
)
def test_bounds_sent(code, found, high, where, params):
    pytest.importorskip("pymysql")
    from pymysql.constants import FIELD_TYPE

    made, step = plan(found=found)
    cursor = MagicMock()
    cursor._result.fields = [
        SimpleNamespace(name="at", type_code=getattr(FIELD_TYPE, code), length=8)
    ]
    cursor.fetchall.side_effect = [[], [(high, 0)]]
    query, values = made.mysql(cursor, step, step["query"])
    # The query's own % is doubled, since the bounds are filled in with %.
    assert "LIKE 'a%%'" in query and query.endswith("WHERE " + where)
    assert values == params
    counted = cursor.execute.call_args_list[-1].args[0]
    assert "LIKE 'a%'" in counted and counted.startswith("SELECT MAX(`at`)")
    assert ("MONTH(`at`)" in counted) == (code != "LONGLONG")


@pytest.fixture
def live(mysql, monkeypatch):
    """A second connection which can commit late."""
    import pymysql

    url = urlsplit(os.environ[KEY])
    opened = []

    def connect():
        opened.append(
            pymysql.connect(
                host=url.hostname,
                port=url.port,
                user=url.username,
                password=url.password,
                database=url.path[1:],
                autocommit=True,
                ssl_disabled=True,
            )
        )
        return opened[-1]

    with mysql.cursor() as cursor:
        cursor.execute("DROP TABLE IF EXISTS incremental_orders")
    yield connect
    for db in opened:
        db.close()


def execute(db, sql, *values):
    with db.cursor() as cursor:
        cursor.execute(sql, values or None)
        return cursor.fetchall()


def doc(source, mode="upsert", column="updated_at"):
    key = ", key: id" if mode == "upsert" else ""
    return f"""collect:
  orders:
    connection: live
    {source}
    incremental: {column}
serve:
  shop.orders: {{from: orders, mode: {mode}{key}}}
"""


QUERIES = {
    "table": "table: incremental_orders",
    "query": "query: |\n"
    "      SELECT id, updated_at, v, 'at 100%' AS odd\n"
    "      FROM incremental_orders WHERE v <> ':hidden %s' -- a comment at the end",
}


@pytest.mark.mysql
@pytest.mark.parametrize("source", QUERIES)
@pytest.mark.parametrize("kind", ["datetime(6)", "timestamp(6)", "date", "bigint"])
def test_random_changes_and_late_commits(tmp_path, live, source, kind):
    chance = random.Random(f"{source} {kind}")
    db, late = live(), live()
    execute(db, "SET time_zone = '+00:00'")
    execute(late, "SET time_zone = '+00:00'")
    execute(
        db,
        f"CREATE TABLE incremental_orders(id bigint PRIMARY KEY,"
        f" updated_at {kind} NULL, v text)",
    )
    path = write(tmp_path, doc(QUERIES[source]))
    start = datetime(2025, 3, 9, 1, 0, 0, 123456)
    clock, ids = 0, 0

    def value(tick):
        if kind == "bigint":
            return tick
        if kind == "date":
            return date(2025, 1, 1) + timedelta(days=tick)
        return start + timedelta(minutes=tick)

    def change(on):
        nonlocal clock, ids
        clock += chance.choice([0, 0, 1, 2])
        ids += 1
        execute(
            on,
            "INSERT INTO incremental_orders VALUES (%s, %s, %s)",
            ids,
            value(clock),
            f"n{ids}",
        )

    change(db)
    run(tmp_path, path)
    for turn in range(10):
        execute(late, "BEGIN")
        change(late)
        for _ in range(chance.randint(0, 3)):
            change(db)
        held = kind.startswith(("datetime", "timestamp"))
        if not held:
            execute(late, "COMMIT")
        run(tmp_path, path)
        if held:
            execute(late, "COMMIT")
            run(tmp_path, path)
        expected = [
            row[0] for row in execute(db, "SELECT id FROM incremental_orders ORDER BY id")
        ]
        assert [r["id"] for r in loaded(tmp_path)] == expected, (turn, mark(tmp_path))


@pytest.mark.mysql
def test_append_by_a_growing_id(tmp_path, live):
    db = live()
    execute(
        db,
        "CREATE TABLE incremental_orders(id bigint unsigned AUTO_INCREMENT"
        " PRIMARY KEY, v text)",
    )
    path = write(tmp_path, doc("table: incremental_orders", "append", "id"))
    for turn in range(6):
        for _ in range(turn % 3):
            execute(db, "INSERT INTO incremental_orders(v) VALUES ('x')")
        run(tmp_path, path)
        expected = [
            row[0] for row in execute(db, "SELECT id FROM incremental_orders ORDER BY id")
        ]
        assert [r["id"] for r in loaded(tmp_path)] == expected, turn


@pytest.mark.mysql
def test_refusals_from_the_server(tmp_path, live):
    db = live()
    execute(db, "SET sql_mode = ''")
    execute(
        db,
        "CREATE TABLE incremental_orders(id int PRIMARY KEY, updated_at datetime,"
        " flag tinyint(1))",
    )
    execute(db, "INSERT INTO incremental_orders VALUES (1, '2025-01-01', 1)")
    path = write(tmp_path, doc("table: incremental_orders"))
    run(tmp_path, path)
    kept = mark(tmp_path)
    for value, said in (
        (None, "Rows without updated_at: 1"),
        ("0000-00-00 00:00:00", "Rows without updated_at: 1"),
        ("9999-01-01", "value in the future"),
    ):
        execute(db, "REPLACE INTO incremental_orders VALUES (2, %s, 1)", value)
        with pytest.raises(ValueError, match=said):
            run(tmp_path, path)
        assert mark(tmp_path) == kept and len(loaded(tmp_path)) == 1
    path.write_text(doc("table: incremental_orders", column="flag"))
    with pytest.raises(ValueError, match="not a whole number"):
        run(tmp_path, path, from_start=True)
