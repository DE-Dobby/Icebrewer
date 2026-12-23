import json
import locale
import re
import sys
from pathlib import Path

import pytest

from icebrewer import cli, i18n


def test_languages():
    en, ko = map(i18n.strings, ["en", "ko"])
    assert en.keys() == ko.keys()

    def placeholders(s):
        return sorted(re.findall(r"\{\w+\}|\$\d", s))

    for key in en:
        assert placeholders(en[key]) == placeholders(ko[key]), key
    for html in Path(i18n.__file__).parent.glob("*.html"):
        text = html.read_text()
        assert not re.search("[가-힣]", text)
        assert (
            not set(re.findall(r"@@(\w+)@@", text)) - en.keys() - {"lang", "nextLang", "otherNames"}
        )
        assert not re.search(r">[a-zA-Z][a-zA-Z ]+<", text.replace("Icebrewer", ""))


def test_choice(monkeypatch):
    monkeypatch.setattr(locale, "getlocale", lambda: ("ko_KR", "UTF-8"))
    monkeypatch.delenv("ICEBREWER_LANG", raising=False)
    assert i18n.language() == "en"
    monkeypatch.setenv("ICEBREWER_LANG", "ko")
    assert i18n.language() == "ko"
    assert i18n.language("en") == "en"
    monkeypatch.setenv("ICEBREWER_LANG", "en")
    assert i18n.language() == "en"
    assert i18n.language("ko") == "ko"


@pytest.mark.parametrize(
    "args", [["list"], ["verify", "examples/orders.yaml"], ["run", "unknown"]]
)
def test_machine_output(args, tmp_path, monkeypatch, capsys):
    out = []
    for lang in ("ko", "en"):
        monkeypatch.setattr(
            sys,
            "argv",
            ["icebrewer", "--root", str(tmp_path), *args, "--lang", lang, "--json"],
        )
        if "unknown" in args:
            with pytest.raises(SystemExit):
                cli.main()
        else:
            cli.main()
        out.append(json.loads(capsys.readouterr().out))
    assert out[0] == out[1]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_verify_tables(lang, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "icebrewer",
            "verify",
            "examples/daily.yaml",
            "--root",
            str(tmp_path),
            "--lang",
            lang,
        ],
    )
    cli.main()
    report = capsys.readouterr().out
    assert "publish" not in report and "verify" not in report
    assert "sales.daily_orders" in report and "sales.by_grade" in report
    assert "{'" not in report and "──" in report and "int64" in report
    assert i18n.strings(lang)["afterLoad"] in report


def test_width():
    lines = []
    i18n.aligned(lines.append, ["id", "value"], [["이름", 23], ["a", 5]])
    assert lines[0] == "id    value"
    assert lines[2] == "이름  23"


@pytest.mark.parametrize(
    "text,en,ko",
    [
        ("collect:\n\ta: a.csv", "Use spaces", "공백"),
        ("collect:\n  a: a.csv\n serve:", "line 3", "3번째 줄"),
        ("collect:\n  a: true", "quote", "따옴표"),
    ],
)
def test_first_yaml_error(text, en, ko):
    from icebrewer import pipeline

    with pytest.raises(ValueError) as failure:
        pipeline.compile_graph(pipeline.parse(text))
    for lang, hint in (("en", en), ("ko", ko)):
        assert hint in i18n.translate_error(str(failure.value), lang)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_first_run_errors(lang):
    error = "serve.demo.out (line 4): publish_2: Duplicate key: incoming [{'id': 1}]"
    result = i18n.translate_error(error, lang)
    assert "ORDER BY" in result and "publish" not in result and "demo.out" in result
    error = (
        'transform.t (line 5): t: SQL error: ParserError("SELEC at Line: 1, Column: 1")'
    )
    result = i18n.translate_error(error, lang)
    assert "ParserError" not in result and "SQL" in result and result.startswith("t: ")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_editor_connection_hint(lang):
    message = i18n.translate_error("serve.store.inventory: connect one input", lang)
    assert "store.inventory" in message and "+" in message


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_case_sensitive_column_hint(lang):
    field = 'Schema error: No field named itemid. Did you mean \'a."ItemID"\'?\nColumn names are case sensitive.\nValid fields are a."ItemID".'
    result = i18n.translate_error(field, lang)
    assert '"ItemID"' in result and "Did you mean" not in result


