import json
import math
import signal
import struct
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import Thread

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import engine, export, jobs, preview, server, storage, table_step
from icebrewer.lineage import run as lineage
from icebrewer.pipeline import compile_graph, parse, render
from icebrewer.server import request
from previews import previewed

UTC = timezone.utc
EPOCH = datetime(1970, 1, 1)
NAME = "shop.orders"


def pipeline(path, target="", mode="append", name=NAME, extra=""):
    text = f"collect:\n  src: {path}\n{extra}serve:\n  {name}:\n"
    text += f"    from: src\n    mode: {mode}\n"
    return text + "".join(f"    {line}\n" for line in target.splitlines())


def run(root, text, job="job"):
    (root / f"{job}.yaml").write_text(text)
    return jobs.run(root, root / f"{job}.yaml")


def parquet(root, data, name="a.parquet"):
    pq.write_table(data, root / name)
    return name


def load(root, name=NAME):
    return storage.catalog(root).load_table(name)


def rows(root, name=NAME):
    return load(root, name).scan().to_arrow().to_pylist()


def files(table):
    """Each live data file with its partition record and rows in file order."""
    result = []
    for task in table.scan().plan_files():
        path = Path(task.file.file_path.removeprefix("file://"))
        data = pq.ParquetFile(path)
        codecs = {
            data.metadata.row_group(g).column(c).compression
            for g in range(data.num_row_groups)
            for c in range(data.metadata.num_columns)
        }
        partition = tuple(
            task.file.partition[i] for i in range(len(table.spec().fields))
        )
        result.append((path, partition, data.read().to_pylist(), codecs))
    return result


def warnings(result, step="publish"):
    return [
        w["kind"] for w in result["steps"][step].get("account", {}).get("warnings", [])
    ]


# Parsing

FULL = """collect:
  daily: o.csv
serve:
  shop.daily_orders:
    from: daily
    mode: upsert
    key: order_id
    columns:
      amount: {from: amt, type: "decimal(18,2)"}
      order_id: {required: true}
    skip: [memo]
    table:
      partition: [day(order_date)]
      sort: [order_id, amount desc]
      compression: zstd
"""


def test_keys_survive_the_editor_round_trip():
    graph = compile_graph(parse(FULL))
    step = graph["steps"]["publish"]
    assert step["columns"] == {
        "amount": {"from": "amt", "type": "decimal(18,2)"},
        "order_id": {"required": True},
    }
    assert step["skip"] == ["memo"]
    assert step["table_options"]["sort"] == ["order_id", "amount desc"]
    steps = compile_graph(parse(FULL), editor=True)["steps"]
    assert render(FULL, steps) == FULL
    assert compile_graph(parse(render("{}", steps)))["steps"] == graph["steps"]
    plain = compile_graph(parse(pipeline("a.csv")))["steps"]["publish"]
    assert not set(("columns", "skip", "table_options")) & set(plain)


@pytest.mark.parametrize(
    "target,message",
    [
        ("columns: {a: {type: integer}}", "Unknown type"),
        ('columns: {a: {type: "decimal(39,0)"}}', "Invalid type"),
        ('columns: {a: {type: "decimal(2,3)"}}', "Invalid type"),
        ("columns: {a: {name: b}}", "accepts from, type"),
        ("columns: {a: {required: 1}}", "true or false"),
        ("columns: {a: {}, A: {from: b}}", "Duplicate column"),
        ("columns: {a: {from: x}, b: {from: x}}", "Duplicate column source"),
        ("columns: {a: {from: x}}\nskip: [x]", "Duplicate column"),
        ("skip: [x, x]", "Duplicate column"),
        ("table: {partition: [bucket(a)]}", "Unknown partition"),
        ("table: {partition: [day(a), month(a)]}", "Duplicate partition"),
        ("table: {sort: [a, a desc]}", "Duplicate sort"),
        ("table: {compression: brotli}", "Unknown compression"),
        ("table: {location: x}", "accepts partition"),
    ],
)
def test_invalid_keys(target, message):
    with pytest.raises(ValueError, match=message.replace("(", r"\(")):
        compile_graph(parse(pipeline("a.csv", target)))


@pytest.mark.parametrize(
    "target,message",
    [
        ("skip: [missing]", "Unknown column missing"),
        ("columns: {x: {from: missing}}", "Unknown column missing"),
        ("columns: {b: {from: a}}", "Duplicate column name b"),
        ("columns: {B: {from: a}}", "Duplicate column name"),
        ("table: {partition: [day(nope)]}", "Unknown column nope"),
        ("table: {sort: [nope]}", "Unknown column nope"),
        ("table: {partition: [hour(d)]}", "Cannot partition"),
        ("table: {partition: [day(a)]}", "Cannot partition"),
        ("table: {partition: [f]}", "Cannot partition"),
    ],
)
def test_names_checked_against_data(tmp_path, target, message):
    parquet(
        tmp_path,
        pa.table({"a": [1], "b": [2], "d": [date(2026, 1, 1)], "f": [1.5]}),
    )
    text = pipeline("a.parquet", target)
    (tmp_path / "job.yaml").write_text(text)
    report = preview.run(tmp_path, tmp_path / "job.yaml", None)
    assert not report["ok"] and message in "".join(report["errors"])
    with pytest.raises(ValueError, match=message):
        run(tmp_path, text)
    assert not storage.catalog(tmp_path).table_exists(NAME)


# Conversion


def convert(values, source, target):
    return table_step.convert(
        "c", pa.chunked_array([pa.array(values, source)]), target
    ).to_pylist()


def f32(x):
    return struct.unpack("f", struct.pack("f", x))[0]


