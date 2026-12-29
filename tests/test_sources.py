"""Values of files, folders, databases and tables as a user's job reads them."""

import datetime as dt
import glob
import os
import stat
from datetime import date
from decimal import Decimal

import pyarrow as pa
import pytest
from pyarrow import csv as arrow_csv
from pyiceberg.types import StringType

from icebrewer import (
    database,
    engine,
    export,
    formats,
    i18n,
    jobs,
    memory,
    pipeline,
    preview,
    s3,
    source_schema,
    storage,
    table_step,
)


def job(root, collect, target="out", body="", mode="overwrite"):
    doc = pipeline.parse(f"""
collect:
  rows: {collect}
serve:
  sales.{target}:
    from: rows
    mode: {mode}
{body}""")
    return pipeline.compile_graph(doc)


def load(root, collect, target="out", body="", mode="overwrite"):
    engine.execute(job(root, collect, target, body, mode), root)
    return read(root, target)


def read(root, target="out"):
    table = storage.catalog(root).load_table("sales." + target)
    return table.scan().to_arrow()


def exported(root, target="out", **options):
    export.export_file(
        root, "sales." + target, root / "out.jsonl", overwrite=True, **options
    )
    return (root / "out.jsonl").read_text()


def test_current_columns_after_another_tool_changed_them(tmp_path):
    (tmp_path / "in.csv").write_text("id,secret,name\n1,s3cr3t,kim\n")
    load(tmp_path, "in.csv", "people")
    cat = storage.catalog(tmp_path)
    first = cat.load_table("sales.people").metadata.current_snapshot_id
    with cat.load_table("sales.people").update_schema(
        allow_incompatible_changes=True
    ) as update:
        update.delete_column("secret")
        update.rename_column("name", "full_name")
        update.add_column("city", StringType())
    current = ["id", "full_name", "city"]
    assert load(tmp_path, "{table: sales.people}").column_names == current
    # The editor's export names the current snapshot.
    for options in ({}, {"snapshot": str(first)}):
        assert "s3cr3t" not in exported(tmp_path, "people", **options)


def test_an_older_snapshot_keeps_its_columns(tmp_path):
    (tmp_path / "in.csv").write_text("id,name\n1,kim\n")
    load(tmp_path, "in.csv", "people")
    cat = storage.catalog(tmp_path)
    first = cat.load_table("sales.people").metadata.current_snapshot_id
    load(tmp_path, "in.csv", "people")
    with cat.load_table("sales.people").update_schema() as update:
        update.rename_column("name", "full_name")
    assert '"name": "kim"' in exported(tmp_path, "people", snapshot=str(first))
    old = load(tmp_path, f"{{table: sales.people, snapshot: {first}}}")
    assert old.column_names == ["id", "name"]


@pytest.mark.parametrize("end", ["\n", "\r\n", ""])
@pytest.mark.parametrize(
    "text, options, rows",
    [
        ('a,b{e}1,"x, y"{e}2,', {}, [(1, "x, y"), (2, None)]),
        ('a,b{e}"q",{e}"r",', {}, [("q", None), ("r", None)]),
        ('a,b{e}1,"x"{e}2,""', {}, [(1, "x"), (2, "")]),
        ("1,kim", {"header": False}, [(1, "kim")]),
        ("a,b", {}, []),
    ],
)
def test_a_csv_with_no_final_newline(tmp_path, text, options, rows, end):
    (tmp_path / "in.csv").write_bytes((text.format(e=end or "\n") + end).encode())
    table = formats.read_file(tmp_path / "in.csv", **options)
    assert [tuple(row.values()) for row in table.to_pylist()] == rows


@pytest.mark.parametrize(
    "values",
    [
        ["0x001F", "0x00FF"],
        ["0X1f", "7"],
        ["12E3", "1E5"],
        ["100", "1e05"],
        ["0101.21", "8471.30"],
    ],
)
def test_codes_stay_text(tmp_path, values):
    (tmp_path / "in.csv").write_text("v\n" + "\n".join(values) + "\n")
    assert formats.read_file(tmp_path / "in.csv")["v"].to_pylist() == values


@pytest.mark.parametrize(
    "values", [["1.50", "0.5"], ["1.5", "1e5"], ["1e+05", "2"], ["6.02E2"]]
)
def test_numbers_stay_numbers(tmp_path, values):
    (tmp_path / "in.csv").write_text("v\n" + "\n".join(values) + "\n")
    table = formats.read_file(tmp_path / "in.csv")
    assert table["v"].to_pylist() == [float(v) for v in values]


def test_a_declared_number_takes_these_spellings(tmp_path):
    (tmp_path / "in.csv").write_text("h,e,d\n0x1F,12E3,007.50\n")
    table = formats.read_file(
        tmp_path / "in.csv", types={"h": "integer", "e": "float", "d": "decimal"}
    )
    assert [str(v) for v in table.to_pylist()[0].values()] == ["31", "12000.0", "7.50"]


def test_a_code_in_one_file_makes_the_folder_text(tmp_path):
    (tmp_path / "a.csv").write_text("v\n0x1F\n")
    (tmp_path / "b.csv").write_text("v\n12\n")
    assert load(tmp_path, "'*.csv'")["v"].to_pylist() == ["0x1F", "12"]


def times(unit, value, zone=None):
    return pa.array([value, None], pa.timestamp(unit, zone))


