"""A run by ID says when it reads an older definition than the file holds."""

import pytest

from icebrewer import cli, i18n, jobs

PARENT = "collect:\n  a: a.csv\nserve:\n  t.a: {from: a, mode: overwrite}\n"
CHILD = "after: [parent]\n" + PARENT.replace("t.a", "t.b")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_one_line_when_the_file_is_newer(tmp_path, monkeypatch, capsys, lang):
    (tmp_path / "a.csv").write_text("id\n1\n")
    for name, text in (("parent", PARENT), ("child", CHILD)):
        (tmp_path / f"{name}.yaml").write_text(text)
        jobs.apply(tmp_path, tmp_path / f"{name}.yaml")

    def said(*more):
        argv = ["icebrewer", "--lang", lang, "--root", str(tmp_path), "run", "parent"]
        monkeypatch.setattr("sys.argv", argv + list(more))
        cli.main()
        return capsys.readouterr().err

    def words(names):
        t = i18n.strings(lang)
        return f"{t['warning']}: {t['runsApplied'].format(jobs=names)}\n"

    assert said() == ""
    (tmp_path / "child.yaml").write_text(CHILD + "# newer\n")
    assert said() == words("child")
    assert said("--only") == ""
    (tmp_path / "parent.yaml").write_text(PARENT + "# newer\n")
    assert said() == words("parent, child")
