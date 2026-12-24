"""A job whose file is deleted or renamed: what the editor shows and writes back."""

import pytest

from icebrewer import drafts, i18n, jobs
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

# Name, parent, notification, run date, version and comments: what the editor
# does not show, or shows elsewhere than on a card.
JOB = """# owner: data team
version: 1
name: Daily two
after: [parent]
run_date: {days_ago: 1}
notify: {to: team, on: [failure]}
collect:
  orders: orders.csv  # the export of last night
transform:
  paid:
    from: orders
    # only what was paid
    filter: order_id > 0
serve:
  qa.child:
    from: paid
    mode: append
"""
KEPT = [
    "# owner: data team",
    "version: 1",
    "name: Daily two",
    "after: [parent]",
    "run_date: {days_ago: 1}",
    "notify: {to: team, on: [failure]}",
    "# the export of last night",
    "# only what was paid",
]


def project(tmp_path):
    (tmp_path / "orders.csv").write_text("order_id\n1\n")
    (tmp_path / "parent.yaml").write_text(
        "collect: {a: orders.csv}\nserve:\n  qa.parent: {from: a, mode: overwrite}\n"
    )
    path = tmp_path / "orders.yaml"
    path.write_text(JOB)
    jobs.apply(
        tmp_path,
        tmp_path / "parent.yaml",
        "parent",
        (tmp_path / "parent.yaml").read_text(),
    )
    jobs.apply(tmp_path, path, "orders", JOB)
    return path


def rename_step(page):
    page.locator(".n[data-k=paid]").click()
    page.click('[data-b="cfg"]')
    page.fill("#nm", "Paid ones")


def lose(path, how):
    path.unlink() if how == "deleted" else path.rename(path.with_name("moved.yaml"))


@pytest.mark.parametrize("how", ["deleted", "renamed"])
@pytest.mark.parametrize("reload", [False, True])
def test_keeping_my_edits_writes_the_whole_job(tmp_path, browser, how, reload):  # noqa: F811
    path = project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        rename_step(page)
        page.locator("#draftKept, #saveState").first.wait_for(state="attached")
        with page.expect_response("**/draft_put"):
            page.locator("#nm").blur()
        lose(path, how)
        if reload:
            page.reload()
        else:
            page.click("#save")
        page.locator("#conflict[open]").wait_for()
        page.click("#keepEdits")
        page.wait_for_function("() => !busy && !dirty()")
        text = path.read_text()
        assert [line for line in KEPT if line not in text] == []
        assert "title: Paid ones" in text


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_opening_a_job_whose_file_is_gone(tmp_path, browser, lang):  # noqa: F811
    path = project(tmp_path)
    message = i18n.strings(lang)["fileGoneRegistered"].format(file="orders.yaml")
    with editor(tmp_path, browser, lang) as page:
        page.locator(".n[data-k=paid]").wait_for()
        path.rename(tmp_path / "kept")
        page.reload()
        page.locator("#goneNote").filter(has_text=message).wait_for()
        for hidden in ("#saveState", "#emptySteps", ".lb >> nth=0", "#rdChip"):
            assert not page.locator(hidden).is_visible(), hidden
        for off in ("#go", "#save", "#verify"):
            assert page.locator(off).is_disabled(), off
        (tmp_path / "kept").rename(path)
        page.reload()
        page.locator(".n[data-k=paid]").wait_for()
        assert not page.locator("#goneNote").is_visible()
        assert page.locator("#go").is_enabled()


def test_a_secret_in_the_file_stays_out_of_the_draft(tmp_path):
    saved = drafts.put(
        tmp_path,
        dict(
            path="orders.yaml",
            name="orders",
            state={"steps": {}, "base": "# password: hunter2\ncollect: {a: a.csv}\n"},
        ),
    )
    text = drafts.file(tmp_path, drafts.path_id("orders.yaml")).read_text()
    assert saved["token"] and "hunter2" not in text


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_dialog_names_what_a_draft_could_not_keep(tmp_path, browser, lang):  # noqa: F811
    path = project(tmp_path)
    path.write_text("# password: hunter2\n" + JOB)
    with editor(tmp_path, browser, lang) as page:
        with page.expect_response("**/draft_put"):
            rename_step(page)
            page.locator("#nm").blur()
        path.unlink()
        page.reload()
        labels = i18n.strings(lang)
        lacks = labels["fileGoneLacks"].format(
            parts=", ".join(["name", "after", "notify", labels["fileGoneComments"]])
        )
        page.locator("#conflict[open]").filter(has_text=lacks).wait_for()
