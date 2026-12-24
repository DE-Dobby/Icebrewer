"""Seeded YAML repairs with real local Iceberg, SQLite and retained Parquet."""

import json
import os
import random
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa
import pytest

from icebrewer import database, files, jobs, resume, storage


def trial(root, seed, patch):
    rng = random.Random(seed)
    mode = seed % 10
    job = root / "trial.yaml"
    cat = storage.catalog(root)

    def write(name, value):
        (root / name).write_text(f"id\n{value}\n")

    def run(doc, retry=False):
        job.write_text(json.dumps(doc))
        return jobs.run(root, job, resume=retry, parallel=1)

    def rows(name):
        t = cat.load_table(name)
        return t.scan().to_arrow()["id"].to_pylist() if t.current_snapshot() else []

    def table(value):
        return pa.table({"id": [value]})

    write("done.csv", 0)
    write("new.csv", 8)
    write("a.part.csv", 2)
    write("b.part.csv", 1)
    pattern = "*.part.csv"
    old = 15
    new = 91
    before = {
        "a": {"path": "a.part.csv"},
        "folder": {"path": pattern},
        "db": {"connection": "local", "query": "SELECT id FROM t"},
    }
    values = {"folder": [2, 1], "a": [2], "db": [5]}
    db = [5]
    patch.setattr(database, "read", lambda *args: table(db[0]))
    if mode in (0, 1, 2):
        before = {"folder": {"path": pattern, "only_new": mode == 1}}
    elif mode in (3, 4):
        cat.create_namespace("d")
        t = cat.create_table("d.seed", table(old).schema)
        t.append(table(old))
        pin = t.current_snapshot().snapshot_id
        t.overwrite(table(new))
        before = {
            "old": {"table": "d.seed", "snapshot": pin},
            "latest": {"table": "d.seed"},
            "explicit": {
                "table": "d.seed",
                "snapshot": t.current_snapshot().snapshot_id,
            },
        }
        values.update(old=[old], latest=[new], explicit=[new])
    elif mode in (5, 6):
        write("input.csv", 3)
        producer = {"path": "input.csv", "save_raw": "d.raw"}
        run(
            {
                "collect": {"staged": producer},
                "serve": {"d.seed": {"from": "staged", "mode": "overwrite"}},
            }
        )
        write("input.csv", 7)
        before = {"reader": {"table": "d.raw"}, "staged": producer}
        values.update(reader=[3], staged=[7])
    elif mode == 7:
        before = {"db": dict(before["db"], save_raw="d.raw")}
    elif mode == 8:
        before = {"db": before["db"]}
    count = rng.randint(1, 4)
    failed = rng.randrange(count)
    order = list(range(count))

    def graph(sources, active, limit, sql=False):
        inputs = {k: sources[k] for k in active}
        if count > 1:
            inputs["ok"] = "done.csv"
        transforms = {}
        src = active[0]
        if len(active) > 1:
            transforms["merged"] = {"union": active}
            src = "merged"
        if sql:
            transforms["fixed"] = {
                "from": src,
                "sql": f"SELECT id FROM {src} ORDER BY id DESC",
            }
            src = "fixed"
        serve = {
            f"d.t{i}": {"from": src if i == failed else "ok", "mode": "append"}
            for i in order
        }
        serve[f"d.t{failed}"]["check"] = {"min_rows": limit}
        doc = {"collect": inputs, "serve": serve}
        if transforms:
            doc["transform"] = transforms
        return doc

    initial = graph(before, list(before), 99)
    with patch.context() as scope:
        if mode == 7:
            publish = storage.publish

            def fail(name, *a, **kw):
                if name.name()[-1] == "raw":
                    raise OSError("lost raw")
                return publish(name, *a, **kw)

            scope.setattr(storage, "publish", fail)
        with pytest.raises(
            ValueError, match="lost raw" if mode == 7 else "at least"
        ) as exc:
            run(initial)
        assert len(exc.value.loaded) == count - 1
    reject = mode in (0, 1, 2)
    if mode == 7:
        # Its raw copy was never saved, so the query runs again.
        values["db"] = [66]
    if mode in (0, 1):
        write("c.part.csv", 77)
    if mode == 2:
        write("a.part.csv", 77)
    if mode in (3, 4):
        t.overwrite(table(33))
    if mode in (5, 6):
        cat.load_table("d.raw").overwrite(table(44))
    db[0] = 66
    active = list(before)
    if mode == 0:
        before["folder"]["path"] = str(root / pattern)
    if mode == 1:
        before["folder"]["path"] = "a.part.csv"
    if mode == 8:
        before["db"].update(query="SELECT id FROM t;", row_limit=100000)
    if mode == 4:
        before["third"] = {
            "table": "d.seed",
            "snapshot": t.current_snapshot().snapshot_id,
        }
        values["third"] = [33]
        active.append("third")
    sql = False
    for edit in rng.sample(
        [
            "retitle",
            "rename",
            "swap",
            "add",
            "reverse",
            "order",
            "sql",
            "split",
            "remove",
        ],
        rng.randrange(4),
    ):
        if edit == "retitle":
            for s in before.values():
                s["title"] = "Display"
        elif edit == "rename":
            key = active[0]
            before["renamed"] = before.pop(key)
            values["renamed"] = values[key]
            active[0] = "renamed"
        elif edit == "swap" and len(active) > 1:
            a, b = active[:2]
            before[a], before[b] = before[b], before[a]
            values[a], values[b] = values[b], values[a]
        elif edit == "add":
            active.append("extra")
            before["extra"] = {"path": "new.csv"}
            values["extra"] = [8]
        elif edit == "reverse":
            active.reverse()
        elif edit == "order":
            rng.shuffle(order)
        elif edit == "sql":
            sql = True
        elif edit == "split" and not reject:
            active.append("copy")
            before["copy"] = {"path": "done.csv"}
            values["copy"] = [0]
        elif edit == "remove" and not reject and len(active) > 1:
            active.pop()
    fixed = graph(before, active, 1, sql)
    expected = [v for k in active for v in values[k]]
    if sql:
        expected.sort(reverse=True)
    if reject:
        with pytest.raises(ValueError, match="source_changed"):
            run(fixed, True)
    else:
        run(fixed, True)
        assert rows(f"d.t{failed}") == expected
    for i in order:
        if i != failed:
            assert rows(f"d.t{i}") == [0]


