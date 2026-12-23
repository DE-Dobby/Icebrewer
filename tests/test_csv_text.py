import gzip

import pyarrow as pa
import pytest

from icebrewer import (
    engine,
    export,
    files,
    formats,
    jobs,
    pipeline,
    preview,
    storage,
    upsert,
)


@pytest.mark.parametrize("header", [True, False])
@pytest.mark.parametrize("limit", [None, 3])
def test_text(tmp_path, header, limit):
    path = tmp_path / "a.csv.gz"
    data = (
        ("id;v\r\n" if header else "")
        + '1;\r\n2;""\r\n3;"한국;어\n""예"""\r\n4;NA\r\n5;NULL\r\n6;null\r\n7;N/A\r\n8;nan\r\n'
    )
    path.write_bytes(gzip.compress(data.encode("cp949")))
    table = formats.read_file(
        path, limit, header=header, encoding="cp949", delimiter=";"
    )
    assert (
        table.column(1).to_pylist()
        == [None, "", '한국;어\n"예"', "NA", "NULL", "null", "N/A", "nan"][:limit]
    )


def test_null_inference(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text('i,d,b,v,w,empty\n42,2026-01-01,true,"",NA,\nNA,NULL,null,,NULL,\n')
    t = formats.read_file(p)
    assert t.schema.types == [
        pa.int64(),
        pa.date32(),
        pa.bool_(),
        pa.string(),
        pa.string(),
        pa.null(),
    ]
    assert t["v"].to_pylist() == ["", None]
    assert t["w"].to_pylist() == ["NA", "NULL"]
    assert all(t.column(i).null_count == 1 for i in range(3))


def test_keys(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("id,v\n1,x\n2,\n")
    t = formats.read_file(p)
    with pytest.raises(ValueError, match="Null key"):
        upsert.validate_keys(t, ["v"], "incoming")
    with pytest.raises(ValueError, match="not_null"):
        engine.verify(dict(not_null=["v"]), t, False)
    joined = engine.transform(
        dict(type="join", inputs=["a", "b"], key="v"), {"a": t, "b": t}
    )
    assert joined["v"].to_pylist() == ["x"]


@pytest.mark.parametrize("single", [True, False])
def test_export(tmp_path, single):
    values = [None, "", "NULL", '한글,\n"영문"']
    table = pa.table({"v": values})
    if not single:
        table = table.append_column("id", pa.array(range(4)))
    storage.load(
        storage.catalog(tmp_path),
        dict(table="qa.out", mode="overwrite"),
        table,
        "one",
        {},
        lambda *_: None,
    )
    p = tmp_path / "round.csv"
    export.export_file(tmp_path, "qa.out", p)
    assert formats.read_file(p)["v"].to_pylist() == values


def test_glob_and_raw(tmp_path):
    (tmp_path / "a.csv").write_text("id,v\n1,\n")
    (tmp_path / "b.csv").write_text('id,v\n2,""\n3,서울\n')
    path = tmp_path / "q.yaml"
    path.write_text("""collect:
  a: {path: '*.csv', save_raw: raw.a, only_new: true}
serve:
  qa.out: {from: a, mode: overwrite}
""")
    doc = pipeline.compile_graph(pipeline.parse(path.read_text()))
    assert preview.verify(doc, tmp_path, tmp_path)["ok"]
    jobs.run(tmp_path, path)
    jobs.run(tmp_path, path)
    for name in ["raw.a", "qa.out"]:
        data = (
            storage.catalog(tmp_path).load_table(name).scan().to_arrow().sort_by("id")
        )
        assert data["v"].to_pylist() == [None, "", "서울"]
    (tmp_path / "c.csv").write_text("id,v\n4,42\n")
    with pytest.raises(ValueError, match="incompatible|Unable to merge"):
        files.read(dict(path="*.csv"), tmp_path, formats.read_file)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("header", [True, False])
@pytest.mark.parametrize("multiple", [True, False])
def test_blank_records(tmp_path, newline, header, multiple):
    rows = ["", "서울", "", "", "부산", ""]
    if multiple:
        rows = [value and value + ",x" for value in rows]
        rows.insert(3, ",")
    if header:
        rows = ["", "city,region" if multiple else "city", *rows]
    data = (newline.join(rows) + newline).encode()
    path = tmp_path / "cities.csv.gz"
    path.write_bytes(gzip.compress(data))
    values = (
        ["서울", None, "부산"] if multiple else [None, "서울", None, None, "부산", None]
    )
    for limit in [None, 1, 2, 3]:
        assert (
            formats.read_file(path, limit, header=header).column(0).to_pylist()
            == values[:limit]
        )


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_only_blanks_and_glob(tmp_path, newline):
    a = tmp_path / "a.csv"
    a.write_bytes((newline * 3).encode())
    with pytest.raises(ValueError, match="Empty CSV"):
        formats.read_file(a)
    assert formats.read_file(a, header=False).column(0).to_pylist() == [None] * 3
    (tmp_path / "b.csv").write_text("\n서울\n부산\n")
    doc = pipeline.compile_graph(
        pipeline.parse("""collect:
  a: {path: '*.csv', header: false}
serve:
  qa.out: {from: a, mode: overwrite}
""")
    )
    assert preview.verify(doc, tmp_path, tmp_path)["targets"]["qa.out"]["incoming"] == 6
    engine.execute(doc, tmp_path)
    t = storage.catalog(tmp_path).load_table("qa.out").scan().to_arrow()
    assert t.column(0).to_pylist() == [None] * 4 + ["서울", "부산"]