@pytest.mark.parametrize(
    "env,flags,expected",
    [
        ("", [], "en"),
        ("ko", [], "ko"),
        ("ko", ["--lang", "en"], "en"),
        ("en", ["--lang", "ko"], "ko"),
    ],
)
def test_init_language(tmp_path, monkeypatch, capsys, env, flags, expected):
    monkeypatch.setattr(locale, "getlocale", lambda: ("ko_KR", "UTF-8"))
    monkeypatch.setenv("ICEBREWER_LANG", env)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["icebrewer", "init", "project", *flags])
    cli.main()
    assert capsys.readouterr().out.strip() == i18n.strings(expected)[
        "initDoneIn"
    ].format(directory="project")
    assert (
        (tmp_path / "project/orders.yaml").read_text().startswith("name: Order import")
    )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_minimum_and_string_display(tmp_path, monkeypatch, capsys, lang):
    (tmp_path / "items.csv").write_text("id,item\n1,pen\n")
    path = tmp_path / "items.yaml"
    path.write_text(
        "collect: {items: items.csv}\n"
        "serve:\n  shop.items: {from: items, mode: overwrite, check: {min_rows: 2}}\n"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["icebrewer", "verify", str(path), "--lang", lang])
    with pytest.raises(SystemExit):
        cli.main()
    text = capsys.readouterr().out
    assert i18n.strings(lang)["minimum"] in text
    assert i18n.strings(lang)["newFailures"] not in text
    assert "string" in text and "large_string" not in text


def test_display_types_preserves_raw_schema():
    from icebrewer.comparison_view import display_types

    source = {
        "schema": {"item": "large_string"},
        "differences": {"item": {"incoming": "string", "target": "large_string"}},
        "comparison": {
            "schema": {"item": {"before": "large_string", "after": "string"}}
        },
        "edit": {"schema": {"id": {"before": "int32", "after": "int64"}}},
    }
    result = display_types(source)
    assert result["schema"]["item"] == "string"
    assert result["differences"] == result["comparison"]["schema"] == {}
    assert result["edit"] == source["edit"]
    assert source["schema"]["item"] == "large_string"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_relative_run_target_under_root(tmp_path, monkeypatch, capsys, lang):
    monkeypatch.chdir(tmp_path)
    args = ["icebrewer", "--lang", lang, "--root", "sub"]
    monkeypatch.setattr(sys, "argv", [*args, "init"])
    cli.main()
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", [*args, "run", "orders.yaml"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    assert (
        i18n.strings(lang)["targetUnderRoot"].format(
            target="orders.yaml", path=tmp_path / "sub/orders.yaml"
        )
        in capsys.readouterr().err
    )
    assert not (tmp_path / "sub/.icebrewer/jobs.db").exists()
    monkeypatch.setattr(sys, "argv", [*args, "run", "sub/orders.yaml"])
    cli.main()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_join_warning_counts_and_keys(lang, capsys):
    t = i18n.strings(lang)
    account = dict(
        dropped=1,
        added_left=2,
        added_right=3,
        warnings=[
            dict(kind="dropped", keys=[98765]),
            dict(kind="multiplied", keys=[12345]),
        ],
    )
    i18n.display({"steps": {"joined": {"account": account}}}, "run", lang)
    output = capsys.readouterr().out
    assert f"⚠ {t['dropped']} · 1 · {t['exampleKeys']} · 98765" in output
    assert (
        f"{t['added_left']} 2 · {t['added_right']} 3 · {t['exampleKeys']} · 12345"
        in output
    )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_verify_leads_with_failure_without_comparison(
    tmp_path, monkeypatch, capsys, lang
):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "orders.yaml"
    path.write_text(
        "collect: {a: orders.csv}\nserve:\n  qa.out: {from: a, mode: upsert, key: id}\n"
    )
    source = tmp_path / "orders.csv"
    source.write_text("id,amount\n1,10\n")
    monkeypatch.setattr(sys, "argv", ["icebrewer", "run", str(path), "--lang", lang])
    cli.main()
    capsys.readouterr()
    source.write_text("id,amount\n1,wrong\n")
    monkeypatch.setattr(sys, "argv", ["icebrewer", "verify", str(path), "--lang", lang])
    with pytest.raises(SystemExit):
        cli.main()
    text = capsys.readouterr().out
    first = text.splitlines()[0]
    assert "qa.out" in first and "amount" in first
    assert i18n.strings(lang)["diffChanged"] not in text