@pytest.mark.parametrize(
    "values,source,target,expected",
    [
        (["1", "-7", None, "007"], pa.string(), "long", [1, -7, None, 7]),
        ([2**31 - 1, -(2**31)], pa.int64(), "int", [2**31 - 1, -(2**31)]),
        (["9223372036854775807"], pa.string(), "long", [2**63 - 1]),
        ([-(2.0**63), 3.0, -0.0], pa.float64(), "long", [-(2**63), 3, 0]),
        ([Decimal("12.00")], pa.decimal128(10, 2), "int", [12]),
        ([0, 1], pa.int8(), "boolean", [False, True]),
        (["true", "False"], pa.string(), "boolean", [True, False]),
        (
            [0.1, 2.5, 76781.8],
            pa.float64(),
            "decimal(18,2)",
            [Decimal("0.10"), Decimal("2.50"), Decimal("76781.80")],
        ),
        ([0.1], pa.float32(), "decimal(10,3)", [Decimal("0.100")]),
        ([1e-7], pa.float32(), "decimal(10,7)", [Decimal("0.0000001")]),
        (
            ["12345678901234567890123456789012345678"],
            pa.string(),
            "decimal(38,0)",
            [Decimal("12345678901234567890123456789012345678")],
        ),
        (["1.500000000"], pa.string(), "decimal(4,2)", [Decimal("1.50")]),
        (["-0.00"], pa.string(), "decimal(2,2)", [Decimal("0.00")]),
        ([10**17], pa.int64(), "decimal(20,2)", [Decimal(10**17)]),
        ([3], pa.int32(), "double", [3.0]),
        ([2**24], pa.int64(), "float", [2.0**24]),
        (["0.1"], pa.string(), "float", [f32(0.1)]),
        (["1e-7", "2.50"], pa.string(), "double", [1e-7, 2.5]),
        ([0.5, None], pa.float64(), "float", [0.5, None]),
        (["2026-02-28", None], pa.string(), "date", [date(2026, 2, 28), None]),
        (
            ["2026-01-01 10:00:00.5", "2026-01-01T10:00"],
            pa.string(),
            "timestamp",
            [datetime(2026, 1, 1, 10, 0, 0, 500000), datetime(2026, 1, 1, 10)],
        ),
        (
            ["2026-01-01T09:00:00+09:00", "2025-12-31T23:00:00Z"],
            pa.string(),
            "timestamptz",
            [
                datetime(2026, 1, 1, tzinfo=UTC),
                datetime(2025, 12, 31, 23, tzinfo=UTC),
            ],
        ),
        ([datetime(2026, 1, 1)], pa.timestamp("s"), "date", [date(2026, 1, 1)]),
        ([date(1969, 1, 1)], pa.date32(), "timestamp", [datetime(1969, 1, 1)]),
        ([1, -2], pa.int64(), "string", ["1", "-2"]),
        ([0.1, float("nan")], pa.float64(), "string", ["0.1", "nan"]),
        ([0.1], pa.float32(), "string", ["0.1"]),
        ([Decimal("1.50")], pa.decimal128(5, 2), "string", ["1.50"]),
        ([True], pa.bool_(), "string", ["true"]),
        ([b"ok"], pa.binary(), "string", ["ok"]),
        (["é"], pa.string(), "binary", ["é".encode()]),
        ([None, None], pa.null(), "decimal(5,0)", [None, None]),
    ],
)
def test_conversion(values, source, target, expected):
    assert convert(values, source, target) == expected


@pytest.mark.parametrize(
    "values,source,target",
    [
        (["1.0"], pa.string(), "long"),
        ([" 1"], pa.string(), "long"),
        (["1_000"], pa.string(), "long"),
        ([""], pa.string(), "long"),
        (["9223372036854775808"], pa.string(), "long"),
        (["9" * 5000], pa.string(), "long"),
        ([2**63], pa.uint64(), "long"),
        ([2**31], pa.int64(), "int"),
        ([1.5], pa.float64(), "long"),
        ([2.0**63], pa.float64(), "long"),
        ([float("nan")], pa.float64(), "int"),
        ([2], pa.int64(), "boolean"),
        (["yes"], pa.string(), "boolean"),
        ([0.125], pa.float64(), "decimal(10,2)"),
        ([float("inf")], pa.float64(), "decimal(10,2)"),
        ([1000.0], pa.float64(), "decimal(5,2)"),
        (["1e3"], pa.string(), "decimal(10,0)"),
        (["100"], pa.string(), "decimal(2,0)"),
        ([Decimal("1.25")], pa.decimal128(5, 2), "decimal(5,1)"),
        ([2**53 + 1], pa.int64(), "double"),
        ([2**24 + 1], pa.int64(), "float"),
        ([0.1], pa.float64(), "float"),
        (["0.100000000000000000001"], pa.string(), "double"),
        (["1e999"], pa.string(), "double"),
        (["20260101"], pa.string(), "date"),
        (["2026-02-30"], pa.string(), "date"),
        ([datetime(2026, 1, 1, 1)], pa.timestamp("us"), "date"),
        ([datetime(2026, 1, 1)], pa.timestamp("us", "UTC"), "timestamp"),
        ([datetime(2026, 1, 1)], pa.timestamp("us"), "timestamptz"),
        (["2026-01-01T00:00:00Z"], pa.string(), "timestamp"),
        (["2026-01-01T00:00:00"], pa.string(), "timestamptz"),
        ([1], pa.timestamp("ns"), "timestamp"),
        ([b"\xff"], pa.binary(), "string"),
        ([1], pa.int64(), "date"),
        ([[1]], pa.list_(pa.int64()), "string"),
    ],
)
def test_conversion_refused(values, source, target):
    with pytest.raises(ValueError, match="Cannot convert value in column c to"):
        convert(values, source, target)


def test_error_names_one_value_but_history_keeps_the_category(tmp_path):
    (tmp_path / "a.csv").write_text("id,amt\n1,2.50\n2,secret-77\n")
    text = pipeline("a.csv", 'columns: {amt: {type: "decimal(18,2)"}}')
    with pytest.raises(ValueError, match="amt to decimal.18,2., for example 'secret"):
        run(tmp_path, text)
    dump = (tmp_path / ".icebrewer/jobs.db").read_bytes()
    assert b"secret-77" not in dump and b"Cannot convert value" in dump
    assert not storage.catalog(tmp_path).table_exists(NAME)


def test_text_spelling_reaches_a_string_column(tmp_path):
    (tmp_path / "a.csv").write_text("code,price\n001,1.50\n")
    text = pipeline(
        "a.csv", "columns: {label: {from: price, type: string}, code: {type: string}}"
    )
    for _ in range(2):
        run(tmp_path, text)
    assert rows(tmp_path) == [{"code": "001", "label": "1.50"}] * 2


# Creation, partition, sort, compression


def ordering(value):
    """NULL below everything, NaN above every number and -0 below 0.

    Reversed for descending, so NULL is first ascending and last descending.
    """
    if value is None:
        return (0,)
    if isinstance(value, float):
        if math.isnan(value):
            return (1, 2, 0.0, 0)
        return (1, 1, value, 0 if math.copysign(1, value) < 0 else 1)
    return (1, 1, value, 0)


class Reversed:
    def __init__(self, value):
        self.value = value

    def __eq__(self, other):
        return self.value == other.value

    def __lt__(self, other):
        return other.value < self.value


def assert_sorted(data, order):
    def key(row):
        result = []
        for column, descending in order:
            item = ordering(row[column])
            result.append(Reversed(item) if descending else item)
        return result

    keys = [key(row) for row in data]
    assert all(not b < a for a, b in zip(keys, keys[1:])), data


@pytest.mark.parametrize("codec", table_step.CODECS)
def test_compression(tmp_path, codec):
    parquet(tmp_path, pa.table({"id": list(range(50))}))
    run(tmp_path, pipeline("a.parquet", f"table: {{compression: {codec}}}"))
    expected = {"none": "UNCOMPRESSED"}.get(codec, codec.upper())
    assert [f[3] for f in files(load(tmp_path))] == [{expected}]
    # The table keeps its codec for later loads.
    run(tmp_path, pipeline("a.parquet"))
    assert [f[3] for f in files(load(tmp_path))] == [{expected}] * 2


