import errno
import io
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from previews import previewed

from icebrewer import drafts, jobs, server, storage
from icebrewer.state import Changed


def api(root, action, **body):
    return server.request(None, "draft_" + action, body, root)


def draft(path="job.yaml"):
    return dict(
        path=path,
        name="초안",
        revision="initial",
        state={
            "steps": {
                "unfinished": {"type": "sql", "inputs": [], "query": ""},
                "check": {
                    "pendingRules": [{"col": "", "arg": "001"}],
                    "values": {"id": [{"number": "99999999999999999999"}]},
                },
                "join": {"pendingPairs": [["id", ""]]},
            },
            "pendingInsert": [["new", {"a": "x", "b": "y", "i": 1}]],
        },
    )


def job(root, name="job", after=()):
    path = root / (name + ".yaml")
    path.parent.mkdir(parents=True, exist_ok=True)
    (root / "x.csv").write_text("id\n1\n")
    path.write_text(
        f"after: {list(after)}\ncollect: {{x: x.csv}}\nserve:\n  d.{name}: {{from: x, mode: overwrite}}\n"
    )
    return path


def test_private_roundtrip_and_move(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    for path in ("a/한글.yaml", "b/한글.yaml", None, None):
        data = draft(path)
        saved = api(root, "put", **data)
        p = drafts.file(root, saved["id"])
        assert p.stat().st_mode & 0o777 == 0o600
        assert p.parent.stat().st_mode & 0o777 == 0o700
        assert api(root, "get", id=saved["id"])["draft"] == {**data, **saved}
    root = root.rename(tmp_path / "moved")
    assert len(api(root, "list")["drafts"]) == 4
    assert api(root, "get", path="b/한글.yaml")["draft"]["name"] == "초안"
    assert api(root, "drop", **saved) == {"ok": True}
    assert api(root, "drop", **saved) == {"ok": True}
    assert api(root, "put", **data, **saved)["error"] == "draft_changed"


def test_two_writers(tmp_path):
    data = draft()
    ref = api(tmp_path, "put", **data)
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(
                lambda name: api(tmp_path, "put", **dict(data, name=name), **ref),
                ["a", "b"],
            )
        )
    ok, err = sorted(results, key=lambda r: "error" in r)
    assert err == {"error": "draft_changed", "saved_at": ok["saved_at"]}
    assert api(tmp_path, "drop", **ref) == err
    assert api(tmp_path, "put", **data) == err
    assert api(tmp_path, "get", path=data["path"])["draft"]["token"] == ok["token"]


def test_crash(tmp_path):
    orig = api(tmp_path, "put", **draft())
    child = """import sys,os,json
from pathlib import Path
from icebrewer import drafts
root=Path(sys.argv[1])
data=drafts.request(root,"draft_get",dict(path="job.yaml"))["draft"]
data["name"]="replacement"
drafts.os.replace=lambda *args:os._exit(45)
drafts.request(root,"draft_put",data)
"""
    assert (
        subprocess.run(
            [sys.executable, "-c", child, str(tmp_path)], timeout=30
        ).returncode
        == 45
    )
    assert api(tmp_path, "get", path="job.yaml")["draft"] == {**orig, **draft()}
    assert len(api(tmp_path, "list")["drafts"]) == 1


@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EROFS])
def test_storage_failure(tmp_path, monkeypatch, code):
    orig = api(tmp_path, "put", **draft())

    def fail(*args, **kwargs):
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(drafts, "NamedTemporaryFile", fail)
    result = api(tmp_path, "put", **draft(), **orig)
    assert (
        result["error"] == "draft_unavailable" and os.strerror(code) in result["reason"]
    )
    assert api(tmp_path, "get", path="job.yaml")["draft"] == {**orig, **draft()}


