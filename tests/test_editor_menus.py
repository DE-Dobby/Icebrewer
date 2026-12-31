"""Exercise the real editor when Playwright and a local browser are available."""
# The browser fixture is imported, so each test which asks for it "redefines" it.
# ruff: noqa: F811

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from urllib.parse import urljoin
from history_core import history, run_view

from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, calculated, choose_last, chosen, click_line, command, drafts, editor, frames,
    kept, keys,
    open_step, page_job, preview, ran, reply, run_says, saved, steps, to_finish, undo,
    until, zoom,
)
from icebrewer import budget, i18n, turns


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_editor_menus(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        save = page.locator("#save")
        assert save.is_disabled()
        press = page.keyboard.press
        transform = page.locator(".lb").nth(1)
        transform.focus()
        press("Enter")
        menu = page.get_by_role("menu")
        assert menu.get_by_role("group").count() == 4
        assert menu.get_by_role("menuitem").count() == 12
        assert (
            page.locator("#menuHint small").inner_text()
            == i18n.strings(lang)["tidyHelp"]
        )
        press("End")
        assert page.locator("[data-t=embed]:focus").count()
        press("ArrowDown")
        assert page.locator("[data-t=cols]:focus").count()
        press("s")
        press("q")
        assert page.locator("[data-t=sql]:focus").count()
        press("Escape")
        assert transform.evaluate("e=>e===document.activeElement")
        page.click("#more")
        # The histories have buttons of their own, so arranging is left.
        assert menu.get_by_role("menuitem").count() == 1
        press("Escape")
        page.click("#gear")
        menu.locator("#memoryButton small").filter(has_text="GB").wait_for()
        assert (
            menu.locator("#lang small").inner_text()
            == i18n.strings(lang)["currentLanguage"]
        )
        press("Escape")
        assert page.locator("#gear:focus").count()
        page.locator(".n").first.press("+")
        assert menu.get_by_role("menuitem").count() == 12
        press("Escape")
        page.locator(".pl").first.press("Enter")
        assert menu.get_by_role("menuitem").count() == 11
        press("Escape")
        assert page.locator(".pl:focus").count()
        page.set_viewport_size({"width": 390, "height": 280})
        transform.click()
        assert menu.locator("small").first.is_visible()
        press("End")
        assert menu.evaluate(
            "e=>e.scrollTop>0 && e.getBoundingClientRect().bottom<=innerHeight"
        )
        press("Home")
        press("Enter")
        assert save.is_enabled()
        page.click("#del")
        assert save.is_disabled()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_database_inputs(tmp_path, browser, lang):
    from playwright.sync_api import expect

    with editor(tmp_path, browser, lang) as page:
        page.locator(".lb").first.click()
        page.click("[data-t=file]")
        path = page.locator('#ins [data-c="0"]')
        assert not page.locator(".fieldError").all_inner_texts()[0]
        for value in ["orders.csv", ""]:
            path.fill(value)
            path.blur()  # red shows once the field is left, a tick later
            assert (value or i18n.strings(lang)["choosePath"]) in page.inner_text(
                ".n.s"
            )
            expect(path).to_have_attribute("aria-invalid", str(not value).lower())
        page.click("#del")
        page.locator(".lb").first.click()
        page.click("[data-t=db]")
        table = page.locator('#ins [data-c="1"]')
        query = page.locator('#ins [data-c="2"]')
        hint = page.locator("#" + table.get_attribute("aria-describedby"))
        for field, value in [
            (table, "orders"),
            (table, ""),
            (query, "SELECT 1"),
            (query, ""),
        ]:
            field.fill(value)
            field.blur()
            expect(table).to_have_attribute("aria-invalid", str(not value).lower())
            expect(hint).to_have_text(
                "" if value else i18n.strings(lang)["chooseDbInput"]
            )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_load_counts(tmp_path, browser, lang):
    (tmp_path / "orders.yaml").write_text("""collect:
  a: {path: a.csv, save_raw: raw.a}
serve:
  qa.more: {from: a, mode: append, check: {not_null: [id]}}
  qa.all: {from: a, mode: overwrite, check: {not_null: [id]}}
  qa.merge: {from: a, mode: upsert, key: id, check: {not_null: [id]}}
  qa.grouped: {from: a, mode: upsert, key: [grp, id], replace_by: grp, check: {not_null: [id]}}
""")
    source = tmp_path / "a.csv"
    source.write_text("grp,id\n1,1\n1,2\n1,3\n2,4\n")
    with editor(tmp_path, browser, lang) as page:

        def run(button):
            with page.expect_response("**/run") as response:
                page.click(button)
            data = response.value.json()
            assert "error" not in data, data.get("error")
            page.locator("#cv:not(.live) .n.ok").first.wait_for()

        def check(totals, changes):
            for i, (total, change) in enumerate(zip(totals, changes), 1):
                suffix = "" if i == 1 else f"_{i}"
                check_card = page.locator(".n[data-k=verify" + suffix + "]")
                target = page.locator(".n[data-k=publish" + suffix + "]")
                text = i18n.strings(lang)

                def count(n):
                    return f"{n}{text['row' if n == 1 else 'rows']}"

                card = check_card.locator("small span:last-child")
                assert card.text_content() == count(2)
                card = target.locator("small span:last-child")
                assert card.text_content() == count(total)
                assert target.get_attribute("data-change") is None
                target.press("Enter")
                last = page.locator("#ins .chain [aria-current=step]")
                words = ""
                if change:
                    key = "rowsAdded" if change > 0 else "rowsRemoved"
                    words = text[key].format(count=count(abs(change)))
                assert last.locator(".rows").text_content() == count(total)
                assert last.locator(".change").all_text_contents() == (
                    [words] if words else []
                )

        run("#go")
        source.write_text("grp,id\n1,1\n1,5\n")
        run("#go")
        check([6, 2, 5, 3], [2, None, 1, -1])
        page.reload()
        check([6, 2, 5, 3], [2, None, 1, -1])
        source.unlink()
        run("#transformOnly")
        check([8, 2, 5, 3], [2, None, None, None])
        page.reload()
        check([8, 2, 5, 3], [2, None, None, None])


def focus_click(page, selector):
    # A separate browsing context blurs the window even in headless Chrome.
    # A real mouse press then restores window focus before dispatching click.
    page.evaluate("""() => {
        const frame = document.createElement('iframe');
        frame.hidden = true;
        (document.querySelector('dialog[open]') || document.body).append(frame);
        frame.contentWindow.focus();
        window.focusRestored = false;
        window.addEventListener('focus', () => window.focusRestored = true, {once:true});
    }""")
    page.locator(selector).click()
    assert page.evaluate("window.focusRestored")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_focus_click_actions(tmp_path, browser, lang):
    path = tmp_path / "orders.yaml"
    path.write_text("""collect:
  a: {path: orders.csv, save_raw: raw.orders}
transform:
  paid: {from: a, filter: id > 0}
serve:
  sales.orders: {from: paid, mode: overwrite}
""")
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, lang) as page:
        calls = []
        page.on("request", lambda r: calls.append(r.url.split("/")[-1]))

        def click(selector, action):
            calls.clear()
            with page.expect_response("**/" + action) as response:
                focus_click(page, selector)
            assert response.value.ok
            assert calls.count(action) == 1

        click("#verify", "flow")
        page.locator("#report[open]").wait_for()
        click("#loadNow", "run")
        page.locator(".n.ok[data-k=publish]").wait_for()
        page.locator(".n[data-k=paid]").click()
        page.fill("#nm", "Paid orders")
        click("#save", "save")
        assert "Paid orders" in path.read_text()

        changed = path.read_text().replace("id > 0", "id > 1")
        path.write_text(changed)
        calls.clear()
        focus_click(page, "#go")
        page.get_by_text(i18n.strings(lang)["reviewAgain"], exact=False).wait_for()
        assert "run" not in calls
        page.click("#reviewed")
        calls.clear()
        focus_click(page, "#go")
        # The table loses a row which it has: asked, also for the file's change.
        with page.expect_response("**/run") as response:
            page.click("#saveAndRun")
        assert response.value.ok and calls.count("run") == 1
        assert path.read_text() == changed
        page.locator(".n.ok[data-k=publish]").wait_for()
        assert (
            page.locator(".n[data-k=publish] small span:last-child").inner_text()
            == "1" + i18n.strings(lang)["row"]
        )
        click("#transformOnly", "run")
        page.locator(".n.ok[data-k=publish]").click()
        with page.expect_download():
            focus_click(page, "#exportTable")
        page.locator(".sn:not(.cur)").first.click()
        click("#rb", "rollback")


@pytest.mark.parametrize("case", ["dirty", "deleted", "failed", "invalid"])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_focus_click_guard(tmp_path, browser, case, lang):
    with editor(tmp_path, browser, lang) as page:
        path = tmp_path / "orders.yaml"
        if case == "dirty":
            page.locator(".n[data-k=paid]").click()
            page.fill("#nm", "My draft")
            path.write_text(path.read_text() + "# external edit\n")
        elif case == "deleted":
            path.unlink()
        elif case == "invalid":
            path.write_text("invalid: [")
        else:
            page.route(
                "**/revision",
                lambda route: route.fulfill(json={"error": "Cannot read file"}),
            )
        before = path.read_bytes() if path.exists() else None
        calls = []
        page.on("request", lambda r: calls.append(r.url.split("/")[-1]))
        focus_click(page, "#save" if case == "dirty" else "#go")
        if case == "failed":
            page.get_by_text("Cannot read file").wait_for()
        else:
            page.locator("#conflict[open]").wait_for()
        assert not {"save", "run"}.intersection(calls)
        assert (path.read_bytes() if path.exists() else None) == before


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_snapshot_selection(tmp_path, browser, lang):
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text("""collect: {a: orders.csv}
serve:
  sales.orders: {from: a, mode: upsert, key: id}
""")
    source = tmp_path / "orders.csv"
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=publish]").click()
        for rows in ["1,10", "1,99", "1,777\n2,88"]:
            source.write_text("id,amount\n" + rows + "\n")
            with page.expect_response("**/run") as response:
                page.click("#go")
            assert "error" not in response.value.json()
            page.locator("#ins td").filter(
                has_text=rows.split(",")[1].splitlines()[0]
            ).first.wait_for()
            if rows == "1,99":
                page.click(".sn[data-s='0']")
                page.locator("#snapshotRows td", has_text="10").wait_for()
        for index in (0, 2, 1, 2, 0):
            page.click(f".sn[data-s='{index}']")
            chosen = page.locator("#ins")
            if index == 2:
                expect(chosen).to_contain_text("777")
            else:
                expect(chosen).not_to_contain_text("777")
            expect(page.locator("#ins .chain")).to_have_count(int(index == 2))
        with page.expect_download() as download:
            page.click("#exportTable")
        assert "1,10" in download.value.path().read_text()
        page.click("#verify")
        page.click("#closeReport")
        page.click(".sn[data-s='0']")
        expect(page.locator("#ins")).not_to_contain_text("777")
        page.click("#rb")
        page.locator(".sn.cur[data-s='0']").wait_for()
        page.click(".sn[data-s='2']")
        page.locator("#snapshotRows td", has_text="777").wait_for()
        page.reload()
        page.locator(".n[data-k=a]").click()
        assert i18n.strings(lang)["empty"] not in page.inner_text("#ins")
        page.locator(".n[data-k=publish]").click()
        page.locator("#snapshotRows td", has_text="10").wait_for()
        page.route("**/snapshot_rows", lambda route: route.abort())
        page.click(".sn[data-s='1']")
        page.get_by_text(i18n.strings(lang)["snapshotUnavailable"]).wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_warning_examples(tmp_path, browser, lang):
    t = i18n.strings(lang)
    (tmp_path / "orders.yaml").write_text("""collect: {a: a.csv, b: b.csv}
transform:
  joined: {join: [a, b], by: id, how: inner}
serve:
  sales.orders: {from: joined, mode: append, check: {unique: id}}
""")
    (tmp_path / "a.csv").write_text("id\n1\n3\n98765\n")
    (tmp_path / "b.csv").write_text("id\n1\n3\n")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        join = page.locator(".n.ok[data-k=joined]")
        join.click()
        warning = f"{t['dropped']} · 1{t['row']} · {t['exampleKeys']} · 98765"
        assert join.get_attribute("data-warning") == warning
        assert join.evaluate("e=>e.classList.contains('warned')")
        assert warning in join.get_attribute("title")
        assert warning in page.inner_text("#ins")
        page.click("#go")
        page.click("#confirmRestart")
        page.locator(".n.failed[data-k=verify]").wait_for()
        ran(page)
        page.reload()
        page.locator(".n.failed[data-k=verify]").click()
        text = page.inner_text("#ins")
        two = f"2{t['rows']}"
        assert f"{t['newFailures']} {two}" in text and f"{t['existing']} {two}" in text
        assert "[]" not in text and t["previewExamples"] in text
        preview(page, "verify")
        report = page.inner_text("#report .pvStep")
        assert t["previewExamples"] not in report
        assert t["newFailures"] in report
        assert "1, 3" in report or "3, 1" in report


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_review_reloaded_job_before_publish(tmp_path, browser, lang):
    path = tmp_path / "orders.yaml"
    path.write_text("""collect:
  a: {path: orders.csv, save_raw: raw.orders}
serve:
  sales.orders: {from: a, mode: overwrite}
""")
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        calls = []
        page.on("request", lambda r: calls.append(r.url.split("/")[-1]))
        later = []  # what was asked once a run had been sent
        page.on("request", lambda r: "run" in calls and later.append(r))

        def stopped(button, focus=False):
            calls.clear()
            if focus:
                focus_click(page, button)
            else:
                page.click(button)
            page.locator("#review").filter(has_text=t["reviewAgain"]).wait_for()
            assert not {"run", "save"}.intersection(calls)
            assert page.is_disabled("#go") and page.is_disabled("#transformOnly")
            page.click("#reviewed")

        def run(button):
            calls.clear()
            # After a run the page reads the file again. The read before the
            # run may still be finishing, so it has to be one sent after it.
            with page.expect_event(
                "requestfinished",
                lambda r: r.url.endswith("/revision") and r in later,
            ):
                with page.expect_response("**/run") as response:
                    page.click(button)
            data = response.value.json()
            assert "error" not in data
            page.locator(".n.ok[data-k=publish]").wait_for()
            assert calls.count("run") == 1
            return data["steps"]["publish"]["table"]

        path.write_text(path.read_text().replace("sales.orders", "sales.second"))
        stopped("#go", focus=True)
        assert "sales.second" in page.inner_text(".n[data-k=publish]")
        assert run("#go") == "sales.second"

        page.locator("#go:enabled").wait_for()
        frames(page)
        path.write_text(path.read_text() + "# external comment\n")
        stopped("#transformOnly")
        # Hold the post-run revision reply while layout changes and focus
        # returns. The earlier read must not swallow the focus check.
        layout = tmp_path / ".icebrewer/orders.yaml.positions.json"
        focused = False

        def revision(route):
            nonlocal focused
            response = route.fetch()
            if "run" in calls and not focused:
                focused = True
                layout.write_text('{"a":[120,26]}')
                page.evaluate("""() => {
                    const frame = document.createElement("iframe");
                    frame.hidden = true;
                    document.body.append(frame);
                    frame.contentWindow.focus();
                    window.focus();
                }""")
            route.fulfill(response=response)

        page.route("**/revision", revision)
        assert run("#transformOnly") == "sales.second"
        assert "# external comment" in path.read_text()
        page.locator("#review").filter(has_text=t["fileReloaded"]).wait_for()
        page.unroute_all(behavior="wait")
        assert page.is_disabled("#go")
        page.click("#reviewed")
        assert run("#go") == "sales.second"

        path.write_text(path.read_text().replace("sales.second", "sales.third"))
        page.click("#verify")
        page.locator("#previewReload").wait_for()
        assert "sales.third" in page.inner_text("#report .pvStep")
        path.write_text(path.read_text().replace("sales.third", "sales.fourth"))
        stopped("#loadNow")
        assert "sales.fourth" in page.inner_text(".n[data-k=publish]")
        assert run("#go") == "sales.fourth"


@pytest.mark.parametrize("lang,width", [("en", 1280), ("ko", 390)])
def test_new_job(tmp_path, browser, lang, width):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    from icebrewer import jobs

    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": width, "height": 844})
        page.click('a[href="/jobs"]')
        page.wait_for_selector("[data-file]")
        assert page.locator("[data-file] .ident").inner_text() == "orders"
        page.click("#newJob")
        page.fill("#jobName", "orders")
        page.get_by_text("orders-2.yaml", exact=True).wait_for()
        page.fill("#jobName", "주문")
        page.get_by_text("주문.yaml", exact=True).wait_for()
        page.click("#submitJob")
        page.locator(".wf").filter(has_text="주문").wait_for(state="attached")
        path = tmp_path / "주문.yaml"
        assert not path.exists() and not jobs.listing(tmp_path)
        assert page.is_disabled("#go") and page.is_disabled("#verify")
        page.locator(".lb").first.click()
        page.click("[data-t=file]")
        runs = []
        page.on(
            "request",
            lambda request: (
                runs.append(request.url) if request.url.endswith("/run") else None
            ),
        )
        page.click("#go")
        page.wait_for_selector('#ins [data-c="0"]:focus')
        assert not runs and not path.exists()
        assert i18n.strings(lang)["path"] in page.locator("#alert").inner_text()
        page.fill('#ins [data-c="0"]', "orders.csv")
        page.keyboard.press("Control+s")
        page.wait_for_url(lambda url: "&new" not in url)
        assert "orders.csv" in path.read_text()
        assert jobs.listing(tmp_path)[0]["name"] == "주문"


def test_unsaved_job_keyboard(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        page.click('a[href="/jobs"]')
        page.locator("#items tr").wait_for()
        page.get_by_role("button", name="New job", exact=True).press("Enter")
        page.locator("#jobName:focus").fill("draft")
        # Enter may arrive while the filename is still being checked.
        page.press("#jobName", "Enter")
        page.locator(".wf").filter(has_text="draft").wait_for(state="attached")
        page.locator(".lb").nth(1).click()
        page.click("[data-t=filt]")
        field = page.locator('#ins [data-c="0"]')
        assert not field.input_value() and field.get_attribute("placeholder")
        page.click("#del")
        # A new Join has no key of its own to edit until inputs are connected.
        page.locator(".lb").nth(1).click()
        page.click("[data-t=join]")
        assert page.locator("#combine [role=radio]").count() == 4
        assert not page.locator("#ins [data-c]").count()
        page.click("#del")
        page.click('a[href="/jobs"]')
        page.locator("#items tr").first.wait_for()
        assert not (tmp_path / "draft.yaml").exists()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_failed_preview_and_reread(tmp_path, browser, lang):
    t = i18n.strings(lang)
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve:\n  qa.out: {from: a, mode: upsert, key: id}\n"
    )
    source = tmp_path / "orders.csv"
    source.write_text("id,amount\n1,10\n")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.locator(".n.ok[data-k=publish]").wait_for()
        source.write_text("id,amount\n1,wrong\n")
        preview(page)
        error = page.inner_text("#previewErrors")
        assert "qa.out" in error and "amount" in error
        report = page.inner_text("#report")
        assert t["diffOptions"] not in report
        assert t["diffChanged"] not in report
        assert page.is_disabled("#loadNow")
        page.click("#closeReport")
        source.write_text("id,amount\n1,15\n")
        preview(page)
        assert not page.locator("#previewErrors").count()
        changed = page.locator("#report .pvRows td.changed")
        assert changed.inner_text().split() == ["10", "15"]
        assert page.inner_text("#readAgain") == t["readAgain"]
        assert page.is_visible("#readAgain")
        source.write_text("id,amount\n1,15\n2,20\n")
        with page.expect_response("**/run") as response:
            page.click("#loadNow")
        assert response.value.json()["results"]["publish"]["committed"] == 2


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_append_double_clicks(tmp_path, browser, lang):
    from playwright.sync_api import expect

    from icebrewer import storage

    path = tmp_path / "orders.yaml"
    path.write_text("""collect:
  a: {path: orders.csv, save_raw: raw.orders}
serve:
  qa.out: {from: a, mode: append}
""")
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, lang) as page:
        cdp = page.context.new_cdp_session(page)
        cat = storage.catalog(tmp_path)
        calls = []
        page.on("request", lambda r: calls.append(r.url.split("/")[-1]))

        def double(selector, delay):
            button = page.locator(selector)
            # These clicks do not wait, and a preview is still calculated at first.
            expect(button).to_be_enabled(timeout=60_000)
            button.scroll_into_view_if_needed()
            box = button.bounding_box()
            x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            for count in (1, 2):
                if count == 2:
                    page.wait_for_timeout(delay)
                for event in ("mousePressed", "mouseReleased"):
                    cdp.send(
                        "Input.dispatchMouseEvent",
                        dict(
                            type=event,
                            x=x,
                            y=y,
                            button="left",
                            clickCount=count,
                        ),
                    )

        delays = (20, 85, 200, 400)
        for i, delay in enumerate(delays):
            name = f"qa.replaced{i}"
            path.write_text(path.read_text().replace("qa.out", name))
            double("#go", delay)
            page.locator("#reviewed").wait_for()
            assert name in page.inner_text("#destinations")
            assert i18n.strings(lang)["append"] in page.inner_text("#destinations")
            assert page.is_disabled("#go") and page.is_disabled("#transformOnly")
            assert "run" not in calls and not cat.table_exists(name)
            path.write_text(path.read_text().replace(name, "qa.out"))
            page.click("#verify")
            page.locator("#report[open]").wait_for()
            if i + 1 < len(delays):
                page.click("#closeReport")
                assert page.is_disabled("#go")
                page.click("#reviewed")

        expected = 0
        page.on("dialog", lambda dialog: dialog.accept())

        def once(selector, delay, action="run"):
            nonlocal expected
            calls.clear()
            with page.expect_response("**/" + action) as response:
                double(selector, delay)
                if action == "run" and expected and selector != "#transformOnly":
                    page.click("#confirmRestart")
            assert "error" not in response.value.json()
            page.wait_for_timeout(100)
            for _ in range(200):  # The list answers before the run ends.
                if action == "run" or not turns.look()["running"]:
                    break
                page.wait_for_timeout(50)
            assert calls.count(action) == 1 and "delete" not in calls
            assert "line" not in calls  # Stop is where Run was.
            expected += 1
            table = cat.load_table("qa.out")
            assert table.scan().count() == expected * 2
            assert len(table.snapshots()) == expected

        for selector in ("#loadNow", "#go", "#transformOnly"):
            for delay in delays:
                if selector == "#loadNow" and expected:
                    page.click("#verify")
                    page.locator("#report[open]").wait_for()
                once(selector, delay)
        path.write_text(path.read_text().replace("orders.csv", "gone.csv"))
        page.click('a[href="/jobs"]')
        page.locator("#versionHint").wait_for()
        assert page.inner_text("#versionHint") == i18n.strings(lang)["registeredRun"]
        for width in (390, 720, 1280):
            page.set_viewport_size({"width": width, "height": 844})
            button = page.locator('#items [data-op="start"]')
            button.wait_for()
            row = page.locator('#items tr[data-id="orders"]')
            reply(
                page,
                "**/list",
                lambda body: body["jobs"][0].update(
                    last=dict(
                        status="running",
                        started=datetime.now(timezone.utc).isoformat(),
                        current="a" * 100,
                        completed=1,
                        total=3,
                    )
                ),
            )
            list_again(page)
            row.locator(".state.running").wait_for()
            part = page.locator("#items tr.part").first
            assert part.inner_text().strip() == i18n.strings(lang)["running"]
            page.unroute("**/list")
            list_again(page)
            row.locator(".state.running").wait_for(state="detached")
            # A run's counts and times change the columns' widths, so the list is
            # held still: only a click may move the button here.
            listed = []

            def same(route):
                if not listed:
                    listed.append(route.fetch().json())
                route.fulfill(json=listed[0])

            page.route("**/list", same)
            list_again(page)
            before = button.bounding_box()
            for delay in (*delays, 250):
                once('#items [data-op="start"]', delay, "start")
                assert button.bounding_box() == before
            page.unroute("**/list")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_compact_header_and_dependent_position(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n2,20\n")
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 390, "height": 844})
        page.click("#go")
        page.locator(".n.ok[data-k=publish]").wait_for()
        assert page.is_visible(".wf") and "Order import" in page.inner_text(".wf")
        assert page.is_visible("#st") and i18n.strings(lang)[
            "success"
        ] in page.inner_text("#st")
        assert page.locator(".top").evaluate("(e) => e.scrollWidth <= e.clientWidth")
        page.set_viewport_size({"width": 1280, "height": 800})
        first = page.locator(".n[data-k=paid]")
        first.click()

        def place_of_paid():
            paid = steps(page)["paid"]
            return paid["x"], paid["y"]

        # Fit adjusts the displayed spacing as the graph grows. The input's
        # graph coordinates must stay fixed across that change.
        original = place_of_paid()
        page.locator(".lb").nth(1).click()
        page.click("[data-t=join]")
        assert place_of_paid() == original
        assert page.evaluate("""() => {
          // The flow runs from left to right.
          const left = k => parseFloat(document.querySelector('.n[data-k='+k+']').style.left);
          return left('joined') > left('paid') + 46;
        }""")


