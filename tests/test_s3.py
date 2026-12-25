"""Exercise the real SDK against a loopback-only fake S3 service."""

import gzip
import io
import threading
import unicodedata
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import pyarrow as pa
import pyarrow.orc as orc
import pyarrow.parquet as pq
import pytest

from icebrewer import engine, pipeline, preview, s3, storage


@pytest.fixture
def bucket(tmp_path, monkeypatch):
    pytest.importorskip("botocore")
    empty = tmp_path / "empty"
    empty.touch()
    for key in (
        "AWS_PROFILE",
        "AWS_DEFAULT_PROFILE",
        "AWS_SESSION_TOKEN",
        "AWS_ENDPOINT_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in dict(
        AWS_CONFIG_FILE=str(empty),
        AWS_SHARED_CREDENTIALS_FILE=str(empty),
        AWS_EC2_METADATA_DISABLED="true",
        AWS_ACCESS_KEY_ID="testing",
        AWS_SECRET_ACCESS_KEY="private-test-value",
        AWS_DEFAULT_REGION="us-east-1",
        NO_PROXY="127.0.0.1",
    ).items():
        monkeypatch.setenv(key, value)
    objects = {}
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, data, status=200, tag=None):
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            if tag:
                self.send_header("ETag", tag)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def do_GET(self):
            url = urlsplit(self.path)
            name, _, key = unquote(url.path).lstrip("/").partition("/")
            params = parse_qs(url.query)
            calls.append((self.command, key))
            if name == "missing":
                return self.reply(b"<Error><Code>NoSuchBucket</Code></Error>", 404)
            if name == "denied":
                return self.reply(
                    b"<Error><Code>AccessDenied</Code><Message>private-test-value</Message></Error>",
                    403,
                )
            if name in ("wrong-secret", "wrong-key"):
                code = (
                    "SignatureDoesNotMatch"
                    if name == "wrong-secret"
                    else "InvalidAccessKeyId"
                )
                return self.reply(f"<Error><Code>{code}</Code></Error>".encode(), 403)
            if "list-type" in params:
                start = int(params.get("continuation-token", [0])[0])
                keys = sorted(k for k in objects if k.startswith(params.get("prefix", [""])[0]))
                root = ET.Element("ListBucketResult")
                for k in keys[start : start + 1000]:
                    row = ET.SubElement(root, "Contents")
                    ET.SubElement(row, "Key").text = k
                    ET.SubElement(row, "Size").text = str(len(objects[k][0]))
                    ET.SubElement(row, "ETag").text = objects[k][1]
                more = start + 1000 < len(keys)
                ET.SubElement(root, "IsTruncated").text = str(more).lower()
                if more:
                    ET.SubElement(root, "NextContinuationToken").text = str(
                        start + 1000
                    )
                return self.reply(ET.tostring(root))
            if key not in objects:
                return self.reply(b"<Error><Code>NoSuchKey</Code></Error>", 404)
            data, etag = objects[key]
            if self.command == "GET" and self.headers.get("If-Match") != etag:
                return self.reply(
                    b"<Error><Code>PreconditionFailed</Code></Error>", 412
                )
            if self.command == "GET" and (span := self.headers.get("Range")):
                first, last = map(int, span.removeprefix("bytes=").split("-"))
                calls[-1] += (last - first + 1,)
                return self.reply(data[first : last + 1], 206, etag)
            return self.reply(data, tag=etag)

        do_HEAD = do_GET

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setenv(
            "AWS_ENDPOINT_URL_S3", f"http://127.0.0.1:{server.server_port}"
        )
        thread = threading.Thread(
            target=server.serve_forever, kwargs=dict(poll_interval=0.02)
        )
        thread.start()
        try:
            yield objects, calls
        finally:
            server.shutdown()
            thread.join()


def doc(path):
    return pipeline.compile_graph(
        pipeline.parse(f"""
collect:
  orders:
    path: '{path}'
    only_new: true
serve:
  sales.orders: {{from: orders, mode: append}}
""")
    )


def test_incremental(bucket, tmp_path):
    objects, calls = bucket
    objects["sales/주문.csv.gz"] = (gzip.compress("id,item\n1,우유\n".encode()), '"a"')
    job = doc("s3://orders/sales/*.csv.gz")
    report = preview.verify(job, tmp_path, tmp_path, 1)
    assert report["ok"], report
    assert report["targets"]["sales.orders"]["preview"] == [dict(id=1, item="우유")]
    engine.execute(job, tmp_path)
    calls.clear()
    result = engine.execute(job, tmp_path)
    assert result["steps"]["publish"]["outcome"] == "no_new_files"
    assert calls == [("GET", "")]
    objects["sales/주문.csv.gz"] = (objects["sales/주문.csv.gz"][0], '"b"')
    with pytest.raises(ValueError, match="changed"):
        engine.execute(job, tmp_path)
    assert len(storage.catalog(tmp_path).load_table("sales.orders").snapshots()) == 1