@pytest.mark.parametrize("ext", ["parquet", "orc"])
def test_nanoseconds_which_lose_nothing_are_loaded(tmp_path, ext):
    from pyarrow import orc, parquet

    nanos = 1_700_000_000_123_456_000
    data = pa.table({"at": times("ns", nanos)})
    if ext == "parquet":
        clock = pa.array([3_600_000_000_000, None], pa.time64("ns"))
        nested = pa.array([{"at": nanos}, None], pa.struct([("at", pa.timestamp("ns"))]))
        data = data.append_column("clock", clock).append_column("nested", nested)
        parquet.write_table(data, tmp_path / "in.parquet", version="2.6")
    else:
        orc.write_table(data, tmp_path / "in.orc")
    load(tmp_path, f"in.{ext}")
    rows = read(tmp_path).to_pylist()
    at = dt.datetime(2023, 11, 14, 22, 13, 20, 123456)
    assert rows[0]["at"] == at
    if ext == "parquet":
        assert rows[0]["clock"] == dt.time(1)
        assert rows[0]["nested"] == {"at": at}


def test_finer_than_a_microsecond_says_what_to_do(tmp_path):
    from pyarrow import parquet

    data = pa.table({"the time": times("ns", 1_700_000_000_000_000_001)})
    parquet.write_table(data, tmp_path / "in.parquet", version="2.6")
    with pytest.raises(ValueError, match="the time.*date_trunc.*microseconds"):
        load(tmp_path, "in.parquet")
    doc = pipeline.parse("""
collect:
  rows: in.parquet
transform:
  cut:
    from: rows
    sql: SELECT date_trunc('microsecond', "the time") AS "the time" FROM rows
serve:
  sales.out:
    from: cut
    mode: overwrite
""")
    engine.execute(pipeline.compile_graph(doc), tmp_path)
    assert read(tmp_path).to_pylist() == [
        {"the time": dt.datetime(2023, 11, 14, 22, 13, 20)},
        {"the time": None},
    ]


@pytest.mark.parametrize("year", [1000, 2024, 9999])
def test_int96_keeps_the_year(tmp_path, year):
    from pyarrow import parquet

    at = dt.datetime(year, 1, 2, 3, 4, 5, 6)
    data = pa.table({"at": pa.array([at], pa.timestamp("us"))})
    parquet.write_table(
        data, tmp_path / "in.parquet", use_deprecated_int96_timestamps=True
    )
    load(tmp_path, "in.parquet")
    assert read(tmp_path).to_pylist() == [{"at": at}]


@pytest.mark.parametrize("value", ["09:00", "23:59:59"])
def test_csv_time_loads_as_time(tmp_path, value):
    (tmp_path / "in.csv").write_text(f"t\n{value}\n\n")
    load(tmp_path, "in.csv", mode="append")
    load(tmp_path, "in.csv", mode="append")
    want = dt.time.fromisoformat(value)
    assert read(tmp_path).column("t").to_pylist().count(want) == 2


def test_text_converts_to_a_time_column(tmp_path):
    (tmp_path / "in.jsonl").write_text('{"t": "09:00:00.000001"}\n')
    doc = pipeline.parse("""
collect:
  rows: in.jsonl
serve:
  sales.out:
    from: rows
    mode: append
    columns:
      t: {type: time}
""")
    engine.execute(pipeline.compile_graph(doc), tmp_path)
    engine.execute(pipeline.compile_graph(doc), tmp_path)
    assert read(tmp_path).column("t").to_pylist() == [dt.time(9, 0, 0, 1)] * 2


@pytest.mark.parametrize(
    "values, want",
    [
        (["9999-12-31 00:00:00.000", "NULL"], [dt.datetime(9999, 12, 31), None]),
        (
            ["1000-01-01T00:00:00.1234560", "2024-01-01"],
            [dt.datetime(1000, 1, 1, 0, 0, 0, 123456), dt.datetime(2024, 1, 1)],
        ),
        (
            ["9999-01-01 09:00:00.5+09:00", ""],
            [dt.datetime(9999, 1, 1, 0, 0, 0, 500000, dt.timezone.utc), None],
        ),
        (["09:00:00.5", "23:00"], [dt.time(9, 0, 0, 500000), dt.time(23)]),
        # Not times, or times of two kinds.
        (["9999-02-30 00:00:00.5"], ["9999-02-30 00:00:00.5"]),
        (
            ["9999-01-01 00:00:00.5", "9999-01-01 00:00:00.5Z"],
            ["9999-01-01 00:00:00.5", "9999-01-01 00:00:00.5Z"],
        ),
        (["25:00:00.5"], ["25:00:00.5"]),
    ],
)
def test_csv_times_with_fractions_in_any_year(tmp_path, values, want):
    (tmp_path / "in.csv").write_text("t,n\n" + "".join(f"{v},1\n" for v in values))
    load(tmp_path, "in.csv")
    assert read(tmp_path).column("t").to_pylist() == want


def test_far_timestamps_come_back_from_an_export(tmp_path):
    (tmp_path / "in.csv").write_text("t\n9999-12-31 00:00:00.000\n")
    load(tmp_path, "in.csv")
    export.export_file(tmp_path, "sales.out", tmp_path / "back.csv")
    first = read(tmp_path)
    assert load(tmp_path, "back.csv", "again").equals(first)


def test_far_timestamps_finer_than_a_microsecond(tmp_path):
    (tmp_path / "in.csv").write_text("t\n9999-12-31 00:00:00.1234567\n")
    with pytest.raises(ValueError, match="t has timestamps finer"):
        load(tmp_path, "in.csv")


