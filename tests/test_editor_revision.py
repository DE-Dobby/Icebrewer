import pytest

from icebrewer import jobs, pipeline, server, storage
from icebrewer.state import Changed


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "q.yaml"
    p.write_text("""# preserve formatting
collect: {a: a.csv}
transform:
  paid: {from: a, filter: id > 0}
serve:
  qa.out: {from: paid, mode: overwrite}
""")
    (tmp_path / "a.csv").write_text("id\n1\n2\n")
    return p


@pytest.mark.parametrize("op", ["save", "run", "verify", "rollback", "lineage"])
def test_missing_or_old_revision(path, op):
    opened = server.request(path, "open", {})
    with pytest.raises(Changed):
        server.request(path, op, {"steps": opened["steps"]})
    updated = path.read_text().replace("> 0", "> 1")
    path.write_text(updated)
    with pytest.raises(Changed):
        server.request(path, op, opened)
    assert path.read_text() == updated
    path.rename(path.with_suffix(".old"))
    with pytest.raises(Changed):
        server.request(path, op, dict(opened, transform_only=True))
    assert not path.exists()
    assert not jobs.logs(path.parent, "q")


def test_validation_race(path, monkeypatch):
    opened = server.request(path, "open", {})
    monkeypatch.setattr(
        jobs.engine, "execute", lambda *a, **kw: path.write_text("invalid: [")
    )
    with pytest.raises(Changed):
        server.request(path, "save", opened)
    assert path.read_text() == "invalid: ["
    assert not jobs.listing(path.parent)
    assert not pipeline.layout_file(path).exists()


def test_layout_and_registration(path):
    first = server.request(path, "open", {})
    pipeline.positions(path, {"a": {"x": 100, "y": 10}}, True)
    with pytest.raises(Changed):
        server.request(path, "save", first)
    next_tab = server.request(path, "open", {})
    jobs.apply(path.parent, path)
    with pytest.raises(Changed):
        server.request(path, "run", next_tab)
    listing = server.request(None, "list", {}, path.parent)["jobs"][0]
    jobs.apply(path.parent, path, text=path.read_text().replace("> 0", "> 1"))
    with pytest.raises(Changed):
        server.request(
            None, "start", dict(job="q", revision=listing["revision"]), path.parent
        )


def test_unchanged_run_and_concurrent_edit(path, monkeypatch):
    opened = server.request(path, "open", {})
    before = path.stat().st_ino
    execute = jobs.engine.execute

    def change(*a, **kw):
        assert path.stat().st_ino == before
        path.write_text(path.read_text().replace("> 0", "> 1"))
        return execute(*a, **kw)

    monkeypatch.setattr(jobs.engine, "execute", change)
    result = server.request(path, "run", dict(opened, unchanged=True))
    assert "error" not in result
    assert "> 1" in path.read_text()
    assert (
        storage.catalog(path.parent).load_table("qa.out").scan().to_arrow().num_rows
        == 2
    )
    with pytest.raises(Changed):
        server.request(path, "save", result)


def test_settings_conflicts(tmp_path):
    for action, body in [
        ("memory", dict(value="1MB")),
        ("connections", dict(action="use", name="local")),
    ]:
        with pytest.raises(Changed):
            server.request(None, action, body, tmp_path)
        old = server.request(None, action, {}, tmp_path)
        if action == "memory":
            server.request(
                None, action, dict(value="2MB", revision=old["revision"]), tmp_path
            )
        else:
            (tmp_path / ".icebrewer/connections.json").write_text(
                '{"catalog":"other","items":{}}'
            )
        with pytest.raises(Changed):
            server.request(None, action, dict(body, revision=old["revision"]), tmp_path)


@pytest.mark.parametrize("op", ["start", "run"])
def test_repeated_browser_request_appends_once(path, op):
    path.write_text(path.read_text().replace("overwrite", "append"))
    jobs.apply(path.parent, path)
    if op == "start":
        item = server.request(None, "list", {}, path.parent)["jobs"][0]
        body = dict(job="q", revision=item["revision"])
    else:
        body = dict(server.request(path, "open", {}), unchanged=True)
    body["run_id"] = "a" * 32
    for _ in range(2):
        result = server.request(path, op, body)
        assert "error" not in result
    table = storage.catalog(path.parent).load_table("qa.out")
    assert table.scan().count() == 2
    assert len(table.snapshots()) == 1
