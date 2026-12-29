import pyarrow as pa
import pytest
from pyarrow import parquet
from icebrewer import engine, i18n, pipeline, preview, storage, jobs

YAML = """collect:
  online: {path: '*.csv', only_new: true, save_raw: raw.online}
transform:
  paid: {from: online, filter: amount > 0}
serve:
  out.one: {from: paid, mode: overwrite}
  out.two: {from: paid, mode: overwrite}
"""


def setup_job(root, text=YAML):
    path = root / "orders.yaml"
    path.write_text(text)
    (root / "a.csv").write_text("id,amount\n1,10\n2,-5\n")
    return path


def test_retry(tmp_path):
    path = setup_job(tmp_path, YAML.replace("amount", "missing"))
    with pytest.raises(ValueError, match="Raw tables saved"):
        jobs.run(tmp_path, path, "retry")
    cat = storage.catalog(tmp_path)
    assert cat.load_table("raw.online").scan().count() == 2
    path.write_text(YAML)
    jobs.run(tmp_path, path, "retry")
    assert len(cat.load_table("raw.online").history()) == 1
    (tmp_path / "b.csv").write_text("id,amount\n3,8\n")
    jobs.run(tmp_path, path)
    jobs.run(tmp_path, path)
    assert len(cat.load_table("raw.online").history()) == 2
    for name in ("out.one", "out.two"):
        assert cat.load_table(name).scan().count() == 2


def test_preview(tmp_path):
    path = setup_job(tmp_path)
    assert preview.run(tmp_path, path, None)["steps"]["online"]["raw_rows"] == 2
    assert not (tmp_path / ".icebrewer/catalog.db").exists()
    jobs.run(tmp_path, path)
    assert preview.run(tmp_path, path, None)["steps"]["online"]["raw_rows"] == 0
    path.write_text(YAML.replace("only_new: true", "only_new: false"))
    with pytest.raises(ValueError, match="another source"):
        jobs.run(tmp_path, path)


def test_duplicate(tmp_path):
    with pytest.raises(ValueError, match="duplicate"):
        engine.execute(
            pipeline.compile_graph(
                pipeline.parse(YAML.replace("raw.online", "out.one"))
            ),
            tmp_path,
        )


def test_replace_and_schema(tmp_path):
    path = setup_job(tmp_path, YAML.replace("only_new: true,", ""))
    jobs.run(tmp_path, path)
    csv = tmp_path / "a.csv"
    csv.write_text("id,amount\n4,7\n")
    jobs.run(tmp_path, path)
    cat = storage.catalog(tmp_path)
    assert cat.load_table("raw.online").scan().count() == 1
    csv.write_text("id,amount\n4,wrong\n")
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path)
    assert len(cat.load_table("raw.online").history()) == 2


def test_failed_target_and_raw_rollback(tmp_path):
    path = setup_job(tmp_path)
    jobs.run(tmp_path, path)
    cat = storage.catalog(tmp_path)
    pin = cat.load_table("raw.online").current_snapshot().snapshot_id
    (tmp_path / "b.csv").write_text("id,amount\n3,6\n")
    path.write_text(
        YAML.replace(
            "out.two: {from: paid, mode: overwrite}",
            "out.two: {from: paid, mode: create}",
        )
    )
    with pytest.raises(ValueError, match="Raw tables saved"):
        jobs.run(tmp_path, path)
    assert cat.load_table("out.one").scan().count() == 2
    assert cat.load_table("raw.online").scan().count() == 3
    storage.rollback(cat, "raw.online", pin)
    path.write_text(YAML)
    jobs.run(tmp_path, path)
    assert cat.load_table("out.one").scan().count() == 2


def test_two_sources(tmp_path):
    path = setup_job(
        tmp_path,
        YAML.replace(
            "transform:", "  second: {path: a.csv, save_raw: raw.second}\ntransform:"
        ).replace("out.two: {from: paid", "out.two: {from: second"),
    )
    result = jobs.run(tmp_path, path)
    assert set(result["sources"]) == {"online", "second"}
    assert (
        jobs.logs(tmp_path, "orders", result["run_id"])["steps"]["second"]["raw_status"]
        == "rawSaved"
    )


def test_memory(tmp_path, monkeypatch):
    from icebrewer import memory

    path = setup_job(tmp_path)
    sample = memory.Meter.sample

    def limited(meter):
        value = sample(meter)
        if meter.step == "raw.online":
            meter.peak = meter.limit
        return value

    monkeypatch.setattr(memory.Meter, "sample", limited)
    # A limit given for the run, which cannot take more of what jobs share.
    monkeypatch.setenv("ICEBREWER_MEMORY", "4GB")
    with pytest.raises(ValueError, match="Memory limit"):
        jobs.run(tmp_path, path)
    assert not storage.catalog(tmp_path).table_exists("out.one")


