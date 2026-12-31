""""Find tables" of a database step, against stand-ins for the two drivers: no
database runs on the computer of these tests."""

import threading
import time

import pytest

from icebrewer import database, db_tables

URL = "postgresql://reader:privatepass@localhost/shop"


class Postgres:
    """Answers the statements by what they ask, and keeps them."""

    said = []
    tables = [("public", "orders", "r", 1248000, 3), ("audit", "logins", "p", None, 6),
              ("public", "odd.name", "r", 3, 1)]
    described = [("order_id", "bigint", "int8", True), ("status", "text", "text", False),
               ("updated_at", "timestamp without time zone", "timestamp", False)]
    fail = None

    def __init__(self, **options):
        self.options = options
        self._usock = None
        self.columns = []

    def register_in_adapter(self, *args):
        pass

    def close(self):
        pass

    def run(self, sql, **params):
        type(self).said.append((sql, params))
        if self.fail and sql.lstrip().startswith("SELECT n.nspname"):
            raise self.fail
        if sql.lstrip().startswith("SELECT n.nspname"):
            return self.tables
        if sql.lstrip().startswith("SELECT a.attname"):
            return self.described
        if sql.startswith("SELECT pg_backend_pid"):
            return [[7]]
        if sql.startswith("FETCH 0"):
            self.columns = [
                {"name": "order_id", "type_oid": 20}, {"name": "status", "type_oid": 25},
                {"name": "updated_at", "type_oid": 1114},
            ]
            self.left = 9
            return []
        if sql.startswith("FETCH"):
            n = min(int(sql.split()[1]), self.left)
            self.left -= n
            return [[i, "paid " + "x" * 500, None] for i in range(n)]
        return []

@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP_DB", URL)
    monkeypatch.setattr("pg8000.native.Connection", Postgres)
    Postgres.said, Postgres.fail = [], None
    return tmp_path


def ask(root, **body):
    return db_tables.request(root, {"connection": "shop_db", **body})


def test_the_list_has_columns_and_estimates_and_only_reads(project):
    found = ask(project, op="list", search="Orde")
    assert found == {
        "tables": [
            {"table": "public.orders", "columns": 3, "rows": 1248000},
            # Nothing was analyzed, so no estimate. A name which a step cannot
            # hold is listed and left to "read with SQL".
            {"table": "audit.logins", "columns": 6, "rows": None},
            {"table": "public.odd.name", "columns": 1, "rows": 3, "sql": True},
        ],
        "more": False,
    }
    said = [sql for sql, _ in Postgres.said]
    assert said[0] == "BEGIN READ ONLY" and said[1].startswith("SET LOCAL statement_timeout")
    assert Postgres.said[2][1] == {"wanted": "orde"}
    assert f"LIMIT {db_tables.MOST + 1}" in said[2]


def test_a_long_list_is_cut_and_said_to_be(project, monkeypatch):
    monkeypatch.setattr(Postgres, "tables", [("public", f"t{i}", "r", 1, 1) for i in range(201)])
    found = ask(project, op="list")
    assert len(found["tables"]) == 200 and found["more"]


def test_one_table_gives_columns_key_and_five_short_rows(project):
    found = ask(project, op="table", table="public.orders")
    assert [c["name"] for c in found["columns"]] == ["order_id", "status", "updated_at"]
    assert [c["key"] for c in found["columns"]] == [True, False, False]
    assert [c["goes_on"] for c in found["columns"]] == [True, False, True]
    assert len(found["rows"]) == db_tables.ROWS
    assert len(found["rows"][0]["status"]) == db_tables.CELL + 1
    assert "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY" in [s for s, _ in Postgres.said]


@pytest.mark.parametrize("table", ["orders; DROP TABLE x", 'a."b"', "a.b.c", None])
def test_only_a_name_is_read(project, table):
    found = ask(project, op="table", table=table) if table else None
    if table:
        assert "error" in found
    assert not Postgres.said


def test_an_error_holds_no_password(project):
    Postgres.fail = RuntimeError("could not log in postgresql://reader:privatepass@localhost")
    found = ask(project, op="list")
    assert found["error"].startswith("Database read failed (shop_db).")
    assert "privatepass" not in found["error"] and "localhost" not in found["error"]
    assert db_tables.request(project, {"op": "list", "connection": "shop_db"}, "ko")[
        "error"
    ].startswith("데이터베이스 읽기 실패")


def test_a_connection_which_is_not_there(tmp_path):
    found = ask(tmp_path, op="list")
    assert "ICEBREWER_CONNECTION_SHOP_DB" in found["error"]


def test_stop_ends_this_request_alone(project, monkeypatch):
    waiting, shut = threading.Event(), threading.Event()

    class Socket:
        def shutdown(self, how):
            shut.set()

    class Slow(Postgres):
        def __init__(self, **options):
            super().__init__(**options)
            self._usock = Socket()

        def run(self, sql, **params):
            if sql.lstrip().startswith("SELECT n.nspname"):
                waiting.set()
                shut.wait(5)
                raise ConnectionError("closed")
            return []

    monkeypatch.setattr("pg8000.native.Connection", Slow)
    found = []
    thread = threading.Thread(target=lambda: found.append(ask(project, op="list", id="a1")))
    thread.start()
    assert waiting.wait(5)
    start = time.monotonic()
    db_tables.request(project, {"op": "stop", "id": "a1"})
    thread.join(5)
    assert found == [{"stopped": True}] and time.monotonic() - start < 2
    assert not db_tables._stops and not database._sockets


class Cursor:
    said = []

    def execute(self, sql, params=None):
        self.said.append((sql, params))
        self.sql = sql

    def fetchall(self):
        if "information_schema.TABLES" in self.sql:
            return [("shop", "orders", "BASE TABLE", 51200), ("shop", "seen", "VIEW", None)]
        if "COUNT(*)" in self.sql:
            return [("shop", "orders", 7), ("shop", "seen", 2)]
        return []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


def test_mysql_list(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP_DB", "mysql://reader:pw@localhost/shop")

    class Connection:
        _sock = None

        def cursor(self):
            return Cursor()

        def close(self):
            pass

    monkeypatch.setattr("pymysql.connect", lambda **options: Connection())
    Cursor.said = []
    assert ask(tmp_path, op="list") == {
        "tables": [
            {"table": "shop.orders", "columns": 7, "rows": 51200},
            {"table": "shop.seen", "columns": 2, "rows": None},
        ],
        "more": False,
    }
    said = [sql for sql, _ in Cursor.said]
    assert "START TRANSACTION READ ONLY" in said
    assert said.index("START TRANSACTION READ ONLY") < 3
