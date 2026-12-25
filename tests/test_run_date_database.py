"""The run date reaches the database, which reads one day and nothing else."""

import re
import socket
import sqlite3
import subprocess
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from previews import previewed

from icebrewer import database, jobs, run_date, server, storage

KEY = "ICEBREWER_CONNECTION_SHOP"


def rule(zone="Asia/Seoul"):
    return {"days_ago": 1, "timezone": zone}


def day(value, zone="Asia/Seoul"):
    return run_date.bound(rule(zone), value)


def read(sample=None, **step):
    return database.read({"connection": "shop", **step}, sample)


def ids(table):
    return sorted(table["id"].to_pylist())


def job(path, source, zone="Asia/Seoul", serve="replace_date, date_column: d"):
    path.write_text(
        f"run_date: {{days_ago: 1, timezone: {zone}}}\ncollect:\n  src: {source}\n"
        f"serve:\n  shop.t: {{from: src, mode: {serve}}}\n"
    )
    return path


def loaded(root):
    return ids(storage.catalog(root).load_table("shop.t").scan().to_arrow())


# SQLite stands in for a MySQL server: the text and the values IceBrewer sends
# are run by a real SQL engine.


@pytest.fixture
def sqlite(tmp_path, monkeypatch):
    pymysql = pytest.importorskip("pymysql")
    pytest.importorskip("sqlglot")
    from pymysql.constants import FIELD_TYPE as t

    codes = {"id": t.LONGLONG, "d": t.DATE, "at": t.DATETIME, "note": t.VARCHAR}
    convert = {
        t.DATE: date.fromisoformat,
        t.DATETIME: datetime.fromisoformat,
    }
    store = sqlite3.connect(tmp_path / "shop.db")
    store.execute("CREATE TABLE sales (id INTEGER, d TEXT, at TEXT, note TEXT)")
    sent = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, sql, params=None):
            self.rows, fields = [], []
            if sql.startswith(("SET ", "START ")):
                return
            sent.append((sql, params))
            if params is not None:
                # As PyMySQL does: "%s" is a value and "%%" is a percent sign.
                sql = re.sub("%s|%%", lambda m: "?" if m[0] == "%s" else "%", sql)
            sql = re.sub(r"CAST\(\? AS (DATE|DATETIME\(6\))\)", "?", sql)
            # SQLite takes no query in parentheses.
            sql = re.sub(r"(?s)^\(\n(.*)\n\) LIMIT 0$", r"SELECT * FROM (\n\1\n) LIMIT 0", sql)
            values = [
                v.isoformat(" ") if isinstance(v, datetime) else v.isoformat()
                for v in params or []
            ]
            result = store.execute(sql, values)
            names = [c[0] for c in result.description]
            fields = [
                SimpleNamespace(
                    name=n,
                    type_code=codes.get(n, t.VARCHAR),
                    length=20,
                    scale=0,
                    flags=0,
                    charsetnr=45,
                )
                for n in names
            ]
            self._result = SimpleNamespace(fields=fields)
            self.rows = [
                [
                    convert.get(f.type_code, lambda x: x)(v) if v is not None else None
                    for f, v in zip(fields, row)
                ]
                for row in result.fetchall()
            ]

        def fetchmany(self, n):
            batch, self.rows = self.rows[:n], self.rows[n:]
            return batch

        def fetchall(self):
            return self.fetchmany(len(self.rows))

    fake = SimpleNamespace(
        cursor=Cursor,
        rollback=lambda: None,
        close=lambda: None,
        open=True,
    )
    monkeypatch.setattr(pymysql, "connect", lambda **options: fake)
    monkeypatch.setenv(KEY, "mysql://user:secret@127.0.0.1/shop")

    def add(*rows):
        store.executemany("INSERT INTO sales VALUES (?, ?, ?, ?)", rows)
        store.commit()

    add(
        (1, "2026-06-01", "2026-06-01 23:59:59.999999", "$run_date"),
        (2, "2026-06-02", "2026-06-02 00:00:00", "100%"),
        (3, "2026-06-02", "2026-06-02 23:59:59.999999", "x"),
        (4, "2026-06-03", "2026-06-03 00:00:00", "x"),
        (5, None, None, "x"),
    )
    yield SimpleNamespace(add=add, sent=sent, store=store)
    store.close()


@pytest.mark.parametrize("column", ["d", "at"])
def test_one_day_is_asked_of_the_database(sqlite, column):
    with day("2026-06-02"):
        # Two rows are allowed, so reading the table and filtering would fail.
        result = read(table="sales", date_column=column, row_limit=2)
    assert ids(result) == [2, 3]
    query, params = sqlite.sent[-1]
    assert f"WHERE `{column}`" in query and "2026" not in query
    assert params


def test_query_values_are_bound(sqlite):
    query = (
        "SELECT id, note FROM sales -- $run_date 100%\n"
        "WHERE d = $run_date AND note LIKE '%' AND note <> '$run_date'"
    )
    with day("2026-06-02"):
        assert ids(read(query=query, row_limit=2)) == [2, 3]
    sent, params = sqlite.sent[-1]
    assert params == [date(2026, 6, 2)]
    assert "-- $run_date 100%%\n" in sent and "<> '$run_date'" in sent
    with day("2026-06-03"):
        assert ids(read(query=query)) == [4]
    with day("2030-01-01"):
        assert read(query=query).num_rows == 0


@pytest.mark.parametrize(
    "step",
    [
        {"table": "sales", "date_column": "d"},
        {"query": "SELECT * FROM sales WHERE d = $run_date"},
    ],
)
def test_database_needs_a_rule(sqlite, step):
    with pytest.raises(database.SourceError, match="needs run_date"):
        read(**step)
    assert not sqlite.sent