@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("kind", [pa.float64(), pa.float32()])
def test_null_nan_and_signed_zero_order(tmp_path, descending, kind):
    values = [2.0, None, float("nan"), -0.0, 0.0, float("-inf"), float("inf"), -3.0]
    parquet(
        tmp_path,
        pa.table({"v": pa.array(values * 3, kind), "id": list(range(24))}),
    )
    order = "v desc" if descending else "v"
    run(tmp_path, pipeline("a.parquet", f'table: {{sort: ["{order}", id desc]}}'))
    [(_, _, data, _)] = files(load(tmp_path))
    assert sorted(r["id"] for r in data) == list(range(24))
    assert_sorted(data, [("v", descending), ("id", True)])
    field = load(tmp_path).sort_order().fields[0]
    assert field.direction.value == ("desc" if descending else "asc")
    assert field.null_order.value == ("nulls-last" if descending else "nulls-first")


def orders(start, count):
    moments = [
        datetime(1969, 12, 31, 23, 59, 59, 999999),
        datetime(1970, 1, 1),
        datetime(1968, 2, 29, 12),
        datetime(2026, 1, 1, 0, 30),
        datetime(2026, 1, 31, 23, 30),
        None,
    ]
    data = []
    for i in range(start, start + count):
        moment = moments[i % len(moments)]
        data.append(
            dict(
                id=i,
                at=moment and moment.replace(tzinfo=UTC),
                region=["a/b", "..", "null", None, "한 글", "x=%"][i % 6],
                amount=None if i % 5 == 0 else Decimal(i * 37 % 101) / 4,
            )
        )
    return data


SCHEMA = pa.schema(
    [
        ("id", pa.int64()),
        # A zone other than UTC must not move a row to another day.
        ("at", pa.timestamp("us", "America/New_York")),
        ("region", pa.string()),
        ("amount", pa.decimal128(10, 2)),
    ]
)


def hours(moment):
    if moment is None:
        return None
    return (moment - EPOCH.replace(tzinfo=UTC)) // timedelta(hours=1)


def expected_partition(kind, row):
    moment = row["at"]
    if moment is None:
        value = None
    elif kind == "hour":
        value = hours(moment)
    elif kind == "day":
        value = hours(moment) // 24
    elif kind == "month":
        value = (moment.year - 1970) * 12 + moment.month - 1
    else:
        value = moment.year - 1970
    return (value, row["region"])


def assert_layout(root, kind, expected):
    table = load(root)
    assert table.spec().fields[0].transform.__str__() == kind
    actual = []
    for path, partition, data, _ in files(table):
        for row in data:
            assert expected_partition(kind, row) == partition
        assert_sorted(data, [("region", False), ("amount", True), ("id", False)])
        assert "data/at_" + kind + "=" in path.as_posix()
        assert path.resolve().is_relative_to(root.resolve())
        actual.extend(data)
    key = lambda r: r["id"]
    assert sorted(actual, key=key) == sorted(expected, key=key)
    assert sorted(rows(root), key=key) == sorted(expected, key=key)


LAYOUT = """columns: {at: {type: timestamptz}}
table:
  partition: [KIND(at), region]
  sort: [region, amount desc, id]"""


def write_orders(root, data, name="a.parquet"):
    return parquet(root, pa.Table.from_pylist(data, SCHEMA), name)


@pytest.mark.parametrize("kind", ["year", "month", "day", "hour"])
def test_time_partitions_and_append_overwrite(tmp_path, kind):
    first, second = orders(0, 30), orders(30, 17)
    write_orders(tmp_path, first)
    target = LAYOUT.replace("KIND", kind)
    run(tmp_path, pipeline("a.parquet", target))
    assert_layout(tmp_path, kind, first)
    write_orders(tmp_path, second)
    run(tmp_path, pipeline("a.parquet", target))
    assert_layout(tmp_path, kind, first + second)
    result = run(tmp_path, pipeline("a.parquet", target, "overwrite"))
    assert result["steps"]["publish"]["deleted"] == 47
    assert_layout(tmp_path, kind, second)


@pytest.mark.parametrize("replace", [False, True])
def test_partitioned_upsert(tmp_path, replace):
    first = orders(0, 40)
    for row in first:
        row["doc"] = f"d{row['id'] // 4}"
    schema = SCHEMA.append(pa.field("doc", pa.string()))
    target = LAYOUT.replace("KIND", "day") + "\nkey: [doc, id]"
    if replace:
        target += "\nreplace_by: doc"
    parquet(tmp_path, pa.Table.from_pylist(first, schema))
    run(tmp_path, pipeline("a.parquet", target, "upsert"))
    assert_layout(tmp_path, "day", first)
    # Move one row to another partition, add one and leave one unchanged.
    moved = dict(first[1], at=datetime(1900, 1, 1, tzinfo=UTC), region="new")
    added = dict(orders(100, 1)[0], doc="d25")
    changes = [moved, first[2], added]
    parquet(tmp_path, pa.Table.from_pylist(changes, schema))
    run(tmp_path, pipeline("a.parquet", target, "upsert"))
    model = {r["id"]: r for r in first}
    if replace:
        model = {k: v for k, v in model.items() if v["doc"] != first[1]["doc"]}
    model.update({r["id"]: r for r in changes})
    assert_layout(tmp_path, "day", list(model.values()))


def test_only_new_with_renames(tmp_path):
    (tmp_path / "o-1.csv").write_text("key,code,skip_me\n2,007,x\n1,008,y\n")
    text = pipeline(
        "{path: 'o-*.csv', only_new: true}",
        "columns: {id: {from: key, required: true}, code: {type: string}}\n"
        "skip: [skip_me]\ntable: {sort: [id]}",
    )
    run(tmp_path, text)
    (tmp_path / "o-2.csv").write_text("key,code,skip_me\n4,x9,x\n3,010,y\n")
    run(tmp_path, text)
    result = run(tmp_path, text)
    assert result["steps"]["publish"]["status"] == "skipped"
    assert [
        f[2] for f in sorted(files(load(tmp_path)), key=lambda f: f[2][0]["id"])
    ] == [
        [{"id": 1, "code": "008"}, {"id": 2, "code": "007"}],
        [{"id": 3, "code": "010"}, {"id": 4, "code": "x9"}],
    ]
    assert load(tmp_path).schema().find_field("id").required
    other = text.replace("sort: [id]", "sort: [code]")
    assert warnings(run(tmp_path, other)) == ["tableOptionsIgnored"]


def test_many_partitions_note(tmp_path):
    parquet(tmp_path, pa.table({"id": list(range(501))}))
    text = pipeline("a.parquet", "table: {partition: [id]}")
    (tmp_path / "job.yaml").write_text(text)
    report = preview.run(tmp_path, tmp_path / "job.yaml", None)
    assert report["ok"], report["errors"]
    note = [{"kind": "manyPartitions", "count": 501}]
    assert report["targets"][NAME]["account"]["warnings"] == note
    assert warnings(run(tmp_path, text)) == ["manyPartitions"]
    assert len(files(load(tmp_path))) == 501
    parquet(tmp_path, pa.table({"id": list(range(500))}))
    assert warnings(run(tmp_path, text)) == []


