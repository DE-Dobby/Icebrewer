"""The screens for searching documents: the keys they write and the marked words."""

import json
import random
import shutil
import unicodedata

import pytest
from editor_core import frames, steps
from editor_panels import Drafts, open_load, open_search
from test_editor_menus import browser, editor  # noqa: F401 - shared fixture

from icebrewer import i18n, retrieval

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


# Asks each question through the search form and reads the piece which comes
# back: its text, which characters are marked, and where characters begin.
SEARCH_EACH = """async questions=>{
  const form=document.querySelector("#searchForm"), hits=document.querySelector("#hits");
  const found=[];
  for(const [i,question] of questions.entries()){
    form.querySelector("input").value=question;
    const shown=new Promise(done=>{
      const watch=new MutationObserver(()=>{
        if(hits.querySelector("small")?.textContent!==`case${i}.md`)return;
        watch.disconnect();
        done(hits.querySelector(".hitText"));
      });
      watch.observe(hits,{childList:true,subtree:true});
    });
    form.requestSubmit();
    const box=await shown, text=box.textContent;
    found.push([text,
      [...box.childNodes].flatMap(n=>Array.from(n.textContent,()=>n.nodeName==="MARK")),
      Array.from(new Intl.Segmenter().segment(text),s=>s.segment)]);
  }
  return found;
}"""


def answer_searches(page, replies):
    """The nth search finds one piece with the nth text and counted words."""
    asked = iter(enumerate(replies))

    def reply(route):
        i, (text, words) = next(asked)
        hit = {"distance": 0.1, "path": f"case{i}.md", "piece_id": "1", "text": text}
        route.fulfill(json={"hits": [hit], "words": words})

    page.route("**/search", reply)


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
        answer_searches(page, [(text, words) for text, _, words in cases])
        open_search(page)
        found = page.evaluate(SEARCH_EACH, [question for _, question, _ in cases])
    for (text, question, _), (shown, marks, segments) in zip(cases, found):
        assert shown == text
        want = slow_marks(segments, question)
        if all(retrieval.normalize(c) == unicodedata.normalize("NFKC", c).lower() for c in text):
            assert marks == want, (text, question)
        else:
            assert all(w for m, w in zip(marks, want) if m), (text, question)


def test_the_page_and_search_name_the_same_scripts(tmp_path, browser):  # noqa: F811
    """A whole word is not marked inside a longer one, except where the script
    before it is one which search takes apart. Every letter, mark and digit
    which normalization leaves alone is put before a word; of the large
    scripts taken apart, the ends and every 16th."""

    def joined(cp):
        return any(a <= cp <= b for a, b in retrieval.JOINED)

    def sampled(cp):
        return any(
            a <= cp <= b and (cp - a < 16 or b - cp < 16 or cp % 16 == 0)
            for a, b in retrieval.JOINED
        )

    letters = [
        chr(cp)
        for cp in range(0x40000)
        if unicodedata.category(chr(cp))[0] in "LMN"
        and retrieval.normalize(chr(cp)) == chr(cp)
        and (not joined(cp) or sampled(cp))
    ]
    text = " ".join(c + "qq" for c in letters)
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    with editor(tmp_path, browser, "ko") as page:
        answer_searches(page, [(text, [["qq", True]])])
        open_search(page)
        page.fill("#searchForm input", "qq")
        page.click("#searchForm button")
        page.locator("#hits mark").first.wait_for()
        # For each word, whether its last character is marked.
        marked = page.locator("#hits .hitText").evaluate(
            """box=>{
              const flags=[...box.childNodes].flatMap(n=>
                Array(n.textContent.length).fill(n.nodeName==="MARK"));
              let at=-1;
              return box.textContent.split(" ").map(word=>{
                at+=word.length+1;
                return flags[at-1];
              });
            }"""
        )
    wrong = [
        f"U+{ord(c):04X} {'marked' if mark else 'not marked'}"
        for c, mark in zip(letters, marked)
        if mark != joined(ord(c))
    ]
    assert len(marked) == len(letters) and not wrong, wrong[:20]


