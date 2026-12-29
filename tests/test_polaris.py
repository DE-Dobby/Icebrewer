"""Opt-in local Polaris and MinIO integration test."""

import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pyarrow as pa
import pytest
import requests
from conftest import docker
from pyarrow import fs
from pyiceberg.exceptions import (
    ForbiddenError,
    NoSuchNamespaceError,
)

from icebrewer import files, jobs, pipeline, preview, storage
from icebrewer.engine import execute
from icebrewer.pipeline import read_pipeline


def wait_ready(session, url):
    for _ in range(90):
        try:
            if session.get(url, timeout=1).ok:
                return
        except requests.ConnectionError:
            pass
        time.sleep(1)
    pytest.fail(f"Service did not become ready at {url}")


def provision(session, api, credential, endpoint):
    response = session.post(
        api + "/api/catalog/v1/oauth/tokens",
        data={
            "grant_type": "client_credentials",
            "client_id": "root",
            "client_secret": credential,
            "scope": "PRINCIPAL_ROLE:ALL",
        },
        timeout=10,
    )
    response.raise_for_status()
    session.headers["Authorization"] = "Bearer " + response.json()["access_token"]
    management = api + "/api/management/v1"
    location = "s3://warehouse/orders"
    session.post(
        management + "/catalogs",
        json={
            "catalog": {
                "name": "orders",
                "type": "INTERNAL",
                "properties": {"default-base-location": location},
                "storageConfigInfo": {
                    "storageType": "S3",
                    "allowedLocations": [location],
                    "endpoint": endpoint,
                    "region": "us-east-1",
                    "pathStyleAccess": True,
                    "stsUnavailable": True,
                },
            }
        },
        timeout=30,
    ).raise_for_status()
    session.put(
        management + "/principal-roles/service_admin/catalog-roles/orders",
        json={"catalogRole": {"name": "catalog_admin"}},
        timeout=10,
    ).raise_for_status()


@pytest.fixture(scope="session")
def services(containers):
    key = secrets.token_hex(8)
    secret = secrets.token_hex(24)
    credential = secrets.token_hex(24)
    # Share a loopback address across Polaris and MinIO. The host client
    # uses the same S3 URL even if Polaris returns it with table metadata.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    endpoint = f"http://127.0.0.1:{port}"
    with requests.Session() as session:
        session.trust_env = False
        minio = containers(
            "minio",
            "384m",
            {"MINIO_ROOT_USER": key, "MINIO_ROOT_PASSWORD": secret},
            "-p",
            f"127.0.0.1:{port}:{port}",
            "-p",
            "127.0.0.1::8181",
            "-p",
            "127.0.0.1::8182",
            "pgsty/minio@sha256:b6bfe7239bfc83fb90d31612d9704d86039dd714f7904b3f1ad68f211e602372",
            "server",
            "/data",
            "--address",
            f":{port}",
        )
        wait_ready(session, endpoint + "/minio/health/ready")
        fs.S3FileSystem(
            access_key=key,
            secret_key=secret,
            region="us-east-1",
            endpoint_override=f"127.0.0.1:{port}",
            scheme="http",
            allow_bucket_creation=True,
        ).create_dir("warehouse")
        containers(
            "polaris",
            "896m",
            {
                "POLARIS_BOOTSTRAP_CREDENTIALS": f"POLARIS,root,{credential}",
                "POLARIS_PERSISTENCE_TYPE": "in-memory",
                "AWS_ACCESS_KEY_ID": key,
                "AWS_SECRET_ACCESS_KEY": secret,
                "AWS_REGION": "us-east-1",
                "AWS_ENDPOINT_URL_S3": endpoint,
                "AWS_EC2_METADATA_DISABLED": "true",
            },
            "apache/polaris:1.9.1",
            share=minio,
        )
        api = "http://" + docker("port", minio, "8181/tcp")
        wait_ready(
            session, "http://" + docker("port", minio, "8182/tcp") + "/q/health/ready"
        )
        provision(session, api, credential, endpoint)
        yield api, credential, endpoint, key, secret, session


