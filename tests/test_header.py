"""header: [names], a CSV whose header stands below titles."""

from pathlib import Path

import pytest

from icebrewer import engine, files, formats, head, header, i18n, jobs, lineage
from icebrewer import pipeline, preview, server, source_schema, storage

NAMES = ["no", "item", "amount"]
TITLES = '12" report, December\n"period: 1\nto 31",\n\n'
ROWS = "1,cup,120\n2,candle,110\n"
JOB = """
collect:
  sales: {{path: '{path}', header: [no, item, amount]{more}}}
serve:
  shop.sales: {{from: sales, mode: {mode}}}
"""


def job(path="*.csv", more="", mode="append"):
    text = JOB.format(path=path, more=more and ", " + more, mode=mode)
    return pipeline.compile_graph(pipeline.parse(text))


def write(root, name, head="no,item,amount\n", rows=ROWS, titles=TITLES):
    (root / name).write_text(titles + head + rows, encoding="utf-8")


def rows(root, table="shop.sales"):
    return storage.catalog(root).load_table(table).scan().to_arrow().to_pylist()


def read(root, more=None):
    step = dict(type="file", path="*.csv", header=NAMES, **(more or {}))
    return files.read(step, root, formats.read_file)


def warnings(result, step):
    return result["steps"][step].get("account", {}).get("warnings", [])


@pytest.mark.parametrize("titles", ["", "\n\n", "one\n", TITLES, "a,b,c\n" * 90])
def test_the_header_is_found_below_any_titles(tmp_path, titles):
    write(tmp_path, "a.csv", titles=titles)
    assert read(tmp_path).to_pydict() == dict(
        no=[1, 2], item=["cup", "candle"], amount=[120, 110]
    )


@pytest.mark.parametrize(
    "encoding,delimiter,suffix", [("cp949", ";", ".csv"), ("utf-8-sig", "\t", ".tsv.gz")]
)
def test_the_file_is_read_as_any_other(tmp_path, encoding, delimiter, suffix):
    import gzip

    names = ["주문번호", 'a"b', "금액"]
    text = delimiter.join(["주문번호", '"a""b"', "금액"])
    data = f"12월 매출\r\n{text}\r\n007{delimiter}x{delimiter}1.50\r\n".encode(encoding)
    path = tmp_path / ("a" + suffix)
    path.write_bytes(gzip.compress(data) if suffix.endswith("gz") else data)
    step = dict(path=path.name, header=names, encoding=encoding, delimiter=delimiter)
    table = files.read(step, tmp_path, formats.read_file)
    assert table.to_pylist() == [{"주문번호": "007", 'a"b': "x", "금액": 1.5}]


def test_line_numbers_count_the_titles(tmp_path):
    write(tmp_path, "a.csv", rows="1,cup\n")
    with pytest.raises(ValueError, match="CSV line 6 has 2 fields instead of 3"):
        read(tmp_path)
    write(tmp_path, "a.csv", rows='1,"cup,2\n')
    with pytest.raises(ValueError, match="Invalid CSV quote on line 6"):
        read(tmp_path)


def test_columns_go_by_name_in_all_files(tmp_path):
    write(tmp_path, "a.csv")
    write(tmp_path, "b.csv", "amount,no,item\n", "1.5,3,plate\n", "one title\n")
    write(tmp_path, "c.csv", "no,sale,item,amount\n", "4,0.10,bowl,7\n")
    table = read(tmp_path)
    assert table.column_names == [*NAMES, "sale"]
    assert table["amount"].to_pylist() == [120, 110, 1.5, 7]
    assert table["sale"].to_pylist() == [None, None, None, 0.1]
    # The types go to the files which have the column.
    exact = read(tmp_path, dict(types=dict(sale="decimal", no="text")))
    assert str(exact["sale"].combine_chunks()[3]) == "0.10"
    assert exact["no"].to_pylist() == ["1", "2", "3", "4"]
    with pytest.raises(ValueError, match="Unknown CSV column in types: gone"):
        read(tmp_path, dict(types=dict(gone="text")))


