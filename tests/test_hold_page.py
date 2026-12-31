"""The page of a held run, and what can be done there."""

from urllib.parse import urljoin

import pytest
from editor_core import LANGS, browser, editor, open_step, steps, until  # noqa: F401

from icebrewer import i18n, jobs
from test_hold import ROWS, data, held, snapshot, table, usual, write


@pytest.fixture
def project(tmp_path):
    usual(tmp_path)
    data(tmp_path, paid=2, other=31)
    return tmp_path, held(tmp_path).run_id


def open_run(page, run_id):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(urljoin(page.url, f"/history?job=daily&run={run_id}"))
    page.locator("#held").wait_for()


@pytest.mark.parametrize("lang", LANGS)
def test_what_the_page_says_and_that_it_accepts(project, browser, lang):  # noqa: F811
    root, run_id = project
    words = i18n.strings(lang)
    before = snapshot(root)
    with editor(root, browser, lang) as page:
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        open_run(page, run_id)
        assert words["holdTitle"] in page.locator("#held").inner_text()
        assert "30" in page.locator("#held p").first.inner_text()
        assert page.locator(".heldFlow li[data-mark]").get_attribute("data-step") == "paid"
        page.locator("#heldRows tbody tr").first.wait_for()
        assert page.locator("#heldRows tbody tr").count() == 5
        assert "status = 'paid'" in page.locator("#heldChanges").inner_text()
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        assert snapshot(root) == before
        page.click("#accept")
        page.locator("#accepted").wait_for(timeout=60_000)
        assert table(root) == 2
        assert not page.locator("#held").count() and not errors


def test_the_rule_is_changed_under_the_run(project, browser):  # noqa: F811
    root, run_id = project
    with editor(root, browser, "en") as page:
        open_run(page, run_id)
        page.click("#holdRuleEdit")
        page.locator("#holdRule input[type=number]").fill("50")
        page.click("#holdRule button[type=submit]")
        until(page, lambda: "50%" in page.locator("#holdRule").inner_text())
        assert "below: 0.5" in (root / "daily.yaml").read_text()
        page.click("#holdRuleEdit")
        page.locator("#holdRule input[type=checkbox]").uncheck()
        page.click("#holdRule button[type=submit]")
        words = i18n.strings("en")["holdRuleOff"]
        until(page, lambda: words in page.locator("#holdRule").inner_text())
        assert "hold: false" in (root / "daily.yaml").read_text()


@pytest.mark.parametrize("switch", ["off", "on"])
def test_the_way_to_the_step_and_to_the_ai(project, browser, switch, monkeypatch):  # noqa: F811
    root, run_id = project
    if switch == "on":
        monkeypatch.setenv("ICEBREWER_AI", "on")
    with editor(root, browser, "en") as page:
        open_run(page, run_id)
        page.click("#repair")
        page.locator("#cv .n.s[data-k='paid']").wait_for()
        assert "step=" not in page.url
        open_run(page, run_id)
        if switch == "off":
            page.locator("#repair").wait_for()
            assert not page.locator("#heldAi, #railAi").count()
            return
        page.click("#heldAi")
        page.locator("#cv .n.s[data-k='paid']").wait_for()
        # The talk is open with the sentence written, and nothing is sent.
        # No AI is set here, so the box itself is not there yet: the talk keeps it.
        asked = i18n.strings("en")["holdAiAsk"].format(step="paid")
        page.locator("#aiTalk").wait_for()
        kept = "JSON.stringify(Object.values(sessionStorage))"
        until(page, lambda: asked in page.evaluate(kept))


def test_run_again(project, browser):  # noqa: F811
    root, run_id = project
    data(root)
    with editor(root, browser, "en") as page:
        open_run(page, run_id)
        page.click("#heldAgain")
        page.locator("#runs tbody tr").first.wait_for()
        until(page, lambda: jobs.logs(root, "daily", latest=True)[0]["status"] == "success")
        assert table(root) == ROWS


