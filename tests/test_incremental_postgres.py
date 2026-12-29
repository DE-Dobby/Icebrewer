"""Reading the changed rows of a real PostgreSQL, against a full read of it."""

import random
import socket
import subprocess
from datetime import date, datetime, timedelta, timezone

import pytest

from icebrewer import jobs, preview

from incremental_source import loaded, mark, run, write

KEY = "ICEBREWER_CONNECTION_SHOP"


@pytest.fixture(scope="module")
def postgres(tmp_path_factory):
    pytest.importorskip("pg8000")
    binaries = pytest.importorskip("pgserver._commands").POSTGRES_BIN_PATH
    root = tmp_path_factory.mktemp("pg")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    subprocess.run(
        [binaries / "initdb", "-D", root / "data", "-U", "orders", "-A", "trust"]
        + ["-E", "UTF8", "--no-locale"],
        check=True,
        capture_output=True,
    )
    control = [binaries / "pg_ctl", "-D", root / "data", "-w"]
    subprocess.run(
        [*control, "-l", root / "postgres.log"]
        + ["-o", f"-h 127.0.0.1 -k '' -p {port}", "start"],
        check=True,
        capture_output=True,
    )
    try:
        yield port
    finally:
        subprocess.run([*control, "-m", "fast", "stop"], check=True)


@pytest.fixture
def connect(postgres, monkeypatch):
    from pg8000.native import Connection

    opened = []

    def open_one():
        db = Connection(
            host="127.0.0.1",
            port=postgres,
            user="orders",
            database="postgres",
            ssl_context=False,
        )
        opened.append(db)
        return db

    monkeypatch.setenv(KEY, f"postgresql://orders@127.0.0.1:{postgres}/postgres")
    first = open_one()
    first.run("DROP SCHEMA IF EXISTS shop CASCADE")
    first.run("CREATE SCHEMA shop")
    # The server's and the role's settings must not matter.
    first.run("ALTER ROLE orders SET TimeZone = 'Pacific/Auckland'")
    first.run("ALTER ROLE orders SET DateStyle = 'SQL, DMY'")
    yield open_one
    for db in opened:
        db.close()


def doc(source, mode="upsert", column="updated_at", extra=""):
    key = ", key: id" if mode == "upsert" else ""
    return f"""collect:
  orders:
    connection: shop
    {source}
    incremental: {column}
{extra}serve:
  shop.orders: {{from: orders, mode: {mode}{key}}}
"""


def full(db, sql="SELECT * FROM shop.orders ORDER BY id"):
    rows = db.run(sql)
    names = [c["name"] for c in db.columns]
    return [dict(zip(names, row)) for row in rows]


def utc(rows):
    """pg8000 answers in the zone of its session."""
    return [
        {
            k: v.astimezone(timezone.utc) if getattr(v, "tzinfo", None) else v
            for k, v in row.items()
        }
        for row in rows
    ]


QUERIES = {
    "table": "table: shop.orders",
    "query": "query: |\n"
    "      SELECT id, updated_at, v, $$:at 100%$$ AS \"odd :name\"\n"
    "      FROM shop.orders WHERE v <> ':hidden %s' -- a comment at the end",
}


