"""Read one bounded result from a named database connection."""

import errno
import os
import re
import socket
import ssl
from contextlib import closing, contextmanager, suppress
from contextvars import ContextVar
from datetime import datetime
from difflib import get_close_matches
from urllib.parse import unquote, urlsplit

import pyarrow as pa

from . import memory, run_date

PREFIX = "ICEBREWER_CONNECTION_"
NAME = r"[a-zA-Z_][a-zA-Z_0-9]*"
# What no part of a table or column name may hold: marks which mean something in
# SQL. Letters of any language, spaces, - and $ are quoted and read.
_MARKS = frozenset("!\"#%&'()*+,./:;<=>?@[\\]^`{|}~")
_DATABASES = ("postgresql", "postgres", "mysql", "mariadb")
SCHEMES = (
    "This database address is not supported. Start it with postgresql://, "
    "postgres:// or mysql://"
)
# A SELECT or WITH, which comments may come before.
SELECTS = re.compile(r"(?is)(?:\s|--[^\n]*\n|/\*(?:[^*]|\*(?!/))*\*/)*(select|with)\b")
DEFAULT_LIMIT = 100_000
BATCH = 512
MAX_BYTES = 128 * 1024**2
TIMEOUT = 30  # seconds to wait for each answer of a server
# Sockets of the reads under way, and how often stop() has shut them.
_sockets = set()
_stops = 0
# Where a caller also keeps the sockets of its own reads, to end only those.
_own = ContextVar("database_sockets", default=None)


@contextmanager
def sockets(found):
    token = _own.set(found)
    try:
        yield
    finally:
        _own.reset(token)


class SourceError(ValueError):
    """Only fixed messages and trusted field metadata may leave this module."""


# Driver text, including connection details and SQL, must never be displayed.
MESSAGES = {
    "unreachable": (
        "Server refused the connection or is unreachable. Check the service, network and port.",
        "서버에 연결할 수 없어요. 서비스 상태, 네트워크와 포트를 확인하세요.",
    ),
    "tls": (
        "TLS failed. Check that the server offers TLS and that its certificate is trusted and names this host.",
        "TLS 연결에 실패했어요. 서버가 TLS를 지원하는지, 인증서가 신뢰할 수 있고 이 호스트 이름을 담고 있는지 확인하세요.",
    ),
    "timeout": (
        "Connection or query timed out. Check the network and server load, then retry.",
        "연결 또는 쿼리 시간이 초과됐어요. 네트워크와 서버 부하를 확인한 뒤 다시 시도하세요.",
    ),
    "write": (
        "Icebrewer reads in a read-only transaction and the query tries to write. Remove what writes, such as a call of a function.",
        "Icebrewer는 읽기 전용 트랜잭션에서 읽는데 쿼리가 쓰려고 해요. 함수 호출처럼 쓰는 부분을 빼 주세요.",
    ),
    "denied": (
        "The user may not open this database, or it does not exist. Check the database name and the user's permissions.",
        "사용자에게 이 데이터베이스를 열 권한이 없거나 데이터베이스가 없어요. 데이터베이스 이름과 사용자 권한을 확인하세요.",
    ),
    "login": (
        "Login refused. Check the saved credentials and login permissions.",
        "로그인이 거부됐어요. 저장된 인증 정보와 로그인 권한을 확인하세요.",
    ),
    "missing": (
        "Unknown database. Check the database name in the connection settings.",
        "데이터베이스를 찾을 수 없어요. 연결 설정의 데이터베이스 이름을 확인하세요.",
    ),
    "sql": (
        "SQL failed. Check the query, table names and read permissions.",
        "SQL 실행에 실패했어요. 쿼리, 테이블 이름과 읽기 권한을 확인하세요.",
    ),
    "unknown": (
        "Check the connection, permissions and query.",
        "연결, 권한과 쿼리를 확인하세요.",
    ),
}


