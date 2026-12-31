"""The main ways through the change history in the editor."""
# The browser fixture is imported, so each test which asks for it "redefines" it.
# ruff: noqa: F811

from pathlib import Path

import pytest

from editor_core import (  # noqa: F401  (browser is a fixture)
    add_step, browser, chosen, editor, keys, saved, undo, until, zoom,
)
from history_fake import git, isolate
from icebrewer import history_remote as remote, i18n, job_history as history

OLD, NEW = "amount > 0", "amount > 5"


@pytest.fixture
def job(monkeypatch, tmp_path):
    """A job with two records: the second keeps fewer rows."""
    isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    example = Path(__file__).resolve().parents[1] / "examples/orders.yaml"
    file = tmp_path / "orders.yaml"
    file.write_text(example.read_text())
    (tmp_path / "orders.csv").write_text("id,amount\n1,3\n2,7\n3,9\n")
    history.record(tmp_path)
    file.write_text(file.read_text().replace(OLD, NEW))
    history.record(tmp_path)
    return file


def show(page):
    page.click("#railChanges")
    page.locator(".hsFlow .hsBox").first.wait_for()


def ask_to_restore(page):
    page.locator(".hsHead button", has_text=i18n.strings("en")["histRestoreBefore"]).click()
    page.locator(".hsAsk .hsRows").wait_for()
    return page.locator(".hsAsk .hsButtons .bt.p")


