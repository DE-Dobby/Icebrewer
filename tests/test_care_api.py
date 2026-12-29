"""What the page "Table care" asks: one action at a time, told as it is."""

import threading
import time

import pytest

from icebrewer import care, care_api, care_lock, jobs, notify
from icebrewer.cli import main
from test_care import NAME, disk, load_many, rows


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CATALOG", "local")
    load_many(tmp_path, 6)
    return tmp_path


@pytest.fixture
def gate(monkeypatch):
    """Holds the first action of a run until the test lets it go."""
    entered, leave = threading.Event(), threading.Event()
    act = care.ACTIONS["expire"]

    def held(*args):
        entered.set()
        assert leave.wait(30)
        return act(*args)

    monkeypatch.setitem(care.ACTIONS, "expire", held)
    yield entered, leave
    leave.set()


def ask(root, action, name=NAME, **body):
    return care_api.request(root, action, dict(table=name, **body))


def begin(root, request="a", parts=care.PARTS):
    return ask(root, "care_start", parts=list(parts), request=request)["job"]


def ended(root):
    for _ in range(600):
        job = care_api.state(root, NAME)
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("The action did not end")


def test_a_second_start_starts_nothing(root, gate):
    before = rows(root)
    begin(root, "a")
    assert gate[0].wait(30)
    assert begin(root, "a")["id"] == "a"
    assert begin(root, "b", ["compact"])["id"] == "a"
    seen = ask(root, "care_table")
    assert "preview" not in seen
    assert seen["job"]["preview"]["files"] == 6
    listed = care_api.request(root, "care_list", {})["tables"]
    assert [r["status"] for r in listed] == ["running"]
    gate[1].set()
    job = ended(root)
    assert job["state"] == "done"
    assert job["result"]["after"]["files"] == 1
    assert rows(root) == before
    # The same request which arrives again after the end does not run twice.
    assert begin(root, "a")["state"] == "done"
    assert [h["action"] for h in ask(root, "care_table")["history"]] == ["compact"]


def test_stop_leaves_the_table_as_it_was(root, gate):
    before, files = rows(root), disk(root / ".icebrewer" / "shop")
    begin(root)
    assert gate[0].wait(30)
    ask(root, "care_stop")
    gate[1].set()
    assert ended(root)["state"] == "stopped"
    assert rows(root) == before
    assert disk(root / ".icebrewer" / "shop") == files


def test_a_load_which_is_running_refuses_the_action(root):
    files = disk(root / ".icebrewer" / "shop")
    with care_lock.named("orders"), care_lock.writing(root, [NAME]):
        begin(root)
        job = ended(root)
    assert job["state"] == "refused"
    assert job["refused"] == dict(key="careBusy", values=dict(job="orders"))
    assert disk(root / ".icebrewer" / "shop") == files


def test_care_by_another_process_is_told_and_no_preview_is_read(root):
    with care_lock.tidying(root, NAME):
        seen = ask(root, "care_table")
    assert seen["taken"] and "preview" not in seen
    assert ask(root, "care_table")["preview"]["snapshots"] == 6


def test_what_is_not_there_is_said(root):
    assert ask(root, "care_table", "shop.nothing") == dict(missing=True)
    with pytest.raises(ValueError):
        begin(root, parts=["everything"])


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_command_says_a_count_once(root, lang, capsys, monkeypatch):
    monkeypatch.setattr(
        "sys.argv",
        ["icebrewer", "--lang", lang, "--root", str(root), "maintain", NAME]
        + ["--keep", "1", "--keep-days", "0"],
    )
    with pytest.raises(SystemExit) as done:
        main()
        raise SystemExit(0)
    assert not done.value.code
    said = capsys.readouterr().out
    assert "5" in said and "개개" not in said


def command(root, monkeypatch, capsys, *options):
    monkeypatch.setattr(
        "sys.argv",
        ["icebrewer", "--lang", "en", "--root", str(root), "maintain", *options],
    )
    try:
        main()
        status = 0
    except SystemExit as done:
        status = done.code or 0
    return status, capsys.readouterr().out


def test_the_command_exits_3_while_a_job_loads(root, capsys, monkeypatch):
    files = disk(root / ".icebrewer" / "shop")
    with care_lock.named("orders"), care_lock.writing(root, [NAME]):
        status, said = command(root, monkeypatch, capsys, "--all", "--yes")
    assert status == 3 and "orders" in said
    assert disk(root / ".icebrewer" / "shop") == files
    assert command(root, monkeypatch, capsys, "--all", "--yes")[0] == 0


def test_the_command_tells_the_jobs_which_write_the_table(
    root, capsys, monkeypatch
):
    (root / "orders.yaml").write_text(
        "collect:\n  a: {path: 'data/*.csv'}\nserve:\n  shop.orders:\n"
        "    from: a\n    mode: append\n"
        "notify: {to: team, on: [success, failure]}\n"
    )
    jobs.apply(root, root / "orders.yaml")
    sent = []
    monkeypatch.setattr(notify, "deliver", lambda to, told: sent.append((to, told)))
    # A look and an action with nothing to do tell nobody.
    command(root, monkeypatch, capsys, NAME)
    command(root, monkeypatch, capsys, NAME, "--expire", "--yes")
    assert sent == []
    assert command(root, monkeypatch, capsys, NAME, "--compact", "--yes")[0] == 0
    [(to, told)] = sent
    assert to == "team"
    assert told["job"] == "orders" and told["result"] == "success"
    assert told["tables_changed"] and told["rows_loaded"] == 0


def test_a_history_which_cannot_be_written(root, capsys, monkeypatch):
    before = rows(root)
    (root / ".icebrewer" / "care.db").mkdir()
    status, said = command(root, monkeypatch, capsys, NAME, "--compact", "--yes")
    assert status == 0 and "could not be written" in said
    assert rows(root) == before
    assert ask(root, "care_table")["history"] == []
