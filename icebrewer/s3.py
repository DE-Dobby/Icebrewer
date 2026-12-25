"""S3 file inputs. No connection settings are taken from the document."""

import fnmatch
import glob
import io
import itertools
import math
import os
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache

from . import connections, memory
from .state import nfc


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
        # A list such as {md,txt} where the bucket stands. In a key, braces
        # are read as part of the name.
        listed = re.match(r"s3://(?![^/]*@)[^/?]*?(\{[^{}@]*,[^{}@]*\})", uri)
        if listed:
            raise ValueError(
                f"A list in braces such as {listed[1]} cannot name several "
                "buckets or take the place of the key. Write s3://bucket/key "
                "with one bucket, and make a file step for each name"
            )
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
        # A timeout or a dropped connection carries response=None.
        code = (getattr(exc, "response", None) or {}).get("Error", {}).get("Code")
        # A listing names a wrong key or secret, where one object only says 403.
        if code in ("403", "AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch"):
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

    def read_bytes(self):
        memory.check(extra_bytes=self.size)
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

    def open(self, mode="rb"):
        """A file which fetches only the parts that are read."""
        return io.BufferedReader(Part(self), PART)


# What one request fetches when only the start of an object is wanted.
PART = 1024 * 1024


class Part(io.RawIOBase):
    def __init__(self, item):
        self.item, self.at, self.whole = item, 0, None

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.at

    def seek(self, offset, whence=0):
        self.at = max(0, offset + (0, self.at, self.item.size)[whence])
        return self.at

    def readinto(self, buffer):
        item = self.item
        end = min(self.at + len(buffer), item.size)
        if end <= self.at:
            return 0
        if self.whole is None:
            raw = self.fetch(end)
        if self.whole is not None:
            raw = self.whole[self.at : end]
        buffer[: len(raw)] = raw
        self.at = end
        return len(raw)

    def fetch(self, end):
        item = self.item
        response = request(
            item.sdk.get_object,
            Bucket=item.bucket,
            Key=item.key,
            IfMatch=item.etag,
            Range=f"bytes={self.at}-{end - 1}",
        )
        body = response["Body"]
        try:
            raw = request(body.read)
            memory.check()
        finally:
            body.close()
        # A store which knows no ranges answers with the whole object.
        if len(raw) == item.size:
            self.whole = raw
        elif len(raw) != end - self.at:
            raise ValueError("S3 object changed while reading")
        if response.get("ETag") != item.etag:
            raise ValueError("S3 object changed while reading")
        return raw


def spellings(text):
    """A path as written, and with each part composed or decomposed. A Mac
    uploads Korean and accented names decomposed, a job file or a folder typed by
    hand holds them composed, and S3 compares bytes. None where that is more
    than 16 ways."""
    parts = [
        dict.fromkeys([part, nfc(part), unicodedata.normalize("NFD", part)])
        for part in text.split("/")
    ]
    if math.prod(map(len, parts)) > 16:
        return None
    return ["/".join(choice) for choice in itertools.product(*parts)]


def match(key, pattern):
    # '*' stays within a path component. '**' may span zero or more. As for
    # local files, only a pattern which begins with a dot finds a hidden name.
    parts = nfc(key).split("/")
    tokens = nfc(pattern).split("/")

    @lru_cache(None)
    def visit(i, j):
        if j == len(tokens):
            return i == len(parts)
        if tokens[j] == "**":
            return visit(i, j + 1) or (
                i < len(parts) and not parts[i].startswith(".") and visit(i + 1, j)
            )
        return (
            i < len(parts)
            and (tokens[j].startswith(".") or not parts[i].startswith("."))
            and fnmatch.fnmatchcase(parts[i], tokens[j])
            and visit(i + 1, j + 1)
        )

    return visit(0, 0)


def objects(uri):
    bucket, pattern = split(uri)
    sdk = connections.aws(bucket) or client()
    literal = not glob.has_magic(pattern)
    if literal:
        keys = spellings(pattern)
        for key in keys or [pattern]:
            try:
                info = request(sdk.head_object, Bucket=bucket, Key=key)
            except FileNotFoundError:
                continue
            return [Object(bucket, key, info["ETag"], info["ContentLength"], sdk)]
        # HEAD returns the same 404 for a deleted key and missing bucket.
        request(sdk.list_objects_v2, Bucket=bucket, Prefix=pattern, MaxKeys=1)
        if keys:
            return []
    prefix = re.split(r"[*?\[]", pattern, maxsplit=1)[0]
    prefixes = spellings(prefix)
    if not prefixes:
        # Too many ways: list what they all begin with, unless that is all of
        # the bucket.
        whole = [prefix, nfc(prefix), unicodedata.normalize("NFD", prefix)]
        shared = os.path.commonprefix(whole)
        prefixes = [shared] if shared else dict.fromkeys(whole)
    found = {}
    for prefix in prefixes:
        args = dict(Bucket=bucket, Prefix=prefix)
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
