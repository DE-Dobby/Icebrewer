"""What the table page and one run do: load now, a column's source, stop."""

import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from editor_core import browser  # noqa: F401  (a fixture)
from icebrewer import i18n, jobs
from test_jobs_table import record

# A run of the job of one table waits while the file "pause" is there.
PAUSE = """
import time
from pathlib import Path
from icebrewer import engine
original = engine.execute
def slow(doc, *a, **kw):
    for _ in range(1200):
        if not Path("pause").exists():
            break
        time.sleep(0.05)
    return original(doc, *a, **kw)
engine.execute = slow
"""


def define(root, name, text, files):
    for file, content in files.items():
        (root / file).write_text(content)
    (root / f"{name}.yaml").write_text(text)
    jobs.apply(root, root / f"{name}.yaml", name)


@contextmanager
def site(root, browser, lang="en"):  # noqa: F811
    repo = Path(__file__).resolve().parents[1]
    patch = root / "patch"
    patch.mkdir()
    (patch / "sitecustomize.py").write_text(PAUSE)
    env = dict(
        os.environ,
        HOME=str(root),
        PYTHONPATH=f"{patch}{os.pathsep}{repo}",
        ICEBREWER_CATALOG="local",
    )
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", "from icebrewer.cli import main; main()"]
        + ["ui", "--port", "0", "--lang", lang],
        cwd=root,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    url = proc.stdout.readline().strip().rstrip("/")
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    errors = []

    def opened(path):
        page = context.new_page()
        page.set_default_timeout(30000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        page.goto(url + path)
        # The first visit asks how much memory jobs may use.
        page.wait_for_load_state("networkidle")
        if page.locator("#memory[open]").count():
            page.locator("#memory button").last.click()
        return page

    try:
        yield opened
        assert not errors
    finally:
        context.close()
        proc.kill()
        proc.wait(timeout=60)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    define(
        tmp_path,
        "named",
        "collect: {p: products.csv, n: names.csv}\n"
        "transform:\n  joined: {join: [p, n], by: product_id}\n"
        "serve:\n  mart.named: {from: joined, mode: overwrite}\n",
        {
            "products.csv": "product_id,price\n1,10\n2,20\n",
            "names.csv": "product_id,name\n1,a\n2,b\n",
        },
    )
    define(
        tmp_path,
        "other",
        "collect: {p: products.csv}\n"
        "serve:\n  mart.named: {from: p, mode: append}\n",
        {},
    )
    jobs.run(tmp_path, "named")
    return tmp_path


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_load_now_lets_the_job_be_chosen_and_runs_it_once(root, browser, lang):  # noqa: F811
    with site(root, browser, lang) as opened:
        page = opened("/care?table=mart.named")
        page.click("#loadNow")
        jobs_to_choose = page.locator(".loadChoice button[data-job]")
        jobs_to_choose.nth(1).wait_for()
        assert jobs_to_choose.count() == 2
        sent = []
        page.on("request", lambda r: r.url.endswith("/start") and sent.append(r))
        page.locator('.loadChoice button[data-job="named"]').dblclick()
        page.locator(".loadSaid a").wait_for()
        page.locator("#loadNow:enabled").wait_for()
        assert len(sent) == 1
        assert [r["status"] for r in jobs.logs(root, "named")] == ["success"] * 2
        assert len(jobs.logs(root, "other")) == 0


def test_a_column_is_traced_and_the_added_columns_are_noted(root, browser):  # noqa: F811
    words = i18n.strings("en")
    with site(root, browser) as opened:
        page = opened("/care?table=mart.named&tab=data")
        page.locator("#data .traced", has_text="name").click()
        page.locator("#lineage .origin", has_text="names.csv").wait_for()
        page.locator("#lineage select").select_option("price")
        page.locator("#lineage .origin", has_text="products.csv").wait_for()

        page = opened("/history?job=named")
        page.locator("#runs tbody th a").first.click()
        note = words["historyColumnAdded"].format(n=1)
        page.locator(".flowDraw", has_text=note).wait_for()


def test_a_run_which_goes_on_is_stopped_from_its_view(root, browser):  # noqa: F811
    with site(root, browser) as opened:
        page = opened("/care?table=mart.named")
        (root / "pause").touch()
        try:
            page.click("#loadNow")
            page.locator('.loadChoice button[data-job="named"]').click()
            page.locator(".loadSaid a").click()
            page.click("#stopRun")
            page.locator("#stopRun").wait_for(state="detached")
        finally:
            (root / "pause").unlink()
        assert jobs.logs(root, "named")[0]["status"] == "failed"


@pytest.mark.parametrize("status", ["failed", "not_run"])
def test_one_state_for_a_table_in_the_list_and_on_its_page(root, browser, status):  # noqa: F811
    t = i18n.strings("en")
    record(root, "named", status, tables=("mart.named",))
    said = t["filterAttention" if status == "failed" else "not_run"]
    with site(root, browser) as opened:
        page = opened("/care")
        row = page.locator("#items tr[data-table='mart.named']")
        row.locator(".mark", has_text=said).wait_for()
        assert (t["tablesLoadFailed"] in row.inner_text()) == (status == "failed")
        dot = page.locator(".tree a[title='mart.named'] i")
        assert dot.count() == (status == "failed")
        page = opened("/care?table=mart.named")
        page.locator("#tableState", has_text=said).wait_for()


def test_long_step_names_do_not_run_into_each_other(root, browser):  # noqa: F811
    steps = [f"a_very_long_step_name_which_goes_on_and_on_{i}" for i in range(4)]
    define(
        root,
        "long",
        "collect: {p: products.csv}\ntransform:\n"
        + "".join(
            f"  {s}: {{from: {p}, filter: price > 0}}\n"
            for p, s in zip(["p", *steps], steps)
        )
        + f"serve:\n  mart.long: {{from: {steps[-1]}, mode: overwrite}}\n",
        {},
    )
    jobs.run(root, "long")
    with site(root, browser) as opened:
        page = opened("/care?table=mart.long")
        names = page.locator(".made .flowDraw li b")
        names.nth(4).wait_for()
        assert names.evaluate_all(
            "all => all.every(b => b.getBoundingClientRect().width"
            " <= b.closest('li').getBoundingClientRect().width + 1)"
        )