@pytest.mark.parametrize(
    "line,said",
    [
        ("no,item,price\n", "no column amount. Expected no, item, amount"),
        ("a,b,c\n", "first 100 lines have no header"),
        ("x\n" * 100 + "no,item,amount\n", "first 100 lines have no header"),
    ],
)
@pytest.mark.parametrize("more", ["", "only_new: true", "save_raw: raw.sales"])
def test_a_changed_header_stops_and_the_table_stays(tmp_path, line, said, more):
    doc = job(more=more, mode="append" if "raw" not in more else "overwrite")
    write(tmp_path, "a.csv")
    engine.execute(doc, tmp_path)
    before = rows(tmp_path)
    write(tmp_path, "b.csv", line)
    report = preview.verify(doc, tmp_path, tmp_path)
    assert not report["ok"] and said in report["errors"][0]
    with pytest.raises(ValueError, match="b.csv: Stopped because") as failed:
        engine.execute(doc, tmp_path)
    assert said in str(failed.value)
    assert rows(tmp_path) == before
    if "raw" in more:
        assert rows(tmp_path, "raw.sales") == before
    # The history keeps the names, which are the job's own.
    kept = jobs.safe_error(str(failed.value))
    assert said in kept and "b.csv" not in kept
    short = server.short_failure(str(failed.value), "ko")
    assert short == server.short_failure(kept, "ko") and short.endswith("멈췄어요")
    if "amount." in said:
        assert short == "amount 열이 없어서 멈췄어요"
    for text in (str(failed.value), kept):
        ko = i18n.translate_error(text, "ko")
        assert "멈췄어요" in ko and "Stopped" not in ko, ko


@pytest.mark.parametrize("mode", ["append", "overwrite", "{mode}"])
def test_a_new_column_is_said_and_does_not_stop_the_load(tmp_path, mode):
    text = JOB.format(path="*.csv", more="", mode="append")
    if mode == "{mode}":
        text = text.replace("mode: append", "mode: upsert, key: no")
    else:
        text = text.replace("mode: append", "mode: " + mode)
    doc = pipeline.compile_graph(pipeline.parse(text))
    write(tmp_path, "a.csv")
    engine.execute(doc, tmp_path)
    write(tmp_path, "a.csv", "no,sale,item,amount\n", "3,5,plate,80\n")
    for result in (preview.verify(doc, tmp_path, tmp_path), engine.execute(doc, tmp_path)):
        assert result.get("ok", True), result
        assert warnings(result, "sales") == [dict(kind="newColumns", columns=["sale"])]
        assert dict(kind="newColumnsLeftOut", columns=["sale"]) in warnings(
            result, "publish"
        )
    assert dict(no=3, item="plate", amount=80) in rows(tmp_path)


def test_a_new_column_goes_into_a_new_table(tmp_path):
    write(tmp_path, "a.csv")
    write(tmp_path, "b.csv", "no,item,amount,sale\n", "3,plate,80,5\n")
    engine.execute(job(), tmp_path)
    assert [r["sale"] for r in rows(tmp_path)] == [None, None, 5]


def test_a_renamed_column_is_read_once_it_is_named(tmp_path):
    write(tmp_path, "a.csv")
    engine.execute(job(more="only_new: true"), tmp_path)
    write(tmp_path, "b.csv", "no,item,price\n", "3,plate,80\n")
    text = JOB.format(path="*.csv", more=", only_new: true", mode="append")
    text = text.replace("[no, item, amount]", "[no, item, price]").replace(
        "serve:\n",
        "transform:\n  tidy: {from: sales, columns: {amount: {from: price}}}\nserve:\n",
    ).replace("from: sales, mode", "from: tidy, mode")
    doc = pipeline.compile_graph(pipeline.parse(text))
    # The file from before the change is not read again, so nothing asks for it.
    info = source_schema.describe(tmp_path, doc["steps"], "tidy")
    assert "error" not in info
    assert [c["name"] for c in info["columns"]] == ["no", "item", "amount"]
    sales = {k: v for k, v in doc["steps"]["sales"].items()}
    assert lineage.file_schema(tmp_path, sales).names == ["no", "item", "price"]
    assert head.read(
        {k: v for k, v in sales.items() if k != "only_new"}, tmp_path, 10, only_new=True
    ).column_names == ["no", "item", "price"]
    engine.execute(doc, tmp_path)
    assert sorted(r["amount"] for r in rows(tmp_path)) == [80, 110, 120]
    again = engine.execute(doc, tmp_path)
    assert again["steps"]["publish"]["outcome"] == "no_new_files"