def test_guard(tmp_path, monkeypatch):
    path = setup_job(tmp_path)
    cat = storage.catalog(tmp_path)
    monkeypatch.setattr(storage, "catalog", lambda root: cat)
    jobs.run(tmp_path, path)
    monkeypatch.setattr(storage, "SqlCatalog", type("Other", (), {}))
    (tmp_path / "c.csv").write_text("id,amount\n4,6\n")
    jobs.run(tmp_path, path)
    table = cat.load_table("raw.online")
    assert (
        table.refs()["icebrewer_guard"].snapshot_id
        == table.current_snapshot().snapshot_id
    )
    (tmp_path / "b.csv").write_text("id,amount\n3,6\n")
    jobs.run(tmp_path, path)
    with pytest.raises(ValueError, match="conflict"):
        storage.commit_main(table, table.current_snapshot().snapshot_id)


def test_transform_only(tmp_path):
    path = setup_job(tmp_path)
    with pytest.raises(ValueError, match="Missing raw table"):
        jobs.run(tmp_path, path, transform_only=True)
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "orders")
    (tmp_path / "a.csv").unlink()
    for target in (path, "orders"):
        result = jobs.run(tmp_path, target, transform_only=True)
        assert result["steps"]["online"]["raw_status"] == "rawUsed"
        log = jobs.logs(tmp_path, "orders", result["run_id"])
        assert log["steps"]["online"]["raw_status"] == "rawUsed"
    assert len(storage.catalog(tmp_path).load_table("raw.online").history()) == 1


def test_saved_progress_and_lineage(tmp_path, monkeypatch):
    from icebrewer import raw, lineage

    path = setup_job(tmp_path)
    jobs.run(tmp_path, path)
    saved = raw.saved_copy

    def inspect(cat, step, record, key, root):
        live = jobs.logs(tmp_path, "orders", latest=True)[0]
        assert live["steps"][live["current"]]["raw_status"] == "rawUsed"
        return saved(cat, step, record, key, root)

    monkeypatch.setattr(raw, "saved_copy", inspect)
    result = jobs.run(tmp_path, path, transform_only=True)
    target = next(s for s in result["steps"].values() if s.get("lineage"))
    assert target["lineage"][1]["title"] == "raw.online"
    assert "raw.online" in lineage.run(tmp_path, path)["tables"]


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_example_cli(tmp_path, monkeypatch, capsys, lang):
    from icebrewer import cli, i18n
    import sys

    monkeypatch.chdir(tmp_path)

    def call(*args):
        monkeypatch.setattr(sys, "argv", ["icebrewer", "--lang", lang, *args])
        cli.main()
        return capsys.readouterr().out

    call("init", "--elt")
    assert i18n.strings(lang)["rawPreview"] in call("verify", "shop_sales.yaml")
    assert i18n.strings(lang)["rawSaved"] in call("run", "shop_sales.yaml")
    (tmp_path / "example/orders.csv").unlink()
    assert i18n.strings(lang)["rawUsed"] in call(
        "run", "shop_sales.yaml", "--transform-only"
    )


def test_chain_and_rollback(tmp_path):
    path = setup_job(tmp_path)
    jobs.apply(tmp_path, path)
    child = tmp_path / "child.yaml"
    child.write_text(
        "after: [orders]\ncollect:\n  saved: {table: raw.online}\nserve:\n  out.child: {from: saved, mode: overwrite}\n"
    )
    jobs.apply(tmp_path, child)
    jobs.run(tmp_path, "orders")
    cat = storage.catalog(tmp_path)
    first = cat.load_table("out.child").current_snapshot().snapshot_id
    (tmp_path / "b.csv").write_text("id,amount\n4,8\n")
    jobs.run(tmp_path, "orders")
    storage.rollback(cat, "out.child", first)
    assert cat.load_table("out.child").scan().count() == 2
    jobs.run(tmp_path, "orders", transform_only=True)
    assert cat.load_table("out.child").scan().count() == 3


def test_refuse_incremental(tmp_path):
    path = setup_job(tmp_path, YAML.replace("only_new: true", "read: new"))
    with pytest.raises(ValueError, match="read: all"):
        jobs.run(tmp_path, path)
    assert not (tmp_path / ".icebrewer/catalog.db").exists()


