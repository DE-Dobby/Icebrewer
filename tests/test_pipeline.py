import sys

import pytest

from icebrewer import cli, server


@pytest.mark.parametrize(
    ("text", "key", "line"),
    [
        ("steps: {}\nsteps: {}\n", "steps", 2),
        ("steps:\n  orders: {}\n  'orders': {}\n", "orders", 3),
        ("steps:\n  load:\n    mode: append\n    mode: overwrite\n", "mode", 4),
    ],
)
def test_duplicate_yaml_key(tmp_path, monkeypatch, capsys, text, key, line):
    path = tmp_path / "orders.yaml"
    path.write_text(text)
    message = f"Duplicate YAML key '{key}' on line {line}"
    for command in ("verify", "run"):
        monkeypatch.setattr(
            sys, "argv", ["icebrewer", "--root", str(tmp_path), command, str(path)]
        )
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 1
        assert message in capsys.readouterr().err
    for action in ("open", "save", "run"):
        with pytest.raises(ValueError, match=message):
            server.request(
                path, action, {"steps": {}, **server.request(path, "revision", {})}
            )
    assert path.read_text() == text
    assert not (tmp_path / ".icebrewer" / "catalog.db").exists()


def test_round_trip_preserves_comments_and_format(tmp_path):
    path = tmp_path / "report.yaml"
    text = """# report
name: 매출

collect:
  yes:   yes.csv  # source

  no: no.csv

transform:
  on:
    join: [yes, no]
    by: off    # shared key

  off:
    from: on
    sql: |
      SELECT *
      FROM "on"

serve:
  db.output:
    from: off
    mode: append   # keep this
    check:
      min_rows: 2
"""
    path.write_text(text)
    for name in ("yes", "no"):
        (tmp_path / f"{name}.csv").write_text("off\n1\n")
    before = server.request(path, "open", {})
    before["steps"]["publish"].update(mode="overwrite", x=20, y=50)
    server.request(path, "save", before)
    assert path.read_text() == text.replace("append", "overwrite")
    assert server.request(path, "open", {})["steps"] == before["steps"]


@pytest.mark.parametrize("fields", ["from: a", "from: a, sql: abc, filter: abc"])
def test_kind(tmp_path, fields):
    path = tmp_path / "bad.yaml"
    path.write_text(f"collect: {{a: a.csv}}\ntransform:\n  bad: {{{fields}}}\n")
    with pytest.raises(ValueError, match=r"transform.bad .*line 3.*exactly one"):
        server.request(path, "open", {})


def test_reject_legacy(tmp_path):
    path = tmp_path / "old.yaml"
    path.write_text("steps: {}")
    with pytest.raises(
        ValueError, match="Replace 'steps' with collect, transform and serve"
    ):
        server.request(path, "open", {})


@pytest.mark.parametrize("value", [True, 1.0, "1"])
def test_save_distinguishes_scalar_types(value):
    from icebrewer.pipeline import compile_graph, parse, render

    text = """collect: {a: a.csv}
serve:
  qa.out: {from: a, mode: append, check: {values: {id: [1]}}}
"""
    steps = compile_graph(parse(text), editor=True)["steps"]
    steps["verify"]["values"]["id"] = [value]
    saved = parse(render(text, steps))["serve"]["qa.out"]["check"]["values"]["id"][0]
    assert saved == value
    assert isinstance(saved, type(value))


def test_aggregate_block_and_duplicate_metric():
    from icebrewer.pipeline import compile_graph, parse, render

    text = """collect: {a: a.csv}
transform:
  summary:
    from: a
    group_by: ''
    metrics:
      total: |
        SUM(
          id
        )
      second: count(*)
"""
    steps = compile_graph(parse(text), editor=True)["steps"]
    steps["a"]["name"] = "New"
    assert parse(render(text, steps))["transform"] == parse(text)["transform"]
    steps["summary"]["metrics"] += "\ntotal: count(*)"
    with pytest.raises(ValueError, match="name: expression"):
        render(text, steps)


def test_browser_numbers_outside_safe_range():
    import json

    big = 2**53 + 1
    for key in ("trace", "comparison", "history", "samples"):
        obj = {key: [{"id": big, "nested": (-big, 2**53 - 1)}]}
        assert json.loads(json.dumps(server.browser_result(obj)))[key] == [
            {"id": str(big), "nested": [str(-big), 2**53 - 1]}
        ]
        assert server.clean(obj)[key][0]["id"] == big
