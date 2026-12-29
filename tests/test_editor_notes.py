"""What a run or a save says beside its rows reaches the pages."""

import pytest
from history_core import history, run_view
from editor_core import (  # noqa: F401  (browser is a fixture)
    LANGS,
    browser,
    card,
    command,
    editor,
    open_step,
    reply,
)

from icebrewer import i18n, jobs

HEAD = "run_date: {days_ago: 1, timezone: Asia/Seoul}\n"


def write(folder, name, source="a.csv", head=""):
    path = folder / f"{name}.yaml"
    path.write_text(
        f"{head}collect:\n  a: {source}\n"
        f"serve:\n  s.{name}: {{from: a, mode: overwrite}}\n"
    )
    return path


def warned(page, key):
    """The warnings in the result of a step."""
    card(page, key).click()
    page.locator("#ins p.warn").first.wait_for()
    return page.locator("#ins p.warn").all_inner_texts()


def run(page):
    page.click("#go")
    page.locator(".n.ok[data-k=publish]").wait_for()


@pytest.mark.parametrize("lang", LANGS)
def test_a_date_which_changes_nothing_is_said(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "a.csv").write_text("id\n1\n")
    write(tmp_path, "orders", head=HEAD)
    said = i18n.strings(lang)["unusedDate"].format(date="2020-01-02")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        page.fill("#rdRunDate", "2020-01-02")
        page.click("#rdRun .rdGo")
        page.locator("#notice", has_text=said).wait_for()
        history(page)
        run_view(page)
        page.locator("#unusedDate", has_text=said).wait_for()
        assert page.locator("#unusedDate").count() == 1
        # The Jobs list says it too.
        page.click('a[href="/jobs"]')
        row = page.locator('#items tr[data-id="orders"]')
        row.locator(".run").click()
        page.fill("#rdRunDate", "2020-01-02")
        page.click("#rdRun .rdGo")
        page.locator("#skipped", has_text=said).wait_for()


@pytest.mark.parametrize("lang", LANGS)
def test_a_list_in_an_object_is_said(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "a.json").write_text('{"Data": [{"id": 1}], "page": 1}\n')
    write(tmp_path, "orders", source="a.json")
    query = 'SELECT unnest("Data") AS item FROM a'
    said = i18n.strings(lang)["wrappedList"].format(field="Data", query=query)
    with editor(tmp_path, browser, lang) as page:
        page.click("#verify")
        # The line at the top names it, and its step says it in full.
        page.locator("#report #previewErrors", has_text=said).wait_for()
        page.click("#flowGo")
        page.locator("#report .pvStep p.warn", has_text=said).wait_for()
        page.click("#closeReport")
        run(page)
        assert said in card(page, "a").get_attribute("class") + " ".join(
            warned(page, "a")
        )


@pytest.mark.parametrize("lang", LANGS)
def test_an_ignored_unreadable_is_said(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "a.csv").write_text("id\n1\n")
    write(tmp_path, "orders", source="{path: a.csv, unreadable: skip}")
    said = i18n.strings(lang)["unreadableIgnored"]
    with editor(tmp_path, browser, lang) as page:
        run(page)
        assert "warned" in card(page, "a").get_attribute("class")
        assert warned(page, "a") == ["⚠ " + said]


@pytest.mark.parametrize("lang", LANGS)
def test_a_job_left_waiting_is_said_after_a_run(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "a.csv").write_text("id\n1\n")
    for name, head in [("orders", ""), ("other", ""), ("both", "after: [orders, other]\n")]:
        jobs.apply(tmp_path, write(tmp_path, name, head=head))
    said = i18n.strings(lang)["waitingJob"].format(job="both", parents="other")
    with editor(tmp_path, browser, lang) as page:
        run(page)
        page.locator("#notice", has_text=said).wait_for()
        page.click('a[href="/jobs"]')
        page.locator('#items tr[data-id="orders"] .run').click()
        page.locator("#skipped", has_text=said).wait_for()


@pytest.mark.parametrize("lang", LANGS)
def test_a_job_which_never_starts_is_said_on_saving(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "a.csv").write_text("id\n1\n")
    for name in ("p1", "p2"):
        jobs.apply(tmp_path, write(tmp_path, name))
    write(tmp_path, "orders", head="after: [p1, p2]\n")
    write(tmp_path, "later", head="after: [p1, p2]\n")
    words = i18n.strings(lang)["strandedJob"]
    with editor(tmp_path, browser, lang) as page:
        # Save waits for a change.
        open_step(page, "publish")
        page.locator('#ins [data-load=incremental]').check()
        page.locator('#ins [data-load=append]').check()
        page.click("#save")
        said = words.format(job="orders", parents="p1, p2")
        page.locator("#notice", has_text=said).wait_for()
        page.click('a[href="/jobs"]')
        row = page.locator('#items tr[data-id="later"]')
        row.locator(".more").click()
        row.get_by_role("button", name=i18n.strings(lang)["registerOnly"]).click()
        said = words.format(job="later", parents="p1, p2")
        page.locator("#skipped", has_text=said).wait_for()


def test_a_warning_of_an_unknown_kind_is_drawn_neutrally(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    (tmp_path / "a.csv").write_text("id\n1\n")
    write(tmp_path, "orders")

    def add(body):
        body["results"]["a"]["account"]["warnings"] = [{"kind": "newKind"}]

    with editor(tmp_path, browser, "en") as page:
        reply(page, "**/run", add)
        run(page)
        assert warned(page, "a") == [f"⚠ {t['warning']} · newKind"]


@pytest.mark.parametrize("lang", LANGS)
def test_an_emptied_table_is_said_once(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    write(tmp_path, "orders", source="{path: a.csv, types: {id: integer}}")
    with editor(tmp_path, browser, lang) as page:
        run(page)
        (tmp_path / "a.csv").write_text("id\n")
        page.click("#verify")
        said = page.locator("#report #previewErrors", has_text="icebrewer rollback")
        said.wait_for()
        step = page.locator("#report .pvStep")
        step.locator("p.warn", has_text="icebrewer rollback").wait_for()
        assert step.inner_text().count("icebrewer rollback") == 1
        page.click("#closeReport")
        run(page)
        page.locator(".n[data-k=publish].warned").wait_for()
        assert [s for s in warned(page, "publish") if "rollback s.orders" in s]
        assert page.locator("#ins").inner_text().count("icebrewer rollback") == 1


@pytest.mark.parametrize("lang", LANGS)
def test_a_failed_card_shows_the_whole_reason(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  a: a.csv\ntransform:\n"
        "  b: {from: a, sql: 'SELECT id FROM missing_orders_table'}\n"
        "serve:\n  s.orders: {from: b, mode: overwrite}\n"
    )
    said = i18n.strings(lang)["noInputBrief"].format(name="missing_orders_table")
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        reason = page.locator(".n.failed[data-k=b] small span:last-child")
        reason.wait_for()
        assert reason.inner_text() == said
        assert reason.evaluate("x => x.scrollHeight <= x.clientHeight")
