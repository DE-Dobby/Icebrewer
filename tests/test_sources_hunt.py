"""What a hunt for faults found in connections, names and the table finder."""

import json
import threading
import time

import pytest
from test_signin import PASSWORD, serving, signed_in
from test_sources_repairs import icebrewer

from icebrewer import access, connections, database, db_tables, jobs, pipeline, python_assist, secret_store


def test_an_own_role_without_jobs_view_gets_numbers_not_job_names(tmp_path):
    (tmp_path / "secret_payroll.yaml").write_text(
        "collect:\n  pay: {connection: hr, table: public.pay}\n"
        "serve:\n  a.pay: {from: pay, mode: overwrite}\n",
        encoding="utf-8",
    )
    with serving(
        tmp_path, "--url", "http://127.0.0.1:{port}",
        ICEBREWER_ADMIN_PASSWORD=PASSWORD,
        ICEBREWER_CONNECTION_HR="postgresql://u:p@127.0.0.1:1/d",
    ) as server:
        keeper = signed_in(tmp_path, "keeper", ["connections.manage"])
        status, answer = server.post("/connections", {"action": "list"}, keeper)
        assert status == 200 and "secret_payroll" not in str(answer)
        (item,) = [x for x in answer["items"] if x["name"] == "hr"]
        assert item["uses"] == {"jobCount": 0, "fileCount": 1}


def test_an_api_whose_key_cannot_be_read_fails_and_is_not_merely_unchecked(tmp_path, monkeypatch):
    (tmp_path / ".icebrewer").mkdir()
    (tmp_path / ".icebrewer/connections.json").write_text(
        json.dumps({"items": {"shop": {"name": "shop", "kind": "api", "key": "k1"}}, "catalog": "local"}),
        encoding="utf-8",
    )

    def locked(*args):
        raise secret_store.Unavailable

    monkeypatch.setattr(secret_store, "access", locked)
    with pytest.raises(ValueError):
        connections.handle(tmp_path, {"action": "test", "name": "shop"})
    monkeypatch.setenv("ICEBREWER_CONNECTION_EMPTY", "")
    with pytest.raises(ValueError):
        connections.handle(tmp_path, {"action": "test", "name": "empty", "origin": "env"})


@pytest.mark.parametrize(
    "address",
    ["mariadb://u:p@localhost/shop", "postgresql+psycopg2://u:p@localhost/shop",
     "postgre://u:p@localhost/shop"],
)
def test_an_unsupported_database_address_says_which_are(tmp_path, monkeypatch, address):
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP_DB", address)
    assert database.connections() == ["shop_db"]
    (tmp_path / ".icebrewer").mkdir()
    done = icebrewer(tmp_path, "connections", "test", "shop_db")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "postgresql://, postgres:// or mysql://" in done.stderr + done.stdout


@pytest.mark.parametrize("table", ["public.주문", "sales data.order-items", "public.a$b", "ventas.año"])
def test_names_of_any_language_are_read_quoted(table):
    step = {"connection": "shop", "table": table}
    database.validate(step)
    assert database.statement(step, "postgres") == 'SELECT * FROM "' + table.replace(".", '"."') + '"'
    doc = f'collect:\n  a: {{connection: shop, table: "{table}", incremental: "수정 시각"}}\n'
    graph = pipeline.compile_graph(pipeline.parse(doc + "serve:\n  q.a: {from: a, mode: append}\n"))
    assert graph["steps"]["a"]["table"] == table


@pytest.mark.parametrize("table", ['a"b', "a;b", "a`b", "a.b.c", " a", "a%s", ""])
def test_marks_of_sql_are_still_no_name(table):
    with pytest.raises(database.SourceError):
        database.validate({"connection": "shop", "table": table})


@pytest.mark.parametrize("driver", ["pg8000.native.Connection", "pymysql.connect"])
def test_stop_is_answered_while_the_login_is_not(tmp_path, monkeypatch, driver):
    release = threading.Event()

    def silent(**options):
        release.wait(20)
        raise OSError("gone")

    monkeypatch.setattr(driver, silent)
    scheme = "postgresql" if "pg8000" in driver else "mysql"
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP_DB", f"{scheme}://u:p@localhost/shop")
    answers = []
    for body in ({"op": "list"}, {"op": "table", "table": "public.a"}):
        asked = threading.Thread(
            target=lambda: answers.append(
                db_tables.request(tmp_path, {**body, "id": "x", "connection": "shop_db"})
            )
        )
        asked.start()
        time.sleep(0.3)
        db_tables.request(tmp_path, {"op": "stop", "id": "x"})
        asked.join(3)
        assert not asked.is_alive()
    release.set()
    assert answers == [{"stopped": True}] * 2


def test_names_given_to_new_code_steps_are_never_another_jobs(tmp_path):
    def name(job, step="collect", taken=()):
        return python_assist.new_name(tmp_path, tmp_path, job, step, taken)

    assert name("stock-api.yaml") == "code/stock_api_collect.py"
    # Another job whose name differs in punctuation, case or ending alone.
    assert name("stock_api.yaml") == "code/stock_api_collect_2.py"
    assert name("Stock_API.yml") == "code/Stock_API_collect_3.py"
    # Asked again, the job keeps its name while nothing is written there.
    assert name("stock-api.yaml") == "code/stock_api_collect.py"
    (tmp_path / "code").mkdir()
    (tmp_path / "code/stock_api_collect.py").write_text("")
    assert name("stock-api.yaml") == "code/stock_api_collect_4.py"


def test_the_question_before_a_removal_counts_jobs_for_who_may_not_see_them(tmp_path, monkeypatch):
    (tmp_path / ".icebrewer").mkdir()
    (tmp_path / ".icebrewer/jobs.db").touch()
    item = dict(name="hr", kind="postgres", host="h", port=5432, user="u", database="d", tls=False)
    (tmp_path / ".icebrewer/connections.json").write_text(
        json.dumps({"catalog": "local", "items": {"hr": item}})
    )
    job = "collect:\n  pay: {connection: hr, table: public.pay}\n"
    monkeypatch.setattr(jobs, "definitions", lambda db: {"secret_payroll": {"version": job}})

    class Keeper:
        name, admin, permissions = "keeper", False, frozenset(["connections.manage"])
        must_change = False

    with access.acting(Keeper()):
        asked = connections.handle(tmp_path, {"action": "remove", "name": "hr"})
        assert asked == {"confirm": 1}
        connections.handle(tmp_path, {"action": "remove", "name": "hr", "confirm": 1})
        assert connections.handle(tmp_path, {"action": "list"})["items"] == []