@pytest.mark.parametrize("only", [True, False])
def test_the_raw_table_goes_on_with_another_header(tmp_path, only):
    more = "save_raw: raw.sales" + (", only_new: true" if only else "")
    write(tmp_path, "a.csv")
    plain = JOB.format(path="*.csv", more=", " + more, mode="overwrite")
    engine.execute(pipeline.compile_graph(pipeline.parse(plain)), tmp_path)
    if not only:
        (tmp_path / "a.csv").unlink()
    write(tmp_path, "b.csv", "no,item,price,sale\n", "3,plate,80,\n")
    query = "SELECT no, coalesce(price, amount) AS amount FROM sales" if only else (
        "SELECT no, price AS amount FROM sales"
    )
    text = plain.replace("[no, item, amount]", "[no, item, price]").replace(
        "serve:\n", f"transform:\n  t: {{from: sales, sql: '{query}'}}\nserve:\n"
    ).replace("from: sales, mode", "from: t, mode").replace("shop.sales", "shop.next")
    doc = pipeline.compile_graph(pipeline.parse(text))
    report = preview.verify(doc, tmp_path, tmp_path)
    assert report["ok"], report["errors"]
    result = engine.execute(doc, tmp_path)
    assert warnings(result, "sales")[0] == dict(kind="newColumns", columns=["sale"])
    wanted = [120, 110, 80] if only else [80]
    assert sorted(r["amount"] for r in rows(tmp_path, "shop.next")) == sorted(wanted)
    raw = rows(tmp_path, "raw.sales")
    assert len(raw) == len(wanted) and {"amount", "price", "sale"} <= raw[0].keys()
    if not only:
        # Renaming the new column to the old name is all that is needed.
        step = engine.execute(doc, tmp_path)["steps"]["sales"]
        assert set(step["preview"][0]) == {"no", "item", "price", "sale"}


OTHER = "id,item,amount\n1,cup,120\nno,name,price\n2,candle,110\n"


def corrected(root, more):
    """Writes the job for the first or the second header of the same file."""
    path = root / "j.yaml"
    (root / "a.csv").write_text(OTHER)

    def use(names, least=1):
        text = JOB.format(path="*.csv", more=more, mode=f"overwrite, check: {{min_rows: {least}}}")
        path.write_text(text.replace("no, item, amount", names))

    return path, use


def test_a_run_does_not_go_on_from_a_raw_copy_read_with_another_header(tmp_path):
    path, use = corrected(tmp_path, ", save_raw: raw.sales")
    use("id, item, amount", least=9)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path)
    assert jobs.logs(tmp_path, "j")[0]["resume"]["available"]
    use("no, name, price")
    with pytest.raises(ValueError, match="source_changed"):
        jobs.run(tmp_path, path, resume=True)
    jobs.run(tmp_path, path)
    assert [(r["name"], str(r["price"])) for r in rows(tmp_path)] == [("candle", "110")]


def test_a_raw_copy_without_the_named_columns_is_refused(tmp_path):
    path, use = corrected(tmp_path, ", save_raw: raw.sales, only_new: true")
    use("id, item, amount")
    jobs.run(tmp_path, path)
    before = rows(tmp_path)
    use("no, name, price")
    for options in ({}, dict(transform_only=True)):
        with pytest.raises(ValueError, match="raw.sales belongs to another source"):
            jobs.run(tmp_path, path, **options)
    assert rows(tmp_path) == before