@pytest.mark.parametrize("bad", ["corrupt", "version", "symlink"])
def test_broken(tmp_path, bad):
    path = job(tmp_path)
    ref = api(tmp_path, "put", **draft())
    p = drafts.file(tmp_path, ref["id"])
    if bad == "version":
        p.write_text(json.dumps(dict(json.loads(p.read_text()), version=999)))
    elif bad == "corrupt":
        p.write_text("{")
    elif bad == "symlink":
        p.unlink()
        p.symlink_to(path)
    before = p.read_bytes()
    result = api(tmp_path, "get", id=ref["id"])
    assert server.request(path, "open", {})["steps"]
    if bad == "symlink":
        assert result["ignored"] and p.is_symlink()
        assert api(tmp_path, "drop", **ref)["error"] == "draft_unavailable"
        return
    assert not p.exists()
    archive = tmp_path / result["aside"]
    assert archive.parent == p.parent and archive.suffix != ".json"
    assert archive.read_bytes() == before
    assert not server.request(None, "list", {}, tmp_path)["draft_ignored"]
    assert api(tmp_path, "put", **draft(), **ref)["error"] == "draft_changed"
    fresh = api(tmp_path, "put", **draft())
    assert api(tmp_path, "get", id=ref["id"])["draft"]["token"] == fresh["token"]


def test_archive_once(tmp_path):
    ref = api(tmp_path, "put", **draft())
    p = drafts.file(tmp_path, ref["id"])
    for content in (b"{", b"broken"):
        p.write_bytes(content)
        with ThreadPoolExecutor(2) as pool:
            results = list(
                pool.map(lambda _: server.request(None, "list", {}, tmp_path), range(2))
            )
        notices = [a for r in results for a in r["draft_aside"]]
        assert len(notices) == 1 and (tmp_path / notices[0]).read_bytes() == content
        assert not p.exists()
    assert sorted(q.read_bytes() for q in p.parent.iterdir()) == [b"broken", b"{"]


def test_archive_crash(tmp_path):
    p = drafts.file(tmp_path, api(tmp_path, "put", **draft())["id"])
    p.write_bytes(b"{")
    code = """
from icebrewer import drafts
from pathlib import Path
import os, sys
drafts.os.fsync=lambda fd:os._exit(41)
drafts.listing(Path(sys.argv[1]))
"""
    child = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)], check=False, timeout=60
    )
    assert child.returncode == 41
    assert p.exists()
    result = api(tmp_path, "get", path="job.yaml")
    assert [tmp_path / result["aside"]] == list(p.parent.iterdir())
    assert (tmp_path / result["aside"]).read_bytes() == b"{"


def test_archive_readonly(tmp_path):
    path = job(tmp_path)
    p = drafts.file(tmp_path, api(tmp_path, "put", **draft())["id"])
    p.write_bytes(b"{")
    p.parent.chmod(0o500)
    try:
        assert api(tmp_path, "get", path=path.name)["ignored"]
        assert p.read_bytes() == b"{"
        opened = server.request(path, "open", {})
        assert server.request(path, "save", opened)["revision"]
        assert jobs.run(tmp_path, path)["status"] == "success"
        assert p.read_bytes() == b"{"
    finally:
        p.parent.chmod(0o700)


@pytest.mark.parametrize(
    "field,value",
    [
        ("password", "sensitive"),
        ("query", "SELECT 'postgres://me:sensitive@here'"),
        ("connection", "mysql://me:sensitive@here"),
        ("secret", "sensitive"),
        ("path", "s3://me:sensitive@bucket/object"),
        ("query", "password=sensitive"),
    ],
)
def test_private_fields(tmp_path, field, value):
    data = draft()
    data["state"]["steps"]["unfinished"][field] = value
    assert api(tmp_path, "put", **data) == dict(
        error="draft_secret", step="unfinished", field=field
    )
    assert not list(tmp_path.rglob("*.json"))


def test_limits(tmp_path):
    deep = {}
    for _ in range(66):
        deep = {"a": deep}
    for state in (
        deep,
        {"results": [1]},
        {"preview": "sample"},
        {"text": "x" * drafts.LIMIT},
    ):
        assert (
            api(tmp_path, "put", **dict(draft(), state=state))["error"]
            == "draft_unavailable"
        )
    assert not list(tmp_path.rglob("*.json"))
    assert api(tmp_path, "get", id="../bad")["ignored"]


