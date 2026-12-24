"""A message names a file as the job wrote it, not from the top of the disk."""

import os

import pytest

from icebrewer import engine, files, i18n, pipeline


def read(root, path, **step):
    return files.read(dict(type="file", path=path, **step), root, formats_reader)


def formats_reader(path, *args, **settings):
    from icebrewer import engine

    return engine.read_file(path, *args, **settings)


def said(root, call):
    with pytest.raises(ValueError) as error:
        call()
    assert str(root) not in str(error.value)
    assert os.path.realpath(root) not in str(error.value)
    return str(error.value)


def run(root, path, **step):
    steps = {
        "a": dict(type="file", path=path, **step),
        "t": dict(type="load", inputs=["a"], table="d.t", mode="append"),
    }
    return engine.execute({"steps": steps}, root)


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "project"
    (root / "data").mkdir(parents=True)
    return root


@pytest.mark.parametrize("path", ["data/no.csv", "data/*.csv", "../none/*.csv"])
def test_no_files_match(root, path):
    assert said(root, lambda: read(root, path)).endswith(f"No files match {path}")
    assert said(root, lambda: run(root, path)).endswith(f"No files match {path}")


def test_a_path_written_in_full_stays_so(root, tmp_path):
    path = f"{tmp_path}/elsewhere/no.csv"
    with pytest.raises(ValueError) as error:
        read(root, path)
    assert str(error.value) == f"No files match {path}"


def test_a_pipe(root):
    os.mkfifo(root / "data/x.csv")
    assert said(root, lambda: read(root, "data/x.csv")).startswith(
        "data/x.csv is not a regular file"
    )


def test_a_header_alone(root):
    (root / "data/h.csv").write_text("id,v\n")
    assert said(root, lambda: run(root, "data/h.csv")).count("data/h.csv: CSV header")


def test_types_which_differ(root):
    (root / "data/a.json").write_text('[{"v": 1}]')
    (root / "data/b.json").write_text('[{"v": true}]')
    message = said(root, lambda: read(root, "data/*.json"))
    assert "data/a.json" in message and "data/b.json" in message


def test_a_loaded_file_which_changed(root):
    (root / "data/a.csv").write_text("id\n1\n")
    run(root, "data/a.csv", only_new=True)
    (root / "data/a.csv").write_text("id\n2\n")
    assert said(root, lambda: run(root, "data/a.csv", only_new=True)).endswith(
        "Previously loaded file changed: data/a.csv"
    )


@pytest.mark.parametrize("only_new", [False, True])
def test_a_file_which_changes_while_read(root, monkeypatch, only_new):
    (root / "data/a.csv").write_text("id\n1\n")
    original = engine.read_file

    def reader(path, *args, **settings):
        result = original(path, *args, **settings)
        path.write_text("id\n1\n2\n")
        return result

    monkeypatch.setattr(engine, "read_file", reader)
    message = said(root, lambda: run(root, "data/a.csv", only_new=only_new))
    assert "File changed while reading: data/a.csv." in message


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a non-root user"
)
@pytest.mark.parametrize("only_new", [False, True])
def test_a_file_which_may_not_be_read(root, only_new):
    path = root / "data/a.csv"
    path.write_text("id\n1\n")
    path.chmod(0)
    with pytest.raises((ValueError, OSError)) as error:
        run(root, "data/a.csv", only_new=only_new)
    for lang in ("en", "ko"):
        message = i18n.translate_error(str(error.value), lang)
        assert "data/a.csv" in message and str(root) not in message


@pytest.mark.parametrize(
    "path, braces",
    [
        ("s3://{orders,sales}/x.csv", "{orders,sales}"),
        ("s3://orders.{md,txt}", "{md,txt}"),
    ],
)
def test_braces_in_an_s3_address(path, braces):
    with pytest.raises(ValueError) as error:
        pipeline.source({"path": path})
    message = str(error.value)
    assert braces in message and "s3://bucket/key" in message
    assert "credentials" not in message
    assert "자격" not in (korean := i18n.translate_error(message, "ko"))
    assert braces in korean and "인증" not in korean and korean != message


def test_credentials_in_an_s3_address_are_still_named():
    with pytest.raises(ValueError, match="without credentials"):
        pipeline.source({"path": "s3://user:{a,b}@orders/a.csv"})
