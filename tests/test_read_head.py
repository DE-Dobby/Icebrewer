"""The first rows of a file are those of reading it all, whatever its size."""

import bz2
import gzip
import json
import lzma

import pyarrow as pa
import pytest
import zstandard

from icebrewer import formats, head

ROWS = "".join(f"{i},이름 {i},{i}.5,2026-01-{i % 28 + 1:02d}\n" for i in range(1, 400))
CSV = {
    "lf": "id,name,amount,day\n" + ROWS,
    "crlf": ("id,name,amount,day\n" + ROWS).replace("\n", "\r\n"),
    "cr": ("id,name,amount,day\n" + ROWS).replace("\n", "\r"),
    "quoted": "id,note\n" + "".join(f'{i},"a ""b""\n{i}, c"\n' for i in range(300)),
    "blank lines": "\n\nid,name\n" + "1,a\n\n2,b\n" * 200,
    "one column": "id\n" + "a\n\nb\n" * 200,
    "header only": "id,name\n",
    "unfinished line": "id,name\n1,a\n2,b",
    "long row": "id,text\n1," + "x" * 3_000_000 + "\n2,y\n",
    "bom": "\ufeffid,name,amount,day\n" + ROWS,
}
PACK = {
    ".gz": gzip.compress,
    ".bz2": bz2.compress,
    ".xz": lzma.compress,
    ".zst": zstandard.ZstdCompressor().compress,
}


@pytest.fixture(params=[7, 4096, head.BLOCK])
def block(request, monkeypatch):
    # The start is cut within these small files as in a large one.
    monkeypatch.setattr(head, "SAMPLE", 64)
    return request.param


def same(path, block, rows=5, **options):
    found = head.parse(path, rows, block=block, **options)
    full = formats.read_file(path, **options)
    assert len(found) >= min(rows, len(full))
    assert found.schema == full.schema
    assert found.slice(0, rows).equals(full.slice(0, rows))
    return found, full


@pytest.mark.parametrize("name", CSV)
def test_a_csv(tmp_path, block, name):
    if name == "long row" and block == 7:
        block = 1000
    path = tmp_path / "a.csv"
    path.write_bytes(CSV[name].encode())
    found, full = same(path, block)
    if len(full) > 100 and block == 7:
        assert len(found) < len(full)


def test_a_csv_without_a_header(tmp_path, block):
    path = tmp_path / "a.csv"
    path.write_text(ROWS)
    same(path, block, header=False)


@pytest.mark.parametrize("encoding", ["cp949", "utf-16"])
def test_other_encodings(tmp_path, block, encoding):
    path = tmp_path / "a.csv"
    path.write_bytes(CSV["lf"].encode(encoding))
    same(path, block, encoding=encoding)


@pytest.mark.parametrize("ending", PACK)
def test_compressed_files_also_of_several_parts(tmp_path, block, ending):
    text = CSV["lf"].encode()
    path = tmp_path / f"a.csv{ending}"
    path.write_bytes(PACK[ending](text[:3000]) + PACK[ending](text[3000:]))
    same(path, block)


