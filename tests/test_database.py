import json
import socket
import subprocess
import sys
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pyarrow as pa
import pytest

from icebrewer import cli, database, jobs, pipeline, preview, server, storage

KEY = "ICEBREWER_CONNECTION_SHOP_DB"
DOC = """collect:
  orders:
    connection: shop_db
    table: public.orders
    row_limit: 5000
serve:
  sales.orders:
    from: orders
    mode: create
"""


@pytest.mark.parametrize(
    "source",
    [
        {"connection": "postgres://user:secret@localhost/db", "table": "orders"},
        {"table": "public.orders; DELETE FROM orders"},
        {"query": "select 1; select 2"},
        {"query": "SELECT 'postgresql://user:secret@localhost/shop'"},
        {"query": "DELETE FROM orders"},
        {"query": "SELECT 1", "table": "orders"},
        {"table": "orders", "row_limit": True},
        {"table": "orders", "row_limit": 0},
        {"table": "orders", "password": "secret"},
    ],
)
def test_invalid_source(source):
    with pytest.raises(ValueError) as exc:
        pipeline.source({"connection": "shop_db", **source})
    assert "secret" not in str(exc.value)


@pytest.mark.parametrize(
    "q",
    [
        "WITH gone AS (DELETE FROM orders RETURNING *) SELECT * FROM gone",
        "SELECT * INTO another FROM orders",
        "SELECT * FROM orders FOR UPDATE",
        "SELECT 1 INTO OUTFILE '/tmp/a'",
    ],
)
def test_select_only(q):
    pytest.importorskip("sqlglot")
    with pytest.raises(database.SourceError):
        database.statement({"query": q}, "mysql" if "OUTFILE" in q else "postgres")


def test_driver_failure_is_private(tmp_path, monkeypatch, capsys, caplog):
    url = "mysql://privateuser:privatepass@privatehost/shop"
    monkeypatch.setenv(KEY, url)
    path = tmp_path / "orders.yaml"
    path.write_text(DOC)

    def fail(*args):
        raise RuntimeError("driver failed " + url)

    monkeypatch.setattr(database, "mysql", fail)
    report = server.request(path, "open", {})
    with pytest.raises(ValueError, match="Database read failed") as exc:
        jobs.run(tmp_path, path, "bad")
    verdict = server.request(path, "verify", report)
    assert not verdict["ok"]
    history = jobs.logs(tmp_path, "orders", "bad")
    assert history["status"] == "failed"
    monkeypatch.setattr(
        sys, "argv", ["icebrewer", "test-connection", "shop_db", "--lang", "en"]
    )
    with pytest.raises(SystemExit):
        cli.main()
    output = str(
        (
            report,
            verdict,
            history,
            exc.value,
            capsys.readouterr(),
            caplog.text,
            path.read_text(),
        )
    )
    for secret in ("privateuser", "privatepass", "privatehost"):
        assert secret not in output


@pytest.mark.parametrize(
    "driver,scheme,extra",
    [("pg8000.native", "postgresql", "postgres"), ("pymysql", "mysql", "mysql")],
)
def test_missing_driver(driver, scheme, extra, monkeypatch):
    monkeypatch.setenv(KEY, f"{scheme}://user@localhost/shop")
    monkeypatch.setitem(sys.modules, driver, None)
    with pytest.raises(database.SourceError) as exc:
        database.read({"connection": "shop_db", "table": "orders"})
    assert f"icebrewer[{extra}]" in str(exc.value)