def test_held_activation_keys(tmp_path, browser):
    from icebrewer import storage

    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve:\n  qa.out: {from: a, mode: append}\n"
    )
    (tmp_path / "orders.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, "en") as page:
        calls = []
        page.on("request", lambda r: calls.append(r.url.split("/")[-1]))
        page.on("dialog", lambda dialog: dialog.accept())
        for button, op in (("#go", "run"), ('#items [data-op="start"]', "start")):
            if op == "start":
                page.click('a[href="/jobs"]')
            for key in ("Enter", "Space"):
                calls.clear()
                page.focus(button)
                with page.expect_response("**/" + op):
                    page.keyboard.down(key)
                    if key == "Space":
                        page.keyboard.down(key)
                        page.keyboard.up(key)
                        if op == "run":
                            page.click("#confirmRestart")
                if key == "Enter":
                    page.focus(button)
                    page.keyboard.down(key)
                    page.keyboard.up(key)
                page.wait_for_timeout(150)
                if op == "start":
                    page.locator("#items tr[data-state=success]").wait_for()
                assert calls.count(op) == 1 and "line" not in calls
        assert storage.catalog(tmp_path).load_table("qa.out").scan().count() == 4


def test_double_click_export_restore_and_delete(tmp_path, browser):
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n2,20\n")
    with editor(tmp_path, browser, "en") as page:
        for value in (10, 15):
            (tmp_path / "orders.csv").write_text(f"id,amount\n1,{value}\n2,20\n")
            with page.expect_response("**/run"):
                page.click("#go")
        page.locator(".n.ok[data-k=publish]").click()
        calls = []
        page.on("request", lambda r: calls.append(r.url.split("/")[-1]))

        def double(selector):
            page.locator(selector).scroll_into_view_if_needed()
            box = page.locator(selector).bounding_box()
            for count in (1, 2):
                page.mouse.move(box["x"] + 10, box["y"] + 10)
                page.mouse.down(click_count=count)
                page.mouse.up(click_count=count)
                page.wait_for_timeout(200)

        with page.expect_download():
            double("#exportTable")
        assert calls.count("export") == 1
        page.locator(".sn:not(.cur)").first.click()
        # The page asks for the revision first, so the move goes out later.
        with page.expect_response("**/rollback"):
            double("#rb")
        assert calls.count("rollback") == 1
        page.click('a[href="/jobs"]')
        dialogs = []

        def cancel(dialog):
            dialogs.append(dialog.message)
            dialog.dismiss()

        page.on("dialog", cancel)
        page.click("#items .more")
        page.keyboard.press("Escape")
        assert page.locator("#items .more:focus").count() == 1
        page.keyboard.press("Enter")
        double('#items [data-op="delete"]')
        assert len(dialogs) == 1 and "delete" not in calls


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("origin", ["editor", "jobs", "cli"])
def test_refuse_duplicate_append(tmp_path, browser, lang, origin, monkeypatch):
    from icebrewer import jobs, storage

    setup = """
from icebrewer import engine, turns
from pathlib import Path
import time
turns.spare = lambda: 64 << 30  # Whatever else runs on this computer.
original = engine.transform
def slow(*a, **kw):
    if not Path("pause").exists():
        return original(*a, **kw)
    Path("started").touch()
    for _ in range(600):
        if Path("release").exists():
            return original(*a, **kw)
        time.sleep(.05)
    raise TimeoutError()
engine.transform = slow
"""
    path = tmp_path / "orders.yaml"
    path.write_text("""collect:
  a: {path: orders.csv, save_raw: raw.orders}
transform:
  valid: {from: a, filter: id > 0}
serve:
  qa.out: {from: valid, mode: append}
""")
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    jobs.apply(tmp_path, path)
    other = tmp_path / "other.yaml"
    other.write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: append}}\n"
    )
    jobs.apply(tmp_path, other)
    line = tmp_path / "line"
    line.mkdir(mode=0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(line))
    budget.choose("custom", 4 << 30, 2)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang, setup) as first:
        # A busy machine can take far longer than usual to answer.
        first.set_default_timeout(60_000)

        def tab(route):
            page = first.context.new_page()
            page.set_default_timeout(60_000)
            page.goto(first.url.rstrip("/") + route)
            page.wait_for_selector("#items tr" if route == "/jobs" else ".n")
            return page

        run = tab("/?job=orders")
        transform = tab("/")
        preview = tab("/")
        preview.click("#verify")
        preview.wait_for_selector("#report[open]")
        listing = tab("/jobs")
        other_tab = tab("/?job=other")
        # These tabs must click before they learn about the run: one that has
        # polled it hides Run or disables Start. Hold their polls back.
        polls = {run: "**/progress", transform: "**/progress", preview: "**/progress"}
        polls[listing] = "**/list"
        for page, poll in polls.items():
            page.route(poll, lambda route: route.abort())
        (tmp_path / "pause").touch()
        start = '[data-op="start"][data-id="orders"]'
        proc = None
        try:
            if origin == "editor":
                first.click("#go")
            elif origin == "jobs":
                first.goto(listing.url)
                first.click(start)
            else:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        setup + "\nfrom icebrewer.cli import main; main()",
                        "run",
                        "orders",
                    ],
                    cwd=tmp_path,
                    env=dict(
                        os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])
                    ),
                )
            # A CLI process can take seconds to start. It either reaches the
            # transform or exits, so wait for one of those.
            while proc and proc.poll() is None and not (tmp_path / "started").exists():
                first.wait_for_timeout(30)
            for _ in range(1000):
                if (tmp_path / "started").exists():
                    break
                first.wait_for_timeout(30)
            assert (tmp_path / "started").exists()
            for page, button in [
                (run, "#go"),
                (transform, "#transformOnly"),
                (preview, "#loadNow"),
                (listing, start),
            ]:
                page.bring_to_front()
                with page.expect_response(
                    "**/start" if page == listing else "**/run", timeout=60_000
                ) as response:
                    page.click(button)
                assert response.value.json()["error"] == t["jobRunning"]
                page.unroute(polls[page])
                # Poll now instead of at the next interval.
                page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
                if page == listing:
                    page.locator("#error").filter(has_text=t["jobRunning"]).wait_for()
                    page.locator('tr[data-id="orders"] .result').filter(
                        has_text=t["running"]
                    ).wait_for()
                else:
                    page.locator("#live progress").wait_for()
                    assert t["jobRunning"] in page.inner_text("#alert")
            assert len(jobs.logs(tmp_path, "orders")) == 1
            if origin != "cli":
                # There is room for two, so another job need not wait.
                other_tab.bring_to_front()
                with other_tab.expect_response("**/run") as result:
                    other_tab.click("#go")
                assert "error" not in result.value.json()
                assert jobs.logs(tmp_path, "other")[0]["status"] == "success"
                assert jobs.logs(tmp_path, "orders")[0]["status"] == "running"
        finally:
            (tmp_path / "release").touch()
            if proc:
                assert proc.wait(timeout=60) == 0
            for _ in range(600):
                if not turns.look()["running"]:
                    break
                first.wait_for_timeout(50)
        table = storage.catalog(tmp_path).load_table("qa.out")
        assert table.scan().count() == (2 if origin == "cli" else 4)
        assert [r["status"] for r in jobs.logs(tmp_path, "orders")] == ["success"]
        run.bring_to_front()
        run.wait_for_selector("#go:enabled")
        with run.expect_response("**/run") as result:
            run.click("#go")
            run.click("#confirmRestart")
        assert "error" not in result.value.json()
        assert len(jobs.logs(tmp_path, "orders")) == 2


_PAUSE_FIRST = """
import time
from icebrewer import engine
transform = engine.transform
def pause(step, inputs, *args, **kwargs):
    if "orders" in inputs or "orders_0" in inputs:
        time.sleep(2)
    return transform(step, inputs, *args, **kwargs)
engine.transform = pause
"""


def test_card_slots_and_positions(tmp_path, browser):
    source = tmp_path / "orders.csv"
    source.write_text("id,amount\n1,10\n2,20\n")
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1440, "height": 900})

        def positions():
            # As drawn on the canvas: the line a run adds below the screen
            # may move the whole flow, not a step within it.
            return page.locator(".n, .n b, .n small span:first-child").evaluate_all(
                "els => els.map(e => {const r=e.getBoundingClientRect(),"
                " c=document.getElementById('cv').getBoundingClientRect();"
                " return [Math.round(r.x-c.x),Math.round(r.y-c.y)]})"
            )

        paid = page.locator(".n[data-k=paid]")
        assert "SQL amount > 0" in paid.inner_text()
        assert "SELECT * FROM orders" in paid.get_attribute("title")
        assert "SQL" in paid.get_attribute("aria-label")
        assert page.locator('.n use[href="#kind-file"]').count() == 1
        page.click("#verify")
        page.wait_for_selector("#report[open]")
        assert not page.locator(".n .written").count()
        page.click("#closeReport")
        page.reload()
        page.wait_for_selector(".n")
        initial = positions()
        page.click("#go")
        page.wait_for_selector(".n .written")
        assert positions() == initial
        page.reload()
        page.wait_for_selector(".n.ok")
        assert not page.locator(".n .written").count()
        with page.expect_response("**/run"):
            page.click("#go")
        page.wait_for_selector(".n.ok")
        assert not page.locator(".n .written").count()
        source.unlink()
        page.click("#go")
        page.wait_for_selector("#repair")
        assert positions() == initial
        assert page.locator(".n.failed .cross").count() == 1
        assert not page.locator(".n .working, .n .written").count()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_stations(tmp_path, browser, lang):
    path = tmp_path / "orders.csv"
    path.write_text("id,amount\n1,10\n2,20\n")
    with editor(tmp_path, browser, lang, _PAUSE_FIRST) as page:
        page.set_viewport_size({"width": 390, "height": 844})
        page.emulate_media(reduced_motion="reduce")
        assert page.locator(".n .station").count() == 4
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#go")
        page.wait_for_selector(".n.running")
        # The source step can show as running first. Wait for the paused step after it.
        page.locator(".n.waiting").nth(2).wait_for(state="detached")
        page.wait_for_selector(".n.running")
        assert page.locator('.n.running use[href="#art-bear"]').count() == 1
        assert page.locator(".n.waiting").count() == 2
        assert (
            page.locator(".n.waiting small span:last-child").all_inner_texts()
            == [i18n.strings(lang)["waiting"]] * 2
        )
        assert page.evaluate("""() => [...document.querySelectorAll('.scene *')]
          .every(e=>getComputedStyle(e).animationName==='none')""")
        for control in ("#verify", "#more", "#go", ".lb i", ".pt", ".pl"):
            assert not page.locator(control).first.is_visible()
        page.wait_for_selector(".n.ok .station.written", state="attached")
        assert page.locator(".n.ok").count() == 4
        path.unlink()
        page.click("#go")
        page.wait_for_selector("#repair")
        assert page.locator(".failed[data-k=orders]").count() == 1
        assert page.locator(".n.blocked").count() == 3
        assert page.locator(".n.blocked .tile:visible").count() == 3
        assert "orders.csv" in page.inner_text("#ins")
        assert "orders.csv" not in page.inner_text("#alert")
        assert (
            page.inner_text(".n.failed small span:last-child")
            != i18n.strings(lang)["failed"]
        )
        page.click("#repair")
        assert page.locator("#ins [data-c]").first.is_visible()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_cards_write_large_row_counts(tmp_path, browser, lang):
    rows = i18n.strings(lang)["rows"]
    with editor(tmp_path, browser, lang) as page:
        (tmp_path / "orders.csv").write_text("order_id,amount,status\n1,5,paid\n")
        run_says(page, {"orders": {"rows": 12400000}, "paid": {"rows": 1234567890}})
        for key, written, did in (
            ("orders", "12,400,000", ""),
            ("paid", "1,234,567,890", " +1,222,167,890"),
        ):
            card = page.locator(f".n[data-k={key}] small span:last-child")
            assert card.text_content() == written + rows + did


KINDS = ["file", "db", "ice", "split", "embed", "filt", "cols", "union", "join"]
KINDS += ["agg", "dd", "sql", "chk", "load"]


def test_every_kind_has_its_picture_and_a_failed_one(tmp_path, browser):
    from test_editor_history import JOB, files

    files(tmp_path)
    (tmp_path / "orders.yaml").write_text(JOB)
    with editor(tmp_path, browser, "en") as page:
        found = keys(page)
        pictures = {
            key: page.locator(f".n[data-k='{key}'] .station use:not(.shape)").get_attribute(
                "href"
            )
            for key in found
        }
        assert set(pictures.values()) == {f"#kind-{kind}" for kind in KINDS}
        # Without its text the run ends before it needs a model.
        (tmp_path / "a.txt").unlink()
        run_says(page, {key: {"status": "failed", "error": "x"} for key in found}, unwired=True)
        art = page.locator("#cv .n .station use:not(.shape)")
        assert art.count() == len(found)
        assert art.evaluate_all(
            "all => all.every(a => a.getAttribute('href') === '#kind-error' &&"
            " a.getBBox().width > 0)"
        )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_station_errors_and_inline_database(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        initial = page.url
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator(".lb").first.click()
        page.click("[data-t=db]")
        page.select_option('#ins select[data-c="0"]', "+")
        page.set_viewport_size({"width": 1280, "height": 800})
        page.locator("#ins #address").fill("postgresql://reader@localhost/orders")
        source = page.locator(".n[data-k=orders]")
        source.hover()
        assert source.evaluate("n=>getComputedStyle(n,'::before').content") == "none"
        assert source.evaluate("n=>getComputedStyle(n).boxShadow") == "none"
        assert page.locator(".n.s").count() == 1
        assert page.locator(".n.s").get_attribute("data-k") == "database"
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#ins #name").fill("local_dbx")
        page.locator("#ins #name").press("End")
        page.locator("#ins #name").press("Backspace")
        assert page.input_value("#ins #name") == "local_db"
        page.route("**/connections", lambda route: route.fulfill(json={}))
        page.locator("#ins #save").click()
        page.wait_for_selector('#ins select[data-c="0"]')
        assert page.input_value('#ins select[data-c="0"]') == "local_db"
        assert page.url == initial
        page.click("#switchView")
        assert page.is_visible("#overview")
        assert page.locator(".n").count() == 5


@pytest.mark.parametrize("count", [200, 1000])
def test_fixed_height_workflow(tmp_path, browser, count):
    size = (count - 2) // 2
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n"
        + "".join(f"  orders_{i}: orders.csv\n" for i in range(size))
        + "transform:\n"
        + "".join(
            f"  paid_{i}: {{from: orders_{i}, filter: amount > 0}}\n"
            for i in range(size)
        )
        + "  combined: {union: ["
        + ", ".join(f"paid_{i}" for i in range(size))
        + "]}\nserve:\n  sales.all_orders: {from: combined, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en", _PAUSE_FIRST) as page:
        page.click("#switchView")
        assert page.locator(".cells button").count() == count
        page.fill("#findStep", "bined")
        page.press("#findStep", "Enter")
        assert page.is_visible(".n.s[data-k=combined]")
        assert zoom(page) == pytest.approx(1)
        page.keyboard.press("Escape")
        assert page.is_visible("#overview")
        assert page.locator('.cells [aria-pressed="true"]').count() == 1
        page.fill("#findStep", "")
        if count == 200:
            page.click("#go")
            page.wait_for_selector(".cells .running[data-step=paid_0]", timeout=60_000)
            assert "paid_0" in page.inner_text("#delays")
            page.wait_for_selector(
                '.cells .station.written', state="attached", timeout=60_000
            )
            page.click(".cells button:has(.station.written)")
            # The cube can appear before the run ends, while the live panel
            # still stands in for the inspector.
            page.locator("#ins:visible", has_text="sales.all_orders").wait_for()
            assert page.inner_text("#longest")
        page.click("#switchView")
        assert page.is_visible("#vw")
        if count == 1000:
            page.click("#switchView")
            running_run(page, running=8, total=1000)
            page.locator(".cells .running").nth(7).wait_for()
            assert page.locator(".cells .running").count() == 8
            assert page.locator('.workbench use[href="#art-bear"]').count() == 5
            assert "+3 more" in page.inner_text("#overview")
            page.set_viewport_size({"width": 390, "height": 844})
            page.locator("#overview", has_text="+7 more").wait_for()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def running_run(page, running=None, total=None):
    """The server says that a run is going on, in which the first steps run and
    the others wait."""
    asked = []

    def answer(sent):
        keys = list(sent.request.post_data_json["steps"])
        asked.append(1)
        count = len(keys) if running is None else running
        states = {
            key: {
                "title": key,
                "status": "running" if i < count else "waiting",
                # Another answer each time, so that the page draws it again.
                "duration": len(asked),
            }
            for i, key in enumerate(keys)
        }
        run = dict(
            run_id="0" * 32, status="running", steps=states, duration=len(asked),
            total=total or len(keys), completed=0,
        )
        sent.fulfill(json=dict(run=run, same_version=True, run_date=None))

    page.route("**/progress", answer)


def test_a_running_join_or_union_has_one_bear(tmp_path, browser):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv, b: orders.csv}\n"
        "transform: {j: {join: [a, b], by: id}, u: {union: [a, b]}}\n"
        "serve: {qa.j: {from: j, mode: overwrite}, qa.u: {from: u, mode: overwrite}}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        running_run(page)
        page.locator(".n.running[data-k=u]").wait_for()
        for key in ("j", "u"):
            art = page.locator(f'.n.running[data-k={key}] use[href="#art-bear"]')
            assert art.count() == 1, key


_SLOW_JOIN = """
import time
from icebrewer import engine
read = engine.files.read
def pause(*args):
    time.sleep(2)
    return read(*args)
engine.files.read = pause
transform = engine.transform
def joining(*args):
    time.sleep(2)
    return transform(*args)
engine.transform = joining
"""


_HELD = """
import pathlib
def until_seen(path, then):
    def held(*args):
        for _ in range(1200):
            if pathlib.Path(path).exists():
                break
            time.sleep(0.05)
        return then(*args)
    return held
engine.files.read = until_seen({reading!r}, engine.files.read)
engine.transform = until_seen({joining!r}, engine.transform)
"""


def choose_key(page, field, name):
    page.locator(f'[data-f="{field}"]').press("Enter")
    search = page.locator(f'[data-f="{field}:search"]:focus')
    search.fill(name)
    page.locator(f'#combine .sfOption[data-name="{name}"]').wait_for()
    search.press("Enter")


