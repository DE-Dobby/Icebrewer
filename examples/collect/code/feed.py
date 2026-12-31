"""A feed which gives its latest items. It takes no position: each run reads all
of it, and upsert by the ID keeps each item once."""

import json
import urllib.request

import pyarrow as pa

ITEMS = pa.schema(
    [("id", pa.int64()), ("amount", pa.string()), ("changes", pa.int64()),
     ("updated_at", pa.string())]
)


def collect(*, news):
    with urllib.request.urlopen(news, timeout=20) as answer:
        yield pa.Table.from_pylist(json.load(answer)["items"], schema=ITEMS)