def test_random_repairs(tmp_path, monkeypatch):
    start = int(os.getenv("ICEBREWER_TEST_SEED", "0"))
    for seed in range(start, start + int(os.getenv("ICEBREWER_TEST_COUNT", "20"))):
        with monkeypatch.context() as patch, TemporaryDirectory(dir=tmp_path) as folder:
            try:
                trial(Path(folder), seed, patch)
            except BaseException as exc:
                raise AssertionError(f"seed {seed}") from exc


@pytest.mark.parametrize(
    "source,replacement",
    [
        ("x.csv", "'*.csv'"),
        ("'*.csv'", "x.csv"),
        ("{path: '*.csv', only_new: true}", "x.csv"),
        ("x.csv", "{path: x.csv, save_raw: d.raw}"),
        ("{path: x.csv, save_raw: d.raw}", "x.csv"),
    ],
)
def test_overlapping_files(tmp_path, source, replacement):
    file = tmp_path / "x.csv"
    file.write_text("id\n1\n")
    path = tmp_path / "job.yaml"
    path.write_text(
        f"collect: {{x: {source}}}\nserve:\n  d.a: {{from: x, mode: append, check: {{min_rows: 2}}}}\n"
    )
    with pytest.raises(ValueError, match="at least"):
        jobs.run(tmp_path, path)
    file.write_text("id\n9\n")
    path.write_text(
        f"collect: {{y: {replacement}}}\nserve:\n  d.a: {{from: y, mode: append}}\n"
    )
    with pytest.raises(ValueError, match="source_changed"):
        jobs.run(tmp_path, path, resume=True)
    assert not storage.catalog(tmp_path).table_exists("d.a")