def driver_reason(exc):
    reason = "unknown"
    for _ in range(8):
        if not isinstance(exc, BaseException):
            break
        arg = exc.args[0] if exc.args else None
        code = arg.get("C") if isinstance(arg, dict) else arg
        # The drivers wrap these in the error of an unreachable server.
        if isinstance(exc, ssl.SSLCertVerificationError) or code in (
            "Server refuses SSL",  # pg8000
            2026,  # PyMySQL, a server without TLS
        ):
            return "tls"
        if isinstance(exc, TimeoutError) or code in ("57014", 1205, 3024):
            return "timeout"
        if code in ("28P01", "28000", 1045, 1698):
            return "login"
        if code == 1044:
            return "denied"
        if code in ("25006", 1792):
            return "write"
        if code in ("3D000", 1049):
            return "missing"
        if (
            isinstance(exc, (ConnectionError, socket.gaierror))
            or getattr(exc, "errno", None) in (errno.ENETUNREACH, errno.EHOSTUNREACH)
            or code in (2002, 2003, 2005, 2006, 2013, "57P01", "57P02", "57P03")
            or code == "network error"  # pg8000, a server which went away
            or str(code).startswith("08")
        ):
            reason = "unreachable"
        elif (
            str(code).startswith(("42", "22", "3F", "2F"))
            or code in (1054, 1064, 1142, 1146, 1222, 1305)
            or type(exc).__name__ in ("ProgrammingError", "DataError")
        ):
            reason = "sql"
        exc = (
            exc.__cause__ or getattr(exc, "original_exception", None) or exc.__context__
        )
    return reason


# Said instead of "sql" where the step names the table it reads.
TABLE = (
    "SQL failed. Check that table {table} exists and that the account may read it.",
    "SQL 실행에 실패했어요. {table} 테이블이 있고 계정에 읽기 권한이 있는지 확인하세요.",
)


def failure(alias, reason, table=None):
    if reason == "sql" and table:
        return f"Database read failed ({alias}). {TABLE[0].format(table=table)}"
    return f"Database read failed ({alias}). {MESSAGES[reason][0]}"


def localized_failure(message, lang="en"):
    match = re.fullmatch(rf"Database read failed \(({NAME})\)\. (.+)", message)
    if match:
        pattern = re.escape(TABLE[0]).replace(r"\{table\}", r"(.+?)")
        if table := re.fullmatch(pattern, match[2]):
            if lang != "ko":
                return message
            said = TABLE[1].format(table=table[1])
            return f"데이터베이스 읽기 실패 ({match[1]}). {said}"
        for en, ko in MESSAGES.values():
            if match[2] == en:
                return (
                    f"데이터베이스 읽기 실패 ({match[1]}). {ko}"
                    if lang == "ko"
                    else message
                )
    return None


def name_part(part):
    """Whether this is the name of a schema, table or column which can be read."""
    return (
        bool(part)
        and part == part.strip()
        and part.isprintable()
        and not _MARKS & set(part)
    )


def table_name(text):
    parts = text.split(".") if isinstance(text, str) else []
    return len(parts) in (1, 2) and all(map(name_part, parts))


def scheme(name):
    """``postgres``, ``mysql`` or ``api`` for what an environment variable
    holds. A key or an address of a service is for the code, not a database."""
    text = os.environ.get(PREFIX + name.upper(), "").strip()
    start, found, _ = text.partition("://")
    start = start.lower() if found else text.partition(":")[0].lower()
    if start.startswith(("mysql", "mariadb")):
        return "mysql"
    # An address of a database which is not supported, or whose start is
    # mistyped, stays a database: a test says which starts are.
    meant = found and (
        start.startswith(("jdbc", "sqlite", "mssql", "sqlserver", "oracle"))
        or get_close_matches(start.partition("+")[0], _DATABASES, cutoff=0.75)
    )
    return "postgres" if meant or start.startswith("postgres") else "api"


def connections():
    """The names of the databases which the environment holds."""
    return [name for name in variables() if scheme(name) != "api"]


def variables():
    """Every connection name which the environment holds."""
    return sorted(
        k[len(PREFIX) :].lower()
        for k in os.environ
        if k.startswith(PREFIX)
        and re.fullmatch(NAME, k[len(PREFIX) :])
        and k == k.upper()
    )