def test_sorting_respects_the_memory_limit(tmp_path):
    from icebrewer import memory

    data = pa.table({"id": list(range(1000))})
    metadata = table_step.planned_metadata({"sort": ["id"]}, data.schema)
    with memory.override("1GB"), memory.monitor(tmp_path) as meter:
        meter.limit = meter.sample() + 100
        with pytest.raises(memory.LimitExceeded):
            table_step.arrange(metadata, data)


def test_partitions_from_csv_and_other_identity_types(tmp_path):
    (tmp_path / "a.csv").write_text(
        "id,at,flag\n1,1969-12-31 23:00:00,true\n2,2026-03-01 00:00:00,false\n"
    )
    target = (
        'columns: {price: {from: id, type: "decimal(9,2)"}}\n'
        "table: {partition: [month(at), price, flag]}"
    )
    run(tmp_path, pipeline("a.csv", target))
    partitions = sorted(f[1] for f in files(load(tmp_path)))
    assert partitions == [(-1, Decimal("1.00"), True), (674, Decimal("2.00"), False)]
    assert sorted(r["price"] for r in rows(tmp_path)) == [1, 2]
    assert request(None, "table", {"name": NAME}, tmp_path)["partition"] == [
        "month(at)",
        "price",
        "flag",
    ]


@pytest.mark.parametrize(
    "options", ["partition: [n]", "partition: [id], sort: [n]", "sort: [n]"]
)
def test_sql_string_views(tmp_path, options):
    (tmp_path / "a.csv").write_text("id,n\n3,cc\n1,aa\n2,bb\n")
    sql = 'transform:\n  t: {from: src, sql: "SELECT id, CAST(n AS VARCHAR) AS n FROM src"}\n'
    text = pipeline("a.csv", f"table: {{{options}}}", extra=sql)
    text = text.replace("from: src\n    mode", "from: t\n    mode")
    run(tmp_path, text)
    run(tmp_path, text.replace("mode: append", "mode: overwrite"))
    run(tmp_path, text.replace("mode: append", "mode: upsert\n    key: id"))
    run(tmp_path, text)
    assert sorted((r["id"], r["n"]) for r in rows(tmp_path)) == sorted(
        [(1, "aa"), (2, "bb"), (3, "cc")] * 2
    )


def test_compare_with_a_saved_job_under_renames(tmp_path):
    parquet(tmp_path, pa.table({"key": [1, 2], "v": [3, 4]}))
    target = "columns: {id: {from: key}}\nkey: id"
    text = pipeline("a.parquet", target, "upsert")
    (tmp_path / "job.yaml").write_text(text)
    run(tmp_path, text)
    report = preview.run(
        tmp_path, tmp_path / "job.yaml", None, against=tmp_path / "job.yaml"
    )
    assert report["ok"], report["errors"]
    record = report["targets"][NAME]
    assert record["edit"]["key"] == ["key"] and record["edit"]["changed"] == 0
    assert record["comparison"]["key"] == ["id"]


def test_column_names_are_not_draft_secrets():
    from icebrewer import drafts

    step = {"columns": {"password": {"from": "token", "required": True}}}
    drafts.inspect({"steps": {"publish": step}})


# Required, checks, lineage


def test_required_stops_nulls(tmp_path):
    parquet(tmp_path, pa.table({"id": [1, None]}))
    text = pipeline("a.parquet", "columns: {id: {required: true}}")
    with pytest.raises(ValueError, match="Required column id has a NULL"):
        run(tmp_path, text)
    assert not storage.catalog(tmp_path).table_exists(NAME)
    parquet(tmp_path, pa.table({"id": [1, 2]}))
    run(tmp_path, text)
    assert load(tmp_path).schema().find_field("id").required
    # The table is the truth for a job which says nothing.
    run(tmp_path, pipeline("a.parquet"))
    assert len(rows(tmp_path)) == 4
    parquet(tmp_path, pa.table({"id": [None, 3]}, pa.schema([("id", pa.int64())])))
    for target in ("", "columns: {id: {required: false}}"):
        with pytest.raises(ValueError, match="Required column id has a NULL"):
            run(tmp_path, pipeline("a.parquet", target))
    assert len(rows(tmp_path)) == 4


def test_existing_types_are_the_truth(tmp_path):
    parquet(tmp_path, pa.table({"id": ["1"]}))
    run(tmp_path, pipeline("a.parquet", "columns: {id: {type: long}}"))
    with pytest.raises(ValueError, match="Column id is long in the table, not int"):
        run(tmp_path, pipeline("a.parquet", "columns: {id: {type: int}}"))
    with pytest.raises(ValueError, match="id"):
        run(tmp_path, pipeline("a.parquet"))
    run(tmp_path, pipeline("a.parquet", "columns: {id: {type: long}}"))
    assert rows(tmp_path) == [{"id": 1}] * 2


def test_checks_keep_incoming_names(tmp_path):
    (tmp_path / "a.csv").write_text("key,amt,memo\n1,5,a\n2,7,b\n")
    target = (
        "check: {unique: key, not_null: [amt, memo], range: {amt: [0, 9]},"
        " values: {memo: [a, b]}, min_rows: 2}\n"
        "columns: {id: {from: key}, amount: {from: amt, type: long}}\n"
        "skip: [memo]"
    )
    text = pipeline("a.csv", target, "overwrite")
    (tmp_path / "job.yaml").write_text(text)
    for _ in range(2):
        report = preview.run(tmp_path, tmp_path / "job.yaml", None)
        assert report["ok"], report["errors"]
        result = run(tmp_path, text)
        assert all(c["ok"] for c in result["steps"]["publish"]["checks"])
        assert list(result["steps"]["verify"]["preview"][0]) == ["key", "amt"]
    assert rows(tmp_path) == [{"id": 1, "amount": 5}, {"id": 2, "amount": 7}]
    with pytest.raises(ValueError, match="values"):
        run(tmp_path, text.replace("values: {memo: [a, b]}", "values: {memo: [a]}"))
    # An append counts the rows already in the table under the same names.
    with pytest.raises(ValueError, match="Duplicate key: key"):
        run(tmp_path, pipeline("a.csv", target))


def test_lineage_follows_renames(tmp_path):
    (tmp_path / "a.csv").write_text("key,amt,memo\n1,5,a\n")
    (tmp_path / "job.yaml").write_text(
        pipeline(
            "a.csv", "columns: {id: {from: key}, amount: {from: amt}}\nskip: [memo]"
        )
    )
    report = lineage(tmp_path, tmp_path / "job.yaml")
    assert set(report["tables"][NAME]) == {"id", "amount"}
    assert report["tables"][NAME]["amount"]["value"] == ["src.amt"]