@pytest.mark.parametrize("raw_first", [True, False])
def test_database_repair_across_raw(tmp_path, monkeypatch, raw_first):
    path = tmp_path / "job.yaml"

    def definition(is_raw, n):
        source = "connection: local, table: orders" + (
            ", save_raw: d.raw" if is_raw else ""
        )
        path.write_text(
            f"collect: {{x: {{{source}}}}}\nserve:\n  d.a: {{from: x, mode: append, check: {{min_rows: {n}}}}}\n"
        )

    monkeypatch.setattr(database, "read", lambda *a: pa.table({"id": [1]}))
    definition(raw_first, 2)
    with pytest.raises(ValueError, match="at least"):
        jobs.run(tmp_path, path)
    monkeypatch.setattr(database, "read", lambda *a: pa.table({"id": [9]}))
    definition(not raw_first, 1)
    jobs.run(tmp_path, path, resume=True)
    assert storage.catalog(tmp_path).load_table("d.a").scan().to_arrow()[
        "id"
    ].to_pylist() == [9]


def graph(root, sources, limit=1, retry=False):
    doc = {
        "collect": sources,
        "serve": {
            "d.a": {
                "from": next(iter(sources)),
                "mode": "append",
                "check": {"min_rows": limit},
            }
        },
    }
    if len(sources) > 1:
        doc["transform"] = {"both": {"union": list(sources)}}
        doc["serve"]["d.a"]["from"] = "both"
    path = root / "job.yaml"
    path.write_text(json.dumps(doc))
    return jobs.run(root, path, resume=retry, parallel=1)


def ids(root, name="d.a"):
    return storage.catalog(root).load_table(name).scan().to_arrow()["id"].to_pylist()


@pytest.mark.parametrize("second", ["explicit", "current", "invalid"])
def test_independent_selectors(tmp_path, second):
    cat = storage.catalog(tmp_path)
    cat.create_namespace("d")
    t = cat.create_table("d.seed", pa.schema([("id", pa.int64())]))
    t.append(pa.table({"id": [1]}))
    x = {"table": "d.seed", "snapshot": t.current_snapshot().snapshot_id}
    t.overwrite(pa.table({"id": [9]}))
    y = {"table": "d.seed"}
    if second == "invalid":
        with pytest.raises(ValueError, match="Unknown snapshot"):
            graph(tmp_path, {"x": x, "y": dict(y, snapshot=111)})
        return
    if second == "explicit":
        y["snapshot"] = t.current_snapshot().snapshot_id
    graph(tmp_path, {"x": x, "y": y})
    assert ids(tmp_path) == [1, 9]


def test_raw_producer_and_reader(tmp_path):
    src = {"path": "x.csv", "save_raw": "d.raw"}
    path = tmp_path / "x.csv"
    path.write_text("id\n1\n")
    graph(tmp_path, {"x": src})
    path.write_text("id\n9\n")
    graph(tmp_path, {"before": {"table": "d.raw"}, "x": src})
    assert ids(tmp_path, "d.raw") == [9]
    assert sorted(ids(tmp_path)) == [1, 1, 9]


@pytest.mark.parametrize("edit", ["absolute", "x.csv"])
def test_relist_original_pattern(tmp_path, edit):
    (tmp_path / "x.csv").write_text("id\n1\n")
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, {"x": "*.csv"}, 2)
    (tmp_path / "y.csv").write_text("id\n9\n")
    with pytest.raises(ValueError, match="source_changed"):
        graph(
            tmp_path,
            {"x": str(tmp_path / "*.csv") if edit == "absolute" else edit},
            retry=True,
        )


def test_changed_raw_query_never_owns_original_result(tmp_path, monkeypatch):
    first = {"connection": "local", "table": "users", "save_raw": "d.raw"}
    other = dict(first, table="clients")
    monkeypatch.setattr(
        database,
        "read",
        lambda step, *args: pa.table({"id": [1 if step["table"] == "users" else 9]}),
    )
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, {"x": first}, 2)
    with pytest.raises(ValueError):
        graph(tmp_path, {"x": other}, 2, True)
    del other["save_raw"]
    graph(tmp_path, {"x": other}, retry=True)
    assert ids(tmp_path) == [9]


@pytest.mark.parametrize(
    "edit", [{"row_limit": 100000}, {"query": "SELECT id FROM t;"}]
)
def test_effective_query(tmp_path, monkeypatch, edit):
    src = {"connection": "local", "query": "SELECT id FROM t"}
    monkeypatch.setattr(database, "read", lambda *_: pa.table({"id": [1]}))
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, {"x": src}, 2)
    monkeypatch.setattr(database, "read", lambda *_: pytest.fail("query repeated"))
    graph(tmp_path, {"y": {**src, **edit}}, retry=True)
    assert ids(tmp_path) == [1]