def join_project(root):
    (root / "east.csv").write_text("id,amount\n1,10\n")
    (root / "west.csv").write_text("id,region\n1,west\n")
    (root / "orders.yaml").write_text("""name: Regional sales
collect:
  east: east.csv
  west: west.csv
transform:
  both: {join: [east, west], by: missing, how: left}
serve:
  qa.one: {from: east, mode: append}
  qa.two: {from: west, mode: overwrite}
  qa.all: {from: both, mode: overwrite}
""")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_partial_run_and_resume_controls(tmp_path, browser, lang):
    from icebrewer import storage

    t = i18n.strings(lang)
    join_project(tmp_path)
    # The page reads the progress once a second or later, so a slow answer can miss
    # a state which lasts two seconds. Each holds until it has been seen.
    reading, joining = tmp_path / "reading-seen", tmp_path / "joining-seen"
    held = _SLOW_JOIN + _HELD.format(reading=str(reading), joining=str(joining))
    with editor(tmp_path, browser, lang, held) as page:
        page.set_default_timeout(60_000)
        with page.expect_response("**/run") as response:
            page.click("#go")
            page.wait_for_selector(".n.running[data-k=west]")
            waiting = page.locator(".n.waiting[data-k=both]")
            assert waiting.locator('use[href="#kind-join"]').count() == 1
            assert t["waitInputs"].format(ready=0, total=2) in waiting.inner_text()
            page.click(".n[data-k=both]")
            assert all(k in page.inner_text("#live") for k in ("east", "west"))
            reading.touch()
            page.wait_for_selector(".n.running[data-k=both]")
            # Independent loads may still be running beside this Join.
            assert (
                page.locator('.n.running[data-k=both] use[href="#art-bear"]').count()
                == 1
            )
            joining.touch()
        data = response.value.json()
        assert data["status"] == "partial"
        run_id = data["runs"][0]["run_id"]
        page.wait_for_selector("#repair.p")
        assert page.locator("#outcome").bounding_box()["height"] >= 48
        assert t["loadedSummary"].format(loaded=2, total=3) in page.inner_text(
            "#outcome"
        )
        assert page.locator('.n.ok .station.written').count() == 2
        assert page.locator(".n.blocked").count() == 1
        page.click("#repair")
        choose_key(page, "k0:0", "id")
        assert page.is_visible("#resumeRun.p") and page.is_visible("#repair")
        page.click("#restartRun")
        page.wait_for_selector("#appendConfirm[open]")
        assert t["appendRestart"].format(tables="qa.one") == page.inner_text(
            "#appendRisk"
        )
        page.click("#cancelRestart")
        assert storage.catalog(tmp_path).load_table("qa.one").scan().count() == 1
        page.click("#restartRun")
        with page.expect_response("**/run") as resumed:
            page.click("#preferResume")
        result = resumed.value.json()
        assert result.get("status") == "success", result.get("error")
        assert result["runs"][0]["run_id"] == run_id
        assert storage.catalog(tmp_path).load_table("qa.one").scan().count() == 1
        page.wait_for_selector(".n.already")
        assert page.locator(".n.already").count() >= 2
        assert not page.is_visible("#outcome")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_resume_refusal_and_restart(tmp_path, browser, lang):
    t = i18n.strings(lang)
    join_project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/run") as first:
            page.click("#go")
        page.wait_for_selector("#resumeRun:enabled")
        run_id = first.value.json()["runs"][0]["run_id"]
        (tmp_path / "east.csv").write_text("id,amount\n1,20\n")
        with page.expect_response("**/run") as refused:
            page.click("#resumeRun")
        assert refused.value.json()["resume_refusal"] == "source_changed"
        page.wait_for_selector("#resumeRun:disabled")
        assert t["resumeSource"] in page.inner_text("#resumeReason")
        assert page.locator(".n.blocked").count() == 1
        assert page.locator('.n.ok .station.written').count() == 2
        assert page.is_visible("#repair")
        page.reload()
        page.wait_for_selector("#resumeRun:disabled")
        assert t["resumeSource"] in page.inner_text("#resumeReason")
        page.set_viewport_size({"width": 390, "height": 844})
        page.click("#switchView")
        page.wait_for_selector("#overview")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        # The buttons of the left rail are part of the bar here: left in their
        # places they would lie over the screen, on the buttons of the run too.
        bar = page.locator(".top").bounding_box()
        for own in ("#gear", "#railLogs"):
            box = page.locator(own).bounding_box()
            assert bar["y"] <= box["y"]
            assert box["y"] + box["height"] <= bar["y"] + bar["height"]
        for code, key in [
            ("source_changed", "resumeSource"),
            ("newer_run", "resumeNewer"),
            ("upstream_changed", "resumeUpstream"),
            ("kept_data_missing", "resumeMissing"),
            ("expired", "resumeExpired"),
            ("not_kept", "resumeSize"),
        ]:
            reply(
                page,
                "**/open",
                lambda body, code=code: body["runs"][0].update(
                    resume={"available": False, "reason": code}
                ),
            )
            page.reload()
            page.locator("#resumeReason", has_text=t[key]).wait_for()
            page.unroute("**/open")
        page.click("#restartRun")
        page.wait_for_selector("#appendConfirm[open]")
        assert not page.is_visible("#preferResume")
        with page.expect_response("**/run") as restarted:
            page.click("#confirmRestart")
        assert restarted.value.json()["runs"][0]["run_id"] != run_id


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_parallel_settings(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        page.goto(page.url.split("?")[0] + "connections")
        page.wait_for_selector("#parallelMode")
        assert page.input_value("#parallelMode") == "auto"
        page.select_option("#parallelMode", "custom")
        page.fill("#parallelValue", "3")
        with page.expect_request("**/parallel") as req:
            page.click("#saveParallel")
        assert req.value.post_data_json["value"] == 3
        assert req.value.post_data_json["revision"]
        page.locator("#parallelStatus").filter(
            has_text=i18n.strings(lang)["saved"]
        ).wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_job_running_then_partial(tmp_path, browser, lang):
    t = i18n.strings(lang)
    join_project(tmp_path)
    # The run holds its join until the jobs page has shown it running: a slow
    # answer can bring that page's list after the run has ended.
    seen = tmp_path / "running-seen"
    held = _SLOW_JOIN + _HELD.format(reading=str(tmp_path), joining=str(seen))
    with editor(tmp_path, browser, lang, held) as page:
        page.click("#go")
        page.wait_for_selector(".n.running")
        listing = page.context.new_page()
        listing.set_viewport_size({"width": 390, "height": 844})
        listing.goto(page.url.split("?")[0] + "jobs")
        live = listing.locator('tr[data-id="orders"]')
        live.locator(".state.running").wait_for()
        assert live.locator('[data-line="stop"]').inner_text() == t["lineStop"]
        seen.touch()
        live.locator(".state.partial").wait_for(timeout=60_000)
        assert listing.inner_text(".fix:visible") == t["fixStep"]
        assert listing.inner_text("#attention b") == "1"
        # A run which loaded in part goes on from its row.
        assert live.locator(".run").inner_text() == t["resumeJob"]
        assert t["loadedSummary"].format(loaded=2, total=3) in listing.inner_text(
            "#items"
        )
        assert listing.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_station_scale_and_drag(tmp_path, browser):
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.wait_for_timeout(150)
        node = page.locator(".n[data-k=paid]")
        assert node.bounding_box()["height"] == pytest.approx(84 * zoom(page), abs=0.1)
        for button in (None, "#zo", "#zi"):
            if button:
                page.click(button)
            before = node.bounding_box()
            # A step is taken by its shape.
            x = before["x"] + before["width"] / 2
            y = before["y"] + 30
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + 24, y, steps=5)
            page.mouse.up()
            assert node.bounding_box()["x"] == pytest.approx(before["x"] + 24, abs=2)
            node.locator(".out").click()
            page.wait_for_selector('[role="menu"]')
            page.keyboard.press("Escape")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_restart_ignores_unpublished_append(tmp_path, browser, lang):
    join_project(tmp_path)
    path = tmp_path / "orders.yaml"
    path.write_text(
        path.read_text()
        .replace("mode: append", "mode: overwrite")
        .replace("from: both, mode: overwrite", "from: both, mode: append")
    )
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        initial = page_job(page)
        panel = page.locator("#vw").bounding_box()
        first = page.locator(".n[data-k=east]").bounding_box()
        last = page.locator(".n[data-k=publish]").bounding_box()
        # The whole flow is in sight, from the first source to the last table.
        assert first["x"] >= panel["x"]
        assert last["x"] + last["width"] <= panel["x"] + panel["width"]
        page.set_viewport_size({"width": 1200, "height": 690})
        page.click("#zf")
        assert page_job(page) == initial
        page.click("#go")
        page.wait_for_selector("#restartRun:enabled")
        with page.expect_response("**/run") as response:
            page.click("#restartRun")
        assert response.value.json()["status"] == "partial"
        assert not page.is_visible("#appendConfirm")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_cli_warns_only_for_published_append(tmp_path, lang, monkeypatch, capsys):
    from icebrewer import cli

    join_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys, "argv", ["icebrewer", "run", "orders.yaml", "--lang", lang]
    )
    with pytest.raises(SystemExit):
        cli.main()
    warning = i18n.strings(lang)["appendRestart"].format(tables="qa.one")
    text = capsys.readouterr().err
    assert warning in text and "--resume" in text


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_minimum_after_refusal_and_reopen(tmp_path, browser, lang):
    t = i18n.strings(lang)
    path = tmp_path / "orders.csv"
    path.write_text("id\n1\n2\n3\n")
    (tmp_path / "orders.yaml").write_text("""collect:
  orders: orders.csv
serve:
  sales.active: {from: orders, mode: append}
  sales.totals: {from: orders, mode: overwrite, check: {min_rows: 9}}
""")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.wait_for_selector("#resumeRun:enabled")
        path.write_text("id\n1\n")
        with page.expect_response("**/run") as refused:
            page.click("#resumeRun")
        assert refused.value.json()["resume_refusal"] == "source_changed"
        for reload in (False, True):
            if reload:
                page.reload()
            page.wait_for_selector("#resumeRun:disabled")
            assert t["minRowsBrief"].format(n=9, actual=3) in page.inner_text(
                ".n.failed"
            )
            assert t["tooSmall"].format(n=9, actual=3) in page.inner_text("#ins .error")
            assert t["resumeSource"] in page.inner_text("#resumeReason")


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize(
    "entry", ["preview", "transform", "keyboard", "retry", "restart", "refused"]
)
def test_append_resume_after_preview(tmp_path, browser, lang, entry):
    from playwright.sync_api import expect

    from icebrewer import storage

    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    # Saved raw data pins a snapshot, so exercise file-change refusal without it.
    source = (
        "orders.csv" if entry == "refused" else "{path: orders.csv, save_raw: raw.copy}"
    )
    (tmp_path / "orders.yaml").write_text(
        f"collect:\n  orders: {source}\n"
        """serve:
  qa.a: {from: orders, mode: append}
  qa.b: {from: orders, mode: append, check: {min_rows: 19}}
"""
    )
    with editor(tmp_path, browser, lang) as page:
        # A busy machine can take far longer than usual to answer.
        page.set_default_timeout(60_000)
        with page.expect_response("**/run") as first:
            page.click("#go")
        run_id = first.value.json()["runs"][0]["run_id"]
        page.click("#repair")
        minimum = page.locator('#ins [data-c="1"]')
        assert minimum.evaluate("el=>el===document.activeElement")
        minimum.fill("1")
        minimum.press("Tab")
        assert i18n.strings(lang)["editedPending"] in page.inner_text("#priorError")
        assert "19" in page.inner_text("#priorError")
        page.click("#verify")
        page.click("#loadNow")
        page.wait_for_selector("#appendConfirm[open]")
        if entry == "restart":
            page.click("#cancelRestart")
            assert page.evaluate("document.activeElement.id") == "resumeRun"
            page.click("#restartRun")
            # The dialog opens only after the risk check returns.
            page.wait_for_selector("#appendConfirm[open]")
            page.keyboard.press("Escape")
            assert page.evaluate("document.activeElement.id") == "restartRun"
            page.keyboard.press("Enter")
            page.wait_for_selector("#appendConfirm[open]")
        if entry in ("retry", "restart"):
            page.route("**/run", lambda route: route.abort(), times=1)
            page.click("#preferResume")
            # An older message must not stand in for this request's failure.
            failure = i18n.strings(lang)["serverDown"]
            page.locator("#alert").filter(has_text=failure).wait_for()
            for control in ("#resumeRun", "#restartRun"):
                page.wait_for_selector(control + ":enabled")
            expected = "restartRun" if entry == "restart" else "resumeRun"
            # The dialog gives the focus back to Preview before the page moves it.
            expect(page.locator("#" + expected)).to_be_focused()
        if entry == "refused":
            (tmp_path / "orders.csv").write_text("id\n1\n2\n3\n")
            with page.expect_response("**/run") as refused:
                page.click("#preferResume")
            assert refused.value.json()["resume_refusal"] == "source_changed"
            page.wait_for_selector("#resumeRun:disabled")
            assert i18n.strings(lang)["resumeSource"] in page.inner_text(
                "#resumeReason"
            )
            assert page.is_enabled("#restartRun")
            return
        if entry in ("transform", "keyboard"):
            page.click("#cancelRestart")
            for control in ("#resumeRun", "#restartRun"):
                assert page.is_visible(control) and page.is_enabled(control)
            minimum.press("End")
            minimum.press("0")
            minimum.press("ControlOrMeta+z")
            assert minimum.input_value() == "1"
            if entry == "transform":
                page.click("#transformOnly")
            else:
                page.press("#restartRun", "Enter")
                page.wait_for_selector("#appendConfirm[open]")
        with page.expect_response("**/run") as resumed:
            if entry in ("retry", "restart"):
                page.click("#resumeRun")
            elif entry == "keyboard":
                page.press("#preferResume", "Space")
            else:
                page.click("#preferResume")
        assert resumed.value.request.post_data_json["resume"]
        result = resumed.value.json()
        assert result["status"] == "success", result.get("error")
        assert result["runs"][0]["run_id"] == run_id
        for name in ("qa.a", "qa.b"):
            table = storage.catalog(tmp_path).load_table(name)
            assert table.scan().count() == 2
            assert len(table.snapshots()) == 1


def activate_twice(page, selector, method, delay):
    button = page.locator(selector)
    button.scroll_into_view_if_needed()
    box = button.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    if method == "key":
        button.focus()
        page.keyboard.down("Enter")
        page.wait_for_timeout(delay)
        page.keyboard.down("Enter")
        page.keyboard.up("Enter")
    elif method == "touch":
        cdp = page.context.new_cdp_session(page)
        cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
        for i in range(2):
            if i:
                page.wait_for_timeout(delay)
            cdp.send(
                "Input.dispatchTouchEvent",
                {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]},
            )
            cdp.send(
                "Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []}
            )
        cdp.detach()
    else:
        page.mouse.move(x, y)
        for i in (1, 2):
            if i == 2:
                page.wait_for_timeout(delay)
            page.mouse.down(click_count=i)
            page.mouse.up(click_count=i)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("method", ["mouse", "touch", "key"])
