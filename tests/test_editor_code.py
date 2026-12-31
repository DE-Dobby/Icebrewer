"""The wide code screen and the Python step in the editor."""

from contextlib import suppress

import pytest

from icebrewer import i18n
from editor_core import preview, until
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

sync_api = pytest.importorskip("playwright.sync_api")

CODE = """def run(orders, limit: int = 2):
    open("ran.txt", "a").write("x")
    print("rows", orders.num_rows, limit)
    return orders
"""


def project(tmp_path):
    (tmp_path / "orders.csv").write_text("id,메모\n1,a\n2,b\n", encoding="utf-8")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "transform:\n  kinds: {python: code/kinds.py, from: [orders]}\n"
        "serve:\n  qa.out: {from: kinds, mode: overwrite}\n",
        encoding="utf-8",
    )
    (tmp_path / "code").mkdir()
    (tmp_path / "code/kinds.py").write_text(CODE, encoding="utf-8")


def open_step(page):
    page.locator(".n[data-k=kinds]").click()
    area = page.locator('[data-f="pyStep:code"]')
    area.wait_for()
    return area


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_python_is_off_until_switched_on_and_runs_on_a_press(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    t = i18n.strings(lang)
    ran = tmp_path / "ran.txt"
    with editor(tmp_path, browser, lang) as page:
        area = open_step(page)
        page.locator('[data-f="pyStep:enable"]').wait_for()
        assert t["pyOffMeans"] in page.inner_text(".pyOff")
        assert page.locator('[data-f="pyStep:run"]').is_disabled()
        handle = area.element_handle()
        page.click('[data-f="pyStep:size"]')
        assert handle.evaluate("e=>e.isConnected && e===document.activeElement")
        area.press("ControlOrMeta+Enter")
        page.click('[data-f="pyStep:look:code/kinds.py"]')
        page.locator(".pyFiles pre").wait_for()
        page.click('[data-f="pyStep:enable"]')
        page.locator(".pyOn").wait_for()
        # Opening, completing and switching on have run nothing.
        area.evaluate("e=>e.setSelectionRange(e.value.length,e.value.length)")
        area.press_sequentially('orders["')
        page.locator(".pyPop:not([hidden]) [role=option]").first.wait_for()
        assert "메모" in page.inner_text(".pyPop")
        assert not ran.exists()
        area.press("Escape")
        assert page.locator(".pyStep.sqlBig").count() == 1
        area.fill(CODE.replace("return orders", "return orders.missing"))
        assert page.locator(".pyUnsaved").count()
        area.press("ControlOrMeta+Enter")
        page.locator('[data-f="pyStep:line"]').wait_for()
        assert page.locator(".codeNumbers .bad").inner_text() == "4"
        assert "rows 2 2" in page.inner_text(".pyOutput")
        assert ran.exists()
        area.fill(CODE)
        area.press("ControlOrMeta+Enter")
        page.locator(".pyStep .sqlTable").wait_for()
        # The code stays while another step is shown, and Save file writes it.
        edited = CODE + "# kept\n"
        area.fill(edited)
        area.press("Escape")
        assert not page.locator(".sqlBig").count()
        page.locator(".n[data-k=orders]").click()
        assert open_step(page).input_value() == edited
        page.click('[data-f="pyStep:save"]')
        saved = tmp_path / "code/kinds.py"
        until(page, lambda: saved.read_text(encoding="utf-8") == edited)


def test_python_step_from_the_step_bar(tmp_path, browser, monkeypatch):  # noqa: F811
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.locator(".n[data-k=orders]").click()
        page.click('#lbs [data-kind="py"]')
        # The server names it after the job, also one which was opened as a file.
        named = 'input[data-c="0"]'
        until(page, lambda: page.input_value(named) == "code/orders_python.py")
        area = page.locator('[data-f="pyStep:code"]')
        area.wait_for()
        until(page, lambda: area.input_value().startswith("def run("))
        assert not (tmp_path / "code/orders_python.py").exists()
        # One save: the job does not come to name a file which was not written.
        page.click("#applyInsertion")
        # Saving runs nothing, so it needs no switch: the panel says it is off.
        assert page.locator(".pyOff").count()
        page.locator("#save:not([disabled])").click()
        made = tmp_path / "code/orders_python.py"
        until(page, lambda: made.exists())
        until(page, lambda: "code/orders_python.py" in (tmp_path / "orders.yaml").read_text())
        assert made.read_text(encoding="utf-8") == area.input_value()


def allow_python(page):
    page.locator('[data-f="pyStep:look:code/kinds.py"]').click()
    page.click('[data-f="pyStep:enable"]')
    page.locator(".pyOn").wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_save_job_and_run_write_the_code_on_the_screen(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    t = i18n.strings(lang)
    code, job = tmp_path / "code/kinds.py", tmp_path / "orders.yaml"
    ran = tmp_path / "ran.txt"
    before = job.read_text()
    with editor(tmp_path, browser, lang) as page:
        area = open_step(page)
        allow_python(page)
        assert page.locator("#save").is_disabled()
        first = CODE + "# first\n"
        area.fill(first)
        page.locator("#save:not([disabled])").click()
        until(page, lambda: code.read_text(encoding="utf-8") == first)
        until(page, lambda: page.locator("#save").is_disabled())
        assert job.read_text() == before and not ran.exists()

        # A run with unsaved code writes it first, as it writes an unsaved job.
        second = CODE.replace('write("x")', 'write("y")')
        area.fill(second)
        page.click("#go")
        until(page, lambda: ran.exists() and "y" in ran.read_text())
        assert code.read_text(encoding="utf-8") == second
        assert "x" not in ran.read_text()
        until(page, lambda: page.locator("#go:not([disabled])").count())

        # A change from outside is not written over, and the job is not saved.
        # Typed first: a later read of the file does not replace what was typed.
        mine = second + "# mine\n"
        open_step(page).fill(mine)
        outside = second + "# outside\n"
        code.write_text(outside, encoding="utf-8")
        page.locator("#save:not([disabled])").click()
        said = t["pyNotWritten"].split("{reason}")[0].replace("{file}", "code/kinds.py")
        until(page, lambda: said.strip() in page.inner_text("body"))
        assert code.read_text(encoding="utf-8") == outside
        assert page.locator('[data-f="pyStep:code"]').input_value() == mine
        assert page.locator("#save:not([disabled])").count()


def test_a_run_does_not_take_code_which_was_not_shown(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    t = i18n.strings("en")
    code, ran = tmp_path / "code/kinds.py", tmp_path / "ran.txt"
    with editor(tmp_path, browser, "en") as page:
        area = open_step(page)
        allow_python(page)
        outside = CODE + "# outside\n"
        code.write_text(outside, encoding="utf-8")
        page.click("#go")
        said = t["pyChangedOutside"].replace("{file}", "code/kinds.py")
        until(page, lambda: said in page.inner_text("body"))
        assert area.input_value() == outside
        assert not ran.exists()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_usual_mistakes_are_said_plainly_and_fixed_on_a_press(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    (tmp_path / "orders.csv").write_text("id,메모\n1,a\n2,\n3,b\n", encoding="utf-8")
    t = i18n.strings(lang)
    strip = """def run(orders):
    memo = [m.strip() for m in orders["메모"].to_pylist()]
    return orders
"""
    with editor(tmp_path, browser, lang) as page:
        area = open_step(page)
        allow_python(page)
        area.fill(strip)
        area.press("ControlOrMeta+Enter")
        page.locator('[data-f="pyStep:fix"]').wait_for()
        # Which variable it was is known where Python keeps it with the error.
        said = (t["pyEmptyValue"].replace("{name}", "m"), t["pyEmptySomething"])
        assert any(x in page.inner_text(".pyPlain") for x in said)
        rows = page.locator('[data-f="pyStep:emptyRows"]')
        rows.wait_for()
        assert t["pyEmptyCell"] in rows.inner_text()
        # Nothing is changed before the press.
        assert area.input_value() == strip
        page.click('[data-f="pyStep:fix"]')
        assert area.input_value() == strip.replace("m.strip", '(m or "").strip')
        area.press("ControlOrMeta+Enter")
        page.locator(".pyStep .sqlTable th").first.wait_for()
        assert not page.locator(".pyPlain").count()

        area.fill('def run(orders):\n    return orders.select(["id", "메"])\n')
        area.press("ControlOrMeta+Enter")
        page.locator('[data-f="pyStep:fix"]').wait_for()
        assert "메모" in page.inner_text(".pyPlain")
        page.click('[data-f="pyStep:fix"]')
        assert 'select(["id", "메모"])' in area.input_value()

        area.fill("def run(orders):\n    orders.num_rows\n")
        area.press("ControlOrMeta+Enter")
        page.locator('[data-f="pyStep:fix"]').wait_for()
        assert t["pyNoTable"] in page.inner_text(".pyPlain")
        page.click('[data-f="pyStep:fix"]')
        assert area.input_value() == (
            "def run(orders):\n    orders.num_rows\n    return orders\n"
        )


def test_another_input_table_from_the_wide_screen(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    (tmp_path / "people.csv").write_text("id,name\n1,a\n", encoding="utf-8")
    job = (tmp_path / "orders.yaml").read_text()
    (tmp_path / "orders.yaml").write_text(
        job.replace("{orders: orders.csv}", "{orders: orders.csv, people: people.csv}")
        + "  qa.people: {from: people, mode: overwrite}\n",
        encoding="utf-8",
    )
    with editor(tmp_path, browser, "en") as page:
        area = open_step(page)
        allow_python(page)
        page.click('[data-f="pyStep:size"]')
        page.fill('[data-f="pyStep:search"]', "메")
        shown = page.locator(".pyStep .sqlInput .sqlList button")
        assert shown.count() == 1
        page.fill('[data-f="pyStep:search"]', "")
        page.click('[data-f="code:addInputLink"]')
        # The next thing done takes what was said away.
        assert not page.locator(".codeKept").count()
        page.select_option('[data-f="code:addInput"]', "people")
        # The code changes only on the press, with the line shown first.
        page.locator('[data-f="pyStep:parameter"]').wait_for()
        assert "def run(orders, people, limit: int = 2):" in page.inner_text(".pyMore")
        assert area.input_value() == CODE
        page.click('[data-f="pyStep:parameter"]')
        assert area.input_value() == CODE.replace("orders, ", "orders, people, ")
        area.press("ControlOrMeta+Enter")
        page.locator(".pyStep .sqlTable th").first.wait_for()
        assert not page.locator(".pyMore").count()
        # run takes both tables now, so neither is taken away.
        drop = page.locator('[data-f="code:drop:people"]')
        drop.click()
        assert page.locator(".codeKept").inner_text() == i18n.strings("en")["codeKeepUsed"].format(name="people")
        area.fill(CODE)
        until(page, lambda: page.locator(".pyOn").count())
        # One press is enough, also while the changed code is still being read.
        drop.click()
        until(page, lambda: not drop.count())
        assert page.locator(".codeInput").count() == 1
        assert page.inner_text(".pyPath") == "code/kinds.py"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_error_of_a_run_and_what_it_did_with_the_tables(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    (tmp_path / "code/kinds.py").write_text(
        'def run(orders):\n    print("seen")\n    return orders.select(["idd"])\n',
        encoding="utf-8",
    )
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        open_step(page)
        allow_python(page)
        page.click("#go")
        # The button stays enabled while the code is read ahead of the run, so
        # the end of the run is what is waited for.
        page.locator("#resumeRun:enabled").wait_for()
        page.locator(".n[data-k=orders]").click()
        open_step(page)
        page.click('[data-f="pyStep:size"]')
        pane = page.locator(".pyStep .sqlResult")
        page.locator(".runTables").wait_for()
        said = pane.inner_text()
        assert t["codeStopped"] in said and t["pyTableKept"] in said
        assert "qa.out" in page.inner_text(".runTables")
        # The message and the traceback are told once, folded away.
        assert not page.locator(".pyOriginal pre").is_visible()
        assert "Traceback" not in said and "seen" in page.inner_text(".pyOutput")
        page.click(".pyOriginal summary")
        assert "Traceback" in page.inner_text(".pyOriginal pre")
        # The strip shows where the run stopped and what it never reached.
        assert page.locator(".codeCard.now.bad").count() == 1
        assert t["codeNotRun"] in page.inner_text(".codeCard.idle")
        assert page.locator(".codeTitle .station").count() == 1
        # The run can be resumed here, with the code written first.
        fixed = 'def run(orders):\n    return orders.select(["id"])\n'
        page.fill('[data-f="pyStep:code"]', fixed)
        page.locator("#resumeRun:visible, #goResume:visible").first.click()
        page.locator(".sqlBig").wait_for(state="detached")
        until(page, lambda: page.locator("#go:not([disabled])").is_visible())
        assert (tmp_path / "code/kinds.py").read_text() == fixed
        assert page.locator("#outcome").is_hidden()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_code_panels_are_fetched_when_first_needed(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        asked = []
        page.on("request", lambda r: "/part/" in r.url and asked.append(r.url))
        page.locator(".n[data-k=orders]").click()
        assert not asked
        # A failure is told, and the next press asks again.
        page.route("**/part/editor-code.js", lambda route: route.abort())
        page.locator(".n[data-k=kinds]").click()
        later = page.locator(".codeLater")
        until(page, lambda: t["codeLoadFailed"] in later.inner_text())
        page.unroute("**/part/editor-code.js")
        # A slow answer is told too.
        held = []
        page.route("**/part/editor-code.js", held.append)
        later.locator("button").click()
        until(page, lambda: held and t["codeLoadSlow"] in later.inner_text())
        later.locator("button").click()
        until(page, lambda: len(held) == 2)
        held[1].continue_()
        area = page.locator('[data-f="pyStep:code"]')
        area.wait_for()
        allow_python(page)
        area.fill("# typed\n")
        # The answer of the try which was given up comes late, and changes nothing.
        with suppress(sync_api.Error):
            held[0].continue_()
        page.wait_for_timeout(500)
        assert area.input_value() == "# typed\n"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_sql_step_takes_tables_keeps_the_used_ones_and_marks_thousands(
    tmp_path, browser, lang  # noqa: F811
):
    (tmp_path / "orders.csv").write_text("id,amount,주문번호\n10001,32000,20001\n", encoding="utf-8")
    (tmp_path / "people.csv").write_text("id,name\n1,a\n", encoding="utf-8")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv, people: people.csv}\n"
        "transform:\n"
        "  first: {filter: 'amount > 0', from: [orders]}\n"
        "  big: {sql: 'select * from first', from: [first]}\n"
        "  more: {filter: 'amount > 1', from: [big]}\n"
        "serve:\n  qa.out: {from: more, mode: overwrite}\n"
        "  qa.people: {from: people, mode: overwrite}\n",
        encoding="utf-8",
    )
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=big]").click()
        page.click('[data-f="sqlStep:size"]')
        # The strip reaches two steps to each side.
        assert page.locator(".codeCard").count() == 5
        assert page.locator(".codeLines path").count() == 4
        page.click('[data-f="sqlStep:run"]')
        page.locator(".sqlDone").wait_for()
        cells = page.locator(".sqlStep .sqlTable td")
        # An amount is marked in thousands and an id is not; the text stays as it was.
        assert cells.nth(1).locator(".grp").count() == 1
        assert cells.nth(0).locator(".grp").count() == 0
        assert cells.nth(2).locator(".grp").count() == 0
        assert cells.nth(1).text_content() == "32000"
        page.click('[data-f="code:drop:first"]')
        assert page.locator(".codeKept").inner_text() == t["codeKeepInQuery"].format(name="first")
        page.click('[data-f="code:addInputLink"]')
        page.select_option('[data-f="code:addInput"]', "people")
        page.click('[data-f="code:drop:people"]')
        page.locator('[data-f="code:drop:people"]').wait_for(state="detached")
        assert page.locator(".codeInput, .sqlInput").count() == 1


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_server_which_stops_is_told_and_asked_again(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        # Gone before the panel could ask whether Python may run.
        page.route("**/python", lambda route: route.abort())
        area = page.locator('[data-f="pyStep:code"]')
        page.locator(".n[data-k=kinds]").click()
        again = page.locator('[data-f="pyStep:again"]')
        again.wait_for()
        page.unroute("**/python")
        again.click()
        page.locator('[data-f="pyStep:look:code/kinds.py"]').wait_for()
        if page.locator('[data-f="pyStep:reload"]').count():
            page.click('[data-f="pyStep:reload"]')
        area.wait_for()
        allow_python(page)
        # Gone in the middle of a try: said, and nothing typed is lost.
        area.fill(CODE + "# typed\n")
        page.route("**/python", lambda route: route.abort())
        area.press("ControlOrMeta+Enter")
        pane = page.locator(".pyStep .sqlResult")
        until(page, lambda: pane.locator(".sqlFail").count())
        assert not pane.locator(".pyPlain").count()
        assert area.input_value() == CODE + "# typed\n"
        page.unroute("**/python")
        area.press("ControlOrMeta+Enter")
        page.locator(".pyStep .sqlTable th").first.wait_for()
        assert t["codeLoadAgain"] not in pane.inner_text()


def test_a_sql_result_cut_off_by_the_server_is_asked_again(
    tmp_path, browser  # noqa: F811
):
    (tmp_path / "orders.csv").write_text("id,n\n1,x\n", encoding="utf-8")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "transform:\n  big: {sql: 'select * from orders', from: [orders]}\n"
        "serve:\n  qa.out: {from: big, mode: overwrite}\n",
        encoding="utf-8",
    )
    with editor(tmp_path, browser, "en") as page:
        page.locator(".n[data-k=big]").click()
        page.click('[data-f="sqlStep:size"]')
        page.locator('[data-f^="sqlStep:column:"]').first.wait_for()
        area = page.locator('textarea[data-c="0"]')
        area.fill("select id from orders")
        page.route("**/step", lambda route: route.abort())
        area.press("ControlOrMeta+Enter")
        page.locator(".sqlResult .sqlFail").wait_for()
        assert area.input_value() == "select id from orders"
        page.unroute("**/step")
        area.press("ControlOrMeta+Enter")
        page.locator(".sqlDone").wait_for()


def test_a_failed_sql_step_is_resumed_from_the_wide_screen(
    tmp_path, browser  # noqa: F811
):
    (tmp_path / "orders.csv").write_text("id,n\n1,x\n", encoding="utf-8")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "transform:\n  big: {sql: 'select cast(n as int) as n from orders', from: [orders]}\n"
        "serve:\n  qa.out: {from: big, mode: overwrite}\n",
        encoding="utf-8",
    )
    with editor(tmp_path, browser, "en") as page:
        page.click("#go")
        page.locator("#restartRun:not([hidden])").wait_for(state="attached")
        page.locator(".n[data-k=big]").click()
        page.click('[data-f="sqlStep:size"]')
        assert page.locator(".codeCard.now.bad").count() == 1
        page.fill('textarea[data-c="0"]', "select id from orders")
        page.locator("#resumeRun:visible, #goResume:visible").first.click()
        page.locator(".sqlBig").wait_for(state="detached")
        until(page, lambda: page.locator("#go:not([disabled])").is_visible())
        assert page.locator("#outcome").is_hidden(), page.inner_text("body")


def hit(page, locator):
    """Whether a press at the middle of the element reaches it."""
    return locator.evaluate(
        "e => {const b = e.getBoundingClientRect();"
        "return e.contains(document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2))}"
    )


@pytest.mark.parametrize("size", [(1440, 900), (1000, 500)])
def test_the_top_bar_and_the_rail_work_over_the_wide_screen(
    tmp_path, browser, size  # noqa: F811
):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": size[0], "height": size[1]})
        area = open_step(page)
        allow_python(page)
        page.click('[data-f="pyStep:size"]')
        for name in ("#save", "#verify", "#go", "#more", "#gear", "#railLogs"):
            assert hit(page, page.locator(name)), name + page.locator(name).evaluate(
                "e => {const b = e.getBoundingClientRect(), o = document.elementFromPoint("
                "b.x + b.width / 2, b.y + b.height / 2); return JSON.stringify([b.x, b.y, b.width, b.height, o && o.outerHTML.slice(0, 200)])}"
            )
        for link in page.locator("#rail a:visible").all():
            assert hit(page, link), link.inner_text()
        # The menus open over the screen.
        page.click("#more")
        assert hit(page, page.locator(".mn button").first)
        page.keyboard.press("Escape")
        assert page.locator(".sqlBig").count() == 1
        # A refused save is said over the screen, which stays.
        area.fill(CODE + "# typed\n")
        page.route(
            "**/python",
            lambda route: route.fulfill(json={"error": "No room left here."}),
        )
        page.click("#save")
        alert = page.locator("#alert", has_text="No room left here.")
        alert.wait_for()
        assert hit(page, alert)
        assert page.locator(".sqlBig").count() == 1
        page.unroute("**/python")
        # A run is shown behind the screen, which closes, and takes the typed code.
        page.click("#go")
        page.locator(".sqlBig").wait_for(state="detached")
        written = tmp_path / "code/kinds.py"
        until(page, lambda: written.read_text() == CODE + "# typed\n")


def test_sql_completion_offers_tables_after_from_and_leaves_a_known_name(
    tmp_path, browser  # noqa: F811
):
    (tmp_path / "product.csv").write_text("product_id,name\n1,a\n", encoding="utf-8")
    (tmp_path / "orders.yaml").write_text(
        "collect: {product: product.csv}\n"
        "transform:\n  big: {sql: 'select * from product', from: [product]}\n"
        "serve:\n  qa.out: {from: big, mode: overwrite}\n",
        encoding="utf-8",
    )
    with editor(tmp_path, browser, "en") as page:
        page.locator(".n[data-k=big]").click()
        page.click('[data-f="sqlStep:size"]')
        page.locator('[data-f^="sqlStep:column:"]').first.wait_for()
        area = page.locator('textarea[data-c="0"]')
        area.fill("")
        area.press_sequentially("SELECT *\nFROM product\n")
        assert area.input_value() == "SELECT *\nFROM product\n"
        area.fill("")
        area.press_sequentially("SELECT * FROM prod")
        options = page.locator(".sqlPop [role=option]")
        options.first.wait_for()
        assert options.count() == 1 and "product" in options.first.inner_text()
        area.press("Enter")
        assert area.input_value() == "SELECT * FROM product"
        # A word found only inside a name is not turned into it.
        area.fill("")
        area.press_sequentially("SELECT duct_i")
        options.first.wait_for()
        area.press("Enter")
        assert area.input_value() == "SELECT duct_i\n"


def test_the_note_on_the_first_rows_comes_with_the_answer(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        open_step(page)
        allow_python(page)
        page.click('[data-f="pyStep:size"]')
        note = page.locator(".pyStep .sqlFirstNote")
        rows = page.locator(".pyStep .sqlTable tbody tr")

        # Two rows only, and still a try on the first rows: a later step can
        # have fewer than were read for it.
        page.click('[data-f="pyStep:first"]')
        page.click('[data-f="pyStep:run"]')
        rows.first.wait_for()
        assert note.count() == 1
        page.click('[data-f="pyStep:all"]')
        assert note.count() == 1
        page.click('[data-f="pyStep:run"]')
        note.wait_for(state="detached")
        page.click('[data-f="pyStep:first"]')
        assert note.count() == 0


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_unsaved_code_counts_marks_its_step_and_is_asked_about(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        area = open_step(page)
        allow_python(page)  # or Preview asks to switch it on first
        state = page.locator("#saveState")
        assert state.inner_text() == t["savedToFile"]
        area.fill(CODE + "# typed\n")
        until(page, lambda: state.inner_text() == t["stepChangedOne"].format(n=1))
        page.locator(".n[data-k=kinds] .changed").wait_for()
        # Leaving by the history button asks, and tells what is lost.
        page.click("#railLogs")
        page.locator("#leave[open] #leaveCode").wait_for()
        # Typed code alone leaves no draft to keep.
        assert not page.locator("#keepLeave").is_visible()
        assert page.inner_text("#leaveWithout") == t["leaveWithout"]
        page.click("#stay")
        assert area.input_value() == CODE + "# typed\n"
        # The preview says that it read the file as saved.
        page.click("#verify")
        page.locator("#previewUnsavedCode").wait_for()
        page.click("#closeReport")
        page.click("#save")
        until(page, lambda: state.inner_text() == t["savedToFile"])
        assert not page.locator(".n[data-k=kinds] .changed").count()
        area.fill(CODE + "# again\n")
        page.click("#railLogs")
        page.locator("#leave[open]").wait_for()
        assert page.inner_text("#leaveCode") == t["leaveCodeLost"]
        page.click("#leaveWithout")
        page.wait_for_url("**/history**")
        assert (tmp_path / "code/kinds.py").read_text() == CODE + "# typed\n"
        # Save job and leave is the way which keeps it.
        page.go_back()
        area = open_step(page)
        area.fill(CODE + "# kept\n")
        page.click("#railLogs")
        page.click("#leave[open] #saveLeave")
        page.wait_for_url("**/history**")
        assert (tmp_path / "code/kinds.py").read_text() == CODE + "# kept\n"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_tables_of_rows_look_alike_and_the_step_is_named_in_the_language(
    tmp_path, browser, lang  # noqa: F811
):
    (tmp_path / "orders.csv").write_text(
        "id,amount,memo,주문번호\n10001,32000,,20001\n", encoding="utf-8"
    )
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "serve:\n  qa.out: {from: orders, mode: overwrite}\n",
        encoding="utf-8",
    )
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        assert page.locator('[data-kind="py"]').first.inner_text().strip() == t["codePython"]
        page.click("#verify")
        page.click('#report .pvSteps [data-k="orders"]')
        rows = page.locator(".pvRows")
        rows.locator("td").first.wait_for()
        cells = rows.locator("tbody tr td")
        assert cells.nth(0).locator(".grp").count() == 0
        assert cells.nth(1).locator(".grp").count() == 1
        assert cells.nth(1).text_content() == "32000"
        assert cells.nth(2).locator(".emptyCell").inner_text() == t["pyEmptyCell"]
        # A Korean name which ends as a number of a thing does, under either language.
        assert cells.nth(3).locator(".grp").count() == 0


def test_a_type_has_one_name_in_both_sizes(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.csv").write_text("id\n1\n", encoding="utf-8")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "transform:\n  big: {sql: 'select * from orders', from: [orders]}\n"
        "serve:\n  qa.out: {from: big, mode: overwrite}\n",
        encoding="utf-8",
    )
    long = i18n.strings("en")["typeLong"]
    with editor(tmp_path, browser, "en") as page:
        page.locator(".n[data-k=big]").click()
        column = page.locator('[data-f^="sqlStep:column:"]').first
        column.wait_for()
        assert long in column.get_attribute("title")
        page.click('[data-f="sqlStep:size"]')
        assert long in column.inner_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_usual_series_method_is_told_in_plain_words(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    pytest.importorskip("pandas")
    pytest.importorskip("jedi")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        area = open_step(page)
        allow_python(page)
        area.fill("")
        area.press_sequentially(
            "import pandas as pd\n\ndef run(orders):\n"
        )
        area.press_sequentially('df = pd.DataFrame({"a": [1]})\ndf["a"].filln')
        page.locator(".sqlPop [role=option]").first.wait_for()
        until(page, lambda: t["fnSeries_fillna"] in page.locator(".pyStep").inner_text())


def test_save_with_a_step_waiting_to_be_inserted_shows_why_without_a_fault(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    faults = []
    with editor(tmp_path, browser, "en") as page:
        page.on("pageerror", lambda error: faults.append(error.message))
        page.locator("#sv .pl[data-p='0']").evaluate(
            "e => e.dispatchEvent(new MouseEvent('click', {bubbles: true}))"
        )
        page.locator('.mn [data-t="filt"]').click()
        open_step(page)
        allow_python(page)
        page.click('[data-f="pyStep:size"]')
        page.locator('[data-f="pyStep:code"]').press("ControlOrMeta+s")
        # The step which waits is shown with its reason, in place of the screen.
        page.locator(".sqlBig").wait_for(state="detached")
        page.locator("#alert", has_text=i18n.strings("en")["cannotSaveJob"]).wait_for()
        assert not faults, faults


def test_both_resume_buttons_write_the_typed_code_and_resume(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    (tmp_path / "code/kinds.py").write_text(
        'def run(orders):\n    raise ValueError("no")\n', encoding="utf-8"
    )
    with editor(tmp_path, browser, "en") as page:
        open_step(page)
        allow_python(page)
        page.click("#go")
        page.locator("#resumeRun:enabled").wait_for()
        open_step(page).fill(CODE)
        # Typed and not saved: the button below the screen offers it all the same.
        assert page.locator("#resumeRun").is_enabled()
        page.click("#resumeRun")
        written = tmp_path / "code/kinds.py"
        until(page, lambda: written.read_text() == CODE)
        until(page, lambda: page.locator("#outcome").is_hidden())


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_refused_try_offers_to_go_on_or_only_to_allow(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        open_step(page)
        allow_python(page)
        (tmp_path / "code/kinds.py").write_text(CODE + "# outside\n", encoding="utf-8")
        page.click('[data-f="pyStep:run"]')
        page.locator('[data-f="pyStep:allow"]').wait_for()
        assert page.get_by_role("button", name=t["pyAllowRun"]).count() == 1
        assert page.get_by_role("button", name=t["pyAllowOnly"]).count() == 1


def test_a_table_taken_away_before_the_code_is_read(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    (tmp_path / "people.csv").write_text("id,name\n1,a\n", encoding="utf-8")
    job = (tmp_path / "orders.yaml").read_text()
    (tmp_path / "orders.yaml").write_text(
        job.replace("{orders: orders.csv}", "{orders: orders.csv, people: people.csv}")
        + "  qa.people: {from: people, mode: overwrite}\n",
        encoding="utf-8",
    )
    t = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        area = open_step(page)
        allow_python(page)
        page.click('[data-f="pyStep:size"]')
        page.click('[data-f="code:addInputLink"]')
        page.select_option('[data-f="code:addInput"]', "people")
        page.click('[data-f="pyStep:parameter"]')
        area.press("ControlOrMeta+Enter")
        page.locator(".pyStep .sqlTable th").first.wait_for()
        held = []
        page.route("**/python", lambda sent: held.append(sent) if '"inspect"' in (sent.request.post_data or "") else sent.continue_())
        # The code has changed and is not read yet when the table is taken away.
        area.fill(area.input_value() + "# more\n")
        page.locator('[data-f="code:drop:people"]').click()
        until(page, lambda: held)
        assert not page.locator(".codeKept").count()
        held[0].continue_()
        said = page.locator(".codeKept")
        said.wait_for()
        assert said.inner_text() == t["codeKeepUsed"].format(name="people")


def test_a_value_the_code_takes_and_typed_code_count_as_edits(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    t = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        area = open_step(page)
        page.click('[data-f="pyStep:enable"]')
        page.locator(".pyOn").wait_for()
        page.click("#go")
        card = page.locator(".n[data-k=kinds]")
        counted = card.filter(has_text="2" + t["rows"])
        counted.wait_for()
        area = open_step(page)
        value = page.locator(".pySettings input")
        with page.expect_request(
            lambda r: r.url.endswith("/draft_put") and '"limit":3' in r.post_data
        ):
            value.fill("3")
        counted.wait_for(state="detached")
        page.get_by_role("button", name=t["stepFinish"]).click()
        page.keyboard.press("ControlOrMeta+z")
        counted.wait_for()
        area = open_step(page)
        assert value.input_value() == "2"
        # Code which is typed and not saved, and then typed back.
        area.fill(CODE.replace("return orders", "return orders.slice(1)"))
        counted.wait_for(state="detached")
        area.fill(CODE)
        counted.wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_cancel_takes_back_code_typed_since_the_step_was_opened(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    kept = CODE.replace("return orders", "return orders.slice(1)")
    (tmp_path / "code/kinds.py").write_text(kept, encoding="utf-8")
    t = i18n.strings(lang)
    saved = tmp_path / "code/kinds.py"
    with editor(tmp_path, browser, lang) as page:
        area = open_step(page)
        page.click('[data-f="pyStep:enable"]')
        page.locator(".pyOn").wait_for()
        page.click("#go")
        card = page.locator(".n[data-k=kinds]")
        counted = card.filter(has_text="1" + t["row"])
        counted.wait_for()
        # A preview keeps counts too, which typed code must not leave behind.
        preview(page)
        page.keyboard.press("Escape")
        page.locator("#report").wait_for(state="hidden")
        area = open_step(page)
        area.fill(CODE)
        counted.wait_for(state="detached")
        assert not card.locator(".delta").count()
        page.click("#stepCancel")
        counted.wait_for()
        area = open_step(page)
        assert area.input_value() == kept
        # What was saved to the file meanwhile stays.
        area.fill(CODE)
        page.click('[data-f="pyStep:save"]')
        until(page, lambda: saved.read_text(encoding="utf-8") == CODE)
        area.fill(CODE + "# more\n")
        page.click("#stepCancel")
        # The counts of the run are not those of the file which is saved now.
        assert not card.locator(".delta").count()
        assert not counted.count()
        area = open_step(page)
        assert area.input_value() == CODE
        assert saved.read_text(encoding="utf-8") == CODE


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_cancel_takes_back_code_typed_when_the_step_is_first_opened(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        # The page is just loaded, and no code panel was shown before.
        area = open_step(page)
        until(page, lambda: area.input_value() == CODE)
        area.fill(CODE + "# typed\n")
        page.locator(".pyUnsaved").wait_for()
        page.click("#stepCancel")
        page.locator(".pyUnsaved").wait_for(state="detached")
        assert open_step(page).input_value() == CODE
        assert page.locator("#save").is_disabled()
        assert (tmp_path / "code/kinds.py").read_text(encoding="utf-8") == CODE



@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_cancel_link_keeps_what_was_typed_since_in_a_step_of_the_same_file(
    tmp_path, browser, lang  # noqa: F811
):
    project(tmp_path)
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\n"
        "transform:\n"
        "  kinds: {python: code/kinds.py, from: [orders]}\n"
        "  again: {python: code/kinds.py, from: [orders]}\n"
        "serve:\n"
        "  qa.out: {from: kinds, mode: overwrite}\n"
        "  qa.two: {from: again, mode: overwrite}\n",
        encoding="utf-8",
    )
    with editor(tmp_path, browser, lang) as page:
        open_step(page)
        page.fill("#ins #nm", "first")
        page.locator(".n[data-k=again]").click()
        link = page.locator("#applied button")
        link.wait_for()
        area = page.locator('[data-f="pyStep:code"]')
        sync_api.expect(area).to_have_value(CODE)
        area.fill(CODE + "# typed since\n")
        link.click()
        # The step is put back, the file keeps the newer typing.
        sync_api.expect(page.locator(".n[data-k=kinds]")).not_to_contain_text("first")
        sync_api.expect(area).to_have_value(CODE + "# typed since\n")
