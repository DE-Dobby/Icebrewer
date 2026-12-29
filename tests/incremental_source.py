"""A source table in memory, read with the same bounds as a database is.

Everything but the SQL is the product's own: what it reads, the mark, the
commit. The SQL is tried in test_incremental_postgres.py and _mysql.py.
"""

from datetime import date, datetime, timedelta

import pyarrow as pa

from icebrewer import database, jobs, storage

KINDS = {int: "int", date: "date", datetime: "naive"}


class Source:
    def __init__(self, monkeypatch, root, **columns):
        self.root = root
        self.schema = pa.schema(list(columns.items()))
        self.rows = {}
        self.reads = []  # The ids of each read.
        self.after_read = None
        monkeypatch.setattr(database, "read", self.read)

    def put(self, id, **values):
        self.rows[id] = dict(self.rows.get(id, {}), id=id, **values)

    def read(self, step, sample=None, **_):
        rows = [dict(r) for r in self.rows.values()]
        plan = step.get("_incremental")
        if plan:
            column = plan.column
            columns = {}
            for field in self.schema:
                t = field.type
                columns[field.name] = (
                    "int"
                    if pa.types.is_integer(t)
                    else "date"
                    if pa.types.is_date(t)
                    else ("zoned" if t.tz else "naive")
                    if pa.types.is_timestamp(t)
                    else None
                )

            def measure(_):
                values = [r[column] for r in rows if r[column] is not None]
                return max(values, default=None), len(rows) - len(values)

            low, compare, high = plan.bounds(columns, measure)
            rows = [
                r
                for r in rows
                if high is not None
                and r[column] <= high
                and (
                    low is None
                    or (r[column] >= low if compare == ">=" else r[column] > low)
                )
            ]
        self.reads.append(sorted(r["id"] for r in rows))
        if self.after_read:
            self.after_read, then = None, self.after_read
            then()
        return pa.Table.from_pylist(rows[:sample], schema=self.schema)


def doc(extra="", *, mode="upsert", column="updated_at", transform="", source=""):
    key = ", key: id" if mode == "upsert" else ""
    start = "kept" if transform else "orders"
    return f"""collect:
  orders:
    connection: shop
    table: public.orders
    incremental: {column}
{source}{extra}{transform}serve:
  shop.orders: {{from: {start}, mode: {mode}{key}}}
"""


def write(root, text, name="orders.yaml"):
    path = root / name
    path.write_text(text)
    return path


def table(root, name="shop.orders"):
    return storage.catalog(root).load_table(name)


def loaded(root, name="shop.orders"):
    """The rows of the table, in the order of their ids."""
    return sorted(table(root, name).scan().to_arrow().to_pylist(), key=lambda r: r["id"])


def mark(root, name="shop.orders"):
    from icebrewer import incremental

    found = incremental.look_back(table(root, name))[2]
    return found and found["value"]


def run(root, path, **options):
    result = jobs.run(root, path, **options)
    return next(v for v in result["steps"].values() if v.get("table"))


NOON = datetime(2025, 3, 1, 12)
MINUTE = timedelta(minutes=1)