def records(job):
    return history.listing(job.parent, "orders")["records"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_canvas_stays_as_it_was(tmp_path, browser, job, lang):
    with editor(tmp_path, browser, lang) as page:
        page.locator("#cv .n[data-k='paid']").click()
        before = (zoom(page), chosen(page), page.locator("#cv .n[data-k='paid']").bounding_box())
        show(page)
        assert page.locator(".mid > .vb").evaluate("e => getComputedStyle(e).visibility") == "hidden"
        assert page.locator("#save").is_visible()
        # A key meant for the canvas does nothing while it is out of sight.
        page.keyboard.press("Delete")
        page.keyboard.press("Escape")
        page.locator(".hsPane").wait_for(state="detached")
        assert (zoom(page), chosen(page), page.locator("#cv .n[data-k='paid']").bounding_box()) == before


def test_a_record_is_compared_with_the_one_before(tmp_path, browser, job):
    words = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        show(page)
        entry = page.locator(".hsEntry").first
        assert OLD in entry.inner_text() and NEW in entry.inner_text()
        # There is one author, so no name stands at any entry.
        assert entry.locator("small").count() == 0
        assert OLD in page.locator(".hsFlow section.before .hsBox.changed").inner_text()
        page.locator(".hsFlow section.after button.hsBox.changed").click()
        page.get_by_role("button", name=words["histShowRows"]).click()
        page.locator(".hsSideCard.before .hsTable tbody tr").first.wait_for()
        assert page.locator(".hsSideCard.before .hsTable tr.removed").count() == 1
        assert page.locator(".hsSideCard.after .hsTable tr.missing").count() == 1
        assert words["histTodaysData"] in page.locator(".hsStep").inner_text()


def test_restore_after_a_double_click_writes_once(tmp_path, browser, job):
    with editor(tmp_path, browser, "en") as page:
        show(page)
        ask_to_restore(page).dblclick()
        page.locator(".hsAsk h3", has_text=i18n.strings("en")["histRestored"]).wait_for()
        assert OLD in job.read_text()
        assert len(records(job)) == 3
        page.locator(".hsAsk .hsButtons .bt.p").click()
        # The job is read again from its file.
        page.locator(".hsPane").wait_for(state="detached")
        page.locator("#cv .n[data-k='paid']").wait_for()
        assert page.locator("#save").is_disabled()


def test_a_restore_whose_answer_is_lost_is_not_done_twice(tmp_path, browser, job):
    with editor(tmp_path, browser, "en") as page:
        show(page)
        confirm = ask_to_restore(page)

        def lose(route):
            route.fetch()
            route.abort()

        page.route("**/changes_restore", lose)
        confirm.click()
        # The question is read again and says that there is nothing left to change.
        page.locator(".hsAsk .hsError").wait_for()
        page.locator(".hsAsk", has_text=i18n.strings("en")["histAlready"]).wait_for()
        assert confirm.is_disabled()
        assert OLD in job.read_text()
        assert len(records(job)) == 3


def test_unsaved_changes_are_kept_and_hold_back_a_restore(tmp_path, browser, job):
    with editor(tmp_path, browser, "en") as page:
        had = keys(page)
        added = add_step(page, "dd", source="paid")
        show(page)
        assert ask_to_restore(page).is_disabled()
        page.locator(".hsAsk .hsButtons .bt").first.click()
        page.locator(".hsClose").click()
        assert added in keys(page) and NEW in job.read_text()
        # The history of undo is still there: one for the column which was
        # filled in, one for the step.
        undo(page)
        undo(page)
        until(page, lambda: keys(page) == had)


def test_a_run_which_starts_takes_the_canvas_back(tmp_path, browser, job):
    with editor(tmp_path, browser, "en") as page:
        show(page)
        held = []
        page.route("**/run", held.append)
        page.click("#go")
        page.locator(".hsPane").wait_for(state="detached")
        assert page.locator(".mid > .vb").is_visible()
        # While the run goes on, the history does not open over it.
        assert page.locator("#railChanges").is_disabled()
        until(page, lambda: held)
        held[0].continue_()
        saved(page)
        show(page)


def save_in_the_question(page):
    words = i18n.strings("en")
    page.locator(".hsAsk .hsWarn").get_by_role("button", name=words["saveJob"]).click()


def test_the_restore_question_can_save_what_is_unsaved(tmp_path, browser, job):
    words = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        page.locator("#cv .n[data-k='paid']").click()
        name = page.get_by_label(words["stepName"], exact=True)
        name.fill("Paid ones")
        name.press("Tab")
        show(page)
        confirm = ask_to_restore(page)
        assert confirm.is_disabled()
        save_in_the_question(page)
        until(page, lambda: "Paid ones" in job.read_text())
        page.locator(".hsAsk .hsWarn").wait_for(state="detached")
        confirm.click()
        page.locator(".hsAsk h3", has_text=words["histRestored"]).wait_for()


def test_a_save_which_cannot_go_through_says_why_in_the_question(
    tmp_path, browser, job
):
    with editor(tmp_path, browser, "en") as page:
        before = job.read_text()
        add_step(page, "dd", source="paid")
        show(page)
        ask_to_restore(page)
        save_in_the_question(page)
        page.locator(".hsAsk .hsWarn .hsError").wait_for()
        assert job.read_text() == before


def lose(route):
    """The request arrives and its answer does not."""
    route.fetch()
    route.abort()


def close_and_read_again(page):
    with page.expect_navigation(timeout=60_000):
        page.locator(".hsClose").click()
    page.locator("#cv .n[data-k='paid']").wait_for()


def test_after_a_lost_restore_the_job_is_read_again(tmp_path, browser, job):
    with editor(tmp_path, browser, "en") as page:
        show(page)
        confirm = ask_to_restore(page)
        page.route("**/changes_restore", lose)
        confirm.click()
        page.locator(".hsAsk .hsError").wait_for()
        page.locator(".hsAsk .hsButtons .bt").first.click()
        close_and_read_again(page)
        assert OLD in job.read_text()


def test_after_a_lost_receive_the_job_is_read_again(tmp_path, browser, job):
    hub = tmp_path.parent / (tmp_path.name + "-hub.git")
    git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(hub))
    remote.connect(tmp_path, str(hub))
    remote.send(tmp_path, remote.check(tmp_path)["send"]["head"])
    other = tmp_path.parent / (tmp_path.name + "-other")
    git(tmp_path, "clone", "--quiet", str(hub), str(other))
    theirs = other / "orders.yaml"
    theirs.write_text(theirs.read_text().replace(NEW, "amount > 7"))
    history.record(other)
    remote.connect(other, str(hub))
    remote.send(other, remote.check(other)["send"]["head"])
    words = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        show(page)
        page.locator(".hsPane aside header button").first.click()
        page.get_by_role("button", name=words["histCheck"]).click()
        page.route("**/changes_receive", lose)
        page.locator(".hsSide .bt.p").first.click()
        page.locator(".hsError").wait_for()
        close_and_read_again(page)
        assert "amount > 7" in job.read_text()


