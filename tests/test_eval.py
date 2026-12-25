"""The list of questions, the report of eval and the search rule of a check."""

import csv
import io
import json
import math
import random
import re
import sys
import unicodedata
from types import SimpleNamespace

import pyarrow as pa
import pytest

from icebrewer import (
    cli,
    engine,
    evaluation,
    i18n,
    jobs,
    memory,
    pipeline,
    preview,
    retrieval,
    server,
    storage,
    vectors,
)
from test_editor_checks import sent
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

TOPICS = ("refund", "delivery", "password", "환불", "배송", "비밀번호")


def fake_vector(text):
    head = [1.0 + text.count(word) * 3 * (word in text) for word in TOPICS]
    return [float(word in text) * h for word, h in zip(TOPICS, head)] + [0.1] * (
        384 - len(TOPICS)
    )


@pytest.fixture
def calls(monkeypatch):
    calls = []

    def encode(model, batch):
        calls.extend(batch)
        return [fake_vector(t) for t in batch]

    monkeypatch.setattr(vectors, "NEW", vectors.E5)
    monkeypatch.setattr(vectors, "encode", encode)
    monkeypatch.setattr(
        vectors,
        "tokenizer",
        lambda model, preview=False: SimpleNamespace(encode=lambda t: SimpleNamespace(ids=t)),
    )
    return calls


def passages(calls):
    return [c for c in calls if c.startswith("passage: ")]


# The slow and simple truth: nearness and words, joined by rank.


def slow_terms(text):
    found = []
    for run in re.findall(r"[a-z0-9_]+|[가-힣]+", text):
        if run[0] >= "가":
            found += [run[i : i + 2] for i in range(max(1, len(run) - 1))]
        else:
            found.append(run)
    return list(dict.fromkeys(found))


def slow_count(term, text):
    if term[0] >= "가":
        return text.count(term)
    return re.findall(r"[a-z0-9_]+", text).count(term)


def slow_order(rows, question, vector):
    def norm(t):
        return unicodedata.normalize("NFKC", t).casefold()

    def distance(v):
        dot = sum(a * b for a, b in zip(v, vector))
        sizes = math.sqrt(sum(a * a for a in v) * sum(b * b for b in vector))
        return round(1 - dot / sizes, 12)

    texts = [norm(r["text"]) for r in rows]
    n = len(rows)
    mean = sum(map(len, texts)) / n if n else 0
    words = [0.0] * n
    for term in slow_terms(norm(question)):
        counts = [slow_count(term, t) for t in texts]
        held = sum(c > 0 for c in counts)
        if not held:
            continue
        idf = math.log(1 + (n - held + 0.5) / (held + 0.5))
        for i, c in enumerate(counts):
            if c:
                long = 1.2 * (0.25 + 0.75 * len(texts[i]) / mean)
                words[i] += idf * float(c) * 2.2 / (c + long)
    near = [distance(r["vector"]) for r in rows]
    fixed = {
        i: place
        for place, i in enumerate(
            sorted(
                range(n),
                key=lambda i: tuple(
                    rows[i][k] for k in ("path", "position", "piece_id", "text")
                ),
            )
        )
    }
    score = [0.0] * n
    for place, i in enumerate(sorted(range(n), key=lambda i: (near[i], fixed[i])), 1):
        score[i] += 1 / (60 + place)
    held = [i for i in range(n) if words[i] > 0]
    held.sort(key=lambda i: (-words[i], near[i], fixed[i]))
    for place, i in enumerate(held, 1):
        score[i] += 1 / (60 + place)
    return sorted(range(n), key=lambda i: (-score[i], near[i], fixed[i]))


def slow_vector(rng):
    head = [float(rng.randint(0, 3)) for _ in range(5)]
    return head + [1.0] + [0.0] * 378


def table_of(rows):
    names = ("text", "path", "position", "piece_id")
    data = {k: pa.array([r[k] for r in rows], pa.int64() if k == "position" else pa.string()) for k in names}
    data["vector"] = pa.array([r["vector"] for r in rows], vectors.TYPE)
    data["vector_column"] = pa.array(["text"] * len(rows), pa.string())
    for key, value in vectors.E5.meta.items():
        data[key] = pa.array(
            [value] * len(rows), pa.int64() if isinstance(value, int) else pa.string()
        )
    return pa.table(data)


