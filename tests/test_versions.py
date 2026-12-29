"""The number vN of a job: the place of a record in the list of its records."""
# The browser fixture is imported, so each test which asks for it "redefines" it.
# ruff: noqa: F811

import json
from pathlib import Path

import pytest

from editor_core import browser, editor, open_step, saved  # noqa: F401
from history_fake import JOB, changed, git, isolate, project, records, save
from icebrewer import git_run, history_remote as remote, job_history as history, server
from icebrewer.cli import main

SENT = changed(JOB)


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")


@pytest.fixture
def root(tmp_path):
    folder = project(tmp_path / "shop")
    (folder / "orders.csv").write_text("region,amount,status\nnorth,5,paid\n")
    return folder


def cli(monkeypatch, capsys, root, *args):
    monkeypatch.setattr("sys.argv", ["icebrewer", args[0], "--root", str(root), *args[1:]])
    main()
    return capsys.readouterr().out


def numbers(root, job="daily"):
    return [item.get("version") for item in records(root, job)]


def agrees(root, job="daily"):
    """The list of jobs, the status of the editor and the history say the same."""
    found = numbers(root, job)
    assert found == list(range(len(found), 0, -1))
    newest = found[0] if found else None
    assert history.versions(root).get(job) == newest
    assert history.status(root)["versions"].get(job) == newest
    return newest


def version_of(n):
    return "amount > %d" % n


def saves(root, count, name="daily.yaml", job="daily"):
    for n in range(count):
        save(root, JOB.replace("status = 'paid'", version_of(n)), name, job)


def test_a_record_has_its_place_in_the_history(root):
    assert history.versions(root) == {}
    assert history.status(root)["versions"] == {}
    save(root)
    assert agrees(root) == 1
    save(root, SENT)
    save(root, SENT)  # Nothing differs: no record, and no new number.
    assert agrees(root) == 2


def test_each_job_counts_its_own(root):
    save(root)
    save(root, JOB, "weekly.yaml", "weekly")
    save(root, SENT)
    assert history.versions(root) == {"daily": 2, "weekly": 1}


def test_older_pages_keep_their_numbers(root):
    saves(root, 7)  # And one of the file as it was before them.
    pages = [history.listing(root, "daily", 3, offset) for offset in (0, 3, 6)]
    assert [[r["version"] for r in page["records"]] for page in pages] == [
        [8, 7, 6],
        [5, 4, 3],
        [2, 1],
    ]


def test_a_manual_mode_and_a_change_outside(root):
    save(root)
    history.configure(root, "manual")
    (root / "daily.yaml").write_text(SENT)
    save(root, SENT.replace("Daily", "Weekly"))
    assert agrees(root) == 1  # Nothing is recorded until the user says so.
    history.record(root)
    assert agrees(root) == 2
    history.configure(root, "auto")
    # Changed outside and saved over: the change outside is a record of its own.
    (root / "daily.yaml").write_text(JOB.replace("'paid'", "'held'"))
    assert agrees(root) == 2
    save(root, JOB.replace("'paid'", "'sent'"))
    assert agrees(root) == 4


def test_a_restore_is_a_new_number(root):
    save(root)
    save(root, SENT)
    history.restore(root, ["daily"], records(root)[-1]["id"])
    assert agrees(root) == 3


def test_a_job_renamed_or_made_again(root):
    save(root)
    save(root, SENT)
    (root / "daily.yaml").rename(root / "other.yaml")
    assert history.versions(root).get("other") is None
    save(root, None, "other.yaml", "other")
    assert history.versions(root) == {"daily": 2, "other": 1}
    # Deleted and made again under the name: the history lists both lives.
    (root / "other.yaml").unlink()
    save(root, JOB)
    assert agrees(root) == 3


def test_nothing_where_the_history_is_off(root, monkeypatch, capsys):
    save(root)
    history.configure(root, "off")
    assert history.versions(root) == {}
    assert history.status(root)["versions"] == {}
    assert numbers(root) == [None]
    assert "v1" not in cli(monkeypatch, capsys, root, "changes", "list", "daily")
    history.configure(root, "auto")
    assert agrees(root) == 1
    monkeypatch.setattr(git_run, "available", lambda: False)
    assert history.versions(root) == {}


def test_records_received_and_joined(tmp_path):
    hub = tmp_path / "hub.git"
    git(tmp_path, "init", "--quiet", "--bare", "hub.git")
    one = project(tmp_path / "one")
    save(one)

    def move(root, way):
        head = remote.check(root)[way]["head"]
        return getattr(remote, "send" if way == "send" else "receive")(root, head)

    remote.connect(one, str(hub))
    move(one, "send")
    two = tmp_path / "two"
    two.mkdir()
    remote.connect(two, str(hub))
    move(two, "receive")
    assert agrees(two) == 1
    save(two, SENT)
    move(two, "send")
    # Another job here, so that both sides have records and they are merged.
    save(one, JOB, "weekly.yaml", "weekly")
    move(one, "receive")
    # The joining record is one more entry of this computer's list of the job.
    assert agrees(one) == 3
    assert agrees(one, "weekly") == 1
    # Both changed one job in other places: the merge is a record of its own,
    # and no number is given twice.
    save(one, SENT.replace("Daily", "Weekly"))
    save(two, SENT.replace("demo.sales", "demo.kept"))
    move(two, "send")
    move(one, "receive")
    agrees(one)
    ids = [item["id"] for item in records(one)]
    assert len(set(ids)) == len(ids)