def test_vector_column_name_follows_a_rename():
    data = pa.table(
        {
            "body": ["a"],
            "vector": [[1.0]],
            "vector_column": ["body"],
            "vector_model": ["m"],
        }
    )
    result = table_step.shape({"columns": {"text": {"from": "body"}}}, data)
    assert result["vector_column"].to_pylist() == ["text"]


# Existing tables


def test_other_settings_are_noted_and_left(tmp_path):
    parquet(tmp_path, pa.table({"id": [3, 1, 2], "v": [1, 2, 3]}))
    run(tmp_path, pipeline("a.parquet", "table: {sort: [id]}"))
    before = load(tmp_path)
    text = pipeline("a.parquet", "table: {sort: [v desc], compression: gzip}")
    (tmp_path / "job.yaml").write_text(text)
    report = preview.run(tmp_path, tmp_path / "job.yaml", None)
    assert [w["kind"] for w in report["targets"][NAME]["account"]["warnings"]] == [
        "tableOptionsIgnored"
    ]
    assert warnings(run(tmp_path, text)) == ["tableOptionsIgnored"]
    after = load(tmp_path)
    assert after.sort_order() == before.sort_order()
    # The second commit of a table also says how many metadata files to keep.
    kept = {"icebrewer.metadata-kept", "write.metadata.previous-versions-max"}
    assert {k: v for k, v in after.properties.items() if k not in kept} == (
        before.properties
    )
    assert all([r["id"] for r in f[2]] == [1, 2, 3] for f in files(after))
    same = pipeline("a.parquet", "table: {sort: [id], compression: zstd}")
    assert warnings(run(tmp_path, same)) == []


@pytest.mark.parametrize("mode", ["append", "overwrite", "upsert"])
def test_sort_order_from_another_writer(tmp_path, mode):
    from pyiceberg.schema import Schema
    from pyiceberg.table.sorting import SortDirection, SortField, SortOrder
    from pyiceberg.transforms import IdentityTransform
    from pyiceberg.types import LongType, NestedField, TimestampType

    cat = storage.catalog(tmp_path)
    cat.create_namespace("shop")
    schema = Schema(
        NestedField(1, "id", LongType()), NestedField(2, "at", TimestampType())
    )
    cat.create_table(
        NAME,
        schema,
        sort_order=SortOrder(
            SortField(
                source_id=1,
                transform=IdentityTransform(),
                direction=SortDirection.DESC,
            )
        ),
    )
    (tmp_path / "a.csv").write_text(
        "id,at\n1,2026-01-01 00:00:00\n3,2026-01-02 00:00:00\n2,2026-01-03 00:00:00\n"
    )
    run(tmp_path, pipeline("a.csv", "key: id" if mode == "upsert" else "", mode))
    assert [[r["id"] for r in f[2]] for f in files(load(tmp_path))] == [[3, 2, 1]]


def test_history_restore_and_export(tmp_path):
    data = orders(0, 12)
    write_orders(tmp_path, data)
    run(tmp_path, pipeline("a.parquet", LAYOUT.replace("KIND", "day")))
    first = load(tmp_path).current_snapshot().snapshot_id
    write_orders(tmp_path, orders(20, 3))
    later = "columns: {at: {type: timestamptz}}"
    run(tmp_path, pipeline("a.parquet", later, "overwrite"))
    storage.rollback(storage.catalog(tmp_path), NAME, first)
    assert_layout(tmp_path, "day", data)
    export.export_file(tmp_path, NAME, tmp_path / "out.parquet")
    assert pq.read_table(tmp_path / "out.parquet").num_rows == 12


# Atomic creation


KEYLESS = ["", "table: {sort: [id]}"]


def test_failed_first_load_leaves_no_table(tmp_path):
    parquet(tmp_path, pa.table({"id": [1]}))
    target = "check: {min_rows: 2}\ntable: {sort: [id]}"
    with pytest.raises(ValueError, match="at least"):
        run(tmp_path, pipeline("a.parquet", target))
    assert not storage.catalog(tmp_path).table_exists(NAME)
    assert not list((tmp_path / ".icebrewer").rglob("*.parquet"))
    run(tmp_path, pipeline("a.parquet", "table: {compression: gzip}"))
    assert load(tmp_path).properties["write.parquet.compression-codec"] == "gzip"
    assert len(load(tmp_path).history()) == 1
    assert load(tmp_path).sort_order().is_unsorted


@pytest.mark.parametrize("mode", ["append", "create", "overwrite", "upsert"])
def test_failed_first_load_without_new_keys(tmp_path, mode):
    parquet(tmp_path, pa.table({"id": [1]}))
    key = "key: id\n" if mode == "upsert" else ""
    with pytest.raises(ValueError, match="at least"):
        run(tmp_path, pipeline("a.parquet", key + "check: {min_rows: 2}", mode))
    assert not storage.catalog(tmp_path).table_exists(NAME)
    run(tmp_path, pipeline("a.parquet", key, mode))
    assert rows(tmp_path) == [{"id": 1}]
    assert len(load(tmp_path).snapshots()) == len(load(tmp_path).history()) == 1
    assert list(load(tmp_path).refs()) == ["main"]


@pytest.mark.parametrize("options", KEYLESS)
def test_resume_after_a_failed_first_load(tmp_path, options):
    parquet(tmp_path, pa.table({"id": [1]}))
    parquet(tmp_path, pa.table({"id": [2]}), "b.parquet")
    text = (
        "collect:\n  one: a.parquet\n  two: b.parquet\nserve:\n"
        "  shop.a: {from: one, mode: append}\n"
        "  shop.b: {from: two, mode: append, check: {min_rows: 2}}\n"
    )
    path = tmp_path / "job.yaml"
    path.write_text(text)
    with pytest.raises(ValueError, match="at least") as failed:
        jobs.run(tmp_path, path)
    first = load(tmp_path, "shop.a").current_snapshot()
    assert not storage.catalog(tmp_path).table_exists("shop.b")
    keys = f", {options}" if options else ""
    path.write_text(text.replace("check: {min_rows: 2}", "check: {min_rows: 1}" + keys))
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "job", failed.value.run_id, resume=True)
    assert load(tmp_path, "shop.a").current_snapshot() == first
    assert rows(tmp_path, "shop.b") == [{"id": 2}]


RAW = """
collect:
  src: {path: a.parquet, save_raw: raw.src}
transform:
  out: {from: src, sql: SELECT * FROM src}
serve:
  shop.orders: {from: out, mode: append}
"""


