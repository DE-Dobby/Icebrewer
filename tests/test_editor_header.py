"""The header box below the path of a CSV file step."""

from editor_core import (
    add_step,
    browser,  # noqa: F401 - shared fixture
    card,
    editor,
    open_step,
    saved,
    step,
    undo,
    until,
)

import pytest
from icebrewer import i18n, pipeline, storage

JOB = """collect:
  sales: {path: 'sales_*.csv', only_new: true}
serve:
  shop.sales: {from: sales, mode: append}
"""
NAMES = ["주문번호", "상품", "금액"]
ROWS = "1,머그컵,12000\n2,양초,11000\n"
TITLES = "12월 매출 보고서\n기간: 2026-12-01 ~ 2026-12-31\n"


def project(root, job=JOB, titles=TITLES, header="주문번호,상품,금액\n", name="sales_12.csv"):
    if job:
        (root / "orders.yaml").write_text(job, encoding="utf-8")
    (root / name).write_text(titles + header + ROWS, encoding="utf-8")


def kept_header(root):
    text = (root / "orders.yaml").read_text(encoding="utf-8")
    return pipeline.compile_graph(pipeline.parse(text))["steps"]["sales"].get("header")


def rows(root):
    return storage.catalog(root).load_table("shop.sales").scan().to_arrow()


def text(page, key, **values):
    return page.locator("#csvHeader").get_by_text(key.format(**values), exact=True)


def names(page):
    return page.locator("#csvHeader .hdNames span").all_inner_texts()


def finish_and_save(page):
    page.click("#stepFinish")
    page.click("#save")
    saved(page)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_plain_file_is_folded_and_nothing_is_written(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path, titles="")
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "sales")
        text(page, t["headerLine"], n=1).wait_for()
        until(page, lambda: names(page) == NAMES)
        assert not page.locator(".hdLines").count()
        # Nothing is proposed, so there is nothing to finish and nothing is written.
        assert not page.locator("#stepBar").is_visible()
        page.locator("#saveState.clean").wait_for()
        assert "header" not in step(page, "sales")
        # The old choice among the options is gone, the new one takes its place.
        open_step(page, "sales")
        page.click('#csvHeader [data-c="4"]')
        page.locator(".hdLines [data-line='1'][aria-pressed=true]").wait_for()
        page.check("#headerless")
        until(page, lambda: names(page) == ["f0", "f1", "f2"])
        finish_and_save(page)
        assert kept_header(tmp_path) is False


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_header_below_titles_is_proposed_and_kept_when_done(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    project(tmp_path)
    project(tmp_path, None, name="sales_11.csv")
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "sales")
        page.locator(".hdLines [data-line='3'][aria-pressed=true]").wait_for()
        assert names(page) == NAMES
        text(page, t["headerPick"], file="sales_12.csv").wait_for()
        assert page.locator(".hdLines .above em").all_inner_texts() == [t["headerSkipped"]] * 2
        # Looking changes nothing.
        page.locator("#saveState.clean").wait_for()
        assert "header" not in step(page, "sales")
        # A title is no header, and the step cannot be finished with it.
        page.click(".hdLines [data-line='1']")
        text(page, t["headerWidth"]).wait_for()
        page.locator("#stepBar.need").wait_for()
        page.click("#stepFinish")
        assert page.locator("#csvHeader").is_visible()
        assert "header" not in step(page, "sales")
        # Neither is a file with titles and no header.
        page.check("#headerless")
        text(page, t["headerlessTitles"]).wait_for()
        page.locator("#stepBar.need").wait_for()
        page.uncheck("#headerless")
        page.click(".hdLines [data-line='3']")
        assert step(page, "sales")["header"] == NAMES
        # Back at the start, finishing alone keeps the proposed line.
        undo(page)
        undo(page)
        assert "header" not in step(page, "sales")
        page.locator(".hdLines [data-line='3'][aria-pressed=true]").wait_for()
        page.click("#stepFinish")
        page.click("#save")
        saved(page)
        assert kept_header(tmp_path) == NAMES
        page.click("#go")
        until(page, lambda: storage.catalog(tmp_path).table_exists("shop.sales"))


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_changed_header_is_taken_after_the_run_stopped(tmp_path, browser, lang):  # noqa: F811
    from icebrewer import jobs

    t = i18n.strings(lang)
    job = JOB.replace("only_new", "types: {금액: integer}, header: [주문번호, 상품, 금액], only_new")
    project(tmp_path, job)
    jobs.apply(tmp_path, tmp_path / "orders.yaml")
    jobs.run(tmp_path, "orders")
    project(tmp_path, None, header="주문번호,상품,판매금액\n", name="sales_13.csv")
    project(tmp_path, None, titles="x\n", name="sales_99.csv")
    with pytest.raises(ValueError):
        jobs.run(tmp_path, "orders")
    with editor(tmp_path, browser, lang) as page:
        card(page, "sales").get_by_text(t["headerMissingBrief"].format(columns="금액")).wait_for()
        open_step(page, "sales")
        # History keeps no file name. The file without the column is shown, not the last one.
        text(page, t["headerPick"], file="sales_13.csv").wait_for()
        text(page, t["headerStopped"], columns="금액").wait_for()
        page.locator("#stepBar.need").wait_for()
        page.locator("#saveState.clean").wait_for()
        page.click("[data-f=headerTake]")
        text(page, t["headerTook"], added="판매금액", gone="금액").wait_for()
        found = step(page, "sales")
        assert found["header"] == ["주문번호", "상품", "판매금액"] and "types" not in found
        undo(page)
        assert step(page, "sales")["types"] == {"금액": "integer"}
        undo(page, redo=True)
        page.click("#stepFinish")
        # The table still has the old name, so the job is refused without the rename.
        with page.expect_response("**/save") as refused:
            page.click("#save")
        assert "판매금액" in refused.value.json()["error"]
        # The reason stands in sight, with the bar of the stopped run above it.
        page.locator("#alert").get_by_text("판매금액").wait_for()
        assert page.locator("#cardMessages").evaluate("e => e.scrollHeight <= e.clientHeight")
        assert kept_header(tmp_path) == NAMES
        assert len(rows(tmp_path)) == 2
        (tmp_path / "sales_99.csv").unlink()
        add_step(page, "cols", "sales", between=True)
        page.locator('#tidy [data-f="name:판매금액"]').fill("금액")
        page.locator('#tidy [data-f="type:판매금액"]').select_option("int")
        page.click("#stepFinish")
        page.locator("#stepFinish").wait_for(state="hidden")
        page.click("#save")
        saved(page)
        assert kept_header(tmp_path) == ["주문번호", "상품", "판매금액"]
    assert len(rows(tmp_path)) == 2