def chain(filters, rows="amount > 0"):
    """A job of one row of filters into a table of many columns."""
    steps = "".join(
        f"  step_{i}:\n    from: {f'step_{i - 1}' if i else 'orders'}\n"
        f"    filter: {rows if not i else 'amount > 0'}\n"
        for i in range(filters)
    )
    columns = ", ".join(f"amount AS column_{i}" for i in range(40))
    return (
        "name: Long flow\ncollect:\n  orders: orders.csv\ntransform:\n" + steps
        + f"  wide:\n    sql: SELECT id, {columns} FROM step_{filters - 1}\n"
        + f"    from: step_{filters - 1}\n"
        + "serve:\n  demo.wide:\n    from: wide\n    mode: overwrite\n"
    )


def two_records(folder, first, second):
    (folder / "orders.csv").write_text("id,amount\n1,3\n2,7\n3,9\n")
    for text in (first, second):
        (folder / "orders.yaml").write_text(text)
        history.record(folder)


def read(page):
    """How large a box of the flow is drawn, of its own 84 px."""
    return page.locator(".hsFlow .hsBox").first.bounding_box()["height"] / 84


@pytest.mark.parametrize("steps", [8, 32])
def test_the_words_of_a_long_flow_can_be_read(tmp_path, browser, job, steps):
    two_records(tmp_path, chain(steps - 5), chain(steps - 5, "amount > 5"))
    with editor(tmp_path, browser, "ko") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        show(page)
        assert read(page) >= 0.8
        scroll = page.locator(".hsFlow .hsScroll")
        over = scroll.first.evaluate("e => e.scrollWidth - e.clientWidth")
        hint = page.get_by_text(i18n.strings("ko")["histFlowWide"])
        if steps == 8:
            assert over <= 1 and hint.count() == 0
            return
        assert over > 0 and hint.is_visible()
        # One scroll for both sides: a step stays right under itself.
        assert scroll.count() == 1
        scroll.evaluate("e => e.scrollLeft = e.scrollWidth")
        assert len(
            {
                page.locator(f".hsFlow section.{side} .hsBox", has_text="wide")
                .last.bounding_box()["x"]
                for side in ("before", "after")
            }
        ) == 1


@pytest.mark.parametrize("width", [1280, 1440])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_buttons_of_a_record_stay_in_one_row(tmp_path, browser, job, width, lang):
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": width, "height": 800})
        show(page)
        tops = page.locator(".hsActions > *").evaluate_all(
            "all => all.map(e => { const r = e.getBoundingClientRect(); return Math.round(r.top + r.height / 2) })"
        )
        assert len(tops) == 4 and max(tops) - min(tops) <= 3, tops


def test_the_changed_step_names_what_leads_into_it(tmp_path, browser, job):
    text = (
        "name: Unions\ncollect:\n  orders: orders.csv\ntransform:\n"
        "  a:\n    title: Small orders\n    from: orders\n    filter: amount < 5\n"
        "  b:\n    title: Large orders\n    from: orders\n    filter: amount >= 5\n"
        "  c:\n    title: Other orders\n    from: orders\n    filter: amount > 1\n"
        "  joined:\n    union: [a, b]\n"
        "serve:\n  demo.joined:\n    from: joined\n    mode: overwrite\n"
    )
    two_records(tmp_path, text, text.replace("[a, b]", "[a, b, c]"))
    with editor(tmp_path, browser, "en") as page:
        show(page)
        page.locator(".hsFlow section.after button.hsBox.changed").click()
        values = page.locator(".hsSideCard.after dd").first.inner_text()
        assert values == "Small orders, Large orders, Other orders"


def test_a_restore_question_names_jobs_and_has_one_link_to_snapshots(
    tmp_path, browser, job
):
    text = chain(1) + "  demo.copy:\n    from: wide\n    mode: overwrite\n"
    two_records(tmp_path, text, text.replace("filter: amount > 0", "filter: amount > 5"))
    words = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        show(page)
        ask_to_restore(page)
        dialog = page.locator(".hsAsk").inner_text()
        assert words["histRestoreJobs"].format(jobs="Long flow") in dialog
        assert page.get_by_role("button", name=words["histSnapshots"]).count() == 1


