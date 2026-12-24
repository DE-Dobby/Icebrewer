"""Search by vectors and words, compared with a slow version in plain Python."""

import json
import math
import random
import unicodedata

import pyarrow as pa
import pytest

from icebrewer import cli, i18n, storage, vectors
from icebrewer import retrieval as S


JOINED = ("HANGUL", "CJK", "HIRAGANA", "KATAKANA", "THAI", "LAO", "KHMER", "MYANMAR")
WORDS = (
    "S3 s3 PDF pdf Delivery delivery time TIME a1 a_1 _ 12 3.5 straße STRASSE İz "
    "café cafe\u0301 ＩＣＥ ﬁle the there 환불 환불은 반품 책 ㅋㅋㅋ 배송이 S3에 "
    "PDF를 東京都 データ ก่อน กินข้าว ? ! - . , / ' 😀 \n \t %"
).split(" ")


def made(random_, most=12):
    parts = random_.choices(WORDS, k=random_.randrange(most))
    return "".join(p + random_.choice(["", " ", " ", "  "]) for p in parts)


def runs(text):
    """(joined, characters) for each word or run of a joined script."""
    out, last = [], None
    for char in unicodedata.normalize("NFKC", text).casefold():
        kind = None
        if char == "_" or unicodedata.category(char)[0] in "LMN":
            kind = unicodedata.name(char, "").startswith(JOINED)
        if kind is not None and kind == last:
            out[-1][1] += char
        elif kind is not None:
            out.append([kind, char])
        last = kind
    return out


def slow(rows, vector, question, limit):
    n = len(rows)
    texts = [unicodedata.normalize("NFKC", r["text"]).casefold() for r in rows]
    mean = sum(map(len, texts)) / n
    asked = []
    for joined, run in runs(question):
        asked += (
            [(joined, run[i : i + 2]) for i in range(max(1, len(run) - 1))]
            if joined
            else [(joined, run)]
        )
    words = [0.0] * n
    for joined, term in dict.fromkeys(asked):
        times = [
            t.count(term) if joined else runs(t).count([False, term]) for t in texts
        ]
        held = sum(x > 0 for x in times)
        idf = math.log(1 + (n - held + 0.5) / (held + 0.5))
        for i, x in enumerate(times):
            if x:
                long = 1.2 * (0.25 + 0.75 * len(texts[i]) / mean)
                words[i] += idf * x * 2.2 / (x + long)

    def near(i):
        a, b = rows[i]["vector"], vector
        size = math.sqrt(math.fsum(x * x for x in a) * math.fsum(y * y for y in b))
        if not size:
            return math.inf  # No direction: after every row which has one.
        return round(1 - math.fsum(x * y for x, y in zip(a, b)) / size, 12)

    def fixed(i):
        r = rows[i]
        return (
            r["path"] is None,
            r["path"] or "",
            r["position"],
            r["piece_id"],
            r["text"],
        )

    distance = [near(i) for i in range(n)]
    score = [0.0] * n
    for place, i in enumerate(
        sorted(range(n), key=lambda i: (distance[i], fixed(i))), 1
    ):
        score[i] = 1 / (60 + place)
    by_word = sorted(
        (i for i in range(n) if words[i] > 0),
        key=lambda i: (-words[i], distance[i], fixed(i)),
    )
    for place, i in enumerate(by_word, 1):
        score[i] += 1 / (60 + place)
    best = sorted(range(n), key=lambda i: (-score[i], distance[i], fixed(i)))[:limit]
    by_meaning = sorted(range(n), key=lambda i: (distance[i], fixed(i)))
    return best, [
        {
            "meaning": by_meaning.index(i) + 1,
            "words": by_word.index(i) + 1 if i in by_word else None,
        }
        for i in best
    ]


def padded(values):
    return [float(x) for x in values] + [0.0] * (vectors.E5.dimension - len(values))


