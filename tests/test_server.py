import socket
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from shutil import copy

from icebrewer.server import Server, request


def test_editor(tmp_path):
    example = Path(__file__).parents[1] / "examples"
    copy(example / "orders.csv", tmp_path)
    file = tmp_path / "workflow.yaml"
    assert request(file, "open", {})["steps"] == {}
    copy(example / "orders.yaml", file)
    steps = request(file, "open", {})["steps"]
    steps["publish"]["mode"] = "append"
    del steps["publish"]["key"]
    steps["paid"]["name"] = "결제"
    request(file, "save", {"steps": steps, **request(file, "revision", {})})
    assert request(file, "open", {})["steps"] == steps
    first = request(file, "run", {"steps": steps, **request(file, "revision", {})})
    assert first["results"]["paid"]["preview"][0]["id"] == 1
    snapshot = first["history"]["publish"][0]["id"]
    assert isinstance(snapshot, str)
    failed = request(file, "run", {"steps": steps, **request(file, "revision", {})})
    assert "Duplicate" in failed["results"]["verify"]["error"]
    assert failed["history"] == first["history"]
    steps["publish"]["mode"] = "overwrite"
    second = request(file, "run", {"steps": steps, **request(file, "revision", {})})
    assert second["history"]["publish"][1]["current"]
    restored = request(
        file,
        "rollback",
        {
            **request(file, "revision", {}),
            "key": "publish",
            "table": "sales.orders",
            "snapshot": snapshot,
        },
    )
    assert restored["history"]["publish"][0]["current"]


def test_profile_for_cli_and_editor(tmp_path, monkeypatch, capsys):
    import sys

    from icebrewer import cli, storage

    example = Path(__file__).parents[1] / "examples"
    copy(example / "orders.csv", tmp_path)
    path = tmp_path / "orders.yaml"
    copy(example / "orders.yaml", path)
    # Route the named profile to an isolated SQLite catalog for this test.
    other = tmp_path / "other"
    other.mkdir()
    target = storage.catalog(other)
    monkeypatch.setenv("ICEBREWER_CATALOG", "demo")
    monkeypatch.setenv(
        "PYICEBERG_CATALOG__DEMO__URI", "http://127.0.0.1:8181/api/catalog"
    )

    def rest(profile, **properties):
        assert profile == "demo"
        return target

    monkeypatch.setattr(storage, "RestCatalog", rest)
    monkeypatch.setattr(
        sys, "argv", ["icebrewer", "--root", str(tmp_path), "run", str(path)]
    )
    cli.main()
    capsys.readouterr()
    result = request(path, "open", {})
    assert result["catalog"] == "demo"
    first = result["history"]["publish"][0]["id"]
    monkeypatch.setattr(sys, "argv", ["icebrewer", "history", "sales.orders"])
    cli.main()
    assert first in capsys.readouterr().out
    del result["steps"]["publish"]["key"]
    result["steps"]["publish"]["mode"] = "overwrite"
    second = request(path, "run", result)
    assert second["history"]["publish"][-1]["current"]
    monkeypatch.setattr(sys, "argv", ["icebrewer", "rollback", "sales.orders", first])
    cli.main()
    assert request(path, "open", {})["history"]["publish"][0]["current"]


def test_two_targets(tmp_path):
    example = Path(__file__).parents[1] / "examples"
    for name in ("daily.yaml", "daily_orders.csv", "customers.csv"):
        copy(example / name, tmp_path)
    path = tmp_path / "daily.yaml"
    doc = request(path, "open", {})
    first = request(path, "run", doc)
    assert first["results"]["publish"]["rows"] == 5
    assert {
        row["grade"]: row["total"] for row in first["results"]["publish_2"]["preview"]
    } == {"gold": 53000, "silver": 8500, "bronze": 9000}
    failed = request(path, "run", first)
    assert failed["failure"] == {"step": "verify", "unchanged": "sales.daily_orders"}
    (tmp_path / "daily_orders.csv").write_text(
        "order_id,customer_id,amount\n907,1002,12000\n"
    )
    second = request(path, "run", failed)
    detail = second["history"]["publish"][-1]
    assert (detail["mode"], detail["added"], detail["rows"]) == ("append", 1, 6)
    assert second["history"]["publish_2"][-1]["mode"] == "overwrite"
    assert second["results"]["publish_2"]["preview"] == [
        {"grade": "silver", "total": 12000}
    ]


