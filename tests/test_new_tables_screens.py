"""A collect step which has a table it has not filled: the screens ask which rows
it gets, before a run starts."""

# ruff: noqa: F811

import json
import subprocess
import sys
from urllib.parse import urljoin

from editor_core import until
from test_editor_menus import browser, editor  # noqa: F401

from icebrewer import i18n, storage

CODE = """import pyarrow as pa
from icebrewer import Position


def collect(position=None):
    top = position or 0
    yield pa.table({"height": [top]})
    yield Position(top + 1)
"""

ONCE = """import pyarrow as pa
from icebrewer import Position


def collect(position=None):
    if not position:
        yield pa.table({"height": [0]})
        yield Position(1)
"""


def consent(page):
    """The screen asks about the code first, and goes on with the same choice."""
    page.get_by_role("button", name="코드를 읽었고, 켜기").click()


def job(tmp_path, *tables):
    """A job whose one collect step fills ``tables``, each as ``(name, mode)``."""
    (tmp_path / "feed.yaml").write_text(
        "collect:\n  feed: {python: code/feed.py}\nserve:\n"
        + "".join(f"  {name}: {{from: feed, mode: {mode}}}\n" for name, mode in tables)
    )


def prepare(tmp_path, monkeypatch, mode):
    """One run of one table, after which a second table is connected."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "feed.py").write_text(CODE)
    command = [sys.executable, "-c", "from icebrewer.entry import main; main()",
               "run", "feed.yaml", "--root", str(tmp_path)]
    job(tmp_path, ("demo.blocks", mode))
    subprocess.run(command, cwd=tmp_path, check=True, timeout=240)
    job(tmp_path, ("demo.blocks", mode), ("demo.more", "upsert, key: height"))
    return command


def heights(tmp_path, table):
    return sorted(storage.catalog(tmp_path).load_table(table).scan().to_arrow()["height"].to_pylist())


def test_the_choice_is_asked_before_a_run(tmp_path, browser, monkeypatch):
    from playwright.sync_api import expect

    command = prepare(tmp_path, monkeypatch, "upsert, key: height")
    # A run without the choice stops, and nothing is written.
    assert subprocess.run(command, cwd=tmp_path, timeout=240).returncode
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/history"))
        page.locator('a[href*="run="]').first.click()
        asked = page.locator("#tablesAsk")
        expect(asked).to_contain_text("demo.more: 새로 넣었거나 채우는 단계가 바뀐 테이블이에요")
        page.screenshot(path="/tmp/ibai/tables-run.png")
        asked.get_by_role("link", name="편집 화면에서 고르기").click()

        sent = []
        page.on(
            "request",
            lambda r: r.url.endswith("/run") and sent.append(json.loads(r.post_data)),
        )
        page.locator("#cv .n").first.click()
        card = page.locator(".colTables")
        expect(card.get_by_role("button")).to_have_text(["처음부터 다시 모으기", "지금부터만"])
        expect(card.locator('[data-lacks="demo.more"]')).to_contain_text("지금까지의 행은 들어오지 않아요")
        page.screenshot(path="/tmp/ibai/tables-card.png")

        # The run which stopped is offered again, and asks too.
        button = page.locator("#resumeRun")
        button.click()
        modal = page.locator("#tablesConfirm")
        expect(modal.locator("#cancelTables")).to_be_focused()
        page.screenshot(path="/tmp/ibai/tables-ask.png")
        page.keyboard.press("Escape")
        expect(modal).to_be_hidden()
        expect(button).to_be_focused()
        assert not sent

        button.click()
        modal.get_by_role("button", name="지금부터만").click()
        consent(page)
        until(page, lambda: storage.catalog(tmp_path).table_exists("demo.more") and heights(tmp_path, "demo.more") == [1])
        assert sent[0]["new_tables"] == "from-now"
        expect(card).to_have_count(0)


def test_what_reading_from_the_start_replaces_is_said(tmp_path, browser, monkeypatch):
    from playwright.sync_api import expect

    prepare(tmp_path, monkeypatch, "append")
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=feed.yaml"))
        page.locator("#cv .n").first.click()
        card = page.locator(".colTables")
        expect(card.locator('[data-replaces="demo.blocks"]')).to_have_text(
            "demo.blocks에 지금 있는 1행을 새로 읽은 행으로 바꿔요. 소스가 더는 주지 않는 행은 사라져요."
        )
        page.screenshot(path="/tmp/ibai/tables-append.png")
        page.locator("#go").click()
        expect(page.locator("#tablesConfirm [data-replaces]")).to_contain_text("1행")
        page.locator('#tablesConfirm [data-given="from-start"]').click()
        consent(page)
        # Read again from the first row: what stood is replaced, not doubled.
        until(page, lambda: storage.catalog(tmp_path).table_exists("demo.more") and heights(tmp_path, "demo.more") == [0])
        assert heights(tmp_path, "demo.blocks") == [0]


def renamed(tmp_path, monkeypatch):
    """One run, after which the step has another name."""
    prepare(tmp_path, monkeypatch, "upsert, key: height")
    (tmp_path / "feed.yaml").write_text(
        "collect:\n  blocks: {python: code/feed.py}\n"
        "serve:\n  demo.blocks: {from: blocks, mode: upsert, key: height}\n"
    )


def test_a_renamed_step_is_asked_and_nothing_is_chosen_for_the_person(tmp_path, browser, monkeypatch):
    from playwright.sync_api import expect

    renamed(tmp_path, monkeypatch)
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=feed.yaml"))
        page.locator("#go").click()
        modal = page.locator("#tablesConfirm")
        expect(modal.locator("legend")).to_have_text("예전의 feed 단계인가요?")
        expect(modal.get_by_role("radio", checked=True)).to_have_count(0)
        for given in ("from-start", "from-now"):
            expect(modal.locator(f'[data-given="{given}"]')).to_be_disabled()
        expect(modal.locator('[data-lacks="demo.blocks"]')).to_have_text(
            "demo.blocks: 1까지 읽었고, 그 뒤부터 지금까지의 행은 들어오지 않아요."
        )
        page.screenshot(path="/tmp/ibai/tables-rename.png")
        modal.get_by_label("네, 이어서 읽기").check()
        expect(modal.locator("[data-lacks]")).to_have_text("빠지는 행이 없어요.")
        modal.locator('[data-given="from-now"]').click()
        consent(page)
        # Read on from the old position: the next row, beside the one which stood.
        until(page, lambda: heights(tmp_path, "demo.blocks") == [0, 1])


def test_rows_left_out_are_said_until_the_table_is_built_anew(tmp_path, browser, monkeypatch):
    from playwright.sync_api import expect

    renamed(tmp_path, monkeypatch)
    said = "demo.blocks: 1 뒤 행이 일부 없어요."
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=feed.yaml"))
        page.locator("#go").click()
        modal = page.locator("#tablesConfirm")
        modal.get_by_label("아니요, 다른 단계예요").check()
        modal.locator('[data-given="from-now"]').click()
        consent(page)
        until(page, lambda: "icebrewer.collect.gap" in storage.catalog(tmp_path).load_table("demo.blocks").current_snapshot().summary.additional_properties)

        # The editor says it under its success, and again when it is opened anew.
        expect(page.locator("#gapSaid")).to_contain_text(said)
        page.reload()
        expect(page.locator("#gapSaid")).to_contain_text(said)
        page.screenshot(path="/tmp/ibai/gap-editor.png")

        page.goto(urljoin(page.url, "/jobs"))
        expect(page.locator("small.warnText")).to_contain_text(said)
        page.screenshot(path="/tmp/ibai/gap-list.png")
        page.goto(urljoin(page.url, "/history"))
        expect(page.get_by_text(said).first).to_be_visible()
        page.screenshot(path="/tmp/ibai/gap-history.png")
        page.locator('a[href*="run="]').first.click()
        expect(page.locator('#gaps [data-gap="demo.blocks"]')).to_contain_text(said)
        page.screenshot(path="/tmp/ibai/gap-run.png")
        page.locator("#gaps").get_by_role("link", name="처음부터 다시 모으기").click()

        # The link leads to the step, whose panel builds the table anew.
        card = page.locator(".colGaps")
        expect(card).to_contain_text(said)
        card.locator('[data-f="colStep:anew"]').click()
        expect(card).to_contain_text("demo.blocks에 지금 있는 1행을 새로 읽은 행으로 바꿔요")
        page.screenshot(path="/tmp/ibai/gap-card.png")
        card.locator('[data-f="colStep:anewYes"]').click()
        until(page, lambda: "icebrewer.collect.gap" not in storage.catalog(tmp_path).load_table("demo.blocks").current_snapshot().summary.additional_properties)
        expect(card).to_have_count(0)
        # The row and the page of the older run say what became of it.
        page.goto(urljoin(page.url, "/history"))
        expect(page.get_by_text("demo.blocks: 그 뒤 처음부터 다시 모음").first).to_be_visible()
        expect(page.get_by_text(said)).to_have_count(0)

        page.goto(urljoin(page.url, "/jobs"))
        page.locator("tr", has_text="demo.blocks").first.wait_for()
        expect(page.locator("small.warnText")).to_have_count(0)


def test_an_answer_counts_for_the_list_which_was_seen(tmp_path, browser, monkeypatch):
    from playwright.sync_api import expect

    prepare(tmp_path, monkeypatch, "upsert, key: height")
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=feed.yaml"))
        sent = []

        def older(route):
            """As if the job had changed after the list was shown."""
            body = json.loads(route.request.post_data)
            sent.append(body)
            # The second is the same one, after the code was allowed.
            if len(sent) <= 2:
                body["shown"] = ["demo.gone"]
            route.continue_(post_data=json.dumps(body))

        page.route("**/run", older)
        page.locator("#go").click()
        modal = page.locator("#tablesConfirm")
        modal.locator('[data-given="from-now"]').click()
        consent(page)
        expect(modal).to_be_visible()
        assert not storage.catalog(tmp_path).table_exists("demo.more")
        modal.locator('[data-given="from-now"]').click()
        until(page, lambda: storage.catalog(tmp_path).table_exists("demo.more"))
        assert sent[-1]["shown"] == ["demo.more"]


def test_nothing_new_emptied_and_refused_read_differently(tmp_path, browser, monkeypatch):
    from playwright.sync_api import expect

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "feed.py").write_text(ONCE)
    (tmp_path / "feed.yaml").write_text(
        "collect:\n  feed: {python: code/feed.py}\n"
        "serve:\n  demo.blocks: {from: feed, mode: upsert, key: height}\n"
    )
    data = tmp_path / "o.csv"
    (tmp_path / "o.yaml").write_text(
        "collect:\n  o: o.csv\n"
        "transform:\n  big:\n    from: o\n    sql: SELECT * FROM o WHERE n > 10\n"
        "serve:\n  shop.big: {from: big, mode: overwrite}\n"
    )
    def run(text, ok=True, job="o.yaml"):
        data.write_text(text)
        command = [sys.executable, "-c", "from icebrewer.entry import main; main()",
                   "run", job, "--root", str(tmp_path)]
        done = subprocess.run(command, cwd=tmp_path, timeout=240)
        assert (done.returncode == 0) is ok

    run("n\n11\n12\n")
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        run("n\n11\n12\n", job="feed.yaml")
        for name, job, text, ok, said in (
            ("nothing", "feed.yaml", "n\n11\n12\n", True, "새 데이터가 없어서"),
            ("emptied", "o.yaml", "n\n1\n", True, "테이블을 비웠어요. 지운 행: 2행"),
            ("kept", "o.yaml", "n\n", False, "통과하지 못해서"),
        ):
            run(text, ok, job)
            page.goto(urljoin(page.url, "/jobs"))
            row = page.locator(f'small.ran[data-ran="{name}"]')
            if name == "kept":
                # One line says both what stays and since when.
                kept = i18n.strings("ko")["keptRows"].split("{rows}")[-1].strip()
                row = page.locator(".rows .pair .count").filter(has_text=kept)
            expect(row).to_be_visible()
            page.screenshot(path=f"/tmp/ibai/list-{name}.png")
            page.goto(urljoin(page.url, "/history"))
            page.screenshot(path=f"/tmp/ibai/history-{name}.png")
            page.locator('a[href*="run="]').first.click()
            expect(page.locator("#runSaid")).to_contain_text(said)
            page.screenshot(path=f"/tmp/ibai/run-{name}.png")


def test_the_table_of_a_code_step_reads_its_columns_when_asked(tmp_path, browser, monkeypatch):
    """Opening the panel runs no code and says no error. The press reads them."""
    from playwright.sync_api import expect

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    (tmp_path / "code").mkdir()
    ran = tmp_path / "ran"
    (tmp_path / "code" / "feed.py").write_text(
        CODE.replace("    top = position or 0", f"    open({str(ran)!r}, 'w').close()\n    top = position or 0")
    )
    job(tmp_path, ("demo.blocks", "upsert, key: height"))
    (tmp_path / "feed.yaml").rename(tmp_path / "orders.yaml")
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.locator(".n", has_text="demo.blocks").click()
        button = page.locator("#tsStatus #openColumns")
        button.wait_for()
        page.wait_for_timeout(500)
        assert not page.locator('#tsStatus [data-retry="incoming"]').count()
        assert not ran.exists()
        button.click()
        dialog = page.locator("#columnsDlg")
        expect(dialog).to_contain_text("Python 코드는 꺼져 있어요", timeout=60_000)
        assert not ran.exists()
        subprocess.run(
            [sys.executable, "-c", "from icebrewer.entry import main; main()",
             "python", "on", "--root", str(tmp_path)],
            cwd=tmp_path, check=True, timeout=240,
        )
        dialog.get_by_role("button", name="다시 시도").click()
        dialog.get_by_role("button", name="확인").click()
        button.click()
        expect(dialog).to_contain_text("height", timeout=60_000)
        assert ran.exists()


def test_building_anew_is_not_asked_about_repeated_rows(tmp_path, browser, monkeypatch):
    """A table which is read from the start is replaced, so no row is added twice."""
    from playwright.sync_api import expect

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "feed.py").write_text(CODE)
    (tmp_path / "small.csv").write_text("id\n1\n")

    def feed(*tables):
        (tmp_path / "feed.yaml").write_text(
            "collect:\n  feed: {python: code/feed.py}\n  small: small.csv\nserve:\n"
            + "".join(f"  {name}: {{from: feed, mode: {mode}}}\n" for name, mode in tables)
            + "  demo.small: {from: small, mode: overwrite, check: {min_rows: 9}}\n"
        )

    feed(("demo.blocks", "append"))
    command = [sys.executable, "-c", "from icebrewer.entry import main; main()",
               "run", "feed.yaml", "--root", str(tmp_path)]
    # A run of a part: one table was added to, the other refused its rows.
    assert subprocess.run(command, cwd=tmp_path, timeout=240).returncode
    assert heights(tmp_path, "demo.blocks") == [0]
    feed(("demo.blocks", "append"), ("demo.other", "upsert, key: height"))
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=feed.yaml"))
        page.locator("#restartRun").click()
        repeated = page.locator("#appendConfirm[open]")
        modal = page.locator("#tablesConfirm")
        modal.locator('[data-given="from-start"]').click()
        # What comes next is the question about the code, with no warning before it.
        code = page.get_by_role("button", name="코드를 읽었고, 켜기")
        repeated.or_(code).first.wait_for()
        expect(repeated).to_have_count(0)
        consent(page)
        until(page, lambda: storage.catalog(tmp_path).table_exists("demo.other"))
        expect(repeated).to_have_count(0)
        assert heights(tmp_path, "demo.blocks") == [0]
