import hashlib
from pathlib import Path
from shutil import copy

from previews import previewed

from icebrewer import jobs, preview, server, storage


def tree(root):
    return {
        p: (
            p.stat().st_mtime_ns,
            hashlib.sha256(p.read_bytes()).digest() if p.is_file() else None,
        )
        for p in root.rglob("*")
    }


def test_preview(tmp_path):
    folder = Path(__file__).parents[1] / "examples"
    for f in ("orders.csv", "orders.yaml"):
        copy(folder / f, tmp_path)
    path = tmp_path / "orders.yaml"
    # This test covers duplicate detection on append.
    path.write_text(path.read_text().replace("mode: upsert\n    key: id", "mode: append"))
    before = tree(tmp_path)
    report = preview.run(tmp_path, path, None)
    assert report["ok"]
    expected = report["targets"]["sales.orders"]
    assert expected["after"] == 2
    assert tree(tmp_path) == before
    jobs.run(tmp_path, path)
    actual = storage.catalog(tmp_path).load_table("sales.orders").scan().to_arrow()
    assert actual.to_pylist() == expected["preview"]
    assert {f.name: str(f.type) for f in actual.schema} == expected["schema"]
    before = tree(tmp_path)
    duplicate = preview.run(tmp_path, path, None)
    assert not duplicate["ok"]
    assert duplicate["targets"]["sales.orders"]["duplicates"] == [1, 3]
    assert tree(tmp_path) == before
    opts = server.request(path, "open", {})
    opts["steps"]["publish"]["mode"] = "overwrite"
    before = tree(tmp_path)
    result = previewed(path, opts)
    assert result["ok"] and result["targets"]["sales.orders"]["replaced"] == 2
    assert tree(tmp_path) == before
    partial = preview.run(tmp_path, path, 1)
    assert partial["partial"] and partial["steps"]["orders"]["rows"] == 1
    assert all(c["partial"] for c in partial["targets"]["sales.orders"]["checks"])


def test_partial_sources_and_independent_errors(tmp_path):
    path = tmp_path / "sample.yaml"
    path.write_text("""collect:
  records: records.json
  missing:
    table: db.missing
serve:
  db.first: {from: records, mode: append}
  db.second: {from: missing, mode: overwrite}
""")
    (tmp_path / "records.json").write_text('[{"id":1},{"id":2}]')
    report = preview.run(tmp_path, path, 1)
    assert not report["ok"]
    assert report["targets"]["db.first"]["incoming"] == 1
    assert report["targets"]["db.first"]["partial"]
    assert "db.missing" in report["errors"][0]
    assert not (tmp_path / ".icebrewer").exists()