@pytest.mark.parametrize("rename", [False, True])
def test_duplicate_outcomes(tmp_path, monkeypatch, rename):
    src = {"connection": "local", "table": "users"}
    seq = iter([1, 2])
    monkeypatch.setattr(database, "read", lambda *_: pa.table({"id": [next(seq)]}))
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, {"x": src, "y": src}, 3)
    if rename:
        with pytest.raises(ValueError, match="source_changed"):
            graph(tmp_path, {"z": src}, retry=True)
    else:
        graph(tmp_path, {"y": src, "x": src}, retry=True)
        assert ids(tmp_path) == [2, 1]


def test_raw_copy_never_saved_is_read_again(tmp_path, monkeypatch):
    source = {"x": {"connection": "local", "table": "users", "save_raw": "d.raw"}}
    monkeypatch.setattr(database, "read", lambda *_: pa.table({"id": [1]}))

    def fail(*a):
        raise OSError("lost staging")

    with monkeypatch.context() as patch:
        patch.setattr(storage, "publish", fail)
        with pytest.raises(ValueError, match="lost staging"):
            graph(tmp_path, source)
    monkeypatch.setattr(database, "read", lambda *_: pa.table({"id": [2]}))
    graph(tmp_path, source, retry=True)
    assert ids(tmp_path) == [2]


def test_saved_raw_copy_is_used_when_the_stop_came_before_its_record(
    tmp_path, monkeypatch
):
    (tmp_path / "in.csv").write_text("id\n7\n")
    source = {"x": {"path": "in.csv", "save_raw": "d.raw"}}
    pin = resume.Journal.pin

    def stop(self, k, **values):
        if "snapshot" in values:
            raise OSError("stopped")
        pin(self, k, **values)

    with monkeypatch.context() as patch:
        patch.setattr(resume.Journal, "pin", stop)
        with pytest.raises(ValueError, match="stopped"):
            graph(tmp_path, source)
    (tmp_path / "in.csv").write_text("id\n8\n")
    graph(tmp_path, source, retry=True)
    assert ids(tmp_path) == [7]
    assert ids(tmp_path, "d.raw") == [7]


def test_pin_raw_without_access_to_original_file(tmp_path):
    original = tmp_path / "in.csv"
    original.write_text("id\n7\n")
    src = {"path": "in.csv", "save_raw": "d.raw"}
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, {"x": src}, 2)
    original.unlink()
    graph(tmp_path, {"renamed": src}, retry=True)
    assert ids(tmp_path) == [7]


def test_identical_reads_can_be_renamed(tmp_path, monkeypatch):
    src = {"connection": "local", "table": "users"}
    calls = []

    def read(*args):
        calls.append(1)
        return pa.table({"id": [1]})

    monkeypatch.setattr(database, "read", read)
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, {"x": src, "y": src}, 3)
    graph(tmp_path, {"z": src}, retry=True)
    assert len(calls) == 2
    assert ids(tmp_path) == [1]