def test_places_and_numbers_against_a_slow_search():
    rng = random.Random(7)
    words = ["refund", "Delivery", "password", "환불은", "배송", "비밀번호를", "a", "값"]
    names = ["a.md", "b.md", "안내.md", "d/e.md"]
    for case in range(400):
        rows = [
            dict(
                text=" ".join(rng.choices(words, k=rng.randint(1, 6))),
                path=rng.choice(names),
                position=rng.randint(0, 2),
                piece_id=f"{i:03}",
                vector=slow_vector(rng),
            )
            for i in range(rng.choice([0, 1, 2, 5, 12, 30]))
        ]
        questions = []
        for n in range(rng.randint(1, 6)):
            right = rng.sample(names + ["gone.md"], rng.choice([1, 1, 2]))
            # A file named on macOS may be in decomposed letters.
            if rng.random() < 0.3:
                right = [unicodedata.normalize("NFD", d) for d in right]
            text = " ".join(rng.choices(words, k=rng.randint(1, 3)))
            questions.append(dict(question=text, documents=right, row=n + 2))
        asked = [slow_vector(rng) for _ in questions]
        top = rng.randint(1, 5)
        data = table_of(rows)
        results = evaluation.measure(data, questions, asked, top)
        first = within = 0
        for q, vector, found in zip(questions, asked, results):
            order = slow_order(rows, q["question"], vector)
            right = {unicodedata.normalize("NFC", d) for d in q["documents"]}
            places = [n for n, i in enumerate(order, 1) if rows[i]["path"] in right]
            place = min(places, default=None)
            assert found["place"] == place, case
            assert found["found"] == list(
                dict.fromkeys(rows[i]["path"] for i in order[:top])
            ), case
            assert found["missing"] == (not right & {r["path"] for r in rows}), case
            first += place == 1
            within += place is not None and place <= top
        assert evaluation.counts(results, top) == dict(
            questions=len(questions), first=first, within=within
        )


def test_a_large_table_is_ordered_in_parts(monkeypatch):
    monkeypatch.setattr(evaluation, "PLACES", 25)
    rng = random.Random(3)
    rows = [
        dict(text=f"row {i}", path=f"{i % 4}.md", position=i, piece_id=str(i), vector=slow_vector(rng))
        for i in range(10)
    ]
    questions = [dict(question=f"row {i}", documents=["1.md"], row=i) for i in range(9)]
    asked = [slow_vector(rng) for _ in questions]
    parts = evaluation.measure(table_of(rows), questions, asked, 3)
    monkeypatch.setattr(evaluation, "PLACES", 10**9)
    assert parts == evaluation.measure(table_of(rows), questions, asked, 3)


def test_questions_read_as_a_slow_reader(tmp_path):
    rng = random.Random(11)
    pieces = ["환불", "refund", " ", ",", '"', "\n", "?", "007", "NA", "null", "é"]
    path = tmp_path / "q.csv"
    for case in range(300):
        rows = []
        for _ in range(rng.randint(1, 12)):
            question = "".join(rng.choices(pieces, k=rng.randint(1, 4))).strip() or "x"
            document = rng.choice(["a.md", "b c.md", "한,글.md", "001", "NA"])
            rows.append((question, document))
            if rng.random() < 0.3:
                rows.append((question, rng.choice(["a.md", "z.md"])))
        out = io.StringIO()
        writer = csv.writer(out, lineterminator=rng.choice(["\n", "\r\n"]))
        header = ["question", "document"] + rng.choice([[], ["memo"]])
        writer.writerow(header)
        for row in rows:
            if rng.random() < 0.1:
                writer.writerow([""] * len(header))
            writer.writerow([*row, *(["1"] if len(header) == 3 else [])])
        path.write_bytes(rng.choice([b"", b"\xef\xbb\xbf"]) + out.getvalue().encode())
        expected = {}
        for question, document in rows:
            documents = expected.setdefault(question, [])
            if document not in documents:
                documents.append(document)
        found = evaluation.read_questions(path)
        # Line ends inside a cell are those of the file.
        assert {
            q["question"].replace("\r\n", "\n"): q["documents"] for q in found
        } == expected, case
        records = list(csv.reader(io.StringIO(out.getvalue(), newline="")))
        for q in found:
            assert records[q["row"] - 1][0].strip() == q["question"], case


