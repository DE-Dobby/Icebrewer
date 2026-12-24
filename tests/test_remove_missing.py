"""upsert with remove_missing: the table stays true to the input."""

import hashlib
import json
import math
import random
import sys
from fractions import Fraction

import pyarrow as pa
import pytest

from icebrewer import cli, engine, i18n, jobs, pipeline, preview, storage, upsert

JOB = """collect:
  docs: docs/*.md
transform:
  pieces: {from: docs, split: 1}
serve:
  help.documents:
    from: pieces
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    remove_missing: SHARE
"""
SENTENCES = ["환불 규칙.", "Delivery time.", "반품은 7일.", "Call us.", "영업 시간."]


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def rows_of(folder):
    """What the table must hold: one row for each sentence of each document."""
    rows = {}
    for name, sentences in folder.items():
        path = f"docs/{name}.md"
        whole = " ".join(sentences)
        seen, start = {}, 0
        for position, sentence in enumerate(sentences):
            piece = sentence + (" " if position + 1 < len(sentences) else "")
            count = seen.get(piece, 0)
            seen[piece] = count + 1
            key = (path, sha(f"{sha(path)}:{count}:{piece}"))
            rows[key] = (sha(whole), position, start, start + len(piece), piece)
            start += len(piece)
    return rows


def held(root, name="help.documents"):
    cat = storage.catalog(root)
    if not cat.table_exists(name):
        return {}, None
    table = cat.load_table(name)
    data = table.scan().to_arrow().to_pylist()
    rows = {
        (r["path"], r["piece_id"]): (
            r["content_hash"],
            r["position"],
            r["char_start"],
            r["char_end"],
            r["text"],
        )
        for r in data
    }
    assert len(rows) == len(data)
    return rows, table.current_snapshot().snapshot_id


def counts(before, after):
    matched = before.keys() & after.keys()
    updated = sum(before[k] != after[k] for k in matched)
    return dict(
        inserted=len(after.keys() - before.keys()),
        updated=updated,
        unchanged=len(matched) - updated,
        deleted=len(before.keys() - after.keys()),
    )


def change(rng, folder):
    for _ in range(rng.randint(0, 3)):
        kind = rng.choice(["add", "change", "rename", "empty", "delete", "delete"])
        if kind == "add" or not folder:
            name = f"d{rng.randrange(12)}"
            folder[name] = rng.choices(SENTENCES, k=rng.randint(1, 4))
            continue
        name = rng.choice(sorted(folder))
        if kind == "change":
            folder[name] = rng.choices(SENTENCES, k=rng.randint(1, 4))
        elif kind == "rename":
            folder[f"r{rng.randrange(12)}"] = folder.pop(name)
        elif kind == "empty":
            folder[name] = []
        else:
            del folder[name]


@pytest.mark.parametrize("seed", range(4))
def test_random_folders(seed, tmp_path):
    rng = random.Random(seed)
    stopped = 0
    for case in range(50):
        root = tmp_path / str(case)
        (root / "docs").mkdir(parents=True)
        folder, table = {}, {}
        share = rng.choice(["true", "0%", "20%", "34%", "50%", "100%"])
        (root / "job.yaml").write_text(JOB.replace("SHARE", share))
        job = pipeline.read_pipeline(root / "job.yaml")
        for run in range(5):
            change(rng, folder)
            for path in (root / "docs").iterdir():
                path.unlink()
            for name, sentences in folder.items():
                (root / "docs" / f"{name}.md").write_text(" ".join(sentences))
            after = rows_of(folder)
            names = {path for path, _ in table}
            gone = names - {path for path, _ in after}
            refused = None
            if not folder or not all(folder.values()):
                refused = "No files match" if not folder else "has no text"
            elif share != "true" and gone:
                part = Fraction(int(share[:-1]), 100)
                may = math.floor(part * len(names))
                if part and len(names) > 1:
                    may = max(may, 1)
                if len(gone) > may:
                    refused = f"would remove {len(gone)} of {len(names)} values"
                    stopped += 1
            _, snapshot = held(root)
            note = (seed, case, run, share)
            report = preview.verify(job, root, root)
            if refused:
                assert not report["ok"] and refused in str(report["errors"]), note
                with pytest.raises(ValueError, match=refused):
                    engine.execute(job, root)
                assert held(root) == (table, snapshot), note
                continue
            expected = counts(table, after)
            assert report["ok"], (note, report["errors"])
            target = report["targets"]["help.documents"]
            assert {k: target[k] for k in expected} == expected, note
            result = engine.execute(job, root)["steps"]["publish"]
            assert {k: result[k] for k in expected} == expected, note
            rows, new = held(root)
            assert rows == after, note
            assert result["committed"] == len(after), note
            if after == table:
                assert new == snapshot, note
            table = after
    assert stopped