@pytest.fixture
def polaris(services, local_catalog, monkeypatch, tmp_path):
    api, credential, endpoint, key, secret, _ = services
    for name in list(os.environ):
        if name.startswith("PYICEBERG_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("PYICEBERG_HOME", str(tmp_path))
    (tmp_path / ".pyiceberg.yaml").write_text("catalog:\n  test:\n    type: rest\n")
    monkeypatch.setenv("ICEBREWER_CATALOG", "test")
    for name, value in {
        "URI": api + "/api/catalog",
        "WAREHOUSE": "orders",
        "CREDENTIAL": "root:" + credential,
        "SCOPE": "PRINCIPAL_ROLE:ALL",
        "OAUTH2_SERVER_URI": api + "/api/catalog/v1/oauth/tokens",
        "S3__ENDPOINT": endpoint,
        "S3__REGION": "us-east-1",
        "S3__ACCESS_KEY_ID": key,
        "S3__SECRET_ACCESS_KEY": secret,
        "S3__FORCE_VIRTUAL_ADDRESSING": "false",
        "HEADER__X_ICEBERG_ACCESS_DELEGATION": "",
    }.items():
        monkeypatch.setenv("PYICEBERG_CATALOG__TEST__" + name, value)
    yield storage.catalog(tmp_path)


@pytest.mark.polaris
def test_polaris_lifecycle(polaris, tmp_path, monkeypatch):
    example = Path(__file__).parents[1] / "examples"
    orders = tmp_path / "orders.csv"
    orders.write_bytes((example / "orders.csv").read_bytes())
    pipeline = read_pipeline(example / "orders.yaml")
    load = pipeline["steps"]["publish"]

    def table():
        return polaris.load_table("sales.orders")

    load["mode"] = "create"
    execute(pipeline, tmp_path, "first")
    assert table().location().startswith("s3://warehouse/")
    first = table().current_snapshot()
    load["mode"] = "append"
    with pytest.raises(ValueError, match="Duplicate"):
        execute(pipeline, tmp_path, "next")
    assert table().current_snapshot() == first
    orders.write_text("id,amount\n4,50\n")
    execute(pipeline, tmp_path, "next")
    second = table().current_snapshot()
    execute(pipeline, tmp_path, "next")
    assert table().current_snapshot() == second
    assert len(table().scan().to_arrow()) == 3

    load["mode"] = "overwrite"
    pipeline["steps"]["verify"]["min_rows"] = 1
    execute(pipeline, tmp_path)
    assert table().scan().to_arrow()["id"].to_pylist() == [4]
    publish = storage.publish

    def race(*args):
        other = table()
        other.append(other.scan().to_arrow())
        publish(*args)

    monkeypatch.setattr(storage, "publish", race)
    with pytest.raises(ValueError, match="main .*moved"):
        execute(pipeline, tmp_path)
    assert table().scan().to_arrow()["id"].to_pylist() == [4, 4]
    storage.rollback(polaris, "sales.orders", first.snapshot_id)
    assert table().current_snapshot() == first
    assert len(table().scan().to_arrow()) == 2
    execute(pipeline, tmp_path, "next")
    assert table().current_snapshot() == first


def write(cat, name, value, run, mode="append", pending=None, **kw):
    return storage.load(
        cat,
        {"table": "live." + name, "mode": mode, **kw},
        pa.table({"id": [1], "value": [value]}),
        run,
        {},
        lambda *_: None,
        defer=pending.append if pending is not None else None,
    )


@pytest.mark.polaris
def test_aba(polaris):
    write(polaris, "aba", 1, "base")
    table = polaris.load_table("live.aba")
    first = table.current_snapshot().snapshot_id
    pending = []
    write(polaris, "aba", 2, "same", pending=pending)
    write(polaris, "aba", 3, "same")
    storage.rollback(polaris, "live.aba", first)
    with pytest.raises(ValueError, match="conflict"):
        pending[0]()


@pytest.mark.polaris
def test_metadata(polaris):
    write(polaris, "meta", 1, "base")
    pending = []
    write(polaris, "meta", 2, "same", pending=pending)
    write(polaris, "meta", 1, "same", "upsert", key="id")
    with pytest.raises(ValueError, match="conflict"):
        pending[0]()


@pytest.mark.polaris
def test_access(polaris, services, tmp_path, monkeypatch):
    api, credential, _, key, secret, session = services
    monkeypatch.setenv("PYICEBERG_CATALOG__TEST__CREDENTIAL", "root:wrong-fixture")
    with pytest.raises(ValueError, match="REST authentication failed") as exc:
        storage.catalog(tmp_path)
    assert "wrong-fixture" not in str(exc.value)
    monkeypatch.delenv("PYICEBERG_CATALOG__TEST__CREDENTIAL")
    with monkeypatch.context() as patch:
        patch.setenv("PYICEBERG_CATALOG__TEST__TOKEN", "invalid-fixture")
        with pytest.raises(ValueError, match="renew the token") as expired:
            storage.catalog(tmp_path)
        assert "invalid-fixture" not in str(expired.value)
    with pytest.raises(NoSuchNamespaceError, match="absent"):
        polaris.load_namespace_properties("absent")
    r = session.post(
        api + "/api/management/v1/principals",
        json={"principal": {"name": "visitor"}},
        timeout=5,
    )
    r.raise_for_status()
    creds = r.json()["credentials"]
    monkeypatch.setenv(
        "PYICEBERG_CATALOG__TEST__CREDENTIAL",
        creds["clientId"] + ":" + creds["clientSecret"],
    )
    with pytest.raises(ForbiddenError, match="not authorized") as exc:
        storage.catalog(tmp_path).list_namespaces()
    assert all(
        value not in str(exc.value)
        for value in (creds["clientSecret"], credential, secret, key)
    )


@pytest.mark.polaris
@pytest.mark.parametrize("rollback", [False, True])
def test_receipts(polaris, tmp_path, rollback):
    name = "receipts_rollback" if rollback else "receipts"
    target = "live." + name
    write(polaris, name, 1, "base")
    first = polaris.load_table(target).current_snapshot().snapshot_id
    pending = []
    for f in ("a", "b"):
        (tmp_path / f"{f}.csv").write_text("id,value\n1,1\n")
        selection, _, _ = files.select(
            polaris, target, f, {"input": {"path": f + ".csv"}}, tmp_path, {"input"}, {}
        )
        write(polaris, name, 1, f, "upsert", pending, key="id", _selection=selection)
    pending[0]()
    if rollback:
        write(polaris, name, 3, "intervening")
        storage.rollback(polaris, target, first)
    conflict = False
    try:
        pending[1]()
    except ValueError as exc:
        assert "conflict" in str(exc)
        conflict = True
    # A lost receipt lets the old file undo a more recent update.
    write(polaris, name, 9, "recent", "upsert", key="id")
    doc = pipeline.compile_graph(
        pipeline.parse(f"""
collect:
  source: {{path: a.csv, only_new: true}}
serve:
  {target}: {{from: source, mode: upsert, key: id}}
""")
    )
    execute(doc, tmp_path, "again")
    assert polaris.load_table(target).scan().to_arrow()["value"].to_pylist() == [9]
    assert conflict


@pytest.mark.polaris
def test_noop_aba(polaris, tmp_path, monkeypatch):
    write(polaris, "noopaba", 1, "base")
    first = polaris.load_table("live.noopaba").current_snapshot().snapshot_id
    pending = []
    write(polaris, "noopaba", 1, "same", "upsert", pending, key="id")
    # Bypass the last metadata read. The server itself must reject the stale request.
    original = polaris.commit_table

    def race(*args, **kwargs):
        other = storage.catalog(tmp_path)
        write(other, "noopaba", 2, "same")
        storage.rollback(other, "live.noopaba", first)
        return original(*args, **kwargs)

    monkeypatch.setattr(polaris, "commit_table", race)
    with pytest.raises(ValueError, match="conflict"):
        pending[0]()


@pytest.mark.polaris
def test_refresh(polaris, monkeypatch):
    write(polaris, "refresh", 1, "base")
    pending = []
    write(polaris, "refresh", 2, "new", pending=pending)
    manager = polaris._session.auth.auth_manager
    original = polaris.commit_table

    def expire(*args, **kwargs):
        manager._token = "expired-fixture"
        return original(*args, **kwargs)

    monkeypatch.setattr(polaris, "commit_table", expire)
    pending[0]()
    assert manager._token != "expired-fixture"
    assert len(polaris.load_table("live.refresh").scan().to_arrow()) == 2


@pytest.mark.polaris
@pytest.mark.parametrize("noop", [False, True])
def test_simultaneous(polaris, tmp_path, noop, monkeypatch):
    name = "race_noop" if noop else "race_append"
    write(polaris, name, 1, "base")
    barrier = Barrier(2)

    def run(i):
        client = storage.catalog(tmp_path)
        commit = client.commit_table

        def together(*args, **kwargs):
            barrier.wait(timeout=60)
            return commit(*args, **kwargs)

        monkeypatch.setattr(client, "commit_table", together)
        try:
            if noop:
                write(client, name, 1, str(i), "upsert", key="id")
            else:
                write(client, name, i, str(i))
        except ValueError as exc:
            assert "conflict" in str(exc)
            return False
        return True

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, [2, 3])) == [False, True]
    table = polaris.load_table("live." + name)
    assert len(table.scan().to_arrow()) == (1 if noop else 2)
    assert len(table.refs()) == 3