@pytest.mark.parametrize(
    "value", ["0.30000000000000004", "1e+300", "9007199254740992", "-1.5e-300"]
)
def test_exact_doubles_under_a_float_type(tmp_path, value):
    (tmp_path / "in.csv").write_text(f"f\n{value}\n")
    load(tmp_path, "{path: in.csv, types: {f: float}}")
    assert read(tmp_path).column("f").to_pylist() == [float(value)]


@pytest.mark.parametrize(
    "value", ["9007199254740993", "0.1000000000000000000001", "1e400"]
)
def test_other_numbers_under_a_float_type_are_refused(tmp_path, value):
    (tmp_path / "in.csv").write_text(f"f\n{value}\n")
    with pytest.raises(ValueError, match="f loses precision"):
        load(tmp_path, "{path: in.csv, types: {f: float}}")


def folder(root, files):
    from pyarrow import parquet

    for name, content in files.items():
        if isinstance(content, str):
            (root / name).write_text(content)
        else:
            parquet.write_table(content, root / name)


@pytest.mark.parametrize(
    "one, two, want",
    [
        ("10", "10.5", [10.0, 10.5]),
        ("2024-01-02", "2024-01-03 04:00:00", [
            dt.datetime(2024, 1, 2), dt.datetime(2024, 1, 3, 4)
        ]),
        ("1e5", "1", ["1e5", "1"]),
        ("NA", "7", [None, 7]),
    ],
)
def test_csv_files_of_a_folder_combine(tmp_path, one, two, want):
    folder(tmp_path, {"a.csv": f"v,n\n{one},1\n", "b.csv": f"v,n\n{two},1\n"})
    load(tmp_path, "'*.csv'")
    assert read(tmp_path).column("v").to_pylist() == want


@pytest.mark.parametrize(
    "one, two, want",
    [
        ("1", "1.5", [1.0, 1.5]),
        ("1", "12345678901234567890", [1, 12345678901234567890]),
        ("1.5", "12345678901234567890", [Decimal("1.5"), 12345678901234567890]),
        ("[1]", "[1.5, null]", [[1.0], [1.5, None]]),
        ('{"a": 1}', '{"b": "x", "a": 2.5}', [
            {"a": 1.0, "b": None}, {"a": 2.5, "b": "x"}
        ]),
        ('[{"a": null}]', '[{"a": 1}]', [[{"a": None}], [{"a": 1}]]),
    ],
)
def test_json_files_of_a_folder_combine(tmp_path, one, two, want):
    folder(
        tmp_path,
        {
            "a.jsonl": f'{{"v": {one}, "n": 1}}\n',
            "b.jsonl": f'{{"n": 2, "v": {two}}}\n',
        },
    )
    load(tmp_path, "'*.jsonl'")
    assert read(tmp_path).column("v").to_pylist() == want


def test_typed_files_of_a_folder_combine(tmp_path):
    folder(
        tmp_path,
        {
            "a.parquet": pa.table(
                {
                    "i": pa.array([1], pa.int32()),
                    "d": pa.array([Decimal("1.50")], pa.decimal128(10, 2)),
                    "t": pa.array([dt.datetime(2024, 1, 1)], pa.timestamp("ms")),
                    "s": pa.array(["a"], pa.string()),
                    "e": pa.array([None], pa.string()),
                }
            ),
            "b.parquet": pa.table(
                {
                    "i": pa.array([2**40], pa.int64()),
                    "d": pa.array([Decimal("2.125")], pa.decimal128(12, 3)),
                    "t": pa.array([dt.datetime(2024, 1, 2)], pa.timestamp("us")),
                    "s": pa.array(["b"], pa.large_string()),
                    "e": pa.array([5], pa.int64()),
                }
            ),
        },
    )
    load(tmp_path, "'*.parquet'")
    rows = read(tmp_path).to_pylist()
    assert [r["i"] for r in rows] == [1, 2**40]
    assert [r["d"] for r in rows] == [Decimal("1.500"), Decimal("2.125")]
    assert [r["t"].day for r in rows] == [1, 2]
    assert [r["e"] for r in rows] == [None, 5]


@pytest.mark.parametrize(
    "files",
    [
        {"a.csv": "v\n1\n", "b.csv": "v\nabc\n"},
        {"a.csv": "v\n1.5\n", "b.csv": "v\n12345678901234567890.5\n", "c.csv": "v\nx\n"},
        {"a.jsonl": '{"v": [1]}', "b.jsonl": '{"v": ["1"]}'},
        {"a.csv": "v\ntrue\n", "b.csv": "v\n2024-01-01\n"},
        {"a.csv": "v\n2024-01-01\n", "b.csv": "v\n2024-01-01T00:00:00Z\n"},
    ],
)
def test_files_which_do_not_combine_name_the_column(tmp_path, files):
    folder(tmp_path, files)
    ext = next(iter(files)).split(".")[1]
    with pytest.raises(ValueError, match="Column v is .* in .*Use one type"):
        load(tmp_path, f"'*.{ext}'")


def test_an_integer_which_a_double_cannot_hold_is_not_rounded(tmp_path):
    folder(tmp_path, {"a.csv": "v\n9007199254740993\n", "b.csv": "v\n1.5\n"})
    with pytest.raises(ValueError, match="Column v in .*b.csv|Column v in .*a.csv"):
        load(tmp_path, "'*.csv'")


