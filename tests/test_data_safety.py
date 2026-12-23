import gzip
import math
from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from icebrewer import engine, files, formats, jobs, pipeline, preview, storage
from icebrewer.i18n import translate_error


def job(root, source="a.csv", transform="", mode="create"):
    path = root / "q.yaml"
    extra = f"transform:\n  x: {{from: a, {transform}}}\n" if transform else ""
    dep = "x" if transform else "a"
    path.write_text(
        f"collect:\n  a: {source}\n{extra}serve:\n  qa.out: {{from: {dep}, mode: {mode}}}\n"
    )
    return path


def output(root):
    return storage.catalog(root).load_table("qa.out").scan().to_arrow()


def test_empty_key(tmp_path):
    p = tmp_path / "a.csv"
    path = job(tmp_path, mode="upsert, key: id")
    p.write_text('id,v\n"",old\n')
    jobs.run(tmp_path, path)
    p.write_text('id,v\n,"new"\n')
    with pytest.raises(ValueError, match="Null key"):
        jobs.run(tmp_path, path)
    assert output(tmp_path).to_pylist() == [{"id": "", "v": "old"}]


def test_force_text(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text('id,v\n,"new"\n')
    assert formats.read_file(p, types={"id": "text"})["id"].to_pylist() == [None]


@pytest.mark.parametrize("name", ["x[12]", "x?", "x*"])
@pytest.mark.parametrize(
    "source",
    ["a.csv", "{path: '*.csv', only_new: true}", "{path: a.csv, save_raw: raw.a}"],
)
def test_literal_project(tmp_path, name, source):
    root = tmp_path / name
    other = tmp_path / "x1"
    for folder, num in [(root, 1), (other, 2)]:
        folder.mkdir()
        (folder / "a.csv").write_text(f"id,v\n{num},A\n")
    path = job(root, source, mode="append")
    jobs.run(root, path)
    assert output(root)["id"].to_pylist() == [1]


@pytest.mark.parametrize(
    "operation",
    [
        "group_by: g, metrics: {total: sum(v)}",
        "sql: SELECT SUM(v) AS total FROM a",
        "sql: SELECT v + 1 AS total FROM a",
        "sql: SELECT v * 2 AS total FROM a",
        "sql: SELECT -1 - v - 1 AS total FROM a",
    ],
)
def test_overflow(tmp_path, operation):
    (tmp_path / "a.csv").write_text("g,v\n1,9223372036854775807\n1,1\n")
    path = job(tmp_path, transform=operation)
    with pytest.raises(ValueError, match="overflow|range"):
        jobs.run(tmp_path, path)
    assert not storage.catalog(tmp_path).table_exists("qa.out")


@pytest.mark.parametrize("bad", ['1,"ok\n2,never\n', '1,"a"b\n', '1,"part'])
@pytest.mark.parametrize("name", ["a.csv", "*.csv.gz"])
def test_bad_csv(tmp_path, name, bad):
    data = ("id,v\n" + bad).encode()
    if "*" in name:
        (tmp_path / "a.csv.gz").write_bytes(gzip.compress(b"id,v\n0,ok\n"))
        (tmp_path / "b.csv.gz").write_bytes(gzip.compress(data))
    else:
        (tmp_path / name).write_bytes(data)
    with pytest.raises(ValueError, match="line 2"):
        jobs.run(tmp_path, job(tmp_path, f"'{name}'"))
    assert not storage.catalog(tmp_path).table_exists("qa.out")


@pytest.mark.parametrize(
    "sql",
    [
        "select * from a where id = 1",
        "select a.* from a join b on a.id=b.id",
        "select a.* from a join b using (id)",
        "select * from a where id in (1,2)",
        "select * from a where id between 1 and 2",
        "select case id when 1 then 1 else 0 end from a",
        "select id from a union all select id from b",
        "select * from a where id in (select id from b)",
        "select * from (select id as code from a) s where code=1",
        None,
    ],
)
def test_comparison(sql):
    a = pa.table({"id": ["1", "001", "2"]})
    b = pa.table({"id": [1]})
    with pytest.raises(ValueError, match="CAST"):
        if sql:
            engine.transform(
                dict(type="sql", inputs=["a", "b"], query=sql), dict(a=a, b=b)
            )
        else:
            engine.transform(
                dict(type="filter", inputs=["a"], condition="id=1"), dict(a=a)
            )


@pytest.mark.parametrize("ext", ["csv", "json", "jsonl"])
def test_precision(tmp_path, ext):
    p = tmp_path / ("a." + ext)
    vals = ["9007199254740992", "9007199254740993", "0.50", "12345678901234567890.12"]
    if ext == "csv":
        p.write_text("v\n" + "\n".join(vals))
    else:
        rows = ['{"v":' + x + (".0" if "." not in x else "") + "}" for x in vals]
        p.write_text("[" + ",".join(rows) + "]" if ext == "json" else "\n".join(rows))
    jobs.run(tmp_path, job(tmp_path, p.name, "sql: SELECT DISTINCT v FROM a"))
    assert sorted(output(tmp_path)["v"].to_pylist()) == sorted(map(Decimal, vals))


def test_sign(tmp_path):
    path = job(tmp_path, "a.parquet", mode="upsert, key: id")
    for v in [0.0, -0.0]:
        pq.write_table(pa.table({"id": [2], "v": [v]}), tmp_path / "a.parquet")
        jobs.run(tmp_path, path)
    assert math.copysign(1, output(tmp_path)["v"][0].as_py()) == -1


def test_varchar(tmp_path):
    path = job(
        tmp_path,
        transform='sql: "SELECT CAST(id AS VARCHAR) AS id, v FROM a"',
        mode="upsert, key: id",
    )
    for i in [1, 2]:
        (tmp_path / "a.csv").write_text(f"id,v\n{i},value\n")
        jobs.run(tmp_path, path)
    assert sorted(output(tmp_path)["id"].to_pylist()) == ["1", "2"]


@pytest.mark.parametrize("data", [",v\n1,2\n", "id,v\n"])
def test_header(tmp_path, data):
    (tmp_path / "a.csv").write_text(data)
    with pytest.raises(ValueError, match="header|types:"):
        jobs.run(tmp_path, job(tmp_path))


def test_long_table():
    with pytest.raises(ValueError, match="shorter"):
        storage.name("qa." + "a" * 260)


def test_catalog_question(tmp_path):
    root = tmp_path / "x?"
    root.mkdir()
    (root / "a.csv").write_text("id\n1\n")
    path = job(root)
    jobs.run(root, path)
    assert (root / ".icebrewer" / "catalog.db").is_file()
    assert not (tmp_path / "x").exists()
    assert preview.readonly(root).table_exists("qa.out")


def test_zero_compare():
    from icebrewer import compare

    assert compare.difference(pa.array([0.0]), pa.array([-0.0]), 0).to_pylist() == [
        True
    ]
    assert not compare.equal([0.0], [-0.0], 0)


def test_explicit_decimal(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("v\n0.10\n12345678901234567890.12\n")
    step = pipeline.source({"path": "a.csv", "types": {"v": "decimal"}})
    data = files.read(step, tmp_path, formats.read_file)
    assert data["v"].to_pylist() == [
        Decimal("0.10"),
        Decimal("12345678901234567890.12"),
    ]


@pytest.mark.parametrize("q", ["select sum(v) from a", "select v+v from a"])
def test_unsigned(q):
    with pytest.raises(ValueError, match="overflow|range"):
        engine.transform(
            dict(type="sql", inputs=["a"], query=q),
            {"a": pa.table({"v": pa.array([2**64 - 1, 1], pa.uint64())})},
        )


@pytest.mark.parametrize(
    "q", ["select avg(v) from a", "select cast(v as double) from a"]
)
def test_native_floating_point(q):
    data = pa.table({"v": [2**53, 2**53 + 1]})
    from datafusion import SessionContext

    ctx = SessionContext()
    ctx.from_arrow(data, name="a")
    assert engine.transform(
        dict(type="sql", inputs=["a"], query=q), {"a": data}
    ).equals(ctx.sql(q).to_arrow_table())


def test_decimal_overflow():
    data = pa.table({"v": pa.array([Decimal("9" * 38)] * 5, type=pa.decimal128(38, 0))})
    with pytest.raises(ValueError, match="overflow|range"):
        engine.transform(
            dict(type="sql", inputs=["a"], query="select sum(v) from a"), {"a": data}
        )


def test_existing_view(tmp_path):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("qa")
    data = pa.table({"id": pa.array(["1"], pa.string_view()), "v": ["v"]})
    table = cat.create_table("qa.out", data.schema)
    table.append(data)
    path = job(
        tmp_path,
        transform='sql: "SELECT CAST(id AS VARCHAR) AS id, v FROM a"',
        mode="upsert, key: id",
    )
    (tmp_path / "a.csv").write_text("id,v\n2,v\n")
    assert preview.run(tmp_path, path, None)["ok"]
    jobs.run(tmp_path, path)
    assert sorted(output(tmp_path)["id"].to_pylist()) == ["1", "2"]


@pytest.mark.parametrize("ext", ["csv", "json", "jsonl"])
def test_too_precise(tmp_path, ext):
    p = tmp_path / ("a." + ext)
    value = "123456789012345678901234567890123456789.12"
    row = '{"v":' + value + "}"
    p.write_text(
        {"csv": "v\n" + value + "\n", "json": "[" + row + "]", "jsonl": row}[ext]
    )
    assert formats.read_file(p)["v"][0].as_py() == value


def test_mixed_parts(tmp_path):
    (tmp_path / "a.csv").write_text("v\n0.1\n")
    (tmp_path / "b.csv").write_text("v\n9007199254740993\n0.50\n")
    t = files.read({"path": "*.csv"}, tmp_path, formats.read_file)
    assert t["v"].to_pylist() == [
        Decimal("0.1"),
        Decimal("9007199254740993"),
        Decimal("0.50"),
    ]


def test_nested_json(tmp_path):
    p = tmp_path / "a.json"
    p.write_text('[{"data":[{"v":9007199254740993.0}],"cost":0.1}]')
    row = formats.read_file(p).to_pylist()[0]
    assert row["data"][0]["v"] == Decimal("9007199254740993.0")
    assert isinstance(row["cost"], float) and row["cost"] == 0.1


def test_checked_sql_accepts_exact_cases():
    from datetime import date

    a = pa.table(
        {
            "id": ["1", "001"],
            "v": [10, 11],
            "d": [date(2020, 1, 1), date(2020, 1, 2)],
            "amount": pa.array(
                [Decimal("10.00"), Decimal("12.30")], pa.decimal128(9, 2)
            ),
        }
    )

    def sql(q):
        return (
            engine.transform(dict(type="sql", inputs=["a"], query=q), dict(a=a))
            .column(0)
            .to_pylist()
        )

    assert sql("select sum(v*2)+1 from a") == [43]
    assert sql("select avg(v) from a") == [10.5]
    assert sql("select sum(amount) from a") == [Decimal("22.30")]
    assert sql("select v from a where d=DATE '2020-01-01'") == [10]
    assert sql("select v from a where d='2020-01-02'") == [11]
    assert sql("select v from a where id='1'") == [10]
    assert sql("select v from a where cast(id as bigint)=1 order by v") == [10, 11]
    assert sql("select v from a where id=cast(1 as varchar)") == [10]
    assert sql("select v from a where id in ('1','2')") == [10]
    assert sql("select sum(v) from a where v<0") == [None]


@pytest.mark.parametrize(
    "expr",
    [
        "sum(arrow_cast(v,'Int64'))",
        "sum(coalesce(v,0))",
        "sum(v) over (order by v)",
        "sum(v) filter (where v > 0)",
        "v + 1 as x",
        "max(v)+1",
    ],
)
def test_nested_overflow(expr):
    a = pa.table({"v": [2**63 - 1, 1]})
    with pytest.raises(ValueError, match="range|overflow|CAST"):
        engine.transform(
            dict(type="sql", inputs=["a"], query=f"select {expr} from a"), dict(a=a)
        )


@pytest.mark.parametrize(
    "expr",
    [
        "id = (select max(v) from a)",
        "exists(select 1 from a as b where b.v=a.id)",
        "case when id='1' then id else v end = '1'",
        "id is not distinct from v",
        "id=arrow_cast(v,'Int64')",
    ],
)
def test_nested_comparison(expr):
    a = pa.table({"id": ["1", "001"], "v": [1, 2]})
    with pytest.raises(ValueError, match="CAST"):
        engine.transform(
            dict(type="sql", inputs=["a"], query=f"select * from a where {expr}"),
            dict(a=a),
        )


def test_check_literal():
    a = pa.table({"id": pa.array(["001"], pa.string_view())})
    engine.verify({"values": {"id": ["001"]}}, a, False)
    with pytest.raises(ValueError, match="id.*quote"):
        engine.verify({"values": {"id": [1]}}, a, False)


def test_integer_decimal(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("v\n12345678901234567890\n")
    assert formats.read_file(p, types={"v": "decimal"})["v"][0].as_py() == Decimal(
        "12345678901234567890"
    )


@pytest.mark.parametrize(
    "message,korean",
    [
        (
            "Invalid CSV quote on line 2. Close the field and double embedded quotes",
            "따옴표",
        ),
        (
            "Column id mixes text and numbers. Quote text such as '1' or use an explicit CAST",
            "숫자",
        ),
        (
            "Numeric overflow or precision loss in column v. Use a wider DECIMAL type or reduce the range",
            "범위",
        ),
        ("Null key in incoming column id (None). Supply a value for every key", "키"),
        ("Empty CSV header at column 2. Give the column a name", "이름"),
        ("CSV header only. Add rows or set types: for id", "행"),
        (
            "Table name qa.a is too long. Use a shorter namespace and table name (255 UTF-8 bytes each)",
            "길이",
        ),
    ],
)
def test_safety_translation(message, korean):
    assert korean in translate_error("a: " + message, "ko")


@pytest.mark.parametrize(
    "expr",
    [
        "sum(array_element(make_array(v),1))",
        "sum(v) as total from a group by v+1",
    ],
)
def test_derived_overflow(expr):
    q = "select " + expr + ("" if " from " in expr else " from a")
    with pytest.raises(ValueError, match="range|overflow|CAST"):
        engine.transform(
            dict(type="sql", inputs=["a"], query=q),
            {"a": pa.table({"v": [2**63 - 1, 1]})},
        )


def test_decimal_avg(tmp_path):
    (tmp_path / "a.csv").write_text("v\n0.10\n0.20\n")
    path = job(
        tmp_path,
        "{path: a.csv, types: {v: decimal}}",
        "sql: SELECT avg(v) AS result FROM a",
    )
    jobs.run(tmp_path, path)
    assert output(tmp_path)["result"].to_pylist() == [Decimal("0.15")]


def test_comparison_function_types():
    data = {"a": pa.table({"id": ["001", "1"], "v": [1, 1]})}

    def where(condition):
        return engine.transform(
            dict(type="filter", inputs=["a"], condition=condition), data
        )

    assert len(where("id = array_element(make_array(id),1)")) == 2
    with pytest.raises(ValueError, match="CAST"):
        where("id = array_element(make_array(v),1)")


def test_missing_type(tmp_path):
    (tmp_path / "a.csv").write_text("id,v\n1,\n")
    with pytest.raises(ValueError, match="column v.*types"):
        jobs.run(tmp_path, job(tmp_path))


def test_multiline(tmp_path):
    (tmp_path / "a.csv").write_text('id,v\n1,"a\n""b"""\n2,"fail')
    with pytest.raises(ValueError, match="line 4"):
        jobs.run(tmp_path, job(tmp_path))


@pytest.mark.parametrize(
    "name", ["x?", "x*", "x[12]", "x space", "한글", "xx#", "x%20"]
)
def test_warehouse_in_project(tmp_path, name):
    root = tmp_path / name
    root.mkdir()
    (root / "a.csv").write_text("id\n1\n")
    jobs.run(root, job(root, mode="append"))
    assert output(root)["id"].to_pylist() == [1]
    assert list((root / ".icebrewer").rglob("*.parquet"))
    assert list(tmp_path.iterdir()) == [root]


def test_valid_narrow_decimal():
    data = {"a": pa.table({"v": [1, 2]})}
    result = engine.transform(
        dict(
            type="sql",
            inputs=["a"],
            query="select sum(cast(v as decimal(10,2))) from a",
        ),
        data,
    )
    assert result.column(0).to_pylist() == [Decimal("3.00")]


def test_legacy_warehouse(tmp_path):
    root = tmp_path / "old project"
    root.mkdir()
    old = storage.catalog(root)
    old.properties["warehouse"] = (root / ".icebrewer").as_uri()
    old.create_namespace("qa")
    t = pa.table({"id": [1]})
    old.create_table("qa.out", t.schema).append(t)
    (root / "a.csv").write_text("id\n2\n")
    with pytest.raises(ValueError, match="outside.*export"):
        jobs.run(root, job(root, mode="append"))
    assert output(root)["id"].to_pylist() == [1]


def test_external_snapshot_without_hashes(tmp_path):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("qa")
    t = pa.table({"id": [1]})
    cat.create_table("qa.out", t.schema).append(t)
    (tmp_path / "a.csv").write_text("id\n2\n")
    jobs.run(tmp_path, job(tmp_path, mode="append"))
    assert sorted(output(tmp_path)["id"].to_pylist()) == [1, 2]


@pytest.mark.parametrize(
    "filename,batch", [("a.json", "[{},{}]"), ("a.jsonl", "{}\n{}\n")]
)
@pytest.mark.parametrize("mode", ["append", "overwrite"])
def test_empty_objects_preserve_previous_table(tmp_path, filename, batch, mode):
    path = job(tmp_path, filename, mode=mode)
    source = tmp_path / filename
    source.write_text('{"id":1}\n')
    jobs.run(tmp_path, path)
    source.write_text(batch)
    with pytest.raises(ValueError, match="no columns"):
        jobs.run(tmp_path, path)
    assert output(tmp_path).to_pylist() == [{"id": 1}]
    source.write_text('[{"id":2},{}]')
    assert formats.read_file(source).to_pylist() == [{"id": 2}, {"id": None}]


def test_nonfinite_json_export(tmp_path):
    from icebrewer import export

    values = [float("nan"), float("inf"), float("-inf"), -0.0, 1.5, None]
    pq.write_table(pa.table({"value": values}), tmp_path / "source.parquet")
    jobs.run(tmp_path, job(tmp_path, "source.parquet"))
    target = tmp_path / "values.jsonl"
    export.export_file(tmp_path, "qa.out", target)
    result = formats.read_file(target)["value"].to_pylist()
    assert math.isnan(result[0])
    assert result[1:] == values[1:]
    assert math.copysign(1, result[3]) == -1
    assert formats.json_table('[{"v":"nan"},{"v":"inf"}]', None)["v"].to_pylist() == [
        "nan",
        "inf",
    ]


def test_no_column_publish(tmp_path):
    with pytest.raises(ValueError, match="no columns"):
        storage.load(
            storage.catalog(tmp_path),
            dict(table="qa.empty", mode="overwrite"),
            pa.table({}),
            "a",
            {},
            lambda *_: None,
        )


def test_repeat_sql_projection_without_database_extras(tmp_path):
    source = tmp_path / "a.csv"
    path = job(tmp_path, transform='sql: "SELECT id AS code FROM a"', mode="append")
    for value in ("001", "1"):
        source.write_text(f"id\n{value}\n")
        doc = pipeline.compile_graph(pipeline.parse(path.read_text()))
        assert preview.verify(doc, tmp_path, tmp_path, 1)["ok"]
        jobs.run(tmp_path, path)
    assert sorted(output(tmp_path)["code"].to_pylist()) == ["001", "1"]


def test_korean_file_error():
    message = (
        "a.csv: Invalid CSV quote on line 2. Close the field and double embedded quotes"
    )
    assert "a.csv: 2행" in translate_error(message, "ko")


@pytest.mark.parametrize("ext,sep", [("csv", ","), ("tsv", "\t")])
@pytest.mark.parametrize(
    "columns",
    [
        ["amount", "id"],
        ["id", "amount"],
        ["amount", "id", "tax", "customer", "price"],
        ["customer", "tax", "price", "amount", "id"],
    ],
)
def test_folder_decimal_alignment(tmp_path, ext, sep, columns):
    values = dict(
        amount=["1.1", "2.22", "3.333"],
        id=["7", "008", "9"],
        tax=["0.2222", "0.1", "0.33"],
        customer=["4", "5", "006"],
        price=["1.1", "2.12345678901234567", "3"],
    )
    count = 2 if len(columns) == 2 else 3
    for i in range(count):
        (tmp_path / f"{i}.{ext}").write_text(
            sep.join(columns) + "\n" + sep.join(values[k][i] for k in columns) + "\n"
        )
    types = "amount: decimal" + (", tax: decimal" if count == 3 else "")
    path = job(tmp_path, '{path: "*.' + ext + '", types: {' + types + "}}")
    jobs.run(tmp_path, path)
    table = output(tmp_path)
    for name in columns:
        expected = values[name][:count]
        if name not in ("id", "customer"):
            expected = list(map(Decimal, expected))
        assert table[name].to_pylist() == expected


@pytest.mark.parametrize("zone", ["", "Z", "+09:00"])
@pytest.mark.parametrize("fraction", [".123", ".123456", ".123456000"])
def test_csv_fractional_seconds(tmp_path, zone, fraction):
    from datetime import datetime

    value = "2026-01-02 03:04:05" + fraction + zone
    (tmp_path / "a.csv").write_text("ts\n" + value + "\n")
    jobs.run(tmp_path, job(tmp_path))
    col = output(tmp_path)["ts"]
    assert col.type.unit == "us"
    assert col.to_pylist() == [datetime.fromisoformat(value)]


def test_csv_reject_submicroseconds(tmp_path):
    (tmp_path / "a.csv").write_text("ts\n2026-01-02 03:04:05.123456001Z\n")
    with pytest.raises(ValueError, match="ts.*microsecond") as err:
        jobs.run(tmp_path, job(tmp_path))
    assert "마이크로초" in translate_error(str(err.value), "ko")