def test_mysql(monkeypatch):
    pymysql = pytest.importorskip("pymysql")
    from pymysql.constants import FIELD_TYPE as t
    from pymysql.constants import FLAG

    monkeypatch.setenv(KEY, "mysql://user:secret@127.0.0.1/shop")
    connect = MagicMock()
    monkeypatch.setattr(pymysql, "connect", connect)
    db = connect.return_value
    cur = db.cursor.return_value.__enter__.return_value

    def field(name, code, length=10, scale=0, flags=0):
        return SimpleNamespace(
            name=name,
            type_code=code,
            length=length,
            scale=scale,
            flags=flags,
            charsetnr=45,
        )

    cur._result.fields = [
        field("id", t.LONGLONG, flags=FLAG.UNSIGNED),
        field("total", t.NEWDECIMAL, 14, 2),
        field("paid", t.TINY, 1),
        field("created", t.TIMESTAMP),
        field("payload", t.JSON),
    ]
    row = [2**64 - 1, Decimal("1.20"), 1, datetime(2025, 1, 1), '{"v":1}']
    cur.fetchmany.side_effect = [[row], [[None] * 5], []]
    step = {"connection": "shop_db", "table": "shop.orders", "row_limit": 2}
    result = database.read(step)
    assert result.schema.types == [
        pa.uint64(),
        pa.decimal128(12, 2),
        pa.bool_(),
        pa.timestamp("us", "UTC"),
        pa.string(),
    ]
    assert result["id"].to_pylist() == [2**64 - 1, None]
    assert result["created"][0].as_py() == datetime(2025, 1, 1, tzinfo=UTC)
    commands = [call.args[0] for call in cur.execute.call_args_list]
    assert "REPEATABLE READ" in commands[1]
    assert "CONSISTENT SNAPSHOT, READ ONLY" in commands[2]
    assert "`shop`.`orders`" in commands[3] and commands[3].endswith("LIMIT 3")
    db.rollback.assert_called_once()
    db.close.assert_called_once()
    row[3] = "0000-00-00 00:00:00"
    cur.fetchmany.side_effect = [[row]]
    with pytest.raises(ValueError, match="zero date"):
        database.read(step)
    assert db.rollback.call_count == 2
    with pytest.raises(ValueError, match="GEOMETRY"):
        database.mysql_type(field("shape", t.GEOMETRY))


def test_limits(monkeypatch):
    fetch = MagicMock(return_value=[[1], [2]])
    fields = [("id", pa.int64())]
    with pytest.raises(ValueError, match="row_limit"):
        database.collect(fields, fetch, 1, None)
    fetch.assert_called_once_with(2)
    monkeypatch.setattr(database, "MAX_BYTES", 10)
    with pytest.raises(ValueError, match="128 MiB"):
        database.collect(fields, fetch, 2, None)


@pytest.fixture
def pg(tmp_path, monkeypatch):
    pytest.importorskip("pg8000")
    pytest.importorskip("sqlglot")
    pg_bin = pytest.importorskip("pgserver._commands").POSTGRES_BIN_PATH
    root = tmp_path / "pg"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    subprocess.run(
        [
            pg_bin / "initdb",
            "-D",
            root,
            "-U",
            "orders",
            "-A",
            "trust",
            "-E",
            "UTF8",
            "--no-locale",
        ],
        check=True,
        capture_output=True,
    )
    ctl = [pg_bin / "pg_ctl", "-D", root, "-w"]
    subprocess.run(
        [
            *ctl,
            "-l",
            tmp_path / "postgres.log",
            "-o",
            f"-h 127.0.0.1 -k '' -p {port}",
            "start",
        ],
        check=True,
    )
    try:
        monkeypatch.setenv(KEY, f"postgresql://orders@127.0.0.1:{port}/postgres")
        from pg8000.native import Connection

        db = Connection(
            host="127.0.0.1",
            port=port,
            user="orders",
            database="postgres",
            ssl_context=False,
        )
        try:
            db.run(
                "CREATE TABLE orders AS SELECT generate_series(1, 1200)::bigint AS id"
            )
        finally:
            db.close()
        yield port
    finally:
        subprocess.run([*ctl, "-m", "fast", "stop"], check=True)