def test_changed_or_missing_main_never_claimed_unchanged():
    from icebrewer.server import failure_context

    steps = {
        "verify": {"type": "check"},
        "target": {"type": "load", "inputs": ["verify"], "table": "sales.orders"},
    }
    results = {"verify": {"error": "Duplicate"}, "target": {"error": "Check failed"}}
    for after in ({}, {"target": [{"id": "2", "current": True}]}):
        assert failure_context(steps, results, "", {"target": "1"}, after) == {
            "step": "verify"
        }


def test_no_new_files_keeps_last_loaded_counts(tmp_path):
    path = tmp_path / "updates.yaml"
    path.write_text("""collect:
  orders: {path: '*.csv', only_new: true}
serve:
  sales.orders: {from: orders, mode: upsert, key: id, check: {unique: id}}
""")
    steps = request(path, "open", {})["steps"]

    def run():
        return request(path, "run", {"steps": steps, **request(path, "revision", {})})

    assert run()["last_load"] is None
    for key in ["a", "b"]:
        (tmp_path / f"{key}.csv").write_text("id\n1\n")
        data = run()
        if key == "a":
            stamp = data["runs"][0]["started"]
    for response in (run(), request(path, "open", {})):
        assert response["results"]["publish"]["outcome"] == "no_new_files"
        assert response["last_load"]["started"] == stamp
        assert response["last_load"]["steps"]["publish"]["account"]["inserted"] == 1
        assert response["last_load"]["steps"]["orders"]["rows"] == 1


def test_counts_follow_run_revision_and_legacy_history(tmp_path):
    from icebrewer import jobs

    path = tmp_path / "orders.yaml"
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    text = """collect:
  a: {path: a.csv, only_new: true}
serve:
  sales.orders: {from: a, mode: append}
"""
    path.write_text(text)
    jobs.apply(tmp_path, path)
    jobs.run(tmp_path, "orders")

    def opened():
        return request(None, "open", {"job": "orders"}, tmp_path)

    assert opened()["results"]["a"]["rows"] == 2
    assert "counts_version" not in opened()
    path.write_text(text + "# changed\n")
    assert opened()["counts_version"] == "earlier"
    assert opened()["results"]["a"]["rows"] == 2
    # No new files means the counts belong to the preceding publication.
    jobs.run(tmp_path, path)
    assert opened()["last_load"]["steps"]["a"]["rows"] == 2
    assert opened()["counts_version"] == "earlier"
    with jobs.database(tmp_path) as db:
        db.execute("DELETE FROM runs WHERE rowid=2")
        # Rebuilt, not DROP COLUMN: that needs SQLite 3.35 and Rocky 9 has 3.34.
        columns = "job,run_id,started,status,duration,steps,sources,memory"
        db.execute("ALTER TABLE runs RENAME TO newer")
        db.execute(f"CREATE TABLE runs({columns})")
        db.execute(f"INSERT INTO runs(rowid,{columns}) SELECT rowid,{columns} FROM newer")
        db.execute("DROP TABLE newer")
        db.execute("PRAGMA user_version=2")
    assert opened()["counts_version"] == "earlier"
    path.write_text(text)
    legacy = opened()
    assert legacy["results"]["publish"]["rows"] == 2
    assert legacy["counts_version"] == "unknown"


def test_closed_browser(tmp_path, monkeypatch):
    from icebrewer import server

    def exercise(http):
        handler = object.__new__(http.RequestHandlerClass)

        def disconnected(self):
            raise reason()

        monkeypatch.setattr(server.BaseHTTPRequestHandler, "handle", disconnected)
        for reason in (BrokenPipeError, ConnectionResetError):
            handler.handle()
            assert handler.close_connection
            handler.close_connection = False

    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", exercise)
    server.serve(None, 0, tmp_path)


def test_the_editor_starts_without_looking_up_a_name(monkeypatch):
    def lookup(*args):
        raise AssertionError("the editor asked for a host name")

    monkeypatch.setattr(socket, "getfqdn", lookup)
    with Server(("127.0.0.1", 0), BaseHTTPRequestHandler) as editor:
        assert editor.server_name == "127.0.0.1"
        assert editor.server_port == editor.server_address[1] > 0