def test_editor_reads_the_schema_of_a_folder(tmp_path):
    folder(
        tmp_path,
        {
            "a.parquet": pa.table({"v": pa.array([1], pa.int32())}),
            "b.parquet": pa.table({"v": pa.array([1.5])}),
        },
    )
    found = source_schema.local_schema(tmp_path, {"path": "*.parquet"})
    assert found.field("v").type == pa.float64()


@pytest.mark.parametrize("ext", ["csv", "jsonl"])
def test_small_decimals_are_exported_in_plain_digits(tmp_path, ext):
    from pyarrow import parquet

    values = [Decimal("0.0000000100"), Decimal("-0.0000000001"), Decimal(0), None]
    data = pa.table({"d": pa.array(values, pa.decimal128(20, 10))})
    parquet.write_table(data, tmp_path / "in.parquet")
    load(tmp_path, "in.parquet")
    export.export_file(tmp_path, "sales.out", tmp_path / f"back.{ext}")
    text = (tmp_path / f"back.{ext}").read_text()
    assert "E-" not in text and "0.0000000100" in text
    again = "{path: back.csv, types: {d: decimal}}" if ext == "csv" else "back.jsonl"
    back = load(tmp_path, again, "again").column("d").to_pylist()
    assert [None if v is None else Decimal(v) for v in back] == values


@pytest.mark.parametrize("word", ["NA", "NULL", "NaN", "N/A", "null", '""', ""])
@pytest.mark.parametrize("files", [1, 2])
def test_missing_values_under_a_decimal_type(tmp_path, word, files):
    if files == 1:
        folder(tmp_path, {"a.csv": f"d,n\n1.50,1\n{word},2\n"})
    else:
        folder(tmp_path, {"a.csv": "d,n\n1.50,1\n", "b.csv": f"d,n\n{word},2\n"})
    load(tmp_path, "{path: '*.csv', types: {d: decimal}}")
    assert read(tmp_path).column("d").to_pylist() == [Decimal("1.50"), None]


@pytest.mark.parametrize("word", ["abc", "inf"])
def test_a_word_under_a_decimal_type(tmp_path, word):
    folder(tmp_path, {"a.csv": f"d\n{word}\n"})
    with pytest.raises(ValueError, match="d has a value which is not a number"):
        load(tmp_path, "{path: a.csv, types: {d: decimal}}")


@pytest.mark.parametrize("mode, key", [("append", ""), ("upsert", "key: id")])
def test_a_new_file_with_only_a_header_adds_nothing(tmp_path, mode, key):
    doc = pipeline.compile_graph(pipeline.parse(f"""
collect:
  rows: {{path: '*.csv', only_new: true}}
serve:
  sales.out:
    from: rows
    mode: {mode}
    {key}
"""))
    folder(tmp_path, {"a.csv": "id,v\n1,x\n"})
    engine.execute(doc, tmp_path)
    folder(tmp_path, {"b.csv": "id,v\n"})
    results = engine.execute(doc, tmp_path)
    assert len(read(tmp_path)) == 1, results
    folder(tmp_path, {"c.csv": "id,v\n2,y\n"})
    engine.execute(doc, tmp_path)
    assert sorted(read(tmp_path).column("id").to_pylist()) == [1, 2]


def test_a_header_alone_cannot_create_a_table(tmp_path):
    folder(tmp_path, {"a.csv": "id,v\n"})
    with pytest.raises(ValueError, match="header only"):
        load(tmp_path, "{path: '*.csv', only_new: true}", mode="append")


@pytest.mark.parametrize(
    "line, message",
    [
        ('{"items": [{}]}', "Column items has only empty objects"),
        ('{"meta": {}}', "Column meta has only empty objects"),
        ('{"tags": []}', "No type for column tags, which has only missing"),
        ('{"meta": {"note": null, "k": 1}}', "No type for column meta.note,"),
        ('{"deep": [{"m": {"d": null}}]}', "No type for column deep.m.d,"),
    ],
)
def test_nested_fields_without_a_type_are_named(tmp_path, line, message):
    folder(tmp_path, {"a.jsonl": line + "\n"})
    with pytest.raises(ValueError, match=message):
        load(tmp_path, "a.jsonl")


def test_empty_objects_still_load_into_an_existing_column(tmp_path):
    folder(tmp_path, {"a.jsonl": '{"id": 1, "meta": {"k": 1}}\n'})
    load(tmp_path, "a.jsonl", mode="append")
    folder(tmp_path, {"a.jsonl": '{"id": 2, "meta": {}}\n'})
    load(tmp_path, "a.jsonl", mode="append")
    found = read(tmp_path).column("meta").to_pylist()
    assert sorted(found, key=str) == [{"k": 1}, {"k": None}]


@pytest.mark.parametrize(
    "pattern", ["*.csv", "**/*.csv", "a/*", ".h/*.csv", "a/.*", "a/.x.csv", "**"]
)
def test_patterns_find_the_same_names_on_s3_as_locally(tmp_path, pattern):
    keys = ["p.csv", ".h.csv", "a/x.csv", "a/.x.csv", ".h/y.csv", "a/.h/z.csv"]
    for key in keys:
        (tmp_path / key).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / key).write_text("v\n1\n")
    local = {
        p for p in glob.glob(pattern, root_dir=tmp_path, recursive=True)
        if (tmp_path / p).is_file()
    }
    assert {key for key in keys if s3.match(key, pattern)} == local