@pytest.mark.parametrize(
    "column,message",
    [("nope", "has no date_column nope"), ("note", "not a date or timestamp")],
)
def test_wrong_database_column(sqlite, column, message):
    with day("2026-06-02"), pytest.raises(database.SourceError, match=message):
        read(table="sales", date_column=column)


@pytest.mark.parametrize(
    "source",
    [
        "{connection: shop, table: sales, date_column: d, row_limit: 2}",
        '{connection: shop, query: "SELECT * FROM sales WHERE d = $run_date"}',
    ],
)
def test_database_job_replaces_its_day(sqlite, tmp_path, source):
    path = job(tmp_path / "job.yaml", source)
    for chosen in ("2026-06-01", "2026-06-02", "2026-06-03", "2026-06-02"):
        assert jobs.run(tmp_path, path, date=chosen)["run_date"] == chosen
    assert loaded(tmp_path) == [1, 2, 3, 4]
    with pytest.raises(ValueError, match="No incoming rows for 2030-01-01"):
        jobs.run(tmp_path, path, date="2030-01-01")
    assert loaded(tmp_path) == [1, 2, 3, 4]
    opened = server.request(path, "open", {})
    check = previewed(path, {**opened, "date": "2026-06-03"})
    assert check["ok"] and check["run_date"]["date"] == "2026-06-03"


# The same rules on a real PostgreSQL.


@pytest.fixture
def pg(tmp_path, monkeypatch):
    pytest.importorskip("pg8000")
    pytest.importorskip("sqlglot")
    binaries = pytest.importorskip("pgserver._commands").POSTGRES_BIN_PATH
    root = tmp_path / "pg"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    subprocess.run(
        [binaries / "initdb", "-D", root, "-U", "orders", "-A", "trust"]
        + ["-E", "UTF8", "--no-locale"],
        check=True,
        capture_output=True,
    )
    control = [binaries / "pg_ctl", "-D", root, "-w"]
    subprocess.run(
        [*control, "-l", tmp_path / "postgres.log"]
        + ["-o", f"-h 127.0.0.1 -k '' -p {port}", "start"],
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
        db.run("SET TIME ZONE 'Pacific/Auckland'")
        db.run(
            "CREATE TABLE sales (id bigint, d date, at timestamp,"
            " instant timestamptz, note text)"
        )
        yield db
        db.close()
    finally:
        subprocess.run([*control, "-m", "fast", "stop"], check=True)


@pytest.mark.parametrize(
    "zone,chosen,hours",
    [
        ("Asia/Seoul", "2026-06-02", 24),
        ("America/New_York", "2026-03-08", 23),
        ("America/New_York", "2026-11-01", 25),
        ("America/Santiago", "2026-09-06", 23),
    ],
)
def test_postgres_day_edges(pg, zone, chosen, hours):
    with day(chosen, zone):
        start, end = run_date.current().range(True)
    assert end - start == timedelta(hours=hours)
    tick = timedelta(microseconds=1)
    for i, instant in enumerate([start - tick, start, end - tick, end]):
        pg.run(
            "INSERT INTO sales (id, instant) VALUES (:i, :t)",
            i=i,
            t=instant.astimezone(UTC),
        )
    midnight = datetime.fromisoformat(chosen)
    after = midnight + timedelta(days=1)
    for i, wall in enumerate([midnight - tick, midnight, after - tick, after]):
        pg.run(
            "UPDATE sales SET at = :t, d = :d WHERE id = :i", i=i, t=wall, d=wall.date()
        )
    with day(chosen, zone):
        for column in ("instant", "at", "d"):
            result = read(table="sales", date_column=column, row_limit=2)
            assert ids(result) == [1, 2], column
        # In a query, a date and a zoned timestamp mean the job's day too.
        for where in (
            "instant >= $run_date AND instant < $run_date + INTERVAL '1 day'",
            "instant::date = $run_date",
            "at::date = $run_date",
            "d = $run_date",
        ):
            result = read(query=f"SELECT id FROM sales WHERE {where}", row_limit=2)
            assert ids(result) == [1, 2], where


def test_postgres_quotes_comments_and_job(pg, tmp_path):
    pg.run(
        "INSERT INTO sales (id, d, note) VALUES (1, '2026-06-01', 'x'),"
        " (2, '2026-06-02', '$run_date'), (3, '2026-06-02', '100%'), (4, NULL, 'x')"
    )
    query = (
        "SELECT id, '$run_date' AS plain, E'\\'$run_date' AS escaped,"
        " $tag$ $run_date $tag$ AS dollar, $run_date AS day /* $run_date */"
        " FROM sales -- $run_date\n WHERE d = $run_date"
    )
    with day("2026-06-02"):
        rows = read(query=query).to_pylist()
    assert sorted(r["id"] for r in rows) == [2, 3]
    assert rows[0]["plain"] == "$run_date" and rows[0]["escaped"] == "'$run_date"
    assert rows[0]["dollar"] == " $run_date " and rows[0]["day"] == date(2026, 6, 2)
    with day("2026-06-02"):
        for column, message in (
            ("nope", "has no date_column nope"),
            ("note", "not a date or timestamp"),
        ):
            with pytest.raises(database.SourceError, match=message):
                read(table="public.sales", date_column=column)
    path = job(
        tmp_path / "job.yaml",
        "{connection: shop, table: public.sales, date_column: d, row_limit: 2}",
    )
    for chosen in ("2026-06-01", "2026-06-02", "2026-06-02"):
        jobs.run(tmp_path, path, date=chosen)
    assert loaded(tmp_path) == [1, 2, 3]