def test_the_github_card_says_when_it_looked_and_looks_again_to_send(
    tmp_path, browser, job
):
    hub = tmp_path.parent / (tmp_path.name + "-hub.git")
    git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(hub))
    remote.connect(tmp_path, str(hub))
    remote.send(tmp_path, remote.check(tmp_path)["send"]["head"])
    job.write_text(job.read_text().replace(NEW, "amount > 6"))
    history.record(tmp_path)
    other = tmp_path.parent / (tmp_path.name + "-other")
    git(tmp_path, "clone", "--quiet", str(hub), str(other))
    remote.connect(other, str(hub))
    words = i18n.strings("en")
    with editor(tmp_path, browser, "en") as page:
        show(page)
        page.locator(".hsPane aside header button").first.click()
        page.get_by_role("button", name=words["histCheck"]).click()
        send = page.locator(".hsSide .bt.p", has_text=words["histSend"].split("{")[0])
        send.wait_for()
        card = page.locator(".hsCard", has=page.locator(".hsAddress"))
        assert words["histConnected"] in card.inner_text()
        page.get_by_text(words["histCheckedAt"].split("{")[0]).wait_for()
        # Another computer sends after the look.
        theirs = other / "orders.yaml"
        theirs.write_text(theirs.read_text().replace(NEW, "amount > 7"))
        history.record(other)
        remote.send(other, remote.check(other)["send"]["head"])
        head = git(hub, "rev-parse", "main")
        send.click()
        page.get_by_text(words["histMovedSince"]).wait_for()
        assert git(hub, "rev-parse", "main") == head
        # What is there now is shown, by the job's name.
        assert card.locator(".hsConflict legend").inner_text() == "Order import · paid"


def test_a_wide_flow_opens_at_its_change(tmp_path, browser, job):
    text = chain(30)
    two_records(tmp_path, text, text.replace("amount AS column_39", "id AS column_39"))
    with editor(tmp_path, browser, "en") as page:
        show(page)
        until(
            page,
            lambda: page.locator(".hsFlow .hsScroll").evaluate(
                """e => { const a = e.getBoundingClientRect(),
                    b = e.querySelector('button.hsBox').getBoundingClientRect();
                    return b.left >= a.left && b.right <= a.right }"""
            ),
        )


def test_a_restore_question_lists_a_new_name_beside_the_other_change(tmp_path, browser, job):
    text = (
        "name: Named\ncollect:\n  orders: orders.csv\ntransform:\n"
        "  a:\n    title: Old title\n    from: orders\n    filter: amount > 0\n"
        "serve:\n  demo.named:\n    from: a\n    mode: overwrite\n"
    )
    after = text.replace("Old title", "New title").replace("amount > 0", "amount > 5")
    two_records(tmp_path, text, after)
    name = i18n.strings("en")["histName"]
    with editor(tmp_path, browser, "en") as page:
        show(page)
        ask_to_restore(page)
        row = page.locator(".hsAsk .hsRows li").first.inner_text()
        assert f"{name}: New title → Old title" in row
        assert "amount > 0" in row


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_head_of_a_record_is_one_line_and_its_flows_leave_no_gap(tmp_path, browser, job, lang):
    with editor(tmp_path, browser, lang) as page:
        page.set_viewport_size({"width": 1440, "height": 900})
        show(page)
        title, choice, button = (
            page.locator(s).first.bounding_box()
            for s in (".hsHeadTitle h3", ".hsHead select", ".hsActions button"))
        assert abs(title["y"] - button["y"]) < 30
        assert choice["width"] < 200
        # Under the lowest box nothing but the margin of the drawing.
        for side in ("before", "after"):
            section = page.locator(".hsFlow section." + side)
            low = max(b.bounding_box()["y"] for b in section.locator(".hsBox").all())
            box = section.bounding_box()
            assert box["y"] + box["height"] - low < 95


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_staying_after_a_restore_says_of_nobody_that_they_changed_the_job(tmp_path, browser, job, lang):
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        show(page)
        page.locator(".hsHead button", has_text=t["histRestoreBefore"]).click()
        page.locator(".hsAsk .hsRows").wait_for()
        page.locator(".hsAsk .hsButtons .bt.p").click()
        page.get_by_role("button", name=t["histStay"]).click()
        until(page, lambda: OLD in job.read_text())
        page.wait_for_timeout(7000)  # The page asks about the file every few seconds.
        assert not page.locator("#changedElsewhere").is_visible()
        # And it shows what was put back.
        page.locator(".hsSide button, #railChanges").first.click()
        page.locator("#cv .n[data-k='paid']").wait_for()
        assert OLD in page.locator("#cv .n[data-k='paid']").get_attribute("title")
