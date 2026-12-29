"""A table column which is not in the input is filled with NULL, and said."""


import pytest

from icebrewer import engine, i18n, jobs, pipeline, preview, run_date, storage


def graph(tmp_path, serve, transform="", collect="s: a.csv"):
    head = "run_date: {days_ago: 0}\n" if "replace_date" in serve else ""
    text = f"{head}collect: {{{collect}}}\n{transform}serve:\n  t.x: {serve}\n"
    return pipeline.compile_graph(pipeline.parse(text))


def write(tmp_path, text, name="a.csv"):
    (tmp_path / name).write_text(text)


def warnings(result, key="publish"):
    return result["steps"][key].get("account", {}).get("warnings", [])


@pytest.mark.parametrize(
    "serve",
    [
        "{from: s, mode: append}",
        "{from: s, mode: overwrite}",
        "{from: s, mode: replace_date, date_column: d}",
    ],
)
def test_run_and_preview_say_it(tmp_path, serve):
    doc = graph(tmp_path, serve)
    day = run_date.today(dict(days_ago=0, timezone="UTC")).isoformat()
    bound = run_date.bound(*((doc["run_date"], day) if doc["run_date"] else (None,)))
    write(tmp_path, f"d,id,amount\n{day},1,10\n")
    with bound:
        engine.execute(doc, tmp_path)
    write(tmp_path, f"d,id\n{day},2\n")
    note = [dict(kind="filledNull", columns=["amount"])]
    with run_date.bound(*((doc["run_date"], day) if doc["run_date"] else (None,))):
        assert warnings(preview.verify(doc, tmp_path, tmp_path)) == note
        assert warnings(engine.execute(doc, tmp_path)) == note


@pytest.mark.parametrize(
    "transform,serve",
    [
        ("", "{from: s, mode: overwrite, skip: [amount]}"),
        (
            "transform:\n  u: {from: s, columns: {}, skip: [amount]}\n",
            "{from: u, mode: overwrite}",
        ),
        (
            "transform:\n  u: {join: [s, s2], by: id, take: []}\n",
            "{from: u, mode: overwrite}",
        ),
    ],
)
def test_a_column_the_job_leaves_out_is_not_said(tmp_path, transform, serve):
    write(tmp_path, "id,amount\n1,10\n")
    write(tmp_path, "id,amount\n1,10\n", "b.csv")
    cat = storage.catalog(tmp_path)
    engine.execute(graph(tmp_path, "{from: s, mode: append}"), tmp_path)
    collect = "s: a.csv"
    if "s2" in transform:
        write(tmp_path, "id\n1\n")
        collect = "s: a.csv, s2: b.csv"
    doc = graph(tmp_path, serve, transform, collect)
    assert warnings(preview.verify(doc, tmp_path, tmp_path)) == []
    assert warnings(engine.execute(doc, tmp_path)) == []
    assert cat.load_table("t.x").scan().to_arrow()["amount"].to_pylist() == [None]


def test_raw_table(tmp_path):
    doc = graph(
        tmp_path,
        "{from: s, mode: overwrite}",
        collect="s: {path: a.csv, save_raw: raw.s}",
    )
    write(tmp_path, "id,amount\n1,10\n")
    engine.execute(doc, tmp_path)
    write(tmp_path, "id\n2\n")
    note = [dict(kind="filledNull", columns=["amount"])]
    assert warnings(preview.verify(doc, tmp_path, tmp_path), "s") == note
    assert warnings(engine.execute(doc, tmp_path), "s") == note


@pytest.mark.parametrize(
    "collect,key",
    [("s: a.csv", "publish"), ("s: {path: a.csv, save_raw: raw.s}", "s")],
)
def test_an_empty_column_is_not_a_missing_one(tmp_path, collect, key):
    doc = graph(tmp_path, "{from: s, mode: overwrite}", collect=collect)
    write(tmp_path, "id,amount,memo\n1,10,a\n")
    engine.execute(doc, tmp_path)
    # A day where amount holds nothing and memo is not in the file at all.
    write(tmp_path, "id,amount\n2,\n")
    note = [dict(kind="filledNull", columns=["memo"])]
    assert warnings(preview.verify(doc, tmp_path, tmp_path), key) == note
    assert warnings(engine.execute(doc, tmp_path), key) == note


def test_history_keeps_the_names_and_the_report_shows_them(tmp_path, capsys):
    path = tmp_path / "j.yaml"
    path.write_text("collect: {s: a.csv}\nserve:\n  t.x: {from: s, mode: append}\n")
    write(tmp_path, "id,amount\n1,10\n")
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "j")
    write(tmp_path, "id\n2\n")
    result = jobs.run(tmp_path, "j")
    assert result["status"] == "success"
    step = jobs.logs(tmp_path, "j", result["run_id"])["steps"]["publish"]
    assert step["account"]["warnings"] == [
        dict(kind="filledNull", columns=["amount"])
    ]
    for language, words in (("en", "filled with NULL"), ("ko", "NULL로 채워요")):
        i18n.display(result, "run", language)
        out = capsys.readouterr().out
        assert words in out and "amount" in out
