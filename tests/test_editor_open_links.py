"""/?file=NAME for a file which cannot be opened, and other opens which fail."""

import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from icebrewer import i18n, jobs, server
from icebrewer.state import Changed
from editor_core import (  # noqa: F401  (browser is a fixture)
    browser, editor, refocus, saved,
)

JOB = """name: good job
collect: {orders: orders.csv}
serve: {qa.out: {from: orders, mode: append}}
"""
# What the file holds, and what opening it says.
UNREADABLE = {
    "broken.yaml": ("collect: {a: a.csv\nserve:\n", "Invalid YAML on line"),
    "list.yaml": ("- a\n- b\n", "Expected collect, transform and serve"),
    "empty.yaml": ("", "Expected collect, transform and serve"),
    "wrong.yaml": ("collect: [a]\n", "collect: expected a mapping"),
    "named.yaml": ("name: only a name\n", "named.yaml has no collect"),
    "bytes.yaml": (b"\xff\xfe", "bytes.yaml is not UTF-8 text"),
    "big.yaml": (JOB + "#" + "x" * 270_000, "icebrewer ui big.yaml"),
}
UNLINKABLE = ["link.yaml", "sub/in.yaml", "folder.yaml", "orders.csv"]


def odd_files(root):
    (root / "orders.csv").write_text("id\n1\n")
    for name, (text, _) in UNREADABLE.items():
        (root / name).write_bytes(text if isinstance(text, bytes) else text.encode())
    outside = root.parent / f"{root.name}-outside.yaml"
    outside.write_text(JOB)
    (root / "link.yaml").symlink_to(outside)
    (root / "sub").mkdir()
    (root / "sub/in.yaml").write_text(JOB)
    (root / "folder.yaml").mkdir()


def ask(root, action, name, **body):
    body["job"] = {"filename": name, "fresh": False}
    return server.request(None, action, body, root)


@pytest.mark.parametrize("name", [*UNREADABLE, *UNLINKABLE])
def test_open_says_why_and_nothing_writes(tmp_path, name):
    root = tmp_path / "project"
    root.mkdir()
    odd_files(root)
    path = root / name
    before = None if path.is_dir() else path.read_bytes()
    said = UNREADABLE[name][1] if name in UNREADABLE else "cannot be opened from"
    with pytest.raises(ValueError, match=said) as caught:
        ask(root, "open", name)
    assert not isinstance(caught.value, Changed)
    korean = i18n.translate_error(str(caught.value), "ko")
    assert korean != str(caught.value) or name == "wrong.yaml"
    for action in ("revision", "save", "run", "verify", "rollback"):
        with pytest.raises(Changed):
            ask(root, action, name, steps={}, replace=True, revision="")
    assert before is None or path.read_bytes() == before


@pytest.mark.parametrize("name", ["never.yaml", "never.yml"])
def test_a_missing_file_is_gone_and_only_keeping_edits_writes_it(tmp_path, name):
    opened = ask(tmp_path, "open", name)
    assert opened["gone"] == name and not opened["registered"]
    assert ask(tmp_path, "revision", name)["revision"] == opened["revision"]
    for action in ("run", "save", "verify"):
        with pytest.raises(Changed):
            ask(tmp_path, action, name, steps={}, revision=opened["revision"])
    assert not (tmp_path / name).exists()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_no_dialog_and_nothing_to_build_on(tmp_path, browser, lang):  # noqa: F811
    odd_files(tmp_path)
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        home = page.url.split("?")[0].rstrip("/")
        for name, word in (
            ("broken.yaml", None),
            ("link.yaml", "link.yaml"),
            ("never.yaml", t["fileGoneOpened"].format(file="never.yaml")),
        ):
            page.goto(f"{home}/?file={name}")
            said = page.locator("#goneNote" if name == "never.yaml" else "#alert")
            said.filter(has_text=word).wait_for()
            page.wait_for_load_state("networkidle")
            refocus(page)
            page.keyboard.press("ControlOrMeta+s")
            assert said.inner_text() and (word is None or word in said.inner_text())
            assert not page.is_visible("#conflict")
            # A narrow window gives the canvas no height of its own.
            page.set_viewport_size({"width": 860, "height": 700})
            box = said.bounding_box()
            assert box and box["width"] <= 860, name
            if name == "never.yaml":
                # Not cut off by the area around it.
                assert said.evaluate(
                    "e=>{const r=e.getBoundingClientRect();"
                    "return e===document.elementFromPoint(r.x+r.width/2,r.y+48+8)}"
                )
            page.set_viewport_size({"width": 1280, "height": 720})
            for hidden in ("#emptySteps", "#saveState", ".lb >> nth=0", "#notice"):
                assert not page.locator(hidden).is_visible(), (name, hidden)
        assert (tmp_path / "broken.yaml").read_text().startswith("collect: {a")