@pytest.mark.parametrize(
    "data,said,korean",
    [
        (None, "Cannot read the questions file", "읽을 수 없어요"),
        (b"", "has no questions", "질문이 없어요"),
        (b"question,document\n", "has no questions", "질문이 없어요"),
        (b"question,document\n,\n", "has no questions", "질문이 없어요"),
        ("question,document\n환불,a\n".encode("cp949"), "as UTF-8 at row 2", "UTF-8"),
        ("question,document\n환불,a\n".encode("utf-16"), "as UTF-8 at row 1", "UTF-8"),
        ("question,document\n환불,a\n".encode("utf-16-le"), "as UTF-8", "UTF-8"),
        (b"question;document\na;b\n", "It names question;document", "첫 행"),
        (b"question\ta\n", "must name the columns question and", "첫 행"),
        (b"Question,Document\na,b\n", "must name the columns", "첫 행"),
        (b"question,document\na,b\n,c\n", "no question in row 3", "3번째 행"),
        (b"question,document\n\nq,\n", "no document in row 3", "3번째 행"),
        (b'question,document\n"a\n\nb",c\nq,\n', "no document in row 3", "3번째"),
        (b"question,document\na,b,c\n", "CSV line 2 has 3 fields", "3개"),
        (b'question,document\n"a,b\n', "Invalid CSV quote on line 2", "따옴표"),
    ],
)
def test_a_bad_list_of_questions_is_explained(tmp_path, data, said, korean):
    path = tmp_path / "q.csv"
    if data is not None:
        path.write_bytes(data)
    with pytest.raises(ValueError, match=said) as failure:
        evaluation.read_questions(path)
    assert "q.csv" in str(failure.value)
    translated = i18n.translate_error(str(failure.value), "ko")
    assert korean in translated and "q.csv" in translated


DOCS = {
    "refund.md": "refund within seven days. 환불은 7일 안에 신청해요.",
    "delivery.md": "delivery takes two days. 배송은 이틀 걸려요.",
    "password.md": "password can be changed in settings. 비밀번호는 설정에서.",
}
QUESTIONS = (
    "question,document\n"
    "refund,docs/refund.md\n"
    "배송 delivery,docs/delivery.md\n"
    "password,docs/password.md\n"
)


def project(root, check="{questions: questions.csv, top: 1, min: 3}", serve=None):
    (root / "docs").mkdir(exist_ok=True)
    for name, text in DOCS.items():
        (root / "docs" / name).write_text(text, encoding="utf-8")
    (root / "questions.csv").write_text(QUESTIONS, encoding="utf-8")
    serve = serve or (
        "  help.documents:\n    from: vectors\n    mode: upsert\n"
        "    key: [document_id, piece_id]\n    replace_by: document_id\n"
    )
    text = (
        "collect:\n  docs: docs/*.md\ntransform:\n"
        "  pieces: {from: docs, split: 500}\n  vectors: {from: pieces, embed: text}\n"
        f"serve:\n{serve}"
    )
    if check:
        text += f"    check:\n      search: {check}\n"
    path = root / "job.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def rows(root, table="help.documents"):
    cat = storage.catalog(root)
    return cat.load_table(table).scan().to_arrow() if cat.table_exists(table) else None


