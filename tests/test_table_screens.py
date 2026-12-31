"""The table pages in a browser: going back with two tables, what the head and
the list say, and what is read again."""


import pytest

from editor_core import browser  # noqa: F401  (a fixture)
from icebrewer import i18n
from test_group_rollback import TABLES, heights, load, root, snapshots  # noqa: F401
from test_table_hunt import other_job
from test_table_page import site


def test_both_tables_go_back_from_the_dialog(root, browser):  # noqa: F811
    with site(root, browser) as opened:
        page = opened("/care?table=c.blocks&tab=snapshots")
        page.locator("#snapshots a.run").first.wait_for()
        page.locator("button[data-back]").click()
        dialog = page.locator("#backDialog[open]")
        assert "4 rows → 2 rows" in dialog.locator("tr[data-moves='c.txs']").inner_text()
        assert "block 3 → block 1" in dialog.locator("tr[data-position]").inner_text()
        assert "block 1" in dialog.locator(".next").inner_text()
        dialog.locator("#showDropped").click()
        dialog.locator("[data-dropped='c.txs'] tbody tr").first.wait_for()
        dialog.locator("#backAll").click()
        page.locator("#loaded", has_text="2 rows").wait_for()
        page.locator("#loaded", has_text="rolled back").wait_for()
        # What the load which made this snapshot changed is in the head.
        page.locator("#loaded", has_text="+2 from the snapshot before").wait_for()
    assert heights(root, "c.blocks") == heights(root, "c.txs") == [0, 1]


def test_an_open_tab_is_read_again_when_a_run_elsewhere_ends(root, browser):  # noqa: F811
    with site(root, browser) as opened:
        page = opened("/care?table=c.txs&tab=snapshots")
        page.locator("#snapshots tbody tr").nth(1).wait_for()
        load(root, 5)
        page.locator("#snapshots tbody tr").nth(2).wait_for(timeout=60_000)
        page.locator("#loaded", has_text="6 rows").wait_for()