def test_repeat_does_not_follow_controls(tmp_path, browser, lang, method):
    from icebrewer import storage

    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    (tmp_path / "orders.yaml").write_text("""collect: {orders: orders.csv}
transform:
  paid: {from: orders, filter: id > 0}
serve:
  qa.a: {from: paid, mode: append}
""")
    with editor(
        tmp_path, browser, lang, _PAUSE_FIRST.replace("sleep(2)", "sleep(0.25)")
    ) as page:
        page.set_viewport_size({"width": 390, "height": 844})
        url = page.url
        calls = []
        page.on("request", lambda r: calls.append(r.url.split("/")[-1]))
        page.on("dialog", lambda dialog: dialog.accept())
        for width, delay in [(390, 20), (390, 85), (720, 85), (1280, 20), (1280, 85)]:
            page.set_viewport_size({"width": width, "height": 844})
            page.wait_for_selector("#go:enabled")
            calls.clear()
            with page.expect_response("**/run"):
                activate_twice(page, "#go", method, delay)
                if (width, delay) != (390, 20):
                    page.click("#confirmRestart")
            assert page.url == url
            assert calls.count("run") == 1 and "jobs" not in calls
        activate_twice(page, "#verify", method, 85)
        page.wait_for_selector("#report[open]")
        assert calls.count("flow") == 1
        page.click("#closeReport")
        page.click('a[href="/jobs"]')
        page.wait_for_selector('#items [data-op="start"]')
        with page.expect_response("**/start"):
            activate_twice(page, '#items [data-op="start"]', method, 85)
        page.locator("#items tr[data-state=success]").wait_for()
        assert calls.count("start") == 1 and "delete" not in calls
        assert "line" not in calls  # The button which takes its place stops it.
        assert storage.catalog(tmp_path).load_table("qa.a").scan().count() == 12


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("method", ["mouse", "touch", "key"])
def test_repeat_recovery(tmp_path, browser, lang, method):
    from icebrewer import storage

    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    (tmp_path / "orders.yaml").write_text("""collect: {orders: orders.csv}
serve:
  qa.a: {from: orders, mode: append}
  qa.b: {from: orders, mode: append, check: {min_rows: 19}}
""")
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.click("#go")
        page.wait_for_selector("#repair")
        url = page.url
        calls = []
        page.on("request", lambda r: calls.append(r.url.split("/")[-1]))
        activate_twice(page, "#repair", method, 85)
        page.fill('#ins [data-c="1"]', "1")
        activate_twice(page, "#restartRun", method, 85)
        page.wait_for_selector("#appendConfirm[open]")
        assert "run" not in calls
        page.click("#cancelRestart")
        with page.expect_response("**/run") as resumed:
            activate_twice(page, "#resumeRun", method, 85)
        assert resumed.value.json()["status"] == "success"
        assert page.url == url and calls.count("run") == 1
        for name in ("qa.a", "qa.b"):
            assert storage.catalog(tmp_path).load_table(name).scan().count() == 2


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_unsaved_navigation(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_bytes(Path("examples/orders.csv").read_bytes())
    with editor(tmp_path, browser, lang, press=True) as page:
        page.route("**/draft_put", lambda route: route.abort())
        page.fill("#nm", "edited")
        assert not page.evaluate(
            "window.dispatchEvent(new Event('beforeunload',{cancelable:true}))"
        )
        page.click('a[href="/jobs"]')
        page.click("#stay")
        assert page.input_value("#nm") == "edited"
        page.click('a[href="/jobs"]')
        page.click("#saveLeave")
        page.wait_for_url("**/jobs")
        assert "edited" in (tmp_path / "orders.yaml").read_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_graph_undo(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang, press=True) as page:
        original = page_job(page)
        page.fill("#nm", "edited")
        renamed = page_job(page)
        assert renamed != original
        page.click("#del")
        assert page_job(page) != renamed
        page.click("#undoEdit")
        assert page_job(page) == renamed
        page.keyboard.press("Control+z")
        assert page_job(page) == original
        page.keyboard.press("Control+Shift+z")
        assert page_job(page) == renamed
        add_step(page, "filt", "orders", between=True)
        assert page_job(page) != renamed
        undo(page)
        assert page_job(page) == renamed


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_editor_diagnostics(tmp_path, browser, lang):
    t = i18n.strings(lang)
    (tmp_path / "orders.yaml").write_text("""collect: {a: orders.csv}
transform:
  paid: {from: a, filter: amout > 0}
serve:
  qa.out: {from: paid, mode: append}
""")
    source = tmp_path / "orders.csv"
    source.write_text("id,amount\n1,2\n2,3,cell_marker\n")
    with editor(tmp_path, browser, lang) as page:
        preview(page)
        assert t["csvWidth"].format(line=3, found=3, expected=2) in page.inner_text(
            "#previewErrors"
        )
        assert "cell_marker" not in page.inner_text("#report")
        assert t["csvBrief"].format(line=3) in page.inner_text(
            '#report .pvSteps [data-k="a"] .bad'
        )
        page.click("#closeReport")
        source.write_text("id,amount\n1,2\n")
        page.click("#go")
        page.wait_for_selector(".n.failed[data-k=paid]")
        ran(page)
        page.click('a[href="/jobs"]')
        page.wait_for_selector("#items tr")
        assert t["listColumn"].format(column="amout") in page.inner_text("#items")
        page.click("#items .fix")
        page.wait_for_selector(".n.failed")
        assert "amout" in page.inner_text(".n.failed")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_live_edits(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_bytes(Path("examples/orders.csv").read_bytes())
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.locator(".n.ok[data-k=paid]").click()
        page.fill('[data-c="0"]', "amount > 99")
        assert "amount > 99" in page.inner_text(".n.s")
        # The source is read as before: only what reads the new filter goes.
        assert page.locator(".n.ok,[data-change]").evaluate_all(
            "all => all.map(n => n.dataset.k)"
        ) == ["orders"]
        add_step(page, "sql", "paid")
        page.fill('[data-c="0"]', "SELECT * FROM paid")
        assert "SELECT * FROM paid" in page.inner_text(".n.s")
        for char in ["x", "가"]:
            page.fill("#nm", char * 120)
            assert page.locator(".n.s").get_attribute("title").startswith(char * 120)
            assert page.evaluate(
                "document.body.scrollWidth<=innerWidth && "
                "document.getElementById('ins').scrollWidth<="
                "document.getElementById('ins').clientWidth"
            )
        page.evaluate("document.getElementById('vw').scrollTop=120")
        frames(page)
        assert page.evaluate(
            "document.querySelector('.lb').getBoundingClientRect().top >= "
            "document.getElementById('vw').getBoundingClientRect().top"
        )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_job_filter(tmp_path, browser, lang):
    now = datetime.now(timezone.utc)
    batches = [
        dict(
            name=f"Batch {i}",
            id=f"batch{i}",
            next=[],
            last=dict(
                started=(now - timedelta(seconds=i)).isoformat(),
                status={10: "success", 3: "partial"}.get(i, "failed"),
                duration=1,
            ),
        )
        for i in (10, 2, 3)
    ]
    with editor(tmp_path, browser, lang) as page:
        reply(page, "**/list", lambda body: body.update(jobs=batches))
        page.click('a[href="/jobs"]')
        page.locator("#items th .title", has_text="Batch 2").wait_for()
        assert page.locator("#items th .title").all_text_contents() == [
            "Batch 2",
            "Batch 3",
            "Batch 10",
            "Order import",
        ]
        page.fill("#jobSearch", "batch 10")
        assert page.locator("#items th .title").all_text_contents() == ["Batch 10"]
        page.fill("#jobSearch", "")
        page.click("#attention")
        assert page.locator("#items tr").count() == 2
        page.click('[data-filter="all"]')
        assert page.locator("#items tr").count() == 4
        with page.expect_request("**/?job=batch2"):
            page.locator("#items th").first.click(position={"x": 5, "y": 28})


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_no_destination(tmp_path, browser, lang):
    t = i18n.strings(lang)
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    (tmp_path / "orders.yaml").write_text("collect: {a: orders.csv}")
    with editor(tmp_path, browser, lang) as page:
        assert t["addDestination"] in page.inner_text("#plans")
        page.click("#go")
        page.get_by_text(t["noneLoaded"].format(rows=2)).wait_for()
        page.click("#addLoad")
        page.click('#tableStep [data-kind="existing"]')
        target = "qa." + "가" * 120 + "region_17"
        page.fill('[data-c="0"]', target)
        assert target in page.inner_text("#plans")
        assert "region_17" in page.inner_text(".n.s")
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        page.fill('[data-c="0"]', "qa.out")
        add_step(page, "filt", "a")
        page.click('[data-f="mode"]')
        page.fill('[data-c="0"]', "id > 0")
        assert page.inner_text("#unused")
        name = page.inner_text(".n.s b")
        preview(page)
        assert t["stepAside"].format(name=name) in page.inner_text("#previewErrors")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_raw_receipt_and_zoom(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: {path: orders.csv, save_raw: raw.orders}}"
    )
    with editor(tmp_path, browser, lang) as page:
        assert zoom(page) == pytest.approx(1.35)
        page.click("#go")
        page.locator("#plans").filter(has_text=i18n.strings(lang)["writes"]).wait_for()
        assert "raw.orders" in page.inner_text("#plans")
        assert not page.is_visible("#memoryResult")
        page.locator(".n").first.click()
        page.click("#zi")
        scale = zoom(page)
        assert scale > 1.36
        page.set_viewport_size({"width": 1140, "height": 740})
        page.evaluate(
            "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
        )
        assert zoom(page) == pytest.approx(scale)
        assert page.evaluate("""() => {
            const r=document.querySelector('.n').getBoundingClientRect(),
                  b=document.getElementById('vw').getBoundingClientRect();
            return r.left>=b.left && r.right<=b.right && r.top>=b.top && r.bottom<=b.bottom
        }""")
        page.click("#zf")
        assert zoom(page) == pytest.approx(1.35)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_browser_leave_guard(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang, press=True) as page:
        url = page.url
        page.goto(url + "jobs")
        page.goto(url)
        page.goto(url + "jobs")
        page.go_back()
        choose_last(page)
        page.click("#nm")
        page.route("**/draft_put", lambda route: route.abort())
        page.fill("#nm", "unsaved")
        for op in ("history.back()", "history.forward()", "location.reload()"):
            with page.expect_event("dialog") as dialog:
                page.evaluate("setTimeout(()=>" + op + ",0)")
            assert dialog.value.type == "beforeunload"
            dialog.value.dismiss()
            assert page.input_value("#nm") == "unsaved"
        with page.expect_event("dialog") as dialog:
            page.close(run_before_unload=True)
        assert dialog.value.type == "beforeunload"
        dialog.value.dismiss()
        assert page.input_value("#nm") == "unsaved"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_repeated_append_confirmation(tmp_path, browser, lang):
    from icebrewer import storage

    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: append}}\n"
    )
    source = tmp_path / "orders.csv"
    source.write_text("id\n1\n")
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/run"):
            page.click("#go")
        page.click("#go")
        page.wait_for_selector("#appendConfirm[open]")
        assert "qa.out" in page.inner_text("#appendRisk")
        page.click("#cancelRestart")
        cat = storage.catalog(tmp_path)
        assert cat.load_table("qa.out").scan().count() == 1
        page.click("#verify")
        page.click("#loadNow")
        with page.expect_response("**/run"):
            page.click("#confirmRestart")
        assert cat.load_table("qa.out").scan().count() == 2
        source.write_text("id\n2\n")
        with page.expect_response("**/run"):
            page.click("#go")
        assert cat.load_table("qa.out").scan().count() == 3


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_csv_type_round_trip(tmp_path, browser, lang):
    from icebrewer.pipeline import parse

    path = tmp_path / "orders.yaml"
    path.write_text("collect: {a: {path: orders.csv, types: {id: text}}}")
    (tmp_path / "orders.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, lang, press=True) as page:
        page.fill("#nm", "renamed")
        with page.expect_response("**/save"):
            page.keyboard.press("ControlOrMeta+s")
        assert parse(path.read_text())["collect"]["a"]["types"] == {"id": "text"}


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_suggestions_and_pairs(tmp_path, browser, lang):
    from icebrewer.pipeline import parse

    path = tmp_path / "orders.yaml"
    path.write_text("""collect: {a: a.csv, b: b.csv}
transform:
  both: {join: [a,b], by: id, how: inner}
serve:
  qa.out: {from: both, mode: overwrite}
""")
    (tmp_path / "a.csv").write_text("id,region\n1,west\n")
    (tmp_path / "b.csv").write_text("number,region\n1,west\n")
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=a]").click()
        page.wait_for_selector('#fileChoices option[value="a.csv"]', state="attached")
        page.locator(".n[data-k=both]").click()
        left, right = (page.locator(f'[data-f="k0:{side}"]') for side in (0, 1))
        assert right.get_attribute("title").startswith("id")
        choose_key(page, "k0:1", "number")
        page.click('[data-f="addKey"]')
        choose_key(page, "k1:0", "region")
        # The other side follows when it has the same column.
        right = page.locator('[data-f="k1:1"]')
        assert right.get_attribute("title").startswith("region")
        right.focus()
        with page.expect_response("**/save"):
            page.keyboard.press("Control+s")
        page.wait_for_selector("#verify:enabled")
        # A later answer redraws the button, so look for the focused one.
        page.locator('[data-f="k1:1"]:focus').wait_for()
        assert parse(path.read_text())["transform"]["both"]["by"] == {
            "id": "number",
            "region": "region",
        }
        page.reload()
        page.locator(".n[data-k=both]").click()
        assert page.locator('[data-f="k0:1"]').get_attribute("title").startswith(
            "number"
        )
        add_step(page, "filt", "a")
        page.click('[data-f="mode"]')
        page.click("#columnPicker summary")
        page.fill("#columnPicker input", "reg")
        page.click("#columnPicker button")
        assert "region" in page.input_value('[data-c="0"]')


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_insert_one_edge(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.a: {from: a, mode: overwrite}, qa.b: {from: a, mode: overwrite}}"
    )
    with editor(tmp_path, browser, lang) as page:
        before = page_job(page)
        page.locator(".pl").first.press("Enter")
        page.click("[data-t=filt]")
        page.click("#applyInsertion")
        page.wait_for_selector("#stepBar.need")
        assert steps(page)["publish"]["inputs"] == ["a"]
        page.click('[data-f="mode"]')
        page.fill('[data-c="0"]', "id > 0")
        page.click("#applyInsertion")
        page.wait_for_selector("#applyInsertion", state="detached")
        assert steps(page)["publish"]["inputs"] == ["filtered"]
        assert steps(page)["publish_2"]["inputs"] == ["a"]
        page.keyboard.press("Control+z")
        assert page_job(page) == before
        page.locator(".lb").last.click()
        assert page.is_visible("#ins #newName")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_expand_sample(tmp_path, browser, lang):
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: overwrite}}"
    )
    (tmp_path / "orders.csv").write_text("id,city,total\n1,,0\n" + "2,Seoul,1\n" * 13)
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.locator(".n.ok[data-k=publish]").click()
        page.reload()
        page.locator(".n[data-k=publish]").click()
        page.click("#expandSample")
        t = i18n.strings(lang)
        assert t["showingRows"].format(shown=10, total=14) in page.inner_text(
            "#rowSummary"
        )
        assert t["sampleNulls"].format(count=1) in page.inner_text("#wideRows")
        page.fill("#columnSearch", "city")
        assert page.locator("#wideRows th").count() == 2
        assert page.inner_text("#wideRows th.pinned").startswith("id")
        assert t["typeText"] in page.inner_text("#wideRows")
        assert "string" in page.locator("#wideRows th small").last.get_attribute(
            "title"
        )
        assert page.evaluate(
            "getComputedStyle(document.querySelector('#drawer')).fontFamily"
            "===getComputedStyle(document.querySelector('.app')).fontFamily"
        )
        assert page.evaluate("""()=>{
            const box=document.querySelector("#wideRows");
            const bottom=box.getBoundingClientRect().top+box.clientHeight;
            return Array.from(box.querySelectorAll("tbody tr")).some(r=>Math.abs(r.getBoundingClientRect().bottom-bottom)<1.1);
        }""")
        height = page.locator("#drawer").bounding_box()["height"]
        page.press("#resizeRows", "ArrowUp")
        assert page.locator("#drawer").bounding_box()["height"] > height
        page.press("#closeDrawer", "Enter")
        assert not page.is_visible("#drawer")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_register_from_file_and_history(tmp_path, browser, lang):
    from icebrewer import jobs

    t = i18n.strings(lang)
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    path = tmp_path / "orders.yaml"
    path.write_text(
        "collect: {a: orders.csv}\nserve: {qa.test: {from: a, mode: overwrite}}"
    )
    jobs.run(tmp_path, path)
    with editor(tmp_path, browser, lang) as page:
        history(page)
        assert "qa.test" in page.inner_text("#runs")
        run_view(page)
        page.click('a[href="/jobs"]')
        page.wait_for_selector("[data-file]")
        assert t["success"] in page.inner_text("[data-file]")

        def register():
            page.click("[data-file] .more")
            page.click('[data-file] [data-op="register"]')

        path.write_text(path.read_text() + "\n# changed")
        register()
        page.wait_for_selector("#error")
        assert not jobs.listing(tmp_path)
        page.reload()
        register()
        page.wait_for_selector("tr[data-id=orders] .remove", state="attached")
        assert path.read_text().endswith("# changed")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_review_focus(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_bytes(Path("examples/orders.csv").read_bytes())
    with editor(tmp_path, browser, lang) as page:
        page.click(".n[data-k=paid]")
        sql = page.locator("#ins textarea").first
        sql.fill("SELECT id, amount * 2 AS amount FROM orders")
        sql.evaluate("e=>e.setSelectionRange(13,17)")
        with page.expect_response("**/save"):
            page.keyboard.press("ControlOrMeta+s")
        page.wait_for_selector("#verify:enabled")
        assert sql.evaluate(
            "e=>document.activeElement===e && e.selectionStart===13 && e.selectionEnd===17"
        )
        page.keyboard.press("Backspace")
        assert page.is_visible(".n[data-k=paid]")
        sql.fill("SELECT * FROM")
        with page.expect_response("**/save") as response:
            page.keyboard.press("Control+s")
        assert response.value.json().get("error")
        page.wait_for_selector("#verify:enabled")
        assert sql.evaluate("e=>e===document.activeElement")
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press("Delete")
        assert page.is_visible(".n[data-k=paid]")
        page.evaluate("document.getElementById('addLoad').click()")
        page.wait_for_function("document.activeElement.id === 'newSchema'")


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("changed", ["target", "csv"])
def test_review_append_again(tmp_path, browser, lang, changed):
    from icebrewer import storage

    path = tmp_path / "orders.yaml"
    path.write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: append}}"
    )
    csv = tmp_path / "orders.csv"
    csv.write_text("id\n1\n")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.wait_for_selector(".sv.ok")
        page.click("#go")
        page.wait_for_selector("#appendConfirm[open]")
        if changed == "target":
            path.write_text(path.read_text().replace("qa.out", "qa.next"))
            page.click("#confirmRestart")
            page.click("#reviewed")
            assert not page.is_visible(".n.ok")
            assert "qa.next" in page.inner_text("#plans")
            page.reload()
            assert not page.is_visible(".n.ok")
        else:
            csv.write_text("id\n1\n2\n")
            page.click("#confirmRestart")

            page.wait_for_selector("#appendConfirm[open]")
            cat = storage.catalog(tmp_path)
            assert cat.load_table("qa.out").scan().count() == 1
            with page.expect_response("**/run"):
                page.click("#confirmRestart")
            assert cat.load_table("qa.out").scan().count() == 3


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_review_empty_leave(tmp_path, browser, lang):
    (tmp_path / "orders.yaml").write_text("collect: {a: orders.csv}")
    with editor(tmp_path, browser, lang, press=True) as page:
        page.click("#del")
        page.click('a[href="/jobs"]')
        page.click("#keepLeave")  # unsaved changes now ask
        page.wait_for_url("**/jobs")
        page.wait_for_selector(".draftMark")
        page.go_back()
        page.wait_for_selector("#discardDraft")
        assert page.is_disabled("#save")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_review_undo_failure(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text("""collect: {a: orders.csv}
serve:
  qa.a: {from: a, mode: append}
  qa.b: {from: a, mode: append, check: {min_rows: 5}}
""")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.click("#repair")
        page.fill('#ins [data-c="1"]', "1")
        page.press('#ins [data-c="1"]', "Tab")
        page.keyboard.press("ControlOrMeta+z")
        assert page.is_visible(".n.failed")
        assert page.is_visible(".sv.ok")
        assert page.is_visible("#repair.p")
        page.keyboard.press("ControlOrMeta+Shift+z")
        # qa.a was loaded as the job still says; only the changed check goes.
        assert page.locator(".sv.ok").count() == 1
        assert "qa.a" in page.inner_text(".sv.ok")
        assert not page.is_visible(".n.failed")
        assert page.is_visible("#resumeRun.p")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_review_zoom_space(tmp_path, browser, lang):
    # The selected card, far to the right and down, where the zoom buttons are.
    (tmp_path / ".icebrewer").mkdir()
    (tmp_path / ".icebrewer/orders.yaml.positions.json").write_text(
        '{"orders": [6, 18], "paid": [6, 250], "verify": [6, 490],'
        ' "publish": [1100, 710]}'
    )
    with editor(tmp_path, browser, lang, press=True) as page:
        assert steps(page)["publish"]["x"] == 1100
        # The result under the flow leaves it room to scroll past the buttons.
        page.click('#ins [data-b="main"]')
        # Zoomed in far enough for the drawing to scroll.
        for _ in range(12):
            if zoom(page) >= 1.15:
                break
            page.click("#zi")
        frames(page)
        page.evaluate("""()=>{
            const r=document.querySelector('#cv .n.s').getBoundingClientRect(),
                  c=document.querySelector('.zm').getBoundingClientRect();
            document.getElementById('vw').scrollBy(r.right-c.right,r.bottom-c.bottom);
        }""")
        frames(page)
        clear = """()=>{
            const r=document.querySelector('#cv .n.s').getBoundingClientRect(),
                  c=document.querySelector('.zm').getBoundingClientRect();
            return r.right<c.left || r.left>c.right || r.bottom<c.top || r.top>c.bottom;
        }"""
        assert not page.evaluate(clear), "the card is not under the buttons"
        # A window which changes size keeps the chosen card in view.
        page.set_viewport_size({"width": 1279, "height": 720})
        frames(page)
        assert page.evaluate(clear)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_review_name_width(tmp_path, browser, lang):
    name = "서울정산매출처리정보" * 6 + "_12월주문"
    (tmp_path / "orders.yaml").write_text(f"name: {name}\ncollect: {{a: orders.csv}}")
    with editor(tmp_path, browser, lang, press=True) as page:
        page.fill("#nm", name)
        page.press("#nm", "Tab")
        label = page.locator(".n.s b")
        assert label.inner_text().endswith("주문")
        assert label.evaluate("e=>e.scrollHeight<=e.clientHeight+1")
        # Leave room for descenders even when a transformed line box rounds down.
        assert label.evaluate("""e=>{
            const css=getComputedStyle(e);
            return css.overflowY==="visible" && e.clientHeight<=2*parseFloat(css.lineHeight)
                && e.getBoundingClientRect().bottom<=e.nextElementSibling.getBoundingClientRect().top;
        }""")
        assert name in page.inner_text("#ins")
        assert page.locator(".wf").get_attribute("title") == name


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_review_sql_reason(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n")
    (tmp_path / "orders.yaml").write_text("""collect: {a: orders.csv}
transform:
  query: {from: a, sql: 'SELECT id, amount * 2 AS doubled FROM aSELECT * FROM a'}
serve: {qa.out: {from: query, mode: overwrite}}
""")
    with editor(tmp_path, browser, lang) as page:
        preview(page)
        failed = page.locator('#report .pvSteps [data-k="query"]')
        assert "SQL" in failed.locator(".bad").inner_text()
        assert "transform.query" not in failed.inner_text()
        blocked = page.locator('#report .pvSteps [data-k="publish"]')
        assert i18n.strings(lang)["flowBlocked"] in blocked.inner_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_review_hover(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        b = page.locator(".lb").first
        b.hover()
        assert b.evaluate(
            "b=>[b,b.querySelector('i')].every(e=>getComputedStyle(e).color!=='rgb(255, 255, 255)')"
        )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_review_table_rule(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: overwrite}}"
    )
    with editor(tmp_path, browser, lang, press=True) as page:
        # qa.out does not exist yet, so the panel asks for schema and name.
        page.fill("#newSchema", "sales")
        page.fill("#newName", "서울정산")
        preview(page)
        assert "A-Z" in page.inner_text("#previewErrors")
        page.click("#flowGo")
        page.click("#flowFix")
        assert "A-Z" in page.inner_text("#alert")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_review_unused_titles(tmp_path, browser, lang):
    (tmp_path / "orders.yaml").write_text("""collect:
  orders: {path: orders.csv, title: File}
  customers: {path: customers.csv, title: File}
serve: {qa.out: {from: customers, mode: overwrite}}""")
    with editor(tmp_path, browser, lang) as page:
        assert "orders" in page.inner_text("#unused")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_review_language_undo(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang, press=True) as page:
        old = page.input_value("#nm")
        page.fill("#nm", "dirty switch")
        with page.expect_navigation():
            command(page, "#gear", "lang")
        page.wait_for_selector("#nm")
        assert page.input_value("#nm") == "dirty switch"
        page.keyboard.press("Control+z")
        assert page.input_value("#nm") == old


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("how", ["back", "reload", "button", "changed"])
def test_connections_return_draft(tmp_path, browser, lang, how):
    path = tmp_path / "orders.yaml"
    (tmp_path / "orders.csv").write_bytes(Path("examples/orders.csv").read_bytes())
    query = "SELECT id, amount FROM orders WHERE amount > 1"
    with editor(tmp_path, browser, lang) as page:
        page.click(".n[data-k=paid]")
        page.fill("#ins textarea", query)
        key = page_job(page)
        page.click("#gear")
        page.click("#connectionsButton")
        page.wait_for_url("**/connections?back")
        if how == "reload":
            page.reload()
        if how == "changed":
            path.write_text(path.read_text().replace("sales.orders", "sales.changed"))
        if how == "button":
            page.click("#back")
        else:
            page.go_back()
        if how == "changed":
            page.wait_for_selector("#conflict[open]")
            assert "sales.changed" in path.read_text()
            assert query not in path.read_text()
            return
        page.wait_for_selector(".n")
        assert page_job(page) == key
        assert page.input_value("#ins textarea") == query
        assert page.is_enabled("#save")
        assert page.evaluate("sessionStorage.getItem(location.href)===null")
        assert not page.evaluate("sessionStorage.getItem('connectionReturn')")
        page.click("#gear")
        page.click("#memoryButton")
        page.click("#closeMemory")
        page.click("#railLogs")
        page.keyboard.press("Escape")
        page.click(".n[data-k=publish]")
        # An unrun step opens on its settings; lineage is on the other tab.
        page.click("#ins [data-b=main]")
        page.click("#lineage button")
        assert page_job(page) == key
        page.click('a[href="/jobs"]')
        page.click("#keepLeave")  # unsaved changes now ask
        page.wait_for_url("**/jobs")
        page.go_back()
        page.wait_for_selector(".n")
        assert page_job(page) == key


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("count", [30, 60])
def test_band_tab_stays_in_canvas(tmp_path, browser, lang, count):
    chain = ["collect: {step0: a.csv}", "transform:"]
    chain.extend(
        f"  step{i}: {{from: step{i - 1}, filter: id > 0}}" for i in range(1, count - 1)
    )
    chain.append(f"serve: {{qa.out: {{from: step{count - 2}, mode: overwrite}}}}")
    (tmp_path / "orders.yaml").write_text("\n".join(chain))
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        top = page.locator("#gear").bounding_box()["y"]
        page.click("#autoLayout")
        page.keyboard.press("Shift+Tab")
        page.wait_for_selector(".lb:last-child:focus")
        assert page.locator("#gear").bounding_box()["y"] == top
        assert page.evaluate(
            "document.activeElement.getBoundingClientRect().bottom<=innerHeight"
        )
        assert page.evaluate("document.querySelector('.app').scrollTop===0")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_empty_name_language(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        page.click(".n[data-k=paid]")
        page.fill("#nm", "")
        page.press("#nm", "Tab")
        page.click("#gear")
        with page.expect_navigation():
            page.click("#lang")
        page.wait_for_selector(".n")
        assert page.input_value("#nm") == ""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_memory_return_focus(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        page.click("#gear")
        page.click("#memoryButton")
        page.click("#saveMemory")
        page.wait_for_selector("#memory", state="hidden")
        assert page.is_visible("#gear:focus")
        page.click("#gear")
        page.click("#memoryButton")
        page.wait_for_selector("#memoryForm input[value=much]:focus")
        page.keyboard.press("ArrowUp")
        page.wait_for_selector("#memoryForm input[value=normal]:focus")
        page.press("#memoryForm input[value=normal]", "Escape")
        page.wait_for_selector("#memory", state="hidden")
        assert page.is_visible("#gear:focus")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_decimal_choice(tmp_path, browser, lang):
    from icebrewer.pipeline import parse

    path = tmp_path / "orders.yaml"
    path.write_text("collect: {a: {path: orders.csv, types: {id: text}}}")
    (tmp_path / "orders.csv").write_text("id,amount\n001,1.55\n")
    with editor(tmp_path, browser, lang, press=True) as page:
        page.click("#csvTypes summary")
        page.wait_for_selector(
            "#csvNames option[value=amount]", state="attached", timeout=60_000
        )
        page.fill("#csvColumn", "id")
        assert page.input_value("#csvKind") == "text"
        page.fill("#csvColumn", "amount")
        page.select_option("#csvKind", "decimal")
        with page.expect_response("**/save"):
            page.click("#save")
        assert parse(path.read_text())["collect"]["a"]["types"] == {
            "id": "text",
            "amount": "decimal",
        }


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_rule_repair_focus(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text("id,qty\n1,2\n1,3\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: overwrite, check: {min_rows: 6, not_null: [id], values: {id: [1]}, range: {qty: [0,4]}, exists_in: {id: qa.ref.id}}}}"
    )
    with editor(tmp_path, browser, lang) as page:
        for rule, field in [
            ("unique", "data-c=0"),
            ("min_rows", "data-c=1"),
            ("not_null", "data-rule=0"),
            ("values", "data-rule=1"),
            ("range", "data-rule=2"),
            ("exists_in", "data-rule=3"),
        ]:
            check = dict(ok=False, rule=rule, columns=["qty" if rule == "range" else "id"])
            run_says(page, {"verify": dict(status="failed", checks=[check])})
            page.press("#repair", "Enter")
            attr, idx = field.split("=")
            assert page.locator(f'#ins [{attr}="{idx}"]:focus').count() == 1, rule


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_late_columns_keep_the_typed_box(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text("id,qty\n1,2\n1,3\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: overwrite, check: {min_rows: 6}}}"
    )
    with editor(tmp_path, browser, lang) as page:
        held = []
        page.route(
            "**/step_input",
            lambda route: held.append(route)
            if route.request.post_data_json.get("mode") == "columns"
            else route.continue_(),
        )
        check = dict(ok=False, rule="unique", columns=["id"])
        run_says(page, {"verify": dict(status="failed", checks=[check])})
        page.press("#repair", "Enter")
        box = page.locator('#ins input[data-c="0"]')
        box.press_sequentially("qty")
        box.press("ArrowLeft")
        assert held
        for route in held:
            route.continue_()
        # The chip of the typed column is drawn only once the columns are known.
        page.locator('#ins [data-f="checks:key:0"]').wait_for()
        assert box.evaluate(
            "e => [e === document.activeElement, e.value, e.selectionStart]"
        ) == [True, "qty", 2]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_project_copy(tmp_path, browser, lang):
    from icebrewer import jobs

    t = i18n.strings(lang)
    path = tmp_path / "sales.yaml"
    source = tmp_path / "previous" / path.name
    source.parent.mkdir()
    text = "collect: {a: orders.csv}"
    for f in (path, source):
        f.write_text(text)
        f.with_name("orders.csv").write_text("id\n1\n")
    jobs.apply(tmp_path, source)
    jobs.run(tmp_path, "sales")
    with editor(tmp_path, browser, lang) as page:
        page.click('a[href="/jobs"]')
        page.wait_for_selector("tr[data-id=sales]")
        page.wait_for_selector('[data-file="orders.yaml"]')
        assert not page.locator('[data-file="sales.yaml"]').count()
        path.write_text(text + "\n# edit")
        page.reload()
        row = page.locator('[data-file="sales.yaml"]')
        assert t["fileDiffers"] in row.inner_text()
        assert t["success"] in page.inner_text("tr[data-id=sales]")
        assert t["updateRegistration"] in row.inner_text()
        source.write_text(text + "\n# applied elsewhere")
        jobs.apply(tmp_path, source)
        row.locator(".run").click()
        page.wait_for_selector("#error")
        assert jobs.lookup(tmp_path, "sales")["path"] == str(source)
        page.reload()
        row.locator(".run").click()
        row.wait_for(state="detached")
        assert jobs.lookup(tmp_path, "sales")["version"] == path.read_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_parallel_receipt(tmp_path, browser, lang):
    from icebrewer import jobs, memory

    t = i18n.strings(lang)
    path = tmp_path / "orders.yaml"
    path.write_text(
        "collect: {online: orders.csv, store: orders.csv, app: orders.csv}\nserve: {qa.out: {from: online, mode: overwrite}}"
    )
    (tmp_path / "orders.csv").write_text("id\n1\n")
    memory.parallel(tmp_path, save=True, value=3)
    jobs.run(tmp_path, path)
    with editor(tmp_path, browser, lang, _SLOW_JOIN.split("transform =")[0]) as page:
        assert t["planned"] in page.inner_text("#plans")
        page.click("#go")
        # The configured three workers are an upper bound. Memory admission
        # may leave one reader waiting even when all three sources are ready.
        page.locator("#live .step.running").nth(1).wait_for()
        said, active = page.evaluate(
            """() => [document.querySelector('#live [role=status]').textContent,
              [...document.querySelectorAll('#live .step.running span:first-child')]
                .map(e => e.textContent.replace('● ', ''))]"""
        )
        assert set(active) <= {"online", "store", "app"}
        assert t["planned"] in page.inner_text("#plans")
        assert said == t["liveCurrent"].format(step=", ".join(active))
        page.locator("#plans").filter(has_text=t["writes"]).wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_table_component_wrap(tmp_path, browser, lang):
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {practice.customers: {from: a, mode: overwrite}}"
    )
    with editor(tmp_path, browser, lang) as page:
        assert page.locator(".sv b").evaluate("""b=>{
          const range=document.createRange(); range.selectNodeContents(b.childNodes[2]);
          return range.getClientRects().length===1 && b.childNodes[2].textContent==="customers";
        }""")
        assert page.locator("#vw").evaluate(
            'el=>getComputedStyle(el).backgroundImage.startsWith("radial-gradient")'
        )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_search_all_project_files(tmp_path, browser, lang):
    for i in range(46):
        (tmp_path / f"daily{i}.yaml").write_text("collect: {a: orders.csv}")
    with editor(tmp_path, browser, lang) as page:
        page.click('a[href="/jobs"]')
        page.wait_for_selector("[data-file]")
        files = page.locator("[data-file]").evaluate_all(
            "rows=>rows.map(r=>r.dataset.file)"
        )
        assert len(files) == 30
        name = next(
            f"daily{i}.yaml" for i in range(46) if f"daily{i}.yaml" not in files
        )
        heading = page.inner_text("#fileNote")
        page.fill("#jobSearch", name.upper())
        page.wait_for_selector(f'[data-file="{name}"]')
        page.wait_for_function("() => document.querySelectorAll('[data-file]').length === 1")
        assert i18n.strings(lang)["fileCount"].format(shown=30, total=47) in heading


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_menu_queued_scroll(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        menu = page.get_by_role("menu")
        # Scroll and open in the same turn, before Chrome delivers the scroll.
        assert page.evaluate("""async () => {
            const vw = document.getElementById("vw");
            let scrolled = false;
            vw.addEventListener("scroll", () => { scrolled = true; }, {once:true});
            vw.scrollTop += 10;
            document.querySelector(".pl").dispatchEvent(
                new KeyboardEvent("keydown", {key:"Enter", bubbles:true}));
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            return scrolled;
        }""")
        assert menu.is_visible()
        page.keyboard.press("Escape")
        assert page.locator(".pl:focus").count() == 1
        page.locator(".pl").first.press("Enter")
        assert menu.is_visible()
        page.mouse.move(120, 240)
        page.mouse.wheel(0, 60)
        menu.wait_for(state="detached")
        page.click("#more")
        assert menu.is_visible()
        page.evaluate("document.getElementById('vw').scrollLeft += 10")
        menu.wait_for(state="detached")
        page.click("#gear")
        page.keyboard.press("Escape")
        assert page.locator("#gear:focus").count() == 1
        page.locator(".lb").first.click()
        assert menu.is_visible()
        page.click(".wf")
        assert not menu.is_visible()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_stable_insert(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: overwrite}}"
    )
    with editor(tmp_path, browser, lang) as page:
        pending = []
        page.route("**/schema", lambda route: pending.append(route))
        page.locator(".pl").first.press("Enter")
        page.click("[data-t=filt]")
        page.click('[data-f="mode"]')
        page.fill('[data-c="0"]', "id > 0")
        before = page.locator("#applyInsertion").bounding_box()
        pending.pop().continue_()
        page.wait_for_selector("#columnPicker button", state="attached")
        assert page.locator("#applyInsertion").bounding_box() == before
        page.mouse.click(before["x"] + 10, before["y"] + 10)
        page.wait_for_selector("#applyInsertion", state="detached")


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("field", ["csvKind", "csvColumn"])
def test_csv_save_focus(tmp_path, browser, lang, field):
    (tmp_path / "orders.csv").write_text("amount\n1.55\n")
    (tmp_path / "orders.yaml").write_text("collect: {a: orders.csv}")
    with editor(tmp_path, browser, lang, press=True) as page:
        page.click("#csvTypes summary")
        page.fill("#csvColumn", "amount")
        page.select_option("#csvKind", "decimal")
        with page.expect_response("**/save"):
            page.press("#" + field, "ControlOrMeta+s")
        page.wait_for_selector("#verify:enabled")
        assert page.is_visible("#csvTypes[open]")
        assert page.input_value("#csvColumn") == "amount"
        assert page.input_value("#csvKind") == "decimal"
        assert page.is_visible("#" + field + ":focus")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_multiple_rules_survive_or_block(tmp_path, browser, lang):
    from icebrewer.pipeline import parse

    path = tmp_path / "orders.yaml"
    path.write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: append, check: {not_null: [amount]}}}"
    )
    (tmp_path / "orders.csv").write_text("id,amount\n1,2\n2,\n")
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "verify", leave=True)
        page.click('[data-f="checks:add"]')
        page.click('[data-f="checks:kind:not_null"]')
        search = page.locator(".checksEdit .sfPop input")
        search.fill("id")
        search.press("Enter")
        with page.expect_response("**/run") as run:
            page.click("#go")
        assert parse(path.read_text())["serve"]["qa.out"]["check"]["not_null"] == [
            "amount",
            "id",
        ]
        assert "error" in run.value.json()
    from icebrewer import server

    # The list opens the rule that is there, so two of a kind for one column can
    # only come from a restored draft.
    for kind, arg in [
        ("values", [1]),
        ("range", [1, 2]),
        ("exists_in", "qa.src.id"),
    ]:
        opened = server.request(path, "open", {})
        check = opened["steps"]["verify"]
        check["pendingRules"] = [["not_null", check.pop("not_null")]]
        check["pendingRules"] += [[kind, "id", arg]] * 2
        for draft in drafts(tmp_path):
            draft.unlink()
        drafts_request(tmp_path, path, opened, {"sel": "verify", "tab": "cfg"})
        with editor(tmp_path, browser, lang) as page:
            page.locator("#discardDraft").wait_for()
            for button in ("#save", "#verify", "#restartRun"):
                if button == "#restartRun" and not page.is_visible(button):
                    continue
                to_finish(page) if button == "#verify" else page.click(button)
                assert i18n.strings(lang)["duplicateRule"] in page.inner_text("#alert")
            for i in (2, 1):
                page.click(f'[data-drop="{i}"]')


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_exact_editor_values(tmp_path, browser, lang):
    import json
    from icebrewer.pipeline import parse

    path = tmp_path / "orders.yaml"
    awkward = [
        "New York",
        'A"B',
        "LA",
        ",",
        "\\",
        "line\nbreak",
        "  text ",
        "",
        1,
        "1",
        True,
        None,
        False,
        1.0,
        9007199254740993,
    ]
    path.write_text(
        """version: 1
name: Exact
collect:
  a: {path: orders.csv, delimiter: ',', encoding: utf-8, header: true, only_new: false, types: {id: text, price: decimal}, save_raw: qa.raw, overwrite_raw: true, read: all}
  b: {connection: example, query: "SELECT 'a:b'", row_limit: 9007199254740993}
  c: {title: c, table: qa.other, snapshot: '9007199254740993'}
transform:
  f: {from: a, filter: 'price > 1'}
  d: {from: f, dedupe: id}
  j: {join: [d, b], by: {id: id, price: price}, how: left}
  u: {union: [j, c], missing: null}
  s: {from: u, split: 9007199254740993, overlap: 9007199254740992}
  e: {from: s, embed: model}
  q:
    from: [u]
    sql: |
      SELECT * FROM u
  g:
    from: q
    group_by: id
    metrics:
      total: |
        sum(
          price
        )
      n: count(*)
serve:
  qa.out:
    from: g
    mode: upsert
    key: [id, total]
    replace_by: id
    check:
      unique: [id]
      min_rows: 9007199254740993
      not_null: [id, total]
      range: {total: [1.0, 9007199254740993]}
      exists_in: {id: qa.ref.id}
      values:
        id: """
        + json.dumps(awkward)
        + "\n"
    )
    expected = parse(path.read_text())
    # Isolate the editor round trip from external databases and models.
    with editor(
        tmp_path,
        browser,
        lang,
        "from icebrewer import engine; engine.execute=lambda *a,**kw: None",
    ) as page:
        open_step(page, "verify", leave=True)
        page.click('[data-f="checks:line:min_rows"]')
        assert page.input_value('[data-c="1"]') == "9007199254740993"
        page.fill("#nm", "Changed")
        with page.expect_response("**/save") as response:
            page.click("#save")
        assert "error" not in response.value.json(), response.value.json().get("error")
        expected["serve"]["qa.out"]["check"]["title"] = "Changed"
        assert json.dumps(parse(path.read_text()), sort_keys=True) == json.dumps(
            expected, sort_keys=True
        )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_exact_sample_and_snapshot(tmp_path, browser, lang):
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: overwrite}}"
    )
    ids = ["9007199254740992", "9007199254740993", "-9007199254740993"]
    (tmp_path / "orders.csv").write_text("id\n" + "\n".join(ids) + "\n")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.click(".n.ok[data-k=a]")
        assert sorted(page.locator("#ins td").all_text_contents()) == sorted(ids)
        page.reload()
        page.click(".n[data-k=publish]")
        page.click("#expandSample")
        assert sorted(page.locator("#wideRows td").all_text_contents()) == sorted(ids)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("uncertain", [True, False])
