"""What the database step of the editor shows about reading changed rows."""

from contextlib import suppress
from datetime import timedelta

import pyarrow as pa

from . import database, incremental, preview

ASKED = ("connection", "table", "query", "row_limit")


def kind(dtype):
    if pa.types.is_integer(dtype):
        return "int"
    if pa.types.is_date(dtype):
        return "date"
    if pa.types.is_timestamp(dtype):
        return "zoned" if dtype.tz else "naive"
    return None


def overlap(source, mode, type_):
    """The seconds which a run reads again before the mark, for late rows."""
    if type_ == "int":
        return 0
    if source.get("overlap") is not None:
        length = timedelta(seconds=incremental.seconds(source["overlap"]))
    else:
        length = incremental.DEFAULT_OVERLAP if mode == "upsert" else timedelta()
    if type_ == "date":
        length = timedelta(days=-(-length // timedelta(days=1)))
    return int(length.total_seconds())


def view(root, steps, key):
    """The columns which rows can be read by, and how far the table was read.

    Each part is left out where it cannot be had: a preview says what is wrong.
    """
    source = steps[key]
    found = {"columns": [], "until": None, "type": None, "mode": None, "overlap": 0}
    # A graph which is being drawn may lack an input or a table.
    with suppress(Exception):
        target = incremental.loads(steps, key)[0]
        found["mode"] = steps[target].get("mode")
        cat = preview.readonly(root)
        table = steps[target]["table"]
        if cat and cat.table_exists(table):
            mark = incremental.look_back(cat.load_table(table))[2]
            if mark:
                found.update(until=mark["value"], type=mark["type"])
                found["overlap"] = overlap(source, found["mode"], mark["type"])
    with suppress(Exception):
        step = {k: v for k, v in source.items() if k in ASKED and v != ""}
        # No row is read: the schema of the answer alone is wanted.
        schema = database.read(step, 0).schema
        found["columns"] = [
            {"name": f.name, "kind": kind(f.type)} for f in schema if kind(f.type)
        ]
    return found
