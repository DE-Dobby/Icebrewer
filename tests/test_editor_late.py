"""An answer which comes late, for settings or a step left behind, is dropped."""

import os
import subprocess
import sys

import pytest
from history_core import history

from icebrewer import i18n, storage
from editor_core import add_step, card, open_step
from editor_panels import open_search
from test_editor_answer import ask
from test_editor_kept import STAND_IN
from test_editor_rag import JOB
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

EN = i18n.strings("en")


class Held:
    """Keeps back the first request which matches. The others go through."""

    def __init__(self, page, route, match=lambda body: True):
        self.page, self.route, self.request = page, None, None

        def keep(found):
            if self.route is None and match(found.request.post_data_json):
                self.route, self.request = found, found.request
            else:
                found.fallback()

        page.route(route, keep)

    def wait(self):
        for _ in range(600):
            if self.route:
                return
            # Lets the page's requests reach the handler.
            self.page.evaluate("new Promise(done=>requestAnimationFrame(done))")
        raise AssertionError("the request was never made")

    def release(self):
        self.wait()
        with self.page.expect_event(
            "requestfinished", lambda r: r == self.request
        ):
            self.route.continue_()
        # The page has the answer: give it the turns it needs to use or drop it.
        self.page.evaluate(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
        )


def project(tmp_path, transform, collect="orders: orders.csv", source="step"):
    (tmp_path / "orders.csv").write_text(
        "order_id,amount,region\n1,10,a\n2,200,a\n3,300,b\n4,400,c\n5,500,c\n"
    )
    (tmp_path / "orders.yaml").write_text(
        f"collect: {{{collect}}}\n"
        + (f"transform:\n  step: {transform}\n" if transform else "")
        + f"serve:\n  qa.out: {{from: {source}, mode: overwrite}}\n"
    )


def cli_run(tmp_path):
    subprocess.run(
        [sys.executable, "-c", "from icebrewer.cli import main; main()", "run", "orders.yaml"],
        cwd=tmp_path, check=True, capture_output=True,
        env=dict(os.environ, HOME=str(tmp_path), ICEBREWER_CATALOG="local"),
    )  # fmt: skip


def effect_of(body):
    return body["want"] == "effect"


def test_filter_count(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, "en") as page:
        held = Held(
            page,
            "**/step_input",
            lambda body: body.get("mode") == "count",
        )
        open_step(page, "step")
        held.wait()
        page.locator('[data-f="0:a"]').fill("450")
        now = page.locator("#condCount.done b").filter(
            has_text=EN["condStayOne"].format(kept=1)
        )
        now.wait_for()
        held.release()
        assert now.is_visible()
        assert EN["condStay"].format(kept=4) not in page.inner_text("#condCount")


def test_join_effect(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{join: [orders, names], by: region, how: left}",
            "orders: orders.csv, names: names.csv")
    (tmp_path / "names.csv").write_text("region,name\na,x\n")
    with editor(tmp_path, browser, "en") as page:
        held = Held(page, "**/step", effect_of)
        open_step(page, "step")
        held.wait()
        page.click('[data-f="how:inner"]')
        now = page.locator("#combineEffect").filter(
            has_text=EN["combineOut"].format(n=2)
        )
        now.wait_for()
        held.release()
        assert now.is_visible()
        assert EN["combineOut"].format(n=5) not in page.inner_text("#combineEffect")


@pytest.mark.parametrize(
    "kind,transform,opener,before,after",
    [
        (
            "aggregate",
            "{from: orders, group_by: region, metrics: {n: count(*)}}",
            "g0:remove",
            ("summaryGives", 3),
            ("summaryGivesOne", 1),
        ),
        (
            "dedupe",
            "{from: orders, dedupe: [region, order_id]}",
            "k1:remove",
            ("summaryStay", 5),
            ("summaryStay", 3),
        ),
    ],
)
def test_summary_effect(tmp_path, browser, kind, transform, opener, before, after):  # noqa: F811
    project(tmp_path, transform)
    with editor(tmp_path, browser, "en") as page:
        held = Held(page, "**/step", effect_of)
        open_step(page, "step")
        held.wait()
        page.locator(f'#summaryStep [data-f="{opener}"]').click()
        now = page.locator("#stepEffect.done b").filter(
            has_text=EN[after[0]].format(rows=after[1])
        )
        now.wait_for()
        held.release()
        assert now.is_visible()
        assert EN[before[0]].format(rows=before[1]) not in page.inner_text("#stepEffect")