def test_the_list_of_jobs_reads_the_log_once(root, monkeypatch):
    saves(root, 3)
    for n in range(5):
        save(root, JOB, f"job{n}.yaml", f"job{n}")
    history.COUNTED.clear()
    logs = []
    run = git_run.run

    def counting(folder, *args, **options):
        logs.extend(a for a in args[:1] if a == "log")
        return run(folder, *args, **options)

    monkeypatch.setattr(git_run, "run", counting)
    found = history.versions(root)
    assert found["daily"] == 4 and len(found) == 6
    assert len(logs) <= 2  # One to count, and at most one to find the repository.
    logs.clear()
    assert history.versions(root) == found
    assert len(logs) <= 1


def test_the_rows_of_the_list_of_jobs(root, monkeypatch, capsys):
    cli(monkeypatch, capsys, root, "apply", str(root / "daily.yaml"))
    save(root)
    save(root, JOB, "weekly.yaml", "weekly")  # Saved and never registered.
    (row,) = server.editor_listing(root)["jobs"]
    assert row["version"] == 1
    assert server.project_listing(root)["fileInfo"]["weekly.yaml"]["version"] == 1
    # Another file of a registered job's name stands in a row of its own, and
    # like two files of one name it would show one number twice.
    (root / "daily.yml").write_text(SENT)
    (root / "weekly.yml").write_text(SENT)
    files = server.project_listing(root)["fileInfo"]
    assert sorted(files) == ["daily.yml", "weekly.yaml", "weekly.yml"]
    assert not any("version" in item for item in files.values())


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_commands(root, monkeypatch, capsys, lang):
    cli(monkeypatch, capsys, root, "apply", str(root / "daily.yaml"), "--lang", lang)
    save(root)
    save(root, SENT)
    said = cli(monkeypatch, capsys, root, "list", "--lang", lang)
    head, row = said.strip().split("\n")
    assert head.split("\t")[-1] == ("Version" if lang == "en" else "버전")
    assert row.split("\t")[-1] == "v2"
    (item,) = json.loads(cli(monkeypatch, capsys, root, "list", "--json"))
    assert item["version"] == 2
    said = cli(monkeypatch, capsys, root, "changes", "list", "daily", "--lang", lang)
    assert [line.split()[1] for line in said.strip().split("\n")] == ["v2", "v1"]
    found = json.loads(cli(monkeypatch, capsys, root, "changes", "list", "daily", "--json"))
    assert [r["version"] for r in found["records"]] == [2, 1]
    history.configure(root, "off")
    said = cli(monkeypatch, capsys, root, "list", "--lang", lang)
    assert "v2" not in said and len(said.split("\n")[0].split("\t")) == 8


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_head_of_the_editor(tmp_path, browser, monkeypatch, lang):
    example = Path(__file__).resolve().parents[1] / "examples/orders.yaml"
    (tmp_path / "orders.yaml").write_text(example.read_text())
    (tmp_path / "orders.csv").write_text("id,amount\n1,3\n2,7\n")
    history.record(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        number = page.locator("#jobVersion")
        number.filter(has_text="v1").wait_for()
        open_step(page, "paid")
        page.locator("#ins textarea").first.fill("SELECT * FROM orders WHERE amount > 5")
        page.locator("#saveState:not(.clean)").wait_for()
        assert number.inner_text() == "v1"  # An edit which is not saved.
        page.click("#save")
        saved(page)
        number.filter(has_text="v2").wait_for()  # Without loading anew.
        page.click("#railChanges")
        page.locator(".hsHead h3 .ver").filter(has_text="v2").wait_for()
        assert page.locator(".hsEntry .ver").all_inner_texts() == ["v2", "v1"]
        options = page.locator(".hsHead select option").all_inner_texts()
        assert options[-1].startswith("v1 · ")
        page.locator(".hsEntry").nth(1).click()
        page.locator(".hsHead h3 .ver").filter(has_text="v1").wait_for()


def test_an_open_editor_takes_the_newest_number(tmp_path, browser):
    example = Path(__file__).resolve().parents[1] / "examples/orders.yaml"
    (tmp_path / "orders.yaml").write_text(example.read_text())
    (tmp_path / "orders.csv").write_text("id,amount\n1,3\n2,7\n")
    history.record(tmp_path)

    def edit(page, least):
        open_step(page, "paid")
        field = page.locator("#ins textarea").first
        field.fill("SELECT * FROM orders WHERE amount > %d" % least)
        page.locator("#saveState:not(.clean)").wait_for()
        return field

    def save_it(page):
        page.click("#save")
        # The other tab's draft may be asked about first.
        over = page.get_by_role("button", name="Save mine over it")
        page.locator("#saveState.clean").or_(over).first.wait_for()
        if over.is_visible():
            over.click()
        saved(page)

    with editor(tmp_path, browser, "en") as first:
        second = first.context.new_page()
        second.goto(first.url)
        number = second.locator("#jobVersion")
        number.filter(has_text="v1").wait_for()
        typed = edit(second, 9)
        # Saved in another tab: seen on coming back, the edit left as it was.
        edit(first, 1)
        save_it(first)
        second.evaluate("dispatchEvent(new Event('focus'))")
        number.filter(has_text="v2").wait_for()
        assert typed.input_value().endswith("amount > 9")
        # And where the page only asks how its job is, as a poll does.
        edit(first, 2)
        save_it(first)
        second.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        number.filter(has_text="v3").wait_for()
        assert typed.input_value().endswith("amount > 9")
        # Recorded in a terminal, where no file changes.
        history.configure(tmp_path, "manual")
        edit(first, 3)
        save_it(first)
        assert first.locator("#jobVersion").inner_text() == "v3"
        history.record(tmp_path)
        first.evaluate("dispatchEvent(new Event('focus'))")
        first.locator("#jobVersion").filter(has_text="v4").wait_for()