def test_a_failed_check_publishes_nothing_and_resume_uses_the_new_list(
    tmp_path, calls
):
    path = project(tmp_path)
    (tmp_path / "questions.csv").write_text(
        QUESTIONS + "refund money,docs/password.md\nold,docs/gone.md\n"
        "환불 refund,docs/delivery.md\n"
    )
    path.write_text(path.read_text().replace("min: 3", "min: 5"))
    jobs.apply(tmp_path, path)
    with pytest.raises(ValueError) as failure:
        jobs.run(tmp_path, "job")
    said = str(failure.value)
    assert "3 of 6 questions found their document in the first 1, at least 5" in said
    assert '"old" (docs/gone.md)' in said and '"refund money"' in said
    korean = i18n.translate_error(said, "ko")
    assert "6개 중 3개" in korean and "Search" not in korean
    assert rows(tmp_path) is None
    [run] = jobs.logs(tmp_path, "job")
    assert run["resume"]["available"], run["resume"]
    detail = jobs.logs(tmp_path, "job", run["run_id"])
    [result] = detail["steps"]["publish"]["checks"]
    assert (result["found"], result["total"], result["min"]) == (3, 6, 5)
    assert [r["question"] for r in result["failed"]][-2:] == ["old", "환불 refund"]
    assert result["failed"][-2] == dict(
        question="old",
        documents=["docs/gone.md"],
        instead=result["failed"][-2]["instead"],
        place=None,
        missing=True,
    )
    assert "results" not in result
    made = len(passages(calls))
    assert made == 3
    (tmp_path / "questions.csv").write_text(QUESTIONS * 1 + "refund,docs/refund.md\n")
    path.write_text(path.read_text().replace("min: 5", "min: 3"))
    jobs.apply(tmp_path, path)
    again = jobs.run(tmp_path, "job", resume=True)
    assert again["steps"]["publish"]["committed"] == 3
    assert len(passages(calls)) == made


def test_a_table_loaded_with_other_questions_is_not_resumed_over(tmp_path, calls):
    check = "{questions: questions.csv, min: 1}"
    second = (
        "  help.first:\n    from: vectors\n    mode: overwrite\n"
        f"    check:\n      search: {check}\n"
        "  help.second:\n    from: vectors\n    mode: overwrite\n"
    )
    path = project(tmp_path, "{questions: other.csv, min: 1}", second)
    (tmp_path / "other.csv").write_text("question,document\nx,docs/gone.md\n")
    jobs.apply(tmp_path, path)
    with pytest.raises(ValueError, match="Search check failed"):
        jobs.run(tmp_path, "job")
    assert len(rows(tmp_path, "help.first")) == 3
    assert jobs.logs(tmp_path, "job")[0]["resume"]["available"]
    # The list of the table which is not loaded was corrected.
    (tmp_path / "other.csv").write_text("question,document\nrefund,docs/refund.md\n")
    assert jobs.logs(tmp_path, "job")[0]["resume"]["available"]
    # As with another check, what was loaded with another list is another load.
    (tmp_path / "questions.csv").write_text(QUESTIONS + "a,docs/refund.md\n")
    assert jobs.logs(tmp_path, "job")[0]["resume"]["reason"] == "upstream_changed"


@pytest.mark.parametrize("mode", ["append", "overwrite", "create", "upsert"])
def test_every_mode_checks_the_table_as_it_would_be(tmp_path, calls, mode):
    keys = "    key: [piece_id]\n" if mode == "upsert" else ""
    serve = f"  help.documents:\n    from: vectors\n    mode: {mode}\n{keys}"
    path = project(tmp_path, serve=serve)
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    assert len(rows(tmp_path)) == 3
    if mode == "create":
        return
    # Only the new table would hold the new document.
    (tmp_path / "docs" / "new.md").write_text("warranty of one year")
    (tmp_path / "questions.csv").write_text(QUESTIONS + "warranty,docs/new.md\n")
    path.write_text(path.read_text().replace("min: 3", "min: 4"))
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    before = len(rows(tmp_path))
    (tmp_path / "questions.csv").write_text(QUESTIONS + "warranty,docs/gone.md\n")
    with pytest.raises(ValueError, match="3 of 4"):
        engine.execute(pipeline.read_pipeline(path), tmp_path)
    assert len(rows(tmp_path)) == before


def test_renamed_and_skipped_columns(tmp_path, calls):
    serve = (
        "  help.documents:\n    from: vectors\n    mode: overwrite\n"
        "    columns: {body: {from: text}}\n    skip: [char_start]\n"
    )
    path = project(tmp_path, serve=serve)
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    assert "body" in rows(tmp_path).column_names
    path.write_text(
        path.read_text().replace(
            "columns: {body: {from: text}}", "columns: {source: {from: path}}"
        ).replace("help.documents:", "help.renamed:")
    )
    with pytest.raises(ValueError, match="needs a path column"):
        engine.execute(pipeline.read_pipeline(path), tmp_path)


