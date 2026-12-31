import ast
import json
import locale
import re
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from icebrewer import cli, i18n, pipeline, server, step_keys, storage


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
    # The sentences of a React page come from the server, never from its build.
    for built in Path(i18n.__file__).parent.glob("web/*.[cj]s*"):
        assert not re.search("[가-힣]", built.read_text(encoding="utf-8")), built.name


def test_no_word_is_asked_for_which_is_gone():
    # The pages in web/src are held to this by their types (npm run check).
    # The Korean keys are the same, above. The server adds three of its own to a page.
    keys = i18n.strings("en").keys() | {"lang", "nextLang", "otherNames"}

    def texts(node):
        return isinstance(node, ast.Call) and "strings" in (
            getattr(node.func, "attr", None),
            getattr(node.func, "id", None),
        )

    functions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)

    def check(scope, inherited, file):
        # A name stands for the texts in the function which gives it them, and in
        # those inside which do not use the name for something else.
        own, inner, todo = [], [], list(ast.iter_child_nodes(scope))
        while todo:
            node = todo.pop()
            if isinstance(node, functions):
                inner.append(node)
            else:
                own.append(node)
                todo.extend(ast.iter_child_nodes(node))
        bound = {n.id for n in own if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        bound |= {n.arg for n in ast.walk(getattr(scope, "args", scope)) if isinstance(n, ast.arg)}
        named = (inherited - bound) | {
            target.id
            for node in own
            if isinstance(node, ast.Assign) and texts(node.value)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        for node in own:
            if (
                isinstance(node, ast.Subscript)
                and isinstance(node.ctx, ast.Load)
                and isinstance(node.slice, ast.Constant)
                and (texts(node.value) or getattr(node.value, "id", None) in named)
            ):
                assert node.slice.value in keys, f"{file}:{node.lineno}"
        for node in inner:
            check(node, named, file)

    for path in Path(i18n.__file__).parent.glob("*.py"):
        check(ast.parse(path.read_text(encoding="utf-8")), set(), path.name)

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
    (tmp_path / ".icebrewer").mkdir()  # A project, so that list reads it.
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
    name = i18n.strings(expected)["exJob"]
    job = tmp_path / "project/shop_sales.yaml"
    assert job.read_text(encoding="utf-8").startswith(f"name: {name}\n")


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
    monkeypatch.setattr(sys, "argv", [*args, "run", "shop_sales.yaml"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    assert (
        i18n.strings(lang)["targetUnderRoot"].format(
            target="shop_sales.yaml", path=tmp_path / "sub/shop_sales.yaml"
        )
        in capsys.readouterr().err
    )
    assert not (tmp_path / "sub/.icebrewer/jobs.db").exists()
    monkeypatch.setattr(sys, "argv", [*args, "run", "sub/shop_sales.yaml"])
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


# Where the package puts a sentence for the user without raising it at once.
_SENTENCE_NAMES = {"error", "warning", "draft_warning", "message", "problem"}
_SENTENCE_LISTS = {"differences", "errors"}
_SENTENCE_RETURNS = {
    ("drafts", "reason"),
    ("jobs", "history_error"),
    ("jobs", "safe_error"),
}


def _written_sentences():
    """The sentences written in the product, with "7" in place of each value."""
    trees = {
        path.stem: ast.parse(path.read_text())
        for path in sorted(Path(i18n.__file__).parent.glob("*.py"))
        if path.stem != "i18n"
    }
    named, constants = {}, {}
    for module, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.For) and isinstance(node.target, ast.Name):
                if isinstance(node.iter, ast.Tuple):
                    named.setdefault((module, node.target.id), []).extend(
                        node.iter.elts
                    )
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                named.setdefault((module, name), []).append(node.value)
                if name.isupper():
                    constants[name] = node.value

    def texts(module, node, seen=()):
        if isinstance(node, ast.Constant):
            return [node.value] if isinstance(node.value, str) else []
        if isinstance(node, ast.IfExp):
            return texts(module, node.body, seen) + texts(module, node.orelse, seen)
        if isinstance(node, ast.BoolOp):
            return [t for v in node.values for t in texts(module, v, seen)]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return [
                a + b
                for a in texts(module, node.left, seen) or ["7"]
                for b in texts(module, node.right, seen) or ["7"]
            ]
        if isinstance(node, ast.JoinedStr):
            out = [""]
            for part in node.values:
                if isinstance(part, ast.Constant):
                    values = [part.value]
                else:
                    value = part.value
                    name = getattr(value, "attr", getattr(value, "id", ""))
                    called = getattr(value, "func", None)
                    called = getattr(called, "attr", getattr(called, "id", ""))
                    if name.isupper() and name in constants:
                        values = texts(module, constants[name])
                    elif name == "side":
                        values = ["incoming", "existing"]
                    elif name in ("problem", "source"):
                        values = texts(module, value, seen) or ["7"]
                    else:
                        values = ["available 7" if called == "available" else "7"]
                out = [a + b for a in out for b in values]
            return out
        if isinstance(node, (ast.Name, ast.Attribute)):
            name = getattr(node, "id", getattr(node, "attr", ""))
            if (module, name) in seen:
                return []
            values = named.get((module, name)) or (
                [constants[name]] if name in constants else []
            )
            return [
                t for v in values for t in texts(module, v, (*seen, (module, name)))
            ]
        return []

    def written(module, node):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name == "require":
                yield from node.args[1:2]
            elif name.endswith(
                ("Error", "Exception", "Unconvertible", "Exit", "__init__")
            ):
                yield from node.args[:1]
            elif name == "append":
                owner = node.func.value
                owner = getattr(owner, "slice", owner)
                owner = getattr(owner, "value", getattr(owner, "id", None))
                if owner in _SENTENCE_LISTS:
                    yield from node.args
            yield from (k.value for k in node.keywords if k.arg in ("reason", "error"))
        elif isinstance(node, ast.Assign):
            target = node.targets[0]
            key = getattr(target, "slice", target)
            key = getattr(key, "value", getattr(key, "id", None))
            if key in _SENTENCE_NAMES:
                yield node.value
        elif isinstance(node, ast.FunctionDef):
            if (module, node.name) in _SENTENCE_RETURNS:
                for inner in ast.walk(node):
                    # What is put together there repeats a sentence raised elsewhere.
                    if isinstance(inner, ast.Return) and not isinstance(
                        inner.value, (ast.BinOp, type(None))
                    ):
                        yield inner.value

    for module, tree in trees.items():
        for node in ast.walk(tree):
            for expression in written(module, node):
                for text in texts(module, expression):
                    # A code such as "not_kept" or a key has no space in it.
                    if " " in text.strip() and re.search("[A-Za-z]{3}", text):
                        yield f"{module}.py:{node.lineno}", text


# Words which a Korean sentence keeps: names of things the user types.
_KEPT_ENGLISH = (
    "icebrewer reembed",
    "--new-tables from-start",
    "--new-tables from-now",
    "SQL CAST",
    "Asia/Seoul",
    "REST",
    "AS DECIMAL",
    "AS DOUBLE",
    "AS DATE",
    "AND $run_date",
    "INTERVAL",
    "SELECT",
    "run_date: {days_ago: 1}",
    "--memory auto",
    "icebrewer python on",
    "icebrewer connections add",
    "CSV UTF-8",  # As Excel names the format.
)


def _left_in_english(sentence, out):
    """Two English words of the sentence, side by side, or no Korean at all."""
    for kept in _KEPT_ENGLISH:
        out = out.replace(kept, "·")
    pairs = re.findall(r"(?=\b([A-Za-z]{2,} [A-Za-z]{2,}))", out)
    return any(pair in sentence for pair in pairs) or not re.search("[가-힣]", out)


def test_every_sentence_written_in_the_product_comes_out_in_korean():
    ko = i18n.strings("ko")
    general = [ko["badData"], ko["badSQL"], ko["badFile"] + " ·"]
    checked, wrong = 0, []
    for where, sentence in _written_sentences():
        checked += 1
        out = i18n.translate_error(sentence, "ko")
        if any(line in out for line in general) or _left_in_english(sentence, out):
            wrong.append(f"{where} {sentence!r} -> {out}")
    assert checked > 350
    assert not wrong, "\n".join(sorted(set(wrong)))


# Raised in a way the reading above does not follow.
_RAISED_ANOTHER_WAY = {
    # reasons.say hands the key on.
    "whyCheck", "whyColumns", "whyNewColumns", "whyMissingColumns", "whyConvert", "whyDenied", "whyDiskFull", "whyDuplicate",
    "newRenamedKept", "newAlikeKept", "newTextKept", "newPartitionKept",
    "whyCsvType", "whyMixed", "whySql", "whySqlReason", "whySqlSyntax", "whyTable", "whyType",
    "dbInstall",  # "icebrewer[...]" stands where the package name goes.
    "draftNoAccessDetail",  # The system adds its words to the sentence.
    "fileChanged",  # The default of state.Changed.
    "headerNone",  # The number of lines is a constant in the sentence.
    "requestJson",  # The server hands it to a helper of its own.
    "storeDamaged",  # StoreError gets the key chosen by what SQLite said.
    "storeUnavailable",
    "partsMissing",  # chosen.Missing carries the names for the screen.
    "partsEmpty",
    "partsFile",
    # Said beside a Python step's result, not raised.
    "pyNoteEmpty", "pyNoteWhole", "pyNoteDecimal", "pyNoteExact", "pyNoteTime",
    "pyNoteZone", "pyNoteType", "pyNoteNan", "pyTrusted",
}


def test_only_raised_sentences_are_compared_with_a_message():
    """A label among the sentences would be taken for a part of one."""
    # Without the step or table which some name in front.
    written = [
        re.sub(r"^[\w.]*7: ", "", sentence) for _, sentence in _written_sentences()
    ]
    # Some are raised by the key of their text.
    source = "".join(
        path.read_text() for path in Path(i18n.__file__).parent.glob("*.py")
    )
    named = set(
        re.findall(
            r'''(?:strings\("en"\)\[|translations\("en"\)\[|message\(\s*|Changed\(|StoreError\(\s*)"(\w+)"''',
            source,
        )
    )
    wrong = []
    for key, value in i18n.raised("en").items():
        if key.startswith(("conn", "notify", "catalog")) or key in named | _RAISED_ANOTHER_WAY:
            continue
        parts = re.split(r"(\{\w+\})", value)
        pattern = "".join(
            "(.+?)" if p.startswith("{") else re.escape(p) for p in parts
        )
        # A value which holds words means that the text is another sentence.
        if not any(
            (found := re.fullmatch(pattern, sentence))
            and not any(
                re.search("[a-z]{2}", v.replace("available 7", ""))
                for v in found.groups()
            )
            for sentence in written
        ):
            wrong.append(f"{key}: {value}")
    assert not wrong, "\n".join(wrong)


@pytest.mark.parametrize(
    "message,korean",
    [
        ("main history changed", "historyMoved"),
        ("Unknown column x in keep, available a, b", "keepUnknown"),
    ],
)
def test_a_label_is_never_taken_for_a_sentence(message, korean):
    out = i18n.translate_error(message, "ko")
    assert "개 바꿈" not in out and "x in keep 열" not in out, out
    if korean:
        expected = i18n.strings("ko")[korean].split("{")[0]
        assert expected in out, out


@pytest.mark.parametrize(
    "document,korean",
    [
        (
            "collect:\n  a: a.csv\nserve:\n  s.t:\n    from: a\n    mode: other\n",
            "badMode",
        ),
        (
            "collect:\n  a: a.csv\ntransform:\n  x:\n    union: [a]\n",
            "unionCount",
        ),
    ],
)
def test_pipeline_errors_in_korean(document, korean):
    """Sentences as the product writes them, so that a changed one is noticed."""
    with pytest.raises(ValueError) as caught:
        pipeline.compile_graph(pipeline.parse(document))
    out = i18n.translate_error(str(caught.value), "ko")
    expected = i18n.strings("ko")[korean].replace("{mode}", "other")
    assert expected.replace("{modes}", storage.mode_list) in out, out
    assert not re.search(r"[A-Za-z]{2,} [A-Za-z]{2,}", out), out
    if korean == "badMode":
        assert "replace_from" in out


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_command_line_takes_its_wording_from_the_text_files(
    lang, tmp_path, monkeypatch, capsys
):
    words = i18n.strings(lang)
    reasons = dict(a="removed", b="changed")
    i18n.display({"skipped_downstream": reasons}, "run", lang)
    out = capsys.readouterr().out
    assert words["skippedRemoved"].format(job="a") in out
    assert words["skippedParents"].format(job="b") in out

    def refused(*args, **kwargs):
        raise ValueError("source_changed")

    monkeypatch.setattr(cli.jobs, "run", refused)
    argv = ["icebrewer", "--root", str(tmp_path), "run", "daily", "--lang", lang]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        cli.main()
    assert capsys.readouterr().err.strip() == words["resumeSource"]


def test_reasons_of_draft_recovery_are_translated():
    reason = "A damaged draft was left in place."
    words = i18n.strings("ko")["draftDamagedLeft"]
    result = dict(error="draft_unavailable", reason=reason)
    server.localize_drafts(result, "ko")
    assert result == dict(error="draft_unavailable", reason=words)
    result = dict(draft=None, ignored=reason, draft_ignored=[reason])
    server.localize_drafts(result, "ko")
    assert result == dict(draft=None, ignored=words, draft_ignored=[words])


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize(
    "reason,key",
    [
        ("not_kept", "resumeSize"),
        ("expired", "resumeExpired"),
        ("kept_data_missing", "resumeMissing"),
        ("upstream_changed", "resumeUpstream"),
        ("newer_run", "resumeNewer"),
    ],
)
def test_the_failure_report_says_why_a_run_cannot_be_resumed(
    reason, key, lang, tmp_path, monkeypatch, capsys
):
    def failed(*args, **kwargs):
        exc = ValueError(reason)
        exc.run_id, exc.steps, exc.loaded, exc.locations = "r1", {}, [], {}
        exc.status, exc.total = "failed", 0
        exc.appended, exc.needs_reconciliation, exc.memory = [], [], None
        exc.resume, exc.resume_target = dict(available=False, reason=reason), None
        raise exc

    monkeypatch.setattr(cli.jobs, "run", failed)
    argv = ["icebrewer", "--root", str(tmp_path), "run", "daily", "--lang", lang]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        cli.main()
    err = capsys.readouterr().err
    words = i18n.strings(lang)
    assert words["cannotResume"] + " " + words[key] in err
    # Neither there nor in the last line, which repeats the error itself.
    # "expired" is also a word of the English sentence.
    assert not re.search(rf"(^|: ){reason}$", err, re.M)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_command_line_says_no_new_files_as_the_editor_does(lang, capsys):
    step = dict(status="skipped", outcome="no_new_files", rows=None)
    i18n.display(dict(steps=dict(a=step)), "run", lang)
    out = capsys.readouterr().out
    words = i18n.strings(lang)
    assert words["noNewFiles"] in out
    assert words["skipped"] not in out


@pytest.mark.parametrize("value", ["0.0000000100", "100", "-1234567.50"])
def test_a_decimal_is_written_out_in_the_tables_of_the_command_line(value):
    number = Decimal(value if value != "100" else "1E+2")
    assert i18n.cell(number) == value
    assert i18n.cell([number]) == f'["{value}"]'
    assert "E" not in i18n.number(number)


def test_a_decimal_is_written_out_in_the_rows_the_editor_gets():
    rows = [dict(v=Decimal("1.00E-8"), deep=[Decimal("1E+2")])]
    assert server.browser_result(dict(preview=rows)) == dict(
        preview=[dict(v="0.0000000100", deep=["100"])]
    )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_counts_of_a_run_say_what_they_count(capsys, lang):
    t = i18n.strings(lang)
    step = dict(raw="raw.o", raw_status="rawUsed", raw_rows=0, rows=3, committed=3)
    i18n.display(dict(steps={"o": step}), "run", lang)
    out = capsys.readouterr().out.splitlines()
    assert f"{t['rawUsed']} raw.o" in out
    assert f"{t['committed']}: 3{t['rows']}" in out


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_blocked_step_is_said_in_words(capsys, lang):
    step = dict(status="blocked", table="s.t", duration=0)
    i18n.display(
        dict(steps={"p": step}, locations={"p": "serve.s.t (line 4)"}), "run", lang
    )
    out = capsys.readouterr().out
    assert i18n.strings(lang)["blockedStep"] in out
    assert "blocked —" not in out


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_refused_table_name_says_what_is_allowed(lang):
    with pytest.raises(ValueError) as refused:
        storage.name("판매.주문")
    assert "A-Z, a-z" in str(refused.value)
    said = i18n.translate_error(str(refused.value), lang)
    assert said.count("A-Z, a-z") == 1, said


def test_no_key_is_written_twice():
    # json keeps the last of two without a word, as after a merge of branches.
    def once(pairs):
        keys = [key for key, _ in pairs]
        assert len(keys) == len(set(keys)), sorted(
            {key for key in keys if keys.count(key) > 1}
        )
        return dict(pairs)

    for path in Path(i18n.__file__).parent.glob("*.json"):
        json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=once)


@pytest.mark.parametrize("cmd", ["list", "logs"])
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_partly_loaded_run_is_said_in_words(capsys, lang, cmd):
    run = dict(run_id="r", status="partial", started=None, duration=0, steps={})
    row = run if cmd == "logs" else dict(id="j", name="j", next=[], last=run, changed=False)
    i18n.display([row], cmd, lang)
    out = capsys.readouterr().out
    assert i18n.strings(lang)["partialRun"] in out and "partial\t" not in out


def test_a_list_for_group_by_says_how_to_write_it():
    english = 'Write group_by as text such as "name, d", or as a mapping of names to expressions'
    with pytest.raises(ValueError) as error:
        step_keys.parse_groups(["name", "d"], {})
    assert str(error.value) == english
    korean = i18n.translate_error(english, "ko")
    assert korean != english and 'group_by는 "name, d"처럼' in korean


def test_a_value_said_twice(monkeypatch):
    said = dict(i18n.raised("en"), twice="Install {name}. Then run {name} again")
    texts = {lang: dict(i18n.strings(lang)) for lang in ("en", "ko")}
    texts["ko"]["twice"] = "{name}을 설치하고 {name}을 다시 실행해요"
    monkeypatch.setattr(i18n, "raised", lambda lang: said)
    monkeypatch.setattr(i18n, "strings", texts.get)
    assert (
        i18n.translate_error("Install a. Then run a again", "ko")
        == "a을 설치하고 a을 다시 실행해요"
    )
    other = i18n.translate_error("Install a. Then run b again", "ko")
    assert "설치하고" not in other


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_each_refusal_of_a_mode_names_them_all(lang):
    said = [
        f"Add mode: one of {storage.mode_list}",
        f"Unknown mode other. Use one of {storage.mode_list}",
        f"Expected one of {storage.mode_list}",
    ]
    for message in said:
        out = i18n.translate_error(message, lang)
        assert storage.mode_list in out, out
        assert (out == message) is (lang == "en"), out