def test_a_remote_file_is_read_only_when_asked(tmp_path, browser):  # noqa: F811
    t = i18n.strings("ko")
    project(tmp_path, JOB.replace("sales_*.csv", "s3://bucket/a.csv"))
    asked = []
    top = dict(
        file="s3://bucket/a.csv", several=False, first=1, width=1, guess=1, found=None,
        missing=[], lines=[dict(line=1, text="id", fields=["id"], usable=True)],
    )

    def answer(route):
        remote = route.request.post_data_json["remote"]
        asked.append(remote)
        route.fulfill(json=top if remote else dict(remote=True))

    with editor(tmp_path, browser, "ko") as page:
        page.route("**/header", answer)
        open_step(page, "sales")
        text(page, t["headerRemote"]).wait_for()
        assert set(asked) == {False}
        page.click('#csvHeader [data-c="4"]')
        page.locator(".hdLines [data-line='1']").wait_for()
        assert asked[-1] is True


def test_a_header_with_an_empty_name_is_not_passed_over(tmp_path, browser):  # noqa: F811
    t = i18n.strings("ko")
    project(tmp_path, titles="", header=",상품,금액\n")
    with editor(tmp_path, browser, "ko") as page:
        open_step(page, "sales")
        text(page, t["headerNames"]).wait_for()
        page.locator("#stepBar.need").wait_for()
        page.click("#stepFinish")
        assert page.locator("#csvHeader").is_visible()
        assert "header" not in step(page, "sales")


def test_a_line_repeated_from_above_is_refused(tmp_path, browser):  # noqa: F811
    t = i18n.strings("ko")
    project(tmp_path, titles="요약\n주문번호,상품,금액\n1,합계,2\n")
    with editor(tmp_path, browser, "ko") as page:
        open_step(page, "sales")
        page.locator(".hdLines [data-line='2'][aria-pressed=true]").wait_for()
        page.click(".hdLines [data-line='4']")
        text(page, t["headerAbove"], n=2).wait_for()
        page.locator("#stepBar.need").wait_for()
        assert "header" not in step(page, "sales")


