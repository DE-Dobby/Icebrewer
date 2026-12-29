"""Which failures of a real database server are tried again.

Set ICEBREWER_LIVE_POSTGRES_URL or ICEBREWER_LIVE_MYSQL_URL to the URL of a
disposable server, as a user who may end the connections of that same user.
"""

import os
import threading
import time
from urllib.parse import urlsplit, urlunsplit

import pytest

from icebrewer import database, retry

SERVERS = {
    "postgres": (
        "SELECT 1 AS n FROM pg_sleep(20)",  # A column the reader takes.
        # The rows are read through a cursor, so this is what the server runs.
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
        " WHERE query LIKE 'FETCH %icebrewer_source' AND state = 'active'"
        " AND pid <> pg_backend_pid()",
    ),
    "mysql": ("SELECT SLEEP(20)", None),
}


def url_of(kind):
    url = os.environ.get(f"ICEBREWER_LIVE_{kind.upper()}_URL")
    if not url:
        pytest.skip(f"No {kind} server was given")
    return url


def failure(monkeypatch, url, query="SELECT 1 AS n"):
    monkeypatch.setenv("ICEBREWER_CONNECTION_LIVE", url)
    with pytest.raises(database.SourceError) as raised:
        database.read({"connection": "live", "query": query})
    return raised.value


@pytest.mark.parametrize("kind", SERVERS)
def test_a_refused_password_and_a_wrong_query_are_not_tried_again(monkeypatch, kind):
    url = url_of(kind)
    parts = urlsplit(url)
    wrong = parts._replace(
        netloc=f"{parts.username}:wrong-password@{parts.hostname}:{parts.port}"
    )
    assert not retry.transient(failure(monkeypatch, urlunsplit(wrong)))
    assert not retry.transient(
        failure(monkeypatch, url, "SELECT * FROM no_such_table_at_all")
    )


def test_a_connection_ended_by_the_server_is_tried_again(monkeypatch):
    url = url_of("postgres")
    slow, end = SERVERS["postgres"]
    from pg8000.native import Connection

    parts = urlsplit(url)

    def terminate():
        time.sleep(3)
        db = Connection(
            parts.username,
            host=parts.hostname,
            port=parts.port or 5432,
            password=parts.password,
            database=parts.path[1:],
        )
        db.run(end)
        db.close()

    thread = threading.Thread(target=terminate)
    thread.start()
    try:
        assert retry.transient(failure(monkeypatch, url, slow))
    finally:
        thread.join()
