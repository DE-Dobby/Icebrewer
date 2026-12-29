"""What the screens and the command line say after a failure, a refusal or a question."""

import pytest

from icebrewer import cli, i18n, python_assist, reasons
from icebrewer.formats import read_file
from icebrewer.i18n import translate_error

LANGS = ["en", "ko"]


@pytest.mark.parametrize("lang", LANGS)
def test_a_kept_reason_names_the_new_columns_and_no_value(lang):
    step = dict(type="load")
    t = i18n.strings(lang)
    for said, differ in (
        ("Source columns differ", dict(missing=[], new=["extra", "note"])),
        ("PyArrow table contains more columns: extra, note. Update the schema first", None),
    ):
        kept = reasons.reason(step, said, differ=differ)
        assert translate_error(kept, lang) == t["whyNewColumns"].format(new="extra, note")
    # A file which lost its header: its first row stands where the names would.
    differ = dict(missing=["id", "name"], new=["7", "Kim"])
    kept = reasons.reason(step, "Source columns differ", differ=differ)
    assert "Kim" not in kept and "7" not in kept
    assert translate_error(kept, lang) == t["whyColumns"].format(missing="id, name", new=2)


@pytest.mark.parametrize("lang", LANGS)
def test_a_changed_source_says_once_that_the_run_cannot_be_resumed(lang):
    t = i18n.strings(lang)
    assert cli.why("source_changed", lang) == t["resumeSource"]
    assert cli.why("newer_run", lang) == f"{t['cannotResume']} {t['resumeNewer']}"


@pytest.mark.parametrize("lang", LANGS)
def test_a_file_of_an_unread_kind_hears_that_documents_are_read(tmp_path, lang):
    (tmp_path / "x.xlsx").write_bytes(b"PK")
    with pytest.raises(ValueError) as refused:
        read_file(tmp_path / "x.xlsx")
    said = translate_error(str(refused.value), lang)
    assert said == i18n.strings(lang)["badFiles"]
    assert "PDF" in said and "PowerPoint" in said


def test_a_file_is_used_by_the_jobs_which_name_it(tmp_path):
    (tmp_path / "code").mkdir()
    for name in ("one", "two"):
        (tmp_path / f"code/{name}.py").write_text("def run(a):\n    return a\n")
        (tmp_path / f"{name}.yaml").write_text(
            "collect: {a: a.csv}\n"
            f"transform:\n  s: {{python: code/{name}.py, from: [a]}}\n"
            "serve:\n  qa.out: {from: s, mode: overwrite}\n"
        )
    found, problems = python_assist.files(tmp_path)
    assert not problems
    assert {f["path"]: f["jobs"] for f in found} == {
        "code/one.py": ["one.yaml"],
        "code/two.py": ["two.yaml"],
    }