@pytest.mark.polaris
@pytest.mark.parametrize("after", [False, True])
def test_kill(polaris, after):
    name = "kill_after" if after else "kill_before"
    write(polaris, name, 1, "base")
    script = f"""
import os, signal
from pathlib import Path
import pyarrow as pa
from icebrewer import storage
original = storage.publish
def kill(*args):
    if {after}:
        original(*args)
    os.kill(os.getpid(),signal.SIGKILL)
storage.publish=kill
storage.load(storage.catalog(Path.cwd()),{{"table":"live.{name}","mode":"append"}},
    pa.table({{"id":[1],"value":[2]}}),"retry",{{}},lambda *_:None)
"""
    result = subprocess.run([sys.executable, "-c", script], timeout=30, check=False)
    assert result.returncode == -signal.SIGKILL
    target = polaris.load_table("live." + name)
    assert len(target.scan().to_arrow()) == 1 + after
    assert not any(k.startswith("stage_") for k in target.refs())
    write(polaris, name, 2, "retry")
    assert sorted(
        polaris.load_table("live." + name).scan().to_arrow()["value"].to_pylist()
    ) == [1, 2]


@pytest.mark.polaris
@pytest.mark.parametrize("group", [False, True])
def test_upserts(polaris, tmp_path, services, group):
    name = "live.pieces" if group else "live.customers"
    options = "key: [id, piece], replace_by: id" if group else "key: id"
    doc = pipeline.compile_graph(
        pipeline.parse(f"""
collect:
  source: data.csv
serve:
  {name}: {{from: source, mode: upsert, {options}}}
""")
    )

    def put(rows):
        (tmp_path / "data.csv").write_text("id,piece,value\n" + rows)

    def target():
        return polaris.load_table(name)

    put("1,1,a\n2,1,b\n" + ("1,2,c\n" if group else ""))
    execute(doc, tmp_path, "first")
    first = target().current_snapshot().snapshot_id
    put("1,1,new\n3,1,d\n")
    _, _, endpoint, key, secret, _ = services
    store = fs.S3FileSystem(
        access_key=key,
        secret_key=secret,
        region="us-east-1",
        endpoint_override=endpoint.removeprefix("http://"),
        scheme="http",
    )

    def objects():
        return {
            x.path: (x.size, x.mtime_ns)
            for x in store.get_file_info(fs.FileSelector("warehouse", recursive=True))
        }

    def state():  # The first load has left the lock of the table there.
        return {
            p: (p.stat().st_size, p.stat().st_mtime_ns)
            for p in (tmp_path / ".icebrewer").rglob("*")
        }

    before = objects(), state()
    info = preview.verify(doc, tmp_path, tmp_path)["targets"][name]
    assert info["updated"] == info["inserted"] == 1 and info["deleted"] == int(group)
    assert before == (objects(), state())  # A check writes nothing.
    execute(doc, tmp_path, "second")
    assert target().scan().to_arrow().sort_by("id")["value"].to_pylist() == [
        "new",
        "b",
        "d",
    ]
    second = target().current_snapshot().snapshot_id
    execute(doc, tmp_path, "noop")
    assert target().current_snapshot().snapshot_id == second
    storage.rollback(polaris, name, first)
    execute(doc, tmp_path, "second")
    assert target().current_snapshot().snapshot_id == first
    execute(doc, tmp_path, "fresh")
    assert len(target().scan().to_arrow()) == 3


