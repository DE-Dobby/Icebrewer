import os

import pytest
from requests import Response

from icebrewer import storage


@pytest.mark.parametrize("auth", ["token", "credential"])
def test_rest_profile(tmp_path, monkeypatch, auth):
    for key in list(os.environ):
        if key.startswith("PYICEBERG_CATALOG__ORDERS__"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("ICEBREWER_CATALOG", "orders")
    monkeypatch.setenv("PYICEBERG_HOME", str(tmp_path))
    (tmp_path / ".pyiceberg.yaml").write_text(
        "catalog:\n  orders:\n    type: rest\n    uri: http://localhost/api/catalog\n"
        "    warehouse: sales\n    s3.endpoint: http://localhost:9000\n"
    )
    monkeypatch.setenv("PYICEBERG_CATALOG__ORDERS__S3__ACCESS_KEY_ID", "test-key")
    if auth == "token":
        monkeypatch.setenv("PYICEBERG_CATALOG__ORDERS__TOKEN", "test-token")
    else:
        monkeypatch.setenv("PYICEBERG_CATALOG__ORDERS__CREDENTIAL", "test:example")
        monkeypatch.setenv(
            "PYICEBERG_CATALOG__ORDERS__OAUTH2_SERVER_URI", "http://localhost/oauth"
        )
        monkeypatch.setenv(
            "PYICEBERG_CATALOG__ORDERS__HEADER__X_ICEBERG_ACCESS_DELEGATION", ""
        )

    def respond(session, request, **kwargs):
        if request.url == "http://localhost/oauth":
            response = Response()
            response.status_code = 200
            response._content = (
                b'{"access_token":"test-token","token_type":"Bearer","expires_in":3600}'
            )
            return response
        if auth == "credential":
            assert request.headers["X-Iceberg-Access-Delegation"] == ""
        assert request.url == "http://localhost/api/catalog/v1/config?warehouse=sales"
        assert request.headers["Authorization"] == "Bearer test-token"
        response = Response()
        response.status_code = 200
        response._content = b'{"defaults": {}, "overrides": {}}'
        return response

    monkeypatch.setattr("requests.Session.send", respond)
    cat = storage.catalog(tmp_path)
    assert cat.properties["s3.endpoint"] == "http://localhost:9000"
    assert cat.properties["s3.access-key-id"] == "test-key"
    assert not (tmp_path / ".icebrewer").exists()


def test_missing_profile_does_not_fall_back(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CATALOG", "missing-test-profile")
    with pytest.raises(ValueError, match="REST profile"):
        storage.catalog(tmp_path)
    assert not (tmp_path / ".icebrewer").exists()


@pytest.mark.parametrize("part", ["qa", "qa/out", "qa/out/data", "qa/out/metadata"])
def test_local_table_state_directories(tmp_path, part, monkeypatch):
    import pyarrow as pa

    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    cat = storage.catalog(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    link = tmp_path / ".icebrewer" / part
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(other, target_is_directory=True)
    with pytest.raises(ValueError, match="Use regular files"):
        storage.load(
            cat,
            dict(table="qa.out", mode="append"),
            pa.table({"id": [1]}),
            "one",
            {},
            lambda *args: None,
        )
    assert not list(other.iterdir())


def test_local_existing_table_state(tmp_path, monkeypatch):
    import pyarrow as pa

    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    cat = storage.catalog(tmp_path)

    def write(run_id):
        storage.load(
            cat,
            dict(table="qa.out", mode="append"),
            pa.table({"id": [1]}),
            run_id,
            {},
            lambda *args: None,
        )

    write("one")
    data = tmp_path / ".icebrewer" / "qa" / "out" / "data"
    other = tmp_path / "other"
    data.rename(other)
    data.symlink_to(other, target_is_directory=True)
    before = set(other.iterdir())
    with pytest.raises(ValueError, match="Use regular files"):
        write("two")
    assert set(other.iterdir()) == before


def test_readonly_state_paths(tmp_path, monkeypatch):
    from icebrewer import preview, lineage, source_schema

    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    folder = tmp_path / ".icebrewer"
    folder.mkdir()
    (folder / "jobs.db").symlink_to(tmp_path / "other.db")
    with pytest.raises(ValueError, match="Use regular files"):
        lineage.run(tmp_path, "a")
    step = dict(type="database", connection="example", query="SELECT 1")
    info = source_schema.describe(tmp_path, {"a": step}, "a")
    assert "Use regular files" in info["error"]
    (folder / "catalog.db").symlink_to(tmp_path / "other.db")
    with pytest.raises(ValueError, match="Use regular files"):
        preview.readonly(tmp_path)
