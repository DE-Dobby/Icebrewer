"""What "Find tables" of a database step shows: the tables of a PostgreSQL or
MySQL database, the columns of one and its first rows.

Everything is read in a read-only transaction, only when a person asks, bounded
in rows and time, and can be stopped. Errors are the fixed sentences of
database.py, which hold no password, address or row.
"""

import contextvars
import os
import socket
import ssl
import threading
from contextlib import closing, suppress
from urllib.parse import unquote

from . import connections, database, incremental_view
from .arrow_values import readable

MOST = 200  # tables of one answer; a search narrows them
ROWS = 5
SECONDS = 15  # one statement of the server
CELL = 200  # characters of a shown value

_stops = {}
_lock = threading.Lock()

# A partitioned table has no rows of its own, and its partitions are not listed:
# it is read as one. A count of zero says nothing where nothing was analyzed.
_PG_LIST = """
SELECT n.nspname, c.relname, c.relkind,
  CASE WHEN c.relkind = 'p' THEN
    (SELECT sum(p.reltuples)::bigint FROM pg_catalog.pg_inherits h
       JOIN pg_catalog.pg_class p ON p.oid = h.inhrelid
       WHERE h.inhparent = c.oid AND p.reltuples > 0)
  WHEN c.reltuples > 0 THEN c.reltuples::bigint
  WHEN coalesce(pg_catalog.pg_stat_get_last_analyze_time(c.oid),
    pg_catalog.pg_stat_get_last_autoanalyze_time(c.oid)) IS NOT NULL THEN 0
  END,
  (SELECT count(*) FROM pg_catalog.pg_attribute a
     WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped)
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
  AND n.nspname <> 'information_schema' AND left(n.nspname, 3) <> 'pg_'
  AND has_schema_privilege(n.oid, 'USAGE')
  AND has_any_column_privilege(c.oid, 'SELECT')
  AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_inherits h
    JOIN pg_catalog.pg_class p ON p.oid = h.inhparent
    WHERE h.inhrelid = c.oid AND p.relkind = 'p')
  AND strpos(lower(n.nspname || '.' || c.relname), :wanted) > 0
ORDER BY n.nspname <> 'public', n.nspname, c.relname
LIMIT {limit}
"""

_PG_COLUMNS = """
SELECT a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod), t.typname,
  EXISTS (SELECT 1 FROM generate_series(0,
      coalesce((to_jsonb(i) ->> 'indnkeyatts')::int, i.indnatts) - 1) k
    WHERE i.indkey[k] = a.attnum)
FROM pg_catalog.pg_attribute a
JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
LEFT JOIN pg_catalog.pg_index i ON i.indrelid = c.oid AND i.indisprimary
WHERE n.nspname = coalesce(:schema, current_schema()) AND c.relname = :name
  AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY a.attnum
"""

_MY_LIST = """
SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE, TABLE_ROWS
FROM information_schema.TABLES
WHERE TABLE_SCHEMA NOT IN ('information_schema', 'mysql', 'performance_schema', 'sys')
  AND LOCATE(%s, LOWER(CONCAT(TABLE_SCHEMA, '.', TABLE_NAME))) > 0
ORDER BY TABLE_SCHEMA <> DATABASE(), TABLE_SCHEMA, TABLE_NAME
LIMIT {limit}
"""

_MY_COLUMNS = """
SELECT COLUMN_NAME, COLUMN_TYPE, DATA_TYPE, COLUMN_KEY = 'PRI'
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = COALESCE(%s, DATABASE()) AND TABLE_NAME = %s
ORDER BY ORDINAL_POSITION
"""

# The types by which "new rows only" can go on, as the reader takes them.
_GOES_ON = {
    "int2", "int4", "int8", "date", "timestamp", "timestamptz",  # PostgreSQL
    "tinyint", "smallint", "mediumint", "int", "bigint", "datetime",  # MySQL
}


# PostgreSQL's long names, as short as it also takes them.
_SHORT = (
    ("timestamp without time zone", "timestamp"),
    ("timestamp with time zone", "timestamptz"),
    ("time without time zone", "time"),
    ("character varying", "varchar"),
    ("double precision", "float8"),
)