def test_document_database_and_binding(tmp_path, monkeypatch):
    import pyarrow as pa
    from icebrewer import database

    (tmp_path / "note.txt").write_text("Icebrewer")
    path = tmp_path / "combined.yaml"
    path.write_text("""collect:
  docs: {path: note.txt, save_raw: raw.notes}
  online: {connection: shop, table: orders, save_raw: raw.orders}
serve:
  out.notes: {from: docs, mode: overwrite}
  out.orders: {from: online, mode: overwrite}
""")
    monkeypatch.setattr(database, "read", lambda step, sample: pa.table({"id": [1]}))
    jobs.run(tmp_path, path)
    monkeypatch.setattr(database, "read", lambda *_: pytest.fail("read the database"))
    (tmp_path / "note.txt").unlink()
    result = jobs.run(tmp_path, path, transform_only=True)
    assert result["steps"]["docs"]["preview"][0]["text"] == "Icebrewer"
    path.write_text(
        path.read_text()
        .replace("raw.notes", "raw.orders2")
        .replace("raw.orders}", "raw.notes}")
        .replace("raw.orders2", "raw.orders")
    )
    with pytest.raises(ValueError, match="another source"):
        jobs.run(tmp_path, path, transform_only=True)


def test_tracked_raw_append_through_steps(tmp_path):
    text = YAML.replace(
        "serve:", "  selected: {from: paid, sql: SELECT id FROM paid}\nserve:"
    ).replace(
        "out.two: {from: paid, mode: overwrite}",
        "out.two: {from: selected, mode: append, check: {min_rows: 1}}",
    )
    path = setup_job(tmp_path, text)
    for attempt in (
        lambda: pipeline.compile_graph(pipeline.parse(text)),
        lambda: preview.run(tmp_path, path, None),
        lambda: jobs.run(tmp_path, path),
    ):
        with pytest.raises(ValueError, match=r"out\.two .*overwrite or upsert"):
            attempt()
    assert not (tmp_path / ".icebrewer/catalog.db").exists()
    path.write_text(text.replace("mode: append", "mode: upsert, key: id"))
    jobs.run(tmp_path, path)
    jobs.run(tmp_path, path)
    assert storage.catalog(tmp_path).load_table("out.two").scan().count() == 1


def test_append_warning_per_target(tmp_path, capsys):
    from icebrewer import i18n

    text = (
        YAML.replace("only_new: true,", "")
        .replace(
            "out.two: {from: paid, mode: overwrite}",
            "out.two: {from: paid, mode: append}",
        )
        .replace("transform:", "  regular: a.csv\ntransform:")
        + "  out.three: {from: regular, mode: append}\n"
    )
    path = setup_job(tmp_path, text)
    report = preview.run(tmp_path, path, None)
    assert report["ok"]
    assert report["targets"]["out.two"]["account"]["warnings"] == [
        {"kind": "rawAppend"}
    ]
    for name in ("out.one", "out.three"):
        assert not report["targets"][name]["account"].get("warnings")
    for lang in ["en", "ko"]:
        i18n.display(report, "verify", lang)
        assert i18n.strings(lang)["rawAppend"] in capsys.readouterr().out
    jobs.run(tmp_path, path)


@pytest.mark.parametrize("values", [pa.array([2**64 - 1], pa.uint64()), pa.nulls(1)])
def test_raw_copy_advice_reaches_the_copy(tmp_path, values):
    parquet.write_table(pa.table({"n": values}), tmp_path / "n.parquet")
    path = tmp_path / "j.yaml"
    path.write_text(
        "collect:\n  o: {path: n.parquet, save_raw: raw.r}\n"
        "serve:\n  s.t:\n    from: o\n    mode: overwrite\n"
    )
    with pytest.raises(Exception, match="or remove save_raw") as failure:
        jobs.run(tmp_path, path)
    for lang in ("en", "ko"):
        said = i18n.translate_error(str(failure.value), lang)
        assert said.endswith(i18n.strings(lang)["rawAsItIs"])
    korean = i18n.translate_error(str(failure.value), "ko")
    assert "열" in korean and "No type" not in korean and "whole numbers" not in korean


@pytest.mark.parametrize("later", ["4.5", "abc", "2026-01-01"])
def test_raw_table_refusal_says_what_can_be_done(tmp_path, later):
    path = tmp_path / "j.yaml"
    job = (
        "collect:\n  o: {path: 'in/*.csv', only_new: true, save_raw: raw.o}\n"
        "serve:\n  s.t: {from: o, mode: overwrite}\n"
    )
    path.write_text(job)
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "1.csv").write_text("n\n1\n")
    jobs.run(tmp_path, path)
    (tmp_path / "in" / "2.csv").write_text(f"n\n{later}\n")
    with pytest.raises(Exception) as failure:
        jobs.run(tmp_path, path)
    for lang in ("en", "ko"):
        said = i18n.translate_error(str(failure.value), lang)
        assert said.endswith(i18n.strings(lang)["rawKeepsColumns"]), said
        assert "columns:" not in said and "SQL" not in said
    if later != "4.5":
        job = job.replace("only_new: true", "only_new: true, types: {n: text}")
    # Another name does save the rows; the target then speaks for itself.
    path.write_text(job.replace("raw.o", "raw.again"))
    with pytest.raises(Exception, match="Raw tables saved: raw.again"):
        jobs.run(tmp_path, path)