def test_save_conflicts_and_external_changes(tmp_path):
    path = job(tmp_path)
    opened = server.request(path, "open", {})
    data = dict(draft(opened["draft_path"]), revision=opened["revision"])
    first = api(tmp_path, "put", **data)
    last = api(tmp_path, "put", **data, **first)
    assert (
        server.request(path, "save", dict(opened, draft=first))["error"]
        == "draft_changed"
    )
    path.write_text(path.read_text() + "# external change\n")
    with pytest.raises(Changed):
        server.request(path, "save", dict(opened, draft=last))
    current = server.request(path, "open", {})
    assert (
        current["revision"] != api(tmp_path, "get", path=path.name)["draft"]["revision"]
    )
    updated = api(tmp_path, "put", **dict(data, revision=current["revision"]), **last)
    assert (
        api(tmp_path, "get", id=updated["id"])["draft"]["revision"]
        == opened["revision"]
    )
    last = updated
    with pytest.raises(Changed):
        server.request(path, "save", dict(current, draft=last))
    (tmp_path / "x.csv").unlink()
    with pytest.raises(ValueError):
        server.request(path, "save", dict(current, draft=last))
    assert api(tmp_path, "get", id=last["id"])["draft"]
    (tmp_path / "x.csv").write_text("id\n1\n")
    server.request(path, "save", dict(current, draft=last, replace=True))
    assert api(tmp_path, "get", id=last["id"])["draft"] is None


def test_saved_graph_only(tmp_path):
    parent = job(tmp_path)
    child = job(tmp_path, "child", ["job"])
    for p in (parent, child):
        jobs.apply(tmp_path, p)
        api(tmp_path, "put", **draft(p.name))
    extra = api(tmp_path, "put", **draft(None))
    listed = server.request(None, "list", {}, tmp_path)["jobs"]
    assert listed[-1]["draft_only"] and listed[-1]["id"] == extra["id"]
    assert all(r["draft"] for r in listed[:-1])
    assert all("draft" not in r for r in jobs.listing(tmp_path))
    opened = server.request(parent, "open", {})
    assert "unfinished" not in opened["steps"]
    assert previewed(parent, opened)["ok"]
    assert "unfinished" not in str(server.request(parent, "lineage", opened))
    jobs.run(tmp_path, "job")
    for name in ("job", "child"):
        table = storage.catalog(tmp_path).load_table("d." + name)
        output = io.BytesIO()
        server.download(
            dict(
                table="d." + name,
                snapshot=str(table.current_snapshot().snapshot_id),
                format="csv",
            ),
            tmp_path,
            output,
        )
        assert b"1" in output.getvalue()
    assert len(api(tmp_path, "list")["drafts"]) == 3


def test_unregister_rename_delete(tmp_path):
    path = job(tmp_path)
    jobs.apply(tmp_path, path)
    ref = api(tmp_path, "put", **draft())
    listing = server.request(None, "list", {}, tmp_path)["jobs"]
    after = server.request(
        None, "delete", {"job": "job", "revision": listing[0]["revision"]}, tmp_path
    )
    assert after["jobs"][0]["draft_only"]
    renamed = path.rename(tmp_path / "other.yaml")
    assert not api(tmp_path, "get", path=renamed.name)["draft"]
    renamed.unlink()
    assert api(tmp_path, "get", id=ref["id"])["draft"]["name"] == "초안"


def test_http_contract(tmp_path, monkeypatch):
    from http.client import HTTPConnection
    from threading import Thread

    path = job(tmp_path)
    opened = server.request(path, "open", {})

    def requests(http):
        def call(route, body=None, origin=None, status=200):
            host = f"127.0.0.1:{http.server_port}"
            worker = Thread(target=http.handle_request)
            worker.start()
            client = HTTPConnection(*http.server_address, timeout=60)
            try:
                headers = {
                    "Origin": origin or "http://" + host,
                    "Content-Type": "application/json",
                }
                if status == 413:
                    headers["Content-Length"] = str(drafts.LIMIT + 1)
                client.request(
                    "GET" if body is None else "POST",
                    "/" + route,
                    json.dumps(body) if body is not None else None,
                    headers,
                )
                reply = client.getresponse()
                data = reply.read()
                assert reply.status == status
                return json.loads(data) if body is not None and status == 200 else data
            finally:
                client.close()
                worker.join()

        body = dict(draft(), revision=opened["revision"])
        call("draft_put", body, "http://elsewhere.invalid", 403)
        call("draft_put", {}, status=413)
        assert call("draft_list", {})["drafts"] == []
        result = call("draft_put", body)
        # The address of a draft serves the editor, not the Jobs list.
        editor = Path(server.__file__).with_name("web") / "editor.js"
        assert editor.read_bytes() in call("?draft=" + result["id"])
        assert call("draft_put", body)["error"] == "draft_changed"
        assert (
            call("draft_put", dict(draft(None), state={"secret": "bad"}))["error"]
            == "draft_secret"
        )
        assert (
            call("draft_get", {"id": result["id"]})["draft"]["state"] == body["state"]
        )
        assert call("list", {})["jobs"][0]["draft_only"]
        assert (
            call(
                "save",
                dict(
                    opened,
                    draft=dict(result, token="stale"),
                    job={"filename": path.name},
                ),
            )["error"]
            == "draft_changed"
        )
        assert call("draft_drop", result)["ok"]

    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", requests)
    server.serve(None, 0, tmp_path, "ko")