def project(tmp_path, job, **documents):
    (tmp_path / "docs").mkdir(exist_ok=True)
    for path in (tmp_path / "docs").iterdir():
        path.unlink()
    for name, text in documents.items():
        (tmp_path / "docs" / f"{name}.md").write_text(text)
    (tmp_path / "job.yaml").write_text(job)
    return pipeline.read_pipeline(tmp_path / "job.yaml")


def test_brake_names_the_documents(tmp_path, monkeypatch, capsys):
    job = JOB.replace("SHARE", "20%")
    names = {f"d{i}": f"text {i}." for i in range(9)}
    engine.execute(project(tmp_path, job, **names), tmp_path)
    before = held(tmp_path)
    job = project(tmp_path, job, d0="text 0.", d1="text 1.")
    with pytest.raises(ValueError) as failure:
        engine.execute(job, tmp_path)
    message = str(failure.value)
    assert "would remove 7 of 9 values of document_id from help.documents" in message
    assert "more than 20%: docs/d" in message and ", …" in message
    assert held(tmp_path) == before
    korean = i18n.translate_error(message, "ko")
    assert "9개 중 7개" in korean and "docs/d" in korean and "아무것도" in korean
    monkeypatch.setattr(
        sys,
        "argv",
        ["icebrewer", "verify", "job.yaml", "--root", str(tmp_path), "--lang", "ko"],
    )
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        cli.main()
    out = capsys.readouterr()
    assert "아무것도 바꾸지 않았어요" in out.out + out.err


@pytest.mark.parametrize(
    "share,total,gone,goes",
    [
        ("20%", 3, 1, True),
        ("20%", 3, 2, False),
        ("20%", 12, 2, True),
        ("20%", 12, 3, False),
        ("20%", 1, 1, False),
        ("100%", 1, 1, True),
        ("0%", 3, 1, False),
    ],
)
def test_how_many_may_go(tmp_path, share, total, gone, goes):
    job = JOB.replace("SHARE", share)
    documents = {f"d{i:02}": f"text {i}." for i in range(total)}
    engine.execute(project(tmp_path, job, **documents), tmp_path)
    # Something stays in the input, also where no document of the table does.
    left = dict(list(documents.items())[gone:]) or {"new": "new."}
    if goes:
        engine.execute(project(tmp_path, job, **left), tmp_path)
        assert {p for p, _ in held(tmp_path)[0]} == {f"docs/{n}.md" for n in left}
    else:
        with pytest.raises(ValueError, match=f"remove {gone} of {total} values"):
            engine.execute(project(tmp_path, job, **left), tmp_path)


