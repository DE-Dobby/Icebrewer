"""What the browser tests of the editor share.

They use only what a user or the server sees, so that they hold for the pages
of today and for the pages which replace them: roles, text, ids, classes and
data- attributes, the keyboard and the mouse, the requests and the files.
No test reads or sets a name of the page's scripts.

In place of a name of the old page:

    selectStep(key)    card(page, key).click(), or open_step for its settings
    serialize(), N     steps(page), one step with step(page, key)
    add(kind, ...)     add_step(page, kind, source)
    draw()             redraw(page)
    !busy              idle(page)
    commands.x()       command(page, menu, item)
    $("id")            page.locator("#id")
"""

import contextlib
import json
import os
import subprocess
import sys
from contextlib import contextmanager, suppress
from pathlib import Path

import pytest

from icebrewer import i18n

LANGS = ["en", "ko"]


def either(key):
    """A label in both languages, for a helper which is not told the language."""
    return [i18n.strings(lang)[key] for lang in LANGS]


@pytest.fixture(scope="module")
def browser():
    required = os.environ.get("ICEBREWER_BROWSER_REQUIRED") == "1"
    if required:
        import playwright.sync_api as playwright
    else:
        playwright = pytest.importorskip("playwright.sync_api")
    # As long as a locator waits. Its own 5 s are too short for a run, which
    # starts programs, on a busy machine.
    playwright.expect.set_options(timeout=60_000)
    with playwright.sync_playwright() as pw:
        channel = None if Path(pw.chromium.executable_path).exists() else "chrome"
        try:
            browser = pw.chromium.launch(
                channel=channel,
                args=[
                    "--disable-background-networking",
                    "--use-mock-keychain",
                    "--password-store=basic",
                ],
            )
        except playwright.Error as exc:
            if not required and (
                "not found" in str(exc) or "doesn't exist" in str(exc)
            ):
                pytest.skip("No local Chromium browser")
            raise
        yield browser
        browser.close()


# One token for each word, which is enough to check the pieces of a test.
LOCAL_TOKENIZER = """
from types import SimpleNamespace
from icebrewer import vectors
vectors.tokenizer = lambda model, preview=False: SimpleNamespace(
    encode=lambda text: SimpleNamespace(ids=text.split()))
"""


@contextmanager
def editor(tmp_path, browser, lang, setup="", press=False):
    root = Path(__file__).resolve().parents[1]
    path = tmp_path / "orders.yaml"
    if not path.exists():
        path.write_bytes((root / "examples/orders.yaml").read_bytes())
    env = dict(
        os.environ,
        HOME=str(tmp_path),
        PYTHONPATH=str(root),
        ICEBREWER_CATALOG="local",
        AWS_CONFIG_FILE=str(tmp_path / "config"),
        PYICEBERG_HOME=str(tmp_path),
    )
    if "ICEBREWER_TEST_TOKENIZER" in os.environ:  # The local_tokenizer fixture.
        setup = LOCAL_TOKENIZER + setup
    if setup:
        # Here, so that it reaches the processes of the runs, too.
        folder = tmp_path / ".patched"
        folder.mkdir(exist_ok=True)
        (folder / "sitecustomize.py").write_text(setup, encoding="utf-8")
        env["PYTHONPATH"] = os.pathsep.join((str(folder), str(root)))
    proc = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            "from icebrewer.cli import main; main()",
            "ui",
            path.name,
            "--port",
            "0",
            "--lang",
            lang,
        ],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    context = None
    try:
        context = browser.new_context(viewport={"width": 1280, "height": 720})
        page = context.new_page()
        page.set_default_timeout(60_000)
        page.goto(proc.stdout.readline().strip())
        page.locator(".n:visible, #overview:not([hidden])").first.wait_for()
        if press:
            choose_last(page)
        yield page
    except Exception:
        if folder := os.environ.get("ICEBREWER_SCREENSHOTS"):
            # A closed page must not mask the original test failure.
            with suppress(Exception):
                page.screenshot(
                    path=Path(folder) / f"{tmp_path.name}.png", timeout=3000
                )
        raise
    finally:
        stop(proc, context)


def stop(proc, context):
    """Close the page of a test and end its server, also where the browser is
    gone: the server would stay behind the tests."""
    try:
        if context:
            # A request which a route still holds fails when the page closes, and
            # the error would come out in the next test of this browser.
            with suppress(Exception):
                for page in context.pages:
                    page.unroute_all(behavior="ignoreErrors")
                context.unroute_all(behavior="ignoreErrors")
            context.close()
    finally:
        proc.terminate()
        proc.wait(timeout=60)