def test_the_raw_table_goes_on_when_names_are_first_given(tmp_path):
    write(tmp_path, "a.csv", titles="")
    more = "only_new: true, save_raw: raw.sales"
    named = JOB.format(path="*.csv", more=", " + more, mode="overwrite")
    for text in (named.replace("header: [no, item, amount], ", ""), named):
        engine.execute(pipeline.compile_graph(pipeline.parse(text)), tmp_path)
        write(tmp_path, "b.csv")
    assert len(rows(tmp_path)) == 4


@pytest.mark.parametrize("header_setting", ["", ", header: true"])
def test_a_plain_header_is_as_strict_as_before(tmp_path, header_setting):
    text = f"collect:\n  s: {{path: '*.csv'{header_setting}}}\nserve:\n  t.x: {{from: s, mode: append}}\n"
    doc = pipeline.compile_graph(pipeline.parse(text))
    write(tmp_path, "a.csv", titles="")
    write(tmp_path, "b.csv", "amount,no,item\n", "1,2,x\n", titles="")
    with pytest.raises(ValueError, match="Columns differ from a.csv"):
        engine.execute(doc, tmp_path)
    write(tmp_path, "a.csv")
    with pytest.raises(ValueError, match="Invalid CSV quote|CSV line"):
        engine.execute(doc, tmp_path)


@pytest.mark.parametrize("value", ["[]", "[a, a]", "[1, b]", "['']", "yes please", "null"])
def test_the_setting_is_checked(value):
    text = f"collect: {{s: {{path: a.csv, header: {value}}}}}\nserve: {{t.x: {{from: s, mode: append}}}}"
    with pytest.raises(ValueError, match="header must be true, false or a list"):
        pipeline.compile_graph(pipeline.parse(text))


def test_the_editor_writes_the_names_on_one_line():
    text = "collect:\n  s: {path: a.csv}\nserve:\n  t.x: {from: s, mode: append}\n"
    steps = pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]
    steps["s"]["header"] = ["주문번호", "2024", "a, b"]
    out = pipeline.render(text, steps)
    assert "header: [주문번호, '2024', 'a, b']" in out
    again = pipeline.compile_graph(pipeline.parse(out), editor=True)["steps"]
    assert again["s"]["header"] == steps["s"]["header"]
    assert pipeline.render(out, again) == out


def test_the_first_rows_of_a_large_file(tmp_path):
    path = tmp_path / "a.csv"
    write(tmp_path, path.name, rows="1,cup,120\n" * 500)
    table = head.parse(path, 5, header=NAMES, block=16)
    assert table.column_names == NAMES and len(table) >= 5
    # Wherever the first block ends, a header which was cut is not taken.
    text = "title\nno,item,amount,sale\n1,cup,120,5\n"
    path.write_text(text + "2,cup,3,4\n" * 500)
    for size in range(1, 60):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(head, "SAMPLE", size)
            table = head.parse(path, 1, header=NAMES, block=size)
        assert table.column_names == [*NAMES, "sale"], size
    path.write_text("x\n" * 200)
    with pytest.raises(ValueError, match="have no header"):
        head.parse(path, 5, header=NAMES, block=16)


def test_columns_are_suggested_and_traced(tmp_path):
    write(tmp_path, "a.csv")
    write(tmp_path, "b.csv", "sale,amount,no,item\n", "3,5,80,x\n")
    step = dict(type="file", path="*.csv", header=NAMES)
    info = source_schema.describe(tmp_path, dict(s=step), "s")
    assert [c["name"] for c in info["columns"]] == [*NAMES, "sale"]
    assert lineage.file_schema(tmp_path, step).names == [*NAMES, "sale"]


def look(root, setting=None, path="*.csv", **more):
    step = dict(type="file", path=path)
    if setting is not None:
        step["header"] = setting
    return header.look(root, dict(steps=dict(s=step), key="s", **more))


