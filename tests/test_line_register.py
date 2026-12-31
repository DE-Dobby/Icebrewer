"""Registering a job calculates it, which takes a place in the line, too."""

import subprocess
import sys
import threading
from contextlib import contextmanager

import pytest
from editor_core import LANGS, browser, editor, open_step  # noqa: F401  (a fixture)
from editor_core import until as until_state
from test_line_pages import GIB, HELD, ended, project, rows  # noqa: F401  (a fixture)
from test_turns import starts, until

from icebrewer import budget, engine, i18n, jobs, memory, storage, turns

# What Save calculates waits, and no preview does.
CHECKED = """
import time
from pathlib import Path
from icebrewer import engine
execute = engine.execute
def held(*args, **kwargs):
    if kwargs.get("validate"):
        Path("orders.going").touch()
        while not Path("orders.go").exists():
            time.sleep(.05)
    return execute(*args, **kwargs)
engine.execute = held
"""
COMMAND = HELD + "import sys; from icebrewer.cli import main; sys.exit(main())"


@pytest.fixture
def files(project):  # noqa: F811
    """Three jobs which only a terminal knows, and one which is registered."""
    for name in ("orders", "users"):
        jobs.delete(project, name)
    (project / "wrong.csv").write_text("id\n1\n")
    (project / "wrong.yaml").write_text(
        "name: Load wrong\ncollect:\n  wrong: wrong.csv\n"
        "transform:\n  bad: {from: wrong, filter: nope > 0}\n"
        "serve:\n  shop.wrong: {from: bad, mode: append}\n"
    )
    return project