def test_saved_raw_copy_and_first_loads(tmp_path, monkeypatch):
    parquet(tmp_path, pa.table({"id": [1]}))
    commit = storage.create_commit
    cat = storage.catalog(tmp_path)

    def stop(*args):
        raise OSError("stopped")

    # The raw copy itself is interrupted: nothing exists and nothing is owned.
    monkeypatch.setattr(storage, "create_commit", stop)
    with pytest.raises((OSError, ValueError), match="stopped"):
        run(tmp_path, RAW)
    assert not cat.table_exists("raw.src") and not cat.table_exists(NAME)

    # The target is interrupted after the raw copy was published.
    def stop_target(table, tx):
        if table.name()[-1] == "orders":
            raise OSError("stopped")
        commit(table, tx)

    monkeypatch.setattr(storage, "create_commit", stop_target)
    with pytest.raises((OSError, ValueError), match="stopped") as failed:
        run(tmp_path, RAW)
    saved = load(tmp_path, "raw.src").current_snapshot()
    assert not cat.table_exists(NAME)
    monkeypatch.setattr(storage, "create_commit", commit)
    jobs.apply(tmp_path, tmp_path / "job.yaml")
    (tmp_path / "a.parquet").unlink()
    jobs.run(tmp_path, "job", failed.value.run_id, resume=True)
    assert rows(tmp_path) == [{"id": 1}]
    assert load(tmp_path, "raw.src").current_snapshot() == saved


def test_empty_first_upsert(tmp_path):
    parquet(tmp_path, pa.table({"id": pa.array([], pa.int64())}))
    text = pipeline("a.parquet", "key: id\ntable: {sort: [id]}", "upsert")
    run(tmp_path, text)
    run(tmp_path, text)
    assert rows(tmp_path) == []


@pytest.mark.parametrize("options", KEYLESS)
def test_two_jobs_create_the_same_table(tmp_path, monkeypatch, options):
    parquet(tmp_path, pa.table({"id": [1]}))
    text = pipeline("a.parquet", options)
    commit = storage.create_commit
    steps = compile_graph(parse(text))

    def race(*args):
        # The other job stages and publishes between our staging and commit.
        monkeypatch.setattr(storage, "create_commit", commit)
        engine.execute(steps, tmp_path, "b" * 32)
        commit(*args)

    monkeypatch.setattr(storage, "create_commit", race)
    with pytest.raises(ValueError, match="Publication conflict: table created"):
        engine.execute(compile_graph(parse(text)), tmp_path, "a" * 32)
    assert rows(tmp_path) == [{"id": 1}]


CHILD = """
import os, signal, sys
from pathlib import Path
from icebrewer import cli, storage
def stop(*args):
    os.kill(os.getpid(), int(sys.argv[1]))
    signal.pause() if int(sys.argv[1]) == signal.SIGKILL else None
    commit(*args)
commit = storage.create_commit
storage.create_commit = stop
sys.argv = ["icebrewer", "--root", sys.argv[2], "run", sys.argv[2] + "/job.yaml"]
cli.main()
"""


@pytest.mark.parametrize("options", KEYLESS)
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGKILL])
def test_stopped_between_staging_and_commit(tmp_path, sig, options):
    parquet(tmp_path, pa.table({"id": [1]}))
    text = pipeline("a.parquet", options)
    (tmp_path / "job.yaml").write_text(text)
    result = subprocess.run(
        [sys.executable, "-c", CHILD, str(int(sig)), str(tmp_path)],
        timeout=60,
        check=False,
        capture_output=True,
    )
    assert result.returncode
    assert not storage.catalog(tmp_path).table_exists(NAME)
    run(tmp_path, text)
    assert rows(tmp_path) == [{"id": 1}]


def test_resume_after_changing_an_option(tmp_path):
    parquet(tmp_path, pa.table({"id": [1]}))
    parquet(tmp_path, pa.table({"id": [2]}), "b.parquet")

    def text(first, second):
        return (
            "collect:\n  one: a.parquet\n  two: b.parquet\nserve:\n"
            f"  shop.a: {{from: one, mode: append, table: {{{first}}}}}\n"
            f"  shop.b: {{from: two, mode: append, table: {{{second}}}}}\n"
        )

    path = tmp_path / "job.yaml"
    path.write_text(text("sort: [id]", "sort: [nope]"))
    with pytest.raises(ValueError, match="Unknown column nope") as failed:
        jobs.run(tmp_path, path)
    path.write_text(text("compression: gzip", "sort: [id desc]"))
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "job", failed.value.run_id, resume=True)
    assert rows(tmp_path, "shop.a") == [{"id": 1}]
    assert rows(tmp_path, "shop.b") == [{"id": 2}]
    assert len(load(tmp_path, "shop.a").history()) == 1


# Server actions


def test_finder_actions(tmp_path, monkeypatch):
    assert request(None, "tables", {}, tmp_path) == dict(
        catalog="local", schemas=[], tables=[], capped=False
    )
    assert not (tmp_path / ".icebrewer").exists()
    parquet(tmp_path, pa.table({"id": [2, 1], "at": [date(2026, 1, 1)] * 2}))
    run(tmp_path, pipeline("a.parquet", "table: {partition: [at], sort: [id desc]}"))
    storage.catalog(tmp_path).create_namespace("deep.er")
    listed = request(None, "tables", {}, tmp_path)
    assert listed["schemas"] == [
        {"name": "deep", "tables": 0, "selectable": True},
        {"name": "deep.er", "tables": 0, "selectable": False},
        {"name": "shop", "tables": 1, "selectable": True},
    ]
    assert listed["tables"] == [
        {"schema": "shop", "name": "orders", "selectable": True}
    ]
    info = request(None, "table", {"name": NAME}, tmp_path)
    assert info.pop("updated") == load(tmp_path).current_snapshot().timestamp_ms
    assert info == dict(
        columns=[
            {"name": "id", "type": "long", "required": False},
            {"name": "at", "type": "date", "required": False},
        ],
        partition=["at"],
        sort=["id desc"],
        rows=2,
        format="Iceberg v2",
    )
    with pytest.raises(ValueError, match="not in the catalog"):
        request(None, "table", {"name": "shop.none"}, tmp_path)


def test_incoming_columns(tmp_path):
    (tmp_path / "a.csv").write_text("id,amt,blank\n1,2.50,\n2,,\n")
    steps = compile_graph(
        parse(pipeline("a.csv", "check: {not_null: [id]}")), editor=True
    )["steps"]
    result = request(
        None, "incoming", {"doc": {"steps": steps}, "target": "publish"}, tmp_path
    )
    assert [(c["name"], c["type"], c["example"]) for c in result["columns"]] == [
        ("id", "long", "1"),
        ("amt", "double", "2.5"),
        ("blank", "unknown", None),
    ]
    assert not (tmp_path / ".icebrewer" / "catalog.db").exists()


def test_slow_and_failing_catalogs(tmp_path, monkeypatch):
    from threading import Event

    from icebrewer import catalog_browse

    release = Event()
    monkeypatch.setattr(catalog_browse, "TIMEOUT", 0.05)
    monkeypatch.setattr(preview, "readonly", lambda root: release.wait(5))
    with pytest.raises(ValueError, match="did not answer in time"):
        request(None, "tables", {}, tmp_path)
    release.set()

    def fail(root):
        raise OSError("https://user:hunter2@example.invalid refused")

    monkeypatch.setattr(preview, "readonly", fail)
    with pytest.raises(ValueError) as error:
        request(None, "table", {"name": NAME}, tmp_path)
    assert str(error.value) == "Cannot read the catalog. Check the connection."
    assert error.value.__cause__ is None and error.value.__suppress_context__