def test_a_path_named_by_the_table_step(tmp_path, calls):
    (tmp_path / "s.csv").write_text("file,body\ndocs/a.md,refund\n")
    (tmp_path / "questions.csv").write_text("question,document\nrefund,docs/a.md\n")
    path = tmp_path / "job.yaml"
    path.write_text(
        "collect: {s: s.csv}\ntransform: {v: {from: s, embed: body}}\n"
        "serve:\n  t.x:\n    from: v\n    mode: overwrite\n"
        "    columns: {path: {from: file}}\n"
        "    check: {search: {questions: questions.csv, min: 1}}\n"
    )
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    assert rows(tmp_path, "t.x")["path"].to_pylist() == ["docs/a.md"]


@pytest.mark.parametrize("disk", ["NFC", "NFD"])
def test_a_file_name_in_either_form(tmp_path, calls, monkeypatch, capsys, disk):
    typed = "NFD" if disk == "NFC" else "NFC"
    name = unicodedata.normalize(disk, "docs/환불_안내.md")
    check = "{questions: questions.csv, top: 1, min: 2}"
    path = project(tmp_path, check)
    (tmp_path / name).write_text("warranty of one year", encoding="utf-8")
    (tmp_path / "questions.csv").write_text(
        "question,document\n"
        f"warranty,{unicodedata.normalize(typed, 'docs/환불_안내.md')}\n"
        f"warranty,{name}\n"
        "password,docs/password.md\n",
        encoding="utf-8",
    )
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    cat = storage.catalog(tmp_path)
    assert name in rows(tmp_path)["path"].to_pylist()
    old = rows_snapshot(tmp_path)
    report = evaluation.evaluate(
        cat, "help.documents", tmp_path / "questions.csv", against=old
    )
    first = report["results"][0]
    assert first["place"] == 1 and not first["missing"]
    assert first["documents"] == [name]
    assert report["against"]["within"] == 2


def test_table_without_vectors(tmp_path, calls):
    path = tmp_path / "job.yaml"
    (tmp_path / "s.csv").write_text("path,body\na,b\n")
    (tmp_path / "questions.csv").write_text("question,document\nb,a\n")
    path.write_text(
        "collect: {s: s.csv}\nserve:\n  t.x:\n    from: s\n    mode: overwrite\n"
        "    check: {search: {questions: questions.csv, min: 1}}\n"
    )
    with pytest.raises(ValueError, match="needs a table with vectors"):
        jobs.apply(tmp_path, path)


def test_apply_and_verify_only_look_at_the_form(tmp_path, calls):
    path = project(tmp_path)
    (tmp_path / "questions.csv").write_text("question,document\nzzz,docs/gone.md\n" * 1)
    path.write_text(path.read_text().replace("min: 3", "min: 2"))
    with pytest.raises(ValueError, match="only 1. Lower min"):
        jobs.apply(tmp_path, path)
    path.write_text(path.read_text().replace("min: 2", "min: 1"))
    jobs.apply(tmp_path, path)
    calls.clear()
    report = preview.run(tmp_path, "job", None)
    assert report["ok"], report["errors"]
    [result] = report["targets"]["help.documents"]["checks"]
    assert result["ok"] and result["later"] and "found" not in result
    assert not calls
    (tmp_path / "questions.csv").unlink()
    report = preview.run(tmp_path, "job", None)
    assert not report["ok"]
    assert "Cannot read the questions file" in report["errors"][0]


