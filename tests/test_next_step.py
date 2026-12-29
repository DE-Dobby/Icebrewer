"""Messages of common mistakes name the place and what to do."""

import pytest

from icebrewer import cli, database, i18n

SOURCE = "collect:\n  a: a.csv\n"
LOAD = "serve:\n  t.o: {from: %s, %s}\n"


def step(body):
    return SOURCE + f"transform:\n  s: {body}\n" + LOAD % ("s", "mode: overwrite")


def serve(body):
    return SOURCE + LOAD % ("a", body)


def sql(text):
    return step(f'{{from: a, sql: "{text}"}}')


CASES = {
    "key": (step("{from: a, filtr: id > 1}"), ["filtr", "line 4"]),
    "check": (serve("mode: overwrite, check: {uniq: id}"), ["uniq", "line 4"]),
    "mode": (serve("mode: apend"), ["apend", "replace_date", "line 4"]),
    "no mode": (SOURCE + "serve:\n  t.o: {from: a}\n", ["mode", "append", "line 4"]),
    "cast": (sql("SELECT CAST(name AS INT) x FROM a"), ["name", "'zed'", "TRY_CAST"]),
    "relation": (sql("SELECT * FROM orders"), ["orders", "FROM"]),
    "bracket": (sql("SELECT * FROM a WHERE (id > 1"), [")"]),
    "parent": ("after: [first]\n" + serve("mode: overwrite"), ["first", "pply"]),
}


def told(monkeypatch, capsys, root, *args):
    monkeypatch.setattr("sys.argv", ["icebrewer", "--root", str(root), *args])
    with pytest.raises(SystemExit):
        cli.main()
    return capsys.readouterr().err


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("case", CASES)
def test_a_job(tmp_path, monkeypatch, capsys, case, lang):
    text, words = CASES[case]
    (tmp_path / "a.csv").write_text("id,name\n1,zed\n")
    (tmp_path / "j.yaml").write_text(text)
    command = "apply" if case == "parent" else "run"
    said = told(
        monkeypatch, capsys, tmp_path, "--lang", lang, command, str(tmp_path / "j.yaml")
    ).splitlines()[-1]
    if lang == "ko":
        words = [w.replace("line 4", "4번째 줄") for w in words]
    assert all(word in said for word in words), said


def test_no_yaml_and_an_unknown_snapshot(tmp_path, monkeypatch, capsys):
    said = told(monkeypatch, capsys, tmp_path, "run", str(tmp_path / "none.yaml"))
    assert "Errno" not in said and "registered job" in said
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "j.yaml").write_text(serve("mode: overwrite"))
    monkeypatch.setattr(
        "sys.argv",
        ["icebrewer", "--root", str(tmp_path), "run", str(tmp_path / "j.yaml")],
    )
    cli.main()
    capsys.readouterr()
    said = told(monkeypatch, capsys, tmp_path, "rollback", "t.o", "123")
    assert "123" in said and "history t.o" in said


def test_stdin_of_a_connection(tmp_path, monkeypatch, capsys):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("postgresql://u@localhost/db\n"))
    said = told(
        monkeypatch, capsys, tmp_path, "connections", "add", "shop_db", "--stdin"
    )
    assert "two lines" in said


def test_a_database_table_is_named():
    said = database.failure("shop_db", "sql", "public.nope")
    assert "public.nope" in said
    assert database.localized_failure(said) == said
    assert "public.nope" in i18n.translate_error(said, "ko")
    assert "public" not in database.failure("shop_db", "sql")