def test_the_box_guesses_the_header(tmp_path):
    write(tmp_path, "a.csv", titles="")
    found = look(tmp_path)
    assert (found["first"], found["guess"], found["several"]) == (1, 1, False)
    write(tmp_path, "b.csv")
    found = look(tmp_path)
    assert (found["file"], found["several"]) == ("b.csv", True)
    assert (found["first"], found["guess"], found["width"]) == (1, 5, 3)
    assert found["lines"][3]["fields"] == NAMES
    # A title which fills the width with empty cells names no columns.
    write(tmp_path, "b.csv", titles="report,,\nJanuary,,\n")
    assert look(tmp_path)["guess"] == 3
    # The file on which the last run stopped is shown.
    assert look(tmp_path, stopped="sales: a.csv: Stopped")["file"] == "a.csv"


def test_the_box_compares_the_names(tmp_path):
    write(tmp_path, "a.csv", "item,no,amount\n")
    found = look(tmp_path, NAMES)
    assert (found["found"], found["missing"]) == (5, [])
    write(tmp_path, "a.csv", "no,item,price\n")
    found = look(tmp_path, NAMES)
    assert (found["found"], found["missing"], found["guess"]) == (None, ["amount"], 5)
    write(tmp_path, "a.csv", "a,b,c\n")
    assert look(tmp_path, NAMES)["missing"] == NAMES


def test_the_box_reads_remote_files_only_when_asked(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "matches", lambda *_: pytest.fail("read"))
    assert look(tmp_path, path="s3://b/a.csv") == dict(remote=True)


def test_the_box_reads_only_the_start(tmp_path, monkeypatch):
    path = tmp_path / "a.csv"
    write(tmp_path, path.name, rows="1,cup,120\n" * 200_000)
    sizes = []
    texts = head.texts

    def counted(*args):
        for text in texts(*args):
            sizes.append(len(text))
            yield text

    monkeypatch.setattr(head, "texts", counted)
    assert look(tmp_path)["guess"] == 5
    assert sum(sizes) <= 64 * 1024 and path.stat().st_size > 1_000_000
    assert Path(path).exists()


@pytest.mark.parametrize("line", [",item,amount\n", "no,amount,amount\n", ",amount\n"])
def test_a_row_of_data_is_not_proposed_for_a_header_with_bad_names(tmp_path, line):
    data = "0,cup,120\n1,pen,30\n2,cap,5\n" if line.count(",") == 2 else "0,5\n1,6\n"
    write(tmp_path, "a.csv", line, data, titles="")
    found = look(tmp_path)
    assert found["guess"] == 1 and not found["lines"][0]["usable"]


def test_a_header_can_be_chosen_below_more_titles_than_rows(tmp_path):
    write(tmp_path, "a.csv", rows="1,cup,120\n", titles="by,Kim\nfor,May\nof,shop\n")
    lines = look(tmp_path)["lines"]
    assert lines[3]["fields"] == NAMES and lines[3]["usable"]
    write(tmp_path, "a.csv", titles="by,Kim\n")
    assert [x["usable"] for x in look(tmp_path)["lines"]] == [False, True, True, True]


def test_the_file_with_the_longer_name_is_the_one_which_stopped(tmp_path):
    write(tmp_path, "1.csv")
    write(tmp_path, "11.csv", "no,item,price\n")
    found = look(tmp_path, NAMES, stopped="sales: 11.csv: Stopped")
    assert (found["file"], found["missing"]) == ("11.csv", ["amount"])


def test_only_a_run_which_stopped_at_the_header_looks_for_its_file(tmp_path):
    # The names were changed after a.csv had been loaded, and b.csv has bad rows.
    write(tmp_path, "a.csv", "no,item,price\n")
    write(tmp_path, "b.csv", rows="1,cup,2,3\n")
    found = look(tmp_path, NAMES, stopped="CSV line 6")
    assert (found["file"], found["stopped"], found["missing"]) == ("b.csv", False, [])
    said = "Stopped because the header has no column amount. Expected no, item, amount. "
    said += "Choose the header again in the file step"
    for text in (said, i18n.translate_error(said, "ko")):
        found = look(tmp_path, NAMES, stopped=text)
        assert (found["file"], found["stopped"]) == ("a.csv", True)