@contextmanager
def held(root, *command):
    """A registered job which runs until ``stock.go`` is there."""
    other = subprocess.Popen(
        [sys.executable, "-c", COMMAND, *(command or ("run", "stock"))],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        yield other
    finally:
        # A test which failed has not let it go on.
        other.kill()
        other.wait()


def going(page, root, name="stock"):
    for _ in range(400):
        if (root / f"{name}.going").exists():
            return
        page.wait_for_timeout(50)
    raise AssertionError(name)


def listed(page):
    page.goto(page.url.split("?")[0].rstrip("/") + "/jobs")
    page.locator("#items tr[data-id]").first.wait_for()


def row(page, name):
    return page.locator(f'tr[data-id="{name}"]')


def register(page, name):
    row(page, name).locator(".more").click()
    row(page, name).locator('[data-op="register"]').click()


def registered(root):
    return {j["id"] for j in jobs.listing(root)}


@pytest.mark.parametrize("lang", LANGS)
def test_a_file_runs_from_the_list_with_one_place_in_the_line(files, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(files, browser, lang, HELD) as page, held(files) as other:
        listed(page)
        going(page, files)
        # Both at once, though nobody has calculated anything of them yet.
        for place, name in enumerate(("orders", "users"), 1):
            row(page, name).locator(".run").click(timeout=2000)
            said = t["linePlace"].format(place=place)
            expect(row(page, name).locator(".state")).to_contain_text(
                said, timeout=3000
            )
        assert not (files / "orders.going").exists()
        assert registered(files) == {"stock"}
        for name in ("orders", "users", "stock"):
            (files / f"{name}.go").touch()
        assert other.wait(30) == 0
        for name in ("orders", "users"):
            state = row(page, name).locator(".state")
            expect(state).to_contain_text(t["success"], timeout=60_000)
            expect(row(page, name).locator('[data-op="register"]')).to_have_count(0)
    assert registered(files) == {"orders", "users", "stock"}
    assert rows(files, "orders") == rows(files, "users") == 2
    assert len(jobs.logs(files, "orders")) == 1


@pytest.mark.parametrize("lang", LANGS)
def test_a_wrong_file_is_not_registered_by_its_run(files, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    (files / "wrong.go").touch()
    (files / "alone.yaml").write_text(
        "after: [nobody]\n" + (files / "orders.yaml").read_text()
    )
    with editor(files, browser, lang, HELD) as page:
        listed(page)
        with page.expect_response("**/start", timeout=60000):
            row(page, "wrong").locator(".run").click()
        until_state(page, lambda: ended(files, "wrong") == "failed", 60)
        expect(row(page, "wrong").locator(".state")).to_contain_text(t["failed"])
        expect(page.locator("#error")).to_contain_text("nope")
        # What the graph alone tells is refused before it has a place.
        with page.expect_response("**/start", timeout=60000):
            row(page, "alone").locator(".run").click()
        expect(page.locator("#error")).to_contain_text("nobody")
        assert not jobs.logs(files, "alone")
    assert registered(files) == {"stock"} and rows(files, "wrong") is None


@pytest.mark.parametrize("lang", LANGS)
def test_register_only_waits_in_the_line(files, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(files, browser, lang, HELD) as page, held(files) as other:
        listed(page)
        going(page, files)
        register(page, "orders")
        state = row(page, "orders").locator(".state")
        expect(state).to_contain_text(t["linePlace"].format(place=1), timeout=3000)
        register(page, "wrong")
        (files / "stock.go").touch()
        assert other.wait(30) == 0
        # It is calculated, and does not run.
        expect(state).to_contain_text(t["flowCalculating"], timeout=60_000)
        assert [e["checks"] for e in turns.look()["running"]] == [True]
        (files / "orders.go").touch()
        (files / "wrong.go").touch()
        expect(page.locator("#error")).to_contain_text("nope", timeout=60_000)
        expect(state).to_contain_text(t["notRunYet"])
    assert registered(files) == {"orders", "stock"}
    assert rows(files, "orders") is None and not jobs.logs(files, "orders")


def test_apply_waits_and_says_so(files):
    with held(files) as other:
        # A new process takes many seconds to start on a busy computer.
        until(lambda: (files / "stock.going").exists(), seconds=60)
        with held(files, "apply", "orders.yaml") as apply:
            until(lambda: [e["job"] for e in turns.look()["waiting"]] == ["orders"], seconds=60)
            assert not (files / "orders.going").exists()
            for name in ("orders", "stock"):
                (files / f"{name}.go").touch()
            out, said = apply.communicate(timeout=60)
        assert other.wait(30) == 0
    t = i18n.strings("en")
    assert t["linePlace"].format(place=1) in said and t["lineStarted"] in said
    assert apply.returncode == 0 and out.strip() == t["created"]
    assert registered(files) == {"orders", "stock"}


def test_a_neighbour_never_fails_a_registration(files, monkeypatch):
    budget.choose("custom", 4 * GIB, 2)
    monkeypatch.setattr(turns.Turn, "_just", lambda self: True)
    monkeypatch.setattr(turns, "spare", lambda: 64 * GIB)
    neighbour = turns.Turn(files, "b")
    starts(neighbour)
    execute, limits = engine.execute, []

    def noted(*args, **kwargs):
        limits.append(memory._active.get().limit)
        if len(limits) == 1:
            threading.Timer(0.5, neighbour.close).start()
        return execute(*args, **kwargs)

    monkeypatch.setattr(engine, "execute", noted)
    monkeypatch.setattr(
        memory.Meter,
        "resident",
        lambda m: 3 * GIB if m.job and getattr(m, "latest", None) else GIB // 4,
    )
    path = files / "orders.yaml"
    assert jobs.apply(files, path, line=dict(tell=lambda item: None)) == "created"
    assert len(limits) == 2 and limits[0] < 3 * GIB < limits[1]
    assert not turns.look()["running"]


def test_a_registration_alone_gets_all_the_memory(files, monkeypatch):
    budget.choose("custom", 4 * GIB, 2)
    monkeypatch.setattr(turns, "spare", lambda: 64 * GIB)
    execute, limits = engine.execute, []

    def short_once(*args, **kwargs):
        meter = memory._active.get()
        limits.append(meter.limit)
        if len(limits) == 1:
            try:
                meter.exceeded()
            except memory.LimitExceeded as exc:
                raise ValueError("orders") from exc
        return execute(*args, **kwargs)

    monkeypatch.setattr(engine, "execute", short_once)
    path = files / "orders.yaml"
    assert jobs.apply(files, path, line=dict(tell=lambda item: None)) == "created"
    assert limits == [2 * GIB, 4 * GIB]


def test_other_requests_go_on_while_save_calculates(project, browser):  # noqa: F811
    with editor(project, browser, "en", CHECKED) as page:
        url = page.url.split("?")[0]
        page.goto(url + "?job=orders")
        page.wait_for_selector(".n")
        open_step(page, "valid_orders")
        page.locator("#ins").get_by_text(i18n.strings("en")["condWriteSql"]).click()
        field = page.locator("#ins textarea[data-filter]")
        field.fill("id > 1")
        field.press("Tab")
        page.click("#save")
        going(page, project, "orders")
        address = url.rstrip("/")
        found = page.request.post(
            address + "/suggest",
            headers={"Origin": address, "Content-Type": "application/json"},
            data='{"name": "other"}',
            timeout=5000,
        )
        assert found.json()["filename"] == "other.yaml"
        (project / "orders.go").touch()
        until(lambda: "id > 1" in jobs.lookup(project, "orders")["version"])


@pytest.mark.parametrize("lang", LANGS)
def test_jobs_pressed_one_after_the_other_all_wait(project, browser, lang):  # noqa: F811
    """The answer of the first may take long, and the rows move up meanwhile."""
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    slow = []

    def late(route):
        if not slow:
            slow.append(route)
            page.wait_for_timeout(700)
        route.continue_()

    with editor(project, browser, lang, HELD) as page:
        listed(page)
        page.route("**/append-risk", late)
        for name in ("orders", "stock", "users"):
            button = row(page, name).locator(".run")
            box = button.bounding_box()
            # As a person does: a button which is off takes no click.
            page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        state = lambda name: row(page, name).locator(".state")  # noqa: E731
        expect(state("orders")).to_contain_text(t["running"], timeout=5000)
        for place, name in enumerate(("stock", "users"), 1):
            expect(state(name)).to_contain_text(t["linePlace"].format(place=place))
        assert [e["job"] for e in turns.look()["waiting"]] == ["stock", "users"]
        for name in ("orders", "stock", "users"):
            (project / f"{name}.go").touch()
        expect(state("users")).to_contain_text(t["success"], timeout=60_000)


def test_a_button_which_came_close_can_be_pressed(project, browser):  # noqa: F811
    """A job which starts leaves its row, and the next one takes its place."""
    from playwright.sync_api import expect

    with editor(project, browser, "en", HELD) as page:
        listed(page)
        row(page, "orders").locator(".run").click()
        expect(row(page, "orders").locator('[data-line="stop"]')).to_be_visible()
        # The rows have moved to their parts, so they stay where they are now.
        page.locator("#items tr").nth(1).and_(row(page, "orders")).wait_for()
        box = row(page, "stock").locator(".run").bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        with page.expect_response("**/start"):
            page.mouse.click(x, y)
        # Its button is 8 px beside the pointer now, whatever the rows did.
        page.evaluate(
            """([x, y]) => {
                const b = document.querySelector('tr[data-id="users"] .run');
                const r = b.getBoundingClientRect(), s = document.body.style;
                s.position = "relative";
                s.left = x - r.x - r.width / 2 + "px";
                s.top = y + 8 - r.y - r.height / 2 + "px";
            }""",
            [x, y],
        )
        page.mouse.click(x, y + 8)
        expect(row(page, "users").locator('[data-line="cancel"]')).to_be_visible()
        for name in ("orders", "stock", "users"):
            (project / f"{name}.go").touch()
        until(finished, 30)
    assert storage.catalog(project).table_exists("shop.users")


def test_no_other_button_comes_under_the_pointer(project, browser):  # noqa: F811
    """The rows move up and down when a job starts, and a press is on its way."""
    under = """([x, y]) => {
        const e = document.elementFromPoint(x, y);
        return [e.closest("tr")?.dataset.id, !!e.closest(".run")];
    }"""
    with editor(project, browser, "en", HELD) as page:
        listed(page)
        sent = []
        page.on("request", lambda r: r.url.endswith("/start") and sent.append(r.post_data_json["job"]))
        row(page, "orders").locator(".run").click()
        box = row(page, "users").locator(".run").bounding_box()
        spot = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(*spot)
        row(page, "orders").locator('[data-line="stop"]').wait_for()
        page.wait_for_timeout(900)
        assert page.evaluate(under, spot) == ["users", True]
        with page.expect_response("**/start"):
            page.mouse.click(*spot)
        # A pointer which only lies there does not hold the rows for long.
        page.mouse.move(spot[0] + 1, spot[1])
        page.locator("#items tr").nth(1).and_(row(page, "orders")).wait_for(timeout=5000)
        assert sent == ["orders", "users"]
        for name in ("orders", "users"):
            (project / f"{name}.go").touch()
        until(finished, 30)


@pytest.fixture
def family(files):
    """Three files of which each runs after the one before, and two more which
    name a job that is not there."""
    after = dict(grades="orders", report="grades", alone="nobody", lost="nowhere")
    for name, parent in after.items():
        (files / f"{name}.csv").write_text("id\n1\n2\n")
        text = (files / "orders.yaml").read_text().replace("orders", name)
        (files / f"{name}.yaml").write_text(f"after: [{parent}]\n{text}")
    budget.choose("custom", 4 * GIB, 3)
    return files


def finished():
    return not turns.look()["running"] and not turns.look()["waiting"]


@pytest.mark.parametrize("lang", LANGS)
def test_jobs_which_follow_each_other_run_once_in_their_order(family, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    names = ("orders", "grades", "report")
    with editor(family, browser, lang, HELD) as page:
        listed(page)
        for name in names:
            row(page, name).locator(".run").click(timeout=3000)
        for name, parent in (("grades", "orders"), ("report", "grades")):
            said = t["lineAfter"].format(job=f"Load {parent}")
            expect(row(page, name)).to_contain_text(said, timeout=5000)
        expect(page.locator("#error")).to_be_hidden()
        # Moved to the front, it still waits for what it needs.
        row(page, "report").locator('[data-line="first"]').click()
        # Two more could run at once. One which needs nobody does.
        row(page, "users").locator(".run").click()
        going(page, family, "users")
        for name in ("orders", "grades", "report"):
            going(page, family, name)
            for later in names[names.index(name) + 1 :]:
                assert not (family / f"{later}.going").exists()
            (family / f"{name}.go").touch()
        (family / "users.go").touch()
        for name in names:
            expect(row(page, name).locator(".state")).to_contain_text(
                t["success"], timeout=60_000
            )
        until(finished, 30)
    assert registered(family) == {*names, "users", "stock"}
    for name in names:
        assert rows(family, name) == 2 and len(jobs.logs(family, name)) == 1


@pytest.mark.parametrize("end", ["stop", "fail"])
@pytest.mark.parametrize("lang", LANGS)
def test_a_job_whose_parent_did_not_succeed_says_so(family, browser, lang, end):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    if end == "fail":
        text = (family / "orders.yaml").read_text()
        (family / "orders.yaml").write_text(
            text.replace("transform:", "transform:\n  bad: {from: orders, filter: nope > 0}")
        )
    with editor(family, browser, lang, HELD) as page:
        listed(page)
        for name in ("orders", "grades", "report"):
            row(page, name).locator(".run").click(timeout=3000)
        expect(row(page, "report")).to_have_attribute(
            "data-state", "waiting", timeout=5000
        )
        going(page, family, "orders")
        if end == "stop":
            row(page, "orders").locator('[data-line="stop"]').click()
        else:
            (family / "orders.go").touch()
        for name, parent in (("grades", "orders"), ("report", "grades")):
            said = t["parentFailed"].format(job=parent)
            expect(row(page, name)).to_have_attribute(
                "data-state", "failed", timeout=60_000
            )
            expect(row(page, name).locator(".jobCell")).to_contain_text(said)
            expect(page.locator("#error")).to_contain_text(f"Load {name} · {said}")
        until(finished, 30)
    assert registered(family) == {"stock"}
    assert rows(family, "grades") is None and not (family / "grades.going").exists()


@pytest.mark.parametrize("lang", LANGS)
def test_every_refused_job_is_named(family, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    with editor(family, browser, lang, HELD) as page:
        listed(page)
        for name in ("alone", "lost"):
            row(page, name).locator(".run").click(timeout=3000)
        for name, parent in (("alone", "nobody"), ("lost", "nowhere")):
            said = f"Load {name} · " + t["notFound"].format(job=parent)
            expect(page.locator("#error")).to_contain_text(said)
    assert not jobs.logs(family, "alone")


@pytest.mark.parametrize("where", ["list", "editor"])
def test_a_new_job_waits_for_the_one_before_it(family, browser, where):  # noqa: F811
    """Also where it is only registered, or run in the editor."""
    from playwright.sync_api import expect

    with editor(family, browser, "en", HELD) as page:
        listed(page)
        row(page, "orders").locator(".run").click()
        going(page, family, "orders")
        if where == "list":
            register(page, "grades")
            expect(row(page, "grades")).to_have_attribute("data-state", "waiting")
        else:
            page.goto(page.url.replace("/jobs", "/?file=grades.yaml"))
            page.wait_for_selector(".n")
            page.click("#go")
            until(lambda: turns.look()["waiting"], 30)
        assert registered(family) == {"stock"}
        (family / "grades.go").touch()
        (family / "orders.go").touch()
        until(lambda: "grades" in registered(family), 30)
        until(finished, 30)
    assert rows(family, "grades") == (None if where == "list" else 2)


def test_a_row_scrolled_under_the_pointer_can_be_pressed(project, browser):  # noqa: F811
    """A double click never runs the neighbour, though a quick press after a
    scroll may come to the very same spot."""
    from playwright.sync_api import expect

    with editor(project, browser, "en", HELD) as page:
        listed(page)
        page.set_viewport_size(dict(width=1200, height=500))
        page.add_style_tag(content="body { min-height: 3000px }")
        middle = """name => {
            const r = document.querySelector(`tr[data-id="${name}"] .run`).getBoundingClientRect();
            return [r.x + r.width / 2, r.y + r.height / 2];
        }"""
        x, y = page.evaluate(middle, "orders")
        sent = []
        page.on("request", lambda r: r.url.endswith("/start") and sent.append(r.post_data_json["job"]))
        page.mouse.dblclick(x, y)
        page.evaluate("([y, of]) => scrollBy(0, eval(`(${of})`)('stock')[1] - y)", [y, middle])
        page.mouse.click(x, y)
        for name in ("orders", "stock"):
            expect(row(page, name)).to_have_attribute(
                "data-state", "running" if name == "orders" else "waiting", timeout=5000
            )
        page.wait_for_timeout(1000)
        assert sent == ["orders", "stock"]
        for name in ("orders", "stock"):
            (project / f"{name}.go").touch()
        until(finished, 30)


def test_rows_stay_for_a_moment_after_a_press(project, browser):  # noqa: F811
    with editor(project, browser, "en", HELD) as page:
        listed(page)
        names = "() => [...document.querySelectorAll('#items tr')].map(r => r.dataset.id || r.dataset.part)"
        before = page.evaluate(names)
        row(page, "users").locator(".run").click()
        page.wait_for_timeout(300)
        assert page.evaluate(names) == before
        page.wait_for_timeout(700)
        assert page.evaluate(names)[:2] == ["running", "users"]
        (project / "users.go").touch()
        until(finished, 30)