def table(rows):
    columns = {name: [r[name] for r in rows] for name in rows[0]}
    columns["vector"] = pa.array(columns["vector"], vectors.TYPE)
    columns["vector_column"] = ["text"] * len(rows)
    for name, value in vectors.E5.meta.items():
        columns[name] = [value] * len(rows)
    return pa.table(columns)


def row(random_, few):
    text, vector = random_.choice(few)
    return dict(
        text=text,
        vector=vector,
        path=random_.choice(["a.md", "b.md", "A.md", "가.md", None]),
        position=random_.randrange(3),
        piece_id=random_.choice("xy"),
    )


@pytest.mark.parametrize("cases,size", [(400, 30), (2, 2500)])
def test_ranked_as_the_slow_version(cases, size):
    random_ = random.Random(20261224)
    for case in range(cases):
        # Few different texts and vectors, so that many rows score the same.
        few = [
            (made(random_), padded([random_.randrange(-2, 3) for _ in range(3)]))
            for _ in range(random_.randrange(1, 12))
        ]
        n = random_.randrange(1, size) if size < 100 else size
        rows = [row(random_, few) for _ in range(n)]
        asked = [made(random_, 6) for _ in range(3)]
        near = [padded([random_.randrange(-2, 3) for _ in range(3)]) for _ in asked]
        limit = random_.choice([1, 5, len(rows) + 3])
        found = S._order(table(rows), near, asked, limit)
        for question, vector, (got, _, places) in zip(asked, near, found):
            expected, stood = slow(rows, vector, question, limit)
            assert places == stood, (case, question)
            # Rows which are alike in everything may change places.
            assert [rows[i] for i in got] == [rows[i] for i in expected], (
                case,
                question,
            )


@pytest.mark.parametrize(
    "question,text",
    [
        ("S3", "파일은 S3에 둬요"),
        ("pdf", "PDF를 읽어요"),
        ("환불은 언제?", "환불 규칙"),
        ("책", "책을 읽어요"),
        ("ＩＣＥＢＥＲＧ", "Iceberg tables"),
        ("strasse", "Straße"),
        ("s3_bucket", "set s3_bucket here"),
        ("東京", "京都と東京都"),
    ],
)
def test_words_which_are_found(question, text):
    [found] = S._word_scores(pa.array([text, "nothing"]), [S.terms(question)])
    assert found[0] > 0 and not found[1]


@pytest.mark.parametrize("question", ["S", "ice", "bucket", "???", ""])
def test_a_part_of_a_word_is_not_a_word(question):
    text = pa.array(["S3 Iceberg s3_bucket?"])
    [found] = S._word_scores(text, [S.terms(question)])
    assert not found[0]


def test_each_word_counts_once():
    assert S.terms("환불 환불 The the ㅋㅋㅋ") == S.terms("환불 the ㅋㅋ")


def test_rows_of_two_embedded_columns():
    rows = [dict(text="apple", vector=padded([1])), dict(text=None, vector=padded([1]))]
    data = table(rows).append_column("body", pa.array([None, "banana"]))
    data = data.set_column(
        data.schema.get_field_index("vector_column"),
        "vector_column",
        pa.array(["text", "body"]),
    )
    assert S.ranked(data, [padded([1])], ["banana"], 2) == [[1, 0]]


def test_a_row_without_text(cat, capsys):
    data = table([dict(text=None, vector=padded([1, 0]))])
    data = data.set_column(0, "text", pa.array([None], pa.string()))
    cat.create_table("d.null", schema=data.schema).append(data)
    [hit] = S.search(cat, "d.null", "환불")
    assert hit["text"] is None and str(hit["distance"]) == "0.0"
    i18n.display([hit], "search", "en")
    assert capsys.readouterr().out == "1. — · meaning #1\n"


def test_empty_table_and_other_tables():
    empty = table([dict(text="a", vector=padded([1]))]).slice(0, 0)
    assert S.ranked(empty, [padded([1])], ["a"], 5) == [[]]
    with pytest.raises(ValueError, match="Expected a vector table"):
        S.ranked(pa.table({"text": ["a"]}), [padded([1])], ["a"], 5)


