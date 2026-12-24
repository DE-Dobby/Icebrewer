"""The screens for searching documents: the keys they write and the marked words."""

import random
import unicodedata

from test_editor_menus import browser, editor  # noqa: F401 - shared fixture

from icebrewer import retrieval

JOB = """collect:
  docs: docs/*.md
transform:
  pieces: {from: docs, split: 500}
  vectors: {from: pieces, embed: text}
serve:
  help.documents:
    from: vectors
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    check: {not_null: [text]}
"""
# Text whose case search folds the same way as the page does.
POOLS = [
    "환불은수수료", "漢字仮名々〆𠮷", "データひらがなー", "ภาษาไทยนี้", "नमस्ते", "မြန်မာ",
    "ខ្មែរ", "abXY_09", "éüİ", "ａＢ１㎏½", "مرحبا", "🙂👍🏽",
]  # fmt: skip
GLUE = [" ", " ", ", ", "", "", "에", ".", "-", "\n"]
# Here the search folds more than the page: less may be marked, never more.
FOLDED = ["ß", "ς", "Σ", "ﬁ", "ss", "fi", "Straße", "STRASSE", "οδός"]


def slow_marks(segments, question):
    """Which characters a word of the question covers, the plain way.

    A character is one with what the browser shows as one with it.
    """
    low, owner = "", []
    for i, segment in enumerate(segments):
        low += retrieval.normalize(segment)
        owner += [i] * len(retrieval.normalize(segment))

    def goes_on(char):
        return (
            bool(char)
            and (char == "_" or unicodedata.category(char)[0] in "LMN")
            and not any(a <= ord(char) <= b for a, b in retrieval.JOINED)
        )

    covered = set()
    for whole, word in retrieval.terms(question):
        for at in range(len(low) - len(word) + 1):
            if low[at : at + len(word)] != word:
                continue
            before, after = low[max(at - 1, 0) : at], low[at + len(word) :][:1]
            if not (whole and (goes_on(before) or goes_on(after))):
                covered.update(owner[at : at + len(word)])
    return [i in covered for i, segment in enumerate(segments) for _ in segment]


def test_marked_words(tmp_path, browser):  # noqa: F811
    random.seed(7)

    def word(pools):
        pool = random.choice(pools)
        if pool in FOLDED:
            return pool
        return "".join(random.choice(pool) for _ in range(random.randint(1, 4)))

    cases = []
    for pools in [POOLS] * 600 + [POOLS[:1] + FOLDED] * 100:
        words = [word(pools) for _ in range(5)]
        text = "".join(
            random.choice(words) + random.choice(GLUE)
            for _ in range(random.randint(0, 9))
        )
        question = " ".join(random.sample(words, random.randint(1, 3))) + "?"
        terms = [[w, whole] for whole, w in retrieval.terms(question)]
        cases.append([text, question, terms])
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    with editor(tmp_path, browser, "ko") as page:
        found = page.evaluate(
            """cases=>cases.map(([text,question,words])=>{
              const box=document.createElement("div");
              box.innerHTML=marked(text,words);
              return [box.textContent,
                [...box.childNodes].flatMap(n=>Array.from(n.textContent,()=>n.nodeName==="MARK")),
                Array.from(new Intl.Segmenter().segment(text),s=>s.segment)];
            })""",
            cases,
        )
    for (text, question, _), (shown, marks, segments) in zip(cases, found):
        assert shown == text
        want = slow_marks(segments, question)
        if all(retrieval.normalize(c) == unicodedata.normalize("NFKC", c).lower() for c in text):
            assert marks == want, (text, question)
        else:
            assert all(w for m, w in zip(marks, want) if m), (text, question)


def test_the_page_and_search_name_the_same_scripts(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    with editor(tmp_path, browser, "ko") as page:
        assert page.evaluate("()=>JOINED") == [list(r) for r in retrieval.JOINED]


def test_a_search_answers_with_its_words(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    stand_in = (
        "from icebrewer import retrieval\n"
        "retrieval.search=lambda *args: [{'distance': 0.1, 'path': 'a.md',"
        " 'piece_id': '1', 'text': 'データ を refund', 'heading': 'A > B', 'page': 3}]"
    )
    with editor(tmp_path, browser, "ko", stand_in) as page:
        page.evaluate("selectStep(Object.keys(N).find(k=>N[k].t==='load'))")
        page.click('#ins [data-b="search"]')
        page.fill("#searchForm input", "データ Refund")
        page.click("#searchForm button")
        page.locator("#hits .hit").wait_for()
        assert page.locator("#hits mark").all_inner_texts() == ["データ", "refund"]
        assert page.inner_text("#hits small") == "a.md › A › B › 3쪽"


def test_an_emptied_limit_stays_unfinished(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        page.evaluate("()=>{N['publish'].removeMissing=true;selectStep('publish',true)}")
        limit = page.locator("[data-limit]")
        assert limit.input_value() == "100"
        saved = "()=>serialize().publish.remove_missing"
        assert page.evaluate(saved) is True
        for text, fine in [("", False), ("101", False), ("x", False), ("0", True), ("100", True), ("20", True)]:
            limit.fill(text)
            assert page.evaluate("()=>!invalidDraft(N.publish)") is fine, text
            assert page.evaluate(saved) == text + "%"


def test_new_keys_survive_the_editor(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        plain = page.evaluate("()=>JSON.stringify(serialize())")
        for key in ("cite", "remove_missing", "search"):
            assert f'"{key}"' not in plain
        for cite, missing, search in [
            (True, "20%", {"questions": "q.csv", "top": 3, "min": 2}),
            (False, True, {"questions": "q.csv", "top": 1, "min": 0}),
        ]:
            assert page.evaluate(
                """([cite,missing,search])=>{
                  const job=JSON.parse(JSON.stringify(serialize()));
                  const by=type=>Object.values(job).find(s=>s.type===type);
                  by("split").cite=cite;
                  by("load").remove_missing=missing;
                  by("check").search=search;
                  for(const key of Object.keys(N))delete N[key];
                  E.length=0;
                  openGraph(job);
                  const out=Object.values(serialize()), of=type=>out.find(s=>s.type===type);
                  return [of("split").cite,of("load").remove_missing,of("check").search];
                }""",
                [cite, missing, search],
            ) == [cite, missing, search]


def test_no_minimum_no_verdict_and_rows_without_documents(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    with editor(tmp_path, browser, "ko") as page:
        score = """min=>{const box=checksSearchResult({total:20,found:3,failed:[]},{min},"t")[0];
          return [box.textContent[0],box.className]}"""
        assert page.evaluate(score, "") == ["t", "checksScore"]
        assert page.evaluate(score, 3) == ["✓", "checksScore pass"]
        assert page.evaluate(score, 4) == ["✕", "checksScore fail"]
        for split, word in [(True, "문서 12개"), (False, "행 12개")]:
            page.evaluate(
                """split=>{
                  if(!split){N.pieces.t="filt";N.pieces.c=[["", "1=1"]]}
                  N.publish.removeMissing="20%";
                  N.publish.record={missing:{total:12,count:3,limit:"20%",names:["a"]}};
                  selectStep("publish",true)}""",
                split,
            )
            assert word in page.inner_text("#tsLoad .tsBad")