@pytest.mark.parametrize(
    "rule,said",
    [
        ("questions.csv", "needs questions"),
        ("{questions: q.csv}", "needs questions"),
        ("{min: 1}", "needs questions"),
        ("{questions: q.csv, min: 1, tpo: 3}", "needs questions"),
        ("{questions: '', min: 1}", "Name the CSV file"),
        ("{questions: q.csv, min: -1}", "min of the search rule"),
        ("{questions: q.csv, min: 1.5}", "min of the search rule"),
        ("{questions: q.csv, min: true}", "min of the search rule"),
        ("{questions: q.csv, min: 1, top: 0}", "top of the search rule"),
    ],
)
def test_the_form_of_the_rule(tmp_path, rule, said):
    path = project(tmp_path, rule)
    with pytest.raises(ValueError, match=said) as failure:
        pipeline.read_pipeline(path)
    assert "serve.help.documents" in str(failure.value)
    korean = i18n.translate_error(str(failure.value), "ko")
    assert "search" in korean and re.search("[가-힣]", korean)


def test_the_editor_keeps_the_rule(tmp_path):
    path = project(tmp_path)
    steps = pipeline.compile_graph(pipeline.parse(path.read_text()), editor=True)[
        "steps"
    ]
    saved = server.render(path.read_text(), json.loads(json.dumps(steps)))
    assert (
        pipeline.parse(saved)["serve"]["help.documents"]["check"]["search"]
        == {"questions": "questions.csv", "top": 1, "min": 3}
    )
    steps["pieces"]["split"] = 400
    saved = server.render(path.read_text(), json.loads(json.dumps(steps)))
    assert "search: {questions: questions.csv, top: 1, min: 3}" in saved


def run_cli(monkeypatch, capsys, root, *args):
    monkeypatch.setattr(sys, "argv", ["icebrewer", "--root", str(root), *args])
    cli.main()
    return capsys.readouterr().out


def test_command(tmp_path, calls, monkeypatch, capsys):
    path = project(tmp_path, check=None)
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    old = str(rows_snapshot(tmp_path))
    (tmp_path / "docs" / "new.md").write_text("warranty of one year")
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    questions = tmp_path / "questions.csv"
    questions.write_text(QUESTIONS + "warranty,docs/new.md\nhm,docs/gone.md\n")
    args = ["eval", "help.documents", str(questions), "--top", "1"]
    out = run_cli(monkeypatch, capsys, tmp_path, *args)
    assert "In first place: 4 of 5" in out and "In the first 1: 4 of 5" in out
    assert "no document of this name" in " ".join(out.split())
    out = run_cli(monkeypatch, capsys, tmp_path, *args, "--against", old)
    assert "3 before, 4 now" in out and "not in the table → place 1" in out
    out = run_cli(monkeypatch, capsys, tmp_path, *args, "--snapshot", old, "--json")
    report = json.loads(out)
    assert report["snapshot"] == old and report["first"] == 3
    out = run_cli(monkeypatch, capsys, tmp_path, *args, "--lang", "ko")
    assert "5개 중 4개" in out and "그" not in out
    # Every question stands in the order which search gives.
    for result in report["results"]:
        found = retrieval.search(
            storage.catalog(tmp_path), "help.documents", result["question"], 1, old
        )
        assert result["found"] == [r["path"] for r in found]
    for bad, said in (
        (["--snapshot", "1"], "Unknown snapshot: 1"),
        (["--against", "x"], "Unknown snapshot: x"),
        (["--top", "0"], "Expected a positive --top"),
    ):
        with pytest.raises(SystemExit):
            run_cli(monkeypatch, capsys, tmp_path, *args, *bad)
        assert said in capsys.readouterr().err


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_editor_tries_the_list(tmp_path, calls, lang):
    path = project(tmp_path, check=None)
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    lines = "".join(f"nothing {i},docs/gone.md\n" for i in range(150))
    (tmp_path / "questions.csv").write_text(QUESTIONS + lines)
    body = dict(table="help.documents", questions="questions.csv", top=1)
    answer = server.request(path, "eval", body)
    assert (answer["total"], answer["found"], answer["top"]) == (153, 3, 1)
    assert len(answer["failed"]) == 100
    assert set(answer["failed"][0]) == {
        "question",
        "documents",
        "instead",
        "place",
        "missing",
    }
    assert server.request(path, "eval", dict(body, top=None))["top"] == 3
    for change, said in (
        (dict(questions="no.csv"), "Cannot read the questions file"),
        (dict(questions=""), "Name the CSV file"),
        (dict(top=0), "top of the search rule"),
        (dict(table="help.none"), "Table does not exist"),
    ):
        with pytest.raises(Exception, match=said) as failure:
            server.request(path, "eval", dict(body, **change))
        translated = i18n.translate_error(str(failure.value), lang)
        assert bool(re.search("[가-힣]", translated)) == (lang == "ko")