def validate(step):
    name = step.get("connection")
    if not isinstance(name, str) or not re.fullmatch(NAME, name):
        raise SourceError("Expected a connection name")
    if ("table" in step) == ("query" in step):
        raise SourceError("Choose one table or SELECT query")
    if "table" in step and not table_name(step["table"]):
        raise SourceError("Expected table or schema.table")
    if "query" in step:
        q = step["query"]
        if (
            not isinstance(q, str)
            or not SELECTS.match(q)
            or ";" in q.strip().removesuffix(";")
            or "/*!" in q
            or re.search(r"(?i)(postgres(ql)?|mysql)://", q)
        ):
            raise SourceError("Expected one read-only SELECT")
    if "date_column" in step:
        column = step["date_column"]
        if "query" in step:
            raise SourceError("date_column needs a table. In a query, use $run_date")
        if not isinstance(column, str) or not name_part(column):
            raise SourceError("Expected a column name for date_column")
    limit = step.get("row_limit", DEFAULT_LIMIT)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise SourceError("row_limit must be a positive integer")


def request_key(step):
    """Store only the digest, never connection details or SQL text."""
    from .resume import digest

    name = step["connection"]
    query = step.get("query", "").strip().removesuffix(";")
    if "table" in step:
        from .connections import config

        url = os.getenv(PREFIX + name.upper())
        dialect = (
            ("mysql" if url.startswith("mysql:") else "postgres")
            if url
            else config()["items"].get(name, {}).get("kind", "postgres")
        )
        query = statement(step, dialect)
    request = [name, query, step.get("row_limit", DEFAULT_LIMIT)]
    if "date_column" in step:
        request.append(step["date_column"])
    return digest(request)


def statement(step, dialect):
    if "table" in step:
        quote = '"' if dialect == "postgres" else "`"
        return "SELECT * FROM " + ".".join(
            quote + s + quote for s in step["table"].split(".")
        )
    from sqlglot import exp, parse
    from sqlglot.errors import SqlglotError

    query = step["query"].strip().removesuffix(";")
    try:
        # The parser only needs to see some value where the date goes.
        checked = run_date.replaced(query, "CAST(NULL AS DATE)", dialect)
        # sqlglot knows no negative scale, which PostgreSQL allows. The server
        # reads the query as written, and the column is refused by its type.
        checked = re.sub(
            r"(?i)\b(numeric|decimal)\s*\(\s*([0-9]+)\s*,\s*-[0-9]+\s*\)",
            r"\1(\2)",
            checked,
        )
        (tree,) = parse(checked, read=dialect)
        if isinstance(tree, (exp.Select, exp.SetOperation)) and not tree.find(
            exp.DML, exp.DDL, exp.Into, exp.Lock, exp.Command
        ):
            return query
    except (SqlglotError, ValueError):
        raise SourceError("Expected one read-only SELECT") from None
    raise SourceError("Expected one read-only SELECT")


def decimal_type(precision, scale, column):
    if not 0 <= scale <= precision <= 76:
        raise SourceError(
            f"Unsupported database type: DECIMAL precision or scale in column {column},"
            " cast to DECIMAL(p,s)"
        )
    return (pa.decimal128 if precision <= 38 else pa.decimal256)(precision, scale)


PG_TYPES = {
    16: pa.bool_(),
    17: pa.binary(),
    20: pa.int64(),
    21: pa.int16(),
    23: pa.int32(),
    25: pa.string(),
    1042: pa.string(),
    1043: pa.string(),
    700: pa.float32(),
    701: pa.float64(),
    1082: pa.date32(),
    1083: pa.time64("us"),
    1114: pa.timestamp("us"),
    1184: pa.timestamp("us", "UTC"),
    114: pa.string(),
    3802: pa.string(),
    2950: pa.string(),
}
PG_ARRAYS = {
    2951: 2950,
    199: 114,
    3807: 3802,
    1000: 16,
    1001: 17,
    1005: 21,
    1007: 23,
    1009: 25,
    1014: 1042,
    1015: 1043,
    1016: 20,
    1021: 700,
    1022: 701,
    1115: 1114,
    1182: 1082,
    1183: 1083,
    1185: 1184,
    1231: 1700,
}