def test_a_wrong_click_loses_no_type(tmp_path, browser):  # noqa: F811
    job = JOB.replace("only_new", "types: {금액: decimal}, header: [주문번호, 상품, 금액], only_new")
    project(tmp_path, job)
    with editor(tmp_path, browser, "ko") as page:
        open_step(page, "sales")
        page.click('#csvHeader [data-c="4"]')
        page.click(".hdLines [data-line='4']")
        page.locator(".hdLines [data-line='4'][aria-pressed=true]").wait_for()
        page.click(".hdLines [data-line='3']")
        until(page, lambda: names(page) == NAMES)
        found = step(page, "sales")
        assert (found["header"], found["types"]) == (NAMES, {"금액": "decimal"})
        # The table never had the values of the wrong line as columns.
        assert not page.locator("#csvHeader .hdNote").count()


def test_finishing_waits_for_the_lines_of_a_new_path(tmp_path, browser):  # noqa: F811
    project(tmp_path)
    project(tmp_path, None, titles="", name="plain.csv")
    held = []
    with editor(tmp_path, browser, "ko") as page:
        open_step(page, "sales")
        page.fill('#ins [data-c="0"]', "plain.csv")
        page.click("#stepFinish")
        page.locator("#stepBar").wait_for(state="hidden")
        assert "header" not in step(page, "sales")
        open_step(page, "sales")
        until(page, lambda: names(page) == NAMES)
        page.route("**/header", lambda sent: held.append(sent))
        page.fill('#ins [data-c="0"]', "sales_12.csv")
        page.click("#stepFinish")
        until(page, lambda: held)
        # Not finished while the lines are on their way.
        assert page.locator("#stepFinish").is_visible()
        for sent in held:
            sent.continue_()
        page.unroute("**/header")
        page.locator(".hdLines [data-line='3'][aria-pressed=true]").wait_for()
        assert "header" not in step(page, "sales")
        finish_and_save(page)
        assert kept_header(tmp_path) == NAMES


def test_an_older_file_is_not_blamed_for_another_failure(tmp_path, browser):  # noqa: F811
    from icebrewer import jobs

    t = i18n.strings("ko")
    project(tmp_path, JOB.replace("only_new", "header: [주문번호, 상품, 금액], only_new"))
    jobs.apply(tmp_path, tmp_path / "orders.yaml")
    jobs.run(tmp_path, "orders")
    text_ = JOB.replace("only_new", "header: [주문번호, 상품, 판매금액], only_new").replace(
        "serve:", "transform:\n  t: {from: sales, columns: {금액: {from: 판매금액}}}\nserve:"
    ).replace("from: sales, mode", "from: t, mode")
    (tmp_path / "orders.yaml").write_text(text_, encoding="utf-8")
    jobs.apply(tmp_path, tmp_path / "orders.yaml")
    (tmp_path / "sales_13.csv").write_text("주문번호,상품,판매금액\n1,2,3\n4,5,6\n1,2,3,4\n", encoding="utf-8")
    with pytest.raises(ValueError):
        jobs.run(tmp_path, "orders")
    with editor(tmp_path, browser, "ko") as page:
        open_step(page, "sales")
        until(page, lambda: names(page) == ["주문번호", "상품", "판매금액"])
        text(page, t["headerLine"], n=1).wait_for()
        assert not page.locator("#stepBar.need").count()


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("content", [None, ""], ids=["missing", "empty"])
def test_a_file_which_cannot_be_read_is_said_without_opening_the_box(
    tmp_path, browser, lang, content  # noqa: F811
):
    project(tmp_path, JOB.replace("'sales_*.csv', only_new: true", "nothing.csv"))
    if content is not None:
        (tmp_path / "nothing.csv").write_text(content)
    with editor(tmp_path, browser, lang) as page:
        open_step(page, "sales")
        said = page.locator("#csvHeader .hdFile")
        said.wait_for()
        expected = "nothing.csv" if content is None else i18n.strings(lang)["emptyCsv"]
        assert expected in said.inner_text()
        assert page.locator('#csvHeader [data-c="4"]').get_attribute("aria-expanded") == "false"