def test_the_stop_as_data(tmp_path, monkeypatch, capsys):
    job = JOB.replace("SHARE", "20%")
    documents = {f"d{i}": f"text {i}." for i in range(8)}
    project(tmp_path, job, **documents)
    jobs.run(tmp_path, tmp_path / "job.yaml")
    project(tmp_path, job, d0="text 0.", d1="text 1.")
    want = dict(
        total=8, count=6, limit="20%", names=[f"docs/d{i}.md" for i in range(2, 7)]
    )
    read = pipeline.read_pipeline(tmp_path / "job.yaml")
    report = preview.verify(read, tmp_path, tmp_path)
    missing = report["targets"]["help.documents"]["missing"]
    assert (missing["total"], missing["count"], missing["limit"]) == (8, 6, "20%")
    assert len(missing["names"]) == 5 and set(missing["names"]) <= {
        f"docs/d{i}.md" for i in range(2, 8)
    }
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        ["icebrewer", "run", "job.yaml", "--root", str(tmp_path), "--json"],
    )
    with pytest.raises(SystemExit):
        cli.main()
    printed = json.loads(capsys.readouterr().out)
    latest = jobs.logs(tmp_path, "job")[0]
    saved = jobs.logs(tmp_path, "job", latest["run_id"])
    for record in (printed["steps"]["publish"], saved["steps"]["publish"]):
        assert dict(record["missing"], names=None) == dict(want, names=None)
        assert len(record["missing"]["names"]) == 5


def test_history_and_older_snapshots(tmp_path):
    job = JOB.replace("SHARE", "true")
    engine.execute(project(tmp_path, job, a="x.", b="y. z."), tmp_path)
    _, first = held(tmp_path)
    engine.execute(project(tmp_path, job, a="x."), tmp_path)
    table = storage.catalog(tmp_path).load_table("help.documents")
    summary = table.current_snapshot().summary
    assert storage.changes(summary) == dict(added=0, updated=0, deleted=2)
    assert len(table.scan(snapshot_id=first).to_arrow()) == 3


MIRROR = """collect:
  rows: rows.csv
serve:
  shop.mirror:
    from: rows
    mode: upsert
    key: [region, id]
    remove_missing: SHARE
    table: {partition: [region], sort: [id]}
"""


def mirror(tmp_path, rows, share="true"):
    (tmp_path / "rows.csv").write_text(
        "region,id,v\n" + "".join(f"{r},{i},{v}\n" for (r, i), v in rows.items())
    )
    (tmp_path / "job.yaml").write_text(MIRROR.replace("SHARE", share))
    return pipeline.read_pipeline(tmp_path / "job.yaml")


