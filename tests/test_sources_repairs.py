"""Connections, code files and positions: what is said of them is so."""

import json
import subprocess
import sys

import pytest

from icebrewer import cli, connections, database, i18n, python_assist


def icebrewer(root, *args):
    return subprocess.run(
        [sys.executable, "-c", "from icebrewer.entry import main; main()", *args,
         "--root", str(root)],
        cwd=root, capture_output=True, text=True, timeout=120,
    )


def test_only_database_addresses_are_databases(tmp_path, monkeypatch):
    for name, value in {
        "SHOP_DB": "postgresql://u:p@localhost/shop",
        "OLD_DB": "postgres://u:p@localhost/shop",
        "MY_DB": "mysql://u:p@localhost/shop",
        "SHOP_KEY": "sample-only-key",
        "NODE": "https://127.0.0.1:1/x",
        "OTHER": "redis://localhost:6379",
    }.items():
        monkeypatch.setenv("ICEBREWER_CONNECTION_" + name, value)
    kinds = {r["name"]: r["kind"] for r in connections.external() if r["origin"] == "env"}
    assert kinds == {
        "shop_db": "postgres", "old_db": "postgres", "my_db": "mysql",
        "shop_key": "api", "node": "api", "other": "api",
    }
    # What a database step lists, and what a draft of the AI is offered.
    assert database.connections() == ["my_db", "old_db", "shop_db"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_an_api_which_was_not_reached_is_not_said_to_be_connected(tmp_path, monkeypatch, lang):
    monkeypatch.setenv("ICEBREWER_CONNECTION_DEAD", "http://127.0.0.1:1/x")
    (tmp_path / ".icebrewer").mkdir()
    done = icebrewer(tmp_path, "connections", "test", "dead", "--lang", lang)
    assert done.returncode == 3, done.stdout + done.stderr
    assert done.stdout.strip() == i18n.strings(lang)["connUnchecked"]
    assert i18n.strings(lang)["connOK"] not in done.stdout
    done = icebrewer(tmp_path, "connections", "test", "dead", "--json")
    assert done.returncode == 3 and json.loads(done.stdout) == {"ok": False, "unchecked": True}


def test_each_connection_names_registered_jobs_apart_from_files(tmp_path, monkeypatch):
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "http://127.0.0.1:1/x")
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP_DB", "postgresql://u:p@localhost/shop")
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    (tmp_path / "code").mkdir()
    (tmp_path / "code/a.py").write_text(
        "def collect(position=None, *, shop):\n    return\n    yield\n"
    )
    job = "collect:\n  s: {python: code/a.py, connections: [shop]}\nserve:\n  qa.s: {from: s, mode: append}\n"
    (tmp_path / "kept.yaml").write_text(job)
    (tmp_path / "loose.yaml").write_text(job)
    (tmp_path / "db.yaml").write_text(
        "collect:\n  o: {connection: shop_db, table: public.orders}\n"
        "serve:\n  qa.o: {from: o, mode: overwrite}\n"
    )
    done = icebrewer(tmp_path, "apply", "kept.yaml")
    assert done.returncode == 0, done.stdout + done.stderr
    items = {r["name"]: r for r in connections.listing(tmp_path, editor=True)["items"]}
    assert items["shop"]["uses"] == {"jobs": ["kept"], "files": ["loose.yaml"]}
    assert items["shop_db"]["uses"] == {"jobs": [], "files": ["db.yaml"]}
    # The command line lists as it did.
    assert "uses" not in connections.listing(tmp_path)["items"][0]


def test_a_new_step_may_not_take_a_file_which_is_there_or_named(tmp_path):
    (tmp_path / "code").mkdir()
    (tmp_path / "code/collect.py").write_text("x = 1\n")
    job = "collect:\n  c: {python: ./code/named.py}\nserve:\n  qa.c: {from: c, mode: append}\n"
    (tmp_path / "other.yaml").write_text(job)
    assert python_assist.taken(tmp_path, tmp_path) == ["code/collect.py", "code/named.py"]


def test_a_file_of_several_jobs_names_them(tmp_path):
    (tmp_path / "code").mkdir()
    (tmp_path / "code/s.py").write_text("x = 1\n")
    for name in ("a", "b"):
        (tmp_path / f"{name}.yaml").write_text(
            "collect:\n  c: {python: code/s.py}\nserve:\n  qa.c: {from: c, mode: append}\n"
        )
    steps = {"c": {"type": "collect", "code": "code/s.py"}}
    assert python_assist.shared(tmp_path, tmp_path, steps) == {"code/s.py": ["a.yaml", "b.yaml"]}


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_code_without_a_position_is_said_to_read_from_the_start(capsys, lang):
    t = i18n.strings(lang)
    item = dict(table="qa.c", state="kept", position=None, label=None, more=False, written=None)
    for step, state in (({"takes_position": False}, "kept"), ({}, "no_position"), ({}, "kept")):
        cli.show_positions(
            {"steps": [dict(step, step="c", agree=True, tables=[dict(item, state=state)])]}, t
        )
        said = capsys.readouterr().out
        assert t["positionEveryTime"] in said and t["positionOther"] not in said