def test_late_append_error(tmp_path, browser, lang, uncertain):
    from icebrewer import storage

    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: append}}"
    )
    (tmp_path / "orders.csv").write_text("id\n1\n")
    setup = """
from icebrewer import storage, resume
publish=storage.publish
def fail(*args,**kwargs):
    raise OSError("lost reply")
def lose_reply(*args,**kwargs):
    publish(*args,**kwargs)
    if UNCERTAIN:
        resume.reconcile=fail
    fail()
storage.publish=lose_reply
""".replace("UNCERTAIN", str(uncertain))
    labels = i18n.strings(lang)
    with editor(tmp_path, browser, lang, setup) as page:
        page.click("#go")
        for reload in (False, True):
            if reload:
                page.reload()
            page.wait_for_selector("#restartRun")
            if uncertain:
                assert labels["reconcileTables"].format(
                    tables="qa.out"
                ) in page.inner_text("#outcome")
            else:
                assert labels["loadedSummary"].format(
                    loaded=1, total=1
                ) in page.inner_text("#outcome")
                assert labels["partialRun"] in page.inner_text("#st")
                assert "qa.out" in page.inner_text("#loadSummary")
        page.click("#restartRun")
        page.wait_for_selector("#appendRisk")
        assert "qa.out" in page.inner_text("#appendRisk")
        page.click("#cancelRestart")
        assert storage.catalog(tmp_path).load_table("qa.out").scan().count() == 1


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_editor_resume_identity(tmp_path, browser, lang):
    import json
    from icebrewer import jobs, resume

    join_project(tmp_path)
    labels = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.wait_for_selector("#resumeRun:enabled")
        with jobs.database(tmp_path) as db:
            data = json.loads(db.execute("select sources from runs").fetchone()[0])
            data[resume.KEY]["job_file"] = resume.job_file(
                tmp_path, tmp_path / "other.yaml"
            )
            db.execute("update runs set sources=?", (json.dumps(data),))
        page.reload()
        page.wait_for_selector("#resumeRun:disabled")
        assert labels["resumeDifferent"] in page.inner_text("#resumeReason")
        page.click("#restartRun")
        page.wait_for_selector("#appendRisk")
        assert "qa.one" in page.inner_text("#appendRisk")
        assert page.is_hidden("#preferResume")
        page.click("#cancelRestart")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_skipped_job_note(tmp_path, browser, lang):
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: overwrite}}"
    )
    (tmp_path / "orders.csv").write_text("id\n1\n")
    setup = """
from icebrewer import jobs
run=jobs.run
def skipped(*args,**kwargs):
    result=run(*args,**kwargs)
    result["skipped_downstream"]={"second":"removed","third":"dependencies_changed"}
    return result
jobs.run=skipped
"""
    labels = i18n.strings(lang)
    with editor(tmp_path, browser, lang, setup) as page:
        for route, button, note in [
            ("editor", "#go", "#notice"),
            ("jobs", '#items [data-op="start"]', "#skipped"),
        ]:
            if route == "jobs":
                page.goto(page.url.split("?")[0] + "jobs")
            page.click(button)
            page.locator(note).filter(has_text="second").wait_for()
            assert labels["skippedRemoved"].format(job="second") in page.inner_text(
                note
            )
            assert labels["skippedParents"].format(job="third") in page.inner_text(note)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_editor_file_changed_during_read(tmp_path, browser, lang):
    labels = i18n.strings(lang)
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.out: {from: a, mode: overwrite}}"
    )
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    marker = tmp_path / "writing"
    marker.touch()
    setup = """
from pathlib import Path
read=Path.read_bytes
def reading(path):
    data=read(path)
    return data[:-2] if path.name=="orders.csv" and Path("writing").exists() else data
Path.read_bytes=reading
"""
    with editor(tmp_path, browser, lang, setup) as page:
        page.click("#verify")
        page.wait_for_selector("#report[open]")
        assert labels["readRetry"] in page.inner_text("#previewErrors")
        page.click("#closeReport")
        for button in ("#go", "#resumeRun"):
            with page.expect_response("**/run") as response:
                page.click(button)
            data = response.value.json()
            assert labels["readRetry"] in data["error"], data["error"]
            page.wait_for_selector("#resumeRun:enabled")
            assert labels["readChanged"] in page.inner_text(".n.failed")
            assert page.is_enabled("#verify")
        marker.unlink()
        with page.expect_response("**/run") as result:
            page.click("#resumeRun")
        assert result.value.json()["status"] == "success"
        page.wait_for_selector(".n.ok[data-k=publish]")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_disk(tmp_path, browser, lang):
    from icebrewer import jobs

    t = i18n.strings(lang)
    path = tmp_path / "orders.yaml"
    (tmp_path / "orders.csv").write_bytes(Path("examples/orders.csv").read_bytes())
    path.write_bytes(Path("examples/orders.yaml").read_bytes())
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "orders")
    with editor(tmp_path, browser, lang, press=True) as page:
        original = path.read_bytes()
        page.fill("#nm", "Changed")
        kept(page)
        assert path.read_bytes() == original
        # A name changes nothing of what ran.
        assert page.locator(".eg .e.finished").count() == 3
        page.reload()
        page.locator("#draftMessage").filter(has_text=t["draftRestored"]).wait_for()
        assert page.input_value("#nm") == "Changed"
        assert not page.inner_text("#st")
        undo(page)
        until(page, lambda: not drafts(tmp_path))
        page.fill("#nm", "Save me")
        kept(page)
        with page.expect_response("**/save"):
            page.click("#save")
        saved(page)
        until(page, lambda: not drafts(tmp_path))
        assert "Save me" in path.read_text()
        assert not list((tmp_path / ".icebrewer/drafts").glob("*.json"))
        page.fill("#nm", "Discard this")
        page.click('a[href="/jobs"]')
        page.click("#keepLeave")  # unsaved changes now ask
        page.locator(".draftMark").filter(has_text=t["draftLabel"]).wait_for()
        assert page.inner_text("tr:has(.draftMark) .run") == t["draftRunSaved"]
        page.locator("tr:has(.draftMark) th .title").click()
        page.wait_for_selector("#discardDraft")
        page.once("dialog", lambda d: d.accept())
        with page.expect_navigation():
            page.click("#discardDraft")
        choose_last(page)
        assert page.input_value("#nm") == "Save me"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_tabs(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang, press=True) as page:
        second = page.context.new_page()
        second.goto(page.url)
        choose_last(second)
        second.wait_for_selector("#nm")
        page.fill("#nm", "First tab")
        kept(page)
        second.fill("#nm", "Second tab")
        second.locator("#draftMessage").filter(
            has_text=i18n.strings(lang)["draftChanged"]
        ).wait_for()
        second.click("#save")
        assert second.input_value("#nm") == "Second tab"
        page.reload()
        assert page.input_value("#nm") == "First tab"
        assert "Second tab" not in (tmp_path / "orders.yaml").read_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_new(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        url = page.url.rstrip("/")
        page.goto(url + "/?file=brand.yaml&new")
        page.locator(".lb").nth(1).click()
        page.click('[data-t="sql"]')
        page.fill("#ins textarea", "")
        kept(page)
        graph = page_job(page)
        page.click('a[href="/jobs"]')
        page.click("#keepLeave")  # unsaved changes now ask
        page.locator('tr[data-id^="draft:"] th .title').click()
        page.wait_for_selector("#discardDraft")
        assert page_job(page) == graph
        assert page.input_value("#ins textarea") == ""
        page.click("#save")
        assert not (tmp_path / "brand.yaml").exists()
        assert list((tmp_path / ".icebrewer/drafts").glob("*.json"))


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_failure(tmp_path, browser, lang):
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang, press=True) as page:
        page.route("**/draft_put", lambda route: route.abort())
        page.fill("#nm", "Keep my work")
        page.locator("#draftMessage").filter(has_text=t["draftUnavailable"]).wait_for()
        page.click('a[href="/jobs"]')
        page.click("#stay")
        page.unroute("**/draft_put")
        page.fill("#nm", "Recovered")
        kept(page)
        page.reload()
        assert page.input_value("#nm") == "Recovered"
        page.click(".n[data-k=paid]")
        page.fill("#ins textarea", "postgresql://demo:sample@localhost/demo")
        page.locator("#draftMessage").filter(has_text=t["draftSecret"]).wait_for()
        draft = next((tmp_path / ".icebrewer/drafts").glob("*.json"))
        assert "postgresql://" not in draft.read_text()
        assert "postgresql://" not in page.evaluate("JSON.stringify(sessionStorage)")