def test_exported_files_have_the_usual_permissions(tmp_path):
    folder(tmp_path, {"a.csv": "v\n1\n"})
    load(tmp_path, "a.csv")
    old = os.umask(0o022)
    try:
        export.export_file(tmp_path, "sales.out", tmp_path / "new.csv")
        (tmp_path / "old.csv").write_text("x")
        (tmp_path / "old.csv").chmod(0o664)
        export.export_file(tmp_path, "sales.out", tmp_path / "old.csv", overwrite=True)
    finally:
        os.umask(old)
    assert stat.S_IMODE((tmp_path / "new.csv").stat().st_mode) == 0o644
    assert stat.S_IMODE((tmp_path / "old.csv").stat().st_mode) == 0o664


@pytest.mark.parametrize(
    "name, message",
    [("no/x.csv", "folder does not exist"), ("dir.csv", "a folder. Give a file")],
)
def test_export_to_an_impossible_place(tmp_path, name, message):
    folder(tmp_path, {"a.csv": "v\n1\n"})
    load(tmp_path, "a.csv")
    (tmp_path / "dir.csv").mkdir()
    with pytest.raises(ValueError, match=message):
        export.export_file(tmp_path, "sales.out", tmp_path / name, overwrite=True)
    assert not list(tmp_path.glob(".*.tmp"))


def test_unsigned_numbers_load_as_long(tmp_path):
    big = pa.table({"v": pa.array([3_000_000_000], pa.uint32())})
    folder(tmp_path, {"a.parquet": big})
    load(tmp_path, "a.parquet")
    assert read(tmp_path).to_pylist() == [{"v": 3_000_000_000}]
    assert str(read(tmp_path).schema.field("v").type) == "int64"


def test_unsigned_numbers_still_fill_an_int_column(tmp_path):
    folder(tmp_path, {"a.csv": "v\n1\n"})
    types = "{type: int}"
    spec = f"""
collect:
  rows: a.csv
serve:
  sales.out:
    from: rows
    mode: append
    columns:
      v: {types}
"""
    engine.execute(pipeline.compile_graph(pipeline.parse(spec)), tmp_path)
    folder(tmp_path, {"b.parquet": pa.table({"v": pa.array([2], pa.uint32())})})
    load(tmp_path, "b.parquet", mode="append")
    assert sorted(read(tmp_path).column("v").to_pylist()) == [1, 2]


def test_an_unsigned_number_beyond_long_names_the_column(tmp_path):
    big = pa.table({"the v": pa.array([2**63], pa.uint64())})
    folder(tmp_path, {"a.parquet": big})
    with pytest.raises(ValueError, match="the v has whole numbers above.*CAST"):
        load(tmp_path, "a.parquet")


@pytest.mark.parametrize(
    "one, two",
    [('"1"', "1"), ("NaN", "true"), ('"a"', "true"), ("[1]", '{"a": 1}')],
)
def test_mixed_json_types_name_the_column(tmp_path, one, two):
    folder(tmp_path, {"a.jsonl": f'{{"v": {one}}}\n{{"v": {two}}}\n'})
    with pytest.raises(ValueError, match="Column v mixes"):
        load(tmp_path, "a.jsonl")


def test_a_document_in_another_encoding(tmp_path):
    (tmp_path / "n.txt").write_bytes("한글".encode("cp949"))
    with pytest.raises(ValueError, match="not UTF-8 at byte 0. Save it as UTF-8"):
        load(tmp_path, "n.txt")


@pytest.mark.parametrize("value", ["0000-01-01", "0000-01-01 00:00:00"])
def test_a_year_zero_names_the_column(tmp_path, value):
    folder(tmp_path, {"a.csv": f"d\n{value}\n"})
    with pytest.raises(ValueError, match="Column d has a date before year 1"):
        load(tmp_path, "a.csv")


def test_avro_uuid_is_text(tmp_path):
    fastavro = pytest.importorskip("fastavro")
    name = {"type": "string", "logicalType": "uuid"}
    schema = {
        "type": "record",
        "name": "R",
        "fields": [
            {"name": "id", "type": name},
            {"name": "all", "type": {"type": "array", "items": name}},
        ],
    }
    value = "00000000-0000-0000-0000-000000000001"
    with (tmp_path / "a.avro").open("wb") as stream:
        fastavro.writer(stream, schema, [{"id": value, "all": [value]}])
    load(tmp_path, "a.avro")
    assert read(tmp_path).to_pylist() == [{"id": value, "all": [value]}]


def test_a_negative_scale_is_a_readable_query(tmp_path):
    step = {"query": "SELECT 12345::numeric(3,-2) AS v"}
    assert database.statement(step, "postgres") == step["query"]
    with pytest.raises(ValueError, match="read-only SELECT"):
        database.statement({"query": "DELETE FROM t WHERE a = 1"}, "postgres")


def test_an_export_at_the_memory_limit_says_what_to_raise(tmp_path):
    folder(tmp_path, {"a.csv": "v\n1\n"})
    load(tmp_path, "a.csv")
    with memory.override("1MB"):
        with pytest.raises(ValueError, match="export of sales.out.*--memory"):
            export.export_file(tmp_path, "sales.out", tmp_path / "x.csv")
    assert not (tmp_path / "x.csv").exists()


