"""Keeping a right answer on a result card, and making a check of the list."""

from editor_core import open_step
from editor_panels import Drafts, open_search
from test_editor_menus import browser, editor  # noqa: F401 - shared fixture
from test_editor_rag import JOB

from icebrewer import evaluation

# The search and the try need a model. What is kept and checked does not.
STAND_IN = """
from icebrewer import evaluation, retrieval
retrieval.search = lambda *args: [{'distance': 0.1, 'path': 'a.md', 'piece_id': '1',
    'text': 'refund', 'places': {'meaning': 2, 'words': None}}]
evaluation.trial = lambda *args: {'total': 1, 'found': 1, 'top': 3, 'failed': []}
"""


def test_keep_take_back_and_make_the_check(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    listed = tmp_path / "questions.csv"
    missed = tmp_path / "miss"
    # A later try misses one, so that what was missed is listed.
    stand_in = STAND_IN + (
        "import os\n"
        f"evaluation.trial = lambda *args: ({{'total': 2, 'found': 1, 'top': 3, 'failed': [\n"
        "    {'question': 'q', 'documents': ['a.md'], 'instead': ['b.md']}]}\n"
        f"    if os.path.exists({str(missed)!r}) else\n"
        "    {'total': 1, 'found': 1, 'top': 3, 'failed': []})\n"
    )
    with editor(tmp_path, browser, "ko", stand_in) as page:
        drafts = Drafts(page)
        open_search(page)
        page.fill("#searchForm input", "refund?")
        page.click("#searchForm button")
        keep = page.locator("#hits .keepRight")
        keep.wait_for()
        assert page.locator(".hitFoot span").all_inner_texts() == ["뜻 2위"]
        said = page.locator(".hitSaid")

        keep.press("Enter")
        said.get_by_text("questions.csv에 저장했어요").wait_for()
        found = evaluation.read_questions(listed)
        assert [(q["question"], q["documents"]) for q in found] == [
            ("refund?", ["a.md"])
        ]
        assert keep.inner_text() == "✓ 저장했어요 · 되돌리기"

        keep.press("Enter")
        said.get_by_text("questions.csv에서 뺐어요").wait_for()
        assert listed.read_text("utf-8-sig").splitlines() == ["question,document"]

        keep.press("Enter")
        said.get_by_text("questions.csv에 저장했어요").wait_for()
        page.click("#keptMake")
        page.locator(".checksBar").wait_for()
        rule = dict(questions="questions.csv", top=3, min=1)
        assert drafts.of("check")["search"] == rule
        page.get_by_text("questions.csv에 질문 1개가 있어요").wait_for()

        missed.touch()
        page.locator('#ins [data-f="checks:found"]').fill("2")
        page.locator('#ins [data-f="checks:trySearch"]:enabled').click()
        page.locator(".checksMissed li").wait_for()
        shown = page.locator(".checksScore").evaluate(
            "e=>{const found=[];for(;e&&found.length<4;e=e.nextElementSibling)"
            "found.push(e.className);return found}"
        )
        assert shown == [
            "checksScore fail",
            "checksBar",
            "sfNote checksHint",
            "checksMissed",
        ]


# Two pieces of one document and one of another, or nothing at all.
TWO_PIECES = STAND_IN + """
retrieval.search = lambda cat, table, question: [] if question == 'none' else [
    {'distance': 0.1, 'path': path, 'piece_id': str(n), 'text': 'long text ' * 60,
     'places': {'meaning': n, 'words': None}}
    for n, path in enumerate(['a.md', 'b.md', 'b.md'], 1)]
"""
CARDS = """()=>[1,2,3].map(n=>{
  const hits=document.getElementById("hits");
  const card=hits.querySelector(`.hit[data-n="${n}"]`);
  return [card===hits.children[n-1],
    card.querySelector(".hitFoot span").textContent];
})"""


def test_cards_say_what_is_kept_and_numbers_find_their_card(
    tmp_path,
    browser,  # noqa: F811
):
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    listed = tmp_path / "questions.csv"
    listed.write_text("question,document\nrefund?,b.md\n", encoding="utf-8")
    with editor(tmp_path, browser, "en", TWO_PIECES) as page:
        open_search(page)

        def ask(question):
            page.fill("#searchForm input", question)
            page.click("#searchForm button")

        ask("refund?")
        page.get_by_text("Already saved").nth(1).wait_for()
        assert page.locator("#hits .keepRight").all_inner_texts() == [
            "Save as right answer",
            "✓ Already saved",
            "✓ Already saved",
        ]
        # A source number of an answer leads to the card with that number.
        page.locator(".hitText").first.click()
        assert page.evaluate(CARDS) == [[True, f"meaning #{n}"] for n in (1, 2, 3)]
        assert page.locator("#hitsHint").is_visible()
        ask("none")
        page.locator("#hitsHint").wait_for(state="hidden")
        assert page.locator("#hits .hit").count() == 0
        page.get_by_text("Saved questions: 1").wait_for()


def test_the_parts_list_follows_the_path(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/a.md").write_text("one", encoding="utf-8")
    (tmp_path / "docs/b.txt").write_text("two", encoding="utf-8")
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "docs")
        names = page.locator(".ptRow b")
        names.get_by_text("a.md").wait_for()
        path = page.locator('#ins input[data-c="0"]')
        path.fill("docs/*.txt")
        path.press("Tab")
        names.get_by_text("b.txt").wait_for()
        assert names.all_inner_texts() == ["b.txt"]