def test_a_name_with_a_line_break_is_said_in_both_languages(tmp_path):
    write(tmp_path, "a.csv")
    with pytest.raises(ValueError) as failed:
        files.read(
            dict(type="file", path="*.csv", header=["no", "amount\n(won)"]),
            tmp_path,
            formats.read_file,
        )
    said = str(failed.value)
    assert i18n.translate_error(said, "ko").startswith("a.csv: amount\n(won) 열이 없어서")
    assert server.short_failure(said, "ko") == "amount\n(won) 열이 없어서 멈췄어요"


def test_a_new_column_stays_in_the_raw_copy_where_it_is_empty(tmp_path):
    query = "SELECT no, coalesce(memo, 0) AS memo FROM sales"
    text = JOB.format(path="*.csv", more=", save_raw: raw.sales", mode="overwrite").replace(
        "serve:\n", f"transform:\n  t: {{from: sales, sql: '{query}'}}\nserve:\n"
    ).replace("from: sales, mode", "from: t, mode")
    doc = pipeline.compile_graph(pipeline.parse(text))
    late = "".join(f"{n},cup,1,{7 if n > 400 else ''}\n" for n in range(500))
    write(tmp_path, "a.csv", "no,item,amount,memo\n", late)
    # The first rows have no value for it either.
    for sample in (5, None):
        report = preview.verify(doc, tmp_path, tmp_path, sample)
        assert report["ok"], report["errors"]
    engine.execute(doc, tmp_path)
    write(tmp_path, "a.csv", "no,item,amount,memo\n", "3,plate,80,\n")
    report = preview.verify(doc, tmp_path, tmp_path)
    assert report["ok"], report["errors"]
    engine.execute(doc, tmp_path)
    assert rows(tmp_path) == [dict(no=3, memo=0)]
    engine.execute(doc, tmp_path, transform_only=True)
    assert rows(tmp_path) == [dict(no=3, memo=0)]


def test_long_rows_are_joined_once(tmp_path, monkeypatch):
    path = tmp_path / "a.csv"
    path.write_bytes(b"title\r\nno,text\r\n" + b"1," + b"x" * 3_000_000 + b"\r\n")
    seen = []

    class Lines:
        def findall(self, data):
            seen.append(len(data))
            return []

    monkeypatch.setattr(formats, "NEWLINE", Lines())
    data, _ = head.top(path, dict(path="a.csv"))
    assert data == path.read_bytes() and sum(seen) == len(data)


@pytest.mark.parametrize("before", [65535, 65536, 65537])
def test_a_line_end_cut_in_two_counts_once(tmp_path, before):
    (tmp_path / "a.csv").write_bytes(b"x" * (before - 1) + b"\r\n" + b"t\r\n" * 98 + b"no,b\r\n1,2\r\n")
    data, _ = head.top(tmp_path / "a.csv", dict(path="a.csv"))
    assert formats.seek_header(data, ["no", "b"], ",")[0][0] == 100


@pytest.mark.parametrize("more", ["", "only_new: true", "save_raw: raw.sales"])
def test_a_new_column_does_not_stop_a_load_behind_other_steps(tmp_path, more):
    text = JOB.format(path="*.csv", more=more and ", " + more, mode="append").replace(
        "serve:\n",
        "transform:\n"
        "  some: {from: sales, filter: 'no > 0'}\n"
        "  tidy: {from: some, columns: {total: {from: amount}}}\n"
        "serve:\n",
    ).replace("from: sales, mode", "from: tidy, mode")
    doc = pipeline.compile_graph(pipeline.parse(text))
    write(tmp_path, "a.csv")
    engine.execute(doc, tmp_path)
    if "new" not in more:
        (tmp_path / "a.csv").unlink()
    write(tmp_path, "b.csv", "no,sale,item,amount\n", "3,5,plate,80\n")
    report = preview.verify(doc, tmp_path, tmp_path)
    assert report["ok"], report["errors"]
    for result in (report, engine.execute(doc, tmp_path)):
        assert dict(kind="newColumnsLeftOut", columns=["sale"]) in warnings(
            result, "publish"
        )
    assert dict(no=3, item="plate", total=80) in rows(tmp_path)
