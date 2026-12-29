"""Real MySQL 8.4 checks on a temporary local instance."""

import json
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pyarrow as pa
import pytest

from icebrewer import database

pytestmark = pytest.mark.mysql


def read(query, **options):
    return database.read({"connection": "live", "query": query, **options})


def test_types(mysql):
    with mysql.cursor() as cur:
        cur.execute("SET time_zone='+09:00'")
        cur.execute("SET sql_mode=''")
        cur.execute("""CREATE TABLE kinds (id bigint unsigned, amount decimal(28,6),
         dt datetime(6), ts timestamp(6) NULL, paid tinyint(1), payload json,
         status enum('paid','open'), raw blob, title varchar(80), duration time(6),
         flag bit(1), mask bit(10), bad date)""")
        cur.execute("""INSERT INTO kinds VALUES
         (18446744073709551615,12345678901234567890.123456,
         '2025-01-01 09:01:02.123456','2025-01-01 09:01:02.123456',
         1,'{"n":10}','paid',X'00ff','주문🍧','-25:01:02.123456',b'1',b'1000000001','0000-00-00' )""")
        cur.execute("INSERT INTO kinds () VALUES ()")
    query = "SELECT id,amount,dt,ts,paid,payload,status,raw,title,duration FROM kinds ORDER BY id DESC"
    data = read(query)
    a, b = data.to_pylist()
    assert data.schema.field("id").type == pa.uint64()
    assert a["id"] == 2**64 - 1 and a["amount"] == Decimal(
        "12345678901234567890.123456"
    )
    assert data.schema.field("amount").type == pa.decimal128(28, 6)
    assert a["dt"] == datetime(2025, 1, 1, 9, 1, 2, 123456)
    assert a["ts"] == datetime(2025, 1, 1, 0, 1, 2, 123456, tzinfo=UTC)
    assert a["paid"] is True and json.loads(a["payload"]) == {"n": 10}
    assert a["status"] == "paid" and a["raw"] == b"\x00\xff" and a["title"] == "주문🍧"
    assert a["duration"] == -timedelta(
        hours=25, minutes=1, seconds=2, microseconds=123456
    )
    assert all(x is None for x in b.values())
    empty = read("SELECT * FROM (" + query + ") AS empty_rows WHERE FALSE")
    assert not len(empty) and data.schema == empty.schema
    with pytest.raises(database.SourceError, match="zero date"):
        read("SELECT bad FROM kinds")
    assert read("SELECT flag,mask FROM kinds WHERE id IS NOT NULL").to_pylist() == [
        {"flag": True, "mask": 513}
    ]


def test_limits(mysql):
    with pytest.raises(database.SourceError, match="row_limit"):
        read("SELECT 1 as id UNION ALL SELECT 2", row_limit=1)
    with pytest.raises(database.SourceError, match="128 MiB"):
        read(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<513) SELECT repeat('a',262144) AS txt FROM n"
        )


def test_snapshot(mysql, monkeypatch):
    with mysql.cursor() as cur:
        cur.execute("CREATE TABLE changing(id BIGINT PRIMARY KEY, value INT)")
        cur.executemany(
            "INSERT INTO changing VALUES(%s,1)", [(i,) for i in range(2048)]
        )
        cur.execute("SET innodb_lock_wait_timeout=2")
    original = database.collect

    def collect(fields, fetch, limit, sample):
        def fetch_batch(n):
            rows = fetch(n)
            if rows and rows[0][0] == 0:
                with mysql.cursor() as writer:
                    writer.execute("UPDATE changing SET value=2")
            return rows

        data = original(fields, fetch_batch, limit, sample)
        cursor = fetch.__self__
        cursor.execute("SELECT min(value) FROM changing")
        assert cursor.fetchall() == [(1,)]
        return data

    with monkeypatch.context() as patch:
        patch.setattr(database, "collect", collect)
        assert set(
            read("SELECT id,value FROM changing ORDER BY id")["value"].to_pylist()
        ) == {1}
    assert read("SELECT min(value) AS n FROM changing")["n"][0].as_py() == 2
    with pytest.raises(database.SourceError, match="read-only"):
        read("SELECT * FROM changing FOR UPDATE")


def test_read_only(mysql, monkeypatch):
    import pymysql

    original = database.collect

    def probe(fields, fetch, limit, sample):
        result = original(fields, fetch, limit, sample)
        with pytest.raises(pymysql.MySQLError) as err:
            fetch.__self__.execute("INSERT INTO write_probe VALUES (1)")
        assert err.value.args[0] == 1792
        return result

    monkeypatch.setattr(database, "collect", probe)
    with mysql.cursor() as writer:
        writer.execute("CREATE TABLE write_probe(id INT)")
    read("SELECT 1 AS test")