@pytest.mark.parametrize("source", QUERIES)
@pytest.mark.parametrize("kind", ["timestamp", "timestamptz", "date", "bigint"])
def test_random_changes_and_late_commits(tmp_path, connect, source, kind):
    chance = random.Random(f"{source} {kind}")
    db, late = connect(), connect()
    db.run("SET TIME ZONE 'UTC'")
    db.run("SET DateStyle = 'ISO'")
    db.run(f"CREATE TABLE shop.orders(id bigint PRIMARY KEY, updated_at {kind}, v text)")
    text = QUERIES[source]
    path = write(tmp_path, doc(text))
    start = datetime(2025, 3, 9, 1, 0, 0, 123456)
    clock, ids = 0, 0

    def value(tick):
        if kind == "bigint":
            return tick
        if kind == "date":
            return date(2025, 1, 1) + timedelta(days=tick)
        at = start + timedelta(minutes=tick)
        return at.replace(tzinfo=timezone.utc) if kind == "timestamptz" else at

    def change(on):
        nonlocal clock, ids
        clock += chance.choice([0, 0, 1, 2])
        if ids and chance.random() < 0.3:
            # A row which the other connection holds cannot be changed here.
            taken = on.run(
                "SELECT id FROM shop.orders WHERE id = :i FOR UPDATE SKIP LOCKED",
                i=chance.randint(1, ids),
            )
            if taken:
                on.run(
                    "UPDATE shop.orders SET updated_at = :at, v = :v WHERE id = :i",
                    at=value(clock),
                    v=f"u{clock}",
                    i=taken[0][0],
                )
        else:
            ids += 1
            on.run(
                "INSERT INTO shop.orders VALUES (:i, :at, :v)",
                i=ids,
                at=value(clock),
                v=f"n{ids}",
            )

    change(db)
    run(tmp_path, path)
    for turn in range(10):
        # One transaction stays open over a run, and commits after it.
        late.run("BEGIN")
        change(late)
        for _ in range(chance.randint(0, 3)):
            change(db)
        # An integer and a date have no minutes to look back over, so a commit
        # which comes after the run is not promised to be read. Commit first.
        held = kind.startswith("timestamp")
        if not held:
            late.run("COMMIT")
        run(tmp_path, path)
        if held:
            late.run("COMMIT")
            run(tmp_path, path)
        expected = utc(full(db, "SELECT id, updated_at, v FROM shop.orders ORDER BY id"))
        found = [{k: r[k] for k in ("id", "updated_at", "v")} for r in loaded(tmp_path)]
        assert found == expected, (turn, mark(tmp_path))


def test_append_by_a_growing_id(tmp_path, connect):
    db = connect()
    db.run("CREATE TABLE shop.orders(id serial PRIMARY KEY, v text)")
    path = write(tmp_path, doc("table: shop.orders", "append", "id"))
    for turn in range(6):
        for _ in range(turn % 3):
            db.run("INSERT INTO shop.orders(v) VALUES ('x')")
        run(tmp_path, path)
        assert [r["id"] for r in loaded(tmp_path)] == [
            r["id"] for r in full(db)
        ], turn


def test_refusals_from_the_server(tmp_path, connect):
    db = connect()
    db.run("CREATE TABLE shop.orders(id int PRIMARY KEY, updated_at timestamptz, v text)")
    db.run("INSERT INTO shop.orders VALUES (1, now() - interval '1 hour', 'a')")
    db.run("INSERT INTO shop.orders VALUES (2, now(), 'b')")
    path = write(tmp_path, doc("table: shop.orders"))
    run(tmp_path, path)
    kept = mark(tmp_path)

    def refused(match, **options):
        with pytest.raises(ValueError, match=match):
            run(tmp_path, path, **options)
        assert mark(tmp_path) == kept and len(loaded(tmp_path)) == 2

    db.run("INSERT INTO shop.orders VALUES (3, NULL, 'c')")
    refused("Rows without updated_at: 1")
    for value, said in (
        ("infinity", "value in the future"),
        ("9999-01-01", "value in the future"),
        # Below every bound, as a row without a value is.
        ("-infinity", "Rows without updated_at: 1"),
        ("0044-03-15 BC", "Rows without updated_at: 1"),
    ):
        db.run(
            "UPDATE shop.orders SET updated_at = CAST(:v AS timestamptz) WHERE id = 3",
            v=value,
        )
        refused(said)
    db.run("DELETE FROM shop.orders WHERE id IN (2, 3)")
    refused("gone back")
    for text, match in (
        (doc("table: shop.orders", column="v"), "not a whole number"),
        (doc("table: shop.orders", column="nope"), "no column nope"),
        (doc("table: shop.orders", extra="    overlap: 1h\n", column="id"), "is a number"),
    ):
        path.write_text(text)
        refused(match, from_start=True)


def test_preview_and_quoted_names(tmp_path, connect):
    db = connect()
    db.run('CREATE TABLE shop.orders(id int, "Changed At" timestamp)')
    db.run("INSERT INTO shop.orders VALUES (1, '2025-01-01 00:00')")
    path = write(tmp_path, doc("table: shop.orders", column="Changed At"))
    run(tmp_path, path)
    db.run("INSERT INTO shop.orders VALUES (2, '2025-01-02 00:00')")
    report = preview.run(tmp_path, path, None)
    assert report["ok"], report["errors"]
    target = report["targets"]["shop.orders"]
    assert (target["inserted"], target["unchanged"]) == (1, 1)
    assert target["incremental"]["read"] == 2
    assert len(loaded(tmp_path)) == 1
    run(tmp_path, path)
    assert len(loaded(tmp_path)) == 2
    jobs.apply(tmp_path, path)
