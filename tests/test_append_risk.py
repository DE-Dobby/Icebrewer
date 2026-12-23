import sys

from icebrewer import cli, jobs, server, storage


def test_repeat(tmp_path, monkeypatch, capsys):
    path = tmp_path / "sales.yaml"
    path.write_text(
        "collect:\n  a: '*.csv'\nserve:\n  sales.orders: {from: a, mode: append}\n"
    )
    p = tmp_path / "a.csv"
    p.write_text("id\n1\n")

    def risk():
        return server.request(
            path,
            "append-risk",
            {
                "unchanged": True,
                "revision": server.request(path, "revision", {})["revision"],
            },
        )["repeated_appends"]

    assert not risk()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["icebrewer", "run", "sales.yaml"])
    cli.main()
    assert "same file" not in capsys.readouterr().err
    p.touch()
    assert risk() == ["sales.orders"]
    cli.main()
    assert "sales.orders already received the same file" in capsys.readouterr().err
    assert storage.catalog(tmp_path).load_table("sales.orders").scan().count() == 2
    p.write_text("id\n2\n")
    assert not risk()
    jobs.run(tmp_path, path)
    (tmp_path / "b.csv").write_text("id\n1\n")
    assert risk() == ["sales.orders"]
    path.write_text(path.read_text().replace("append", "overwrite"))
    jobs.run(tmp_path, path)
    path.write_text(path.read_text().replace("overwrite", "append"))
    assert not risk()


def test_new_path_with_previous_content(tmp_path):
    path = tmp_path / "sales.yaml"
    path.write_text(
        "collect:\n  a: {path: '*.csv', only_new: true}\nserve:\n  sales.orders: {from: a, mode: append}\n"
    )
    (tmp_path / "a.csv").write_text("id\n1\n")
    jobs.run(tmp_path, path)

    def risk():
        return server.request(
            path,
            "append-risk",
            {
                "unchanged": True,
                "revision": server.request(path, "revision", {})["revision"],
            },
        )["repeated_appends"]

    assert risk() == []
    (tmp_path / "b.csv").write_text("id\n1\n")
    assert risk() == ["sales.orders"]
    assert jobs.run(tmp_path, path)["steps"]["publish"]["repeated_append"]
    assert risk() == []
