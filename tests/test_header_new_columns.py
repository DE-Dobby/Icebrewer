"""new_columns: add on a CSV which has title lines and a named header."""

import pytest

from icebrewer import engine, jobs, pipeline, preview, storage

NAME = "shop.sales"


def job(mode="append", *, more="", path="o*.csv", add=True):
    return f"""
collect:
  sales: {{path: '{path}', header: [no, item]{more and ", " + more}}}
serve:
  {NAME}: {{from: sales, mode: {mode}{", new_columns: add" if add else ""}}}
"""


def graph(*args, **kwargs):
    return pipeline.compile_graph(pipeline.parse(job(*args, **kwargs)))


def write(root, name, header, *lines):
    text = "Report\n\n" + "\n".join([header, *lines]) + "\n"
    (root / name).write_text(text)


def rows(root, name=NAME):
    found = storage.catalog(root).load_table(name).scan().to_arrow().to_pylist()
    return sorted(found, key=lambda row: row["no"])


OLD = {"no": 1, "item": "cup", "sale": None}
NEW = {"no": 2, "item": "bowl", "sale": "W"}


@pytest.mark.parametrize(
    "more", ["", "only_new: true", "save_raw: raw.sales", "both"]
)
def test_a_column_which_the_header_does_not_name_is_added(tmp_path, more):
    mode = "append"
    if more == "both":
        more, mode = "only_new: true, save_raw: raw.sales", "upsert, key: no"
    path = "o*.csv" if "only_new" in more else "o.csv"
    doc = graph(mode, more=more, path=path)
    write(tmp_path, "o.csv", "no,item", "1,cup")
    engine.execute(doc, tmp_path, "one")
    second = "o2.csv" if "only_new" in more else "o.csv"
    write(tmp_path, second, "no,item,sale", "2,bowl,W")
    said = preview.verify(doc, tmp_path, tmp_path)
    assert said["ok"], said["errors"]
    added = said["targets"][NAME]["new_columns"]
    assert added == [{"name": "sale", "type": "string"}]
    out = engine.execute(doc, tmp_path, "two")
    assert out["steps"]["publish"]["added_columns"] == ["sale"]
    assert rows(tmp_path) == [OLD, NEW]
    if "save_raw" in more:
        kept = rows(tmp_path, "raw.sales")
        assert [r["sale"] for r in kept][-1] == "W"
        engine.execute(doc, tmp_path, "again", transform_only=True)


def test_without_new_columns_it_is_left_out_as_before(tmp_path):
    doc = graph(path="o.csv", add=False)
    write(tmp_path, "o.csv", "no,item", "1,cup")
    engine.execute(doc, tmp_path, "one")
    write(tmp_path, "o.csv", "no,item,sale", "2,bowl,W")
    engine.execute(doc, tmp_path, "two")
    assert rows(tmp_path) == [{"no": 1, "item": "cup"}, {"no": 2, "item": "bowl"}]


def test_an_empty_new_column_of_a_raw_table_with_a_header(tmp_path):
    doc = graph("overwrite", more="save_raw: raw.sales", path="o.csv")
    write(tmp_path, "o.csv", "no,item", "1,cup")
    engine.execute(doc, tmp_path, "one")
    write(tmp_path, "o.csv", "no,item,sale", "2,bowl,")
    engine.execute(doc, tmp_path, "two")
    # The raw table keeps it as text, so what is served from there has a type.
    expected = [{"no": 2, "item": "bowl", "sale": None}]
    assert rows(tmp_path) == expected == rows(tmp_path, "raw.sales")
    engine.execute(doc, tmp_path, "again", transform_only=True)
    assert rows(tmp_path) == expected


def test_a_job_run_keeps_the_column_and_says_so(tmp_path):
    path = tmp_path / "daily.yaml"
    path.write_text(job(path="o.csv"))
    write(tmp_path, "o.csv", "no,item", "1,cup")
    jobs.run(tmp_path, path, "one")
    write(tmp_path, "o.csv", "no,item,sale", "2,bowl,W")
    result = jobs.run(tmp_path, path, "two")
    step = result["steps"]["publish"]
    assert step["added_columns"] == ["sale"]
    assert rows(tmp_path) == [OLD, NEW]