def choose_last(page):
    """Press the card of the job's last step. A job opens with no step chosen."""
    page.locator("#cv .n").last.click()


def until(page, ready, seconds=60):
    """Wait for something no page wait can see: a file or a list of requests.
    The page keeps answering meanwhile."""
    for _ in range(int(seconds / 0.05)):
        if found := ready():
            return found
        page.wait_for_timeout(50)
    raise AssertionError("Waited in vain")


def kept(page):
    """The draft of the latest edit is on the disk. The page takes the words
    away at an edit and says them again once the server has answered."""
    page.wait_for_function(
        """said => ["draftKept", "draftMessage"].some(id =>
          said.includes(document.getElementById(id).textContent))""",
        arg=either("draftKept") + either("draftRestored"),
    )


def card(page, key):
    return page.locator(f"#cv .n[data-k='{key}']")


def focused(page, selector):
    return page.locator(selector).evaluate("e => e === document.activeElement")


def take_option(search, name):
    """In an open column list, search and take the first match. The columns may
    still be on their way: until they arrive the list has no option, and Enter
    would do nothing."""
    search.fill(name)
    search.page.locator(".sfPop .sfOption", has_text=name).first.wait_for()
    search.press("Enter")


def drafts(root):
    """The draft files of a project, the newest last."""
    found = []
    for path in (root / ".icebrewer/drafts").glob("*.json"):
        # The server may remove a draft between the listing and the look at it.
        with contextlib.suppress(FileNotFoundError):
            found.append((path.stat().st_mtime_ns, path))
    return [path for _, path in sorted(found)]


def draft_state(root):
    """What the newest draft on disk holds."""
    return json.loads(drafts(root)[-1].read_text())["state"]


def page_job(page):
    """The job as the page holds it: what it sends when it asks how a run is
    going, which it does as soon as it is shown again."""
    with page.expect_request("**/progress") as sent:
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    body = sent.value.post_data_json
    return {"steps": body["steps"], "run_date": body.get("run_date")}


def steps(page):
    return page_job(page)["steps"]


def step(page, key):
    """One step as the page would save it."""
    return steps(page)[key]


def ran(page):
    """The reply which ends a run has come. A card can turn red before it, from
    the run's progress, and the reply then chooses the failed step. Until it
    comes, the settings give way to the live view."""
    page.locator("#ins:not([hidden])").wait_for(state="attached")


def saved(page):
    """Nothing is left to save and nothing is running."""
    page.locator("#saveState.clean").wait_for()
    page.locator("#ins:not([inert])").wait_for(state="attached")


def keys(page):
    """The step of every card."""
    return page.locator("#cv .n").evaluate_all("all => all.map(n => n.dataset.k)")


def chosen(page):
    """The step of the card which looks chosen, or None."""
    found = page.locator("#cv .n.s").evaluate_all("all => all.map(n => n.dataset.k)")
    assert len(found) <= 1, found
    return found[0] if found else None


def shown_tab(page):
    """The tab of the step's result: main or search."""
    found = page.locator("#ins .tabs [aria-selected=true]")
    return found.get_attribute("data-b") if found.count() else None


def zoom(page):
    """How large the canvas is drawn."""
    return page.locator("#cv .n").first.evaluate(
        "n => n.getBoundingClientRect().width / n.offsetWidth"
    )


def view(page):
    """The chosen step and the tab of its panel."""
    return [chosen(page), shown_tab(page)]


def open_step(page, key, tab=None, leave=False):
    """Choose a card, whose settings then show, and a tab of its result. With leave,
    an unfinished step which is open is left as it is."""
    card(page, key).click()
    if leave and page.locator("#stepLeave[open]").count():
        page.click('#stepLeave [data-choice="leave"]')
    button = page.locator(f'#ins [data-b="{tab}"]')
    if tab and button.get_attribute("aria-selected") != "true":
        button.click()