def test_editor_reads_never_quote_the_catalog_address(tmp_path, monkeypatch):
    """A password in the catalog URI must not reach the browser."""
    short = "Cannot read the catalog. Check the connection."
    uri = "http://admin:s3cretpw@127.0.0.1:9"
    monkeypatch.setenv("ICEBREWER_CATALOG", "leaky")
    monkeypatch.setenv("PYICEBERG_CATALOG__LEAKY__URI", uri)
    (tmp_path / "a.csv").write_text("id\n1\n")
    path = tmp_path / "job.yaml"
    path.write_text("serve: {}\n")
    steps = {
        "a": dict(type="file", path="a.csv", inputs=[]),
        "t": dict(type="load", table=NAME, mode="overwrite", inputs=["a"]),
    }
    revision = request(path, "open", {}, tmp_path)["revision"]
    reads = [
        ("tables", {}),
        ("table", {"name": NAME}),
        ("incoming", {"doc": {"steps": steps}, "target": "t"}),
        ("schema", {"steps": steps, "key": "t"}),
        (
            "step_input",
            dict(
                job=None,
                revision=revision,
                steps=steps,
                key="t",
                mode="columns",
                load=True,
            ),
        ),
    ]
    for action, body in reads:
        with pytest.raises(ValueError) as error:
            request(path, action, body, tmp_path)
        assert str(error.value) == short, action


# REST


