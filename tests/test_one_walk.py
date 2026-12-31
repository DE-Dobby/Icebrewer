"""The one walk for sources which read only new rows: only_new files are
warned and left out of a schedule, a collect step with a position is refused."""

import pyarrow as pa
import pytest

from icebrewer import engine, incremental, pipeline, storage

LOAD = {"table": "s.made", "mode": "append"}


def collected(transform, load=LOAD, more=()):
    """Steps as a compiled job holds them, with a collect step ``chain``."""
    steps = {
        "chain.blocks": dict(type="collect", collect="chain", position=True, inputs=[]),
        "other": dict(type="file", path="other.csv", inputs=[]),
        **dict(more),
        "made": dict(inputs=["chain.blocks"]) | transform,
        "load": dict(type="load", inputs=["made"]) | load,
    }
    return steps


UPSERT = dict(LOAD, mode="upsert", key="id")


@pytest.mark.parametrize(
    "transform,load,said",
    [
        (dict(type="aggregate", group_by=["id"], metrics="count(*) n"), LOAD, "aggregate"),
        (dict(type="join", inputs=["chain.blocks", "other"], key="id"), LOAD, "This join"),
        (dict(type="join", inputs=["other", "chain.blocks"], key="id", how="left"), LOAD, "This join"),
        (dict(type="union", inputs=["chain.blocks", "other"]), LOAD, "append would add"),
        (dict(type="sql", inputs=["chain.blocks", "other"], query="SELECT 1"), UPSERT, "two inputs"),
        (dict(type="sql", query="SELECT max(id) FROM chain"), LOAD, "not row by row"),
        (dict(type="split", split=10), LOAD, "shorter"),
        (dict(type="dedupe", key="id"), LOAD, "Keeping one row"),
        (dict(type="dedupe", key="other"), UPSERT, "Keeping one row"),
        (dict(type="filter", condition="id > 0"), dict(UPSERT, replace_by="id"), "replace_by"),
        (dict(type="filter", condition="id > 0"), dict(UPSERT, remove_missing=True), "remove_missing"),
        (dict(type="filter", condition="id > 0"), dict(LOAD, mode="replace_date"), "replace_date"),
    ],
)
def test_collect_with_a_position_is_refused(transform, load, said):
    with pytest.raises(Exception, match=said):
        incremental.check(collected(transform, load))


@pytest.mark.parametrize(
    "transform,load",
    [
        (dict(type="filter", condition="id > 0"), LOAD),
        (dict(type="sql", query="SELECT id, upper(name) FROM chain"), LOAD),
        (dict(type="join", inputs=["chain.blocks", "other"], key="id", how="left"), LOAD),
        (dict(type="union", inputs=["chain.blocks", "other"]), UPSERT),
        (dict(type="dedupe", key="id"), UPSERT),
        (dict(type="python", code="a.py"), LOAD),
    ],
)
def test_collect_which_is_right_passes(transform, load):
    incremental.check(collected(transform, load))


def test_a_collect_step_without_a_position_is_not_walked():
    steps = collected(dict(type="aggregate", group_by=["id"], metrics="count(*) n"))
    del steps["chain.blocks"]["position"]
    incremental.check(steps)


def test_two_collect_steps_may_fill_one_table():
    steps = collected(
        dict(type="union", inputs=["chain.blocks", "more"]),
        UPSERT,
        more={"more": dict(type="collect", collect="more", position=True, inputs=[])},
    )
    incremental.check(steps)


def test_a_collect_step_and_changed_rows_do_not_fill_one_table():
    steps = collected(
        dict(type="union", inputs=["chain.blocks", "db"]),
        UPSERT,
        more={"db": dict(type="database", incremental="id", inputs=[])},
    )
    with pytest.raises(Exception, match="one source only"):
        incremental.check(steps)


def only_new(transform, serve="mode: append", columns="buyer"):
    return pipeline.compile_graph(
        pipeline.parse(
            "collect:\n  orders: {path: 'o*.csv', only_new: true}\n"
            "  buyers: {path: buyers.csv}\n"
            f"transform:\n  made:\n{transform}"
            f"serve:\n  s.made: {{from: made, {serve}}}\n"
        )
    )["steps"]


@pytest.mark.parametrize(
    "transform,serve,refused",
    [
        ("    join: [orders, buyers]\n    by: buyer\n", "mode: append", []),
        ("    from: orders\n    dedupe: id\n", "mode: upsert, key: id", []),
        # Kept by another key than the table's: no warning, and no schedule.
        ("    from: orders\n    dedupe: buyer\n", "mode: upsert, key: id", ["made"]),
        ("    union: [orders, buyers]\n", "mode: append", ["made"]),
    ],
)
def test_what_a_schedule_refuses_of_only_new(transform, serve, refused):
    steps = only_new(transform, serve)
    found = incremental.schedule_refusals(steps)
    assert found == [(step, "s.made") for step in refused]


@pytest.mark.parametrize(
    "written,serve,refused",
    [
        ("collect_append", "mode: append", True),
        ("collect_append", "mode: upsert, key: id", False),
        ("replace_from", "mode: upsert, key: id", True),
        ("replace_from", "mode: upsert, key: id, remove_missing: true", False),
        ("replace_from", "mode: overwrite", False),
        ("append", "mode: append", False),
    ],
)
def test_the_reader_of_a_collected_table(tmp_path, written, serve, refused):
    cat = storage.catalog(tmp_path)
    cat.create_namespace_if_not_exists("raw")
    rows = pa.table({"id": [1]})
    table = cat.create_table("raw.blocks", schema=rows.schema)
    table.append(rows, snapshot_properties={"load-mode": written})
    steps = pipeline.compile_graph(
        pipeline.parse(
            "collect:\n  blocks: {table: raw.blocks}\n"
            f"serve:\n  s.made: {{from: blocks, {serve}}}\n"
        )
    )["steps"]
    if refused:
        with pytest.raises(Exception, match="raw.blocks is collected"):
            incremental.check_followers(cat, steps)
    else:
        incremental.check_followers(cat, steps)


def test_a_file_source_cannot_read_what_icebrewer_keeps():
    with pytest.raises(ValueError, match="cannot point into .icebrewer"):
        engine.order(only_new("    from: orders\n    filter: id > 0\n") | {
            "x": dict(type="file", path=".icebrewer/warehouse/*.parquet")
        })