@pytest.mark.parametrize("kind", ["plain", "folder", "only_new", "raw"])
def test_path_spellings(tmp_path, monkeypatch, kind):
    """Compare randomized request spellings with the actual filesystem."""
    import unicodedata
    from icebrewer import resume

    folder = tmp_path / "Résumé"
    (folder / "inner").mkdir(parents=True)
    (tmp_path / "shortcut").symlink_to(folder / "inner")
    (tmp_path / "link").symlink_to(folder)
    monkeypatch.setenv("HOME", str(folder))
    # File fields are literal paths. Include both a literal ~ and an expanded home.
    (tmp_path / "~").symlink_to(folder)
    spellings = [
        folder.name,
        folder.name.lower(),
        unicodedata.normalize("NFD", folder.name),
        str(folder),
        "./link",
        "link/inner/..",
        "shortcut/..",
        "link/",
        "~",
        os.path.expanduser("~"),
        ".",
        "shortcut/../..",
    ]
    for prefix in spellings:
        directory = tmp_path / prefix
        directory.mkdir(exist_ok=True)
        (directory / "x.csv").write_text("id\n1\n")

    def key(prefix, suffix):
        step = {"type": "file", "path": prefix + "/" + suffix}
        if kind == "only_new":
            step["only_new"] = True
        if kind == "raw":
            step["save_raw"] = "d.raw"
        return resume.request(tmp_path, {"x": step}, "x")["location"]

    rng = random.Random(507)
    for _ in range(100):
        a, b = rng.sample(spellings, 2)
        suffix = "x.csv" if kind == "plain" else "*.csv"
        other = suffix.upper() if rng.randrange(2) else suffix
        path = tmp_path / b / "X.CSV"
        path.touch(exist_ok=True)
        if kind == "plain":
            expected = os.path.samefile(tmp_path / a / suffix, tmp_path / b / other)
        else:
            expected = os.path.samefile(tmp_path / a, tmp_path / b) and suffix == other
            if expected:
                left = files.matches(tmp_path / a / suffix, tmp_path)
                right = files.matches(tmp_path / b / other, tmp_path)
                assert len(left) == len(right)
                assert all(p.samefile(q) for p, q in zip(left, right, strict=True))
        assert (key(a, suffix) == key(b, other)) == expected, (a, b, suffix, other)


@pytest.mark.parametrize("kind", ["folder", "only_new", "raw"])
def test_replaced_glob_through_alias(tmp_path, kind):
    folder = tmp_path / "Data"
    folder.mkdir()
    (tmp_path / "link").symlink_to(folder)
    src = {"path": "Data/*.csv"}
    if kind == "raw":
        src["save_raw"] = "d.raw"
    if kind == "only_new":
        src["only_new"] = True
    (folder / "a.csv").write_text("id\n1\n")
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, {"x": src}, 2)
    (folder / "a.csv").unlink()
    (folder / "b.csv").write_text("id\n9\n")
    src["path"] = "link/*.csv"
    if kind == "raw":
        graph(tmp_path, {"x": src}, retry=True)
        assert ids(tmp_path) == [1]
    else:
        with pytest.raises(ValueError, match="source_changed"):
            graph(tmp_path, {"x": src}, retry=True)


def test_physical_parent_raw_owner(tmp_path):
    (tmp_path / "data/inner").mkdir(parents=True)
    (tmp_path / "shortcut").symlink_to(tmp_path / "data/inner")
    (tmp_path / "data/x.csv").write_text("id\n1\n")
    (tmp_path / "x.csv").write_text("id\n9\n")
    src = {"path": "shortcut/../x.csv", "save_raw": "d.raw"}
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, {"x": src}, 2)
    src["path"] = "x.csv"
    with pytest.raises(ValueError, match="different save_raw table"):
        graph(tmp_path, {"x": src}, retry=True)
    assert ids(tmp_path, "d.raw") == [1]


def test_db_owner_spellings(tmp_path, monkeypatch):
    seq = iter([1, 2])
    monkeypatch.setattr(database, "read", lambda *_: pa.table({"id": [next(seq)]}))
    src = {
        "connection": "local",
        "query": "SELECT id FROM t;",
        "row_limit": 100000,
        "save_raw": "d.raw",
    }
    graph(tmp_path, {"x": src})
    src.pop("row_limit")
    src["query"] = "SELECT id FROM t"
    graph(tmp_path, {"x": src})
    assert ids(tmp_path, "d.raw") == [2]
    with pytest.raises(ValueError, match="different save_raw table") as exc:
        graph(tmp_path, {"x": dict(src, query="SELECT id FROM u")})
    assert "only_new" not in str(exc.value)


def test_unresolved_alias_cannot_hide_previous_inventory(tmp_path):
    folder = tmp_path / "Data"
    folder.mkdir()
    (folder / "x.csv").write_text("id\n1\n")
    link = tmp_path / "link"
    link.symlink_to(folder)
    src = {"path": "link/*.csv", "only_new": True}
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, {"x": src}, 2)
    link.unlink()
    with pytest.raises(ValueError, match="source_changed"):
        graph(tmp_path, {"x": src}, retry=True)


