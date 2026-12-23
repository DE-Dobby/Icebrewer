"""S3 file inputs. No connection settings are taken from the document."""

import fnmatch
import glob
import re
from dataclasses import dataclass, field
from functools import lru_cache

from . import connections, memory


def split(uri):
    bucket, sep, key = uri[5:].partition("/")
    if (
        not uri.startswith("s3://")
        or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
        or not sep
        or not key
        or "#" in key
        or re.search(r"\?[^/]*=", key)
        or any(ord(c) < 32 for c in uri)
    ):
        raise ValueError(
            "Expected s3://bucket/key without credentials or query parameters"
        )
    return bucket, key


def client(profile=None):
    try:
        from botocore.session import Session
    except ImportError:
        raise ValueError("Install icebrewer[s3] to read S3 files") from None
    try:
        session = Session(profile=profile) if profile else Session()
        chain = session.get_component("credential_provider")
        # Do not fall back to instance metadata or container endpoints.
        chain.providers = [
            p
            for p in chain.providers
            if p.METHOD in {"env", "shared-credentials-file", "config-file"}
        ]
        return session.create_client("s3")
    except Exception:
        raise ValueError("Check the AWS environment or profile") from None


def request(call, **kwargs):
    # SDK diagnostics can contain signed URLs or authentication headers.
    try:
        return call(**kwargs)
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code")
        if code in ("403", "AccessDenied"):
            raise ValueError("S3 access denied") from None
        if code in ("NoSuchBucket", "NoSuchKey", "404", "NotFound"):
            raise FileNotFoundError("S3 bucket or object not found") from None
        if code in ("PreconditionFailed", "412"):
            raise ValueError("S3 object changed while reading") from None
        raise ValueError(
            "S3 request failed. Check the endpoint and AWS profile"
        ) from None


@dataclass(frozen=True)
class Object:
    bucket: str
    key: str
    etag: str
    size: int
    sdk: object = field(compare=False, repr=False)

    def __str__(self):
        return f"s3://{self.bucket}/{self.key}"

    def resolve(self):
        return str(self)

    @property
    def identity(self):
        return f"etag:{self.etag}:{self.size}"

    def read_bytes(self, *, sampled_parquet=False):
        memory.check(extra_bytes=0 if sampled_parquet else self.size)
        response = request(
            self.sdk.get_object, Bucket=self.bucket, Key=self.key, IfMatch=self.etag
        )
        body = response["Body"]
        try:
            raw = request(body.read)
            memory.check()
        finally:
            body.close()
        if response.get("ETag") != self.etag or len(raw) != self.size:
            raise ValueError("S3 object changed while reading")
        return raw


def match(key, pattern):
    # '*' stays within a path component. '**' may span zero or more.
    parts = key.split("/")
    tokens = pattern.split("/")

    @lru_cache(None)
    def visit(i, j):
        if j == len(tokens):
            return i == len(parts)
        if tokens[j] == "**":
            return visit(i, j + 1) or (i < len(parts) and visit(i + 1, j))
        return (
            i < len(parts)
            and fnmatch.fnmatchcase(parts[i], tokens[j])
            and visit(i + 1, j + 1)
        )

    return visit(0, 0)


def objects(uri):
    bucket, pattern = split(uri)
    sdk = connections.aws(bucket) or client()
    if not glob.has_magic(pattern):
        try:
            info = request(sdk.head_object, Bucket=bucket, Key=pattern)
        except FileNotFoundError:
            # HEAD returns the same 404 for a deleted key and missing bucket.
            request(sdk.list_objects_v2, Bucket=bucket, Prefix=pattern, MaxKeys=1)
            return []
        return [Object(bucket, pattern, info["ETag"], info["ContentLength"], sdk)]
    prefix = re.split(r"[*?\[]", pattern, maxsplit=1)[0]
    args = dict(Bucket=bucket, Prefix=prefix)
    found = {}
    while True:
        memory.check()
        page = request(sdk.list_objects_v2, **args)
        for item in page.get("Contents", []):
            key = item["Key"]
            if not key.endswith("/") and match(key, pattern):
                found[key] = Object(bucket, key, item["ETag"], item["Size"], sdk)
        if not page.get("IsTruncated"):
            break
        token = page.get("NextContinuationToken")
        if not token or token == args.get("ContinuationToken"):
            raise ValueError("Incomplete S3 listing")
        args["ContinuationToken"] = token
    return [found[k] for k in sorted(found)]