def _short(name):
    for long, short in _SHORT:
        name = name.replace(long, short)
    return name


class Stopped(Exception):
    pass


def settings(name):
    """``(dialect, options, tls)`` of a connection, as a read of it takes them."""
    value = os.getenv(database.PREFIX + name.upper())
    if value:
        url, port = database.connection_url(value)
        dialect = "mysql" if url.scheme == "mysql" else "postgres"
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        verify = url.query == "sslmode=verify-full" or (not local and not url.query)
        options = {
            "host": url.hostname,
            "port": port or (5432 if dialect == "postgres" else 3306),
            "user": unquote(url.username),
            "password": unquote(url.password or ""),
            "database": unquote(url.path[1:]),
        }
        return dialect, options, ssl.create_default_context() if verify else False
    if not (saved := connections.db_item(name)):
        raise database.SourceError(
            f"Missing connection variable {database.PREFIX + name.upper()}"
        )
    item, password = saved
    options = {k: item[k] for k in ("host", "port", "user", "database")}
    options["password"] = password
    return (
        item["kind"],
        options,
        ssl.create_default_context() if item["tls"] else False,
    )


def _ask(name, postgres, mysql, live):
    """Run one of the two on a connection which only reads."""
    dialect, options, tls = settings(name)
    try:
        if dialect == "postgres":
            from pg8000.native import Connection

            with closing(
                Connection(**options, timeout=SECONDS, ssl_context=tls)
            ) as db:
                _keep(live, getattr(db, "_usock", None))
                db.run("BEGIN READ ONLY")
                db.run(f"SET LOCAL statement_timeout = {SECONDS * 1000}")
                return dialect, postgres(db)
        import pymysql

        with closing(
            pymysql.connect(
                **options,
                connect_timeout=SECONDS,
                read_timeout=SECONDS,
                write_timeout=SECONDS,
                ssl=tls,
                ssl_disabled=not tls,
                charset="utf8mb4",
            )
        ) as db:
            _keep(live, getattr(db, "_sock", None))
            with db.cursor() as cursor:
                # MySQL and MariaDB name the limit of a statement differently.
                for limit in (
                    f"max_execution_time = {SECONDS * 1000}",
                    f"max_statement_time = {SECONDS}",
                ):
                    with suppress(pymysql.MySQLError):
                        cursor.execute("SET SESSION " + limit)
                cursor.execute("START TRANSACTION READ ONLY")
                return dialect, mysql(cursor)
    except ImportError:
        raise database.SourceError(
            f"Install icebrewer[{dialect}] for this connection"
        ) from None
    except (database.SourceError, Stopped):
        raise
    except Exception as exc:
        if live.stopped:
            raise Stopped from None
        raise database.SourceError(
            database.failure(name, database.driver_reason(exc))
        ) from None


class _Live:
    """The sockets of one request, so that Stop ends this one and no other."""

    def __init__(self):
        self.stopped = False
        self.sockets = set()
        self.over = threading.Event()  # done, or stopped


def _stoppable(live, read):
    """``read()`` in a thread of its own, so that Stop is answered at once, also
    while a server has not answered the login. What is left behind ends by its
    own time limit, and reads nothing once it sees the stop."""
    done = []

    def work():
        try:
            done.append((read(), None))
        except BaseException as exc:
            done.append((None, exc))
        finally:
            live.over.set()

    threading.Thread(
        target=contextvars.copy_context().run, args=(work,), daemon=True
    ).start()
    live.over.wait()
    if live.stopped:
        raise Stopped
    value, failed = done[0]
    if failed:
        raise failed
    return value


def _keep(live, sock):
    if sock:
        live.sockets.add(sock)
    if live.stopped:
        raise Stopped


def stop(token):
    with _lock:
        live = _stops.get(str(token))
    if live:
        live.stopped = True
        for sock in list(live.sockets):
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
        live.over.set()
    return {}