def test_paging_and_race(bucket):
    objects, calls = bucket
    for i in range(1002):
        objects[f"sales/{i:04}.csv"] = (b"id\n1\n", '"a"')
    objects["sales/nested/file.csv"] = (b"id\n1\n", '"a"')
    files = s3.objects("s3://orders/sales/*.csv")
    assert len(calls) == 2 and len(files) == 1002 and files[-1].key == "sales/1001.csv"
    objects[files[0].key] = (b"id\n2\n", '"b"')
    with pytest.raises(ValueError, match="changed"):
        files[0].read_bytes()


@pytest.mark.parametrize(
    "name,error", [("denied", "access denied"), ("missing", "not found")]
)
def test_errors(bucket, tmp_path, name, error):
    job = doc(f"s3://{name}/sales/*.csv")
    with pytest.raises(ValueError, match=error) as exc:
        engine.execute(job, tmp_path)
    assert "private-test-value" not in str(exc.value)


@pytest.mark.parametrize(
    "path",
    [
        "s3://user:private-test-value@orders/a.csv",
        "s3://orders/a.csv?X-Amz-Signature=private-test-value",
    ],
)
def test_no_yaml_credentials(path):
    with pytest.raises(ValueError, match="credentials") as exc:
        doc(path)
    assert "private-test-value" not in str(exc.value)


@pytest.mark.parametrize("ext", ["orc", "parquet", "jsonl", "avro"])
def test_single_object(bucket, tmp_path, ext):
    objects, calls = bucket
    buf = io.BytesIO()
    data = pa.table({"id": [1, 2]})
    if ext == "orc":
        orc.write_table(data, buf)
    elif ext == "parquet":
        pq.write_table(data, buf)
    elif ext == "avro":
        avro = pytest.importorskip("fastavro")
        avro.writer(
            buf,
            {
                "type": "record",
                "name": "Order",
                "fields": [{"name": "id", "type": "long"}],
            },
            data.to_pylist(),
        )
    else:
        buf.write(b'{"id":1}\n{"id":2}\n')
    key = "sales/file." + ext
    objects[key] = (buf.getvalue(), '"a"')
    job = doc("s3://orders/" + key)
    assert (
        preview.verify(job, tmp_path, tmp_path, 1)["targets"]["sales.orders"][
            "incoming"
        ]
        == 1
    )
    engine.execute(job, tmp_path)
    del objects[key]
    assert (
        engine.execute(job, tmp_path)["steps"]["publish"]["outcome"] == "no_new_files"
    )
    assert (
        storage.catalog(tmp_path)
        .load_table("sales.orders")
        .scan()
        .to_arrow()
        .to_pylist()
        == data.to_pylist()
    )


def test_reject_yaml_credentials_before_registration(tmp_path):
    from icebrewer import jobs, server

    path = tmp_path / "orders.yaml"
    path.write_text(
        "collect:\n  orders:\n    path: s3://orders/a.csv\n    aws_secret_access_key: private-test-value\n"
    )
    for func in [
        lambda: jobs.apply(tmp_path, path),
        lambda: server.request(path, "open", {}, tmp_path),
    ]:
        with pytest.raises(ValueError, match="Unexpected field") as exc:
            func()
        assert "private-test-value" not in str(exc.value)
    assert not jobs.listing(tmp_path)


def test_profile(bucket, tmp_path, monkeypatch):
    objects, _ = bucket
    objects["sales/test.csv"] = (b"id\n1\n", '"one"')
    from botocore import configloader

    # Leave the two test files empty. Supply the profile only in memory.
    monkeypatch.setattr(
        configloader,
        "raw_config_parse",
        lambda *a, **kw: {
            "test": {
                "aws_access_key_id": "testing",
                "aws_secret_access_key": "private-test-value",
            }
        },
    )
    monkeypatch.delenv("AWS_ACCESS_KEY_ID")
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY")
    monkeypatch.setenv("AWS_PROFILE", "test")
    result = engine.execute(doc("s3://orders/sales/test.csv"), tmp_path)
    assert "private-test-value" not in str(result)
    assert result["steps"]["publish"]["committed"] == 1