def test_failure(mysql, monkeypatch):
    key = "ICEBREWER_CONNECTION_LIVE"
    url = os.environ[key]
    with monkeypatch.context() as patch:
        patch.setenv(key, url.replace("reader:", "reader:wrong"))
        with pytest.raises(database.SourceError) as exc:
            read("SELECT 1")
        assert "wrong" not in str(exc.value) and url.split("@")[0].split(":")[
            -1
        ] not in str(exc.value)
    original = database.collect

    def collect(fields, fetch, limit, sample):
        assert fetch(1)
        with mysql.cursor() as writer:
            writer.execute(
                "KILL CONNECTION %s", (fetch.__self__.connection.thread_id(),)
            )
        return original(fields, fetch, limit, sample)

    monkeypatch.setattr(database, "collect", collect)
    with pytest.raises(database.SourceError, match="Database read failed"):
        read(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<513) SELECT repeat('a',16384) AS txt FROM n"
        )


@pytest.mark.parametrize("mode", ["disable", "verify-full"])
def test_tls(mysql, monkeypatch, mode):
    key = "ICEBREWER_CONNECTION_LIVE"
    monkeypatch.setenv(key, os.environ[key] + "?sslmode=" + mode)
    original = database.collect

    def probe(fields, fetch, limit, sample):
        assert bool(fetch.__self__.connection._secure) == (mode == "verify-full")
        return original(fields, fetch, limit, sample)

    monkeypatch.setattr(database, "collect", probe)
    result = read("SELECT 1 AS id")
    assert result["id"][0].as_py() == 1


def test_float_keeps_every_digit(mysql):
    with mysql.cursor() as cur:
        cur.execute(
            "CREATE TABLE singles(`a``%` float, b float(10,2), c double, d int)"
        )
        cur.execute("INSERT INTO singles VALUES(16777216, 1234567.89, 0.1, 1)")
        cur.execute("INSERT INTO singles VALUES(NULL, NULL, NULL, 2)")
    data = read("SELECT * FROM singles ORDER BY d")
    assert data.schema.types == [pa.float32(), pa.float32(), pa.float64(), pa.int32()]
    assert [list(row.values()) for row in data.to_pylist()] == [
        [16777216.0, 1234567.875, 0.1, 1],
        [None, None, None, 2],
    ]


@pytest.mark.parametrize("names", ["1 AS id, 2 AS id", "1 AS id, 2 AS ID"])
def test_duplicate_names(mysql, names):
    with pytest.raises(database.SourceError, match="Duplicate column names"):
        read("SELECT " + names)


def test_untrusted_certificate(mysql, monkeypatch):
    key = "ICEBREWER_CONNECTION_LIVE"
    monkeypatch.setenv(key, os.environ[key] + "?sslmode=verify-full")
    monkeypatch.delenv("SSL_CERT_FILE")
    with pytest.raises(database.SourceError, match=r"\(live\)\. TLS failed\."):
        read("SELECT 1 AS id")


def running(mysql):
    with mysql.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.processlist"
            " WHERE command='Query' AND info LIKE '%BENCHMARK%'"
            " AND id<>CONNECTION_ID()"
        )
        return cur.fetchone()[0]


# A query which computes does not notice that its client has left.
BUSY = "SELECT BENCHMARK(1000000000, SHA2(1, 256)) AS a"


def test_timeout_ends_the_query_on_the_server(mysql, monkeypatch):
    monkeypatch.setattr(database, "TIMEOUT", 2)
    with pytest.raises(database.SourceError, match="timed out"):
        read(BUSY)
    time.sleep(1)
    assert running(mysql) == 0


def test_stop_ends_a_read_in_another_thread(mysql):
    seen = []

    def waiting():
        try:
            read(BUSY)
        except BaseException as exc:
            seen.append(exc)

    thread = threading.Thread(target=waiting, daemon=True)
    thread.start()
    for _ in range(100):
        if running(mysql):
            break
        time.sleep(0.1)
    database.stop()
    thread.join(5)
    assert not thread.is_alive() and type(seen[0]) is InterruptedError
    time.sleep(1)
    assert running(mysql) == 0


def test_a_query_of_one_row_runs_once(mysql):
    started = time.monotonic()
    assert read("SELECT SLEEP(2) AS a")["a"].to_pylist() == [0]
    assert time.monotonic() - started < 3.5