@pytest.mark.parametrize("data", [b"", b"hello", b"%PDF-1.4\n1 0 obj\n<<"])
def test_a_damaged_pdf_says_what_to_do(tmp_path, data):
    pytest.importorskip("pypdfium2")
    (tmp_path / "a.pdf").write_bytes(data)
    with pytest.raises(ValueError, match="a.pdf: Cannot read this PDF.*save a new"):
        load(tmp_path, "a.pdf")


def test_a_protected_pdf_says_what_to_do(tmp_path):
    pytest.importorskip("pypdfium2")
    pypdf = pytest.importorskip("pypdf")
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.encrypt("secret", "owner", algorithm="RC4-128")
    with (tmp_path / "a.pdf").open("wb") as stream:
        writer.write(stream)
    with pytest.raises(ValueError, match="a.pdf: The PDF needs a password"):
        load(tmp_path, "a.pdf")


def serve(root, mode="append", extra="", source="a.csv"):
    doc = pipeline.compile_graph(pipeline.parse(f"""
collect:
  rows: {source}
serve:
  sales.out:
    from: rows
    mode: {mode}
{extra}"""))
    return engine.execute(doc, root)


def existing(root, dtype, values):
    """A table which another tool made, such as an int column from Spark."""
    cat = storage.catalog(root)
    cat.create_namespace_if_not_exists("sales")
    data = pa.table({"v": pa.array(values, dtype), "n": pa.array([0] * len(values))})
    cat.create_table("sales.out", data.schema).append(data)


@pytest.mark.parametrize(
    "mode, extra",
    [
        ("append", ""),
        ("overwrite", ""),
        ("upsert", "    key: n\n"),
        ("replace_date", "    date_column: d\n"),
    ],
)
def test_a_day_of_whole_numbers_loads_into_a_double(tmp_path, mode, extra):
    day = dt.datetime.now(dt.timezone.utc).date().isoformat()
    head = "run_date: {days_ago: 0}\n" if mode == "replace_date" else ""
    path = tmp_path / "job.yaml"
    path.write_text(
        f"{head}collect:\n  rows: a.csv\nserve:\n  sales.out:\n"
        f"    from: rows\n    mode: {mode}\n{extra}"
    )
    folder(tmp_path, {"a.csv": f"n,d,v\n1,{day},10.5\n"})
    jobs.run(tmp_path, path, date=day if head else None)
    folder(tmp_path, {"a.csv": f"n,d,v\n2,{day},10\n"})
    doc = pipeline.compile_graph(pipeline.parse(path.read_text()))
    assert preview.verify(doc, tmp_path, tmp_path, date=day if head else None)["ok"]
    jobs.run(tmp_path, path, date=day if head else None)
    assert 10.0 in read(tmp_path).column("v").to_pylist()
    assert read(tmp_path).schema.field("v").type == pa.float64()


@pytest.mark.parametrize(
    "dtype, old, text, want",
    [
        (pa.int32(), 1, "2", 2),
        (pa.int32(), 1, "2.0", 2),
        (pa.int64(), 1, "3.00", 3),
        (pa.float32(), 1.5, "2.25", 2.25),
        (pa.float64(), 1.5, "7", 7.0),
        (pa.decimal128(10, 2), Decimal("1.00"), "0.1", Decimal("0.10")),
        (pa.decimal128(10, 2), Decimal("1.00"), "3", Decimal("3.00")),
        (pa.timestamp("us"), dt.datetime(2024, 1, 1), "2024-02-03",
         dt.datetime(2024, 2, 3)),
    ],
)
def test_a_column_of_another_tool_takes_the_same_value(
    tmp_path, dtype, old, text, want
):
    existing(tmp_path, dtype, [old])
    folder(tmp_path, {"a.csv": f"v,n\n{text},1\n"})
    serve(tmp_path)
    assert want in read(tmp_path).column("v").to_pylist()


@pytest.mark.parametrize(
    "dtype, old, text",
    [
        (pa.int32(), 1, "2.5"),
        (pa.int32(), 1, "3000000000"),
        (pa.float32(), 1.5, "0.1234567891"),
        (pa.float64(), 1.5, "9007199254740993"),
        (pa.decimal128(10, 2), Decimal("1.00"), "0.125"),
        (pa.int64(), 1, "abc"),
        (pa.bool_(), True, "1.5"),
    ],
)
def test_a_value_which_would_change_is_refused(tmp_path, dtype, old, text):
    existing(tmp_path, dtype, [old])
    folder(tmp_path, {"a.csv": f"v,n\n{text},1\n"})
    with pytest.raises(ValueError, match="column v|for v"):
        serve(tmp_path)
    assert len(read(tmp_path)) == 1


@pytest.mark.parametrize(
    "source, target",
    [
        (pa.int64(), "double"),
        (pa.float64(), "long"),
        (pa.float64(), "decimal(38,6)"),
        (pa.decimal128(30, 4), "double"),
        (pa.decimal128(38, 2), "decimal(12,2)"),
        (pa.int64(), "decimal(20,2)"),
        (pa.date32(), "timestamp"),
    ],
)
def test_large_columns_convert_natively(monkeypatch, source, target):
    plain = pa.array([1, 2, None] * 1000, pa.int32())
    if pa.types.is_date(source):
        values = plain.cast(source)
    else:
        values = plain.cast(pa.int64()).cast(source)
    monkeypatch.setattr(table_step, "converter", lambda *a: pytest.fail("Python"))
    found = table_step.convert("v", pa.chunked_array([values]), target)
    assert found.null_count == 1000