def test_tidy_effect(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{from: orders, columns: {}, skip: [region]}")
    with editor(tmp_path, browser, "en") as page:
        held = Held(page, "**/step", effect_of)
        open_step(page, "step")
        held.wait()
        page.locator('#tidy [data-f="keep:amount"]').uncheck()
        now = page.locator("#tidyEffect.done b").filter(
            has_text=EN["tidyOut"].format(rows=5, columns=1)
        )
        now.wait_for()
        held.release()
        assert now.is_visible()
        assert EN["tidyOut"].format(rows=5, columns=2) not in page.inner_text(
            "#tidyEffect"
        )


def test_sql_result(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{from: orders, sql: SELECT * FROM orders}")
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "step")
        area = page.locator('textarea[data-c="0"]')
        held = Held(page, "**/step")
        page.click('[data-f="sqlStep:run"]')
        held.wait()
        area.fill("SELECT * FROM orders WHERE amount > 450")
        held.release()
        # What came back is for the text as it was, so it is not shown as now.
        assert not page.locator(".sqlDone").count()
        page.click('[data-f="sqlStep:run"]')
        page.locator(".sqlDone").wait_for()
        assert EN["sqlStepRows"].format(rows=1) in page.inner_text(".sqlResult")


def test_table_read(tmp_path, browser):  # noqa: F811
    """The columns of the table left arrive after those of the table chosen."""
    import pyarrow as pa

    project(tmp_path, "", source="orders")
    catalog = storage.catalog(tmp_path)
    catalog.create_namespace_if_not_exists("qa")
    catalog.create_table("qa.old", pa.schema([("other", pa.string())]))
    columns = [("order_id", pa.int64()), ("amount", pa.int64()), ("region", pa.string())]
    for name in ("qa.out", "qa.same"):
        catalog.create_table(name, pa.schema(columns))
    with editor(tmp_path, browser, "en") as page:
        page.locator("#cv .n").last.click()
        held = Held(page, "**/table", lambda body: body["name"] == "qa.old")

        def choose(name):
            page.click("#changeTable")
            page.fill("#fdSearch", name)
            page.keyboard.press("Enter")

        choose("qa.old")
        held.wait()
        choose("qa.same")
        fits = page.locator("#tsStatus .tsOk")
        fits.wait_for()
        said = page.inner_text("#tsStatus")
        held.release()
        assert page.inner_text("#tsStatus") == said
        assert not page.locator("#tsStatus .tsWarn").count()


def test_check_results(tmp_path, browser):  # noqa: F811
    project(tmp_path, "", source="orders")
    job = tmp_path / "orders.yaml"
    job.write_text(job.read_text().replace("overwrite}", "overwrite, check: {min_rows: 30}}"))
    with editor(tmp_path, browser, "en") as page:
        held = Held(page, "**/step", lambda body: body["want"] == "rules")
        page.locator("#cv .n[data-k^=verify]").click()
        held.wait()
        line = page.locator('.checksRule[data-kind="min_rows"]')
        line.locator(".checksHead button").first.click()
        page.locator('[data-f="checks:min"]').fill("2")
        line.locator(".checksResult.pass").wait_for()
        held.release()
        assert line.locator(".checksResult.pass").count() == 1
        assert not line.locator(".checksResult.fail").count()


def test_parts_text(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  docs: docs/*\ntransform:\n  pieces: {from: docs, split: 500}\n"
        "serve:\n  help.documents: {from: pieces, mode: overwrite}\n"
    )
    outline = {
        "kind": "docx",
        "blocks": [
            {"id": "a", "type": "heading", "level": 1, "text": "First"},
            {"id": "b", "type": "heading", "level": 1, "text": "Second"},
        ],
    }
    reads = []

    def answer(route):
        action = route.request.url.rsplit("/", 1)[1]
        if action == "part-files":
            return route.fulfill(json={"files": ["docs/b.docx"]})
        if action == "outline":
            return route.fulfill(json=outline)
        # The first read is kept back.
        reads.append(route)
        if len(reads) > 1:
            route.fulfill(json={"text": "read of both", "missing": []})

    with editor(tmp_path, browser, "en") as page:
        for action in ("part-files", "outline", "read-parts"):
            page.route(f"**/{action}", answer)
        card(page, "docs").click()
        page.get_by_role("button", name=f"{EN['ptChoose']} b.docx").click()
        with page.expect_request("**/read-parts"):
            page.get_by_role("checkbox", name="First").check()
        page.get_by_role("checkbox", name="Second").check()
        said = page.locator("#ptDialog pre").filter(has_text="read of both")
        said.wait_for()
        with page.expect_event("requestfinished", lambda r: r == reads[0].request):
            reads[0].fulfill(json={"text": "read of the first", "missing": []})
        page.evaluate(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
        )
        assert page.inner_text("#ptDialog pre") == "read of both"


SEARCH = """collect:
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
"""
FOUND = (
    "from icebrewer import retrieval\n"
    "retrieval.search=lambda *args: [{'distance': 0.1, 'path': 'a.md',"
    " 'piece_id': '1', 'text': 'late words'}]"
)


def test_search_hits_after_the_step_was_left(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(SEARCH)
    with editor(tmp_path, browser, "en", FOUND) as page:
        card(page, "publish").click()
        page.click('#ins [data-b="search"]')
        held = Held(page, "**/search")
        page.fill("#searchForm input", "late?")
        page.click("#searchForm button")
        held.wait()
        card(page, "pieces").click()
        held.release()
        assert page.locator("#cv .n.s").get_attribute("data-k") == "pieces"
        assert not page.locator("#hits .hit").count()
        assert "late words" not in page.inner_text("#ins")


def test_tried_search_for_another_setting(tmp_path, browser):  # noqa: F811
    """The check of the questions: a try asked with the old number of results."""
    (tmp_path / "questions.csv").write_text("question,document\nq,a.md\n")
    (tmp_path / "orders.yaml").write_text(
        SEARCH + "    check: {search: {questions: questions.csv, top: 3, min: 1}}\n"
    )
    asked = []

    def answer(route):
        asked.append(route)
        if len(asked) > 1:
            route.fulfill(json={"total": 1, "found": 1, "top": 5, "failed": []})

    with editor(tmp_path, browser, "en") as page:
        page.route("**/eval", answer)
        page.locator("#cv .n[data-k^=verify]").click()
        page.locator('.checksRule[data-kind="search"] .checksHead button').first.click()
        page.locator('[data-f="checks:trySearch"]').click()
        page.locator('[data-f="checks:top"]').select_option("5")
        page.locator('[data-f="checks:trySearch"]:enabled').click()
        score = page.locator(".checksScore.pass").first
        score.wait_for()
        said = page.locator(".checksScore").all_inner_texts()
        with page.expect_event("requestfinished", lambda r: r == asked[0].request):
            asked[0].fulfill(json={"total": 1, "found": 0, "top": 3, "failed": []})
        page.evaluate(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
        )
        assert page.locator(".checksScore").all_inner_texts() == said
        assert not page.locator(".checksScore.fail").count()


def test_pieces_are_read_again_after_another_window(tmp_path, browser):  # noqa: F811
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.txt").write_text("Alpha one.\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  docs: docs/*.txt\ntransform:\n  pieces: {from: docs, split: 500}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "pieces")
        pieces = page.locator("#pieces article")
        pieces.first.wait_for()
        assert pieces.count() == 1
        # A document is added while another window has the person.
        (tmp_path / "docs" / "b.txt").write_text("Bravo two.\n")
        page.evaluate("dispatchEvent(new Event('focus'))")
        pieces.nth(1).wait_for(timeout=60_000)


def test_a_late_past_run_leaves_the_list_alone(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{from: orders, filter: amount > 0}")
    with editor(tmp_path, browser, "en") as page:
        with page.expect_response("**/run"):
            page.click("#go")
        page.locator("#go:enabled").wait_for()
        history(page)
        held = Held(page, "**/history_run")
        page.locator("#runs tbody th a").first.click()
        held.wait()
        page.go_back()
        page.locator("#runs tbody tr").first.wait_for()
        held.release()
        page.wait_for_timeout(500)
        assert page.locator("#runs tbody tr").count() == 1
        assert page.locator("#runView").count() == 0


def serve_panel(tmp_path, page):
    with page.expect_response("**/run"):
        page.click("#go")
    page.locator("#go:enabled").wait_for()
    page.locator("#cv .n.sv").click()
    page.locator("#tsStatus .tsOk").wait_for()


def qa_job(tmp_path):
    project(tmp_path, "")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\nserve:\n  qa.out: {from: orders, mode: overwrite}\n"
    )


def test_a_load_reads_its_columns_again_after_a_run(tmp_path, browser):  # noqa: F811
    qa_job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        serve_panel(tmp_path, page)
        # A column gets another name before the next run.
        (tmp_path / "orders.csv").write_text("order_id,amount,area\n1,10,a\n")
        # Run stays enabled until the page has asked for the revision.
        with page.expect_response("**/run"):
            page.click("#go")
        # This run fails at the table, and the page then offers Restart in place of Run.
        page.locator("#go:enabled").wait_for(state="attached")
        page.locator("#cv .n.sv").click()
        page.locator("#tsStatus .tsWarn").first.wait_for(timeout=60_000)


def test_focus_save_and_preview_do_not_read_what_arrives(tmp_path, browser):  # noqa: F811
    qa_job(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        serve_panel(tmp_path, page)
        asked = []
        page.on(
            "request",
            lambda r: r.url.endswith("/incoming") and asked.append(r),
        )

        def settled():
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(1000)

        page.evaluate("dispatchEvent(new Event('focus'))")
        settled()
        assert not asked
        # A change for Save to write.
        page.check('#tsLoad [data-load="incremental"]')
        page.check('#tsLoad [data-load="append"]')
        settled()
        # Another choice may be another question. Only Save and Preview count.
        asked.clear()
        with page.expect_response("**/save"):
            page.click("#save")
        settled()
        with page.expect_response("**/flow"):
            page.click("#verify")
        settled()
        assert not asked


def test_focus_does_not_read_the_pieces_of_a_large_source(tmp_path, browser):  # noqa: F811
    (tmp_path / "docs").mkdir()
    # Over the size which is read without asking.
    (tmp_path / "docs" / "a.txt").write_text("Alpha one two three.\n" * 550_000)
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  docs: docs/*.txt\ntransform:\n  pieces: {from: docs, split: 500}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "pieces")
        look = page.locator('[data-f="pc:look"]')
        look.wait_for()
        look.click()
        page.locator("#pieces article").first.wait_for(timeout=60000)
        asked = []

        def note(r):
            body = r.url.endswith("/step") and r.post_data_json
            if body and body["want"] == "pieces":
                asked.append(body["load"])

        page.on("request", note)
        page.evaluate("dispatchEvent(new Event('focus'))")
        look.wait_for(timeout=60_000)
        assert asked and not any(asked)


def test_the_wide_sample_names_the_types_of_the_chosen_step(tmp_path, browser):  # noqa: F811
    project(tmp_path, '{from: orders, sql: "SELECT order_id AS n FROM orders"}')
    with editor(tmp_path, browser, "en") as page:
        with page.expect_response("**/run"):
            page.click("#go")
        page.locator("#go:enabled").wait_for()

        def heads(key):
            open_step(page, key, "main")
            page.click("#expandSample")
            small = page.locator("#wideRows th small")
            small.filter(has_text="Big integer").first.wait_for(timeout=60_000)
            found = small.all_inner_texts()
            page.click("#closeDrawer")
            return found

        heads("step")
        assert all("Big integer" in h or "Text" in h for h in heads("orders"))


def test_a_late_loaded_note_is_not_for_another_job(tmp_path, browser):  # noqa: F811
    project(tmp_path, "")
    for name in ("orders", "beta"):
        (tmp_path / f"{name}.yaml").write_text(
            "run_date: {days_ago: 1, timezone: Asia/Seoul}\n"
            "collect: {orders: orders.csv}\n"
            f"serve:\n  qa.{name}: {{from: orders, mode: overwrite}}\n"
        )
    loaded = {"status": "success", "at": "2026-01-01T00:00:00Z"}
    with editor(tmp_path, browser, "en") as page:
        held = []

        def revision(route):
            if "orders" in str(route.request.post_data_json["job"]):
                return held.append(route)
            route.fulfill(json={"run_date": {"previous": None}})

        page.route("**/revision", revision)
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")

        def run(name):
            row = page.locator("#items tr", has_text=name)
            row.locator("button.run").click()

        with page.expect_request("**/revision"):
            run("orders.yaml")
        page.click("#rdRunCancel")
        with page.expect_response("**/revision"):
            run("beta")
        with page.expect_event("requestfinished", lambda r: r == held[0].request):
            held[0].fulfill(json={"run_date": {"previous": loaded}})
        page.evaluate(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
        )
        assert page.inner_text("#rdRunNote") == ""


def test_a_composition_does_not_change_the_text_of_a_file(tmp_path, browser):  # noqa: F811
    text = "First line of the file.\nSecond line here."
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.txt").write_text(text + "\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  docs: docs/*.txt\ntransform:\n  pieces: {from: docs, split: 500}\n"
    )
    with editor(tmp_path, browser, "ko") as page:
        open_step(page, "docs")
        page.get_by_role("button", name="a.txt").first.click()
        area = page.locator(".ptText")
        area.click(position={"x": 30, "y": 12})
        input_method = page.context.new_cdp_session(page)
        input_method.send(
            "Input.imeSetComposition",
            {"text": "ㅎ", "selectionStart": 1, "selectionEnd": 1},
        )
        input_method.send("Input.insertText", {"text": "한"})
        page.wait_for_function(
            "text => document.querySelector('.ptText').textContent.trim() === text",
            arg=text,
            timeout=60_000,
        )
        assert area.evaluate("e => e === document.activeElement")


def test_one_return_to_the_window_asks_for_the_pieces_once(tmp_path, browser):  # noqa: F811
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.txt").write_text("Alpha one.\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  docs: docs/*.txt\ntransform:\n  pieces: {from: docs, split: 500}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "pieces")
        page.locator("#pieces article").first.wait_for()
        # The focus leaves for a frame and comes back by a click: a dispatched
        # event would run every listener before the page draws in between.
        page.evaluate(
            """() => {
                const frame = document.createElement("iframe");
                frame.style = "position:fixed;left:0;bottom:0;width:60px;height:60px;z-index:999";
                frame.srcdoc = "<body style=height:100vh>x</body>";
                document.body.append(frame);
            }"""
        )
        page.frame_locator("iframe").locator("body").click()
        page.wait_for_load_state("networkidle")
        asked = []
        page.on("request", lambda r: r.url.endswith("/step") and asked.append(r))
        page.mouse.click(400, 8)
        page.wait_for_timeout(2000)
        assert len(asked) == 1


def test_a_condition_which_could_not_be_read_is_asked_again(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, "en") as page:
        lost = []

        def lose_first(route):
            if lost:
                return route.continue_()
            lost.append(route)
            route.abort()

        page.route("**/conditions", lose_first)
        with page.expect_event("requestfailed"):
            open_step(page, "step")
        assert not page.locator("[data-cond]").count()
        open_step(page, "orders")
        open_step(page, "step")
        page.locator('[data-cond="0"]').first.wait_for()


def test_a_folder_read_late_is_not_for_the_dialog_opened_again(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{from: orders, filter: amount > 100}")
    (tmp_path / "my docs").mkdir()
    (tmp_path / "my docs" / "a.txt").write_text("hello")
    with editor(tmp_path, browser, "en") as page:
        held = Held(page, "**/doc_folder", lambda body: body["folder"] == "my docs")

        def open_dialog():
            page.locator('.lb[data-g="Transform"]').click()
            page.locator('[data-t="docsearch"]').click()

        open_dialog()
        page.locator("#dsFolder").fill("my docs")
        held.wait()
        page.locator("#dsClose").click()
        open_dialog()
        held.release()
        assert page.locator("#dsFolder").input_value() == ""
        assert not page.locator("#dsFound p").count()
        assert not page.locator("#dsMake").is_enabled()


def test_a_test_of_the_ai_which_ends_late_is_not_for_the_next_dialog(tmp_path, browser):  # noqa: F811
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.txt").write_text("hello")
    (tmp_path / "orders.yaml").write_text(
        "collect: {d: docs}\n"
        "transform:\n  p: {from: d, split: 500}\n  v: {from: p, embed: text}\n"
        "serve:\n  docs.out: {from: v, mode: upsert, key: [document_id, piece_id]}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        page.route("**/ai_models", lambda r: r.fulfill(json={"models": ["m"]}))
        held = Held(
            page, "**/connections", lambda body: body["action"] in ("add", "edit")
        )

        def open_dialog():
            page.locator('[data-mode="answer"]').click()
            page.locator("#aiPick[open]").wait_for()

        open_step(page, "publish", "search")
        open_dialog()
        page.locator("#aiModel").fill("m")
        page.locator("#aiPick button.bt.p").click()
        held.wait()
        page.locator("#aiClose").click()
        open_dialog()
        with page.expect_event("requestfinished", lambda r: r == held.request):
            held.route.fulfill(json={"failure": "the earlier test failed"})
        page.evaluate(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
        )
        assert "earlier test" not in page.inner_text("#aiSaid")
        assert not page.locator("#aiAnyway").is_visible()
        # Nor where the same dialog was changed while the test ran.
        later = Held(
            page, "**/connections", lambda body: body["action"] in ("add", "edit")
        )
        page.locator("#aiModel").fill("m")
        page.locator("#aiPick button.bt.p").click()
        later.wait()
        page.locator("#aiModel").fill("n")
        with page.expect_event("requestfinished", lambda r: r == later.request):
            later.route.fulfill(json={"failure": "no such model"})
        page.locator("#aiSaid").get_by_text("no such model").wait_for()
        assert not page.locator("#aiAnyway").is_visible()


@pytest.mark.parametrize(
    "step,extra",
    [
        ("sql", "  sql: {from: orders, sql: select * from orders}\n"),
        ("verify", ""),
        ("both", "  both: {union: [orders, more]}\n"),
    ],
)
def test_a_read_which_failed_is_made_again_at_the_next_opening(
    tmp_path, browser, step, extra  # noqa: F811
):
    check = "    check: {not_null: [amount]}\n" if step == "verify" else ""
    (tmp_path / "orders.csv").write_text("order_id,amount\n1,10\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv, more: orders.csv}\n"
        + (f"transform:\n{extra}" if extra else "")
        + "serve:\n  qa.out:\n"
        + f"    from: {step if extra else 'orders'}\n    mode: overwrite\n"
        + check
    )
    with editor(tmp_path, browser, "en") as page:
        down = [True]

        def answer(route):
            route.abort() if down[0] else route.continue_()

        for route in ("**/step", "**/step_input", "**/schema"):
            page.route(route, answer)
        open_step(page, step)
        said = page.locator("#ins").get_by_text(EN["serverDown"])
        said.first.wait_for()
        down[0] = False
        open_step(page, "orders")
        open_step(page, step)
        page.wait_for_function(
            "said => !document.querySelector('#ins').innerText.includes(said)",
            arg=EN["serverDown"],
        )


def test_a_part_found_missing_late_keeps_the_chosen_step(tmp_path, browser):  # noqa: F811
    project(tmp_path, "", source="orders")
    with editor(tmp_path, browser, "en") as page:

        def stopped(route):
            answer = route.fetch().json()
            answer["steps"]["orders"]["parts"] = {"orders.csv": {"blocks": ["h"]}}
            answer.update(error="orders: broke", failure={"step": "orders"})
            route.fulfill(json=answer)

        page.route("**/run", stopped)
        held = Held(page, "**/read-parts")
        page.locator("#go").click()
        held.wait()
        other = page.locator('#cv .n:not([data-k="orders"])').first
        other.click()
        chosen = page.locator("#cv .n.s").get_attribute("data-k")
        with page.expect_event("requestfinished", lambda r: r == held.request):
            held.route.fulfill(json={"text": "", "missing": ["h"]})
        page.evaluate(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
        )
        assert chosen != "orders"
        assert page.locator("#cv .n.s").get_attribute("data-k") == chosen


@pytest.mark.usefixtures("local_tokenizer")
def test_a_check_made_late_keeps_the_chosen_step(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(
        JOB.replace("    check: {not_null: [text]}\n", "")
    )
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("refund")
    with editor(tmp_path, browser, "en", STAND_IN) as page:
        held = Held(page, "**/validate-insert")
        open_search(page)
        page.fill("#searchForm input", "refund?")
        page.click("#searchForm button")
        page.locator("#hits .keepRight").press("Enter")
        page.locator("#keptMake").click()
        held.wait()
        open_step(page, "pieces")
        held.release()
        assert page.locator("#cv .n.s").get_attribute("data-k") == "pieces"


def test_a_double_press_of_save_says_nothing_of_waiting(tmp_path, browser):  # noqa: F811
    project(tmp_path, "", source="orders")
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "orders")
        page.locator("#nm").fill("renamed")
        page.locator("#save:enabled").dblclick()
        page.locator("#save:disabled").wait_for()
        page.wait_for_load_state("networkidle")
        assert EN["actionBusy"] not in page.inner_text("#alert")


@pytest.mark.parametrize("where", ["page", "step"])
def test_a_late_failed_test_does_not_offer_to_save_what_was_changed(
    tmp_path, browser, where  # noqa: F811
):
    (tmp_path / "orders.csv").write_text("order_id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\nserve:\n  qa.out: {from: orders, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        held = Held(page, "**/connections", lambda body: (body or {}).get("action") == "add")
        if where == "page":
            page.goto(page.url.split("?")[0].rstrip("/") + "/connections")
            page.click("#open")
        else:
            add_step(page, "db")
            page.locator('#ins [data-c="0"]').select_option("+")
        page.click("#manual")
        for field, value in (("host", "db.invalid"), ("database", "shop"), ("user", "u"), ("name", "shop")):
            page.fill(f"#{field}", value)
        page.click("#form #save")
        held.wait()
        page.fill("#host", "other.invalid")
        with page.expect_event("requestfinished", lambda r: r == held.request):
            held.route.fulfill(json={"failure": "no such host"})
        page.locator("#feedback").get_by_text("no such host").wait_for()
        assert not page.locator("#anyway").is_visible()


# A read of the pieces which takes as long as on a busy computer.
SLOW_PIECES = """
import time
from icebrewer import step_action
read = step_action.pieces
def pieces(*args):
    time.sleep(3)
    {then}
step_action.pieces = pieces
"""


@pytest.mark.parametrize(
    "then,found",
    [
        ("return read(*args)", "#pieces article"),
        ("raise ValueError('No such document')", "#pieces .error"),
    ],
)
def test_pieces_asked_on_one_tab_show_on_another(tmp_path, browser, then, found):  # noqa: F811
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.txt").write_text("Alpha one.\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  docs: docs/*.txt\ntransform:\n  pieces: {from: docs, split: 500}\n"
    )
    with editor(tmp_path, browser, "en", SLOW_PIECES.format(then=then)) as page:
        # The job opens on the result of its last step, which asks at once. The
        # settings have a panel of their own, drawn while that is under way.
        open_step(page, "pieces")
        page.locator(found).first.wait_for()


@pytest.mark.parametrize(
    "transform,shown",
    [
        ("{join: [orders, names], by: region, how: left}", "#combineEffect.done"),
        ("{from: orders, dedupe: order_id}", "#stepEffect.done"),
    ],
)
def test_an_undo_keeps_the_count_under_way(tmp_path, browser, transform, shown):  # noqa: F811
    from playwright.sync_api import expect

    project(tmp_path, transform, "orders: orders.csv, names: names.csv")
    (tmp_path / "names.csv").write_text("region,name\na,x\n")
    # Another step stands last, so that the job does not open on the counted one.
    job = tmp_path / "orders.yaml"
    job.write_text(
        job.read_text().replace(
            "serve:\n", "  last: {from: orders, filter: order_id > 0}\nserve:\n"
        )
    )
    with editor(tmp_path, browser, "en") as page:
        held = Held(page, "**/step", effect_of)
        open_step(page, "step")
        held.wait()
        # The undo puts every step back as another object.
        page.locator("#ins #nm").fill("renamed")
        page.locator("#ins #nm").blur()
        page.locator("body").press("ControlOrMeta+z")
        expect(page.locator("#ins #nm")).to_have_value("step")
        held.release()
        page.locator(shown).wait_for()


def test_a_count_asked_for_shows_after_the_tab_was_left(tmp_path, browser):  # noqa: F811
    project(tmp_path, "{from: orders, filter: amount > 100}")
    # Over the size which is counted without asking.
    with (tmp_path / "orders.csv").open("a") as more:
        more.write("6,600,c\n" * 1_400_000)
    with editor(tmp_path, browser, "en") as page:
        open_step(page, "step")
        button = page.locator('#condCount [data-f="count"]')
        button.wait_for()
        held = Held(page, "**/step_input", lambda body: body.get("load"))
        button.click()
        held.wait()
        # Another step and back draws the panel anew.
        open_step(page, "orders")
        open_step(page, "step")
        # The panel drawn again has been told that the input is large.
        button.wait_for()
        held.release()
        page.locator("#condCount.done").wait_for(timeout=60000)


def frames(page):
    page.evaluate(
        "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
    )


def answer_with(page, held, **given):
    """Sends a held request its answer now, after whatever was asked since."""
    held.wait()
    with page.expect_event("requestfinished", lambda r: r == held.request):
        held.route.fulfill(**given)
    frames(page)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_late_value_search_leaves_the_newer_one(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "orders.csv").write_text(
        "name\n" + "".join(f"v{i:03}\n" for i in range(300))
    )
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "transform:\n  step: {from: orders, filter: \"name IN ('v000', 'v001')\"}\n"
        "serve:\n  qa.out: {from: step, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        held = Held(page, "**/step_input", lambda b: b.get("search") == "")
        open_step(page, "step")
        page.click('[data-f="0:values"]')
        held.wait()
        page.locator('[data-f="0:find"]').fill("v29")
        found = page.locator(".sfList .sfOption").filter(has_text="v299")
        found.wait_for()
        held.release()
        assert found.count() == 1


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_late_pieces_do_not_hide_a_newer_failure(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# a\n\none two.", encoding="utf-8")
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "pieces")
        page.locator("#pieces .pcHead").first.wait_for()
        held = Held(page, "**/step", lambda b: b.get("want") == "pieces")
        size = page.locator('#ins [data-c="0"]')
        size.fill("300")
        held.wait()
        old = held.route.fetch()
        page.route("**/step", lambda r: r.fulfill(json={"error": "boom"}))
        size.fill("200")
        failed = page.locator("#pieces .error")
        failed.wait_for()
        answer_with(page, held, response=old)
        assert failed.is_visible() and failed.inner_text() == "boom"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_an_effect_read_before_the_file_changed_is_dropped(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, "{from: orders, columns: {}, skip: [region]}")
    with editor(tmp_path, browser, lang) as page:
        held = Held(page, "**/step", effect_of)
        open_step(page, "step")
        held.wait()
        old = held.route.fetch()
        with (tmp_path / "orders.csv").open("a") as data:
            data.write("6,600,d\n")
        page.evaluate("dispatchEvent(new Event('focus'))")
        now = page.locator("#tidyEffect.done b").filter(
            has_text=t["tidyOut"].format(rows=6, columns=2)
        )
        now.wait_for()
        answer_with(page, held, response=old)
        assert now.is_visible()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_tables_read_before_a_run_are_read_again(tmp_path, browser, lang):  # noqa: F811
    qa_job(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        held = Held(page, "**/tables")
        page.locator("#cv .n.sv").click()
        held.wait()
        old = held.route.fetch()
        with page.expect_response("**/run"):
            page.click("#go")
        page.locator("#go:enabled").wait_for()
        page.locator("#cv .n").first.click()
        page.locator("#cv .n.sv").click()
        answer_with(page, held, response=old)
        page.locator("#tsStatus .tsOk").wait_for(timeout=5000)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_late_kept_list_does_not_replace_a_newer_one(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")
    hit = {"path": "a.md", "text": "a", "page": None, "heading": None}
    count = [0]

    def listed(route):
        route.fulfill(json={"kept": [], "questions": count[0], "file": "k.csv"})

    with editor(tmp_path, browser, lang) as page:
        page.route("**/search", lambda r: r.fulfill(json={"hits": [hit], "words": []}))
        page.route("**/kept_list", listed)
        held = Held(page, "**/kept_list")
        open_search(page)
        held.wait()

        def keep(route):
            count[0] = 1
            route.fulfill(json={"state": "saved", "file": "k.csv"})

        page.route("**/keep", keep)
        ask(page, "first")
        page.locator('#hits [data-document="a.md"]').click()
        shown = page.locator("#keptList #keptMake")
        shown.wait_for()
        answer_with(page, held, json={"kept": [], "questions": 0, "file": "k.csv"})
        assert shown.is_visible()


@pytest.mark.parametrize("switch", ["off", "on"])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_late_answering_model_is_not_the_one_shown(tmp_path, browser, lang, switch, monkeypatch):  # noqa: F811
    if switch == "on":
        monkeypatch.setenv("ICEBREWER_AI", "on")
    (tmp_path / "orders.yaml").write_text(JOB, encoding="utf-8")

    def ai(model):
        found = {"local": False, "model": model, "host": "example.invalid"}
        return {"ai": found, "presets": {}}

    hit = {"path": "a.md", "text": "a", "page": None, "heading": None}
    with editor(tmp_path, browser, lang) as page:
        page.route("**/search", lambda r: r.fulfill(json={"hits": [hit], "words": []}))
        page.route("**/ai", lambda r: r.fulfill(json=ai("new-model")))
        page.route("**/connections", lambda r: r.fulfill(json={"items": []}))
        if switch == "on":
            # The talk of the AI asks too, once: after it, the next read is the tab's.
            page.locator("#railAi").click()
            page.locator("#aiTalk .aiSetUp, #aiText").first.wait_for()
            page.locator("#railAi").click()
        held = Held(page, "**/ai")
        open_search(page)
        held.wait()
        # The list of kept questions is there first: its answer would draw the
        # tab again and so hide a choice which does not.
        page.locator("#keptList").wait_for(state="attached")
        # The tab knows of no AI yet: the choice reads again, and opens.
        page.click('[data-mode="answer"]')
        page.locator("dialog[open]").wait_for()
        page.keyboard.press("Escape")
        said = page.get_by_text("new-model")
        said.first.wait_for()
        answer_with(page, held, json=ai("old-model"))
        assert not page.get_by_text("old-model").count()
        assert said.count()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_late_failed_read_keeps_the_csv_column_names(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "", source="orders")
    with editor(tmp_path, browser, lang) as page:
        card(page, "orders").click()
        summary = page.locator("#csvTypes summary")
        summary.wait_for()
        held = Held(page, "**/schema")
        summary.click()
        held.wait()
        summary.click()
        page.locator("#csvTypes:not([open])").wait_for(state="attached")
        summary.click()
        name = page.locator("#csvNames option[value=amount]")
        name.wait_for(state="attached")
        answer_with(page, held, json={"error": "old failure"})
        assert name.count() == 1


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_list_dropped_for_a_run_is_asked_again_under_an_open_panel(
    tmp_path, browser, lang  # noqa: F811
):
    qa_job(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        held = Held(page, "**/tables")
        page.locator("#cv .n.sv").click()
        held.wait()
        old = held.route.fetch()
        # A run from the command line arrives while the settings stay open.
        with page.expect_response("**/open"):
            cli_run(tmp_path)
        page.wait_for_timeout(500)
        answer_with(page, held, response=old)
        page.locator("#tsStatus .tsOk").wait_for(timeout=5000)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_table_which_has_gone_is_not_known_from_before_the_run(
    tmp_path, browser, lang  # noqa: F811
):
    t = i18n.strings(lang)
    qa_job(tmp_path)
    columns = [("order_id", "long"), ("amount", "long"), ("region", "string")]
    detail = {
        "columns": [{"name": n, "type": k} for n, k in columns],
        "partition": [],
        "sort": [],
    }
    gone = [False]

    def one(route):
        if gone[0]:
            return route.fulfill(json={"error": "This table is not in the catalog."})
        route.fulfill(json=detail)

    # A catalog too long to list, so that only the table itself can say.
    listed = {"tables": [], "schemas": [], "capped": True, "catalog": "local"}
    with editor(tmp_path, browser, lang) as page:
        page.route("**/tables", lambda r: r.fulfill(json=listed))
        page.route("**/table", one)
        page.locator("#cv .n.sv").click()
        page.locator("#tsStatus .tsOk").wait_for()
        # A run from the command line ends, and someone else drops the table.
        gone[0] = True
        cli_run(tmp_path)
        page.locator("#tsStatus").get_by_text(t["tbNewNote"]).wait_for(timeout=5000)