def test_a_draft_of_a_linked_file_which_went_can_be_kept(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.csv").write_text("id\n1\n")
    path = tmp_path / "other.yaml"
    path.write_text(JOB)
    with editor(tmp_path, browser, "en") as page:
        page.goto(page.url.split("?")[0].rstrip("/") + "/?file=other.yaml")
        page.locator(".n[data-k=orders]").click()
        page.click('[data-b="cfg"]')
        with page.expect_response("**/draft_put"):
            page.fill("#nm", "Kept name")
            page.locator("#nm").blur()
        path.unlink()
        page.reload()
        page.locator("#conflict[open]").wait_for()
        page.click("#keepEdits")
        saved(page)
        assert "title: Kept name" in path.read_text()


@contextmanager
def ui(root, file, lang, browser):  # noqa: F811
    """ "icebrewer ui FILE", also where the page has no card to wait for."""
    env = dict(os.environ, HOME=str(root), PYICEBERG_HOME=str(root))
    env.update(PYTHONPATH=str(Path(__file__).parents[1]), ICEBREWER_CATALOG="local")
    code = "from icebrewer.cli import main; main()"
    command = [sys.executable, "-u", "-c", code, "ui", file, "--port", "0"]
    proc = subprocess.Popen(
        [*command, "--lang", lang],
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        text=True,
    )
    context = browser.new_context()
    try:
        page = context.new_page()
        page.set_default_timeout(20000)
        page.goto(proc.stdout.readline().strip())
        yield page
    finally:
        context.close()
        proc.terminate()
        proc.wait()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_error_of_a_copied_job_stays(tmp_path, browser, lang):  # noqa: F811
    first, copy = tmp_path / "one", tmp_path / "two"
    first.mkdir()
    (first / "orders.csv").write_text("id\n1\n")
    (first / "orders.yaml").write_text(JOB)
    jobs.apply(first, first / "orders.yaml", "orders", JOB)
    jobs.run(first, "orders")
    shutil.copytree(first, copy)
    message = i18n.raised(lang)["jobOfCopy"].format(
        job="orders",
        file=first.resolve() / "orders.yaml",
        local=copy.resolve() / "orders.yaml",
    )
    with ui(copy, "orders.yaml", lang, browser) as page:
        page.locator("#alert").filter(has_text=message).wait_for()
        # Longer than the poll of the last run, which used to take it away.
        page.wait_for_timeout(3500)
        assert page.inner_text("#alert") == message
        # Under the notice of the copy, which does not say it a second time.
        assert page.inner_text("body").count(message) == 1
        assert page.locator("#copyNotice p").count() == 1
        for hidden in ("#emptySteps", "#notice", "#saveState"):
            assert not page.locator(hidden).is_visible(), hidden


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_new_name_is_not_called_saved(tmp_path, browser, lang):  # noqa: F811
    """ "icebrewer ui fresh.yaml" where no file is."""
    (tmp_path / "orders.csv").write_text("id\n1\n")
    with ui(tmp_path, "fresh.yaml", lang, browser) as page:
        page.locator("#emptySteps").wait_for()
        page.wait_for_load_state("networkidle")
        assert not page.locator("#saveState").is_visible()
        page.locator(".lb").first.click()
        page.click("[data-t=file]")
        page.fill('[data-c="0"]', "orders.csv")
        page.locator('[data-c="0"]').blur()
        unsaved = i18n.strings(lang)["notSavedToFile"]
        page.locator("#saveState").filter(has_text=unsaved).wait_for()
        with page.expect_response("**/save"):
            page.click("#save")
        page.locator("#save:disabled").wait_for()
        saved(page)
        assert page.inner_text("#saveState") == i18n.strings(lang)["savedToFile"]
        assert (tmp_path / "fresh.yaml").is_file()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_no_job_is_called_empty_before_it_is_read(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "orders.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {orders: orders.csv}\nserve:\n  qa.out: {from: orders, mode: overwrite}\n"
    )
    t = i18n.strings(lang)
    with ui(tmp_path, "orders.yaml", lang, browser) as page:
        page.locator(".n").first.wait_for()
        held = []
        page.route("**/open", lambda route: held.append(route))
        page.reload()
        page.wait_for_function("() => document.querySelector('#go')")
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        assert held
        assert not page.locator("#emptySteps").is_visible()
        for said in (t["startWithSource"], t["help"]):
            assert said not in page.inner_text("body")
        held[0].continue_()
        page.locator(".n").first.wait_for()