def test_a_search_answers_with_its_words(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    stand_in = (
        "from icebrewer import retrieval\n"
        "retrieval.search=lambda *args: [{'distance': 0.1, 'path': 'a.md',"
        " 'piece_id': '1', 'text': 'データ を refund', 'heading': 'A > B', 'page': 3}]"
    )
    with editor(tmp_path, browser, "ko", stand_in) as page:
        open_search(page)
        page.fill("#searchForm input", "データ Refund")
        page.click("#searchForm button")
        page.locator("#hits .hit").wait_for()
        assert page.locator("#hits mark").all_inner_texts() == ["データ", "refund"]
        assert page.inner_text("#hits small") == "a.md › A › B › 3쪽"


@pytest.mark.usefixtures("local_tokenizer")
def test_an_emptied_limit_stays_unfinished(tmp_path, browser):  # noqa: F811
    path = tmp_path / "orders.yaml"
    path.write_text(JOB + "    remove_missing: true\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n\ntext.", encoding="utf-8")
    bad = i18n.strings("en")["tbGoneBadLimit"]
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        sent = []
        page.on("request", lambda r: r.url.endswith("/save") and sent.append(r))
        open_load(page)
        limit = page.locator("[data-limit]")
        assert limit.input_value() == "100"
        # Written by hand, true has no share: it stays true.
        assert steps(page)["publish"]["remove_missing"] is True
        for text, fine in [("", False), ("101", False), ("x", False), ("0", True), ("100", True), ("20", True)]:
            limit.fill(text)
            assert drafts.step("publish")["remove_missing"] == text + "%"
            assert (limit.get_attribute("aria-invalid") is None) is fine, text
            before = len(sent)
            if fine:
                with page.expect_response("**/save") as answered:
                    page.click("#save")
                assert not answered.value.json().get("error"), answered.value.json()
                page.locator("#save:disabled").wait_for()
                assert f"remove_missing: {text}%" in path.read_text(encoding="utf-8")
            else:
                page.click("#save")
                page.locator("#alert").filter(has_text=bad).wait_for()
                assert len(sent) == before, text


def test_new_keys_survive_the_editor(tmp_path, browser):  # noqa: F811
    path = tmp_path / "orders.yaml"
    path.write_text(JOB, encoding="utf-8")
    (tmp_path / "q.csv").write_text("question,document\n", encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        plain = json.dumps(steps(page))
        for key in ("cite", "remove_missing", "search"):
            assert f'"{key}"' not in plain
        for cite, missing, search in [
            (True, "20%", {"questions": "q.csv", "top": 3, "min": 2}),
            (False, True, {"questions": "q.csv", "top": 1, "min": 0}),
        ]:
            written = (
                JOB.replace("split: 500", f"split: 500, cite: {json.dumps(cite)}")
                .replace("{not_null: [text]}", json.dumps({"not_null": ["text"], "search": search}))
                + f"    remove_missing: {json.dumps(missing)}\n"
            )
            path.write_text(written, encoding="utf-8")
            page.reload()
            page.locator(".n").first.wait_for()
            out = steps(page).values()
            of = lambda kind: next(s for s in out if s["type"] == kind)
            assert [
                of("split").get("cite"),
                of("load").get("remove_missing"),
                of("check").get("search"),
            ] == [cite, missing, search]


def open_check(page):
    """The search rule of the check step, with its button to try it."""
    page.locator("#cv .n[data-k^=verify]").click()
    page.locator('.checksRule[data-kind="search"]').click()
    page.locator('#ins [data-f="checks:trySearch"]:enabled').click()
    page.locator(".checksScore").wait_for()


def test_no_minimum_no_verdict_and_rows_without_documents(tmp_path, browser):  # noqa: F811
    path = tmp_path / "orders.yaml"
    from playwright.sync_api import expect

    (tmp_path / "q.csv").write_text("question,document\nq,a.md\n", encoding="utf-8")
    stand_in = (
        "from icebrewer import evaluation\n"
        "evaluation.trial = lambda *args: {'total': 20, 'found': 3, 'top': 3, 'failed': []}"
    )
    tried = i18n.strings("ko")["checksTried"]

    search = {"questions": "q.csv", "top": 3, "min": 3}
    path.write_text(
        JOB.replace("{not_null: [text]}", json.dumps({"search": search})),
        encoding="utf-8",
    )
    with editor(tmp_path, browser, "ko", stand_in) as page:
        open_check(page)
        # The answer is kept, so the verdict follows the minimum as typed.
        for minimum, mark, classes in [
            ("", tried[0], "checksScore"),
            ("3", "✓", "checksScore pass"),
            ("4", "✕", "checksScore fail"),
        ]:
            page.locator('#ins [data-f="checks:found"]').fill(minimum)
            score = page.locator(".checksScore")
            expect(score).to_have_class(classes)
            assert score.inner_text()[0] == mark, minimum

    # The minimum as typed is left in a draft; the jobs below are other ones.
    shutil.rmtree(tmp_path / ".icebrewer" / "drafts", ignore_errors=True)
    with editor(tmp_path, browser, "ko") as page:
        # What the last run found comes with the answer which opens the job.
        record = {"total": 12, "count": 3, "limit": "20%", "names": ["a"]}

        def opened(route):
            reply = route.fetch()
            data = reply.json()
            data["results"]["publish"] = {"missing": record}
            route.fulfill(response=reply, json=data)

        page.route("**/open", opened)
        for split, word in [(True, "문서 12개"), (False, "행 12개")]:
            text = JOB + "    remove_missing: 20%\n"
            if not split:
                text = text.replace("split: 500", 'filter: "1=1"')
            path.write_text(text, encoding="utf-8")
            page.reload()
            page.locator(".n").first.wait_for()
            open_load(page)
            assert word in page.inner_text("#tsLoad .tsBad")


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize(
    "answer",
    [None, {"error": "boom"}, {"deferred": True, "busy": True}],
    ids=["none", "error", "busy"],
)
def test_pieces_stay_when_a_read_on_return_fails(tmp_path, browser, lang, answer):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    (tmp_path / "docs").mkdir()
    for name in "ab":
        text = f"# {name}\n\n" + "one two three. " * 60
        (tmp_path / "docs" / f"{name}.md").write_text(text, encoding="utf-8")
    with editor(tmp_path, browser, lang) as page:
        page.locator('.n[data-k="pieces"]').click()
        choice = page.locator('#pieces [data-f="pc:document"]')
        choice.select_option("docs/b.md")
        page.locator("#pieces .pcHead span").first.filter(has_text="docs/b.md").wait_for()
        choice.focus()
        fail = lambda route: route.fulfill(json=answer) if answer else route.abort()
        page.route("**/step", fail)
        done = "requestfinished" if answer else "requestfailed"
        with page.expect_event(done, lambda r: r.url.endswith("/step")):
            page.evaluate("dispatchEvent(new Event('focus'))")
        frames(page)
        assert choice.input_value() == "docs/b.md"
        assert page.evaluate("document.activeElement.dataset.f") == "pc:document"
        assert "docs/b.md" in page.locator("#pieces .pcHead span").first.inner_text()
        # Once the server answers again, the files are read again.
        page.unroute("**/step")
        (tmp_path / "docs" / "c.md").write_text("# c\n\nfour.\n", encoding="utf-8")
        page.evaluate("dispatchEvent(new Event('focus'))")
        choice.locator('option[value="docs/c.md"]').wait_for(state="attached")


@pytest.mark.usefixtures("local_tokenizer")
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_limit_put_back_by_undo_is_no_longer_marked(tmp_path, browser, lang):  # noqa: F811
    path = tmp_path / "orders.yaml"
    path.write_text(JOB + "    remove_missing: 20%\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n\ntext.", encoding="utf-8")
    with editor(tmp_path, browser, lang) as page:
        open_load(page)
        limit = page.locator("[data-limit]")
        limit.fill("x")
        assert limit.get_attribute("aria-invalid") is not None
        page.locator("#ins .tsTitle").first.click()
        page.keyboard.press("ControlOrMeta+z")
        page.wait_for_function("() => document.querySelector('[data-limit]').value === '20'")
        assert limit.get_attribute("aria-invalid") is None


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_pieces_read_on_one_tab_stay_on_the_other(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# a\n\none two.", encoding="utf-8")
    with editor(tmp_path, browser, lang) as page:
        page.locator('.n[data-k="pieces"]').click()
        cards = page.locator("#pieces .pcHead span")
        cards.first.wait_for()
        page.route("**/step", lambda route: route.abort())
        with page.expect_event("requestfailed", lambda r: r.url.endswith("/step")):
            page.evaluate("dispatchEvent(new Event('focus'))")
        frames(page)
        assert "docs/a.md" in cards.first.inner_text()


def test_where_a_piece_was_found_breaks_between_korean_words(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    stand_in = (
        "from icebrewer import retrieval\n"
        "retrieval.search=lambda *args: [{'distance': 0.1, 'path': 'a.md',"
        " 'piece_id': '1', 'text': 'refund', 'heading': '환불정책안내 ' * 40}]"
    )
    with editor(tmp_path, browser, "ko", stand_in) as page:
        open_search(page)
        page.fill("#searchForm input", "refund")
        page.click("#searchForm button")
        page.locator("#hits .hit").wait_for()
        split = page.locator("#hits small").evaluate(
            """e=>[...e.textContent.matchAll(/환불정책안내/g)].filter(m=>{
              const range=document.createRange();
              range.setStart(e.firstChild,m.index);
              range.setEnd(e.firstChild,m.index+m[0].length);
              return range.getClientRects().length>1;
            }).length"""
        )
    assert split == 0