def test_live_postgres(pg, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        sys, "argv", ["icebrewer", "test-connection", "shop_db", "--lang", "en"]
    )
    cli.main()
    assert "succeeded" in capsys.readouterr().out

    def read(query):
        return database.read({"connection": "shop_db", "query": query})

    value = read("""SELECT current_setting('transaction_read_only') AS ro,
                  current_setting('transaction_isolation') AS isolation,
                  123.4500::numeric(20,4) AS total, true AS paid,
                  '2025-01-01 03:00:00+03'::timestamptz AS ts,
                  ARRAY[1,NULL] AS items, ARRAY['{"id":42}'::jsonb, NULL] AS docs, NULL::bigint AS missing,
                  '{"n":12345678901234567890}'::jsonb AS payload,
                  '00000000-0000-0000-0000-000000000001'::uuid AS uid""")
    row = value.to_pylist()[0]
    assert row["ro"] == "on" and row["isolation"] == "repeatable read"
    assert value.schema.field("total").type == pa.decimal128(20, 4)
    assert row["total"] == Decimal("123.4500") and row["paid"] is True
    assert row["ts"] == datetime(2025, 1, 1, tzinfo=UTC)
    assert row["docs"] == ['{"id": 42}', None]
    assert row["items"] == [1, None] and row["missing"] is None
    assert json.loads(row["payload"]) == {"n": 12345678901234567890}
    assert row["uid"] == "00000000-0000-0000-0000-000000000001"
    with pytest.raises(ValueError, match="interval"):
        read("SELECT interval '1 hour' AS duration")
    with pytest.raises(ValueError, match="row_limit"):
        database.read({"connection": "shop_db", "table": "orders", "row_limit": 2})
    assert read("SELECT id FROM orders")["id"].num_chunks == 3
    assert read("SELECT id FROM orders WHERE false").schema.types == [pa.int64()]
    path = tmp_path / "orders.yaml"
    path.write_text(DOC)
    assert preview.run(tmp_path, path, 5)["steps"]["orders"]["rows"] == 5
    assert not (tmp_path / ".icebrewer").exists()
    jobs.run(tmp_path, path, "live")
    assert (
        len(storage.catalog(tmp_path).load_table("sales.orders").scan().to_arrow())
        == 1200
    )


def test_editor_connections_and_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv(KEY, "postgres://privateuser:privatepass@localhost/shop")
    path = tmp_path / "orders.yaml"
    path.write_text(DOC)
    response = server.request(path, "open", {})
    assert "shop_db" in response["connections"]
    assert "privatepass" not in str(response)
    steps = response["steps"]
    source = steps["orders"]
    del source["table"]
    source["query"] = "SELECT id FROM orders"
    source["row_limit"] = 50
    text = pipeline.render(DOC, steps)
    assert "privateuser" not in text
    updated = pipeline.compile_graph(pipeline.parse(text))["steps"]["orders"]
    assert updated["row_limit"] == 50 and updated["query"] == source["query"]
    assert "table" not in updated


def test_postgres_snapshot_during_concurrent_insert(pg, monkeypatch):
    from pg8000.native import Connection

    fetch_batches = database.collect

    def collect(fields, fetch, limit, sample):
        seen = False

        def interleave(n):
            nonlocal seen
            rows = fetch(n)
            if not seen:
                seen = True
                writer = Connection(
                    host="127.0.0.1",
                    port=pg,
                    user="orders",
                    database="postgres",
                    ssl_context=False,
                )
                try:
                    writer.run("INSERT INTO orders VALUES (1201)")
                finally:
                    writer.close()
            return rows

        return fetch_batches(fields, interleave, limit, sample)

    step = {"connection": "shop_db", "table": "orders"}
    with monkeypatch.context() as patch:
        patch.setattr(database, "collect", collect)
        assert len(database.read(step)) == 1200
    assert len(database.read(step)) == 1201


def test_driver_exception_chain(monkeypatch):
    driver = pytest.importorskip("pg8000.native")
    url = "postgresql://privateuser:privatepass@127.0.0.1/shop"
    monkeypatch.setenv(KEY, url)
    monkeypatch.setattr(driver, "Connection", MagicMock(side_effect=RuntimeError(url)))
    with pytest.raises(database.SourceError) as caught:
        database.read({"connection": "shop_db", "table": "orders"})
    assert caught.value.__context__ is None
    assert "privatepass" not in str(caught.value)


