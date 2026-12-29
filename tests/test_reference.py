"""Validate the published command table and YAML vocabulary on every test run."""

import argparse
import re
from pathlib import Path

import pytest

from icebrewer import cli, formats, integrity, pipeline
from icebrewer.i18n import strings


def reference_rows():
    parser = cli.build_parser(strings("en"))
    commands = next(
        a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    )
    for name, command in commands.items():
        parts = [name]
        for a in command._actions:
            if a.dest in {"help", "lang", "root", "json"}:
                continue
            value = a.dest.upper()
            if a.choices:
                value = ",".join(a.choices)
                if len(a.choices) > 1:
                    value = "{" + value + "}"
            if a.option_strings:
                parts.append(
                    f"[{a.option_strings[0]}{(' ' + value) if a.nargs != 0 else ''}]"
                )
            else:
                parts.append(f"[{value}]" if a.nargs == "?" else value)
        yield f"| `{' '.join(parts)}` | {command.description.rstrip('.')}. |"


def test_reference():
    text = Path("docs/reference.md").read_text()
    assert [s for s in text.splitlines() if s.startswith("| `")] == list(
        reference_rows()
    )
    for label, options in (
        ("Sections", pipeline.SECTIONS),
        ("CSV options", formats.CSV_OPTIONS),
        ("Transforms", sorted(pipeline.KINDS)),
        ("Write modes", pipeline.MODES),
        ("Checks", integrity.RULES),
    ):
        assert (
            f"- {label} " + ", ".join(f"`{key}`" for key in options) + "."
            in text.splitlines()
        )
    examples = re.findall(r"```yaml\n(.*?)```", text, re.S)
    assert examples
    for example in examples:
        pipeline.compile_graph(pipeline.parse(example))


def test_readme_examples():
    commands = []
    for readme, page in (
        ("README.md", "docs/first-table.md"),
        ("README.ko.md", "docs/first-table.ko.md"),
    ):
        text = Path(page).read_text()
        snippets = re.findall(r"```yaml\n(.*?)```", text, re.S)
        assert len(snippets) == 2
        graph = pipeline.compile_graph(pipeline.parse("\n".join(snippets)))
        assert graph["steps"]["publish"]["mode"] == "upsert"
        commands.append(
            [re.findall(r"```sh\n(.*?)```", t, re.S) for t in (Path(readme).read_text(), text)]
        )
    assert commands[0] == commands[1]


def test_latest_revision_example(tmp_path):
    from icebrewer import jobs, storage

    examples = []
    for lang in ("en", "ko"):
        hint = strings(lang)["upsertBatch"]
        path, anchor = hint[hint.index("docs/") :].split("#")
        text = Path(path).read_text()
        heading = next(
            h
            for h in text.splitlines()
            if h.startswith("## ") and h[3:].lower().replace(" ", "-") == anchor
        )
        example = text.split(heading)[1].split("```yaml\n")[1].split("```")[0]
        examples.append(example)
        assert pipeline.parse(example)["transform"]["latest"]["sql"].strip() in hint
    assert examples[0] == examples[1]
    (tmp_path / "day1.csv").write_text("id,rev\n1,2\n2,1\n")
    (tmp_path / "day2.csv").write_text("id,rev\n1,1\n2,2\n")
    path = tmp_path / "batch.yaml"
    path.write_text(examples[0])
    jobs.run(tmp_path, path)
    table = storage.catalog(tmp_path).load_table("demo.latest")
    assert table.scan().to_arrow().sort_by("id").to_pylist() == [
        {"id": 1, "rev": 2},
        {"id": 2, "rev": 2},
    ]


def test_korean_help_has_no_english_sentences(capsys):
    parser = cli.build_parser(strings("ko"))
    for args in (["--help"], ["run", "-h"], ["lineage", "-h"]):
        with pytest.raises(SystemExit):
            parser.parse_args(args)
    text = capsys.readouterr().out
    for english in ("show program", "Resume the", "Maximum", "Example:"):
        assert english not in text


def test_bad_memory_limit_offers_no_resume(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "sys.argv", ["icebrewer", "run", "orders.yaml", "--memory", "abc"]
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 1
    err = capsys.readouterr().err
    assert "positive memory limit" in err
    assert "--resume" not in err
