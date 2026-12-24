import shutil
import sys
from pathlib import Path

from icebrewer import cli, i18n, jobs, server, storage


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
    said = i18n.strings("en")["sameContent"].format(tables="sales.orders")
    assert said in capsys.readouterr().err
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


def test_the_second_batch_of_the_guide_has_no_repeat_warning(
    tmp_path, monkeypatch, capsys
):
    repository = Path(__file__).parents[1]
    for name in ("daily.yaml", "daily_orders.csv", "customers.csv"):
        shutil.copy(repository / "examples" / name, tmp_path / name)
    path = tmp_path / "daily.yaml"
    argv = ["icebrewer", "--root", str(tmp_path), "run", str(path)]
    monkeypatch.setattr(sys, "argv", argv)
    cli.main()
    (tmp_path / "daily_orders.csv").write_text(
        "order_id,customer_id,amount\n907,1002,12000\n"
    )
    capsys.readouterr()
    cli.main()
    assert "same file" not in capsys.readouterr().err
    # customers.csv is only looked up, so the guide must not promise a warning.
    for guide in ("guide.md", "guide.ko.md"):
        text = (repository / "docs" / guide).read_text(encoding="utf-8")
        batch = text.split("907,1002,12000")[1].split("\n## ")[0]
        assert "warning" not in batch and "경고" not in batch, guide