def test_rows_of_an_earlier_time_and_a_filter(root, browser):  # noqa: F811
    with site(root, browser) as opened:
        page = opened("/care?table=c.blocks")
        page.locator("#data tbody tr").nth(3).wait_for()
        page.locator("#at").select_option(str(snapshots(root, "c.blocks")[0]))
        page.locator("#readSaid", has_text="The first 2 rows").or_(
            page.locator("#readSaid", has_text="Read all 2 rows")
        ).wait_for()
        assert page.locator("#data tbody tr").count() == 2
        assert page.locator("#exportTable").is_visible()
        page.locator("#filter").click()
        page.locator("#filterOp").select_option("gt")
        page.locator("#filterValue").fill("0")
        page.locator("#filterApply").click()
        page.locator("#readSaid", has_text="1 match").wait_for()
        assert page.locator("#data tbody tr").count() == 1
        page.locator("[data-order=height]").click()
        page.locator("th[aria-sort=ascending]").wait_for()
        # A refused filter is not named beside rows which it did not choose.
        page.locator("#filterOp").select_option("eq")
        page.locator("#filterValue").fill("abc")
        page.locator("#filterApply").click()
        page.locator(".dataCard [role=alert]").wait_for()
        assert page.locator(".dataCard .filtered").count() == 1
        assert "1 match" in page.locator("#readSaid").inner_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_list_and_the_head_say_why_a_load_failed(root, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    load(root, "not a number", ok=False)
    with site(root, browser, lang) as opened:
        page = opened("/care")
        page.locator("#attention", has_text=t["tablesFailedLoads"]).click()
        page.locator("#items tr[data-state=failed]").nth(1).wait_for()
        page.set_viewport_size(dict(width=700, height=800))
        assert page.locator(".tableList thead th").first.is_visible()
        assert page.locator(".tree").count() == 0
        page.locator("#tableSearch").fill("txs")
        assert page.locator("#items tr[data-table]").count() == 1
        page = opened("/care?table=c.blocks&tab=care")
        line = page.locator("#lastTry")
        line.wait_for()
        assert line.locator("a").get_attribute("href").startswith("/history?job=chain&run=")


def test_a_refused_try_stays_in_the_dialog(root, browser):  # noqa: F811
    with site(root, browser) as opened:
        page = opened("/care?table=c.blocks&tab=snapshots")
        page.locator("button[data-back]").click()
        dialog = page.locator("#backDialog[open]")
        dialog.wait_for()
        # The dialog looks for itself every 3 s. Here the press comes first.
        pressed = []
        page.on("request", lambda r: r.url.endswith("/table_rollback") and pressed.append(r))
        page.route(
            "**/table_back_plan",
            lambda route: route.continue_() if pressed else route.abort(),
        )
        load(root, 5)
        dialog.locator("#backAll").click()
        dialog.locator(".said", has_text="meanwhile").wait_for()
        assert pressed
        # It asks again about what is there now.
        assert "6 rows" in dialog.locator("tr[data-moves='c.txs']").inner_text()
    assert heights(root, "c.blocks") == [0, 1, 2, 3, 4, 5]


def test_loads_of_another_job_need_their_own_tick(root, browser):  # noqa: F811
    other_job(root)
    with site(root, browser) as opened:
        page = opened("/care?table=c.blocks&tab=snapshots")
        page.locator("button[data-back]").click()
        dialog = page.locator("#backDialog[open]")
        assert "other job" in dialog.locator(".others").inner_text()
        assert dialog.locator("#backAll").is_disabled()
        dialog.locator("#backTick").check()
        assert dialog.locator("#backAll").is_enabled()
        page.set_viewport_size(dict(width=1280, height=520))
        dialog.locator("#showDropped").click()
        dialog.locator("[data-dropped='c.txs'] tbody tr").first.wait_for()
        # The buttons stay in view.
        box = dialog.locator("#backAll").bounding_box()
        assert box["y"] + box["height"] <= 520


def test_the_button_of_the_editor_asks_the_same(root, browser):  # noqa: F811
    with site(root, browser) as opened:
        page = opened("/?job=chain")
        page.locator(".n", has_text="c.blocks").click()
        page.locator(".sn[data-s='0']").click()
        page.locator("#rb").click()
        dialog = page.locator("#backDialog[open]")
        assert "4 rows → 2 rows" in dialog.locator("tr[data-moves='c.txs']").inner_text()
        assert heights(root, "c.txs") == [0, 1, 2, 3]
        with page.expect_response("**/rollback") as answer:
            dialog.locator("#backAll").click()
        assert answer.value.json()["rolled_together"] == list(TABLES)
        page.locator("#backDialog").wait_for(state="detached")
    assert heights(root, "c.blocks") == heights(root, "c.txs") == [0, 1]


def open_dialog(opened, where):
    if where == "table page":
        page = opened("/care?table=c.blocks&tab=snapshots")
        page.locator("button[data-back]").click()
    else:
        page = opened("/?job=chain")
        page.locator(".n", has_text="c.blocks").click()
        page.locator(".sn[data-s='0']").click()
        page.locator("#rb").click()
    page.locator("#backDialog[open] #backAll").wait_for()
    return page


@pytest.mark.parametrize("where", ["table page", "editor"])
def test_an_open_dialog_says_that_the_table_was_loaded(root, browser, where):  # noqa: F811
    with site(root, browser) as opened:
        page = open_dialog(opened, where)
        dialog = page.locator("#backDialog[open]")
        load(root, 5)
        # Nobody presses anything.
        dialog.locator(".said", has_text="loaded meanwhile").wait_for(timeout=60_000)
        assert "6 rows → 2 rows" in dialog.locator("tr[data-moves='c.txs']").inner_text()
        dialog.locator("#backAll").click()
        page.locator("#backDialog").wait_for(state="detached")
        page.wait_for_timeout(1000)
    assert heights(root, "c.blocks") == heights(root, "c.txs") == [0, 1]


def test_a_refusal_in_the_editor_is_not_a_conflict_of_the_job_file(root, browser):  # noqa: F811
    with site(root, browser) as opened:
        page = open_dialog(opened, "editor")
        # The dialog has not looked again when the button is pressed.
        stale = [True]
        page.route(
            "**/table_back_plan",
            lambda route: route.abort() if stale[0] else route.continue_(),
        )
        load(root, 5)
        page.on(
            "request",
            lambda r: r.url.endswith("/rollback") and stale.__setitem__(0, False),
        )
        with page.expect_response("**/rollback") as answer:
            page.locator("#backAll").click()
        assert "conflict" not in answer.value.json()
        page.locator("#backDialog .said", has_text="meanwhile").wait_for()
        assert "already holds" not in page.inner_text("body")
    assert heights(root, "c.blocks") == [0, 1, 2, 3, 4, 5]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_headings_of_a_narrow_window_keep_their_words(root, browser, lang):  # noqa: F811
    # How many lines the words of one element were broken into, by word.
    broken = """e => { const out = [], walk = document.createTreeWalker(e, 4);
        for (let n; (n = walk.nextNode());) for (const m of n.data.matchAll(/\\S+/g)) {
            const r = document.createRange();
            r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
            if (new Set([...r.getClientRects()].map(b => Math.round(b.top))).size > 1)
                out.push(m[0]) }
        return out }"""
    with site(root, browser, lang) as opened:
        page = opened("/care?view=tidy")
        page.locator("#items tr[data-table]").first.wait_for()
        for width in (700, 900, 1100):
            page.set_viewport_size(dict(width=width, height=800))
            assert page.locator(".tableList thead").evaluate(broken) == []
        page = opened("/care?table=c.blocks&tab=snapshots")
        page.locator("#snapshots tbody tr").first.wait_for()
        page.set_viewport_size(dict(width=700, height=800))
        assert page.locator("#snapshots thead").evaluate(broken) == []
        if lang == "ko":
            assert page.locator("#loaded").evaluate(broken) == []