def rows_snapshot(root):
    table = storage.catalog(root).load_table("help.documents")
    return table.metadata.current_snapshot_id


def test_empty_table_and_nulls(tmp_path, calls, monkeypatch, capsys):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("d")
    empty = table_of([])
    cat.create_table("d.empty", empty.schema)
    row = dict(text="refund", path=None, position=None, piece_id=None)
    data = table_of([dict(row, vector=fake_vector("refund"))])
    cat.create_table("d.one", data.schema).append(data)
    plain = pa.table({"a": [1]})
    cat.create_table("d.plain", plain.schema).append(plain)
    questions = tmp_path / "q.csv"
    questions.write_text("question,document\nrefund,a.md\n")
    for table in ("d.empty", "d.one"):
        report = evaluation.evaluate(cat, table, questions)
        assert report["within"] == 0 and report["results"][0]["missing"]
    run_cli(monkeypatch, capsys, tmp_path, "eval", "d.one", str(questions))
    with pytest.raises(ValueError, match="d.plain has no vectors"):
        evaluation.evaluate(cat, "d.plain", questions)
    questions.write_text("question,document\n" + "x" * 600 + ",a.md\n")
    with pytest.raises(ValueError, match="question in row 2 .* longer than 512"):
        evaluation.evaluate(cat, "d.one", questions)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_editor_saves_a_job_with_the_rule(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    (tmp_path / "orders.csv").write_text(
        "id,path,vector,vector_column\n1,a,x,id\n"
    )
    (tmp_path / "questions.csv").write_text("question,document\nq,a\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\nserve:\n  qa.out:\n    from: orders\n"
        "    mode: overwrite\n"
        "    check:\n      search: {questions: questions.csv, top: 2, min: 1}\n"
    )
    from editor_core import saved
    from playwright.sync_api import expect

    with editor(tmp_path, browser, lang) as page:
        errors = []
        page.on("pageerror", lambda error: errors.append(error))
        page.locator(".n[data-k^=verify]").click()
        page.click('[data-b="cfg"]')
        page.locator(".checks").wait_for()
        assert t["checksNone"] not in page.inner_text(".checks")
        assert page.locator("#save").is_disabled()
        page.click('[data-f="checks:add"]')
        page.click('[data-f="checks:kind:min_rows"]')
        page.locator('[data-f="checks:min"]').fill("1")
        assert sent(page)["min_rows"] == 1
        page.keyboard.press("ControlOrMeta+s")
        saved(page)
        expect(page.locator("#save")).to_be_disabled()
        assert not errors
    written = pipeline.parse((tmp_path / "orders.yaml").read_text())
    check = written["serve"]["qa.out"]["check"]
    assert check["min_rows"] == 1
    assert check["search"] == {"questions": "questions.csv", "top": 2, "min": 1}


def test_a_memory_limit_in_a_parallel_check_is_tried_again_alone(
    tmp_path, calls, monkeypatch
):
    serve = "".join(
        f"  help.{name}:\n    from: vectors\n    mode: overwrite\n"
        "    check: {search: {questions: questions.csv, min: 1}}\n"
        for name in ("first", "second")
    )
    path = project(tmp_path, None, serve)
    real = evaluation.measure

    def short_beside_others(*args):
        if memory.speculative():
            raise memory.LimitExceeded("Stopped to stay within the memory limit")
        return real(*args)

    monkeypatch.setattr(evaluation, "measure", short_beside_others)
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "job", parallel=4)
    assert len(rows(tmp_path, "help.first")) == 3
    assert len(rows(tmp_path, "help.second")) == 3
    [run] = jobs.logs(tmp_path, "job")
    steps = jobs.logs(tmp_path, "job", run["run_id"])["steps"]
    assert not [s for s in steps.values() if s.get("error")], steps

    # Short of memory even alone: it is the check which failed.
    def short(*args):
        raise memory.LimitExceeded("Stopped to stay within the memory limit")

    monkeypatch.setattr(evaluation, "measure", short)
    with pytest.raises(ValueError, match="memory limit"):
        jobs.run(tmp_path, "job")
    run = jobs.logs(tmp_path, "job")[0]
    steps = jobs.logs(tmp_path, "job", run["run_id"])["steps"]
    failed = {name for name, step in steps.items() if step.get("error")}
    assert failed == {"verify", "verify_2"}, steps