def test_draft_typing(tmp_path, browser):
    # Keep the first request in flight while a second burst changes the graph.
    setup = """
from icebrewer import server
import time
original = server.request
def delayed(path, action, *a, **kw):
    if action == "draft_put":
        time.sleep(1.2)
    return original(path, action, *a, **kw)
server.request = delayed
"""
    with editor(tmp_path, browser, "en", setup, press=True) as page:
        events = []
        for event in ("request", "response"):
            page.on(
                event,
                lambda r, event=event: (
                    events.append(event) if r.url.endswith("/draft_put") else None
                ),
            )
        with page.expect_request("**/draft_put"):
            page.fill("#nm", "First")
        page.locator("#nm").press_sequentially(" and last")
        kept(page)
        assert events == ["request", "response"] * 2
        page.reload()
        assert page.input_value("#nm") == "First and last"


def drafts_request(root, path, opened, view):
    """A draft left on the disk of the job as the server opened it."""
    from icebrewer import drafts

    return drafts.request(
        root,
        "draft_put",
        dict(
            path=path.name,
            name="orders",
            revision=opened["revision"],
            state={"steps": opened["steps"], **view},
        ),
    )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_blocked_rule(tmp_path, browser, lang):
    from icebrewer import server
    from icebrewer.pipeline import parse

    path = tmp_path / "orders.yaml"
    original = (
        Path("examples/orders.yaml")
        .read_text()
        .replace("unique: id", "unique: [id, amount]\n      values: {id: [1, 3]}")
    )
    path.write_text(original)
    (tmp_path / "orders.csv").write_bytes(Path("examples/orders.csv").read_bytes())
    # The list opens the rule that is there, so two of a kind for one column can
    # only come from a restored draft.
    opened = server.request(path, "open", {})
    check = opened["steps"]["verify"]
    del check["values"]
    check["pendingRules"] = [["values", "id", [1, 3]], ["values", "id", [3]]]
    drafts_request(tmp_path, path, opened, {"sel": "verify", "tab": "cfg"})
    with editor(tmp_path, browser, lang) as page:
        page.fill("#nm", "Kept")
        kept(page)
        state = json.loads(drafts(tmp_path)[-1].read_text())["state"]
        assert len(state["steps"]["verify"]["pendingRules"]) == 2
        page.reload()
        page.click("#save")
        assert path.read_text() == original
        assert "id + amount" in page.inner_text('.checksRule[data-kind="unique"]')
        page.click('[data-drop="1"]')
        page.fill("#nm", "Changed")
        with page.expect_response("**/save"):
            page.click("#save")
        expected = parse(original)
        expected["serve"]["sales.orders"]["check"]["title"] = "Changed"
        assert parse(path.read_text()) == expected


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_failed_save_and_review(tmp_path, browser, lang):
    path = tmp_path / "orders.yaml"
    with editor(tmp_path, browser, lang, press=True) as page:
        original = path.read_bytes()
        page.fill("#nm", "Keep this change")
        with page.expect_response("**/save") as result:
            page.click("#save")
        # The example input is deliberately missing.
        assert result.value.json()["error"]
        assert path.read_bytes() == original
        kept(page)
        path.write_bytes(original + b"# outside\n")
        page.reload()
        page.wait_for_selector("#conflict[open]")
        assert page.input_value("#nm") == "Keep this change"
        assert path.read_bytes().endswith(b"# outside\n")
        page.click("#loadFile")
        saved(page)
        assert page.input_value("#nm") != "Keep this change"
        assert not list((tmp_path / ".icebrewer/drafts").glob("*.json"))


def test_draft_after_unregister(tmp_path, browser):
    from icebrewer import jobs

    path = tmp_path / "orders.yaml"
    path.write_bytes(Path("examples/orders.yaml").read_bytes())
    (tmp_path / "orders.csv").write_bytes(Path("examples/orders.csv").read_bytes())
    jobs.apply(tmp_path, path)
    with editor(tmp_path, browser, "en", press=True) as page:
        page.fill("#nm", "Detached edit")
        page.click('a[href="/jobs"]')
        page.click("#keepLeave")  # unsaved changes now ask
        page.wait_for_selector("#items .draftMark")
        page.click("tr:has(.draftMark) .more")
        page.once("dialog", lambda d: d.accept())
        page.click("#items .remove")
        # One row for the file, which leads to its draft.
        draft = page.locator('#items a.title[href^="/?draft="]')
        draft.wait_for()
        assert page.locator("#items tr:has(.draftMark)").count() == 1
        assert page.locator("#items tr", has_text="Order import").count() == 1
        path.rename(tmp_path / "moved.yaml")
        draft.click()
        page.wait_for_selector("#conflict[open]")
        assert page.input_value("#nm") == "Detached edit"
        with page.expect_response("**/save") as result:
            page.click("#keepEdits")
        assert "error" not in result.value.json()
        assert "Detached edit" in path.read_text()
        assert "Detached edit" not in (tmp_path / "moved.yaml").read_text()
        assert not list((tmp_path / ".icebrewer/drafts").glob("*.json"))


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize(
    "repair", ["path", "delimiter", "column", "check", "rename", "insert", "changed"]
)
def test_resume_repaired_input(tmp_path, browser, lang, repair):
    source = tmp_path / "orders.csv"
    source.write_text(
        "id;amount\n1;10\n" if repair == "delimiter" else "id,amount\n1,10\n"
    )
    path = tmp_path / "orders.yaml"
    filename = "missing.csv" if repair == "path" else "orders.csv"
    column = "amout" if repair in ("column", "insert") else "amount"
    minimum = 2 if repair in ("check", "rename", "changed") else 1
    path.write_text(
        f"collect: {{orders: {filename}}}\n"
        f"transform:\n  paid: {{from: orders, filter: {column} > 0}}\n"
        f"serve:\n  qa.out: {{from: paid, mode: append, check: {{min_rows: {minimum}}}}}\n"
    )
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/run") as first:
            page.click("#go")
        run_id = first.value.json()["runs"][0]["run_id"]
        page.click("#repair")
        if repair == "insert":
            page.locator(".pl").first.press("Enter")
            page.click("[data-t=sql]")
            page.fill('#ins [data-c="0"]', "SELECT id, amount AS amout FROM orders")
            page.click("#applyInsertion")
            # The server checks the new columns before the step is inserted.
            page.wait_for_selector("#applyInsertion", state="detached")
        else:
            if repair == "delimiter":
                page.click(".n[data-k=orders]")
                page.click('#ins details:has([data-c="2"]) summary')
            index, value = {
                "path": (0, "orders.csv"),
                "column": (0, "amount > 0"),
                "delimiter": (2, ";"),
            }.get(repair, (1, "1"))
            field = page.locator(f'#ins [data-c="{index}"]')
            field.fill(value)
            field.press("Tab")
        if repair == "rename":
            # Change the actual step key, not just its display title.
            with page.expect_response("**/save"):
                page.click("#save")
            saved(page)
            path.write_text(path.read_text().replace("paid", "valid"))
            page.reload()
        if repair == "changed":
            source.write_text("id,amount\n1,99\n")
        with page.expect_response("**/run") as resumed:
            page.click("#resumeRun")
        result = resumed.value.json()
        if repair == "changed":
            assert result["resume_refusal"] == "source_changed"
            page.wait_for_selector("#resumeRun:disabled")
            assert i18n.strings(lang)["resumeSource"] in page.inner_text(
                "#resumeReason"
            )
        else:
            assert result.get("status") == "success", result.get("error")
            assert result["runs"][0]["run_id"] == run_id


def held(action):
    """Keep one server action waiting while hold exists and release does not."""
    return f"""
import time
from pathlib import Path
from icebrewer import server
serve = server.request
def request(path, action, body, root, **kw):
    if action == {action!r} and Path("hold").exists():
        for _ in range(600):
            if Path("release").exists():
                break
            time.sleep(.05)
    return serve(path, action, body, root, **kw)
server.request = request
"""


def failed_append(tmp_path):
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  orders: {path: orders.csv, save_raw: raw.copy}\n"
        "serve:\n  qa.a: {from: orders, mode: append}\n"
        "  qa.b: {from: orders, mode: append, check: {min_rows: 19}}\n"
    )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_resume_withdraws_pending_start_over(tmp_path, browser, lang):
    from icebrewer import storage

    failed_append(tmp_path)
    with editor(tmp_path, browser, lang, held("append-risk")) as page:
        with page.expect_response("**/run"):
            page.click("#go")
        page.click("#repair")
        page.locator('#ins [data-c="1"]').fill("1")
        # Saved, so Resume leaves the file and its revision unchanged.
        with page.expect_response("**/save"):
            page.click("#save")
        saved(page)
        (tmp_path / "hold").touch()
        with page.expect_request("**/append-risk"):
            page.click("#restartRun")
        with page.expect_response("**/run") as resumed:
            page.click("#resumeRun")
        assert resumed.value.json()["status"] == "success"
        with page.expect_response("**/append-risk") as withdrawn:
            (tmp_path / "release").touch()
        withdrawn.value.finished()
        frames(page)
        assert not page.locator("#appendConfirm[open]").count()
        assert storage.catalog(tmp_path).load_table("qa.a").scan().count() == 2


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_runs_wait_for_inserted_step_check(tmp_path, browser, lang):
    failed_append(tmp_path)
    with editor(tmp_path, browser, lang, held("validate-insert")) as page:
        with page.expect_response("**/run") as first:
            page.click("#go")
        run_id = first.value.json()["runs"][0]["run_id"]
        page.click("#repair")
        page.locator('#ins [data-c="1"]').fill("1")
        page.locator(".pl").first.press("Enter")
        page.click("[data-t=sql]")
        page.fill('#ins [data-c="0"]', "SELECT * FROM orders")
        (tmp_path / "hold").touch()
        with page.expect_request("**/validate-insert"):
            page.click("#applyInsertion")
        for control in ("#go", "#verify", "#save", "#resumeRun", "#restartRun"):
            assert page.is_disabled(control), control
        (tmp_path / "release").touch()
        with page.expect_response("**/run") as resumed:
            page.click("#resumeRun")
        assert resumed.value.json()["runs"][0]["run_id"] == run_id


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_resize_keeps_focus_on_connector(tmp_path, browser, lang):
    failed_append(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        connector = page.locator(".pl").first
        page.locator("#go:enabled").wait_for()
        page.set_viewport_size({"width": 1440, "height": 1000})
        # The page hears of a new size at its next frame. A resize heard late
        # would be taken for the one below, and then shut the menu.
        page.evaluate(
            "new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))"
        )
        connector.focus()
        before = connector.get_attribute("transform")
        # A taller canvas fits the flow anew; the button stays on its line and keeps focus.
        page.set_viewport_size({"width": 1440, "height": 1100})
        page.evaluate(
            "new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))"
        )
        assert connector.get_attribute("transform") == before
        page.keyboard.press("Enter")
        page.locator("[data-t=sql]").wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_inactive_options(tmp_path, browser, lang):
    from icebrewer.pipeline import parse

    path = tmp_path / "orders.yaml"
    original = """collect:
  orders: {path: orders.csv, delimiter: ';', encoding: utf-8, header: false, types: {f0: text, token: text, history: text}, only_new: false, save_raw: qa.copy, read: all}
  other: {connection: example, query: 'SELECT id FROM t', row_limit: 12}
transform:
  j: {join: [orders, other], by: {f0: id}, how: left}
serve:
  qa.out:
    from: j
    mode: upsert
    key: [f0]
    replace_by: f0
    check: {unique: [f0], values: {secret: [1,2]}}
"""
    for reload in (False, True):
        path.write_text(original)
        with editor(
            tmp_path,
            browser,
            lang,
            "from icebrewer import engine;engine.execute=lambda *a,**kw:None",
        ) as page:

            def configure(key):
                open_step(page, key, leave=True)

            configure("orders")
            page.click('details:has([data-c="1"]) summary')
            page.select_option('[data-c="1"]', "true")
            page.fill('[data-c="0"]', "orders.cs")
            page.click("#saveSource")
            configure("publish")
            page.check("[data-load=append]")
            configure("other")
            page.fill('[data-c="2"]', "")
            page.fill('[data-c="1"]', "temp")
            configure("j")
            page.click('[data-f="how:inner"]')
            kept(page)
            if reload:
                page.reload()
                page.wait_for_selector("#discardDraft")
            configure("j")
            page.click('[data-f="how:left"]')
            configure("other")
            page.fill('[data-c="1"]', "")
            page.fill('[data-c="2"]', "SELECT id FROM t")
            configure("publish")
            page.check("[data-load=group]")
            configure("orders")
            page.fill('[data-c="0"]', "orders.csv")
            page.click('details:has([data-c="1"]) summary')
            assert page.input_value('[data-c="1"]') == "true"
            page.select_option('[data-c="1"]', "")
            page.click("#saveSource")
            page.fill("#rawTable", "qa.copy")
            page.fill("#nm", "Edited")
            with page.expect_response("**/save") as saved:
                page.click("#save")
            assert "error" not in saved.value.json(), saved.value.json().get("error")
            expected = parse(original)
            expected["collect"]["orders"]["title"] = "Edited"
            assert parse(path.read_text()) == expected


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_same_name(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, lang) as page:
        url = page.url.rstrip("/") + "/?file=same.yaml&new"
        ids = []
        for name in ("First", "Second"):
            page.goto(url)
            page.locator(".lb").first.click()
            page.click("[data-t=file]")
            page.fill('[data-c="0"]', "orders.csv")
            page.fill("#nm", name)
            kept(page)
            ids.append(drafts(tmp_path)[-1].stem)
            page.click('a[href="/jobs"]')
            page.click("#keepLeave")  # unsaved changes now ask
            page.wait_for_selector('tr[data-id^="draft:"]')
        assert len(set(page.locator('tr[data-id^="draft:"]').all_inner_texts())) == 2
        for i, ref in enumerate(ids):
            page.click(f'a[href="/?draft={ref}"]')
            page.wait_for_selector("#discardDraft")
            assert not page.is_visible("#conflict")
            assert not page.is_visible("#review")
            assert len(list((tmp_path / ".icebrewer/drafts").glob("*.json"))) == 2 - i
            with page.expect_response("**/save") as answered:
                page.click("#save")
            assert "error" not in answered.value.json()
            saved(page)
            until(page, lambda: len(drafts(tmp_path)) == 1 - i)
            page.click('a[href="/jobs"]')
        assert "First" in (tmp_path / "same.yaml").read_text()
        assert "Second" in (tmp_path / "same-2.yaml").read_text()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_name_taken_while_editing(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, lang) as page:
        page.goto(page.url.rstrip("/") + "/?file=live.yaml&new")
        page.locator(".lb").first.click()
        page.click("[data-t=file]")
        page.fill('[data-c="0"]', "orders.csv")
        kept(page)
        path = tmp_path / "live.yaml"
        path.write_text("collect: {other: other.csv}\n")
        page.click("#save")
        page.locator("#alert").filter(has_text="live-2.yaml").wait_for()
        assert not page.is_visible("#conflict")
        assert list((tmp_path / ".icebrewer/drafts").glob("*.json"))
        with page.expect_response("**/save") as saved:
            page.click("#save")
        assert "error" not in saved.value.json()
        assert "orders.csv" in (tmp_path / "live-2.yaml").read_text()
        assert path.read_text() == "collect: {other: other.csv}\n"


def test_draft_old_format_ignored(tmp_path, browser):
    import json

    from icebrewer import drafts, server

    path = tmp_path / "orders.yaml"
    path.write_text(
        "collect: {a: {path: orders.csv, header: false}}\n"
        "serve: {qa.test: {from: a, mode: overwrite}}\n"
    )
    (tmp_path / "orders.csv").write_text("1,10\n2,20\n3,30\n")
    opened = server.request(path, "open", {})
    opened["steps"]["a"].pop("header", None)
    ref = drafts.request(
        tmp_path,
        "draft_put",
        dict(
            path=path.name,
            name="orders",
            revision=opened["revision"],
            state={"steps": opened["steps"]},
        ),
    )
    file = drafts.file(tmp_path, ref["id"])
    file.write_text(json.dumps(dict(json.loads(file.read_text()), version=1)))
    before = file.read_bytes()
    with editor(tmp_path, browser, "en", press=True) as page:
        notice = i18n.strings("en")["draftAside"]
        page.locator("#draftMessage").filter(has_text=notice).wait_for()
        (archive,) = file.parent.glob("*.aside")
        assert str(archive.relative_to(tmp_path)) in page.inner_text("#draftMessage")
        page.fill("#nm", "New edit")
        kept(page)
        page.reload()
        page.wait_for_selector("#discardDraft")
        assert page.input_value("#nm") == "New edit"
        with page.expect_response("**/run") as response:
            page.click("#go")
        assert response.value.json()["results"]["a"]["rows"] == 3
        page.click('a[href="/jobs"]')
        page.wait_for_url("**/jobs")
        assert not page.inner_text("#draftWarning")
    assert archive.read_bytes() == before


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_object_names(tmp_path, browser, lang):
    (tmp_path / "orders.csv").write_text(
        "constructor,__proto__,toString,hasOwnProperty\n1,2,3,4\n"
    )
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  constructor: orders.csv\n  __proto__: orders.csv\n"
    )
    with editor(tmp_path, browser, lang) as page:
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.click('.n[data-k="constructor"]')
        page.fill("#nm", "hasOwnProperty")
        kept(page)
        page.reload()
        page.wait_for_selector("#discardDraft")
        assert page.input_value("#nm") == "hasOwnProperty"
        page.fill("#nm", "Temporary")
        undo(page)
        assert page.input_value("#nm") == "hasOwnProperty"
        with page.expect_response("**/run") as response:
            page.click("#go")
        results = response.value.json()["results"]
        assert results["constructor"]["rows"] == results["__proto__"]["rows"] == 1
        page.locator("#go:enabled").wait_for()
        page.click('a[href="/jobs"]')
        page.wait_for_selector('a[href*="job=orders"]')
        assert not errors


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_leave_after_rejection(tmp_path, browser, lang):
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang, press=True) as page:
        url = page.url
        page.fill("#nm", "Keep this")
        kept(page)
        page.fill("#nm", "password=FAKE_PRIVATE")
        page.locator("#draftMessage").filter(has_text=t["draftSecret"]).wait_for()
        page.click('a[href="/jobs"]')
        page.wait_for_selector("#keepLeave")
        assert page.inner_text("#keepLeave") == t["leaveDraft"]
        page.click("#keepLeave")
        page.wait_for_url("**/jobs")
        page.goto(url)
        page.wait_for_selector("#discardDraft")
        assert page.input_value("#nm") == "Keep this"


def test_connection_object_names(tmp_path, browser):
    names = ["constructor", "__proto__", "toString", "hasOwnProperty"]
    items = [
        {
            "name": n,
            "origin": "saved",
            "kind": "postgres",
            "host": "localhost",
            "port": 5432,
            "database": "example",
        }
        for n in names
    ]
    with editor(tmp_path, browser, "en") as page:

        def connections(route):
            if route.request.method == "GET":
                route.continue_()
            else:
                route.fulfill(json={"items": items, "catalog": "local"})

        page.route("**/connections", connections)
        page.goto(page.url.split("?")[0] + "connections")
        for n in names:
            page.get_by_role(
                "button", name=i18n.strings("en")["connTry"] + " · " + n, exact=True
            ).click()
        page.wait_for_function(
            "() => document.querySelectorAll('#items .ok').length === 4"
        )


def test_draft_readonly_slot(tmp_path, browser):
    from icebrewer import drafts

    (tmp_path / "orders.csv").write_bytes(Path("examples/orders.csv").read_bytes())
    path = drafts.file(tmp_path, drafts.path_id("orders.yaml"))
    path.parent.mkdir(parents=True)
    path.write_bytes(b"{")
    path.parent.chmod(0o500)
    try:
        with editor(tmp_path, browser, "ko", press=True) as page:
            page.locator("#draftMessage").filter(
                has_text=i18n.strings("ko")["draftIgnored"]
            ).wait_for()
            page.fill("#nm", "Manual edit")
            page.click('a[href="/jobs"]')
            page.click("#stay")
            with page.expect_response("**/save") as response:
                page.click("#save")
            assert "error" not in response.value.json()
            with page.expect_response("**/run") as response:
                page.click("#go")
            assert response.value.json()["status"] == "success"
            assert path.read_bytes() == b"{"
    finally:
        path.parent.chmod(0o700)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("code", ["EACCES", "EIO", "EMFILE", "ENOENT"])
def test_draft_read_retry(tmp_path, browser, lang, code):
    from icebrewer import drafts, server

    path = tmp_path / "orders.yaml"
    path.write_bytes(Path("examples/orders.yaml").read_bytes())
    opened = server.request(path, "open", {})
    opened["steps"]["publish"]["name"] = "Recovered title"
    ref = drafts.request(
        tmp_path,
        "draft_put",
        dict(
            path=path.name,
            name="orders",
            state={"steps": opened["steps"], "sel": "publish", "tab": "main"},
            revision=opened["revision"],
        ),
    )
    file = drafts.file(tmp_path, ref["id"])
    before = file.read_bytes()
    setup = f"""
import errno, os
from pathlib import Path
original=Path.open
def deny(self,*args,**kwargs):
    if self.name == {file.name!r} and not Path("restored").exists():
        raise OSError(errno.{code},os.strerror(errno.{code}))
    return original(self,*args,**kwargs)
Path.open=deny
"""
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang, setup, press=True) as page:
        page.locator("#draftMessage").filter(has_text=t["draftIgnored"]).wait_for()
        assert file.read_bytes() == before
        if code == "EACCES":
            page.focus("#nm")
            page.keyboard.press("Home")
        if code == "EIO":
            page.click(".n[data-k=paid]")
            condition = page.locator("#ins textarea").first
            first_text = condition.input_value()
            condition.fill("amount > 5")
        (tmp_path / "restored").touch()
        if code == "EACCES":
            title = page.input_value("#nm")
            page.wait_for_timeout(2300)
            assert page.evaluate("document.activeElement.id") == "nm"
            assert page.evaluate("document.activeElement.selectionStart") == 0
            page.keyboard.type("X")
            assert page.input_value("#nm") == "X" + title
            undo(page)
        if code == "EIO":
            page.wait_for_timeout(2300)
            assert condition.input_value() == "amount > 5"
            assert file.read_bytes() == before
            # Nothing is unsaved any more, and the field still has the focus.
            condition.fill(first_text)
            page.locator("#saveState.clean").wait_for()
            assert condition.evaluate("e => e === document.activeElement")
            condition.blur()
        page.locator("#draftMessage").filter(has_text=t["draftRestored"]).wait_for()
        assert page.input_value("#nm") == "Recovered title"
        assert file.read_bytes() == before