def test_a_run_from_the_editor_which_is_held(project, browser):  # noqa: F811
    root, _ = project
    with editor(root, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?job=daily"))
        page.locator("#go:visible").click()
        page.locator("#heldLook").wait_for()
        assert i18n.strings("en")["held"] in page.locator("body").inner_text()
        assert "Failed" not in page.locator("body").inner_text()
        page.click("#heldLook")
        page.locator("#held").wait_for()


def test_a_check_is_set_to_only_tell(tmp_path, browser):  # noqa: F811
    data(tmp_path)
    path = write(tmp_path)
    path.write_text(path.read_text().replace(
        "mode: overwrite", "mode: overwrite, check: {min_rows: 100}"))
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=daily.yaml"))
        key = next(k for k, v in steps(page).items() if v["type"] == "check")
        open_step(page, key)
        box = page.locator('[data-f="checks:warnOnly"]')
        box.check()
        said = i18n.strings("en")["checksTells"]
        assert said in page.locator(".checksWarn").inner_text()
        rule = page.locator(".checksRule").first
        until(page, lambda: "not load" not in rule.inner_text().lower())
        assert box.bounding_box()["width"] < 30
        page.keyboard.press("ControlOrMeta+s")
        until(page, lambda: "warn_only: true" in path.read_text())


def test_a_refusal_is_said_in_the_language_of_the_page(project, browser):  # noqa: F811
    root, run_id = project
    data(root, "other", paid=31)
    other = write(root, "other")
    other.write_text(other.read_text().replace("shop.other:", "shop.daily:"))
    jobs.apply(root, other, validate=False)
    jobs.run(root, "other")
    with pytest.raises(ValueError):
        jobs.run(root, "daily", accept=True)
    with editor(root, browser, "ko") as page:
        open_run(page, run_id)
        assert "적재됐어요" in page.locator("#heldRefused").inner_text()


@pytest.mark.parametrize("lang", LANGS)
def test_the_list_of_jobs_says_why_a_job_is_held(project, browser, lang):  # noqa: F811
    root, _ = project
    words = i18n.strings(lang)
    with editor(root, browser, lang) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/jobs"))
        row = page.locator("tbody tr", has=page.locator(".history [data-run=held]"))
        row.first.wait_for()
        text = row.first.inner_text()
        said = row.first.locator(".sub.warn").inner_text()
        assert words["heldRows"].format(table="shop.daily", **{"from": "30", "to": "2"}) == said
        assert words["listReasonStepFailed"] not in text
        mark = row.first.locator(".history [data-run=held] i").bounding_box()
        assert mark["width"] > 0 and mark["height"] > 0
        assert row.first.locator(".history [data-run=held] i").evaluate(
            "e => getComputedStyle(e).backgroundColor"
        ) != "rgba(0, 0, 0, 0)"


def test_a_held_table_is_not_said_to_have_no_rows(project, browser):  # noqa: F811
    root, _ = project
    with editor(root, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?job=daily"))
        page.locator("#go:visible").click()
        page.locator("#heldLook").wait_for()
        card = page.locator("#cv .n[data-k='publish']")
        until(page, lambda: i18n.strings("ko")["held"] in card.inner_text())
        assert "0행" not in card.inner_text()


def test_a_refused_accept_is_said_on_the_page(project, browser):  # noqa: F811
    root, run_id = project
    data(root, "other", paid=31)
    other = write(root, "other")
    other.write_text(other.read_text().replace("shop.other:", "shop.daily:"))
    jobs.apply(root, other, validate=False)
    with editor(root, browser, "en") as page:
        open_run(page, run_id)
        page.locator("#accept").wait_for()
        jobs.run(root, "other")
        page.click("#accept")
        until(page, lambda: "was loaded since" in page.locator("main").inner_text())
        open_run(page, run_id)
        assert "was loaded since" in page.locator("#held").inner_text()
        assert not page.locator("#accept").count()
        assert page.locator("#heldRows").count() == 1


def test_saving_the_form_as_it_is_writes_nothing(project, browser):  # noqa: F811
    root, run_id = project
    text = (root / "daily.yaml").read_text()
    with editor(root, browser, "ko") as page:
        open_run(page, run_id)
        page.click("#holdRuleEdit")
        field = page.locator("#holdRule input[type=number]")
        label = field.locator("xpath=..").inner_text().split()
        assert label[0] == "평소의" and label[-1] == "아래"
        page.click("#holdRule button[type=submit]")
        page.locator("#holdRuleEdit").wait_for()
        assert (root / "daily.yaml").read_text() == text


@pytest.mark.parametrize("lang", LANGS)
def test_a_run_held_again_points_at_where_it_differs_from_usual(project, browser, lang):  # noqa: F811
    root, _ = project
    jobs.run(root, "daily", accept=True)
    run_id = held(root).run_id
    words = i18n.strings(lang)
    with editor(root, browser, lang) as page:
        open_run(page, run_id)
        assert page.locator(".heldFlow li[data-mark]").get_attribute("data-step") == "paid"
        page.locator("#heldRows tbody tr").first.wait_for()
        page.locator("#heldSinceSuccess").wait_for()
        card = page.locator("#heldChanges")
        assert words["holdChangesUsual"] in card.inner_text()
        assert words["holdChanges"] in page.locator("#heldSinceSuccess").inner_text()