def pg_type(column, db):
    oid = column["type_oid"]
    if oid in PG_ARRAYS:
        return pa.list_(pg_type(dict(column, type_oid=PG_ARRAYS[oid]), db))
    if oid == 1700:
        modifier = column["type_modifier"] - 4
        if modifier < 0:
            raise SourceError(
                "Unsupported database type: NUMERIC without precision in column"
                f" {column['name']}, cast to DECIMAL(p,s)"
            )
        return decimal_type(modifier >> 16, modifier & 2047, column["name"])
    if oid not in PG_TYPES:
        # Resolve extension and user-defined types only when rejecting a column.
        name = db.run("SELECT pg_catalog.format_type(:oid, NULL)", oid=oid)[0][0]
        raise SourceError(
            f"Unsupported database type: PostgreSQL {name} ({oid}) in column"
            f" {column['name']}, cast it in a query or leave it out"
        )
    return PG_TYPES[oid]


def mysql_type(field):
    from pymysql.constants import FIELD_TYPE as t
    from pymysql.constants import FLAG

    code = field.type_code
    unsigned = bool(field.flags & FLAG.UNSIGNED)
    if code in (t.DECIMAL, t.NEWDECIMAL):
        precision = field.length - (not unsigned) - (field.scale > 0)
        return decimal_type(precision, field.scale, field.name)
    if code == t.BIT:
        return pa.bool_() if field.length == 1 else pa.uint64()
    if code == t.TINY and field.length == 1:
        return pa.bool_()
    ints = {t.TINY: 8, t.SHORT: 16, t.INT24: 32, t.LONG: 32, t.LONGLONG: 64, t.YEAR: 16}
    if code in ints:
        return pa.type_for_alias(("uint" if unsigned else "int") + str(ints[code]))
    if code in (
        t.VARCHAR,
        t.STRING,
        t.VAR_STRING,
        t.BLOB,
        t.TINY_BLOB,
        t.MEDIUM_BLOB,
        t.LONG_BLOB,
    ):
        return pa.binary() if field.charsetnr == 63 else pa.string()
    types = {
        t.DATE: pa.date32(),
        t.TIME: pa.duration("us"),
        t.DATETIME: pa.timestamp("us"),
        t.TIMESTAMP: pa.timestamp("us", "UTC"),
        t.JSON: pa.string(),
        t.DOUBLE: pa.float64(),
        t.FLOAT: pa.float32(),
        t.NULL: pa.null(),
    }
    if code not in types:
        name = next((k for k, v in vars(t).items() if v == code), str(code))
        raise SourceError(
            f"Unsupported database type: MySQL {name} in column {field.name},"
            " cast it in a query or leave it out"
        )
    return types[code]


def array(values, typ, column):
    if pa.types.is_boolean(typ):
        if any(v is not None and v not in (0, 1) for v in values):
            raise SourceError(
                f"Invalid TINYINT(1) boolean in column {column}, cast to SIGNED"
            )
        values = [bool(v) if v is not None else None for v in values]
    if (pa.types.is_date(typ) or pa.types.is_timestamp(typ)) and any(
        isinstance(v, str) for v in values
    ):
        raise SourceError(
            f"Invalid or zero date in column {column}, use NULLIF or CAST"
        )
    try:
        return pa.array(values, type=typ)
    except (pa.ArrowException, ValueError, TypeError, OverflowError):
        raise SourceError(
            f"Cannot represent database values as {typ} in column {column},"
            " cast it in a query"
        ) from None