def test_s3_union_upsert_receipts(bucket, tmp_path):
    objects, _ = bucket
    buf = io.BytesIO()
    orc.write_table(pa.table({"id": [1], "qty": [2]}), buf)
    objects["orders/first.orc"] = (buf.getvalue(), '"one"')
    (tmp_path / "a.csv.gz").write_bytes(gzip.compress(b"id;qty\n2;3\n"))
    graph = pipeline.compile_graph(
        pipeline.parse("""
collect:
  local: {path: '*.csv.gz', delimiter: ';', only_new: true}
  remote: {path: 's3://orders/orders/*.orc', only_new: true}
transform:
  combined: {union: [local, remote]}
serve:
  sales.orders: {from: combined, mode: upsert, key: id, check: {range: {qty: [0, 10]}}}
""")
    )

    def verify():
        return preview.verify(graph, tmp_path, tmp_path)["targets"]["sales.orders"]

    assert verify()["inserted"] == 2
    assert not (tmp_path / ".icebrewer").exists()
    engine.execute(graph, tmp_path)
    objects["orders/same.orc"] = (buf.getvalue(), '"two"')
    assert verify()["unchanged"] == 1
    engine.execute(graph, tmp_path)
    assert verify()["status"] == "no_new_files"
    assert len(storage.catalog(tmp_path).load_table("sales.orders").snapshots()) == 1
    (tmp_path / "b.csv.gz").write_bytes(gzip.compress(b"id;qty\n1;9\n"))
    assert verify()["updated"] == 1
    engine.execute(graph, tmp_path)
    assert verify()["status"] == "no_new_files"
    assert sorted(
        storage.catalog(tmp_path)
        .load_table("sales.orders")
        .scan()
        .to_arrow()["qty"]
        .to_pylist()
    ) == [3, 9]


@pytest.mark.parametrize("name", ["ReadTimeoutError", "ConnectionClosedError"])
def test_a_dropped_connection_is_a_failed_request(name):
    errors = pytest.importorskip("botocore.exceptions")

    def call():
        raise getattr(errors, name)(endpoint_url="http://127.0.0.1")

    with pytest.raises(ValueError, match="S3 request failed"):
        s3.request(call)


def test_names_uploaded_from_a_mac(bucket):
    objects, _ = bucket
    plain, decomposed = "매출/매출_1.csv", unicodedata.normalize("NFD", "매출/매출_2.csv")
    for key in (plain, decomposed):
        objects[key] = (b"id\n1\n", '"a"')
    both = [decomposed, plain]
    for pattern in ("매출/매출_*.csv", "매출/매?_*.csv", "매출/[매]출_?.csv", "**/*.csv"):
        assert [o.key for o in s3.objects(f"s3://orders/{pattern}")] == both
    (only,) = s3.objects("s3://orders/매출/매출_2.csv")
    assert only.key == decomposed and only.read_bytes() == b"id\n1\n"


def test_a_key_composed_in_one_part_and_decomposed_in_another(bucket):
    objects, calls = bucket
    # aws s3 cp takes the folder as typed and the file name from the Mac.
    key = "매출/" + unicodedata.normalize("NFD", "판매_1.csv")
    objects[key] = (b"id\n1\n", '"a"')
    for pattern in ("매출/판매_1.csv", "매출/판매_*.csv", "매출/판*"):
        assert [o.key for o in s3.objects(f"s3://orders/{pattern}")] == [key]
    del calls[:]
    assert s3.objects("s3://orders/" + key)[0].key == key and len(calls) == 1
    deep = "in/가/나/다/라/마/" + unicodedata.normalize("NFD", "바.csv")
    objects[deep] = (b"id\n1\n", '"a"')
    for pattern in ("in/가/나/다/라/마/바.csv", "in/가/나/다/라/마/*"):
        del calls[:]
        assert [o.key for o in s3.objects(f"s3://orders/{pattern}")] == [deep]
        assert len(calls) <= 6


@pytest.mark.parametrize("name", ["wrong-secret", "wrong-key"])
def test_wrong_credentials_are_refused_alike(bucket, name):
    for key in ("one.csv", "*.csv"):
        with pytest.raises(ValueError, match="S3 access denied"):
            s3.objects(f"s3://{name}/{key}")


def test_only_the_start_of_a_large_object_is_fetched(bucket, tmp_path, monkeypatch):
    from icebrewer import head

    objects, calls = bucket
    monkeypatch.setattr(s3, "PART", 1000)
    monkeypatch.setattr(head, "SAMPLE", 500)
    text = b"id,name\n" + b"".join(b"%d,name %d\n" % (i, i) for i in range(20_000))
    objects["a.csv"] = (text, '"a"')
    step = dict(type="file", path="s3://orders/a.csv")
    assert head.read(step, tmp_path, 10)["id"].to_pylist() == list(range(10))
    # The buffer hands a large read through, so ask for no more than it holds.
    fetched = [call[2] for call in calls if len(call) == 3]
    assert fetched and sum(fetched) <= head.BLOCK

    item = s3.objects("s3://orders/a.csv")[0]
    objects["a.csv"] = (text, '"b"')
    with pytest.raises(ValueError, match="changed while reading"):
        head.parse(item, 10)

    out = io.BytesIO()
    pq.write_table(pa.table({"id": range(200_000)}), out, row_group_size=20_000)
    objects["a.parquet"] = (out.getvalue(), '"p"')
    calls.clear()
    step = dict(type="file", path="s3://orders/a.parquet")
    assert head.read(step, tmp_path, 10)["id"].to_pylist() == list(range(10))
    assert sum(c[2] for c in calls if len(c) == 3) < len(out.getvalue()) / 2