def test_raw_copies_and_transform_only_take_whole_numbers(tmp_path):
    path = tmp_path / "job.yaml"
    path.write_text(
        "collect:\n  rows: {path: a.csv, save_raw: raw.a}\n"
        "serve:\n  sales.out:\n    from: rows\n    mode: append\n"
    )
    folder(tmp_path, {"a.csv": "v\n1.5\n"})
    jobs.run(tmp_path, path)
    folder(tmp_path, {"a.csv": "v\n2\n"})
    jobs.run(tmp_path, path)
    jobs.run(tmp_path, path, transform_only=True)
    assert read(tmp_path).schema.field("v").type == pa.float64()


def kinds(root):
    table = storage.catalog(root).load_table("sales.out")
    return [str(field.field_type) for field in table.schema().fields]


@pytest.mark.parametrize(
    "mode, extra, raw",
    [
        ("append", "", ""),
        ("overwrite", "", ""),
        ("upsert", "    key: id\n", ""),
        ("overwrite", "", ", save_raw: raw.a"),
    ],
)
@pytest.mark.parametrize(
    "ext, second",
    [
        ("csv", "id,x,note,tags,meta\n2,,,,\n"),
        ("jsonl", '{"id": 2, "x": null, "note": null, "tags": [], "meta": null}\n'),
    ],
)
def test_an_empty_column_takes_the_type_of_the_table(
    tmp_path, mode, extra, raw, ext, second
):
    doc = pipeline.compile_graph(pipeline.parse(f"""
collect:
  rows: {{path: a.{ext}{raw}}}
serve:
  sales.out:
    from: rows
    mode: {mode}
{extra}"""))
    first = (
        "id,x,note,tags,meta\n1,1.5,a,b,c\n"
        if ext == "csv"
        else '{"id": 1, "x": 1.5, "note": "a", "tags": ["b"], "meta": {"k": 1}}\n'
    )
    folder(tmp_path, {f"a.{ext}": first})
    engine.execute(doc, tmp_path)
    types = kinds(tmp_path)
    folder(tmp_path, {f"a.{ext}": second})
    assert preview.verify(doc, tmp_path, tmp_path)["ok"]
    engine.execute(doc, tmp_path)
    assert kinds(tmp_path) == types
    row = read(tmp_path).sort_by("id").to_pylist()[-1]
    assert row["id"] == 2 and row["x"] is None and row["note"] is None


def test_a_typed_empty_column_takes_the_type_of_the_table(tmp_path):
    existing(tmp_path, pa.float64(), [1.5])
    empty = pa.table({"v": pa.array([None], pa.string()), "n": pa.array([1])})
    folder(tmp_path, {"a.parquet": empty})
    serve(tmp_path, source="a.parquet")
    assert read(tmp_path).column("v").null_count == 1


def test_a_required_column_still_refuses_no_value(tmp_path):
    existing(tmp_path, pa.float64(), [1.5])
    folder(tmp_path, {"a.csv": "v,n\n,1\n"})
    with pytest.raises(ValueError, match="Required column v has a NULL"):
        serve(tmp_path, extra="    columns:\n      v: {required: true}\n")


def test_a_new_table_says_why_it_cannot_take_an_empty_column(tmp_path):
    folder(tmp_path, {"a.csv": "v,n\n,1\n"})
    with pytest.raises(ValueError, match="column v: it has no value in any row.*types: {v: text}"):
        serve(tmp_path)


def test_a_mismatch_names_only_the_column_which_differs(tmp_path):
    folder(tmp_path, {"a.jsonl": '{"t": {"k": 1}, "s": "a"}\n'})
    serve(tmp_path, source="a.jsonl")
    folder(tmp_path, {"a.jsonl": '{"t": {"k": 1}, "s": 5}\n'})
    with pytest.raises(ValueError) as error:
        serve(tmp_path, source="a.jsonl")
    assert "s expected string incoming long" in str(error.value)
    assert "Column t" not in str(error.value) and "for t " not in str(error.value)


def test_a_decimal_which_does_not_fit_names_the_column(tmp_path):
    existing(tmp_path, pa.decimal128(38, 2), [Decimal("1.00")])
    data = pa.table({"v": pa.array([Decimal("1.505")]), "n": pa.array([1])})
    folder(tmp_path, {"a.parquet": data})
    with pytest.raises(ValueError, match="column v.*1.505"):
        serve(tmp_path, source="a.parquet")


@pytest.mark.parametrize(
    "dtype, value, advice",
    [
        (pa.decimal128(38, 0), "2.5", '"decimal(18,2)"'),
        (pa.int64(), "2.505", '"decimal(18,3)"'),
        (pa.int32(), "1099511627776", "long"),
        (pa.float32(), "0.1", "double"),
    ],
)
def test_a_number_which_does_not_fit_says_what_helps(tmp_path, dtype, value, advice):
    existing(tmp_path, dtype, [1])
    folder(tmp_path, {"a.csv": f"v,n\n{value},1\n"})
    with pytest.raises(ValueError) as error:
        serve(tmp_path)
    wanted = "or load into a new table with columns: {v: {type: " + advice + "}}"
    assert wanted in str(error.value)
    shown = i18n.translate_error(str(error.value).split("publish: ")[-1], "ko")
    assert "새 테이블" in shown and advice in shown


DAYS = ["1,2.5", "2,3", "3,", "", "5,1.25"]


