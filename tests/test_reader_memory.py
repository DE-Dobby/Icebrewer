from unittest.mock import Mock

import pyarrow as pa
import pyarrow.parquet as parquet
import pytest

from icebrewer import database, files, formats, memory, s3


@pytest.fixture
def limit(monkeypatch):

    def check(extra_bytes=0):
        if extra_bytes >= 1024:
            raise memory.LimitExceeded("reader budget exceeded")

    monkeypatch.setattr(memory, "check", check)
    return memory.LimitExceeded


@pytest.mark.parametrize("suffix", ["csv", "txt", "jsonl"])
def test_budget_before_read(tmp_path, monkeypatch, limit, suffix):
    path = tmp_path / f"large.{suffix}"
    path.write_bytes(b"x" * 1024)
    monkeypatch.setattr(type(path), "read_bytes", lambda p: pytest.fail("read file"))
    with pytest.raises(limit, match="reader budget exceeded"):
        files.read({"path": path.name}, tmp_path, formats.read_file)


def test_sample_only(tmp_path, limit):
    path = tmp_path / "large.parquet"
    parquet.write_table(pa.table({"id": range(5000)}), path)
    assert path.stat().st_size > 1024
    assert formats.read_file(path, limit=1).to_pydict() == {"id": [0]}


def test_budget_before_get(limit):
    sdk = Mock()
    with pytest.raises(limit, match="reader budget exceeded"):
        s3.Object("bucket", "file.csv", "tag", 1024, sdk).read_bytes()
    sdk.get_object.assert_not_called()


def test_database_batch_budget(monkeypatch, limit):
    fetch = Mock(return_value=[(1,)] * database.BATCH)

    def check(extra_bytes=0):
        if fetch.called:
            raise limit("reader budget exceeded")

    def reader(*args):
        return database.collect([("id", pa.int64())], fetch, 10000, None)

    monkeypatch.setattr(database, "postgres", reader)
    monkeypatch.setenv("ICEBREWER_CONNECTION_TEST", "postgres://user@localhost/db")
    monkeypatch.setattr(memory, "check", check)
    with pytest.raises(limit, match="reader budget exceeded"):
        database.read({"connection": "test", "table": "orders"})
    fetch.assert_called_once()


def test_s3_sample_only(limit):
    sdk = Mock()
    body = Mock()
    output = pa.BufferOutputStream()
    parquet.write_table(pa.table({"id": range(5000)}), output)
    raw = output.getvalue().to_pybytes()
    assert len(raw) > 1024
    body.read.return_value = raw
    sdk.get_object.return_value = {"Body": body, "ETag": "tag"}
    path = s3.Object("bucket", "file.parquet", "tag", len(raw), sdk)
    assert formats.read_file(path, limit=1).to_pydict() == {"id": [0]}
    body.close.assert_called_once()