@pytest.fixture
def cat(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "encoded", lambda qs, model: [padded([1, 0]) for _ in qs])
    cat = storage.catalog(tmp_path)
    cat.create_namespace("d")
    data = table(
        [
            dict(
                text="환불은 14일 안에 신청해요. " * 6,
                vector=padded([0, 1]),
                path="help/refund.md",
                heading="Refunds > 환불",
                page=3,
            ),
            dict(
                text="Delivery takes a week.\x1b[2J",
                vector=padded([1, 0]),
                path="help/ship.md",
                heading=None,
                page=None,
            ),
        ]
    )
    cat.create_table("d.v", schema=data.schema).append(data)
    return cat


def test_search_answers(cat):
    first, second = S.search(cat, "d.v", "환불")
    assert first["path"] == "help/refund.md"
    assert (first["heading"], first["page"]) == ("Refunds > 환불", 3)
    named = ["distance", "text", "path", "piece_id", "heading", "page", "places"]
    assert list(first) == named
    assert first["places"] == {"meaning": 2, "words": 1}
    assert second["places"] == {"meaning": 1, "words": None}
    assert first["distance"] == 1 and second["distance"] == 0
    # A question without a word is still answered by the vectors.
    assert S.search(cat, "d.v", "???", 1)[0]["path"] == "help/ship.md"


def test_search_an_older_snapshot(cat):
    target = cat.load_table("d.v")
    before = target.metadata.current_snapshot_id
    target.delete("path = 'help/refund.md'")
    assert len(S.search(cat, "d.v", "환불")) == 1
    assert len(S.search(cat, "d.v", "환불", snapshot=str(before))) == 2
    for unknown in ("12", "nine", -1):
        with pytest.raises(ValueError, match=f"Unknown snapshot: {unknown}"):
            S.search(cat, "d.v", "환불", snapshot=unknown)


@pytest.mark.parametrize("lang,page", [("en", "p. 3"), ("ko", "3쪽")])
def test_search_for_people(cat, tmp_path, monkeypatch, capsys, lang, page):
    command = ["icebrewer", "--root", str(tmp_path), "search", "d.v", "환불"]
    monkeypatch.setattr("sys.argv", [*command, "--lang", lang])
    cli.main()
    out = capsys.readouterr().out
    first, second = (
        ("meaning #2 · words #1", "meaning #1")
        if lang == "en"
        else ("뜻 2위 · 낱말 1위", "뜻 1위")
    )
    named = f"1. help/refund.md · Refunds > 환불 · {page} · {first}\n   환불은"
    assert out.startswith(named)
    assert f"\n\n2. help/ship.md · {second}\n   Delivery takes a week. [2J\n" in out
    assert "\x1b" not in out
    for line in out.splitlines():
        assert (
            sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in line) <= 80
        )


def test_search_for_a_program(cat, tmp_path, monkeypatch, capsys):
    before = cat.load_table("d.v").metadata.current_snapshot_id
    command = ["icebrewer", "--root", str(tmp_path), "search", "d.v", "환불"]
    command += ["--snapshot", str(before), "--limit", "1", "--json"]
    monkeypatch.setattr("sys.argv", command)
    cli.main()
    [hit] = json.loads(capsys.readouterr().out)
    assert hit["path"] == "help/refund.md" and hit["page"] == 3
    assert hit["places"] == {"meaning": 2, "words": 1}


@pytest.mark.parametrize("command", [["search", "a.b", "x"], ["eval", "a.b", "q.csv"]])
def test_a_folder_without_a_catalog_is_left_alone(
    tmp_path, capsys, monkeypatch, command
):
    monkeypatch.setattr("sys.argv", ["icebrewer", "--root", str(tmp_path), *command])
    with pytest.raises(SystemExit):
        cli.main()
    assert "No Icebrewer catalog" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())