def add_step(page, kind, source=None, between=False):
    """A new step, as a user adds it: from the "+" of a card, or else from the
    button of its band. After a card it becomes a branch, or with between it
    keeps the place before the next step. Returns its step."""
    before = set(keys(page))
    if source:
        page.locator(f"#cv .n[data-k='{source}']").focus()
        page.keyboard.press("+")
        page.click(f'[role=menu] [data-t="{kind}"]')
    elif kind == "load":
        page.locator(".lb").nth(2).click()  # Its band adds a table at once.
    else:
        band = 0 if kind in ("file", "db", "ice") else 1
        page.locator(".lb").nth(band).click()
        page.click(f'[role=menu] [data-t="{kind}"]')
    page.wait_for_function(
        """before => {const now = document.querySelector("#cv .n.s");
          return now && !before.includes(now.dataset.k)}""",
        arg=list(before),
    )
    place = page.locator("#placeStep")
    if source and not between and place.count():
        place.select_option("free")
    return chosen(page)


def undo(page, redo=False):
    """Ctrl or Cmd+Z outside a field, which is the job's own."""
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("ControlOrMeta+Shift+z" if redo else "ControlOrMeta+z")


def command(page, menu, item):
    """An entry of the More or the Settings menu."""
    page.click(menu)
    page.click(f"#{item}")


def reply(page, route, change):
    """Let the server answer and change what it said."""

    def answer(sent):
        real = sent.fetch()
        body = real.json()
        change(body)
        sent.fulfill(response=real, json=body)

    page.route(route, answer)


def refocus(page):
    """The window gets the focus again, at which the page reads the file."""
    page.evaluate("window.dispatchEvent(new Event('focus'))")


def frames(page):
    """Two frames, in which the page has acted on an answer it was given."""
    page.evaluate(
        "new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))"
    )


def idle(page):
    """Wait until the page is not saving, previewing or starting a run. Preview
    is greyed all that while. It also is for a job with no steps, while a run
    goes on, and for an append which is refused, so do not wait for it there."""
    from playwright.sync_api import expect

    expect(page.locator("#verify")).to_be_enabled()


def redraw(page):
    """Draw the panel of the chosen step again, and once more with what the
    answers to the first drawing brought. It takes the focus from a field."""
    key = chosen(page)
    other = next(k for k in keys(page) if k != key)
    for _ in range(2):
        card(page, other).click()
        card(page, key).click()
        page.wait_for_load_state("networkidle")
        frames(page)


def run_says(page, results, unwired=False):
    """A run whose server answers with these results, one for each step.
    The job may have steps which no table uses."""
    failed = any(result.get("status") == "failed" for result in results.values())

    def answer(sent):
        response = sent.fetch()
        said = response.json() | dict(results=results, last_load=None)
        if failed:
            said |= dict(status="failed", error="refused")
        sent.fulfill(json=said)

    page.route("**/run", answer)
    with page.expect_response("**/run"):
        page.locator("#go:visible, #restartRun:visible").first.click()
        if unwired:
            page.click("#runUnwired")
    idle(page)
    page.unroute("**/run")


def preview(page, step=None):
    """The preview window with everything calculated, at a step or table."""
    page.click("#verify")
    calculated(page)
    if step:
        page.click(f'#report .pvSteps [data-k="{step}"]')


def calculated(page):
    """Wait until the window has its figures and says how much they are of."""
    page.locator("#report[open]").wait_for()
    page.wait_for_function(
        "() => document.querySelector('#report .pvSteps')"
        " && !document.querySelector('#flowStop')"
        " && !document.querySelector('#report[aria-busy=true]')"
    )


def to_finish(page):
    """Preview, and go from what it says of an unfinished step to its field."""
    preview(page)
    lang = page.locator("html").get_attribute("lang")
    left = i18n.strings(lang)["flowUnfinishedMark"]
    page.locator("#report .pvSteps button", has_text=left).first.click()
    page.click("#flowFix")
    page.locator("#report").wait_for(state="hidden")


def click_line(page, index):
    """Choose a line between two cards, at a point of it away from its button.
    No card is then chosen."""
    point = page.locator(f'#sv .hit[data-i="{index}"]').evaluate(
        "p => {const at = p.getPointAtLength(p.getTotalLength() * .2)"
        ".matrixTransform(p.getScreenCTM()); return [at.x, at.y]}"
    )
    page.mouse.click(*point)
    page.locator("#cv .n.s").wait_for(state="detached")


@contextmanager
def late_columns(page):
    """The columns of the input arrive when the block calls them in."""
    held, open_ = [], []

    def hold(sent):
        asked = sent.request.post_data_json.get("mode") == "columns"
        held.append(sent) if asked and not open_ else sent.continue_()

    def arrive():
        until(page, lambda: held)
        open_.append(True)
        for sent in held:
            sent.continue_()

    page.route("**/step_input", hold)
    yield arrive
    assert open_, "The columns were never let in"