def listing(name, search, live):
    wanted = str(search or "").strip().lower()[:200]

    def postgres(db):
        found = db.run(_PG_LIST.format(limit=MOST + 1), wanted=wanted)
        return [
            # A view has no estimate.
            (s, t, n, rows if kind in ("r", "m", "p") else None)
            for s, t, kind, rows, n in found
        ]

    def mysql(cursor):
        cursor.execute(_MY_LIST.format(limit=MOST + 1), (wanted,))
        found = list(cursor.fetchall())
        counts = {}
        if found:
            marks = ", ".join(["(%s, %s)"] * len(found))
            cursor.execute(
                "SELECT TABLE_SCHEMA, TABLE_NAME, COUNT(*) FROM information_schema.COLUMNS"
                f" WHERE (TABLE_SCHEMA, TABLE_NAME) IN ({marks})"
                " GROUP BY TABLE_SCHEMA, TABLE_NAME",
                [v for row in found for v in row[:2]],
            )
            counts = {(s, t): n for s, t, n in cursor.fetchall()}
        return [
            # MySQL says 0 also where it has not counted.
            (s, t, counts.get((s, t), 0), None if kind == "VIEW" else rows or None)
            for s, t, kind, rows in found
        ]

    _, found = _ask(name, postgres, mysql, live)
    more = len(found) > MOST
    tables = [
        {
            "table": f"{schema}.{table}",
            "columns": int(count),
            "rows": rows,
            # A name which a step cannot hold is read with a query.
            **(
                {}
                if database.name_part(schema) and database.name_part(table)
                else {"sql": True}
            ),
        }
        for schema, table, count, rows in found[:MOST]
    ]
    return {"tables": tables, "more": more}


def _shown(value):
    text = value if isinstance(value, str) else None
    return text[:CELL] + "…" if text and len(text) > CELL else value


def table(name, full, live):
    """The columns of one table, which of them new rows can be read by, and its
    first rows."""
    database.validate({"connection": name, "table": full})
    schema, _, short = full.rpartition(".")

    def postgres(db):
        return db.run(_PG_COLUMNS, schema=schema or None, name=short)

    def mysql(cursor):
        cursor.execute(_MY_COLUMNS, (schema or None, short))
        return cursor.fetchall()

    _, found = _ask(name, postgres, mysql, live)
    columns = [
        {"name": c, "type": _short(shown), "key": bool(key), "goes_on": base in _GOES_ON}
        for c, shown, base, key in found
    ]
    result = {"columns": columns, "rows": [], "limit": database.DEFAULT_LIMIT}
    try:
        with database.sockets(live.sockets):
            rows = database.read({"connection": name, "table": full}, ROWS)
        result["rows"] = [
            {k: _shown(v) for k, v in row.items()}
            for row in readable(rows).to_pylist()
        ]
        # What the reader makes of a type decides whether it can be gone on by.
        kinds = {f.name: incremental_view.kind(f.type) for f in rows.schema}
        for column in columns:
            column["goes_on"] = bool(kinds.get(column["name"]))
    except InterruptedError:
        raise Stopped from None
    except ValueError as exc:
        # The columns stand although the rows cannot be read, as for a type the
        # step would have to cast in a query.
        if live.stopped:
            raise Stopped from None
        result["error"] = str(exc)
    return result


def request(root, body, lang="en"):
    """One request of the screen: ``op`` is "list", "table" or "stop"."""
    op, token = body.get("op"), str(body.get("id") or "")
    if op == "stop":
        return stop(token)
    if op not in ("list", "table"):
        raise ValueError("Unknown request about tables")
    name = body.get("connection")
    database.validate({"connection": name, "table": "t"})
    live = _Live()
    with _lock:
        _stops[token] = live
    try:
        with connections.project(root):
            if op == "list":
                return _stoppable(
                    live, lambda: listing(name, body.get("search"), live)
                )
            found = _stoppable(live, lambda: table(name, body.get("table"), live))
            if "error" in found:
                found["error"] = _translated(found["error"], lang)
            return found
    except Stopped:
        return {"stopped": True}
    except database.SourceError as exc:
        return {"error": _translated(str(exc), lang)}
    finally:
        with _lock:
            _stops.pop(token, None)


def _translated(message, lang):
    return database.localized_failure(message, lang) or message