@pytest.mark.parametrize("mode, extra", [("append", ""), ("upsert", "    key: id\n")])
def test_new_files_of_whole_and_empty_days_load(tmp_path, mode, extra):
    doc = pipeline.compile_graph(pipeline.parse(f"""
collect:
  rows: {{path: '*.csv', only_new: true}}
serve:
  sales.out:
    from: rows
    mode: {mode}
{extra}"""))
    for i, row in enumerate(DAYS):
        folder(tmp_path, {f"f{i}.csv": f"id,x\n{row}\n" if row else "id,x\n"})
        engine.execute(doc, tmp_path)
    loaded = read(tmp_path).sort_by("id")["x"].to_pylist()
    assert loaded == [2.5, 3.0, None, 1.25]


def test_dated_files_of_whole_and_empty_days_replace_their_date(tmp_path):
    (tmp_path / "job.yaml").write_text("""
run_date: {days_ago: 1}
collect:
  rows: {path: '{run_date}.csv'}
transform:
  t:
    from: rows
    sql: SELECT *, $run_date AS d FROM rows
serve:
  sales.out:
    from: t
    mode: replace_date
    date_column: d
""")
    for i, row in enumerate(DAYS):
        if not row:
            continue
        day = f"2026-01-0{i + 1}"
        folder(tmp_path, {f"{day}.csv": f"id,x\n{row}\n"})
        jobs.run(tmp_path, tmp_path / "job.yaml", date=day)
    loaded = read(tmp_path).sort_by("id")["x"].to_pylist()
    assert loaded == [2.5, 3.0, None, 1.25]


@pytest.mark.parametrize(
    "one, other", [("1.5", "1e5"), ("1e16", "0.5"), ("2.5\n3", "1E5\n7")]
)
def test_the_fractions_of_another_file_make_an_exponent_a_number(tmp_path, one, other):
    folder(tmp_path, {"a.csv": f"v\n{one}\n", "b.csv": f"v\n{other}\n"})
    serve(tmp_path, source="'*.csv'")
    values = [float(v) for v in f"{one}\n{other}".split()]
    assert sorted(float(v) for v in read(tmp_path)["v"].to_pylist()) == sorted(values)


@pytest.mark.parametrize("dtype", [pa.float32(), pa.float64(), pa.decimal128(38, 2)])
def test_an_existing_fraction_column_takes_exponents(tmp_path, dtype):
    existing(tmp_path, dtype, [1])
    folder(tmp_path, {"a.csv": "v,n\n5,2\n7,3\n1e5,4\n"})
    serve(tmp_path)
    assert sorted(float(v) for v in read(tmp_path)["v"].to_pylist()) == [1, 5, 7, 1e5]


@pytest.mark.parametrize("code", ["0x1F", "001", "01e5"])
def test_codes_stay_codes_beside_a_fraction_column(tmp_path, code):
    existing(tmp_path, pa.float64(), [1])
    folder(tmp_path, {"a.csv": f"v,n\n{code},2\n"})
    with pytest.raises(ValueError):
        serve(tmp_path)


def test_an_integer_column_says_nothing_about_an_exponent(tmp_path):
    existing(tmp_path, pa.int64(), [1])
    folder(tmp_path, {"a.csv": "v,n\n12E3,2\n"})
    with pytest.raises(ValueError):
        serve(tmp_path)


@pytest.mark.parametrize(
    "value",
    ["2", "1.5", "2026-01-01", "2026-01-01 10:00:00", "10:00:00", "true"],
)
def test_words_for_missing_values_in_a_later_batch(tmp_path, value):
    doc = pipeline.compile_graph(pipeline.parse("""
collect:
  rows: {path: '*.csv', only_new: true}
serve:
  sales.out:
    from: rows
    mode: append
"""))
    words = arrow_csv.ConvertOptions().null_values
    for i, word in enumerate([value, *words]):
        folder(tmp_path, {f"f{i:02}.csv": f"i,v\n{i},{word}\n"})
        engine.execute(doc, tmp_path)
    assert read(tmp_path)["v"].null_count == len(words)


@pytest.mark.parametrize(
    "scheme", ["s3a", "s3n", "S3", "gs", "hdfs", "abfss", "https", "file"]
)
def test_another_scheme_says_which_addresses_work(tmp_path, scheme):
    with pytest.raises(ValueError, match=f"Cannot read {scheme}:// addresses") as error:
        serve(tmp_path, source=f"'{scheme}://bucket/a.csv'")
    shown = i18n.translate_error(str(error.value).split(": ", 1)[-1], "ko")
    assert "주소는 읽을 수 없어요" in shown


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize(
    "code, other",
    [("00", "10"), ("1e5", "1.5"), ("1.5", "0.12345678901234567890")],
)
def test_a_missing_word_stays_missing_when_its_part_is_read_again(
    tmp_path, code, other, first
):
    # A code, an exponent and a decimal each have the part with n/a read again.
    worded, dated = f"id,v\n{code},n/a\n", f"id,v\n{other},2026-01-01\n"
    if first:
        files_ = {"0.csv": worded, "1.csv": dated}
    else:
        files_ = {"0.csv": dated, "1.csv": worded}
    folder(tmp_path, files_)
    serve(tmp_path, source="'*.csv'")
    loaded = read(tmp_path)
    assert sorted(loaded["v"].to_pylist(), key=str) == [date(2026, 1, 1), None]