def test_new_save(tmp_path):
    job(tmp_path)
    new = {"filename": "신규.yaml", "fresh": True}
    graph = server.request(tmp_path / "job.yaml", "open", {})["steps"]
    opened = server.request(None, "open", dict(job=new), tmp_path)
    ref = api(tmp_path, "put", **dict(draft(None), revision=opened["revision"]))
    result = server.request(
        None,
        "save",
        dict(job=new, steps=graph, revision=opened["revision"], draft=ref),
        tmp_path,
    )
    assert result["draft_path"] == new["filename"]
    assert api(tmp_path, "list")["drafts"] == []


def test_folder_symlink(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    folder = tmp_path / ".icebrewer"
    folder.mkdir()
    (folder / "drafts").symlink_to(outside, target_is_directory=True)
    assert api(tmp_path, "put", **draft())["error"] == "draft_unavailable"
    assert api(tmp_path, "list")["ignored"]
    assert not list(outside.iterdir())


@pytest.mark.parametrize(
    "name",
    sorted(drafts.PRIVATE | drafts.OUTPUT | {"connection", "steps", "nodes", "N"}),
)
def test_identifier_maps_are_not_options(tmp_path, name):
    path = job(tmp_path, name)
    data = draft(path.name)
    data["name"] = name
    data["state"]["steps"] = {
        name: {"type": "file", "types": {name: "text"}},
        "j": {"type": "join", "key": {name: name}},
        "g": {"type": "aggregate", "metrics": {name: "count(*)"}},
        "c": {
            "type": "check",
            "values": {name: [1]},
            "range": {name: [1, 2]},
            "exists_in": {name: "qa.t.id"},
        },
    }
    saved = api(tmp_path, "put", **data)
    assert api(tmp_path, "get", id=saved["id"])["draft"]["state"] == data["state"]
    data["state"]["steps"][name]["options"] = {"password": "dummy"}
    assert api(tmp_path, "put", **data, **saved)["error"] == "draft_secret"


def test_draft_revision_moves_with_project(tmp_path):
    root = tmp_path / "original"
    path = job(root)
    opened = server.request(path, "open", {})
    record = api(root, "put", **dict(draft(path.name), revision=opened["revision"]))
    moved = root.rename(tmp_path / "moved")
    reopened = server.request(moved / path.name, "open", {})
    assert reopened["revision"] == opened["revision"]
    server.request(moved / path.name, "save", dict(reopened, draft=record))
    assert not api(moved, "list")["drafts"]


@pytest.mark.parametrize(
    "name", sorted(drafts.PRIVATE | drafts.OUTPUT | {"connection", "steps", "nodes"})
)
def test_reserved_names_round_trip_through_save(tmp_path, name):
    path = tmp_path / (name + ".yaml")
    path.write_text(
        f"name: {name}\ncollect:\n  {name}: {{path: x.csv, types: {{{name}: text}}}}\n"
    )
    (tmp_path / "x.csv").write_text(f"{name}\n001\n")
    opened = server.request(path, "open", {})
    opened["steps"][name]["name"] = "Updated"
    ref = api(
        tmp_path,
        "put",
        path=path.name,
        name=name,
        revision=opened["revision"],
        state={"steps": opened["steps"]},
    )
    server.request(path, "save", dict(opened, draft=ref))
    saved = server.request(path, "open", {})["steps"][name]
    assert saved["name"] == "Updated"
    assert saved["types"] == {name: "text"}
    assert not api(tmp_path, "list")["drafts"]


def test_registered_draft_moves_with_project(tmp_path):
    root = tmp_path / "old"
    path = job(root)
    jobs.apply(root, path)
    opened = server.request(path, "open", {})
    graph = opened["steps"]
    graph["x"]["name"] = "Edited"
    ref = api(
        root,
        "put",
        path=path.name,
        name="job",
        revision=opened["revision"],
        state={"steps": graph},
    )
    moved = root.rename(tmp_path / "new")
    choice = {"filename": path.name}
    assert (
        server.request(moved / path.name, "open", {})["revision"] == opened["revision"]
    )
    restored = server.request(None, "open", dict(job=choice), moved)
    assert restored["revision"] == opened["revision"]
    body = dict(job=choice, steps=graph, revision=restored["revision"], draft=ref)
    relocated = moved / path.name
    original = relocated.read_bytes()
    relocated.write_bytes(original + b"# external change\n")
    with pytest.raises((ValueError, Changed)):
        server.request(None, "save", body, moved)
    assert api(moved, "get", id=ref["id"])["draft"]
    relocated.write_bytes(original)
    server.request(None, "save", body, moved)
    assert "Edited" in relocated.read_text()
    assert not api(moved, "get", id=ref["id"])["draft"]


def test_archive_process_race(tmp_path):
    ref = api(tmp_path, "put", **draft())
    path = drafts.file(tmp_path, ref["id"])
    path.write_bytes(b"broken")
    occupied = path.with_name(f"{ref['id']}-{path.stat().st_ino:x}.aside")
    occupied.write_bytes(b"keep")
    # Both readers see damaged data. The first repairs it and installs a
    # current draft before the delayed reader gets the project lock.
    code = """
import sys, time
from pathlib import Path
from icebrewer import drafts
root = Path(sys.argv[1])
lock = drafts.locked
def pause(root):
    print("ready",flush=True)
    sys.stdin.readline()
    return lock(root)
drafts.locked=pause
result=drafts.request(root,"draft_get",dict(path="job.yaml"))
assert result["draft"]["token"] == sys.argv[2]
"""
    valid = dict(
        draft(),
        token=ref["token"],
        id=ref["id"],
        saved_at=ref["saved_at"],
        version=drafts.VERSION,
    )
    with subprocess.Popen(
        [sys.executable, "-c", code, str(tmp_path), ref["token"]],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as reader:
        assert reader.stdout.readline().strip() == "ready"
        result = api(tmp_path, "get", path="job.yaml")
        assert (tmp_path / result["aside"]).read_bytes() == b"broken"
        assert occupied.read_bytes() == b"keep"
        path.write_text(json.dumps(valid))
        reader.communicate(input="continue\n", timeout=60)
        assert reader.returncode == 0
    assert json.loads(path.read_bytes()) == valid


@pytest.mark.parametrize(
    "failure",
    [errno.EACCES, errno.EIO, errno.EMFILE, errno.ENOENT, "short", "oversize"],
)
def test_temporary_read_failure(tmp_path, monkeypatch, failure):
    path = job(tmp_path)
    ref = api(tmp_path, "put", **draft())
    p = drafts.file(tmp_path, ref["id"])
    before = p.read_bytes()
    original = Path.open

    def deny(self, *a, **kw):
        if self != p:
            return original(self, *a, **kw)
        if failure == "short":
            return io.BytesIO(before[:-1])
        raise OSError(failure, os.strerror(failure))

    with monkeypatch.context() as patch:
        if failure == "oversize":
            patch.setattr(drafts, "LIMIT", len(before) - 1)
        else:
            patch.setattr(Path, "open", deny)
        assert api(tmp_path, "get", path=path.name)["unreadable"]
        assert api(tmp_path, "list")["ignored"]
        assert api(tmp_path, "put", **draft())["error"] == "draft_unavailable"
        assert api(tmp_path, "drop", **ref)["error"] == "draft_unavailable"
        assert list(p.parent.iterdir()) == [p]
    assert p.read_bytes() == before
    assert api(tmp_path, "get", id=ref["id"])["draft"] == {**ref, **draft()}
    assert api(tmp_path, "put", **draft())["error"] == "draft_changed"


def test_connection_names_of_a_collect_step(tmp_path):
    data = draft()
    data["state"]["steps"]["unfinished"]["connections"] = ["bitcoin_node"]
    saved = api(tmp_path, "put", **data)
    assert saved.get("error") is None
    for value in (["http://me:sensitive@node"], "sensitive", {"a": "b"}):
        data["state"]["steps"]["unfinished"]["connections"] = value
        assert api(tmp_path, "put", **data, **saved)["error"] == "draft_secret"