@pytest.mark.polaris
def test_files(polaris, tmp_path):
    def graph(names):
        loads = "".join(
            f"  live.{name}: {{from: source, mode: append}}\n" for name in names
        )
        return pipeline.compile_graph(
            pipeline.parse(
                "collect:\n  source: {path: '*.csv', only_new: true}\nserve:\n" + loads
            )
        )

    (tmp_path / "a.csv").write_text("id\n1\n")
    execute(graph(["primary"]), tmp_path, "first")
    (tmp_path / "b.csv").write_text("id\n2\n")
    doc = graph(["primary", "secondary"])
    execute(doc, tmp_path, "second")
    execute(doc, tmp_path, "again")
    for name in ("primary", "secondary"):
        table = polaris.load_table("live." + name)
        assert sorted(table.scan().to_arrow()["id"].to_pylist()) == [1, 2]
        assert len(table.snapshots()) == (2 if name == "primary" else 1)


@pytest.mark.polaris
def test_chain(polaris, tmp_path):
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    raw = tmp_path / "raw.yaml"
    raw.write_text(
        "collect:\n  source: orders.csv\nserve:\n  live.raw: {from: source, mode: append}\n"
    )
    jobs.apply(tmp_path, raw)
    child = tmp_path / "child.yaml"
    child.write_text("""after: [raw]
collect:
  source: {table: live.raw}
transform:
  valid: {from: source, filter: id > 1}
serve:
  live.child: {from: valid, mode: overwrite}
""")
    jobs.apply(tmp_path, child)
    assert "child" in jobs.run(tmp_path, "raw", "chain")["downstream"]
    table = polaris.load_table("live.child")
    assert table.scan().to_arrow().to_pylist() == [{"id": 2}]
    assert (
        str(polaris.load_table("live.raw").current_snapshot().snapshot_id)
        in table.current_snapshot().summary["source-snapshots"]
    )