def list_again(page):
    """The jobs page, shown again, asks for its list."""
    with page.expect_response("**/list") as listed:
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    listed.value.finished()
    frames(page)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_draft_jobs_warning_recovery(tmp_path, browser, lang):
    drafts_of = drafts
    with editor(tmp_path, browser, lang, press=True) as page:
        page.fill("#nm", "Draft for Jobs")
        kept(page)
        (path,) = drafts_of(tmp_path)
        path.chmod(0)
        try:
            page.click('a[href="/jobs"]')
            page.click("#keepLeave")  # unsaved changes now ask
            warning = page.locator("#draftWarning")
            warning.filter(has_text=i18n.strings(lang)["draftIgnored"]).wait_for()
            page.evaluate("""() => {
              window.notices = [];
              const el = document.getElementById("draftWarning");
              new MutationObserver(() => notices.push(el.textContent))
                .observe(el, {childList:true, subtree:true, characterData:true});
            }""")
            list_again(page)
            assert page.evaluate("notices") == []
        finally:
            path.chmod(0o600)
        list_again(page)
        page.wait_for_function("() => notices.length")
        assert warning.inner_text() == ""
        assert page.evaluate("notices") == [""]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_file_chooser(tmp_path, browser, lang):
    from icebrewer.pipeline import parse

    project = tmp_path / "project"
    (project / "data/2026년 자료").mkdir(parents=True)
    (project / "empty").mkdir()
    for name in ("daily[1].csv", "daily1.csv", "고객 목록.csv"):
        (project / "data" / name).write_text("id\n1\n")
    outside = tmp_path / "shared"
    outside.mkdir()
    (outside / "q4.parquet").write_text("x")
    (project / "orders.yaml").write_text(
        "collect: {a: data/daily1.csv}\nserve: {qa.a: {from: a, mode: overwrite}}"
    )
    text = i18n.strings(lang)
    with editor(project, browser, lang) as page:
        page.locator(".lb").first.click()
        page.click("[data-t=file]")
        field = page.locator('#ins [data-c="0"]')
        menu = page.locator("#pathMenu")
        page.wait_for_selector("#fileChoices option", state="attached")

        # Opening the chooser on a new step does not call the field unfinished.
        page.click("#browseFiles")
        page.locator("#chooser .chooserItem").first.wait_for()
        assert not page.locator("#ins .fieldError").first.inner_text()
        page.keyboard.press("Escape")

        # Suggestions on an empty field, by mouse and by keyboard.
        field.click()
        menu.locator("button", has_text="daily[[]1].csv").click()
        assert field.input_value() == "data/daily[[]1].csv"
        assert menu.is_hidden()
        field.fill("")
        field.press("ArrowDown")
        page.keyboard.press("Escape")
        assert menu.is_hidden() and field.input_value() == ""

        def current():
            return page.locator("#chooserCrumbs [aria-current]").inner_text()

        def arrive(name):
            page.locator("#chooserCrumbs [aria-current]", has_text=name).wait_for()

        def open_chooser():
            page.click("#browseFiles")
            page.locator("#chooser .chooserItem").first.wait_for()

        open_chooser()
        assert current() == "project"
        assert page.locator("#chooserTitle").inner_text() == text["browseTitle"]
        # Keyboard: past the parent row, open a folder, filter and choose.
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        arrive("data")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Backspace")
        arrive("project")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        arrive("data")
        page.keyboard.type("nothing")
        assert page.locator(".chooserEmpty").inner_text() == text["browseNoMatch"]
        page.fill("#chooserFilter", "고객")
        page.keyboard.press("Enter")
        assert page.locator("#chooser").is_hidden()
        assert field.input_value() == "data/고객 목록.csv"
        assert "CSV" in page.inner_text(".n.s")
        assert page.locator("#csvTypes").is_visible()

        # One choice is one undo step.
        undo(page)
        assert [s for s in steps(page).values() if s["type"] == "file" and not s.get("path")]
        undo(page, redo=True)
        page.locator(".n", has_text="목록.csv").click()

        # It starts beside the current path. Escape closes without a change.
        open_chooser()
        assert current() == "data"
        page.keyboard.press("Escape")
        assert field.input_value() == "data/고객 목록.csv"

        open_chooser()
        page.click("#chooserProject")
        arrive("project")
        page.locator(".chooserItem", has_text="empty").click()
        arrive("empty")
        assert page.locator(".chooserEmpty").inner_text() == text["browseEmpty"]
        page.click("#chooserHome")
        # Home is the HOME of the editor process, here the project itself.
        arrive("project")
        page.locator(f'#chooserCrumbs [data-folder="{tmp_path.resolve()}"]').click()
        arrive(tmp_path.name)
        page.locator(".chooserItem", has_text="shared").click()
        arrive("shared")
        page.locator(".chooserItem", has_text="q4.parquet").click()
        assert field.input_value() == str(outside.resolve() / "q4.parquet")

        open_chooser()
        page.click("#chooserProject")
        arrive("project")
        page.locator(".chooserItem", has_text="data").click()
        arrive("data")
        page.click('[data-pattern=".csv"]')
        assert field.input_value() == "data/*.csv"

        # The draft keeps the choice.
        kept(page)
        page.reload()
        page.locator(".n", has_text="*.csv").click()
        assert field.input_value() == "data/*.csv"

        # A real bracketed name is written so that it is not a pattern.
        field.fill("")
        open_chooser()
        page.click("#chooserProject")
        arrive("project")
        page.locator(".chooserItem", has_text="data").click()
        arrive("data")
        page.locator(".chooserItem", has_text="daily[1].csv").click()
        step = chosen(page)
        assert steps(page)[step]["path"] == "data/daily[[]1].csv"
        page.click("#del")
        assert step not in keys(page)

        # A pattern that starts with * stays text in the saved YAML.
        (project / "top.csv").write_text("id\n1\n")
        page.locator(".n[data-k=a]").click()
        open_chooser()
        page.click("#chooserProject")
        arrive("project")
        page.click('[data-pattern=".csv"]')
        with page.expect_response("**/save"):
            page.keyboard.press("ControlOrMeta+s")
        assert parse((project / "orders.yaml").read_text())["collect"]["a"] == "*.csv"


def test_file_chooser_capped_folder(tmp_path, browser):
    for i in range(1100):
        (tmp_path / f"part-{i:04}.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, "en") as page:
        page.locator(".lb").first.click()
        page.click("[data-t=file]")
        page.click("#browseFiles")
        page.locator(".chooserItem").first.wait_for()
        assert "1,000 of 1,100" in page.inner_text("#chooserNote")
        close, last = page.locator("#chooserClose"), page.locator(".chooserItem").last
        last.scroll_into_view_if_needed()
        assert close.is_visible() and close.bounding_box()["y"] < 720
        page.fill("#chooserFilter", "part-1099")
        page.wait_for_function(
            "() => document.querySelectorAll('.chooserItem').length === 1"
        )
        page.keyboard.press("Enter")
        assert page.input_value('#ins [data-c="0"]') == "part-1099.csv"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_file_chooser_tells_folders_from_files(tmp_path, browser, lang):
    for folder in ("data", "empty", "locked"):
        (tmp_path / folder).mkdir()
    for name in ("orders.csv", "events.jsonl.gz", "sales.parquet", "notes.txt"):
        (tmp_path / name).write_text("id\n1\n")
    text = i18n.strings(lang)
    locked = tmp_path / "locked"
    locked.chmod(0)
    try:
        with editor(tmp_path, browser, lang) as page:
            page.locator(".lb").first.click()
            page.click("[data-t=file]")
            page.click("#browseFiles")
            rows = page.locator("#chooserList .chooserItem")
            up = page.locator(".chooserParent")
            rows.first.wait_for()

            def arrive(name):
                page.locator(
                    "#chooserCrumbs [aria-current]", has_text=name
                ).wait_for()

            # One icon column, so every name starts at the same place.
            lefts = page.locator("#chooserList button .c-name").evaluate_all(
                "names => names.map(n => n.getBoundingClientRect().left)"
            )
            assert len(set(lefts)) == 1
            sizes = page.locator(".chooserIcon").evaluate_all(
                "icons => icons.map(i => i.getBoundingClientRect().width)"
            )
            assert set(sizes) == {18}
            kinds = dict(
                zip(
                    rows.locator(".c-name").all_inner_texts(),
                    rows.locator(".c-kind").all_inner_texts(),
                )
            )
            folder = text["browseFolder"]
            assert kinds == {
                "data": folder,
                "empty": folder,
                "locked": folder,
                "events.jsonl.gz": "JSON Lines (gzip)",
                "notes.txt": text["browseText"],
                "orders.csv": "CSV",
                "sales.parquet": "Parquet",
            }
            chevrons = rows.locator(".c-go").all_inner_texts()
            assert chevrons == ["›"] * 3 + [""] * 4
            weights = rows.locator(".c-name").evaluate_all(
                "names => names.map(n => getComputedStyle(n).fontWeight)"
            )
            assert weights == ["700"] * 3 + ["400"] * 4
            data = rows.filter(has_text="data")
            label = text["browseOpen"].replace("{name}", "data")
            assert data.get_attribute("aria-label") == label
            assert data.get_attribute("title") == label
            assert rows.filter(has_text="orders.csv").get_attribute(
                "aria-label"
            ) == text["browseChoose"].replace("{name}", "orders.csv")
            # The divider sits between the last folder and the first file.
            assert page.evaluate(
                "() => [...document.querySelector('#chooserList').children]"
                ".map(e => e.dataset.kind || e.tagName).join()"
            ) == "DIV,parent,folder,folder,folder,HR,file,file,file,file"

            # The parent row survives a filter and Enter does not open it.
            assert up.inner_text() == text["browseParent"]
            page.fill("#chooserFilter", "zzz")
            assert up.is_visible() and page.locator(".chooserEmpty").is_visible()
            page.keyboard.press("Enter")
            arrive(tmp_path.name)
            page.fill("#chooserFilter", "ord")
            assert up.is_visible() and not page.locator(".chooserDivider").count()
            page.keyboard.press("Enter")
            assert page.input_value('#ins [data-c="0"]') == "orders.csv"

            page.fill('#ins [data-c="0"]', "")
            page.click("#browseFiles")
            rows.first.wait_for()
            for name, message in (("empty", "browseEmpty"), ("locked", "browseDenied")):
                if name == "locked" and os.access(locked, os.R_OK):
                    continue
                rows.filter(has_text=name).click()
                arrive(name)
                assert page.locator(".chooserEmpty").inner_text() == text[message]
                up.click()
                arrive(tmp_path.name)
            # One click on the parent row goes up, to the root and no further.
            up.click()
            arrive(tmp_path.parent.name)
            page.locator('#chooserCrumbs [data-folder="/"]').click()
            arrive("/")
            assert not up.count()

            # Narrow windows keep names, kinds and the footer in view.
            page.click("#chooserProject")
            arrive(tmp_path.name)
            page.set_viewport_size({"width": 400, "height": 700})
            assert page.locator("#chooserList").evaluate(
                "list => list.scrollWidth <= list.clientWidth"
            )
            assert page.locator("#chooserClose").is_visible()
            # Every date stays on one line, and Close stays inside a short window.
            page.set_viewport_size({"width": 1280, "height": 500})
            assert set(
                page.locator(".chooserItem .c-time").evaluate_all(
                    "cells => cells.map(c => c.getClientRects().length === 1 && "
                    "c.offsetHeight < 24)"
                )
            ) == {True}
            box = page.locator("#chooser").bounding_box()
            close = page.locator("#chooserClose").bounding_box()
            assert close["y"] + close["height"] <= box["y"] + box["height"]
    finally:
        locked.chmod(0o700)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_preview_actions_stay_visible(tmp_path, browser, lang):
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  a: {path: a.csv}\nserve:\n"
        + "".join(f"  qa.table_{i}: {{from: a, mode: overwrite}}\n" for i in range(6))
    )
    (tmp_path / "a.csv").write_text("id,value\n" + "1,2\n" * 80)
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1280, "height": 400})

        def scrolled():
            preview(page, "a")
            page.locator("#report .pvRows td").first.wait_for()
            for part in (".pvRows", ".pvSteps"):
                assert page.locator("#report " + part).evaluate(
                    "e=>{e.scrollTop=e.scrollHeight;return e.scrollTop>0}"
                ), part
            # Only the rows and the list move, and the names of the columns stay.
            assert page.locator("#report").evaluate("e=>e.scrollHeight<=e.clientHeight")
            assert page.locator("#report .pvRows").evaluate(
                "e=>{const box=e.getBoundingClientRect();return e.querySelector('thead')"
                ".contains(document.elementFromPoint(box.x+30,box.y+8))}"
            )

        def press_in_place(selector):
            # Locator.click would scroll the button back into view first.
            point = page.locator(selector).evaluate(
                "e=>{const r=e.getBoundingClientRect(),"
                "x=r.x+r.width/2,y=r.y+r.height/2;"
                "return document.elementFromPoint(x,y)===e?{x,y}:null}"
            )
            assert point, selector + " scrolled out of reach"
            page.mouse.click(point["x"], point["y"])

        scrolled()
        # Nothing scrolls through above or beside the title.
        assert page.locator("#report").evaluate(
            "e=>{const r=e.getBoundingClientRect(),bar=e.firstElementChild;"
            "return [r.left+20,r.left+r.width/2,r.right-40].every(x=>"
            "bar.contains(document.elementFromPoint(x,r.top+2)))}"
        )
        for _ in range(12):
            page.keyboard.press("Shift+Tab")
            assert page.evaluate(
                "()=>{const e=document.activeElement,bar=document.querySelector("
                "'#report .pvHead');return !e.closest('.pvBody')||"
                "e.getBoundingClientRect().bottom>bar.getBoundingClientRect().bottom}"
            )
        press_in_place("#closeReport")
        page.locator("#report").wait_for(state="hidden")
        scrolled()
        with page.expect_response("**/run") as response:
            press_in_place("#loadNow")
        assert "error" not in response.value.json()
        page.locator("#cv:not(.live) .n.ok").first.wait_for(state="attached")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_large_counts_have_separators(tmp_path, browser, lang):
    rows = 1234567
    total = rows * (rows + 1) // 2
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  a: {path: a.csv}\nserve:\n  qa.big: {from: a, mode: overwrite}\n"
    )
    (tmp_path / "a.csv").write_text(
        "id\n" + "".join(f"{i}\n" for i in range(1, rows + 1))
    )
    register = (
        "from pathlib import Path\nfrom icebrewer import jobs\n"
        "jobs.apply(Path.cwd(), Path('orders.yaml'), None)"
    )
    with editor(tmp_path, browser, lang, register) as page:
        page.set_default_timeout(60000)

        def check(expected="1,234,567"):
            text = page.evaluate(
                "()=>[document.body.innerText,...[...document.querySelectorAll("
                "'[title],[aria-label],[data-change]')].filter(e=>e.getClientRects()"
                ".length).flatMap(e=>[e.title,e.ariaLabel,e.dataset.change])]"
                ".join('\\n')"
            )
            assert expected in text, text
            for bare in (str(rows), str(total), "1.2M"):
                assert bare not in text, text

        page.click("#go")
        page.locator("#cv:not(.live) .n.ok").nth(1).wait_for()
        check()
        # Ten digits fit on a card without clipping or covering its neighbours.
        assert page.locator(".n").first.evaluate(
            "(e,text)=>{const s=e.querySelector('small span:last-child');"
            "s.textContent=text;"
            "return s.scrollWidth<=s.clientWidth && e.offsetHeight===84}",
            "1,234,567,890" + i18n.strings(lang)["rows"],
        )
        preview(page)
        if page.locator("#flowAll").count():
            page.click("#flowAll")
            calculated(page)
        check()
        page.click("#report [data-view=about]")
        check(f"1,234,567 / {total:,}")
        assert page.locator("#report .pvAbout td.r").first.evaluate(
            "e=>getComputedStyle(e).textAlign==='right'"
        )
        page.click("#closeReport")
        page.click("#railLogs")
        page.locator("#runs tbody tr").first.wait_for()
        check()
        run_view(page)
        check()
        page.goto(urljoin(page.url, "/jobs"))
        page.locator("#items tr").first.wait_for()
        assert str(rows) not in page.inner_text("body")


_STEPS = """collect:
  orders: orders.csv
  users: users.csv
transform:
  paid: {filter: "status = 'paid'", from: orders}
  unique: {dedupe: id, from: paid}
  joined: {join: [unique, users], by: user_id, how: inner}
  by_user: {group_by: user_id, metrics: {total: "sum(amount)"}, from: joined}
  none: {filter: "amount > 999", from: orders}
serve:
  qa.orders: {from: joined, mode: overwrite}
  qa.totals: {from: by_user, mode: overwrite}
  qa.empty: {from: none, mode: overwrite}
"""


def steps_project(root):
    (root / "orders.yaml").write_text(_STEPS)
    (root / "orders.csv").write_text(
        "id,user_id,status,amount\n1,1,paid,10\n1,1,paid,10\n2,2,paid,20\n"
        "3,3,paid,30\n4,1,open,40\n"
    )
    # Two rows for one user make the join grow, and user 3 has none.
    (root / "users.csv").write_text("user_id,name\n1,a\n2,b\n2,c\n")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_cards_show_result_rows(tmp_path, browser, lang):
    t = i18n.strings(lang)

    def count(n):
        return f"{n}{t['row' if n == 1 else 'rows']}"

    expected = dict(orders=5, users=3, paid=4, unique=3, joined=3, by_user=2, none=0)
    # What a step did to the rows of its input stands after its own count.
    did = dict(paid=" −1", unique=" −1", none=" −5")
    did["joined"] = " " + t["changeColumn"].format(n="+1")
    steps_project(tmp_path)
    with editor(tmp_path, browser, lang) as page:

        def card(key):
            return page.locator(f".n[data-k={key}] small span:last-child")

        def check():
            for key, rows in expected.items():
                assert card(key).text_content() == count(rows) + did.get(key, ""), key
            # No card carries a difference to its input.
            assert not page.locator(".n[data-change]").count()

        preview(page)
        assert t["notLoaded"] in page.inner_text("#report header")
        for key, rows in expected.items():
            line = page.locator(f'#report .pvSteps [data-k="{key}"] .c')
            assert line.text_content() == count(rows), key
        before = page.inner_text("#cv")
        page.click("#closeReport")
        # The window alone shows what was calculated. A card says only what its
        # step did to the rows, and no count of its own.
        assert page.inner_text("#cv") == before
        for n in (0, 2, 3, 4):
            assert count(n) not in before
        with page.expect_response("**/run"):
            page.click("#go")
        page.locator("#cv:not(.live) .n.ok[data-k=unique]").wait_for()
        check()
        warned = page.locator(".n.warned[data-k=joined]")
        assert t["multiplied"] in warned.get_attribute("title")
        assert "⚠" in card("joined").evaluate(
            "e=>getComputedStyle(e,'::before').content"
        )
        # Keyboard focus puts the warning into words above the card.
        page.locator(".n[data-k=unique]").focus()
        for _ in range(20):
            page.keyboard.press("Tab")
            if page.evaluate("document.activeElement.dataset.k==='joined'"):
                break
        assert t["multiplied"] in warned.evaluate(
            "e=>getComputedStyle(e,'::after').content"
        )
        page.locator(".n").filter(has_text="qa.orders").click()
        page.locator("#ins .tabs [data-b=main]").click()
        removed = t["rowsRemoved"].format(count=count(1))
        chain = page.locator("#ins .chain")
        line = chain.locator("[data-step=unique]")
        assert line.inner_text().split("\n") == ["unique", count(3), removed]
        assert "-1" not in chain.inner_text()
        assert chain.locator("[aria-current=step] .name").text_content() == "qa.orders"
        inputs = page.locator("#ins p").filter(has_text=t["input"] + " · ")
        assert inputs.inner_text().endswith(count(3))
        # The snapshot holds the same number as the table's line, so it is said once.
        assert t["committed"] not in page.inner_text("#ins")
        line.click()
        assert page.locator(".n.s[data-k=unique]:focus").count()
        # The list stays, up to this step and on to the table it was left from.
        assert chain.locator("[aria-current=step] .name").text_content() == "unique"
        assert chain.locator(".name").all_text_contents()[-1] == "qa.orders"
        panel = page.inner_text("#ins")
        assert t["rowsRemoved"].format(count=count(1)) in panel
        assert f"{t['exactRows']} · {count(3)}" in panel
        assert f"{t['duplicates_removed']} · {count(1)}" in panel
        chain.locator("[data-step=orders]").click()
        assert chain.locator("[aria-current=step] .name").text_content() == "orders"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_no_old_counts_while_running(tmp_path, browser, lang):
    steps_project(tmp_path)
    with editor(tmp_path, browser, lang, _PAUSE_FIRST) as page:
        page.click("#verify")
        page.locator("#report[open]").wait_for()
        page.click("#closeReport")
        page.click("#go")
        page.wait_for_selector(".n.running")
        rows = i18n.strings(lang)["rows"]
        for key in ("joined", "by_user"):
            card = page.locator(f".n[data-k={key}]")
            assert rows not in card.text_content()
            assert rows not in card.get_attribute("aria-label")
        page.locator("#cv:not(.live) .n.ok[data-k=unique]").wait_for()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_logo_goes_home(tmp_path, browser, lang):
    name = i18n.strings(lang)["homeLink"]
    with editor(tmp_path, browser, lang) as page:
        home = page.get_by_role("link", name=name)
        assert home.get_attribute("href") == "/jobs"
        # Modified clicks stay with the browser, which opens a new tab.
        assert not home.evaluate(
            "e=>{let taken;addEventListener('click',v=>{taken=v.defaultPrevented;"
            "v.preventDefault()},{once:true});e.dispatchEvent(new MouseEvent('click',"
            "{bubbles:true,cancelable:true,metaKey:true}));return taken}"
        )
        page.locator(".lb").nth(1).click()
        page.click("[data-t=filt]")
        home.focus()
        page.keyboard.press("Enter")
        # An unsaved change asks first, from the logo as from the Jobs link.
        page.locator("#leave[open]").wait_for()
        page.click("#stay")
        for path in ("/jobs", "/connections"):
            page.goto(page.url.split("?")[0].rstrip("/").removesuffix("/jobs") + path)
            home = page.get_by_role("link", name=name)
            assert home.get_attribute("href") == "/jobs"
            home.click()
            page.wait_for_url("**/jobs")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_long_row_chain(tmp_path, browser, lang):
    t = i18n.strings(lang)
    long = "keep_only_orders_that_have_been_paid_in_full_01"
    names = [long] + [f"step_{i:02}" for i in range(2, 31)]
    text = "collect:\n  orders: orders.csv\ntransform:\n"
    for source, name in zip(["orders", *names], names):
        text += f'  {name}: {{filter: "id > 0", from: {source}}}\n'
    text += f"serve:\n  qa.long: {{from: {names[-1]}, mode: overwrite}}\n"
    (tmp_path / "orders.yaml").write_text(text)
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/run"):
            page.click("#go")
        page.click("#switchView")
        page.locator(".cells button.ok").nth(31).wait_for()
        page.fill("#findStep", "qa.long")
        page.press("#findStep", "Enter")
        page.locator("#ins .tabs [data-b=main]").click()
        chain = page.locator("#ins .chain")
        fold = chain.locator("summary")
        assert fold.inner_text() == t["foldedSteps"].format(count=26)
        assert chain.locator("button:visible").count() == 6
        assert chain.evaluate("e=>e.scrollWidth<=e.clientWidth")
        fold.click()
        # Source first, table last, in the order a screen reader meets them.
        assert chain.locator(".name").all_text_contents() == [
            "orders",
            *names,
            "qa.long",
        ]
        # From a step the list stays, so the next one is a click away.
        for line in (
            chain.locator(f"[data-step={long}]"),
            chain.locator("[data-step=step_15]"),
            chain.locator("button").last,
        ):
            key = line.get_attribute("data-step")
            line.click()
            chain.locator(f"[data-step={key}][aria-current=step]").wait_for()
            assert chain.locator("[aria-current]").count() == 1



