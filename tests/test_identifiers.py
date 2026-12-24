import gzip

import pyarrow as pa
import pytest

from icebrewer import database, files, formats, jobs, pipeline, preview, storage

DOC = """collect:
  ids: ids.csv
serve:
  sales.codes: {from: ids, mode: upsert, key: id}
"""


@pytest.mark.parametrize("sql", [False, True])
def test_accounts(tmp_path, sql):
    source = tmp_path / "ids.csv"
    path = tmp_path / "codes.yaml"
    path.write_text(
        DOC.replace(
            "serve:", "transform:\n  paid: {from: ids, sql: SELECT * FROM ids}\nserve:"
        ).replace("from: ids, mode", "from: paid, mode")
        if sql
        else DOC
    )
    for key, amount in [("001", 11), ("1", 22), ("007", 33)]:
        source.write_text(f"id,value\n{key},{amount}\n")
        doc = pipeline.compile_graph(pipeline.parse(path.read_text()))
        report = preview.verify(doc, tmp_path, tmp_path, 1)
        assert report["ok"], report
        assert report["targets"]["sales.codes"]["preview"][0]["id"] == key
        jobs.run(tmp_path, path)
    table = storage.catalog(tmp_path).load_table("sales.codes").scan().to_arrow()
    assert sorted(zip(*table.to_pydict().values())) == [
        ("001", 11),
        ("007", 33),
        ("1", 22),
    ]


def test_integer_target(tmp_path):
    path = tmp_path / "codes.yaml"
    path.write_text(DOC)
    source = tmp_path / "ids.csv"
    source.write_text("id,value\n1,11\n")
    jobs.run(tmp_path, path)
    source.write_text("id,value\n001,22\n")
    with pytest.raises(ValueError, match="id.*integer.*text"):
        jobs.run(tmp_path, path)
    assert storage.catalog(tmp_path).load_table(
        "sales.codes"
    ).scan().to_arrow().to_pydict() == {"id": [1], "value": [11]}


def test_late_glob(tmp_path):
    for name, data in [("a", "1\t0\n"), ("b", "2\t0\n" * 300000 + '"007"\t0\n')]:
        (tmp_path / (name + ".tsv.gz")).write_bytes(
            gzip.compress(("code\tvalue\n" + data).encode())
        )
    for limit in [1, None]:
        t = files.read({"path": "*.tsv.gz"}, tmp_path, formats.read_file, limit)
        assert t.schema.types == [pa.string(), pa.int64()]
        assert t["code"][0].as_py() == "1"
        assert t["code"][-1].as_py() == ("1" if limit else "007")


def test_explicit(tmp_path):
    p = tmp_path / "ids.csv"
    p.write_text(
        "x;y;z;a;b;c;d;e;f\n0;0.5;9223372036854775808;+1;1;2024-01-01;007;-9223372036854775809;9223372036854775807\n"
    )
    s = pipeline.source(
        dict(path=p.name, delimiter=";", types={"b": "text", "c": "text"})
    )
    t = files.read(s, tmp_path, formats.read_file)
    assert list(t.to_pylist()[0].values()) == [
        0,
        0.5,
        "9223372036854775808",
        "+1",
        "1",
        "2024-01-01",
        "007",
        "-9223372036854775809",
        9223372036854775807,
    ]
    with pytest.raises(ValueError, match="types"):
        pipeline.source(dict(path=p.name, types={"x": "invalid"}))
    with pytest.raises(ValueError, match="Unknown CSV column"):
        formats.read_file(p, types={"bogus": "text"})
    with pytest.raises(ValueError, match="text"):
        formats.read_file(p, delimiter=";", types={"d": "integer"})


def test_kept_text(tmp_path, monkeypatch):
    path = tmp_path / "codes.yaml"
    path.write_text("""collect:
  ids: ids.csv
  other: {connection: local, table: accounts}
transform:
  both: {join: [ids, other], by: id}
serve:
  sales.codes: {from: both, mode: upsert, key: id, check: {min_rows: 2}}
""")
    (tmp_path / "ids.csv").write_text("id,value\n001,11\n")
    monkeypatch.setattr(database, "read", lambda s: pa.table({"id": ["001", "1"]}))
    with pytest.raises(ValueError, match="Expected at least"):
        jobs.run(tmp_path, path, "first")
    monkeypatch.setattr(database, "read", lambda s: pytest.fail("reread"))
    path.write_text(path.read_text().replace("min_rows: 2", "min_rows: 1"))
    assert jobs.run(tmp_path, path, resume=True)["run_id"] == "first"
    assert storage.catalog(tmp_path).load_table("sales.codes").scan().to_arrow()[
        "id"
    ].to_pylist() == ["001"]


