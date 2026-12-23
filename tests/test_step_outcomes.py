import pytest

from icebrewer import database, jobs, server


@pytest.mark.parametrize(
    "case,expected",
    [
        ("missing", "retry_after_restore"),
        ("check", "fix_settings"),
        ("sql", "fix_settings"),
        ("timeout", "retry_after_restore"),
        ("login", "fix_settings"),
        ("other", "unknown"),
    ],
)
def test_failure_code(tmp_path, monkeypatch, case, expected):
    path = tmp_path / "orders.yaml"
    src = "orders.csv"
    more = ""
    key = "orders"
    check = ""
    if case == "check":
        key = "verify"
        check = ", check: {min_rows: 2}"
    if case == "sql":
        more = "transform:\n  filtered: {from: orders, sql: SELECT wrong FROM orders}\n"
        key = "filtered"
    if case != "missing":
        (tmp_path / src).write_text("id\n1\n")
    if case in ("timeout", "login", "other"):
        src = "{connection: local, table: orders}"
        monkeypatch.setenv(
            "ICEBREWER_CONNECTION_LOCAL", "postgresql://user@localhost/shop"
        )

        def fail(*args):
            raise {
                "timeout": TimeoutError("login"),
                "login": Exception({"C": "28P01"}),
                "other": RuntimeError("timed out"),
            }[case]

        monkeypatch.setattr(database, "postgres", fail)
    dep = "filtered" if case == "sql" else "orders"
    path.write_text(
        f"collect:\n  orders: {src}\n{more}serve:\n  qa.out: {{from: {dep}, mode: append{check}}}\n"
    )
    report = server.request(path, "run", server.request(path, "open", {}))
    assert report["results"][key]["failure_code"] == expected, report
    detail = jobs.logs(tmp_path, "orders", latest=True)[0]
    assert detail["steps"][key]["failure_code"] == expected


def test_per_table_changes(tmp_path):
    p = tmp_path / "orders.yaml"
    p.write_text("""collect:
  ids: ids.csv
serve:
  qa.appended: {from: ids, mode: append}
  qa.replaced: {from: ids, mode: overwrite}
  qa.merged: {from: ids, mode: upsert, key: [id, region], replace_by: region}
""")
    src = tmp_path / "ids.csv"
    src.write_text("id,region,v\n1,x,1\n2,x,2\n")
    jobs.run(tmp_path, p, "first")
    src.write_text("id,region,v\n2,x,3\n3,x,4\n")
    jobs.run(tmp_path, p, "next")
    steps = jobs.logs(tmp_path, "orders", "next")["steps"]

    def counts(k):
        return tuple(steps[k][f] for f in ("added", "updated", "deleted"))

    assert counts("publish") == (2, 0, 0)
    assert counts("publish_2") == (2, 0, 2)
    assert counts("publish_3") == (1, 1, 1)
    assert steps["publish_3"]["table"] == "qa.merged"


def test_changes_resume(tmp_path):
    p = tmp_path / "orders.yaml"
    p.write_text("""collect:
  ids: ids.csv
serve:
  qa.loaded: {from: ids, mode: append}
  qa.retry: {from: ids, mode: append, check: {min_rows: 2}}
""")
    (tmp_path / "ids.csv").write_text("id\n1\n")
    with pytest.raises(ValueError):
        jobs.run(tmp_path, p, "first")
    first = jobs.logs(tmp_path, "orders", "first")["steps"]
    assert first["publish"]["added"] == 1
    assert "added" not in first["publish_2"]
    lines = p.read_text().replace("min_rows: 2", "min_rows: 1").splitlines()
    p.write_text("\n".join(lines[:-2] + lines[-2:][::-1]) + "\n")
    jobs.run(tmp_path, p, resume=True)
    steps = jobs.logs(tmp_path, "orders", "first")["steps"]
    assert steps["publish_2"]["status"] == "skipped"
    assert steps["publish"]["added"] == steps["publish_2"]["added"] == 1
