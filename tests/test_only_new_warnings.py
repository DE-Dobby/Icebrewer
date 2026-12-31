from pathlib import Path

import pytest

from icebrewer import engine, i18n, incremental, pipeline, preview, storage


def job(transform, mode="append", keys="", raw=False, both=True):
    save = "    save_raw: raw.{}\n" if raw else "{}"
    return pipeline.compile_graph(
        pipeline.parse(
            "collect:\n"
            + "".join(
                f"  {name}:\n    path: '{name}*.csv'\n"
                + ("    only_new: true\n" if only else "")
                + save.format(name if raw else "")
                for name, only in (("orders", True), ("buyers", both))
            )
            + f"transform:\n  made:\n{transform}"
            + f"serve:\n  sales.made: {{from: made, mode: {mode}{keys}}}\n"
        )
    )


JOIN = "    join: [orders, buyers]\n    by: buyer\n"
TOTAL = "    from: orders\n    group_by: buyer\n    metrics: {total: sum(amount)}\n"


def put(root, name, text):
    (root / f"{name}.csv").write_text(text)


def put_both(root, run, order, buyer):
    put(root, f"orders{run}", f"id,buyer,amount\n{run},{order},10\n")
    put(root, f"buyers{run}", f"buyer,town\n{buyer},t{buyer}\n")


def said(result):
    return [
        (w["kind"], w["step"])
        for record in result["steps"].values()
        for w in record.get("account", {}).get("warnings", ())
        if w["kind"].startswith("newFiles")
    ]


def rows(root, sort):
    found = storage.catalog(root).load_table("sales.made").scan().to_arrow()
    return found.sort_by(sort).to_pylist()


@pytest.mark.parametrize(
    "transform,mode,keys,kind,step",
    [
        (JOIN, "append", "", "newFilesJoin", "made"),
        (TOTAL, "upsert", ", key: [buyer]", "newFilesTotal", "made"),
    ],
)
def test_a_job_which_loses_rows_is_told_and_still_runs(
    tmp_path, transform, mode, keys, kind, step
):
    doc = job(transform, mode, keys)
    put_both(tmp_path, 1, 1, 2)
    assert said(preview.verify(doc, tmp_path, tmp_path)) == [(kind, step)]
    result = engine.execute(doc, tmp_path)
    assert said(result) == [(kind, step)]
    for lang in ("en", "ko"):
        assert f"{step}: " in i18n.strings(lang)[kind].format(step=step)


@pytest.mark.parametrize(
    "transform,mode,keys,complete",
    [
        (JOIN, "overwrite", "", [(1, "t1"), (2, "t2")]),
        (TOTAL, "overwrite", "", [(1, 20)]),
    ],
)
def test_the_advice_gives_the_whole_result(tmp_path, transform, mode, keys, complete):
    doc = job(transform, mode, keys, raw=True)
    # Each buyer comes in another run than the order of that buyer.
    put_both(tmp_path, 1, 1, 2)
    assert said(engine.execute(doc, tmp_path)) == []
    put_both(tmp_path, 2, 1 if transform == TOTAL else 2, 1)
    assert said(engine.execute(doc, tmp_path)) == []
    if transform == JOIN:
        assert [(r["buyer"], r["town"]) for r in rows(tmp_path, "buyer")] == complete
    else:
        assert [tuple(r.values()) for r in rows(tmp_path, "buyer")] == complete


@pytest.mark.parametrize(
    "transform,mode,keys",
    [
        (JOIN, "append", ""),
        (JOIN.replace("by:", "how: left\n    by:"), "append", ""),
        ("    from: orders\n    sql: SELECT id, amount FROM orders\n", "append", ""),
        (
            "    from: orders\n    sql: SELECT id, amount FROM orders\n",
            "upsert",
            ", key: [id]",
        ),
    ],
)
def test_a_right_job_is_not_told(tmp_path, transform, mode, keys):
    doc = job(transform, mode, keys, both=False)
    put_both(tmp_path, 1, 1, 1)
    assert said(engine.execute(doc, tmp_path)) == []


def test_replace_by_is_told(tmp_path):
    doc = job(
        "    from: orders\n    filter: amount > 0\n",
        "upsert",
        ", key: [buyer, id], replace_by: buyer",
    )
    put_both(tmp_path, 1, 1, 1)
    assert [kind for kind, _ in said(engine.execute(doc, tmp_path))] == [
        "newFilesReplaceBy"
    ]


@pytest.mark.parametrize("built", ["editor.js", "history.js"])
def test_the_page_is_sent_the_sentence_of_each_warning(built):
    """The server puts into a page only the sentences whose key stands whole in
    its script, so a key put together there would be shown as nothing."""
    page = Path(i18n.__file__).with_name("web") / built
    text = page.read_text(encoding="utf-8")
    keys = [k for k in i18n.strings("en") if k.startswith("newFiles") and k != "newFiles"]
    assert len(keys) == 9
    assert not [k for k in keys if k not in text]


def whole(transform, mode="upsert", keys=", key: [id]"):
    return pipeline.compile_graph(
        pipeline.parse(
            "collect:\n  orders: {path: 'orders*.csv', only_new: true}\n"
            "  buyers: {path: 'buyers*.csv'}\n"
            f"transform:\n  made:\n{transform}"
            f"serve:\n  sales.made: {{from: made, mode: {mode}{keys}}}\n"
        )
    )


@pytest.mark.parametrize(
    "transform,keys,kind,left_out",
    [
        ("    from: orders\n    split: 100\n", ", key: [id]", "newFilesSplit", True),
        (
            "    from: orders\n    dedupe: buyer\n    keep: {latest: id}\n",
            ", key: [id]",
            "newFilesKey",
            True,
        ),
        (
            "    sql: select o.id from orders o join buyers b on o.buyer = b.buyer\n"
            "    from: [orders, buyers]\n",
            ", key: [id]",
            "newFilesQuery",
            True,
        ),
        (
            "    python: made.py\n    from: orders\n",
            ", key: [id]",
            "newFilesPython",
            False,
        ),
    ],
)
def test_what_depends_on_keys_or_code_is_told(transform, keys, kind, left_out):
    steps = whole(transform, keys=keys)["steps"]
    found = incremental.new_files_warnings(steps)
    assert [w["kind"] for notes in found.values() for w in notes] == [kind]
    assert bool(incremental.schedule_refusals(steps)) == left_out
    for lang in ("en", "ko"):
        assert i18n.strings(lang)[kind].format(step="made")
