"""The file chooser's listing: names, sizes and times of one folder."""

import builtins
import json
import os
import unicodedata
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest

from icebrewer import browse, files, jobs, project_files, server, storage


def write(path, text="id\n1\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def names(result):
    return [entry["name"] for entry in result["entries"]]


def chosen(root, value):
    """What the file step would read for a chosen value."""
    return files.matches(files.pattern_for(root, value), root)


def test_folders_first_with_size_and_time(tmp_path):
    root = tmp_path / "project"
    write(root / "b.csv", "12345")
    write(root / "A.parquet")
    write(root / "script.py")
    write(root / ".hidden.csv")
    write(root / ".secret/x.csv")
    (root / "zeta").mkdir()
    write(tmp_path / "elsewhere/y.csv")
    (root / "linked").symlink_to(tmp_path / "elsewhere")
    (root / "broken.csv").symlink_to("nowhere.csv")
    os.mkfifo(root / "pipe.csv")
    os.utime(root / "b.csv", (1_700_000_000, 1_700_000_000))
    result = server.request(None, "browse", {}, root)
    assert names(result) == ["linked", "zeta", "A.parquet", "b.csv"]
    assert result["entries"][-1] == dict(
        name="b.csv", dir=False, size=5, modified=1_700_000_000, value="b.csv"
    )
    assert result["entries"][0]["size"] is None
    assert result["folder"] == result["project"] == str(root.resolve())
    assert result["home"] == str(Path.home())
    assert not result["truncated"] and "problem" not in result


def test_starting_folder(tmp_path):
    root = tmp_path / "project"
    write(root / "data/[1]/a.csv")
    write(tmp_path / "outside/b.csv")
    root = root.resolve()

    def start(path):
        return server.request(None, "browse", {"path": path}, root)["folder"]

    assert start("") == start("s3://bucket/a.csv") == start("a.csv") == str(root)
    assert start("data/none.csv") == start("data/*.csv") == str(root / "data")
    assert start("data/[[]1]/a.csv") == str(root / "data/[1]")
    assert start("../outside/b.csv") == str(root.parent / "outside")
    assert start(str(root.parent / "outside/b.csv")) == str(root.parent / "outside")
    assert start("data") == str(root / "data")


AWKWARD = [
    "plain.csv",
    "daily[1].csv",
    "daily1.csv",
    "what?.csv",
    "star*.csv",
    "[.csv",
    "a]b.csv",
    "**.csv",
    "고객 [최종].csv",
]


@pytest.mark.parametrize("where", ["project", "outside [1]"])
def test_chosen_values_read_exactly_that_file(tmp_path, where):
    root = (tmp_path / "project [*]").resolve()
    folder = root / "in [a]" if where == "project" else root.parent / where
    for name in AWKWARD:
        write(folder / name)
    root.mkdir(exist_ok=True)
    result = browse.listing(root, str(folder))
    assert sorted(names(result)) == sorted(AWKWARD)
    for entry in result["entries"]:
        assert Path(entry["value"]).is_absolute() == (where != "project")
        assert chosen(root, entry["value"]) == [root / folder / entry["name"]]


def test_chosen_values_load(tmp_path):
    root = (tmp_path / "project").resolve()
    write(root / "in [1]/daily[1].csv", "id\n1\n")
    write(root / "in [1]/daily1.csv", "id\n2\n")
    write(tmp_path / "out [2]/x.csv", "id\n3\n")
    inside = browse.listing(root, "in [1]")
    outside = browse.listing(root, str(tmp_path / "out [2]"))
    by_name = {e["name"]: e["value"] for e in inside["entries"]}
    values = {
        "one": (by_name["daily[1].csv"], [1]),
        "all": (inside["patterns"][0]["value"], [1, 2]),
        "far": (outside["patterns"][0]["value"], [3]),
    }
    for table, (value, expected) in values.items():
        path = write(
            root / f"{table}.yaml",
            json.dumps(
                {
                    "collect": {"a": value},
                    "serve": {"d." + table: {"from": "a", "mode": "overwrite"}},
                }
            ),
        )
        jobs.run(root, path)
        rows = storage.catalog(root).load_table("d." + table).scan().to_arrow()
        assert sorted(rows["id"].to_pylist()) == expected


def test_folder_patterns(tmp_path):
    root = (tmp_path / "project").resolve()
    for name in ("a.csv", "b.csv", "c.CSV", "d.csv.gz", "e.jsonl", ".f.csv"):
        write(root / "data [1]" / name)
    write(root / "data [1]/sub/g.csv")
    (root / "data [1]/h.csv").mkdir()
    patterns = browse.listing(root, str(root / "data [1]"))["patterns"]
    assert [(p["type"], p["count"]) for p in patterns] == [
        (".CSV", 1),
        (".csv", 2),
        (".csv.gz", 1),
        (".jsonl", 1),
    ]
    for pattern in patterns:
        found = [p.name for p in chosen(root, pattern["value"])]
        assert len([n for n in found if n != "h.csv"]) == pattern["count"]
        assert all(n.endswith(pattern["type"]) for n in found)
    write(root / "top.csv")
    assert browse.listing(root)["patterns"][0]["value"] == "*.csv"


def test_huge_folder_is_capped_and_filtered(tmp_path, monkeypatch):
    monkeypatch.setattr(browse, "LIMIT", 3)
    for i in range(10):
        write(tmp_path / f"part-{i}.csv")
    result = browse.listing(tmp_path)
    assert names(result) == ["part-0.csv", "part-1.csv", "part-2.csv"]
    assert result["truncated"] and result["total"] == 10
    assert result["patterns"][0]["count"] == 10
    found = browse.listing(tmp_path, query="PART-9")
    assert names(found) == ["part-9.csv"] and not found["truncated"]
    monkeypatch.setattr(browse, "SCAN", 2)
    assert browse.listing(tmp_path)["truncated"]


def test_korean_names_match_either_normalization(tmp_path):
    spelled = unicodedata.normalize("NFD", "주문.csv")
    write(tmp_path / spelled)
    result = browse.listing(tmp_path, query=unicodedata.normalize("NFC", "주문"))
    assert len(result["entries"]) == 1
    assert chosen(tmp_path.resolve(), result["entries"][0]["value"])


def test_name_that_is_not_utf8(tmp_path, monkeypatch):
    write(tmp_path / "good.csv")
    scan = os.scandir

    class Bad:
        name = "bad\udcff.csv"

        def is_dir(self):
            return False

        def is_file(self):
            return True

        def stat(self):
            return os.stat(tmp_path / "good.csv")

    @contextmanager
    def with_bad(folder):
        with scan(folder) as entries:
            yield [*entries, Bad()]

    monkeypatch.setattr(browse.os, "scandir", with_bad)
    result = browse.listing(tmp_path)
    json.dumps(result, ensure_ascii=False).encode()
    bad = result["entries"][0]
    assert bad["name"] == "bad?.csv" and "value" not in bad
    # A pattern would pick up the unusable name too.
    assert not result["patterns"]


def test_unreadable_and_missing_folders(tmp_path):
    locked = tmp_path / "locked"
    write(locked / "a.csv")
    locked.chmod(0)
    try:
        if os.access(locked, os.R_OK):
            pytest.skip("This account ignores folder permissions")
        result = browse.listing(tmp_path, str(locked))
        assert result["problem"] == "denied" and not result["entries"]
        assert browse.listing(tmp_path, str(locked / "below"))["problem"] == "denied"
    finally:
        locked.chmod(0o700)
    for folder in ("gone", "locked/a.csv", "a\0b"):
        assert browse.listing(tmp_path, folder)["problem"] == "missing"


def test_reads_no_contents_and_scans_only_that_folder(tmp_path, monkeypatch):
    write(tmp_path / "a.csv")
    write(tmp_path / "sub/b.csv")
    scanned, scan = [], os.scandir

    def watched(folder):
        scanned.append(Path(folder))
        return scan(folder)

    def forbidden(*args, **kwargs):
        raise AssertionError("A listing opened a file")

    # Undone here: a fixture of every test writes a file when it ends.
    with monkeypatch.context() as patch:
        patch.setattr(browse.os, "scandir", watched)
        patch.setattr(builtins, "open", forbidden)
        patch.setattr(Path, "open", forbidden)
        assert names(browse.listing(tmp_path)) == ["sub", "a.csv"]
    assert scanned == [tmp_path.resolve()]


def test_suggestions_escape_real_names(tmp_path):
    write(tmp_path / "data[1]/daily[1].csv")
    value = "data[[]1]/daily[[]1].csv"
    for prefix in ("", "data[1]/", "data[[]1]/", "data[1]/daily[", value):
        assert project_files.suggestions(tmp_path, prefix)["paths"] == [value]
    assert chosen(tmp_path.resolve(), value) == [
        tmp_path.resolve() / "data[1]/daily[1].csv"
    ]


def test_http_checks_and_quiet_log(tmp_path, monkeypatch, capfd):
    write(tmp_path / "private-name.csv")
    (tmp_path / "orders.yaml").write_text("collect: {a: private-name.csv}")

    def requests(http):
        host = f"127.0.0.1:{http.server_port}"
        good = {
            "Host": host,
            "Origin": "http://" + host,
            "Content-Type": "application/json",
        }

        def call(**headers):
            worker = Thread(target=http.handle_request)
            worker.start()
            client = HTTPConnection(*http.server_address, timeout=60)
            try:
                client.request(
                    "POST",
                    "/browse",
                    json.dumps({"folder": str(tmp_path)}),
                    good | headers,
                )
                reply = client.getresponse()
                return reply.status, reply.read().decode()
            finally:
                client.close()
                worker.join()

        status, body = call()
        assert status == 200 and "private-name.csv" in body
        for wrong in (
            {"Host": "attacker.invalid"},
            {"Origin": "http://attacker.invalid"},
            {"Content-Type": "text/plain"},
        ):
            status, body = call(**wrong)
            assert status == 403 and "private-name" not in body

    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", requests)
    server.serve(tmp_path / "orders.yaml", 0, tmp_path)
    log = "".join(capfd.readouterr())
    assert "private-name" not in log and str(tmp_path) not in log
