"""Run, Preview and Run all where Python is off: the screen asks first."""

import pytest

from icebrewer import budget, i18n, jobs, python_assist, python_consent
from editor_core import until
from test_editor_code import CODE, project
from test_editor_menus import browser, editor  # noqa: F401  (fixture)


def asked(page, lang, packages=True):
    """The dialog, with the code to read and the packages which it needs."""
    t = i18n.strings(lang)
    dialog = page.locator("#pyAsk[open]")
    dialog.wait_for()
    said = dialog.inner_text()
    for key in ("pyAskTitle", "pyAskCan", "pyAskAgain"):
        assert t[key] in said
    assert "code/kinds.py" in said
    if packages:
        assert t["pyAskPackages"] in said and t["pyAskLacks"] in said
        assert "absent_package_x" in said and "pip install" in said
    dialog.locator(".pyAskLook").click()
    until(page, lambda: "def run(orders" in dialog.inner_text())
    return dialog


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_run_and_preview_ask_before_anything_starts(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-home"))
    project(tmp_path)
    code = tmp_path / "code/kinds.py"
    # Imported only inside the function, so that the step runs without it.
    code.write_text(
        CODE.replace("    return", "    if limit < 0:\n        import absent_package_x\n    return"),
        encoding="utf-8",
    )
    ran = tmp_path / "ran.txt"
    with editor(tmp_path, browser, lang) as page:
        for button in ("#go", "#verify"):
            page.click(button)
            dialog = asked(page, lang)
            page.click("#pyAskNo")
            dialog.wait_for(state="detached")
        # Left off: nothing ran, and no run is told of as failed.
        assert not ran.exists()
        assert not jobs.logs(tmp_path, "orders")
        assert not python_consent.read(tmp_path)["enabled"]
        page.click("#go")
        asked(page, lang)
        page.click("#pyAskYes")
        until(page, ran.exists, 90)
        assert python_consent.read(tmp_path)["enabled"]
        until(page, lambda: jobs.logs(tmp_path, "orders")[:1] and jobs.logs(tmp_path, "orders")[0]["status"] == "success", 90)
        # Code changed outside is asked about again.
        code.write_text(code.read_text(encoding="utf-8") + "# changed\n", encoding="utf-8")
        page.locator("#go:not([disabled])").click()
        page.locator("#pyAsk[open]").wait_for()
        assert i18n.strings(lang)["pyAskChanged"] in page.inner_text("#pyAsk")
        page.click("#pyAskNo")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_jobs_page_asks_for_one_job_and_for_all(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-home"))
    monkeypatch.setenv("ICEBREWER_SHARED", str(tmp_path / "line"))
    (tmp_path / "line").mkdir(mode=0o700)
    project(tmp_path)
    (tmp_path / "code/kinds.py").write_text(
        CODE.replace("    return", "    if limit < 0:\n        import absent_package_x\n    return"),
        encoding="utf-8",
    )
    (tmp_path / "other.yaml").write_text(
        "collect: {other: orders.csv}\nserve:\n  qa.other: {from: other, mode: overwrite}\n",
        encoding="utf-8",
    )
    for name in ("orders", "other"):
        jobs.apply(tmp_path, tmp_path / f"{name}.yaml")
    budget.choose("custom", 4 << 30, 1)  # or the page asks about memory
    ran = tmp_path / "ran.txt"
    with editor(tmp_path, browser, lang) as page:
        page.on("dialog", lambda said: said.accept())  # "Run every job?"
        page.goto(page.url.split("/?")[0].rstrip("/") + "/jobs")
        page.click("#runAll")
        asked(page, lang)
        page.click("#pyAskNo")
        page.locator("#runAll:not([disabled])").wait_for()
        assert not jobs.logs(tmp_path, "orders") and not jobs.logs(tmp_path, "other")
        # One job: a job without Python code is not asked about.
        page.locator('button.run[data-id="orders"]').click()
        asked(page, lang)
        page.click("#pyAskYes")
        until(page, ran.exists, 90)


def test_the_question_stands_over_a_preview_window_which_comes_late(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-home"))
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.evaluate("""() => {
            const fetched = window.fetch;
            window.fetch = async (url, options) => {
                const answer = await fetched(url, options);
                if (String(url).includes("editor-preview"))
                    await new Promise((later) => setTimeout(later, 3000));
                return answer;
            };
        }""")
        page.click("#verify")
        page.locator("#pyAsk[open]").wait_for()
        page.locator("#report[open]").wait_for()
        page.click("#pyAskNo", timeout=5000)


FAILS = """import os


def run(orders):
    open("ran.txt", "a").write("x")
    if os.path.exists("fail"):
        raise ValueError("no")
    return orders
"""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_load_now_and_resume_from_the_run_history_ask(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-home"))
    monkeypatch.setenv("ICEBREWER_SHARED", str(tmp_path / "line"))
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    (tmp_path / "line").mkdir(mode=0o700)
    project(tmp_path)
    (tmp_path / "code/kinds.py").write_text(FAILS, encoding="utf-8")
    jobs.apply(tmp_path, tmp_path / "orders.yaml")
    budget.choose("custom", 4 << 30, 1)

    def switch_on():
        found = python_assist.state(tmp_path)["files"]
        python_consent.enable(tmp_path, {f["path"]: f["sha256"] for f in found})

    # A table which has rows, and then a failed run which can be resumed.
    switch_on()
    jobs.run(tmp_path, "orders")
    (tmp_path / "fail").touch()
    with pytest.raises(Exception):
        jobs.run(tmp_path, "orders")
    failed = jobs.logs(tmp_path, "orders")[0]["run_id"]
    (tmp_path / "fail").unlink()
    python_consent.disable(tmp_path)
    ran = tmp_path / "ran.txt"
    before = ran.read_text()
    with editor(tmp_path, browser, lang) as page:
        base = page.url.split("/?")[0].rstrip("/")
        for address, button in (
            (f"/history?job=orders&run={failed}", "#resumeRun"),
            ("/care?table=qa.out", "#loadNow"),
        ):
            page.goto(base + address)
            page.click(button)
            asked(page, lang, packages=False)
            page.click("#pyAskNo")
            page.locator("#pyAsk").wait_for(state="detached")
            page.locator(button + ":not([disabled])").wait_for()
        words = i18n.strings(lang)
        for address, button in (
            (f"/history?job=orders&run={failed}", "#resumeRun"),
            ("/care?table=qa.out", "#loadNow"),
        ):
            # Where the question cannot be fetched, that is said.
            page.goto(base + address)
            page.route("**/part/python-ask.js", lambda route: route.abort())
            page.click(button)
            page.get_by_text(words["serverDown"]).wait_for()
            page.unroute("**/part/python-ask.js")
            # And where the program was updated since the page was opened.
            page.goto(base + address)
            page.locator(button).wait_for()
            page.evaluate("document.querySelector('meta[name=icebrewer-build]').content = 'before'")
            page.click(button)
            page.get_by_text(words["partUpdated"]).wait_for()
            assert not page.locator("#pyAsk").count()
        assert ran.read_text() == before
        assert not python_consent.read(tmp_path)["enabled"]
        page.goto(base + "/care?table=qa.out")
        page.click("#loadNow")
        asked(page, lang, packages=False)
        page.click("#pyAskYes")
        until(page, lambda: ran.read_text() != before, 90)
        until(page, lambda: jobs.logs(tmp_path, "orders")[0]["status"] == "success", 90)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_run_all_is_not_said_to_run_behind_the_question(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-home"))
    monkeypatch.setenv("ICEBREWER_SHARED", str(tmp_path / "line"))
    (tmp_path / "line").mkdir(mode=0o700)
    project(tmp_path)
    # The question also names packages, which the helper looks for.
    (tmp_path / "code/kinds.py").write_text(
        CODE.replace("    return", "    if limit < 0:\n        import absent_package_x\n    return"),
        encoding="utf-8",
    )
    (tmp_path / "other.yaml").write_text(
        "collect: {other: orders.csv}\nserve:\n  qa.other: {from: other, mode: overwrite}\n",
        encoding="utf-8",
    )
    for name in ("orders", "other"):
        jobs.apply(tmp_path, tmp_path / f"{name}.yaml")
    budget.choose("custom", 4 << 30, 1)  # or the page asks about memory
    going = i18n.strings(lang)["runAllGoing"]
    with editor(tmp_path, browser, lang) as page:
        page.on("dialog", lambda said: said.accept())  # "Run every job?"
        page.goto(page.url.split("/?")[0].rstrip("/") + "/jobs")
        note = page.locator("#skipped")
        page.click("#runAll")
        asked(page, lang)
        assert note.inner_text() == ""
        page.click("#pyAskNo")
        page.locator("#runAll:not([disabled])").wait_for()
        assert note.inner_text() == ""
        page.click("#runAll")
        asked(page, lang)
        assert note.inner_text() == ""
        page.click("#pyAskYes")
        page.locator(f"#skipped:text-is('{going}')").wait_for()
        page.locator(f"#skipped:text-is('{going}')").wait_for(state="detached", timeout=90000)
        assert jobs.logs(tmp_path, "orders")


def holding(page, address, mark, held):
    """Keep the requests to ``address`` which name ``mark`` until they are let go."""

    def hold(route):
        if mark in (route.request.post_data or ""):
            held.append(route)
        else:
            route.continue_()

    page.route(address, hold)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_question_stays_while_python_is_being_switched_on(
    tmp_path, browser, lang, monkeypatch  # noqa: F811
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-home"))
    project(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        area = page.locator(".n[data-k=kinds]")
        area.click()
        page.locator(".pyOff").wait_for()
        # An answer which never comes leaves open what was done, and says so.
        page.route("**/python", lambda r: r.abort() if '"enable"' in (r.request.post_data or "") else r.continue_())
        page.click("#go")
        page.click("#pyAskYes")
        until(page, lambda: t["pyAskUnsure"] in page.inner_text("#pyAsk"))
        page.click("#pyAskNo")
        page.unroute("**/python")
        enable = []
        holding(page, "**/python", '"enable"', enable)
        # The leave for code comes before anything else of a run.
        page.click("#go")
        page.click("#pyAskYes")
        until(page, lambda: enable)
        assert page.locator("#pyAskNo").is_disabled()
        for _ in range(3):  # A browser closes at a second press all the same.
            page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        assert page.locator("#pyAsk[open]").count() == 1
        enable.pop().continue_()
        page.locator("#pyAsk").wait_for(state="detached")
        assert python_consent.read(tmp_path)["enabled"]
        # The panel, behind the run's own tab, knows before that run has ended.
        page.locator(".pyOn").wait_for(state="attached")
        assert not page.locator(".pyOff").count()


def test_a_dialog_which_does_not_come_is_given_up_and_asked_for_again(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-home"))
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        held = []
        page.route("**/part/python-ask.js", lambda route: held.append(route))
        page.click("#go")
        page.get_by_text(i18n.strings("en")["serverDown"]).first.wait_for(timeout=45000)
        page.unroute("**/part/python-ask.js")
        page.click("#go")
        page.locator("#pyAsk[open]").wait_for()
        # The code cannot be read: that is said in its box.
        page.route("**/python", lambda route: route.abort())
        page.click("#pyAsk .pyAskLook")
        until(page, lambda: page.inner_text("#pyAsk pre").strip())