def test_recreated_input(tmp_path):
    from icebrewer import i18n

    assert "run from the start" in i18n.translate_error("source_changed", "en")
    assert "처음부터" in i18n.translate_error("source_changed", "ko")
    cat = storage.catalog(tmp_path)
    cat.create_namespace("d")
    t = cat.create_table("d.source", pa.schema([("id", pa.int64())]))
    t.append(pa.table({"id": [1]}))
    src = {"table": "d.source"}
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, {"x": src}, 2)
    cat.drop_table("d.source")
    new = cat.create_table("d.source", t.schema())
    new.append(pa.table({"id": [9]}))
    with pytest.raises(ValueError, match="source_changed"):
        graph(tmp_path, {"x": src}, retry=True)


def test_wildcard_identity_matches_real_lists(tmp_path):
    import glob
    from itertools import combinations

    folder = tmp_path / "Data"
    (folder / "sub").mkdir(parents=True)
    (tmp_path / "alias").symlink_to(folder)
    for name in (
        "a.csv",
        "b.CSV",
        "c.é",
        "d.e\u0301",
        "literal*.csv",
        "sub/Z.csv",
        "sub/q.CSV",
    ):
        (folder / name).touch()
    patterns = [
        "*.csv",
        "*.CSV",
        "*.é",
        "*.e\u0301",
        "**/*.csv",
        "**/*.CSV",
        "*/Z.csv",
        "*/z.csv",
        "[ab].csv",
        "[AB].csv",
        "?.csv",
        glob.escape("literal*.csv"),
        glob.escape("literal*.CSV"),
        "literal*.csv",
    ]
    cases = []
    for suffix in patterns:
        for prefix in ("Data", "alias", "Data/sub/.."):
            pattern = f"{prefix}/{suffix}"
            identity = files.request_path(tmp_path, pattern)
            paths = files.matches(tmp_path / pattern, tmp_path)
            cases.append((suffix, identity, [p.resolve() for p in paths]))
    for (a, key_a, paths_a), (b, key_b, paths_b) in combinations(cases, 2):
        assert (key_a == key_b) == (a == b)
        if key_a == key_b:
            assert paths_a == paths_b


@pytest.mark.parametrize("mode", ["fresh", "only_new", "transform", "resume"])
def test_raw_glob_owner(tmp_path, mode):
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "b.CSV").write_text("id\n9\n")
    path = tmp_path / "input.yaml"

    def run(pattern, first):
        src = {"path": pattern, "save_raw": "d.raw", "only_new": mode == "only_new"}
        dst = {"from": "x", "mode": "overwrite"}
        if first and mode == "resume":
            dst["check"] = {"min_rows": 2}
        path.write_text(json.dumps({"collect": {"x": src}, "serve": {"d.out": dst}}))
        jobs.run(
            tmp_path,
            path,
            resume=not first and mode == "resume",
            transform_only=not first and mode == "transform",
        )

    if mode == "resume":
        with pytest.raises(ValueError, match="at least"):
            run("*.csv", True)
    else:
        run("*.csv", True)
    with pytest.raises(ValueError, match="another source"):
        run("*.CSV", False)
    assert ids(tmp_path, "d.raw") == [1]


def test_both_globs_resume(tmp_path):
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "b.CSV").write_text("id\n9\n")
    sources = {"lower": "*.csv", "upper": "*.CSV"}
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, sources, 3)
    graph(tmp_path, sources, retry=True)
    assert ids(tmp_path) == [1, 9]


@pytest.mark.parametrize("kind", ["raw", "direct", "changed"])
def test_archived_folder(tmp_path, kind):
    folder = tmp_path / "Data"
    folder.mkdir()
    (folder / "a.csv").write_text("id\n1\n")
    source = {"path": "Data/*.csv"}
    if kind != "direct":
        source["save_raw"] = "d.raw"
    with pytest.raises(ValueError, match="at least"):
        graph(tmp_path, {"x": source}, 2)
    folder.rename(tmp_path / "archived")
    if kind == "raw":
        graph(tmp_path, {"x": source}, retry=True)
        assert ids(tmp_path) == [1]
    else:
        if kind == "changed":
            source["path"] = "Data/*.CSV"
        with pytest.raises(ValueError, match="source_changed"):
            graph(tmp_path, {"x": source}, retry=True)