@pytest.mark.parametrize("lang", ["en", "ko"])
def test_bundled_font_loads_without_other_hosts(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        origin = page.url.split("/?")[0].rstrip("/")
        outside, problems = [], []
        page.on(
            "request",
            lambda r: None if r.url.startswith(origin) else outside.append(r.url),
        )
        page.on("console", lambda m: m.type == "error" and problems.append(m.text))
        for route in ("/jobs", "/connections", "/?file=orders.yaml"):
            page.goto(origin + route)
            page.evaluate("document.fonts.ready.then(() => 0)")
            loaded = page.evaluate(
                "[...document.fonts].filter(f => f.status == 'loaded')"
                ".map(f => f.weight)"
            )
            assert {"600", "700"} <= set(loaded), route
            assert page.evaluate(
                "getComputedStyle(document.body).fontFamily"
            ).startswith(("Pretendard", '"Pretendard"'))
        assert not outside and not problems


@pytest.mark.parametrize("remove", ["other", "line"])
def test_insert_after_something_else_is_removed(tmp_path, browser, remove):
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {b: orders.csv, a: orders.csv}\n"
        "serve: {qa.b: {from: b, mode: overwrite}, qa.a: {from: a, mode: overwrite}}"
    )
    with editor(tmp_path, browser, "en") as page:
        before = i18n.strings("en")["beforeStep"].format(name="qa.a")
        line = page.get_by_role("button", name=before).get_attribute("data-p")
        page.get_by_role("button", name=before).press("Enter")
        page.click("[data-t=sql]")
        page.fill('#ins [data-c="0"]', "SELECT * FROM a")
        if remove == "other":
            # The line to insert into moves up in the list.
            page.locator(".n[data-k=publish]").click()
            page.click("#del")
            page.locator(".n[data-k=query]").click()
            page.click("#applyInsertion")
            page.wait_for_selector("#applyInsertion", state="detached")
            assert steps(page)["publish_2"]["inputs"] == ["query"]
        else:
            # Without that line there is nothing left to insert into.
            click_line(page, line)
            page.click("#del")
            page.locator(".n[data-k=query]").click()
            assert page.locator("#applyInsertion").count() == 0
            kept(page)
            state = json.loads(drafts(tmp_path)[-1].read_text())["state"]
            assert state["pendingInsert"] == []


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_composing_enter_does_not_choose_a_file(tmp_path, browser, lang):
    (tmp_path / "매출.csv").write_text("id\n1\n")
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.a: {from: a, mode: overwrite}}"
    )
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=a]").click()
        page.click("#browseFiles")
        page.fill("#chooserFilter", "매")
        page.locator("#chooserList .chooserItem").filter(has_text="매출").wait_for()
        # The Enter which only finishes a Korean syllable.
        for event in (
            {"key": "Enter", "isComposing": True},
            {"key": "Enter", "keyCode": 229, "isComposing": False},
        ):
            page.dispatch_event("#chooserFilter", "keydown", event)
            assert page.locator("#chooser[open]").count() == 1
        page.press("#chooserFilter", "Enter")
        page.locator("#chooser[open]").wait_for(state="detached")
        assert page.input_value('#ins [data-c="0"]').endswith("매출.csv")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_jobs_asks_again_for_files_it_could_not_list(tmp_path, browser, lang):
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.a: {from: a, mode: overwrite}}"
    )
    (tmp_path / "orders.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, lang) as page:
        calls = []

        def once(route):
            calls.append(1)
            route.abort() if len(calls) == 1 else route.continue_()

        page.route("**/files", once)
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        page.locator("#items tr[data-file='orders.yaml']").wait_for(timeout=60_000)
        assert page.inner_text("#error") == ""


@pytest.mark.parametrize("button", ["#save", "#go"])
def test_a_refused_save_or_run_says_why(tmp_path, browser, button):
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\nserve: {qa.a: {from: a, mode: overwrite}}"
    )
    (tmp_path / "orders.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, "en") as page:
        other = page.context.new_page()
        other.goto(page.url)
        other.locator(".n").first.wait_for()
        for tab, name in [(page, "one"), (other, "two")]:
            tab.locator(".n[data-k=a]").click()
            with tab.expect_response("**/draft_put"):
                tab.fill("#nm", name)
        other.locator("#draftNotice").filter(
            has_text=i18n.strings("en")["draftChanged"]
        ).wait_for()
        other.click(button)
        if button == "#save":
            # Save asks what to do beside another's draft.
            asked = other.locator("#conflict[open] #changedTitle")
            asked.wait_for()
            assert asked.inner_text() == i18n.strings("en")["draftOtherTitle"]
            return
        other.wait_for_function(
            "text => document.getElementById('alert').textContent === text",
            arg=i18n.strings("en")["draftChanged"],
        )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_nested_values_in_preview_and_snapshot(tmp_path, browser, lang):
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.jsonl}\nserve: {qa.a: {from: a, mode: overwrite}}"
    )
    (tmp_path / "orders.jsonl").write_text(
        '{"id":1,"meta":{"k":"v"},"tags":[{"n":1}]}\n'
    )
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.locator(".n.ok[data-k=publish]").wait_for()
        preview(page)
        shown = page.locator("#report .pvRows td").filter(has_text='{"k":"v"}')
        shown.first.wait_for()
        page.click("#closeReport")
        page.reload()
        page.locator(".n[data-k=publish]").click()
        cell = page.locator("#snapshotRows td").filter(has_text='{"k":"v"}')
        cell.wait_for()


@pytest.mark.parametrize(
    "event",
    [
        {"key": "Enter", "isComposing": True},
        # Safari ends the composition before it sends this keydown.
        {"key": "Enter", "keyCode": 229, "isComposing": False},
    ],
    ids=["chrome", "safari"],
)
def test_composing_enter_in_the_search_boxes(tmp_path, browser, event):
    names = [f"열{i}" for i in range(12)]
    (tmp_path / "orders.csv").write_text(",".join(names) + "\n" + "1," * 11 + "1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\n"
        "transform:\n"
        "  t: {from: a, columns: {끝: {from: 열11}}}\n"
        "  s: {from: t, group_by: '\"열0\"', metrics: {n: count(*)}}\n"
        "serve: {qa.a: {from: s, mode: overwrite}}\n"
    )

    def composing_enter(box):
        # The Enter which only finishes a Korean syllable.
        box.dispatch_event("keydown", event)

    with editor(tmp_path, browser, "ko") as page:
        # The column picker.
        page.locator(".n[data-k=s]").click()
        page.click('[data-f="addGroup"]')
        search = page.locator('[data-f="addGroup:search"]')
        search.fill("열1")
        composing_enter(search)
        assert steps(page)["s"]["group_by"] == '"열0"'
        search.press("Enter")
        assert steps(page)["s"]["group_by"] != '"열0"'
        # The column search of the tidy step.
        page.locator(".n[data-k=t]").click()
        search = page.locator('#tidy [data-f="search"]')
        search.fill("열1")
        composing_enter(search)
        assert page.evaluate("document.activeElement.dataset.f") == "search"
        # The table finder.
        page.locator(".n[data-k=publish]").click()
        page.click('#tableStep [data-kind="existing"]')
        page.click("#findTable")
        page.fill("#fdSearch", "qa.새표")
        composing_enter(page.locator("#fdSearch"))
        assert page.locator("#finderDlg[open]").count() == 1


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_late_connection_list_keeps_the_typed_form(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        waiting = []
        page.route("**/connections", lambda route: waiting.append(route))
        page.goto(page.url.split("?")[0].rstrip("/") + "/connections?add")
        page.click("#open")
        page.click("#manual")
        page.fill("#name", "shop")
        waiting[0].continue_()
        page.locator("#locations section").wait_for()
        assert page.input_value("#name") == "shop"


@pytest.mark.parametrize(
    "answer",
    [{"failure": "no route"}, {"items": [], "catalog": "local", "override": None}],
    ids=["refused", "saved"],
)
def test_a_late_save_leaves_a_newer_connection_form_alone(tmp_path, browser, answer):
    with editor(tmp_path, browser, "en") as page:
        page.goto(page.url.split("?")[0].rstrip("/") + "/connections")
        page.locator("#locations section").wait_for()
        waiting = []
        page.route("**/connections", lambda route: waiting.append(route))

        def open_form(name):
            page.click("#open")
            page.click("#manual")
            page.fill("#name", name)
            page.fill("#host", "localhost")
            page.fill("#user", "reader")
            page.fill("#database", "db")

        open_form("first")
        page.click("#save")
        page.click("#cancel")
        open_form("second")
        with page.expect_response("**/connections"):
            waiting[0].fulfill(json=answer)
        page.locator("#save:not([disabled])").wait_for()
        assert page.input_value("#name") == "second"
        assert page.inner_text("#feedback") == ""
        assert page.locator("#anyway").is_hidden()


def test_a_filter_typed_while_a_folder_loads_keeps_the_folder(tmp_path, browser):
    for i in range(1100):
        (tmp_path / f"part-{i:04}.csv").write_text("id\n1\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "inside.csv").write_text("id\n1\n")
    (tmp_path / "sub" / "other.csv").write_text("id\n1\n")
    with editor(tmp_path, browser, "en") as page:
        page.locator(".lb").first.click()
        page.click("[data-t=file]")
        page.click("#browseFiles")
        folder = page.locator("#chooserList .chooserItem").filter(has_text="sub")
        folder.wait_for()
        waiting = []
        page.route(
            "**/browse", lambda r: r.continue_() if waiting else waiting.append(r)
        )
        folder.click()
        page.fill("#chooserFilter", "insi")
        page.wait_for_timeout(300)  # The filter waits 150 ms before it asks.
        waiting[0].continue_()
        page.locator("#chooserCrumbs [aria-current]", has_text="sub").wait_for()
        row = page.locator("#chooserList .chooserItem:not(.chooserParent)")
        row.filter(has_text="other.csv").wait_for(state="detached")
        assert row.count() == 1


def test_a_run_which_loads_no_rows_has_a_history(tmp_path, browser):
    (tmp_path / "orders.csv").write_text("id\n1\n2\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: orders.csv}\n"
        "transform: {none: {from: a, sql: 'SELECT * FROM a WHERE id = 0'}}\n"
        "serve: {qa.a: {from: none, mode: append}}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        with page.expect_response("**/run") as response:
            page.click("#go")
        answer = response.value.json()
        assert "history_error" not in answer
        assert answer["history"]["publish"][0]["added"] == 0


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_an_export_failure_stays_with_its_snapshot(tmp_path, browser, lang):
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text("""collect: {a: orders.csv}
serve:
  sales.orders: {from: a, mode: upsert, key: id}
""")
    source = tmp_path / "orders.csv"
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=publish]").click()
        for count, amount in enumerate(["10", "99"], 1):
            source.write_text(f"id,amount\n1,{amount}\n")
            # The run starts a process, which takes longer on a busy computer.
            with page.expect_response("**/run", timeout=60000):
                page.click("#go")
            expect(page.locator(".sn[data-s]")).to_have_count(count)
        page.route(
            "**/export",
            lambda route: route.fulfill(
                status=200, content_type="application/json", body='{"error":"disk full"}'
            ),
        )
        page.click("#exportTable")
        said = page.locator("#exportTable + span")
        expect(said).to_have_text("disk full")
        page.click(".sn[data-s='0']")
        expect(said).to_have_text("")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_choosing_a_snapshot_again_reads_its_rows_again(tmp_path, browser, lang):
    (tmp_path / "orders.yaml").write_text("""collect: {a: orders.csv}
serve:
  sales.orders: {from: a, mode: upsert, key: id}
""")
    source = tmp_path / "orders.csv"
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=publish]").click()
        for count, amount in enumerate(["10", "99"], 1):
            source.write_text(f"id,amount\n1,{amount}\n")
            page.click("#go")
            page.locator(".sn[data-s]").nth(count - 1).wait_for()
        page.route("**/snapshot_rows", lambda route: route.abort())
        page.click(".sn[data-s='0']")
        failed = i18n.strings(lang)["snapshotUnavailable"]
        page.get_by_text(failed).wait_for()
        page.unroute("**/snapshot_rows")
        page.click(".sn[data-s='0']")
        page.locator("#snapshotRows td", has_text="10").wait_for(timeout=5000)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_one_export_bar_stays_one(tmp_path, browser, lang):
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text("""collect: {a: orders.csv}
serve:
  sales.orders: {from: a, mode: upsert, key: id}
""")
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n")
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=publish]").click()
        page.click("#go")
        page.locator(".sn[data-s]").wait_for()
        for _ in range(2):
            preview(page)
            page.click("#closeReport")
            expect(page.locator("#ins td").first).to_be_visible()
            expect(page.locator(".exportBar")).to_have_count(1)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_run_date_question_names_the_job(tmp_path, browser, lang):
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text("""name: shop
collect: {a: orders.csv}
run_date: {days_ago: 1, timezone: UTC}
serve:
  sales.orders: {from: a, mode: overwrite}
""")
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n")
    with editor(tmp_path, browser, lang) as page:
        # A Run chooses no step: the copies are under the one the person pressed.
        page.locator("#cv .n").last.click()
        page.click("#go")
        page.click("#rdRun .rdGo")
        page.locator(".sn[data-s]").first.wait_for(state="attached")
        # Opened by its ID, as from the jobs page.
        page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
        page.click("#items a.title")
        page.locator(".n[data-k=publish]").wait_for()
        page.click("#go")
        title = i18n.strings(lang)["rdRunTitle"].replace("{job}", "shop")
        expect(page.locator("#rdRunTitle")).to_have_text(title)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_export_of_a_saved_copy_is_new_with_its_snapshot(tmp_path, browser, lang):
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text("""collect: {a: {path: orders.csv, save_raw: raw.a}}
serve:
  sales.orders: {from: a, mode: overwrite}
""")
    source = tmp_path / "orders.csv"
    source.write_text("id,amount\n1,10\n")
    with editor(tmp_path, browser, lang) as page:
        # A Run chooses no step: the copies are under the one the person pressed.
        page.locator("#cv .n").last.click()
        page.click("#go")
        page.locator(".sn[data-s]").wait_for(state="attached")
        page.locator(".n[data-k=a]").click()
        page.route(
            "**/export",
            lambda route: route.fulfill(
                status=200, content_type="application/json", body='{"error":"disk full"}'
            ),
        )
        page.select_option("#exportFormat", "parquet")
        page.click("#exportTable")
        said = page.locator("#exportTable + span")
        expect(said).to_have_text("disk full")
        source.write_text("id,amount\n1,99\n2,5\n")
        other = page.context.new_page()
        other.goto(page.url)
        other.locator("#cv .n").last.click()
        other.click("#go")
        other.locator(".sn[data-s]").nth(1).wait_for(state="attached")
        expect(said).to_have_text("", timeout=60_000)
        expect(page.locator("#exportFormat")).to_have_value("csv")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_open_list_of_files_shows_the_new_preview(tmp_path, browser, lang):
    from playwright.sync_api import expect

    # Two sources read the same files, so each file is listed twice.
    (tmp_path / "orders.yaml").write_text("""collect:
  a: {path: data/*.csv, only_new: true}
  b: {path: data/*.csv, only_new: true}
transform:
  u: {union: [a, b]}
serve:
  sales.orders: {from: u, mode: append}
""")
    data = tmp_path / "data"
    data.mkdir()
    (data / "x.csv").write_text("id,amount\n1,10\n")
    (data / "y.csv").write_text("id,amount\n2,20\n")
    with editor(tmp_path, browser, lang) as page:
        preview(page)
        page.click("#report [data-view=about]")
        listed = page.locator("#report details").filter(
            has_text=i18n.strings(lang)["selectedFiles"]
        )
        listed.locator("summary").click()
        expect(listed.locator("div")).to_have_count(4)
        (data / "y.csv").unlink()
        page.click("#closeReport")
        preview(page)
        page.click("#report [data-view=about]")
        expect(listed.locator("div")).to_have_count(2)
        # A new preview starts folded.
        listed.locator("summary").click()
        assert [Path(x).name for x in listed.locator("div").all_inner_texts()] == ["x.csv"] * 2


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_header_counts_a_run(tmp_path, browser, lang):
    from playwright.sync_api import expect

    (tmp_path / "orders.yaml").write_text("""collect: {orders: orders.csv}
transform:
  all: {from: orders, filter: id > 0}
serve:
  sales.orders: {from: all, mode: overwrite}
""")
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n")
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang, _PAUSE_FIRST.replace("sleep(2)", "sleep(4)")) as page:
        page.click("#go")
        expect(page.locator("#st")).to_have_text(
            re.compile(rf"^{t['running']} · \d/\d · \d+{t['sec']}$"),
            timeout=60_000,  # the run has to be taken up first
        )
        expect(page.locator("#st")).to_have_text(t["success"], timeout=60_000)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_dialogs_of_the_editor_name_a_silent_server(tmp_path, browser, lang):
    from playwright.sync_api import expect

    said = i18n.strings(lang)["serverDown"]
    with editor(tmp_path, browser, lang) as page:
        page.locator(".lb").first.click()
        page.click("[data-t=db]")
        page.select_option('#ins select[data-c="0"]', "+")
        page.locator("#ins #address").fill("postgresql://reader@localhost/orders")
        page.locator("#ins #name").click()
        page.route("**/connections", lambda route: route.abort())
        page.locator("#ins form #save").click()
        expect(page.locator("#ins #feedback")).to_contain_text(said)
        expect(page.locator("#alert")).to_contain_text(said)
        page.locator("#ins #cancel").click()
        page.select_option('#ins select[data-c="0"]', "+")
        expect(page.locator("#ins #notice")).to_contain_text(said)

        page.reload()
        page.click("#gear")
        page.get_by_role("menuitem").nth(1).click()
        expect(page.locator("dialog[open] #memoryFields")).to_be_enabled()
        page.route("**/budget", lambda route: route.abort())
        page.locator("dialog[open] #memoryForm").evaluate("form=>form.requestSubmit()")
        expect(page.locator("#alert")).to_contain_text(said)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_silent_server_sentence_goes_when_the_next_press_is_answered(
    tmp_path, browser, lang
):
    from playwright.sync_api import expect

    said = i18n.strings(lang)["serverDown"]
    down = []
    with editor(tmp_path, browser, lang) as page:
        page.route(
            "**/*",
            lambda route: route.abort()
            if down and route.request.method == "POST"
            else route.continue_(),
        )
        page.click("#rdChip")
        page.click("#rdOn")
        down.append(True)
        page.select_option("#rdKind", "0")
        page.click("#rdClose")
        page.click("#save")
        expect(page.locator("#alert")).to_contain_text(said)
        down.clear()
        page.wait_for_timeout(3500)  # A check by itself does not take it away.
        expect(page.locator("#alert")).to_contain_text(said)
        page.click("#go")
        expect(page.locator("dialog[open]")).to_be_visible()
        expect(page.locator("#alert")).not_to_contain_text(said)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_tab_goes_through_the_rail_from_top_to_bottom(tmp_path, browser, lang):
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.locator("#rail .home").focus()
        tops = []
        for _ in range(6):
            box = page.evaluate(
                "(() => { const e = document.activeElement;"
                " return [!!e.closest('#rail'), e.getBoundingClientRect().top] })()"
            )
            assert box[0], tops
            tops.append(box[1])
            page.keyboard.press("Tab")
        assert tops == sorted(tops)
        # The next one is of the bar.
        assert page.evaluate("!!document.activeElement.closest('.top')")
