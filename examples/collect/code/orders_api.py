"""Orders of a shop's REST API, in pages, changed since a time."""

import json
import urllib.request
from datetime import datetime, timedelta

import pyarrow as pa
from icebrewer import Position

ORDERS = pa.schema(
    [("id", pa.int64()), ("amount", pa.string()), ("changes", pa.int64()),
     ("updated_at", pa.string())]
)


def get(address, **query):
    asked = "&".join(f"{k}={v}" for k, v in query.items())
    with urllib.request.urlopen(f"{address}?{asked}", timeout=20) as answer:
        return json.load(answer)


def minutes_before(text, minutes):
    when = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    return (when - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def collect(position=None, *, shop):
    since = position or "1970-01-02T00:00:00Z"
    newest, page = since, 1
    while page:
        # Five minutes back, for rows which were saved late.
        answer = get(shop, updated_since=minutes_before(since, 5), page=page)
        yield pa.Table.from_pylist(answer["items"], schema=ORDERS)
        newest = max([newest, *(item["updated_at"] for item in answer["items"])])
        page = answer["next_page"]
    yield Position(newest, label=f"orders up to {newest}")
