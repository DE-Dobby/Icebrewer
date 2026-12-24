import json
import re
import shutil
from pathlib import Path
import sys

import pytest

from icebrewer import cli, i18n, jobs


def copy_orders(root):
    """The two-column order example that these messages are written against."""
    for name in ("orders.csv", "orders.yaml"):
        shutil.copy(Path(__file__).parents[1] / "examples" / name, root / name)


@pytest.fixture
def invoke(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ICEBREWER_LANG", raising=False)

    def run(*args, failed=False):
        monkeypatch.setattr(sys, "argv", ["icebrewer", *args])
        if failed:
            with pytest.raises(SystemExit) as exc:
                cli.main()
            assert exc.value.code == 1
        else:
            cli.main()
        result = capsys.readouterr()
        return result.out + result.err

    return run


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_no_run_for_blank(tmp_path, invoke, lang):
    (tmp_path / "blank.yaml").write_text("collect: {orders: {path: ''}}")
    command = ("run", "blank.yaml", "--lang", lang)
    text = invoke(*command, failed=True)
    assert "orders" in text and "path" in text and "RSS" not in text
    assert ("Enter" if lang == "en" else "입력") in text
    report = json.loads(invoke(*command, "--json", failed=True))
    assert set(report) == {"steps", "error", "run_id", "memory"}
    assert not jobs.logs(tmp_path, "blank")


@pytest.mark.parametrize("mode", ["upsert", "overwrite", "append"])
def test_type_error(tmp_path, invoke, mode):
    copy_orders(tmp_path)
    path = tmp_path / "orders.yaml"
    if mode != "upsert":
        path.write_text(
            path.read_text().replace("mode: upsert\n    key: id", f"mode: {mode}")
        )
    # The unit follows the size of this whole test process.
    assert re.search(r"process RSS [\d.]+ [MG]B", invoke("run", "orders.yaml"))
    (tmp_path / "orders.csv").write_text("id,amount\n1,10.25\n2,0\n3,25\n")
    for action, lang in [("run", "en"), ("verify", "ko")]:
        text = invoke(action, "orders.yaml", "--lang", lang, failed=True)
        assert "amount" in text and "long" in text and "10.25" in text
        assert "Column id" not in text and "❌" not in text and "SQL" in text
        assert ("new table" if lang == "en" else "새 테이블") in text
    report = json.loads(invoke("run", "orders.yaml", "--json", failed=True))
    assert isinstance(report["memory"]["peak_bytes"], int)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_columns(tmp_path, invoke, lang):
    (tmp_path / "items.csv").write_text("code,units\n1,10\n")
    path = tmp_path / "items.yaml"
    for body in (
        "transform: {f: {from: a, filter: amount > 0}}",
        "transform: {j: {join: [a, b], by: amount}}",
        "serve: {sales.items: {from: a, mode: upsert, key: amount}}",
    ):
        path.write_text("collect: {a: items.csv, b: items.csv}\n" + body)
        text = invoke("run", path.name, "--lang", lang, failed=True)
        assert all(k in text for k in ("code", "units", "amount"))
        assert ("vailable" if lang == "en" else "열") in text
    copy_orders(tmp_path)
    invoke("run", "orders.yaml")
    (tmp_path / "orders.csv").write_text("id,amount,extra\n1,10,a\n3,25,b\n")
    text = invoke("run", "orders.yaml", "--lang", lang, failed=True)
    assert "extra" in text and "SQL" in text
    assert ("new table" if lang == "en" else "새 테이블") in text


def test_decimal_size():
    assert i18n.size_text(168800000) == "168.8 MB"


@pytest.mark.parametrize(
    "lang, expected",
    [
        ("ko", "ops.stock: qty 열이 허용 범위 검사를 통과하지 못했어요."),
        ("en", "ops.stock: Inclusive range failed: qty"),
    ],
)
def test_failed_rule_names_the_table_and_rule_without_the_yaml_path(lang, expected):
    message = "serve.ops.stock (line 10): range failed: qty"
    assert i18n.translate_error(message, lang) == expected


def test_korean_run_log_has_no_english_status_or_double_space(capsys):
    step = {
        "status": "done",
        "rows": 3,
        "checks": [{"rule": "min_rows", "columns": [], "ok": True}],
    }
    i18n.display({"steps": {"publish": step}}, "run", "ko")
    out = capsys.readouterr().out
    assert "publish 완료 3행" in out
    assert "최소 행 수 성공" in out