def test_a_path_column_of_numbers(tmp_path, calls):
    (tmp_path / "s.csv").write_text("path,body\n1,refund\n2,delivery\n")
    (tmp_path / "questions.csv").write_text("question,document\nrefund,1\n")
    path = tmp_path / "job.yaml"
    path.write_text(
        "collect: {s: s.csv}\ntransform: {v: {from: s, embed: body}}\n"
        "serve:\n  t.x:\n    from: v\n    mode: overwrite\n"
        "    check: {search: {questions: questions.csv, top: 1, min: 1}}\n"
    )
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    assert len(rows(tmp_path, "t.x")) == 2


def test_further_columns_of_the_list_are_not_looked_at(tmp_path):
    path = tmp_path / "q.csv"
    # Excel writes the commas of columns which once held something.
    path.write_text("question,document,,\nrefund,a.md,,\n,,,\n")
    [item] = evaluation.read_questions(path)
    assert item == dict(question="refund", documents=["a.md"], row=2)
    path.write_text("asked,question,document\n0000-01-01,refund,a.md\n")
    assert evaluation.read_questions(path)[0]["question"] == "refund"


def test_a_column_which_another_engine_renamed(tmp_path, calls):
    engine.execute(pipeline.read_pipeline(project(tmp_path)), tmp_path)
    cat = storage.catalog(tmp_path)
    [before] = retrieval.search(cat, "help.documents", "refund", 1)
    with cat.load_table("help.documents").update_schema() as schema:
        schema.rename_column("text", "body")
        schema.rename_column("path", "file")
    assert retrieval.search(cat, "help.documents", "refund", 1) == [before]
    report = evaluation.evaluate(cat, "help.documents", tmp_path / "questions.csv")
    assert report["within"] == 3
    # A job which writes the new names loads, removes and checks the table.
    (tmp_path / "docs" / "password.md").unlink()
    (tmp_path / "questions.csv").write_text("question,document\nrefund,docs/refund.md\n")
    serve = (
        "  help.documents:\n    from: vectors\n    mode: upsert\n"
        "    key: [document_id, piece_id]\n    replace_by: document_id\n"
        "    remove_missing: 50%\n    columns: {body: {from: text}, file: {from: path}}\n"
    )
    path = project(tmp_path, check=None, serve=serve)
    (tmp_path / "docs" / "password.md").unlink()
    made = len(passages(calls))
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    assert len(passages(calls)) == made
    assert len(rows(tmp_path)) == 2
    found = retrieval.search(cat, "help.documents", "refund", 1)
    assert found == [dict(before, distance=found[0]["distance"])]
    # The check reads the text under its new name too.
    with cat.load_table("help.documents").update_schema() as schema:
        schema.rename_column("file", "path")
    checked = "{questions: questions.csv, top: 1, min: 1}"
    path = project(tmp_path, checked, serve.replace(", file: {from: path}", ""))
    (tmp_path / "docs" / "password.md").unlink()
    (tmp_path / "questions.csv").write_text("question,document\nrefund,docs/refund.md\n")
    engine.execute(pipeline.read_pipeline(path), tmp_path)


def test_a_list_of_questions_whose_name_is_decomposed_on_disk(tmp_path, calls):
    name = unicodedata.normalize("NFD", "질문.csv")
    path = project(tmp_path, "{questions: 질문.csv, min: 3}")
    (tmp_path / "questions.csv").rename(tmp_path / name)
    engine.execute(pipeline.read_pipeline(path), tmp_path)
    assert len(rows(tmp_path)) == 3
    assert evaluation.listed(tmp_path, "질문.csv").is_file()