@pytest.mark.parametrize("ending", ["csv", "csv.gz"])
def test_union_keeps_the_spelling_of_compressed_text(tmp_path, ending):
    for name, row in [("a", "1.50,007"), ("b", "2.00,8")]:
        data = f"price,code\n{row}\n".encode()
        if ending.endswith(".gz"):
            data = gzip.compress(data)
        (tmp_path / f"{name}.{ending}").write_bytes(data)
    path = tmp_path / "codes.yaml"
    path.write_text(f"""collect:
  a: a.{ending}
  b: b.{ending}
transform:
  both: {{union: [a, b]}}
serve:
  sales.codes:
    from: both
    mode: append
    columns: {{price: {{type: string}}, code: {{type: string}}}}
""")
    jobs.run(tmp_path, path)
    table = storage.catalog(tmp_path).load_table("sales.codes").scan().to_arrow()
    assert sorted(zip(*table.to_pydict().values())) == [("1.50", "007"), ("2.00", "8")]


# Every branch of identifier() and what only just misses it.
SPELLINGS = [
    *("007", "-007", "+007", "+5", "+0.5", "-0.5", "0", "-0", "0.5", "00", "-00"),
    *("00.5", "0101.21", "-01.", "01.", "01e3", "-01.5E+3", "0e5", "1.0", "10", "-7"),
    *("0x1F", "-0X1f", "0x", "0xG", "+0x1F", "x1", "1x0"),
    *("1e5", "1E5", "12E3", "-12E3", "1e+5", "1.5e3", "1e", "e5", ".5e3"),
    *("1234567890123456789", "12345678901234567890", "1234567890123456789.5"),
    *("9223372036854775807", "9223372036854775808", "09223372036854775807"),
    *("-9223372036854775808", "-9223372036854775809", "+9223372036854775808"),
    *(" 007", "007\t", "\t+5 ", " 12E3", " 0x1F\t", " 9223372036854775808 "),
    *("+-007", "-+5", "++5", "+", "- 007", "7 007", "a007", "", "   ", "n/a"),
]
LOOK = formats.MAYBE_IDENTIFIER


@pytest.mark.parametrize("token", SPELLINGS)
def test_the_first_look_changes_no_answer(monkeypatch, token):
    column = pa.chunked_array([["1", token, None]])
    for options in (
        {},
        {"spelled": False},
        {"fractions": True},
        {"overflow": False, "spelled": False},
    ):
        monkeypatch.setattr(formats, "MAYBE_IDENTIFIER", "")
        exact = formats.identifier(column, **options)
        monkeypatch.setattr(formats, "MAYBE_IDENTIFIER", LOOK)
        assert formats.identifier(column, **options) == exact, options


@pytest.mark.parametrize("first", ["1", "1.5"])
@pytest.mark.parametrize("token", SPELLINGS)
def test_the_quick_read_is_the_exact_read(tmp_path, monkeypatch, first, token):
    path = tmp_path / "a.csv"

    def outcome(options):
        try:
            table = formats.read_file(path, **options)
        except ValueError as error:
            return str(error)
        return table.schema, table.to_pylist()

    for header, row in (("v,w\n", f'"{token}",a\n'), ("", f"{token},a\n")):
        for bom in ("", "\ufeff"):
            path.write_text(bom + header + row + f"{first},b\n", encoding="utf-8")
            name = "v" if header else "column_1"
            for options in (
                {},
                {"types": {name: "integer"}},
                {"types": {name: "float"}},
                {"number_columns": (name,)},
            ):
                options = {"header": bool(header), **options}
                quick = outcome(options)
                with monkeypatch.context() as exact:
                    exact.setattr(formats, "MAYBE_IDENTIFIER", "")
                    exact.setattr(formats, "possible_identifiers", lambda *_: True)
                    assert outcome(options) == quick, (header, bom, options)


@pytest.mark.parametrize("delimiter", [",", ";", "\t", " ", "-", "x", "0"])
def test_hexadecimal_codes_are_found_whatever_separates_them(tmp_path, delimiter):
    path = tmp_path / "a.csv"
    for code in ('"0x1F"', "0x1F"):
        if delimiter in code:
            continue  # Unquoted, this delimiter would split the code.
        text = f"v{delimiter}w\n{code}{delimiter}1\n"
        path.write_text(text)
        table = formats.read_file(path, delimiter=delimiter)
        assert table["v"].to_pylist() == ["0x1F"], text