@pytest.mark.polaris
@pytest.mark.mysql
def test_mysql_to_polaris(polaris, mysql, tmp_path):
    with mysql.cursor() as cur:
        cur.execute("CREATE TABLE orders(id BIGINT, quantity INT)")
        cur.execute("INSERT INTO orders VALUES (1,2),(2,3)")
    doc = pipeline.compile_graph(
        pipeline.parse("""
collect:
  orders: {connection: live, table: orders}
transform:
  totals:
    from: orders
    sql: SELECT id, quantity * 10 AS amount FROM orders
serve:
  live.totals: {from: totals, mode: append}
""")
    )
    execute(doc, tmp_path, "orders")
    assert polaris.load_table("live.totals").scan().to_arrow().sort_by(
        "id"
    ).to_pylist() == [{"id": 1, "amount": 20}, {"id": 2, "amount": 30}]


@pytest.mark.polaris
def test_existing_table(polaris):
    polaris.create_namespace_if_not_exists("live")
    data = pa.table({"id": [1], "value": [1]})
    table = polaris.create_table("live.existing", data.schema)
    table.append(data)
    pending = []
    for run in ("a", "b"):
        write(polaris, "existing", 1, run, "upsert", pending, key="id")
    pending[0]()
    write(polaris, "existing", 1, "next", "upsert", key="id")
    with pytest.raises(ValueError, match="conflict"):
        pending[1]()
    target = polaris.load_table("live.existing")
    assert len(target.snapshots()) == 1 and len(target.refs()) == 3


@pytest.mark.polaris
def test_initial_empty_upsert_and_guard_destinations(polaris):
    target = "live.bootstrap"
    step = {"table": target, "mode": "upsert", "key": "id"}
    data = pa.table({"id": [1], "value": [1]})

    def check_guards():
        table = polaris.load_table(target)
        tags = {
            k: v.snapshot_id
            for k, v in table.refs().items()
            if k.startswith("icebrewer_guard")
        }
        assert len(tags) == 2 and set(tags.values()) == {
            table.current_snapshot().snapshot_id
        }
        return table

    storage.load(polaris, step, data.slice(0, 0), "first", {}, lambda *_: None)
    first = check_guards().current_snapshot().snapshot_id
    write(polaris, "bootstrap", 2, "second", "upsert", key="id")
    second = check_guards().current_snapshot().snapshot_id
    assert first != second
    write(polaris, "bootstrap", 2, "noop", "upsert", key="id")
    assert check_guards().current_snapshot().snapshot_id == second
    storage.rollback(polaris, target, first)
    for run in ("first", "noop", "second"):
        write(polaris, "bootstrap", 3, run, "upsert", key="id")
        assert check_guards().current_snapshot().snapshot_id == first