def collect(fields, fetch, limit, sample):
    schema = pa.schema(fields)
    if len(set(schema.names)) != len(schema):
        raise SourceError("Duplicate column names, use distinct aliases")
    batches = []
    count = size = 0
    stop = min(limit + 1, sample) if sample is not None else limit + 1
    while count < stop:
        memory.check()
        rows = fetch(min(BATCH, stop - count))
        if not rows:
            break
        count += len(rows)
        if count > limit:
            raise SourceError(
                "Database row_limit exceeded, filter the query or raise row_limit"
            )
        memory.check()
        batch = pa.RecordBatch.from_arrays(
            [
                array(values, field.type, field.name)
                for field, values in zip(schema, zip(*rows), strict=True)
            ],
            schema=schema,
        )
        size += batch.nbytes
        if size > MAX_BYTES:
            raise SourceError("Database result exceeds 128 MiB, filter the query")
        batches.append(batch)
    return pa.Table.from_batches(batches, schema=schema)


def dated(step):
    """Whether the date is part of what the database is asked."""
    return "date_column" in step or run_date.uses(step.get("query"))


def day_filter(column, kind, dialect):
    """A WHERE clause for one day of a date, timestamp or zoned column.

    Return the clause and its bound values, in the order they appear.
    """
    day = run_date.current()
    quote = '"' if dialect == "postgres" else "`"
    name = quote + column + quote
    if kind == "date":
        marks = ["run_date"]
        values = [day.date]
        sql = f"{name} = CAST({{}} AS DATE)"
    else:
        start, end = day.range(kind == "zoned")
        # MySQL's session is in UTC and takes no offset in a value.
        if kind == "zoned" and dialect == "mysql":
            start, end = (t.replace(tzinfo=None) for t in (start, end))
        cast = (
            "DATETIME(6)"
            if dialect == "mysql"
            else "TIMESTAMPTZ"
            if kind == "zoned"
            else "TIMESTAMP"
        )
        marks = ["run_start", "run_end"]
        values = [start, end]
        sql = f"{name} >= CAST({{}} AS {cast}) AND {name} < CAST({{}} AS {cast})"
    if dialect == "postgres":
        return " WHERE " + sql.format(*(":" + m for m in marks)), dict(
            zip(marks, values)
        )
    return " WHERE " + sql.format(*["%s"] * len(marks)), values


def missing_column(column):
    raise SourceError(f"The table has no date_column {column}")


def wrong_column(column):
    raise SourceError(f"date_column {column} is not a date or timestamp column")


PG_DAYS = {1082: "date", 1114: "naive", 1184: "zoned"}


def timestamp(text):
    """Read what PostgreSQL wrote in ISO style, or leave it to be refused.

    pg8000 guesses at other text. It drops the BC of a year before 1, and the
    seconds which time zones had long ago do not fit its pattern.
    """
    if not isinstance(text, str):
        return text  # NULL, or a level of an array of arrays
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return text


def stop():
    """End the reads which wait in other threads, for Ctrl+C during a job."""
    global _stops
    _stops += 1
    for sock in list(_sockets):
        with suppress(Exception):
            sock.shutdown(socket.SHUT_RDWR)


@contextmanager
def stops_reads():
    try:
        yield
    except (KeyboardInterrupt, SystemExit):
        stop()
        raise


@contextmanager
def stoppable(db, name, started):
    # A private name of the driver. Without it only the quick stop is lost.
    sock = getattr(db, name, None)
    if sock:
        _sockets.add(sock)
        if (own := _own.get()) is not None:
            own.add(sock)
    try:
        if _stops != started:  # stopped while this read was connecting
            raise InterruptedError("Interrupted")
        yield
    finally:
        _sockets.discard(sock)


def abandoned(exc, started):
    """Whether a read is left while the server may still work on its query."""
    return (
        _stops != started
        or not isinstance(exc, Exception)
        or driver_reason(exc) == "timeout"
    )


def end_query(options, tls, thread, dialect):
    """Ask a server to end the query of a connection which nobody reads.

    It goes on otherwise until it has a row to send, and a limit set on the
    server would also count the time in which the rows of a long read travel.
    Nothing is said when this fails, since the read has already failed or been
    stopped.
    """
    with suppress(Exception):
        if dialect == "postgres":
            from pg8000.native import Connection

            with closing(Connection(**options, timeout=2, ssl_context=tls)) as db:
                db.run(f"SELECT pg_cancel_backend({int(thread)})")
        else:
            import pymysql

            wait = {f"{kind}_timeout": 2 for kind in ("connect", "read", "write")}
            with (
                closing(
                    pymysql.connect(
                        **options, **wait, ssl=tls, ssl_disabled=not tls
                    )
                ) as db,
                db.cursor() as cursor,
            ):
                cursor.execute(f"KILL QUERY {int(thread)}")