@pytest.fixture
def rest(tmp_path, monkeypatch):
    """A small REST catalog in this process, stored in a PyIceberg SQL catalog."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from types import SimpleNamespace

    from pyiceberg.catalog.sql import SqlCatalog
    from pyiceberg.exceptions import (
        CommitFailedException,
        NamespaceAlreadyExistsError,
        NoSuchNamespaceError,
        NoSuchTableError,
        TableAlreadyExistsError,
    )
    from pyiceberg.partitioning import PartitionSpec
    from pyiceberg.schema import Schema
    from pyiceberg.table import CommitTableRequest
    from pyiceberg.table.sorting import SortOrder

    warehouse = tmp_path / "warehouse"
    warehouse.mkdir()
    store = SqlCatalog(
        "store",
        uri=f"sqlite:///{warehouse}/catalog.db",
        warehouse=warehouse.as_uri(),
    )
    commits = []
    # "staged", or how a catalog without stage-create treats the request.
    state = SimpleNamespace(staging="staged")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, body=None):
            data = json.dumps(body).encode() if body is not None else b""
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def table(self, table, location):
            self.send(
                200,
                {
                    "metadata-location": location,
                    "metadata": json.loads(table.model_dump_json()),
                    "config": {},
                },
            )

        def handle_request(self):
            path, _, query = self.path.partition("?")
            parts = path.strip("/").split("/")[1:]
            size = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(size)) if size else None
            try:
                if parts == ["config"]:
                    return self.send(200, {"defaults": {}, "overrides": {}})
                if parts == ["namespaces"] and self.command == "POST":
                    store.create_namespace(tuple(body["namespace"]))
                    return self.send(200, {"namespace": body["namespace"]})
                if parts == ["namespaces"]:
                    found = [] if "parent" in query else store.list_namespaces()
                    return self.send(200, {"namespaces": [list(n) for n in found]})
                namespace = parts[1]
                if len(parts) == 3 and self.command == "GET":
                    found = [
                        {"namespace": [namespace], "name": t[-1]}
                        for t in store.list_tables(namespace)
                    ]
                    return self.send(200, {"identifiers": found})
                if len(parts) == 3:
                    args = dict(
                        partition_spec=PartitionSpec.model_validate(
                            body.get("partition-spec") or {"fields": []}
                        ),
                        sort_order=SortOrder.model_validate(
                            body.get("write-order") or {"order-id": 0, "fields": []}
                        ),
                        properties=body.get("properties") or {},
                    )
                    schema = Schema.model_validate(body["schema"])
                    identifier = (namespace, body["name"])
                    if store.table_exists(identifier):
                        raise TableAlreadyExistsError("exists")
                    if body.get("stage-create") and isinstance(state.staging, int):
                        return self.send(
                            state.staging,
                            {
                                "error": {
                                    "message": "no staging",
                                    "type": "BadRequestException",
                                    "code": state.staging,
                                }
                            },
                        )
                    if body.get("stage-create") and state.staging == "staged":
                        staged = store.create_table_transaction(
                            identifier, schema, **args
                        )._table
                        return self.table(staged.metadata, staged.metadata_location)
                    made = store.create_table(identifier, schema, **args)
                    return self.table(made.metadata, made.metadata_location)
                identifier = (namespace, parts[3])
                if self.command == "POST":
                    change = CommitTableRequest.model_validate(body)
                    commits.append(body)
                    required = change.requirements
                    # PyIceberg's own check refuses "this tag does not exist
                    # yet" on an empty table. Java catalogs accept it.
                    if store.table_exists(identifier) and not (
                        store.load_table(identifier).snapshots()
                    ):
                        required = tuple(
                            r
                            for r in required
                            if getattr(r, "ref", "main") == "main"
                            or r.snapshot_id is not None
                        )
                    done = store.commit_table(
                        SimpleNamespace(name=lambda: identifier),
                        required,
                        change.updates,
                    )
                    return self.table(done.metadata, done.metadata_location)
                found = store.load_table(identifier)
                if self.command == "HEAD":
                    return self.send(204)
                return self.table(found.metadata, found.metadata_location)
            except (NoSuchTableError, NoSuchNamespaceError) as exc:
                status, kind = 404, type(exc).__name__
            except (
                CommitFailedException,
                TableAlreadyExistsError,
                NamespaceAlreadyExistsError,
            ) as exc:
                status, kind = 409, type(exc).__name__
            self.send(
                status, {"error": {"message": kind, "type": kind, "code": status}}
            )

        do_GET = do_POST = do_HEAD = handle_request

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setenv("ICEBREWER_CATALOG", "stub")
    monkeypatch.setenv("PYICEBERG_HOME", str(tmp_path))
    monkeypatch.setenv(
        "PYICEBERG_CATALOG__STUB__URI", f"http://127.0.0.1:{server.server_port}"
    )
    yield SimpleNamespace(root=project, commits=commits, store=store, state=state)
    server.shutdown()
    server.server_close()


def test_rest_creation_is_one_commit(rest):
    root = rest.root
    parquet(root, pa.table({"id": [2, 1], "at": [date(2026, 1, 1)] * 2}))
    target = "table: {partition: [day(at)], sort: [id]}"
    with pytest.raises(ValueError, match="at least"):
        run(root, pipeline("a.parquet", "check: {min_rows: 3}\n" + target))
    assert not rest.store.table_exists(NAME) and not rest.commits
    run(root, pipeline("a.parquet", target))
    [commit] = rest.commits
    assert [r["type"] for r in commit["requirements"]] == ["assert-create"]
    assert any(r.startswith("icebrewer_guard_") for r in load(root).refs())
    # Later loads go through the guarded publication as before.
    run(root, pipeline("a.parquet", target))
    assert [[r["id"] for r in f[2]] for f in files(load(root))] == [[1, 2]] * 2
    assert len(request(None, "tables", {}, root)["tables"]) == 1
    assert request(None, "table", {"name": NAME}, root)["partition"] == ["day(at)"]


def test_rest_creation_conflict(rest, monkeypatch):
    parquet(rest.root, pa.table({"id": [1]}))
    text = pipeline("a.parquet", "table: {sort: [id]}")
    commit = storage.create_commit

    def race(*args):
        monkeypatch.setattr(storage, "create_commit", commit)
        engine.execute(compile_graph(parse(text)), rest.root, "b" * 32)
        commit(*args)

    monkeypatch.setattr(storage, "create_commit", race)
    with pytest.raises(ValueError, match="Publication conflict: table created"):
        engine.execute(compile_graph(parse(text)), rest.root, "a" * 32)
    assert rows(rest.root) == [{"id": 1}]


@pytest.mark.parametrize("staging", ["ignored", 400, 406, 501])
def test_rest_without_stage_create(rest, staging):
    rest.state.staging = staging
    root = rest.root
    parquet(root, pa.table({"id": [2, 1]}))
    target = "table: {sort: [id], compression: gzip}"
    # The table has to be created first, so a failed load leaves it empty.
    with pytest.raises(ValueError, match="at least"):
        run(root, pipeline("a.parquet", "check: {min_rows: 3}\n" + target))
    assert load(root).current_snapshot() is None
    assert load(root).properties["write.parquet.compression-codec"] == "gzip"
    run(root, pipeline("a.parquet", target))
    assert rows(root) == [{"id": 1}, {"id": 2}]
    assert len(load(root).history()) == 1
    run(root, pipeline("a.parquet", target, name="shop.other"))
    assert rows(root, "shop.other") == [{"id": 1}, {"id": 2}]


def test_rest_refusal_is_not_taken_for_missing_staging(rest):
    rest.state.staging = 403
    parquet(rest.root, pa.table({"id": [1]}))
    with pytest.raises(ValueError):
        run(rest.root, pipeline("a.parquet"))
    assert not rest.store.table_exists(NAME)


def test_skipping_every_column_is_refused(tmp_path):
    parquet(tmp_path, pa.table({"id": [1, 2], "amt": [3, 4]}))
    text = pipeline("a.parquet", "skip: [id, amt]")
    (tmp_path / "job.yaml").write_text(text)
    report = preview.verify(compile_graph(parse(text)), tmp_path, tmp_path)
    assert not report["ok"] and "Every column is skipped" in report["errors"][0]
    with pytest.raises(ValueError, match="Every column is skipped"):
        run(tmp_path, text)
    cat = storage.catalog(tmp_path)
    assert not cat.table_exists(NAME) and not cat.list_namespaces()
    assert table_step.kept(["a"], ["a"], added=1) == []


@pytest.mark.parametrize(
    "keys",
    [
        "columns: {amount: {from: amt}}",
        "columns: {amount: {from: amt}}\ntable: {compression: gzip}",
    ],
)
def test_omitted_type_takes_the_table_type(tmp_path, keys):
    (tmp_path / "a.csv").write_text("id,amt\n1,1.50\n2,2.25\n")
    first = 'columns: {amount: {from: amt, type: "decimal(18,2)"}}'
    run(tmp_path, pipeline("a.csv", first))
    run(tmp_path, pipeline("a.csv", keys))
    expected = [Decimal("1.50"), Decimal("2.25")] * 2
    assert sorted(r["amount"] for r in rows(tmp_path)) == sorted(expected)
    (tmp_path / "a.csv").write_text("id,amt\n3,1.005\n")
    with pytest.raises(ValueError, match="amount to decimal.18,2., for example 1.005"):
        run(tmp_path, pipeline("a.csv", keys))
    assert len(rows(tmp_path)) == 4


def test_only_new_keys_convert_to_the_table_type(tmp_path):
    parquet(tmp_path, pa.table({"n": pa.array([1], pa.int32())}))
    run(tmp_path, pipeline("a.parquet"))
    parquet(tmp_path, pa.table({"n": [2**40]}))
    with pytest.raises(ValueError, match="int"):
        run(tmp_path, pipeline("a.parquet"))
    parquet(tmp_path, pa.table({"n": [2]}))
    run(tmp_path, pipeline("a.parquet", "table: {compression: zstd}"))
    assert sorted(r["n"] for r in rows(tmp_path)) == [1, 2]


@pytest.mark.parametrize(
    "values,target,example",
    [
        (pa.array([date(2024, 1, 2)]), "long", "2024-01-02"),
        (
            pa.array([datetime(2024, 1, 2, 3, 4, 5)], pa.timestamp("us", "UTC")),
            "long",
            "2024-01-02T03:04:05Z",
        ),
        (
            pa.array([1_704_164_645_000_000_001], pa.timestamp("ns", "UTC")),
            "string",
            "2024-01-02T03:04:05.000000001Z",
        ),
        (pa.array([Decimal("0.0000001")]), "long", "0.0000001"),
        (pa.array([b"\x00\xff"], pa.binary()), "long", "0x00ff"),
        (pa.array([float("nan")]), "long", "NaN"),
        (pa.array([float("-inf")]), "decimal(10,2)", "-Infinity"),
        (pa.array([1.5], pa.float32()), "long", "1.5"),
        (pa.array([[date(2024, 1, 2)]]), "long", "[2024-01-02]"),
    ],
)
def test_conversion_examples_are_plain_values(values, target, example):
    with pytest.raises(ValueError) as error:
        table_step.convert("c", pa.chunked_array([values]), target)
    assert str(error.value).endswith(f"to {target}, for example {example}")


def test_long_table_name_is_not_echoed(tmp_path):
    with pytest.raises(ValueError) as error:
        request(None, "table", {"name": "t." + "x" * 100_000}, tmp_path)
    assert str(error.value) == "Table name is too long"


def test_short_password_keeps_the_table_name(tmp_path, monkeypatch):
    """A password as ordinary as "test" leaves test_orders readable."""
    monkeypatch.setenv(
        "ICEBREWER_CONNECTION_SHOP", "postgres://admin:test@127.0.0.1:1/shop"
    )
    (tmp_path / "a.csv").write_text("id\nx\n")
    path = tmp_path / "job.yaml"
    path.write_text(
        "collect: {a: a.csv}\n"
        "serve:\n  shop.test_orders:\n    from: a\n    mode: overwrite\n"
        "    columns: {id: {type: int}}\n"
    )
    opened = request(path, "open", {}, tmp_path)
    report = server.clean(
        previewed(
            path,
            {"steps": opened["steps"], "revision": opened["revision"]},
            tmp_path,
        )
    )
    text = json.dumps(report)
    assert not report["ok"] and "shop.test_orders" in text
    assert "[redacted]" not in text