def test_connection_language(monkeypatch, capsys):
    monkeypatch.setenv("ICEBREWER_LANG", "ko")
    monkeypatch.delenv(KEY, raising=False)
    command = ["icebrewer", "test-connection", "shop_db"]
    monkeypatch.setattr(sys, "argv", command)
    with pytest.raises(SystemExit):
        cli.main()
    assert "환경 변수" in capsys.readouterr().err
    for lang in ["en", "ko"]:
        monkeypatch.setattr(sys, "argv", [*command, "--lang", lang, "--json"])
        with pytest.raises(SystemExit):
            cli.main()
        assert json.loads(capsys.readouterr().out) == {
            "error": "Missing connection variable " + KEY
        }


def test_incremental_database_lookup(tmp_path, monkeypatch):
    path = tmp_path / "orders.yaml"
    path.write_text("""collect:
  orders: {path: '*.csv', only_new: true}
  grades: {connection: shop_db, table: grades}
transform:
  joined: {join: [orders, grades], by: id, how: left}
serve:
  sales.orders:
    from: joined
    mode: append
    check:
      not_null: [grade]
      values: {grade: [gold]}
""")
    (tmp_path / "a.csv").write_text("id\n1\n")
    calls = []

    def read(step, sample=None):
        calls.append(sample)
        return pa.table({"id": [1], "grade": ["gold"]})

    monkeypatch.setattr(database, "read", read)
    report = preview.run(tmp_path, path, 1)
    assert report["ok"], report["errors"]
    run = jobs.run(tmp_path, path)
    assert run["steps"]["joined"]["account"] == report["steps"]["joined"]["account"]
    assert run["steps"]["publish"]["committed"] == 1
    assert (
        preview.run(tmp_path, path, None)["targets"]["sales.orders"]["status"]
        == "no_new_files"
    )
    jobs.run(tmp_path, path)
    assert calls == [1, None]
    (tmp_path / "b.csv").write_text("id\n2\n")
    assert not preview.run(tmp_path, path, None)["ok"]
    with pytest.raises(ValueError, match="not_null"):
        jobs.run(tmp_path, path)
    assert len(storage.catalog(tmp_path).load_table("sales.orders").snapshots()) == 1


@pytest.mark.parametrize(
    "exc,english,korean",
    [
        (ConnectionRefusedError("privatehost"), "unreachable", "연결할 수"),
        (TimeoutError("privatehost"), "timed out", "시간이 초과"),
        (Exception({"C": "28P01", "M": "privateuser"}), "Login refused", "로그인"),
        (Exception({"C": "3D000", "M": "privatehost"}), "Unknown database", "찾을 수"),
        (Exception({"C": "42P01", "M": "privateuser"}), "SQL failed", "SQL 실행"),
        (Exception(1045, "privateuser"), "Login refused", "로그인"),
        (Exception(1049, "privatehost"), "Unknown database", "찾을 수"),
        (Exception(1064, "privateuser"), "SQL failed", "SQL 실행"),
        (Exception(2003, "privatehost"), "unreachable", "연결할 수"),
    ],
)
def test_safe_reason(monkeypatch, exc, english, korean):
    from icebrewer.i18n import translate_error

    def fail(*args):
        raise RuntimeError("privatepass") from exc

    monkeypatch.setenv(KEY, "postgresql://privateuser:privatepass@privatehost/shop")
    monkeypatch.setattr(database, "postgres", fail)
    with pytest.raises(database.SourceError) as error:
        database.read({"connection": "shop_db", "query": "SELECT 1"})
    msg = str(error.value)
    assert english in msg and "shop_db" in msg and "private" not in msg
    assert jobs.safe_error(msg) == msg
    assert korean in translate_error("orders: " + msg, "ko")