def test_tsv_and_json(tmp_path, block):
    path = tmp_path / "a.tsv"
    path.write_text(CSV["lf"].replace(",", "\t"))
    same(path, block)
    rows = [{"id": i, "이름": f"[{i}] }}", "in": {"a": [i, 1.5]}} for i in range(300)]
    path = tmp_path / "a.jsonl"
    path.write_text("\n\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
    found = len(same(path, block)[0])
    assert found < 300 or block > 7
    for indent in (None, 2):
        path = tmp_path / "a.json"
        path.write_text(" " + json.dumps(rows, indent=indent))
        found = len(same(path, block)[0])
        assert found < 300 or block > 7


@pytest.mark.parametrize("text, options, words", [
    (b'id,a\n1,"x"y\n2,b\n' * 50, {}, "Invalid CSV quote on line 2"),
    (b'id,a\n1,5"\n2,b\n' * 50, {}, "Invalid CSV quote on line 2"),
    (b"id,a\n1,\xff\n" + b"2,b\n" * 50, {}, "Cannot decode utf-8 at byte 7"),
    (b"id,a\n1,2,3\n" + b"2,b\n" * 50, {}, "CSV line 2 has 3 fields"),
])
def test_a_mistake_at_the_start_says_the_same(tmp_path, block, text, options, words):
    path = tmp_path / "a.csv"
    path.write_bytes(text)
    for read in (formats.read_file, lambda p: head.parse(p, 5, block=block)):
        with pytest.raises(ValueError, match=words):
            read(path)


def test_a_mistake_further_down_does_not_matter(tmp_path, monkeypatch):
    monkeypatch.setattr(head, "SAMPLE", 64)
    good = b"id,a\n" + b"1,b\n" * 5000
    path = tmp_path / "a.csv"
    for tail in (b"\xff\n", b'1,"open\n', b"1,2,3\n"):
        path.write_bytes(good + tail)
        assert len(head.parse(path, 5, block=64)) >= 5
        with pytest.raises(ValueError):
            formats.read_file(path)
    for ending, pack in PACK.items():
        import random

        noise = b"id,a\n" + b"".join(
            b"%d,%x\n" % (i, random.getrandbits(200)) for i in range(60000)
        )
        path = tmp_path / f"a.csv{ending}"
        path.write_bytes(pack(noise)[:-2000])
        assert len(head.parse(path, 5)) >= 5
        with pytest.raises(ValueError):
            formats.read_file(path)
        # Where that end is needed, it is the same mistake.
        with pytest.raises(ValueError, match="truncated compressed"):
            head.parse(path, 60000)
        path.write_bytes(b"")
        with pytest.raises(ValueError, match="truncated compressed"):
            head.parse(path, 5)


def test_only_the_start_is_read(tmp_path, monkeypatch):
    path = tmp_path / "a.csv"
    with path.open("w") as file:
        file.write("id,name\n")
        for i in range(400_000):
            file.write(f"{i},name number {i}\n")
    taken = []

    class Counted:
        def __init__(self, file):
            self.file = file

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.file.close()

        def read(self, size):
            taken.append(size)
            return self.file.read(size)

    monkeypatch.setattr(head, "opened", lambda p: Counted(p.open("rb")))
    assert len(head.parse(path, 1000)) >= 1000
    assert sum(taken) == head.BLOCK < path.stat().st_size / 8


def test_a_row_without_an_end(tmp_path, monkeypatch):
    monkeypatch.setattr(head, "SAMPLE", 64)
    monkeypatch.setattr(head, "LONGEST", 1000)
    for name, text in [
        ("a.csv", 'id,a\n1,"' + "x" * 9000),
        ("a.jsonl", '{"a": "' + "x" * 9000),
        ("a.json", '[{"a": "' + "x" * 9000),
    ]:
        (tmp_path / name).write_text(text)
        rows = 5 if name != "a.csv" else 1
        with pytest.raises(ValueError, match=head.TOO_LONG if name != "a.csv" else "quote"):
            head.parse(tmp_path / name, rows, block=100)
    (tmp_path / "b.csv").write_text("x" * 9000)
    with pytest.raises(ValueError, match=head.TOO_LONG):
        head.parse(tmp_path / "b.csv", 5, block=100)


def test_the_types_of_a_past_run(tmp_path, monkeypatch):
    monkeypatch.setattr(head, "SAMPLE", 64)
    path = tmp_path / "a.csv"
    path.write_text("code,n,x,gap,day\n" + "7,1,2.5,,2026-01-01\n" * 200)
    alone = head.parse(path, 5, block=64)
    assert [str(t) for t in alone.schema.types] == [
        "int64", "int64", "double", "null", "date32[day]"
    ]
    like = pa.schema(dict(
        code=pa.string(), n=pa.float64(), x=pa.decimal128(20, 4),
        gap=pa.int64(), day=pa.string(),
    ))
    found = head.parse(path, 5, like, block=64)
    assert found.schema.types == like.types
    assert found.slice(0, 1).to_pylist()[0]["code"] == "7"
    # What does not fit is left as the start has it, and other columns ignore it.
    path.write_text("code,n,x,gap,day\n" + "a,1,y,,2026-01-01\n" * 200)
    like = pa.schema(dict(
        code=pa.int64(), n=pa.int64(), x=pa.decimal128(20, 4),
        gap=pa.int64(), day=pa.date32(),
    ))
    found = head.parse(path, 5, like, block=64)
    assert [str(t) for t in found.schema.types] == [
        "string", "int64", "string", "int64", "date32[day]"
    ]
    assert head.parse(path, 5, pa.schema(dict(z=pa.int64())), block=64).column_names[0] == "code"
    path = tmp_path / "a.jsonl"
    path.write_text('{"a": 1}\n' * 200)
    found = head.parse(path, 5, pa.schema(dict(a=pa.float64(), late=pa.string())), block=64)
    assert found.slice(0, 1).to_pylist() == [{"a": 1.0, "late": None}]


def test_several_files_until_enough(tmp_path, monkeypatch):
    for i, rows in enumerate([3, 4, 50]):
        (tmp_path / f"{i}.csv").write_text("id\n" + f"{i}\n" * rows)
    (tmp_path / "3.csv").write_text("other\n1\n")
    step = dict(type="file", path="*.csv")
    found = head.read(step, tmp_path, 10)
    assert found["id"].to_pylist() == [0] * 3 + [1] * 4 + [2] * 3
    (tmp_path / "1.csv").write_text('id\n"x\n')
    with pytest.raises(ValueError, match="1.csv: Invalid CSV quote"):
        head.read(step, tmp_path, 10)
    (tmp_path / "1.csv").write_text("id\n007\n")
    assert head.read(step, tmp_path, 10)["id"].to_pylist()[:4] == ["0"] * 3 + ["007"]


def test_a_sample_of_verify_still_reads_everything(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("id\n" + "7\n" * 5000 + "007\n")
    assert formats.read_file(path, 1)["id"].to_pylist() == ["7"]
    assert head.parse(path, 1)["id"][0].as_py() == "7"