def test_mirror_without_a_group(tmp_path):
    """Partitioned and sorted, and runs which only remove, down to whole files."""
    rng = random.Random(5)
    keys = [(r, i) for r in ("kr", "us", "de") for i in range(8)]
    table = {}
    for run in range(40):
        rows = dict(table)
        for key in rng.sample(keys, rng.randint(0, 6)):
            rows[key] = rng.randint(0, 3)
        for key in rng.sample(sorted(rows), rng.randint(0, len(rows) // 2)):
            del rows[key]
        if run % 7 == 6:  # A whole partition goes, and nothing else changes.
            rows = {k: v for k, v in table.items() if k[0] != "us"}
        if not rows:
            rows = {keys[0]: 1}
        engine.execute(mirror(tmp_path, rows), tmp_path)
        data = storage.catalog(tmp_path).load_table("shop.mirror").scan().to_arrow()
        assert {(r["region"], r["id"]): r["v"] for r in data.to_pylist()} == rows, run
        assert len(data) == len(rows)
        table = rows
    part = dict(list(table.items())[:1])
    with pytest.raises(ValueError, match="values of region, id from shop.mirror"):
        engine.execute(mirror(tmp_path, part, "10%"), tmp_path)


def test_empty_input_stops(tmp_path):
    engine.execute(mirror(tmp_path, {("kr", 1): 1}), tmp_path)
    job = mirror(tmp_path, {("kr", 1): 1})
    job["steps"]["publish"]["remove_missing"] = True
    (tmp_path / "rows.csv").write_text("region,id,v\n")
    (tmp_path / "job.yaml").write_text(
        MIRROR.replace("SHARE", "true").replace(
            "rows.csv",
            "{path: rows.csv, types: {region: text, id: integer, v: integer}}",
        )
    )
    job = pipeline.read_pipeline(tmp_path / "job.yaml")
    with pytest.raises(ValueError, match="has no rows"):
        engine.execute(job, tmp_path)
    data = storage.catalog(tmp_path).load_table("shop.mirror").scan().to_arrow()
    assert len(data) == 1


@pytest.mark.parametrize(
    "value", ["20", "'0.2'", "101%", "-1%", "yes please", "[1]", "null"]
)
def test_bad_share(value):
    with pytest.raises(ValueError, match="remove_missing must be"):
        pipeline.compile_graph(pipeline.parse(JOB.replace("SHARE", value)))


@pytest.mark.parametrize(
    "source,word",
    [
        ("{path: docs/*.md, only_new: true}", "only_new"),
        ("{path: docs/*.md, only_new: true, save_raw: raw.docs}", "only_new"),
        ("'docs/{run_date}/*.md'", "run date"),
    ],
)
def test_refuses_incomplete_input(source, word):
    text = JOB.replace("SHARE", "true").replace("docs/*.md", source)
    if word == "run date":
        text = "run_date: {days_ago: 1}\n" + text
    with pytest.raises(ValueError, match="does not work with") as failure:
        pipeline.compile_graph(pipeline.parse(text))
    assert word in str(failure.value)
    assert "help.documents" in i18n.translate_error(str(failure.value), "ko")


def test_refuses_a_filter_on_the_run_date_and_other_modes():
    text = "run_date: {days_ago: 1}\n" + JOB.replace("SHARE", "true").replace(
        "from: pieces", "from: today"
    ).replace(
        "serve:",
        '  today: {from: pieces, filter: "path < cast($run_date as varchar)"}\nserve:',
    )
    with pytest.raises(ValueError, match="with a run date"):
        pipeline.compile_graph(pipeline.parse(text))
    text = JOB.replace("SHARE", "true").replace("mode: upsert", "mode: append")
    text = text.replace("    key: [document_id, piece_id]\n", "")
    text = text.replace("    replace_by: document_id\n", "")
    with pytest.raises(ValueError, match="remove_missing requires upsert"):
        pipeline.compile_graph(pipeline.parse(text))


def test_sample_is_refused(tmp_path):
    job = project(tmp_path, JOB.replace("SHARE", "20%"), a="x. y.")
    report = preview.verify(job, tmp_path, tmp_path, sample=1)
    assert not report["ok"] and "--sample" in str(report["errors"])


@pytest.mark.parametrize("value", ["20%", "true", "false"])
def test_editor_keeps_the_key(value):
    source = JOB.replace("SHARE", value)
    steps = pipeline.compile_graph(pipeline.parse(source), editor=True)["steps"]
    steps = json.loads(json.dumps(steps))
    assert pipeline.render(source, steps) == source
    steps["pieces"]["split"] = 9
    assert pipeline.render(source, steps) == source.replace("split: 1", "split: 9")


def test_brake_finds_a_renamed_path(tmp_path):
    job = JOB.replace("SHARE", "0%") + "    columns: {file: {from: path}}\n"
    engine.execute(project(tmp_path, job, a="x.", b="y."), tmp_path)
    with pytest.raises(ValueError, match="more than 0%: docs/b.md"):
        engine.execute(project(tmp_path, job, a="x."), tmp_path)


def test_a_document_is_named_once_however_many_rows_it_has():
    paths = [f"d{i}.md" for i in range(7) for _ in range(4)]
    old = pa.table({"id": list(range(28)), "path": paths})
    step = {"table": "h.d", "remove_missing": "0%"}
    for stale, names, more in (
        (range(8), ["d0.md", "d1.md"], False),
        (range(28), [f"d{i}.md" for i in range(5)], True),
    ):
        with pytest.raises(ValueError) as stop:
            upsert.check_removal(step, old, old.slice(0, 1), ["id"], set(stale))
        assert stop.value.missing["names"] == names
        said = ", ".join(names) + (", …" if more else "")
        assert f": {said}. Nothing" in str(stop.value)
