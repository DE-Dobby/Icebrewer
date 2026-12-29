"""An overwrite which leaves a table without rows says so everywhere."""

import io
import contextlib

from icebrewer import cli, jobs, notify, preview

from test_notify import hook  # noqa: F401  (a fixture)


def project(tmp_path, events="warning"):
    (tmp_path / "data.csv").write_text("id\n1\n2\n3\n")
    path = tmp_path / "orders.yaml"
    path.write_text(
        f"notify: {{on: [{events}], to: team_slack}}\n"
        "collect: {source: data.csv}\n"
        "transform:\n  kept: {from: source, filter: id > 0}\n"
        "serve:\n  sales.orders: {from: kept, mode: overwrite}\n"
    )
    return path


def warned(result):
    return [
        w
        for w in result["steps"]["publish"]["account"].get("warnings", ())
        if w["kind"] == "emptied"
    ]


def test_emptied_table_is_named_with_the_way_back(tmp_path, hook):  # noqa: F811
    path = project(tmp_path)
    jobs.run(tmp_path, path, "first")
    assert not hook[0]
    (tmp_path / "data.csv").write_text("id\n-1\n")
    before = str(
        jobs.engine.storage.catalog(tmp_path)
        .load_table("sales.orders")
        .current_snapshot()
        .snapshot_id
    )
    expected = dict(kind="emptied", table="sales.orders", rows=3, snapshot=before)
    report = preview.run(tmp_path, path, None)
    assert report["targets"]["sales.orders"]["account"]["warnings"] == [expected]
    result = jobs.run(tmp_path, path, "second")
    assert warned(result) == [expected]
    (message,) = hook[0]
    command = f"icebrewer rollback sales.orders {before}"
    assert message["result"] == "warning" and command in message["reason"]
    assert message["emptied"] == [
        dict(table="sales.orders", rows=3, snapshot=before)
    ]
    assert command in notify.payload("hooks.slack.com", message)["blocks"][0]["text"]["text"]
    stored = jobs.logs(tmp_path, "orders", "second")
    assert expected in [
        w for s in stored["steps"].values() for w in s["account"].get("warnings", ())
    ]


def test_emptied_table_in_the_printed_report(tmp_path, monkeypatch, capsys):
    path = project(tmp_path, "failure")
    jobs.run(tmp_path, path)
    (tmp_path / "data.csv").write_text("id\n-1\n")
    for words, lang in (("To get them back", "en"), ("되돌리려면", "ko")):
        monkeypatch.setattr(
            "sys.argv",
            ["icebrewer", "--lang", lang, "verify", str(path), "--root", str(tmp_path)],
        )
        cli.main()
        out = capsys.readouterr().out
        assert words in out and "icebrewer rollback sales.orders" in out


def test_no_warning_for_a_table_which_had_no_rows(tmp_path):
    path = project(tmp_path, "failure")
    (tmp_path / "data.csv").write_text("id\n-1\n")
    assert not warned(jobs.run(tmp_path, path))
    assert not warned(jobs.run(tmp_path, path))


def test_no_warning_when_the_check_stops_the_load(tmp_path):
    path = project(tmp_path, "failure")
    jobs.run(tmp_path, path)
    path.write_text(path.read_text().replace("overwrite}", "overwrite, check: {min_rows: 1}}"))
    (tmp_path / "data.csv").write_text("id\n-1\n")
    results = {}
    with contextlib.suppress(ValueError), contextlib.redirect_stdout(io.StringIO()):
        jobs.run(tmp_path, path, results=results)
    assert not any(
        w["kind"] == "emptied"
        for r in results.values()
        for w in r.get("account", {}).get("warnings", ())
    )