def postgres(options, query, limit, sample, tls, *, step=None):
    from pg8000.converters import string_array_in
    from pg8000.native import Connection

    started = _stops
    with (
        closing(Connection(**options, timeout=TIMEOUT, ssl_context=tls)) as db,
        stoppable(db, "_usock", started),
    ):
        # Preserve arbitrary JSON numeric precision and canonical UUID strings.
        for oid in (114, 3802, 2950):
            db.register_in_adapter(oid, str)
        for oid in (199, 3807, 2951):
            db.register_in_adapter(oid, string_array_in)
        for oid in (1114, 1184):
            db.register_in_adapter(oid, timestamp)
        for oid in (1115, 1185):
            db.register_in_adapter(
                oid, lambda text: [timestamp(v) for v in string_array_in(text)]
            )
        db.run("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        backend, left = None, False
        try:
            backend = db.run("SELECT pg_backend_pid()")[0][0]
            db.run("SET LOCAL TIME ZONE 'UTC'")
            # Values arrive as text. A server or a role may write them in other
            # ways: day before month, bytes not in hex, rounded floats.
            db.run("SET LOCAL DateStyle = 'ISO'")
            db.run("SET LOCAL bytea_output = 'hex'")
            db.run("SET LOCAL extra_float_digits = 3")
            params = {}
            if step and "date_column" in step:
                column = step["date_column"]
                db.run(query + " LIMIT 0")
                kinds = {c["name"]: c["type_oid"] for c in db.columns}
                if column not in kinds:
                    missing_column(column)
                if kinds[column] not in PG_DAYS:
                    wrong_column(column)
                where, params = day_filter(column, PG_DAYS[kinds[column]], "postgres")
                query += where
            elif step and "_incremental" in step:
                query = step["_incremental"].postgres(db, step, query)
            elif step:
                # A timestamp with a zone meets the date in the job's time zone.
                db.run(
                    "SELECT set_config('TimeZone', :zone, true)",
                    zone=run_date.current().timezone,
                )
                # The value is bound here and the query reads it back.
                # pg8000 looks for parameters in a way which misreads
                # dollar-quoted text, so the query goes without any.
                db.run(
                    "SELECT set_config('icebrewer.run_date', :day, true)",
                    day=run_date.current().date.isoformat(),
                )
                query = run_date.replaced(
                    query,
                    "CAST(current_setting('icebrewer.run_date') AS DATE)",
                    "postgres",
                )
            db.run("DECLARE icebrewer_source NO SCROLL CURSOR FOR " + query, **params)
            db.run("FETCH 0 FROM icebrewer_source")
            fields = [(c["name"], pg_type(c, db)) for c in db.columns]
            return collect(
                fields,
                lambda n: db.run(f"FETCH {n} FROM icebrewer_source"),
                limit,
                sample,
            )
        except BaseException as exc:
            left = abandoned(exc, started)
            if left:
                end_query(options, tls, backend, "postgres")
            raise
        finally:
            # A busy server would answer a ROLLBACK only after the query.
            # Closing ends the transaction.
            if not left:
                db.run("ROLLBACK")


def mysql(options, query, limit, sample, tls, *, step=None):
    import pymysql
    from pymysql.constants import FIELD_TYPE

    converters = pymysql.converters.conversions.copy()
    converters[FIELD_TYPE.BIT] = lambda raw: int.from_bytes(raw, "big")

    started = _stops
    with (
        closing(
            pymysql.connect(
                **options,
                read_timeout=TIMEOUT,
                conv=converters,
                ssl=tls,
                ssl_disabled=not tls,
                charset="utf8mb4",
                cursorclass=pymysql.cursors.SSCursor,
            )
        ) as db,
        stoppable(db, "_sock", started),
    ):
        try:
            with db.cursor() as cursor:
                try:
                    cursor.execute("SET time_zone = '+00:00'")
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    cursor.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
                    cap = min(limit + 1, sample) if sample is not None else limit + 1
                    params = None
                    if step and "date_column" in step:
                        column = step["date_column"]
                        cursor.execute(query + " LIMIT 0")
                        codes = {c.name: c.type_code for c in cursor._result.fields}
                        cursor.fetchall()
                        if column not in codes:
                            missing_column(column)
                        days = {
                            FIELD_TYPE.DATE: "date",
                            FIELD_TYPE.DATETIME: "naive",
                            FIELD_TYPE.TIMESTAMP: "zoned",
                        }
                        if codes[column] not in days:
                            wrong_column(column)
                        where, params = day_filter(column, days[codes[column]], "mysql")
                        query += where
                    elif step and "_incremental" in step:
                        query, params = step["_incremental"].mysql(cursor, step, query)
                    elif step:
                        # Parameters are filled in with %, so the query's own are doubled.
                        marks = run_date.spans(query, "mysql")
                        params = [run_date.current().date] * len(marks)
                        pieces = []
                        for start, end in reversed(marks):
                            pieces[:0] = [
                                "CAST(%s AS DATE)",
                                query[end:].replace("%", "%%"),
                            ]
                            query = query[:start]
                        query = query.replace("%", "%%") + "".join(pieces)
                    source = f"FROM (\n{query}\n) AS icebrewer_source"
                    args = [params] if params else []
                    # Wrapped in a SELECT, a query of one row, such as a sum, would
                    # already run here. 5.7 takes no UNION in parentheses.
                    try:
                        cursor.execute(f"(\n{query}\n) LIMIT 0", *args)
                    except pymysql.ProgrammingError:
                        cursor.execute(f"SELECT * {source} LIMIT 0", *args)
                    names = [c.name for c in cursor._result.fields]
                    singles = {
                        c.name
                        for c in cursor._result.fields
                        if c.type_code == FIELD_TYPE.FLOAT
                    }
                    cursor.fetchall()
                    # MySQL writes a FLOAT with six digits, which gives 16777200 for
                    # 16777216. As a DOUBLE it writes every digit. Times 1e0 makes
                    # one also before 8.0.17, which has no CAST to DOUBLE.
                    select = "*"
                    if singles:
                        quoted = {n: "`" + n.replace("`", "``") + "`" for n in names}
                        select = ", ".join(
                            f"{q} * 1e0 AS {q}" if n in singles else q
                            for n, q in quoted.items()
                        )
                        if params:
                            select = select.replace("%", "%%")
                    cursor.execute(f"SELECT {select} {source} LIMIT {cap}", *args)
                    fields = [
                        (c.name, pa.float32() if c.name in singles else mysql_type(c))
                        for c in cursor._result.fields
                    ]
                    try:
                        return collect(fields, cursor.fetchmany, limit, sample)
                    finally:
                        # A killed socket cannot drain an SSCursor. PyMySQL 1.2
                        # otherwise attempts that drain again in both destructors.
                        if not db.open:
                            cursor._result.unbuffered_active = False
                except BaseException as exc:
                    if abandoned(exc, started):
                        # A name which the driver no longer has must not hide
                        # why the read ended.
                        with suppress(Exception):
                            end_query(options, tls, db.thread_id(), "mysql")
                            # Close without reading the rest of the answer.
                            if db.open:
                                db._force_close()
                            if cursor._result:
                                cursor._result.unbuffered_active = False
                    raise
        except pymysql.MySQLError as exc:
            # The wrapper around a query refuses what collect() would say.
            if exc.args[:1] == (1060,):
                raise SourceError(
                    "Duplicate column names, use distinct aliases"
                ) from None
            raise
        finally:
            if db.open:
                db.rollback()


def bounded(step):
    """Whether the reader needs the step: a date or a mark bounds the rows."""
    return dated(step) or "_incremental" in step


def saved_read(item, password, step, sample=None):
    extra = {"step": step} if bounded(step) else {}
    options = {k: item[k] for k in ("host", "port", "user", "database")}
    options["password"] = password
    dialect = item["kind"]
    reader = postgres if dialect == "postgres" else mysql
    return reader(
        options,
        statement(step, dialect),
        step.get("row_limit", DEFAULT_LIMIT),
        sample,
        ssl.create_default_context() if item["tls"] else False,
        **extra,
    )


def connection_url(value):
    # Accessing .port also parses the URL and may quote user input on failure.
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise SourceError("Expected a PostgreSQL or MySQL connection URL") from None
    if url.scheme not in ("postgresql", "postgres", "mysql"):
        raise SourceError(SCHEMES)
    if (
        not url.hostname
        or not url.username
        or not url.path.strip("/")
        or url.fragment
        or url.query not in ("", "sslmode=verify-full", "sslmode=disable")
    ):
        raise SourceError("Expected a PostgreSQL or MySQL connection URL")
    return url, port


def server(name):
    """Which database a connection name leads to now, or None where that cannot
    be told. Who logs in is no part of it."""
    from .connections import db_item

    if url := os.getenv(PREFIX + name.upper()):
        try:
            url, port = connection_url(url)
        except SourceError:
            return None
        kind = "mysql" if url.scheme == "mysql" else "postgres"
        host, base = url.hostname, unquote(url.path[1:])
    elif saved := db_item(name):
        item = saved[0]
        kind, host, port, base = (item[k] for k in ("kind", "host", "port", "database"))
    else:
        return None
    return [kind, host.lower(), port or (5432 if kind == "postgres" else 3306), base]


def read(step, sample=None, *, testing=False):
    from .connections import db_item

    validate(step)
    if dated(step) and not run_date.current():
        # The same words as a run, which reads nothing before it says them.
        found = "date_column" if "date_column" in step else "$run_date"
        raise SourceError(f"{found} {run_date.NEEDS_RULE}")
    key = PREFIX + step["connection"].upper()
    saved = None
    if not os.getenv(key):
        saved = db_item(step["connection"])
        if not saved:
            raise SourceError(f"Missing connection variable {key}")
    dialect = None
    category = "settings"
    started = _stops
    try:
        if saved:
            dialect = saved[0]["kind"]
            return saved_read(*saved, step, sample)
        url, port = connection_url(os.environ[key])
        dialect = "mysql" if url.scheme == "mysql" else "postgres"
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        verify = url.query == "sslmode=verify-full" or (not local and not url.query)
        tls = ssl.create_default_context() if verify else False
        options = {
            "host": url.hostname,
            "port": port or (5432 if dialect == "postgres" else 3306),
            "user": unquote(url.username),
            "password": unquote(url.password or ""),
            "database": unquote(url.path[1:]),
        }
        query = statement(step, dialect)
        reader = postgres if dialect == "postgres" else mysql
        extra = {"step": step} if bounded(step) else {}
        return reader(
            options,
            query,
            step.get("row_limit", DEFAULT_LIMIT),
            sample,
            tls,
            **extra,
        )
    except (SourceError, memory.LimitExceeded):
        raise
    except ImportError:
        if testing:
            raise
        error = f"Install icebrewer[{dialect}] for this connection"
    except Exception as exc:
        if _stops != started:
            raise InterruptedError("Interrupted") from None
        if testing:
            raise
        # Driver exceptions may include the complete DSN, SQL or row contents.
        category = driver_reason(exc)
        error = failure(step["connection"], category, step.get("table"))
    failure_error = SourceError(error)
    # Whether the run may be tried again by itself. A refused login or
    # certificate and a wrong query stay as they are.
    failure_error.transient = category in ("unreachable", "timeout")
    if category in ("timeout", "unreachable", "tls"):
        failure_error.failure_code = "retry_after_restore"
    elif category == "unknown":
        failure_error.failure_code = "unknown"
    raise failure_error


def test_connection(name):
    from .i18n import strings

    read({"connection": name, "query": "SELECT 1"})
    return strings("en")["dbSuccess"]
